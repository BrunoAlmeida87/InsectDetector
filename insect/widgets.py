from PySide6.QtCore import QPoint, QRect, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QWidget
import numpy as np

STYLE = """
QWidget {background:#101720; color:#e3eaf5; font: 10pt "Segoe UI", "DejaVu Sans";}
QLabel#brand {font-size:19pt; font-weight:bold; color:#87efd2}
QLabel#muted {color:#9cb0c7}
QPushButton, QComboBox, QSpinBox, QDateTimeEdit, QDoubleSpinBox {
 background:#203042; border:1px solid #34475d; border-radius:6px; padding:6px;}
QPushButton:hover{background:#304562}
QPushButton:disabled {color:#64768b;background:#16202c}
QPushButton#primary:enabled{background:#67e3bd;color:#092921;font-weight:bold}
QTableWidget {background:#151f2d; gridline-color:#253348; border:none;
 selection-background-color:#22536a; selection-color:white}
QHeaderView::section {background:#1d2b3e;color:#afc4da;padding:5px;border:none}
QTabBar::tab {padding:9px 18px;color:#afc4da}
QTabBar::tab:selected {color:#83f6ce;border-bottom:2px solid #67e3bd}
QTabWidget::pane,QScrollArea{border:none}
QProgressBar {background:#27374a;border:0;border-radius:4px;height:8px}
QProgressBar::chunk {background:#64dbbd;border-radius:4px}
QToolTip {color:white;background:#24344a}
"""


class Canvas(QWidget):
    changed = Signal()

    def __init__(self):
        super().__init__()
        self.setMinimumSize(310, 180)
        self.image = QPixmap()
        self.empty_text = "Selecione uma gravação para visualizar"
        self.roi = (0, 0, 1, 1)
        self.anchor = None
        self.track = []

    def bounds(self):
        r = QRect(QPoint(), self.image.size().scaled(self.size(), Qt.KeepAspectRatio))
        r.moveCenter(self.rect().center())
        return r

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#090f17"))
        if self.image.isNull():
            p.drawText(
                self.rect(), Qt.AlignCenter, self.empty_text
            )
            return
        r = self.bounds()
        p.drawPixmap(r, self.image)
        p.setPen(QPen(QColor("#67e3bd"), 2))
        x, y, a, b = self.roi
        p.drawRect(
            QRect(
                r.x() + int(x * r.width()),
                r.y() + int(y * r.height()),
                int((a - x) * r.width()) - 1,
                int((b - y) * r.height()) - 1,
            )
        )
        if self.track:
            p.setPen(QPen(QColor("#ffc76c"), 2))
            p.drawPolyline(
                [
                    QPoint(
                        r.x() + int(x * r.width() / self.image.width()),
                        r.y() + int(y * r.height() / self.image.height()),
                    )
                    for _, x, y in self.track
                ]
            )

    def mousePressEvent(self, e):
        if not self.image.isNull() and self.bounds().contains(e.position().toPoint()):
            self.anchor = e.position().toPoint()

    def mouseMoveEvent(self, e):
        if self.anchor is None:
            return
        r = self.bounds()
        box = QRect(self.anchor, e.position().toPoint()).normalized().intersected(r)
        if min(box.width(), box.height()) >= 3:
            self.roi = (
                (box.left() - r.x()) / r.width(),
                (box.top() - r.y()) / r.height(),
                (box.right() + 1 - r.x()) / r.width(),
                (box.bottom() + 1 - r.y()) / r.height(),
            )
            self.update()

    def mouseReleaseEvent(self, e):
        self.mouseMoveEvent(e)
        self.anchor = None
        self.changed.emit()


class Timeline(QWidget):
    """Densidade de ocorrências na análise inteira; a página atual em destaque."""

    selected = Signal(int)

    def __init__(self):
        super().__init__()
        self.points = []
        self.page = (0, 0)
        self.setFixedHeight(40)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Clique para abrir a ocorrência mais próxima")

    def paintEvent(self, e):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#182536"))
        w, h = max(1, self.width()), self.height()
        p.setPen(QPen(QColor("#556d89"), 1))
        for i in range(25):
            x = int(w * i / 24)
            p.drawLine(x, h - 8, x, h)
        if not self.points:
            return
        # Uma coluna por pixel, altura em escala logarítmica: horários com
        # milhares de ocorrências não escondem os que têm poucas.
        bins = np.zeros(w, int)
        page = np.zeros(w, bool)
        start, end = self.page
        for n, ratio in enumerate(self.points):
            x = min(w - 1, max(0, int(ratio * (w - 1))))
            bins[x] += 1
            page[x] |= start <= n < end
        top = np.log1p(bins.max())
        for x in np.flatnonzero(bins):
            height = 6 + int((h - 12) * np.log1p(bins[x]) / top)
            p.setPen(QPen(QColor("#ffbf70" if page[x] else "#7c6a50"), 1))
            p.drawLine(x, h - 4, x, h - 4 - height)

    def mousePressEvent(self, e):
        if not self.points:
            return
        ratios = np.asarray(self.points)
        target = e.position().x() / max(1, self.width() - 1)
        self.selected.emit(int(np.argmin(np.abs(ratios - target))))
