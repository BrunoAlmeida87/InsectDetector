//go:build windows

// This executable carries a ZIP of the local program and its private runtime.
//
// The runtime is extracted once to %LOCALAPPDATA%\InsectDetector\runtime\<id>,
// where <id> identifies the exact ZIP contents, and reused on later launches.
// Older versions are removed when a new one is installed. Extraction goes to a
// temporary folder that is renamed only when complete, so an interrupted launch
// never leaves a half-written runtime behind.
package main

import (
	"archive/zip"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"fmt"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"syscall"
	"time"
	"unsafe"
)

func unpack(dir string, f *zip.File) error {
	if !filepath.IsLocal(f.Name) {
		return fmt.Errorf("Caminho inválido: %s", f.Name)
	}
	name := filepath.Join(dir, f.Name)
	if err := os.MkdirAll(filepath.Dir(name), 0700); err != nil {
		return err
	}
	src, err := f.Open()
	if err != nil {
		return err
	}
	defer src.Close()
	dst, err := os.OpenFile(name, os.O_CREATE|os.O_WRONLY|os.O_EXCL, 0600)
	if err != nil {
		return err
	}
	_, err = io.Copy(dst, src)
	closeErr := dst.Close()
	if err != nil {
		return err
	}
	return closeErr
}

// identity hashes the ZIP directory (names, CRC-32 and sizes), which changes
// whenever any packaged file changes, without reading the whole executable.
func identity(archive *zip.ReadCloser) string {
	h := sha256.New()
	var buf [8]byte
	for _, f := range archive.File {
		io.WriteString(h, f.Name)
		binary.LittleEndian.PutUint32(buf[:4], f.CRC32)
		h.Write(buf[:4])
		binary.LittleEndian.PutUint64(buf[:], f.UncompressedSize64)
		h.Write(buf[:])
	}
	return hex.EncodeToString(h.Sum(nil))[:16]
}

func runtime(archive *zip.ReadCloser, data string) (string, error) {
	base := filepath.Join(data, "runtime")
	if err := os.MkdirAll(base, 0700); err != nil {
		return "", err
	}
	id := identity(archive)
	dir := filepath.Join(base, id)
	ready := filepath.Join(dir, ".completo")
	if _, err := os.Stat(ready); err == nil {
		cleanup(base, id)
		return dir, nil
	}
	tmp, err := os.MkdirTemp(base, id+".parcial-")
	if err != nil {
		return "", err
	}
	defer os.RemoveAll(tmp) // no-op after a successful rename
	for _, f := range archive.File {
		if err := unpack(tmp, f); err != nil {
			return "", err
		}
	}
	if err := os.WriteFile(filepath.Join(tmp, ".completo"), []byte(id), 0600); err != nil {
		return "", err
	}
	if err := os.Rename(tmp, dir); err != nil {
		// Another launch finished first: use its copy. A folder without the
		// marker is a leftover from an interrupted removal: replace it.
		if _, statErr := os.Stat(ready); statErr != nil {
			os.RemoveAll(dir)
			if err := os.Rename(tmp, dir); err != nil {
				return "", err
			}
		}
	}
	cleanup(base, id)
	return dir, nil
}

// cleanup removes other versions without touching one that is still running.
// Windows refuses to rename a folder while any file inside it is open, and a
// running python.exe keeps its own executable and DLLs open. So each folder is
// first renamed to a tombstone: if the rename fails the folder is in use and
// stays; if it succeeds nobody can be using it and it is safe to delete.
// Partial extractions are only removed when old, so a concurrent launch that
// is still extracting is left alone.
func cleanup(base, id string) {
	entries, _ := os.ReadDir(base)
	for _, entry := range entries {
		name := entry.Name()
		path := filepath.Join(base, name)
		switch {
		case name == id:
			continue
		case strings.HasPrefix(name, "remover-"):
			os.RemoveAll(path)
			continue
		case strings.Contains(name, ".parcial-"):
			info, err := entry.Info()
			if err != nil || time.Since(info.ModTime()) < time.Hour {
				continue
			}
		}
		tomb := filepath.Join(base, "remover-"+name)
		if os.Rename(path, tomb) == nil {
			os.RemoveAll(tomb)
		}
	}
}

func run(test bool) error {
	exe, err := os.Executable()
	if err != nil {
		return err
	}
	archive, err := zip.OpenReader(exe)
	if err != nil {
		return err
	}
	defer archive.Close()
	data, err := os.UserCacheDir()
	if err != nil {
		return err
	}
	data = filepath.Join(data, "InsectDetector")
	if err := os.MkdirAll(data, 0700); err != nil {
		return err
	}
	log, err := os.Create(filepath.Join(data, "inicializacao.log"))
	if err != nil {
		return err
	}
	defer log.Close()
	dir, err := runtime(archive, data)
	if err != nil {
		return fmt.Errorf("Falha ao preparar o programa: %v", err)
	}
	archive.Close()
	args := []string{"-B", "main.py"}
	if test {
		args = []string{"-B", "-m", "unittest", "discover", "-v"}
	}
	cmd := exec.Command(filepath.Join(dir, "python.exe"), args...)
	cmd.Dir = dir
	cmd.Stdout = log
	cmd.Stderr = log
	// CREATE_NO_WINDOW suppresses python.exe's console without hiding Qt windows.
	cmd.SysProcAttr = &syscall.SysProcAttr{CreationFlags: 0x08000000}
	if err := cmd.Run(); err != nil {
		return fmt.Errorf("%v\nConsulte %s", err, log.Name())
	}
	return nil
}

func main() {
	test := len(os.Args) == 2 && os.Args[1] == "--self-test"
	if err := run(test); err != nil {
		if !test {
			title, _ := syscall.UTF16PtrFromString("Insect Detector")
			message, _ := syscall.UTF16PtrFromString("Falha ao executar o programa.\n" + err.Error())
			syscall.NewLazyDLL("user32.dll").NewProc("MessageBoxW").Call(0, uintptr(unsafe.Pointer(message)), uintptr(unsafe.Pointer(title)), 16)
		}
		os.Exit(1)
	}
}
