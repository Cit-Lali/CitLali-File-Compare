"""Application identity shared by the GUI and Windows build script."""

from pathlib import Path

APP_NAME = "CitLali File Compare"
APP_VERSION = "1.0.0"
WINDOWS_APP_ID = "CitLali.FileCompare"
ICON_PATH = Path(__file__).resolve().parent / "assets" / "citlali-file-compare.ico"
