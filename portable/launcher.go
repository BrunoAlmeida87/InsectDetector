//go:build windows

// This executable carries a ZIP of the local program and its private runtime.
package main

import (
	"archive/zip"
	"fmt"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"syscall"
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
	dir, err := os.MkdirTemp("", "InsectDetector-")
	if err != nil {
		return err
	}
	defer os.RemoveAll(dir)
	for _, f := range archive.File {
		if err := unpack(dir, f); err != nil {
			return err
		}
	}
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
