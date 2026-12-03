"""
The video view of the Qt spike: a QGraphicsView drawn with OpenGL.

Scene coordinates are frame pixels: the picture item sits at (0, 0) unscaled, and the view's
transform does all zooming and panning on the GPU. Overlays are children of the picture item, so
they stay on the same frame pixels at any zoom without coordinate code of their own.
"""

import math
import os

import numpy as np
from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QCursor, QImage, QPainter, QPen, QPixmap
from PySide6.QtOpenGLWidgets import QOpenGLWidget
from PySide6.QtWidgets import (QGraphicsPixmapItem, QGraphicsScene, QGraphicsView, QWidget)

from . import settings as app_settings
from .tracked_object import OutlineItem

MAX_ZOOM = 50.0  # Times the fitted size, as in the Tk app


# "cpu" draws without OpenGL. Tests use it: Qt cannot capture an OpenGL view on macOS (grab() gives
# a black or garbage picture), and the offscreen platform (no window) has no OpenGL at all.
VIEWPORT = os.environ.get("PHYSTRACK_QT_VIEWPORT", "gl")

TOOL_NONE, TOOL_CLICK, TOOL_BOX, TOOL_CIRCLE, TOOL_AUTO = "none", "click", "box", "circle", "auto"
TOOL_MOVE = "move"   # A drag anywhere on the picture moves the selected object (dragged)
KIND = {TOOL_BOX: "box", TOOL_CIRCLE: "circle", TOOL_AUTO: "auto"}
TOOL_POINT = "point"   # A click puts the selected object there; its outline (ghost) follows the mouse


def _new_viewport() -> QWidget:
    """GPU drawing: about 9 ms a frame, vs about 26 ms on CPU. OpenGL smooths an edge only when a pixel has
    several samples (the Settings' upscaled rendering); the CPU always smooths, so it needs none."""
    if VIEWPORT == "cpu":
        return QWidget()
    widget = QOpenGLWidget()
    form = widget.format()
    form.setSamples(app_settings.shared().get("upscale"))   # Fixed once it is shown; the card may give fewer
    widget.setFormat(form)
    return widget


