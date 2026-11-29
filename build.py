"""Build the standalone Windows application and optionally compile its installer."""

import argparse
import os
import shutil
import subprocess
import sys
from importlib.util import find_spec
from pathlib import Path

from app_info import APP_NAME, APP_VERSION, ICON_PATH

ROOT = Path(__file__).resolve().parent
DIST = ROOT / "dist"
BUILD = ROOT / "build"


def find_inno_compiler():
    import winreg

    compiler = shutil.which("ISCC.exe")
    if compiler:
        return Path(compiler)
    uninstall = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
    for version in (7, 6):
        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
                try:
                    with winreg.OpenKey(hive, fr"{uninstall}\Inno Setup {version}_is1", 0,
                                        winreg.KEY_READ | view) as key:
                        location, _ = winreg.QueryValueEx(key, "InstallLocation")
                except OSError:
                    continue
                candidate = Path(location) / "ISCC.exe"
                if candidate.is_file():
                    return candidate
    for variable in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        value = os.environ.get(variable)
        if value:
            base = Path(value) / "Programs" if variable == "LOCALAPPDATA" else Path(value)
            for version in (7, 6):
                candidate = base / f"Inno Setup {version}" / "ISCC.exe"
                if candidate.is_file():
                    return candidate
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--installer", action="store_true", help="also compile the Inno Setup installer")
    parser.add_argument("--iscc", type=Path, help="path to ISCC.exe for an installation outside the default folders")
    args = parser.parse_args()
    if sys.platform != "win32" or sys.version_info[:2] != (3, 12):
        parser.error("build the Windows executable using Python 3.12 on Windows")
    if find_spec("PyInstaller") is None:
        parser.error(f'install PyInstaller first with "{sys.executable}" -m pip install pyinstaller')
    if not ICON_PATH.is_file():
        parser.error(f"application icon is missing: {ICON_PATH}")
    compiler = None
    if args.installer:
        compiler = args.iscc.resolve() if args.iscc else find_inno_compiler()
        if compiler is None or not compiler.is_file():
            parser.error("ISCC.exe was not found; install Inno Setup or specify --iscc")
    BUILD.mkdir(exist_ok=True)
    subprocess.run([
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--clean", "--onefile", "--windowed", "--noupx",
        "--name", APP_NAME,
        "--icon", str(ICON_PATH),
        "--add-data", f"{ICON_PATH}:assets",
        "--distpath", str(DIST),
        "--workpath", str(BUILD / "pyinstaller"),
        "--specpath", str(BUILD),
        str(ROOT / "app.py"),
    ], cwd=ROOT, check=True)
    print(f"Application: {DIST / (APP_NAME + '.exe')}", flush=True)
    if compiler is not None:
        subprocess.run([str(compiler), f"/DAppVersion={APP_VERSION}", str(ROOT / "installer.iss")],
                       cwd=ROOT, check=True)
        print(f"Installer: {DIST / (APP_NAME + ' Setup.exe')}")


if __name__ == "__main__":
    main()
