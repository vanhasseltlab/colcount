"""Shared widgets: image view with markers, big buttons, status labels."""

from __future__ import annotations

from collections.abc import Iterable, Sequence

import numpy as np
from numpy.typing import NDArray
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QImage, QMouseEvent, QPen, QPixmap, QWheelEvent
from PySide6.QtWidgets import (
    QGraphicsEllipseItem,
    QGraphicsPixmapItem,
    QGraphicsScene,
    QGraphicsView,
    QLabel,
    QPushButton,
    QWidget,
)

LEVEL_COLOURS = {"ok": "#2e7d32", "warn": "#ef6c00", "error": "#c62828"}
BIG_FONT = "font-size: 20px; font-weight: 600;"
LIVE_LEVELS = (0.0, 4095.0)  # 12-bit camera counts


def to_qimage(img: NDArray[np.generic], lo: float | None = None, hi: float | None = None) -> QImage:
    """Grey 8-bit QImage from any 2-D array, stretched between percentiles 0.5 and 99.5."""
    a = np.asarray(img)
    if a.ndim != 2:
        raise ValueError("image must be 2-D")
    if lo is None or hi is None:
        step = max(1, a.shape[0] // 400)
        lo_, hi_ = np.percentile(a[::step, ::step], [0.5, 99.5])
        lo = float(lo_) if lo is None else lo
        hi = float(hi_) if hi is None else hi
    scale = 255.0 / max(hi - lo, 1e-6)
    g = np.clip((a.astype(np.float32) - lo) * scale, 0, 255).astype(np.uint8)
    g = np.ascontiguousarray(g)
    qimg = QImage(g.data, g.shape[1], g.shape[0], g.strides[0], QImage.Format.Format_Grayscale8)
    return qimg.copy()  # own the pixels: the numpy buffer goes away


def big_button(text: str, shortcut: str = "", colour: str = "") -> QPushButton:
    b = QPushButton(f"{text}  [{shortcut}]" if shortcut else text)
    b.setMinimumHeight(56)
    style = BIG_FONT
    if colour:
        style += f" background: {colour}; color: white;"
    b.setStyleSheet(style)
    return b


def status_label(text: str, level: str = "ok") -> QLabel:
    lab = QLabel(text)
    set_level(lab, level)
    return lab


def set_level(label: QLabel, level: str) -> None:
    colour = LEVEL_COLOURS.get(level, "#555")
    label.setStyleSheet(f"color: {colour}; font-weight: 600;")


class ImageView(QGraphicsView):
    """Zoom (wheel) and pan (drag) over an image; a click without drag emits image coords."""

    clicked = Signal(float, float)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setScene(QGraphicsScene(self))
        self._pixmap = QGraphicsPixmapItem()
        self.scene().addItem(self._pixmap)
        self._markers: list[QGraphicsEllipseItem] = []
        self._press: QPointF | None = None
        self._scale = 1.0  # image pixels per scene unit (for binned live frames)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setBackgroundBrush(QBrush(QColor("#202020")))
        self._fitted = False

    def set_image(
        self,
        img: NDArray[np.generic],
        scale: float = 1.0,
        levels: tuple[float, float] | None = None,
    ) -> None:
        """Show ``img``; ``scale`` > 1 for a binned frame of a larger sensor.

        ``levels`` fixes the grey range (live view: a dark frame stays dark);
        default is a percentile stretch.
        """
        self._scale = scale
        lo, hi = levels if levels is not None else (None, None)
        self._pixmap.setPixmap(QPixmap.fromImage(to_qimage(img, lo, hi)))
        self._pixmap.setScale(scale)
        rect = QRectF(0, 0, img.shape[1] * scale, img.shape[0] * scale)
        self.scene().setSceneRect(rect)
        if not self._fitted:
            self.fit()

    def fit(self) -> None:
        self.fitInView(self.scene().sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)
        self._fitted = True

    def set_markers(
        self,
        points: Iterable[Sequence[float]],
        colour: str = "#ff3b30",
        extra: Iterable[tuple[Sequence[float], str]] = (),
    ) -> None:
        """Circles at ``(x, y, diameter)``; ``extra`` adds ``(point, colour)`` pairs."""
        for m in self._markers:
            self.scene().removeItem(m)
        self._markers.clear()
        items = [(p, colour) for p in points] + list(extra)
        for p, c in items:
            r = max(float(p[2]) / 2 + 3 if len(p) > 2 else 0.0, 8.0)
            e = QGraphicsEllipseItem(p[0] - r, p[1] - r, 2 * r, 2 * r)
            pen = QPen(QColor(c))
            pen.setWidthF(2.0)
            pen.setCosmetic(True)
            e.setPen(pen)
            self.scene().addItem(e)
            self._markers.append(e)

    def marker_count(self) -> int:
        return len(self._markers)

    def wheelEvent(self, event: QWheelEvent) -> None:
        f = 1.25 if event.angleDelta().y() > 0 else 0.8
        self.scale(f, f)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self._press = event.position()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        super().mouseReleaseEvent(event)
        if self._press is None or event.button() != Qt.MouseButton.LeftButton:
            return
        moved = (event.position() - self._press).manhattanLength()
        self._press = None
        if moved < 5:
            p = self.mapToScene(event.position().toPoint())
            self.clicked.emit(p.x(), p.y())