class VideoView(QGraphicsView):
    clicked = Signal(QPointF)     # A click on the picture for TOOL_CLICK, in frame pixels
    point_marked = Signal(QRectF)  # A click for TOOL_POINT: the ghost's box there, in frame pixels
    box_drawn = Signal(QRectF, str)   # A box dragged out for a marking tool, in frame pixels, and its kind:
                                      # "box", "circle" (the box is its bounding square) or "auto"
    tool_changed = Signal(str)     # The tool waiting for the mouse (TOOL_NONE: none)
    zoom_changed = Signal(float)  # Zoom relative to the fitted size
    dragged = Signal(QPointF, QPointF, bool)  # TOOL_MOVE: where the drag started and where it is now,
                                              # in frame pixels, and whether it has ended

    def __init__(self) -> None:
        super().__init__()
        self.setViewport(_new_viewport())
        app_settings.shared().changed.connect(self._setting_changed)
        self.setScene(QGraphicsScene(self))
        self.setBackgroundBrush(QColor("#4d535c"))
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setFrameShape(QGraphicsView.Shape.NoFrame)

        self.picture = QGraphicsPixmapItem()
        self.picture.setShapeMode(QGraphicsPixmapItem.ShapeMode.BoundingRectShape)
        self.scene().addItem(self.picture)
        self._current_frame: np.ndarray | None = None
        self._current_frame_index: int | None = None
        self._following = False                    # Follow mode: the view is centred on an object
        self._follow_point: QPointF | None = None  # ...last seen here (picture pixels)
        self._fitted = True    # Follows the window's size until the user zooms
        self.tool = TOOL_NONE
        self._box_start: QPointF | None = None
        self._rubber: QGraphicsRectItem | None = None
        self._move_start: QPointF | None = None
        self.ghost: OutlineItem | None = None   # TOOL_POINT: the object's outline, around the mouse

    def _setting_changed(self, key: str) -> None:
        if key == "upscale" and VIEWPORT != "cpu":
            self.setViewport(_new_viewport())   # Qt deletes the old one
            self.set_tool(self.tool)            # The cursor was the old one's

    # --- Picture ---------------------------------------------------------------------------------
    def show_frame(self, frame: np.ndarray, index: int | None = None) -> None:
        """Shows a BGR frame. The first one (or a new size) also fits the view to it."""
        self._current_frame = np.array(frame, copy=True)
        self._current_frame_index = index
        h, w = frame.shape[:2]
        image = QImage(frame.data, w, h, frame.strides[0], QImage.Format.Format_BGR888)
        new_size = self.picture.pixmap().size().toTuple() != (w, h)
        self.picture.setPixmap(QPixmap.fromImage(image))  # Copies, so frame may be reused after
        if new_size:
            self.scene().setSceneRect(self.picture.boundingRect())
            self._follow_point = None
            self.fit()

    @property
    def current_frame(self) -> np.ndarray | None:
        """The BGR pixels most recently handed to the view, independent of its OpenGL viewport."""
        return self._current_frame

    @property
    def current_frame_index(self) -> int | None:
        """The index associated with the pixels most recently handed to the view."""
        return self._current_frame_index

    # --- Zoom and pan ----------------------------------------------------------------------------
    def fit(self) -> None:
        """The whole picture in the view (double-click, or a new video)."""
        if self.picture.pixmap().isNull():
            return
        self.fitInView(self.picture, Qt.AspectRatioMode.KeepAspectRatio)
        self._fitted = True
        self._update_sharpness()
        self._refollow()

    def _fit_scale(self) -> float:
        rect = self.picture.boundingRect()
        if rect.isEmpty():
            return 1.0
        return min(self.viewport().width() / rect.width(), self.viewport().height() / rect.height())

    def zoom(self) -> float:
        return self.transform().m11() / self._fit_scale()

    def zoom_by(self, factor: float) -> None:
        current = self.zoom()
        factor = max(1.0, min(MAX_ZOOM, current * factor)) / current
        if abs(factor - 1) < 1e-6:
            return
        self.scale(factor, factor)
        self._fitted = self.zoom() <= 1.0001
        self._update_sharpness()
        self._refollow()
        self._ghost_to_mouse()

    # --- Follow: the view keeps a point of the picture in its middle -----------------------------
    def set_following(self, on: bool) -> None:
        """While following, the view can scroll past the picture's edges (so an object near one can be
        in the middle), without scroll bars."""
        self._following = on
        self._follow_point = None
        policy = Qt.ScrollBarPolicy.ScrollBarAlwaysOff if on else Qt.ScrollBarPolicy.ScrollBarAsNeeded
        self.setHorizontalScrollBarPolicy(policy)
        self.setVerticalScrollBarPolicy(policy)
        if not on:
            self.setSceneRect(QRectF())   # The scene's own again
            if self._fitted:
                self.fit()

    def follow(self, point: QPointF) -> None:
        self._follow_point = QPointF(point)
        self._refollow()

    def _refollow(self) -> None:
        if not self._following or self._follow_point is None:
            return
        # Half a view of room on every side, at the zoom now
        scale = self.transform().m11() or 1.0
        mx, my = self.viewport().width() / scale, self.viewport().height() / scale
        room = self.picture.boundingRect().adjusted(-mx, -my, mx, my)
        if self.sceneRect() != room:
            self.setSceneRect(room)
        self.centerOn(self.picture.mapToScene(self._follow_point))
        self._ghost_to_mouse()   # The picture moved under the mouse

    def _update_sharpness(self) -> None:
        """Enlarged pixels stay sharp (as in the Tk app); a shrunk picture is smoothed."""
        enlarged = self.transform().m11() * self.devicePixelRatioF() > 1
        self.picture.setTransformationMode(Qt.TransformationMode.FastTransformation if enlarged
                                           else Qt.TransformationMode.SmoothTransformation)
        self.zoom_changed.emit(self.zoom())

    def wheelEvent(self, event) -> None:
        # Cmd (Ctrl on other systems) + scroll zooms; plain scroll pans, as on a trackpad
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.zoom_by(1.0015 ** event.angleDelta().y())
        else:
            super().wheelEvent(event)
        self._ghost_to_mouse(event.position().toPoint())   # The picture moved under the mouse

    def viewportEvent(self, event) -> bool:
        if event.type() == QEvent.Type.NativeGesture and \
                event.gestureType() == Qt.NativeGestureType.ZoomNativeGesture:
            self.zoom_by(1 + event.value())  # Trackpad pinch
            return True
        if event.type() == QEvent.Type.Leave and self.ghost is not None:
            self.ghost.hide()
        return super().viewportEvent(event)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self._fitted:
            self.fit()
        else:
            self._refollow()

    def mouseDoubleClickEvent(self, event) -> None:
        if self.tool == TOOL_POINT:   # Quick clicks, one per frame: each second one comes as a double-click
            self.mousePressEvent(event)
            return
        if self.itemAt(event.position().toPoint()) in (self.picture, None):
            self.fit()
        else:
            super().mouseDoubleClickEvent(event)

    # --- Tools: a click, or a box dragged out --------------------------------------------------
    def set_tool(self, tool: str) -> None:
        """While a tool waits for the mouse, dragging does not pan the picture."""
        if tool != TOOL_POINT and self.ghost is not None:
            self.scene().removeItem(self.ghost)
            self.ghost = None
        self.tool = tool
        on = tool != TOOL_NONE
        self.setDragMode(QGraphicsView.DragMode.NoDrag if on else
                         QGraphicsView.DragMode.ScrollHandDrag)
        self.viewport().setCursor(Qt.CursorShape.SizeAllCursor if tool == TOOL_MOVE else
                                  Qt.CursorShape.CrossCursor if on else Qt.CursorShape.OpenHandCursor)
        self.tool_changed.emit(tool)

    def start_point(self, ghost: OutlineItem) -> None:
        """TOOL_POINT: `ghost` (a child of the picture) stays centred on the mouse until a click."""
        self.set_tool(TOOL_NONE)   # An older ghost goes
        self.ghost = ghost
        self.set_tool(TOOL_POINT)
        self._ghost_to_mouse()

    def _ghost_to_mouse(self, pos=None) -> None:
        """Centres the ghost on the mouse (`pos`, in the viewport); hidden when that is off the picture."""
        if self.ghost is None:
            return
        self.viewport().setMouseTracking(True)   # Moves without a button held (a new viewport may have it off)
        if pos is None:
            pos = self.viewport().mapFromGlobal(QCursor.pos())
        point = self.picture.mapFromScene(self.mapToScene(pos))
        box = self.ghost.rect()
        box.moveCenter(point)
        self.ghost.setRect(box)
        self.ghost.setVisible(self.viewport().rect().contains(pos) and self.picture.contains(point))

    def resize_ghost(self, pixels: float) -> None:
        """Its half-width by `pixels` about its centre, keeping its shape."""
        r = self.ghost.rect()
        k = max(2.0, r.width() / 2 + pixels) / (r.width() / 2)
        box = QRectF(0, 0, r.width() * k, r.height() * k)
        box.moveCenter(r.center())
        self.ghost.setRect(box)

    def _frame_point(self, event) -> QPointF:
        return self.picture.mapFromScene(self.mapToScene(event.position().toPoint()))

    def mousePressEvent(self, event) -> None:
        if self.tool != TOOL_NONE and event.button() == Qt.MouseButton.LeftButton:
            point = self._frame_point(event)
            if self.tool == TOOL_MOVE and getattr(self.itemAt(event.position().toPoint()), "is_handle", False):
                super().mousePressEvent(event)   # The size handle is dragged as itself
                return
            if self.picture.contains(point):
                if self.tool == TOOL_MOVE:
                    self._move_start = point
                    self.dragged.emit(point, point, False)
                elif self.tool == TOOL_POINT:
                    self._ghost_to_mouse(event.position().toPoint())
                    self.point_marked.emit(self.ghost.rect())
                elif self.tool == TOOL_CLICK:
                    self.clicked.emit(point)
                else:
                    self._box_start = point
                    self._rubber = OutlineItem(QRectF(point, point), self.picture,
                                               circle=self.tool == TOOL_CIRCLE)
                    pen = QPen(QColor("#ffd400"), 2, Qt.PenStyle.DashLine)
                    pen.setCosmetic(True)
                    self._rubber.setPen(pen)
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._move_start is not None:
            self.dragged.emit(self._move_start, self._frame_point(event), False)
            return
        if self._rubber is not None:
            self._rubber.setRect(self._box_rect(event))
            return
        if self.ghost is not None:
            self._ghost_to_mouse(event.position().toPoint())
            return   # The items under the mouse would put their own cursors in place of the cross
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._move_start is not None:
            start, self._move_start = self._move_start, None
            self.dragged.emit(start, self._frame_point(event), True)
            return
        if self._rubber is not None:
            rect = self._box_rect(event)
            start, tool = self._box_start, self.tool
            self.scene().removeItem(self._rubber)
            self._rubber = self._box_start = None
            if rect.width() >= 4 and rect.height() >= 4:
                self.box_drawn.emit(rect, KIND[tool])
            elif tool == TOOL_AUTO:  # A click alone: a box of a typical object's size around it
                self.box_drawn.emit(self._default_box(start), KIND[tool])
            return
        super().mouseReleaseEvent(event)

    def _default_box(self, centre: QPointF) -> QRectF:
        half = 0.08 * min(self.picture.boundingRect().width(), self.picture.boundingRect().height())
        box = QRectF(centre.x() - half, centre.y() - half, 2 * half, 2 * half)
        return box.intersected(self.picture.boundingRect())

    def _box_rect(self, event) -> QRectF:
        """The dragged box, kept inside the picture. A circle is dragged corner to corner, as a box is,
        and is the circle inscribed in the square that the drag makes: the square's side is the drag's
        longer side, grown from the press point in the drag's direction, and shrunk if it would leave
        the picture."""
        if self.tool == TOOL_CIRCLE:
            a = self._box_start
            p = self._frame_point(event)
            picture = self.picture.boundingRect()
            right, down = p.x() >= a.x(), p.y() >= a.y()
            room_x = picture.right() - a.x() if right else a.x() - picture.left()
            room_y = picture.bottom() - a.y() if down else a.y() - picture.top()
            side = min(max(abs(p.x() - a.x()), abs(p.y() - a.y())), room_x, room_y)
            x = a.x() if right else a.x() - side
            y = a.y() if down else a.y() - side
            return QRectF(x, y, side, side)
        rect = QRectF(self._box_start, self._frame_point(event)).normalized()
        return rect.intersected(self.picture.boundingRect())
