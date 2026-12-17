import logging
import os
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from PySide6.QtWidgets import QApplication

from insect.ui import Window


def main():
    root = Path(os.getenv("LOCALAPPDATA") or Path.home()) / "InsectDetector"
    root.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[
            RotatingFileHandler(
                root / "insect.log", maxBytes=3000000, backupCount=3, encoding="utf-8"
            )
        ],
    )
    app = QApplication(sys.argv)
    window = Window(root)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
