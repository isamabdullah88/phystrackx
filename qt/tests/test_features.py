"""
The ruler's uncertainty and the points' error, the settings that go with them, deleting a point and
undoing it, following an object, its trail, the sidebar, the thread limit, the motion blur option, the marked-size
fit, and the frame strip.

    ~/.venvs/phystrackx-qt/bin/python tests/test_features.py      (PHYSTRACK_QT_SHOW=1 to watch)
"""

import math
import os
import tempfile

import harness as h  # noqa: F401  (sets up Qt before PySide6 is imported)

os.environ["PHYSTRACK_QT_HOME"] = tempfile.mkdtemp()   # Its own settings file

import cv2  # noqa: E402
import numpy as np  # noqa: E402
from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, Qt  # noqa: E402
from PySide6.QtGui import QKeySequence, QMouseEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

from core import PixelRect, threads  # noqa: E402
from core import fit as fitting  # noqa: E402
from core.units import parse_length_uncertainty  # noqa: E402
from phystrack_qt import keybinds, settings, settings_dialog, video_view  # noqa: E402
from phystrack_qt.frame_strip import StripDialog, is_row, valid  # noqa: E402
from phystrack_qt.measure import derivative, derivative_gain, total_error  # noqa: E402
from phystrack_qt.parent_imports import import_light  # noqa: E402
from phystrack_qt.track_methods import BY_KEY, TrackDialog, engine_settings  # noqa: E402
from test_tracking import RADIUS, ball_path, drag, make_clip  # noqa: E402

cliptrack = import_light("experiments.rigid.cliptrack")
ringfit = import_light("experiments.rigid.ringfit")


def test_lengths() -> None:
    for text in ("58.42 ± 0.25 cm", "58.42+/-0.25 cm", "58.42 + / - 0.25 cm", "58.42 +- 0.25cm", "58.42 cm ± 0.25 cm"):
        got = parse_length_uncertainty(text)
        h.check(f"{text!r} is read", got == (58.42, 0.25, "cm"), str(got))
    h.check("a length without an error has none", parse_length_uncertainty("50 cm") == (50.0, 0.0, "cm"))
    for text in ("58 ± -1 cm", "58 cm ± 2 mm", "58 ±", "± 2 cm", "0 ± 1 cm", "5 ± 1 ± 1 cm"):
        try:
            h.check(f"{text!r} is refused", False, str(parse_length_uncertainty(text)))
        except ValueError:
            h.check(f"{text!r} is refused", True)


def test_errors() -> None:
    t = np.arange(200) / 30
    rng = np.random.default_rng(0)
    for order in (1, 2):
        noisy = np.array([derivative(derivative(y, t), t) if order == 2 else derivative(y, t)
                          for y in rng.normal(0, 0.1, (3000, len(t)))])
        ratio = noisy.std(axis=0) / (0.1 * derivative_gain(t, order))
        h.check(f"the error of derivative {order} is what noise gives", 0.9 < ratio.min() and ratio.max() < 1.1,
                f"{ratio.min():.3f}..{ratio.max():.3f}")
    h.check("point and scale errors add in quadrature",
            np.allclose(total_error([0.0, -10.0], 0.3, 0.04), [0.3, 0.5]))
    y = 5 + 10 * np.exp(-0.1 * t) * np.cos(6 * t) + rng.normal(0, 0.05, len(t))
    fit = fitting.fit_model(t, y, "damped")
    with_scale = fitting.with_measurement_errors(fit, t, y, 0.0, 0.01)
    h.check("the scale's error goes into the amplitude, not the period",
            math.isclose(with_scale.errors["A"], math.hypot(fit.errors["A"], 0.01 * fit.params["A"])) and
            with_scale.period_err == fit.period_err)
    noisier = fitting.with_measurement_errors(fit, t, y, 0.5, 0.0)
    h.check("a point error above the scatter grows the period's error", noisier.period_err > 5 * fit.period_err)
    h.check("one below it changes nothing",
            fitting.with_measurement_errors(fit, t, y, 0.001, 0.0).period_err == fit.period_err)


def test_settings_window() -> None:
    s = settings.shared()
    d = settings_dialog.SettingsDialog()
    h.check("the default fit is auto, and every model can be picked",
            d.default_fit.currentData() == "auto" and d.default_fit.count() == 1 + len(fitting.MODELS))
    h.check("auto is the app's own model", settings.default_model() == fitting.DEFAULT_MODEL)
    d.default_fit.setCurrentIndex(d.default_fit.findData("drag"))
    d.default_fit.activated.emit(d.default_fit.currentIndex())
    h.check("a picked model is the one plots start with", settings.default_model() == "drag")
    s.set("default_fit", "auto")
    h.check("the window follows a change made elsewhere", d.default_fit.currentData() == "auto")
    d.ruler_opacity.setValue(40)
    d.point_error.setValue(1.25)
    d.max_threads.setValue(1)
    h.check("opacity, point error and threads are kept", s.get("ruler_opacity") == 40
            and s.get("point_error_px") == 1.25 and s.get("max_threads") == 1)
    h.check("the next run reads them back", settings.Settings().get("point_error_px") == 1.25)
    for key in ("ruler_opacity", "point_error_px", "max_threads"):
        s.set(key, settings.DEFAULTS[key])
    d.deleteLater()


