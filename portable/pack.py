"""Build the Windows single-file release with the official CPython NuGet package."""

import os
import shutil
import subprocess
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

root = Path(__file__).resolve().parents[1]
output = Path("InsectDetector.exe")
qt = ("Core", "Gui", "Widgets", "Test", "Network", "Svg")


def needed(name):
    if name.endswith("/") or "/tests/" in name or "__pycache__/" in name:
        return False
    if not name.startswith("PySide6/"):
        return True
    path = name.split("/", 1)[1]
    if path.startswith(
        ("plugins/platforms/", "plugins/styles/", "plugins/imageformats/")
    ):
        return True
    if "/" in path:
        return path.startswith("support/")
    if path.startswith("Qt"):
        return any(path in (f"Qt{mod}.pyd", f"Qt6{mod}.dll") for mod in qt)
    return path.endswith((".py", ".dll"))


def build():
    subprocess.run(
        [
            "go",
            "build",
            "-trimpath",
            "-ldflags=-s -w -H=windowsgui",
            "-o",
            "launcher.exe",
            str(root / "portable" / "launcher.go"),
        ],
        env=dict(os.environ, GOOS="windows", GOARCH="amd64", CGO_ENABLED="0"),
        check=True,
    )
    shutil.copyfile("launcher.exe", output)
    with ZipFile(output, "a", compression=ZIP_DEFLATED, compresslevel=6) as dest:
        with ZipFile("python.zip") as src:
            for name in src.namelist():
                if not name.startswith("tools/"):
                    continue
                rel = name[6:]
                if rel.startswith(("Lib/", "DLLs/")) or rel in (
                    "python.exe",
                    # Processos de análise em paralelo rodam sem janela de console.
                    "pythonw.exe",
                    "python312.dll",
                    "python3.dll",
                    "LICENSE.txt",
                ):
                    if not rel.startswith(
                        ("Lib/site-packages/", "Lib/ensurepip/")
                    ) and not rel.endswith("/"):
                        dest.writestr(rel, src.read(name))
        dest.writestr("python312._pth", ".\nLib\nDLLs\nLib/site-packages\n")
        for package in [
            "numpy",
            "opencv_python_headless",
            "PySide6_Essentials",
            "shiboken6",
            "psutil",
            "av",
        ]:
            (wheel,) = Path("wheels").glob(package + "-*.whl")
            with ZipFile(wheel) as src:
                for name in src.namelist():
                    if needed(name):
                        dest.writestr("Lib/site-packages/" + name, src.read(name))
                        if name.startswith(
                            ("PySide6/vcruntime", "PySide6/msvcp", "PySide6/concrt")
                        ):
                            dest.writestr(Path(name).name, src.read(name))
        for glob in ("main.py", "README.md", "insect/*.py", "tests/*.py"):
            for file in root.glob(glob):
                dest.write(file, file.relative_to(root))
    with ZipFile(output) as exe:
        if bad := exe.testzip():
            raise ValueError(bad)
        print(output, output.stat().st_size, len(exe.namelist()))


if __name__ == "__main__":
    build()
