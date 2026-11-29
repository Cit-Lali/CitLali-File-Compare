"""Entry point for CitLali File Compare."""

import argparse
import sys

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QIcon, QPalette
from PySide6.QtWidgets import QApplication, QMainWindow

from app_info import APP_NAME, APP_VERSION, ICON_PATH, WINDOWS_APP_ID
from file_browser import FolderTabs


TEST_MODE = False  # True：測試版，False：正式版。
UI_FONT_SIZE = 15
DARK_STYLE = """
QWidget { color: #f5f3f5; background: #202022; }
QWidget#addTabSpace { background: transparent; }
QLabel#title { font-size: 27px; font-weight: 600; }
QLabel#hint, QTextEdit#hint { color: #c2bec7; font-size: 13px; }
QLineEdit {
    background: #2b2b2e; border: 1px solid #49484e; border-radius: 6px; padding: 6px 8px;
}
QLineEdit:focus { border-color: #dfcaef; }
QPushButton {
    background: #2d2d30; border: 1px solid #46464b; border-radius: 7px; padding: 7px 13px;
}
QPushButton:hover { background: #39393e; }
QPushButton:focus { border-color: #dfcaef; }
QPushButton:disabled { color: #918c96; background: #28282b; }
QPushButton#fileAction { padding: 4px 7px; font-size: 13px; }
QCheckBox#comparePreview, QTextEdit#previewPath { font-size: 13px; }
QTextEdit#previewPath { color: #c2bec7; background: transparent; }
QPushButton#newTab { padding: 2px 10px; font-size: 18px; }
QPushButton#compareButton:focus { border-color: #46464b; }
QTabWidget::pane { border: 1px solid #3c3c40; border-radius: 8px; }
QScrollBar:horizontal { height: 9px; margin: 0; background: #252527; }
QScrollBar::handle:horizontal { background: #655b6c; border-radius: 4px; min-width: 22px; }
QScrollBar::handle:horizontal:hover { background: #85778e; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; border: none; }
QScrollBar::left-arrow:horizontal, QScrollBar::right-arrow:horizontal { width: 0; }
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal { background: none; }
QScrollBar:vertical { width: 9px; margin: 0; background: #252527; }
QScrollBar::handle:vertical { background: #655b6c; border-radius: 4px; min-height: 22px; }
QScrollBar::handle:vertical:hover { background: #85778e; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; border: none; }
QScrollBar::up-arrow:vertical, QScrollBar::down-arrow:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: none; }
QTabBar::tab, QPushButton#removedFilesTab {
    background: #272729; border: 1px solid #3c3c40;
    border-top-left-radius: 7px; border-top-right-radius: 7px; padding: 7px 11px;
}
QTabBar::tab:selected, QPushButton#removedFilesTab:checked {
    background: #39333d; border-color: #dfcaef;
}
QPushButton#removedFilesTab:checked { color: #ffb4c7; }
QLabel#imagePreview, QTreeWidget {
    background: #252527; border: 1px solid #3c3c40; border-radius: 7px;
}
QLabel#imagePreview { color: #c2bec7; padding: 8px; }
QTreeWidget { show-decoration-selected: 0; }
#folderPage QPushButton, #folderPage QTreeWidget { font-size: 13px; }
QTreeWidget::item { padding: 5px 8px; }
QTreeView::indicator { width: 16px; height: 16px; }
QPushButton#closeTab {
    border: 1px solid transparent; border-radius: 4px; background: transparent;
    color: #c2bec7; padding: 0px; font-size: 18px;
}
QPushButton#closeTab:hover, QPushButton#closeTab:focus {
    color: #ffb4c7; background: #4b333c; border-color: #7a535f;
}
"""


def configure_application(application):
    application.styleHints().setColorScheme(Qt.ColorScheme.Dark)
    application.setStyle("Fusion")
    palette = application.palette()
    palette.setColor(QPalette.ColorRole.Window, QColor("#202022"))
    palette.setColor(QPalette.ColorRole.Base, QColor("#2c2c2f"))
    palette.setColor(QPalette.ColorRole.Button, QColor("#2d2d30"))
    palette.setColor(QPalette.ColorRole.WindowText, QColor("#f5f3f5"))
    palette.setColor(QPalette.ColorRole.Text, QColor("#f5f3f5"))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor("#f5f3f5"))
    palette.setColor(QPalette.ColorRole.Highlight, QColor("#dfcaef"))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor("#202022"))
    application.setPalette(palette)
    available = set(QFontDatabase.families())
    family = "Microsoft JhengHei UI" if "Microsoft JhengHei UI" in available else "Segoe UI"
    font = QFont(family)
    font.setPixelSize(UI_FONT_SIZE)
    application.setFont(font)
    application.setStyleSheet(DARK_STYLE)


class MainWindow(QMainWindow):
    def closeEvent(self, event):
        if self.centralWidget().may_close(self.close):
            super().closeEvent(event)
        else:
            event.ignore()


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--test-mode", action="store_true", help="開啟 A、B 測試資料夾和重設按鈕。")
    options, qt_args = parser.parse_known_args()
    if sys.platform == "win32":
        from ctypes import windll

        windll.shell32.SetCurrentProcessExplicitAppUserModelID(WINDOWS_APP_ID)
    application = QApplication([sys.argv[0], *qt_args])
    # Keep the existing local app-data namespace so upgrades reuse the cache.
    application.setApplicationName("My_FileCompare")
    application.setApplicationDisplayName(APP_NAME)
    application.setApplicationVersion(APP_VERSION)
    application.setWindowIcon(QIcon(str(ICON_PATH)))
    configure_application(application)
    window = MainWindow()
    window.setWindowTitle(APP_NAME)
    window.resize(1050, 700)
    window.setMinimumSize(660, 480)
    test_mode = not getattr(sys, "frozen", False) and (TEST_MODE or options.test_mode)
    window.setCentralWidget(FolderTabs(test_mode=test_mode))
    window.show()
    return application.exec()


if __name__ == "__main__":
    raise SystemExit(main())