def test_keybinds() -> None:
    w = h.window()
    d = settings_dialog.SettingsDialog()
    h.check("the Keys page lists every key", set(d.key_edits) == {b.id for b in keybinds.BINDS})
    main = [keybinds.sequence(b.id).toString() for b in keybinds.BINDS if b.scope == "main"]
    h.check("no two defaults are the same", len(set(main)) == len(main) and all(main))
    d.show()
    QTest.keyClick(d.key_edits["sidebar"], Qt.Key.Key_K)
    h.pump(timeout=0.2)
    h.check("a key pressed in a box is the new key, and the button shows it",
            settings.shared().get("keybinds") == {"sidebar": "K"} and w.sidebar_btn.key == "k", w.sidebar_btn.key)
    w.activateWindow()
    h.pump(timeout=0.1)
    QTest.keyClick(w, Qt.Key.Key_B)
    h.check("the old key does nothing", not w.object_dock.isHidden())
    QTest.keyClick(w, Qt.Key.Key_K)
    h.check("the new key works in a window already open", w.object_dock.isHidden())
    d.key_edits["sidebar"].setKeySequence(QKeySequence("T"))
    h.check("a key in use is refused, and said", "Track" in d.key_message.text()
            and d.key_edits["sidebar"].keySequence().toString() == "K", d.key_message.text())
    d.key_edits["undo"].setKeySequence(QKeySequence("Ctrl+U"))
    h.check("a menu item's key changes too", w.undo_action.shortcut().toString() == "Ctrl+U")
    d.key_edits["trail"].clear()
    h.check("a key can be taken away", w.trail_btn.key == "" and keybinds.sequence("trail").isEmpty())
    h.check("the next run reads them back", settings.Settings().get("keybinds") ==
            {"sidebar": "K", "undo": "Ctrl+U", "trail": ""})
    d.reset_keys_btn.click()
    h.check("Reset puts them all back", w.sidebar_btn.key == "b" and w.undo_action.shortcut().toString() == "Ctrl+Z"
            and w.trail_btn.key == "l" and d.key_edits["sidebar"].keySequence().toString() == "B")
    d.close()
    d.deleteLater()
    w._dirty = False
    w.close()


