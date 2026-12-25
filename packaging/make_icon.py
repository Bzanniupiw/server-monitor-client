from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QGuiApplication, QImage, QPainter
from PySide6.QtSvg import QSvgRenderer


def main() -> int:
    project_root = Path(__file__).resolve().parents[1]
    source = project_root / "src" / "server_monitor" / "assets" / "app_icon.svg"
    target = project_root / "packaging" / "app_icon.ico"
    app = QGuiApplication(sys.argv)
    image = QImage(256, 256, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    QSvgRenderer(str(source)).render(painter, QRectF(0, 0, 256, 256))
    painter.end()
    if not image.save(str(target), "ICO"):
        raise RuntimeError("无法生成 Windows ICO 图标。")
    app.quit()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