def test_window() -> None:
    w = h.window()
    w.load_video(make_clip())
    h.pump(lambda: w.source.has_proxy, 60)
    w.start_ruler()
    h.pump(timeout=0.5)
    h.check("placing the ruler can be undone and redone", w.undo() and w.ruler is None and w.redo()
            and w.ruler is not None)
    w.start_ruler()
    w.ruler.set_ends(QPointF(20, 20), QPointF(20, 220))
    w.ruler.set_length(58.42, "cm", 0.25)
    point, scale = w.measurement_errors()
    h.check("the label shows the error", "58.42 ± 0.25 cm" in w.ruler.label_text(), w.ruler.label_text())
    h.check("the errors come from the settings and the ruler", math.isclose(point, 0.5 * 58.42 / 200) and
            math.isclose(scale, math.hypot(0.25 / 58.42, math.sqrt(2) * 0.5 / 200)), f"{point} {scale}")

    pad = RADIUS + 6
    x0, y0 = ball_path(5)
    w.seek.setValue(5)
    h.pump(timeout=0.1)
    w.start_mark()
    drag(w.view, (x0 - pad, y0 - pad), (x0 + pad, y0 + pad))
    w._cancel_tool()
    h.check("Delete Point is grayed out before tracking", not w.delete_point_btn.isEnabled())
    w.start_track("blob")
    h.check("the track finishes", h.pump(lambda: w.job is None, 90))
    obj = w.objects[0]
    sizes = {(round(b[2], 6), round(b[3], 6)) for b in obj.boxes.values() if b is not None}
    h.check("the selection keeps its size", len(sizes) == 1, str(sizes))

    # Delete two points, then undo both, latest first
    kept = {f: obj.boxes[f] for f in (30, 31)}
    for frame in kept:
        w.seek.setValue(frame)
        h.pump(timeout=0.1)
        h.check(f"Delete Point can be used on frame {frame}", w.delete_point_btn.isEnabled())
        QTest.keyClick(w, Qt.Key.Key_Delete)
        h.check(f"frame {frame}'s point is gone", obj.boxes.get(frame) is None)
    h.check("and the button is grayed out there", not w.delete_point_btn.isEnabled())
    QTest.keyClick(w, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    h.pump(timeout=0.1)
    now = w.objects[0].boxes
    h.check("undo brings the last one back, on its frame", now.get(31) is not None and now.get(30) is None
            and w.seek.value() == 31, f"frame {w.seek.value()}")
    QTest.keyClick(w, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    h.pump(timeout=0.1)
    now = w.objects[0].boxes
    h.check("undo again brings the other back", all(np.allclose(now[f], b) for f, b in kept.items())
            and w.seek.value() == 30, f"frame {w.seek.value()}")

    # Redo, latest undone first; a save in between keeps it, a new change ends it
    ctrl, shift = Qt.KeyboardModifier.ControlModifier, Qt.KeyboardModifier.ShiftModifier
    edit = [a for a in w.menuBar().actions() if a.text() == "Edit"][0].menu()
    h.check("the Edit menu has Undo and Redo, with their keys",
            [(a.text(), a.shortcut().toString()) for a in edit.actions()] ==
            [("Undo", "Ctrl+Z"), ("Redo", "Ctrl+Shift+Z")])
    w.history.log("export_csv", "Exported test.csv", {})
    QTest.keyClick(w, Qt.Key.Key_Z, ctrl | shift)
    h.pump(timeout=0.1)
    now = w.objects[0].boxes
    h.check("redo deletes the first point again, on its frame", now.get(30) is None and now.get(31) is not None
            and w.seek.value() == 30, f"frame {w.seek.value()}")
    w.redo_action.trigger()
    h.pump(timeout=0.1)
    now = w.objects[0].boxes
    h.check("redo again, from the menu, deletes the other", now.get(30) is None and now.get(31) is None)
    h.check("then there is nothing to redo", not w.redo())
    w.undo_action.trigger()
    w.undo_action.trigger()
    h.pump(timeout=0.1)
    now = w.objects[0].boxes
    h.check("what was redone can be undone", now.get(30) is not None and now.get(31) is not None)
    edit.aboutToShow.emit()
    h.check("the open menu offers Redo", w.redo_action.isEnabled())
    edit.aboutToHide.emit()
    w.trail_btn.click()
    h.pump(timeout=0.5)
    edit.aboutToShow.emit()
    h.check("after a new change, Redo is grayed out in the menu", not w.redo_action.isEnabled()
            and w.undo_action.isEnabled())
    edit.aboutToHide.emit()
    h.check("and does nothing", not w.redo() and w.objects[0].boxes.get(31) is not None)
    w.trail_btn.click()

    # Mark Point: the outline follows the mouse, a click puts the object there, and Track goes on from it
    def view_pos(x: float, y: float) -> QPoint:
        return w.view.mapFromScene(w.view.picture.mapToScene(QPointF(x, y)))

    o, vp = w.objects[0], w.view.viewport()
    h.check("Mark Point can replace a point too", w.mark_point_btn.isEnabled() and o.boxes[w.seek.value()] is not None)
    w.seek.setValue(60)
    h.pump(timeout=0.1)
    old = o.boxes[60]
    w.delete_point_btn.click()
    h.check("after a deletion it can be used", w.mark_point_btn.isEnabled())
    QTest.keyClick(w, Qt.Key.Key_X)
    x, y = ball_path(60)
    QTest.mouseMove(vp, view_pos(x - 60, y - 40))
    h.pump(timeout=0.05)
    QTest.mouseMove(vp, view_pos(x, y))
    h.pump(timeout=0.05)
    g = w.view.ghost
    c = g.rect().center() if g else QPointF()
    h.check("the object's outline is around the mouse, at its size", g is not None and g.isVisible() and
            math.hypot(c.x() - x, c.y() - y) < 2 and abs(g.rect().width() - old[2]) < 1e-6, f"{c} {x} {y}")
    QTest.keyClick(w, Qt.Key.Key_BracketRight)
    h.check("] makes it bigger", abs(g.rect().width() - old[2] - 2) < 1e-6)
    QTest.keyClick(w, Qt.Key.Key_BracketLeft)
    QTest.keyClick(w, Qt.Key.Key_Escape)
    h.check("Escape cancels it", w.view.ghost is None and o.boxes[60] is None)
    w.mark_point_btn.click()
    w.seek.setValue(61)
    h.pump(timeout=0.1)
    h.check("another frame keeps the mode on", w.view.ghost is not None and w.mark_point_btn.isChecked())
    w.mark_point_btn.click()
    h.check("the button again ends it", w.view.ghost is None and not w.mark_point_btn.isChecked())

    # Clicking through: a point per click (replaced or new), each on the next frame; quick clicks come as
    # double-clicks, which must not fit the view
    w.view.zoom_by(2)
    w.view.centerOn(w.view.picture.mapToScene(QPointF(x, y)))
    zoom, was = w.view.zoom(), dict(o.boxes)
    w.seek.setValue(58)
    h.pump(timeout=0.1)
    w.mark_point_btn.click()
    at = {}
    for i, frame in enumerate((58, 59, 60, 61)):
        px, py = ball_path(frame)
        at[frame] = (px + 4, py - 3)
        if i % 2:   # As Qt sends it (QTest.mouseDClick would send a press of its own first)
            pos = QPointF(view_pos(*at[frame]))
            event = QMouseEvent(QEvent.Type.MouseButtonDblClick, pos, vp.mapToGlobal(pos), Qt.MouseButton.LeftButton,
                                Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
            QApplication.sendEvent(vp, event)
        else:
            QTest.mouseClick(vp, Qt.MouseButton.LeftButton, pos=view_pos(*at[frame]))
        h.check(f"a click on frame {frame} goes on to the next", w.seek.value() == frame + 1
                and w.view.current_frame_index == frame + 1 and w.view.ghost is not None)
    h.check("each point is where it was clicked, the others as they were",
            all(math.hypot(o.centre(f)[0] - p[0], o.centre(f)[1] - p[1]) < 2 for f, p in at.items())
            and all(o.boxes[f] == b for f, b in was.items() if f not in at) and w.view.zoom() == zoom)
    w.undo()
    o = w.objects[0]
    h.check("undo takes the last click back, on its frame, still marking", o.boxes[61] == was[61]
            and o.centre(60) is not None and w.seek.value() == 61 and w.view.ghost is not None)
    w.seek.setValue(w.seek.maximum())
    h.pump(timeout=0.1)
    QTest.mouseClick(vp, Qt.MouseButton.LeftButton, pos=view_pos(x, y))
    h.check("on the last frame the mode ends", w.view.ghost is None and not w.mark_point_btn.isChecked()
            and w.seek.value() == w.seek.maximum())
    for _ in range(4):   # The last frame's, and frames 60, 59 and 58
        w.undo()
    w.view.fit()
    o = w.objects[0]
    h.check("all of it can be undone, a click at a time", o.boxes == was)

    # Track on the deleted frame, come to from far away: not from the hidden box's old place
    w.seek.setValue(10)
    h.pump(timeout=0.1)
    w.seek.setValue(60)
    h.pump(timeout=0.1)
    before = dict(o.boxes)
    w.track_btn.click()
    h.check("Track asks for the point first", w.job is None and w.view.ghost is not None and o.boxes == before,
            w.statusBar().currentMessage())
    w.start_track("blob")
    h.check("and a run from code does not start without one", w.job is None and o.boxes == before)
    QTest.mouseClick(vp, Qt.MouseButton.LeftButton, pos=view_pos(x, y))
    h.pump(timeout=0.1)
    c = o.centre(60) or (0, 0)
    h.check("a click puts the object there", math.hypot(c[0] - x, c[1] - y) < 2 and o.rect.isVisible()
            and w.view.ghost is None, f"{c}")
    h.check("for Track, the frame stays", w.seek.value() == 60)
    h.check("undo takes it away, redo puts it back, on its frame", w.undo() and w.objects[0].boxes[60] is None
            and w.redo() and w.objects[0].boxes[60] is not None and w.seek.value() == 60)
    h.pump(timeout=0.1)
    w.start_track("blob")
    h.check("Track goes on from it", w.job is not None and h.pump(lambda: w.job is None, 60))
    o = w.objects[0]
    off = [math.hypot(o.centre(f)[0] - ball_path(f)[0], o.centre(f)[1] - ball_path(f)[1]) for f in o.boxes if o.centre(f)]
    h.check("and follows the ball, all of the track kept", max(off) < 3 and len(off) == len(before), f"{max(off):.1f} px")

    # Follow, trail, sidebar
    w.view.zoom_by(3)
    w.follow_btn.click()
    off = []
    for frame in (20, 50, 70):
        w.seek.setValue(frame)
        h.pump(timeout=0.1)
        centre = w.objects[0].centre(frame)
        middle = w.view.mapToScene(w.view.viewport().rect().center())
        off.append(math.hypot(middle.x() - centre[0], middle.y() - centre[1]))
    h.check("Follow keeps the object in the middle", max(off) < 2, str(off))
    w.follow_btn.click()
    w.trail_btn.click()
    h.check("the trail can be hidden", not w.objects[0].trail_shown)
    w.trail_btn.click()
    h.check("and shown", w.objects[0].trail_shown)
    QTest.keyClick(w, Qt.Key.Key_B)
    h.check("b hides the sidebar", w.object_dock.isHidden() and w.history_dock.isHidden() and w.assistant_dock.isHidden())
    QTest.keyClick(w, Qt.Key.Key_B)
    h.check("and shows it", not w.object_dock.isHidden())

    # Its edge dragged: narrow, then all the way to the right
    def drag_edge(to_x: int) -> None:
        y = w.object_dock.geometry().center().y()
        edge = QPoint((w.centralWidget().geometry().right() + w.object_dock.x()) // 2, y)
        QTest.mousePress(w, Qt.MouseButton.LeftButton, pos=edge)
        for x in (edge.x() + 10, to_x - 5, to_x):
            QTest.mouseMove(w, QPoint(x, y))
            h.pump(timeout=0.05)
        QTest.mouseRelease(w, Qt.MouseButton.LeftButton, pos=QPoint(to_x, y))
        h.pump(timeout=0.2)

    h.check("the sidebar starts wide enough for its texts", w.object_dock.width() >=
            w.assistant_panel.layout().minimumSize().width() - 40, f"{w.object_dock.width()} px")
    drag_edge(w.width() - 80)
    h.check("the sidebar can be made narrow", not w.object_dock.isHidden() and w.object_dock.width() < 100,
            f"{w.object_dock.width()} px")
    drag_edge(w.width() - 250)
    wide = w.object_dock.width()
    drag_edge(w.width() - 3)
    h.check("dragged all the way to the right, it is hidden", w.object_dock.isHidden() and w.assistant_dock.isHidden()
            and w.sidebar_btn.text() == "Show Sidebar")
    w.sidebar_btn.click()
    h.pump(timeout=0.2)
    h.check("and comes back as wide as it was", not w.object_dock.isHidden() and abs(w.object_dock.width() - wide) < 5,
            f"{w.object_dock.width()} px, was {wide}")

    # The Display page's settings reach what is drawn
    s, o = settings.shared(), w.objects[0]
    d = settings_dialog.SettingsDialog()
    h.check("the Display page has every opacity and colour", set(d.opacities) | set(d.colours) == set(settings.LOOKS))
    d.opacities["trail_opacity"].setValue(30)
    s.set("trail_color", "#112233")
    h.check("trail: opacity and colour, the object's own kept", abs(o.travelled.opacity() - 0.3) < 1e-6
            and o.travelled.pen().color().name() == "#112233" and o.color == o.own_color and o.rect.opacity() == 1)
    s.set("object_color", "#445566")
    s.set("object_opacity", 50)
    h.check("object: opacity and colour", o.rect.pen().color().name() == "#445566" and o.marker.opacity() == 0.5)
    w._place_axes(QPointF(100, 100))
    s.set("axes_opacity", 40)
    s.set("axis_x_color", "#0000ff")
    h.check("axes: opacity and colour", abs(w.axes.opacity() - 0.4) < 1e-6
            and w.axes.handle.brush().color().name() == "#0000ff" and d.colours["axis_x_color"].text() == "#0000ff")
    w.ruler.set_editable(False)
    s.set("ruler_color", "#ff0000")
    p = w.ruler.p1.toPoint()
    at = (slice(p.y() + 20, p.y() + 90), slice(p.x() - 1, p.x() + 2))
    solid = h.render_picture(w.view)[at].astype(int)
    s.set("ruler_line_opacity", 0)
    s.set("ruler_opacity", 0)
    clear = h.render_picture(w.view)[at].astype(int)
    h.check("ruler: the line is drawn in its colour, and at 0 % is not drawn", np.abs(solid - clear).max() > 60)
    # Upscaled rendering: an OpenGL view (not shown: the tests draw on the CPU) is given the samples
    video_view.VIEWPORT = "gl"
    view = video_view.VideoView()
    off = view.viewport().format().samples()
    d.upscale.setCurrentIndex(d.upscale.findData(4))
    d.upscale.activated.emit(d.upscale.currentIndex())
    h.check("upscaled rendering: off at first, then 4 samples in the open view",
            off <= 0 and view.viewport().format().samples() == 4 and s.get("upscale") == 4, f"{off}")
    view.deleteLater()
    video_view.VIEWPORT = "cpu"
    d.reset_display_btn.click()
    h.check("Reset Display turns it off", s.get("upscale") == 0 and d.upscale.currentText() == "Off")
    h.check("Reset Display puts all back", all(s.get(k) == settings.DEFAULTS[k] for k in settings.LOOKS)
            and o.rect.pen().color().name() == o.own_color)
    d.deleteLater()
    w._dirty = False
    w.close()


def test_blur_option() -> None:
    method = BY_KEY["offline"]
    h.check("off by default", "blur_correction" not in engine_settings(method, {}))
    on = engine_settings(method, {"blur": True, "centre": False, "blur_shutter": 0.8})
    h.check("on: the two numbers go along, and it turns the centre pass on", on["blur_correction"] is True
            and on["blur_shutter"] == 0.8 and on["blur_min_px"] == 2.0 and on["ring_centre"] is True, str(on))
    d = TrackDialog(None, "offline", {}, 1, 100)
    h.check("the numbers are grayed out until it is ticked", not d.numbers["blur_shutter"].isEnabled())
    d.checks["blur"].setChecked(True)
    d.numbers["blur_shutter"].setValue(0.7)
    key, options = d.chosen()
    h.check("the dialog gives them back", d.numbers["blur_shutter"].isEnabled() and key == "offline"
            and options["blur"] is True and options["blur_shutter"] == 0.7, str(options))
    d.show()
    h.pump(timeout=0.1)
    h.check("the options are not squashed", min(c.height() for c in d.checks.values()) >= 15)
    QTest.keyClick(d, Qt.Key.Key_Return)
    h.check("Enter tracks", d.result() == d.DialogCode.Accepted)
    d.deleteLater()


def blurred_clip(shutter: float, n: int = 90) -> tuple:
    """A ball with an off-centre highlight bobbing fast, averaged over the open shutter."""
    r, rng = 15, np.random.default_rng(1)
    back = cv2.GaussianBlur(rng.normal(0, 1, (640, 200)).astype(np.float32), (0, 0), 6)
    back = 120 + 12 * back / back.std()
    yy, xx = np.mgrid[:640, :200].astype(np.float32)
    frames, truth = [], np.array([(100.0, 320 + 250 * math.cos(2 * math.pi * t / 40)) for t in range(n)])
    for t in range(n):
        total = np.zeros_like(back)
        for u in np.linspace(-0.5, 0.5, 25) * shutter:
            y = 320 + 250 * math.cos(2 * math.pi * (t + u) / 40)
            d = np.hypot(xx - 100, yy - y)
            ball = np.where(np.hypot(xx - 95, yy - y + 5) < 3.5, 255, 215 - 70 * np.clip(d / r, 0, 1) ** 2)
            a = np.clip(r + 0.5 - d, 0, 1)
            total += back * (1 - a) + ball * a
        frames.append(cv2.cvtColor(np.clip(total / 25 + rng.normal(0, 3, back.shape), 0, 255).astype(np.uint8),
                                   cv2.COLOR_GRAY2BGR))
    return frames, truth, r


def test_blur_and_threads() -> None:
    frames, truth, r = blurred_clip(0.5)
    x, y = truth[0]
    rect = PixelRect(int(x - r), int(y - r), 2 * r, 2 * r)
    values = dict(background_mix=1.0, selection_offset=True, ring_centre=True)
    blur = dict(values, blur_correction=True, blur_shutter=0.5, blur_min_px=2.0)

    def rms(out) -> float:
        return float(np.sqrt(np.mean(np.sum((out.centre - truth) ** 2, axis=1))))

    out, plain = cliptrack.track_frames(frames, rect, "offline", blur), cliptrack.track_frames(frames, rect, "offline", values)
    h.check("the motion blur correction puts the centre at mid-exposure", rms(out) < 1.0 and rms(out) < 0.5 * rms(plain),
            f"{rms(out):.2f} px rms, {rms(plain):.2f} without")
    before = threads.limit()
    try:
        threads.set_limit(1)
        one = cliptrack.track_frames(frames, rect, "offline", blur)
    finally:
        threads.set_limit(before)
    h.check("one thread gives the very same track", np.array_equal(one.centre, out.centre))


def shiny_clip(shutter: float, n: int = 150) -> tuple:
    """A small dark ball with strong highlights (a steel ball), swinging ever less in front of a lit tube,
    averaged over the open shutter."""
    r, rng = 12.0, np.random.default_rng(2)
    yy, xx = np.mgrid[:520, :160].astype(np.float32)
    back = 150 + 35 * np.exp(-((xx - 76) / 4) ** 2) - 25 * np.exp(-((xx - 98) / 2) ** 2)

    def place(u: float) -> float:
        return 260 + 190 * math.exp(-u / 60) * math.cos(2 * math.pi * u / 60)

    frames, truth = [], np.array([(82.0, place(t)) for t in range(n)])
    for t in range(n):
        total = np.zeros_like(back)
        for u in np.linspace(-0.5, 0.5, 25) * shutter:
            y = place(t + u)
            d = np.hypot(xx - 82, yy - y)
            ball = 55 + 60 * np.clip(d / r, 0, 1) ** 2
            ball = np.where(np.hypot(xx - 86, yy - y + 4) < 3.5, 255, ball)
            ball = np.where(np.hypot(xx - 79, yy - y + 5) < 2, 230, ball)
            a = np.clip(r + 0.5 - d, 0, 1)
            total += back * (1 - a) + ball * a
        frames.append(np.clip(total / 25 + rng.normal(0, 2, back.shape), 0, 255).astype(np.uint8))
    return frames, truth, r


def test_rim() -> None:
    """The marked-size fit: its checkbox, and that it and the shutter it measures are right."""
    method = BY_KEY["offline"]
    h.check("off by default: the first fit stays", "ring_rim" not in engine_settings(method, {}))
    on = engine_settings(method, {"rim": True, "centre": False})
    h.check("ticked: it goes along, with the centre pass", on.get("ring_rim") is True and on["ring_centre"] is True, str(on))
    d = TrackDialog(None, "offline", {}, 1, 100)
    h.check("the dialog has it, unticked", not d.checks["rim"].isChecked() and d.checks["rim"].isEnabled())
    d.checks["rim"].setChecked(True)
    d.checks["blur"].setChecked(True)
    h.check("the shutter starts at Measure", d.numbers["blur_shutter"].text() == "Measure"
            and d.chosen()[1]["rim"] is True and d.chosen()[1]["blur_shutter"] == 0, str(d.chosen()))
    d.deleteLater()

    rng = np.random.default_rng(0)
    for shutter in (0.5, 0.9):
        frames, truth, r = shiny_clip(shutter)
        start, status = truth + rng.normal(0, 2, truth.shape), np.ones(len(truth), int)

        def error(blur, rim: bool) -> tuple[float, float, float]:
            """(steady offset, scatter about it, radius): the steady part shifts the middle, not the motion."""
            got, radius, _ = ringfit.ring_refine(frames, start, status, r, None, 1, None, blur, 0, rim=rim)
            return float(np.hypot(*(got - truth).mean(axis=0))), float((got - truth).std(axis=0).max()), radius

        measured, seen = ringfit.measured_shutter, []
        ringfit.measured_shutter = lambda *a: seen.append(measured(*a)) or seen[-1]
        try:
            (rim, loose, radius), (old, old_loose, shrunk) = error((0.0, 2.0), True), error((0.5, 2.0), False)
        finally:
            ringfit.measured_shutter = measured
        h.check(f"shutter {shutter}: the circle keeps its size and the centre is the ball's", rim < 1.0 and loose < min(0.6, 0.5 * old_loose)
                and rim < 0.5 * old and abs(radius - r) < 0.15 * r + 0.1, f"{rim:.2f} px off, scatter {loose:.2f}, r {radius:.1f}; first fit {old:.2f} px, r {shrunk:.1f}")
        h.check("the shutter is measured from the clip", len(seen) == 1 and abs(seen[0] - shutter) <= 0.15, str(seen))
    empty = np.zeros((40, 2)) + 80
    same, _, share = ringfit.ring_refine([np.full((160, 160), 90, np.uint8)] * 40, empty, np.ones(40, int), 12.0,
                                         None, 1, None, (0.0, 2.0), 0, rim=True)
    h.check("with no ball to see, the track stays as it was", share == 0 and np.array_equal(same, empty), str(share))


def test_strip() -> None:
    frames, truth, r = shiny_clip(0.2)
    path = os.path.join(tempfile.mkdtemp(), "ball.mp4")
    out = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*"mp4v"), 30, (160, 520))
    for f in frames:
        out.write(cv2.cvtColor(f, cv2.COLOR_GRAY2BGR))
    out.release()
    w = h.window()
    h.check("no strip without a video", not w.strip_btn.isEnabled())
    w.load_video(path)
    h.pump(lambda: w.source.has_proxy, 60)
    d = w.show_strip()
    h.check("with nothing tracked it shows the whole picture over the whole video",
            (d.first.value(), d.last.value()) == (0, len(frames) - 1) and d.crop([]) == (0, 0, *w.source.size))
    d.reject()
    w._add_object(QRectF(truth[0][0] - r, truth[0][1] - r, 2 * r, 2 * r), "circle")
    obj = w.objects[0]
    for k, (x, y) in enumerate(truth):
        obj.add(k, (x - r, y - r, 2 * r, 2 * r))
    QTest.keyClick(w, Qt.Key.Key_H)
    h.pump(timeout=0.2)
    d = next((c for c in w.findChildren(StripDialog) if c.isVisible()), None)
    h.check("h opens it", d is not None)
    x, y, cw, ch = d.crop(truth)
    h.check("the crop holds the whole motion and is narrow", y <= truth[:, 1].min() - r and y + ch >= truth[:, 1].max() + r
            and cw < 120 and ch > 300, str((x, y, cw, ch)))
    h.check("it starts with a swing that can be seen (ten pictures a period or more)", d.last.value() <= 20 * 60 / 10 + 5,
            str(d.last.value()))
    for key, value in (("count", 5), ("scale", 100), ("gap", 3)):
        d.spins[key].setValue(value)
    d.label.setCurrentIndex(d.label.findData("none"))
    d.last.setValue(40)
    saved = d.save()
    image = cv2.imread(saved)
    h.check("saved next to the video, the pictures side by side", os.path.basename(saved) == "ball_strip.png"
            and image.shape == (ch, 5 * cw + 4 * 3, 3), f"{saved} {image.shape} {(cw, ch)}")
    x, y, cw, ch = d.crop(truth)
    # The ball is the dark disc in each picture, where the track has it on that picture's frame
    found = [image[int(truth[k][1] - y), int(i * (cw + 3) + truth[k][0] - x) - 4].mean() for i, k in enumerate((0, 10, 20, 30, 40))]
    h.check("each picture is its own frame", max(found) < 130, str(found))
    h.check("a second save does not overwrite it", os.path.basename(d.save()) == "ball_strip 2.png")
    h.check("the save is in the history", w.history.events[-1].op == "save_strip", w.history.events[-1].op)
    kept = settings.shared().get("frame_strip")
    h.check("its look is kept for the next one", kept["count"] == 5 and kept["gap"] == 3 and kept["label"] == "none", str(kept))
    d._reset()
    h.check("Reset puts it back", d.spins["count"].value() == 20 and settings.shared().get("frame_strip") == {})
    d.auto.setChecked(False)
    for spin, value in zip(d.crop_spins, (10, 20, 50, 60)):
        spin.setValue(value)
    d.draw()
    h.check("a crop of one's own", d.image.shape[0] == 45 and d.crop(truth) == (10, 20, 50, 60), str(d.image.shape))
    d.reject()
    h.check("a motion across stacks the pictures", not is_row([(0, 0), (90, 5)], "auto") and is_row([(0, 0), (5, 90)], "auto"))
    for bad in ({"count": 1}, {"count": "9"}, {"label": "x"}, {"gap_colour": "red"}, {"zzz": 1}, [], {"join": 1}):
        h.check(f"a bad saved look is refused: {bad}", not valid(bad))
    w._dirty = False
    w.close()


def test_nanotrack_rim() -> None:
    """NanoTrack's track moved to the ball's outline afterwards, with the rim and blur options."""
    frames, truth, r = shiny_clip(0.9, 90)
    path = os.path.join(tempfile.mkdtemp(), "fast.mp4")
    out = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*"mp4v"), 30, (160, 520))
    for f in frames:
        out.write(cv2.cvtColor(f, cv2.COLOR_GRAY2BGR))
    out.release()
    h.check("NanoTrack offers the centre options", {"centre", "rim", "blur"} <= set(BY_KEY["nanotrack"].options))
    w = h.window()
    w.load_video(path)
    h.pump(lambda: w.source.has_proxy, 60)
    w._add_object(QRectF(truth[0][0] - r, truth[0][1] - r, 2 * r, 2 * r), "circle")
    errors = {}
    for name, options in (("plain", {}), ("rim", {"rim": True, "blur": True, "blur_shutter": 0.0})):
        w.seek.setValue(0)
        h.pump(timeout=0.1)
        w.start_track("nanotrack", options)
        h.pump(lambda: w.job is None, 120)
        boxes = w.objects[0].boxes
        got = np.array([[boxes[k][0] + boxes[k][2] / 2, boxes[k][1] + boxes[k][3] / 2] for k in range(len(truth))
                        if boxes.get(k)])
        found = [k for k in range(len(truth)) if boxes.get(k)]
        errors[name] = (float(np.median(np.hypot(*(got - truth[found]).T))), len(found))
    h.check("its track ends up on the ball's centre", errors["rim"][0] < 1.2 and errors["rim"][0] < errors["plain"][0]
            and errors["rim"][1] == errors["plain"][1], str(errors))
    w._dirty = False
    w.close()


if __name__ == "__main__":
    h.app()
    for test in (test_lengths, test_errors, test_settings_window, test_keybinds, test_window, test_blur_option, test_blur_and_threads,
                 test_rim, test_strip, test_nanotrack_rim):
        print(test.__name__)
        test()
    h.finish()
