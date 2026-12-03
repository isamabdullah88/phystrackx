"""
Frame Strip: pictures of the same part of the scene at evenly spaced frames, side by side in one
image, so the motion itself draws its graph (a ball bobbing in a tube draws a damped oscillation).

`compose` puts the image together; StripDialog shows it, with what to set, and saves it. How it looks
is kept between runs (the "frame_strip" setting, DEFAULTS); the frames and the part of the picture
belong to the trial, and start from the track.
"""

import cv2
import numpy as np
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPixmap
from PySide6.QtWidgets import (QCheckBox, QColorDialog, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
                               QHBoxLayout, QLabel, QPushButton, QScrollArea, QSpinBox, QWidget)

from . import project_file
from . import settings as app_settings

LABELS = {"frame": "Frame number", "time": "Time (s)", "none": "None"}
DIRECTIONS = {"auto": "From the motion", "row": "Side by side", "column": "One under another"}
# Name -> (least, most) of the whole numbers; sizes in picture px, except the label's and the gap (image px)
RANGES = {"count": (2, 100), "across": (0, 2000), "margin": (0, 2000), "scale": (10, 400), "gap": (0, 50),
          "label_size": (6, 60)}
DEFAULTS = {"count": 20, "direction": "auto", "across": 0, "margin": 30, "scale": 75, "gap": 0,
            "gap_colour": "#ffffff", "label": "frame", "label_size": 14, "label_colour": "#ff0000",
            "outline": False, "join": False, "line_colour": "#ffd400"}
WAIT_MS = 150        # The preview waits this long for the next change
MOST_PIXELS = 100e6  # Of the image: past this it is made smaller


def valid(value) -> bool:
    """Whether `value` is a whole set of strip settings (the Settings file's check)."""
    def good(key, v) -> bool:
        if key in RANGES:
            return isinstance(v, int) and not isinstance(v, bool) and RANGES[key][0] <= v <= RANGES[key][1]
        if key.endswith("colour"):
            return isinstance(v, str) and len(v) == 7 and v[0] == "#" and all(c in "0123456789abcdef" for c in v[1:])
        return v in {"direction": DIRECTIONS, "label": LABELS}[key] if isinstance(DEFAULTS[key], str) \
            else isinstance(v, bool)
    return isinstance(value, dict) and all(k in DEFAULTS and good(k, v) for k, v in value.items())


def frames_between(first: int, last: int, count: int) -> list[int]:
    """Up to `count` frames from first to last, evenly spaced."""
    return sorted({int(round(f)) for f in np.linspace(first, last, max(1, count))})


def clear_end(frames, centres, count: int) -> int:
    """The last frame to start with: the track's, or sooner when `count` pictures up to it would be too few
    to see a swing back and forth in (under ten a period)."""
    along = np.asarray(centres)[:, int(np.argmax(np.ptp(centres, axis=0)))]
    above = along > np.median(along)
    turns = np.asarray(frames)[1:][above[1:] != above[:-1]]
    if len(turns) < 3:
        return int(frames[-1])
    return int(min(frames[-1], frames[0] + count * 2 * np.median(np.diff(turns)) / 10))


def is_row(centres, direction: str) -> bool:
    """Side by side (a motion up and down) or one under another (across)."""
    if direction != "auto" or len(centres) < 2:
        return direction != "column"
    span = np.ptp(np.asarray(centres), axis=0)
    return bool(span[1] >= span[0])


def auto_crop(centres, size: float, picture: tuple[int, int], settings: dict) -> tuple[int, int, int, int]:
    """(x, y, width, height) holding the whole motion of an object of `size` px: `margin` px past its ends
    along the motion, and `across` px wide the other way (0: four times the object), never cutting it off.
    The whole picture without a track."""
    w, h = picture
    if not len(centres):
        return 0, 0, w, h
    low, high = np.min(centres, axis=0) - size / 2, np.max(centres, axis=0) + size / 2
    along = 1 if is_row(centres, settings["direction"]) else 0
    middle = (low + high) / 2
    half = (high - low) / 2
    half[along] += settings["margin"]
    half[1 - along] = max(half[1 - along], (settings["across"] or 4 * size) / 2)
    x0, y0 = np.maximum(np.floor(middle - half), 0).astype(int)
    x1, y1 = np.minimum(np.ceil(middle + half), (w, h)).astype(int)
    return int(x0), int(y0), int(max(1, x1 - x0)), int(max(1, y1 - y0))


def _bgr(colour: str) -> tuple[int, int, int]:
    return tuple(int(colour[i:i + 2], 16) for i in (5, 3, 1))


def compose(tiles: list, labels: list[str], boxes: list, crop, row: bool, settings: dict) -> np.ndarray:
    """The strip (BGR) of the `tiles` (each frame's crop, full size). `boxes`: the object's (x, y, w, h) on
    each frame, or None, for the outline and the line through the centres."""
    scale = settings["scale"] / 100
    h, w = tiles[0].shape[:2]
    scale *= min(1.0, (MOST_PIXELS / max(1.0, w * h * scale * scale * len(tiles))) ** 0.5)
    tw, th = max(1, round(w * scale)), max(1, round(h * scale))
    gap, n = settings["gap"], len(tiles)
    step = (tw + gap, 0) if row else (0, th + gap)
    out = np.empty((th + (n - 1) * step[1], tw + (n - 1) * step[0], 3), np.uint8)
    out[:] = _bgr(settings["gap_colour"])
    how = cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC
    middles, line = [], _bgr(settings["line_colour"])
    for i, (tile, box) in enumerate(zip(tiles, boxes)):
        x, y = i * step[0], i * step[1]
        place = out[y:y + th, x:x + tw]
        place[:] = cv2.resize(tile, (tw, th), interpolation=how)
        if box is None:
            middles.append(None)
            continue
        cx, cy = (box[0] + box[2] / 2 - crop[0]) * scale, (box[1] + box[3] / 2 - crop[1]) * scale
        middles.append((round(x + cx), round(y + cy)))
        if settings["outline"]:
            axes = (max(1, round(box[2] * scale / 2)), max(1, round(box[3] * scale / 2)))
            cv2.ellipse(place, (round(cx), round(cy)), axes, 0, 0, 360, line, 1, cv2.LINE_AA)
    if settings["join"]:
        for a, b in zip(middles, middles[1:]):
            if a is not None and b is not None:
                cv2.line(out, a, b, line, 1, cv2.LINE_AA)
    if settings["label"] != "none":
        size = settings["label_size"]
        font = size / 30   # Hershey's letters are about 21 px high at 1: with their tails, 30
        for i, label in enumerate(labels):
            at = (i * step[0] + 2, i * step[1] + size)
            cv2.putText(out, label, at, cv2.FONT_HERSHEY_SIMPLEX, font, _bgr(settings["label_colour"]),
                        max(1, round(size / 14)), cv2.LINE_AA)
    return out


class StripDialog(QDialog):
    """Shows the strip of the window's trial, what to set, and saves it. `boxes`: frame -> the object's box."""

    def __init__(self, parent, source, boxes: dict, first: int, last: int) -> None:
        super().__init__(parent)
        self.setWindowTitle("Frame Strip")
        self.source, self.boxes = source, {k: b for k, b in boxes.items() if b is not None}
        self.settings = dict(DEFAULTS, **app_settings.shared().get("frame_strip"))
        self.image: np.ndarray | None = None
        self.saved: str | None = None
        self.on_saved = None
        self._tiles: dict = {}          # (frame, crop) -> its picture
        self._loading = True
        self.colours: dict = {}
        layout = QHBoxLayout(self)
        side = QWidget()
        side.setMaximumWidth(290)
        form = QFormLayout(side)
        form.setContentsMargins(0, 0, 0, 0)
        most = source.fcount - 1
        self.first, self.last = self._spin(0, most, first), self._spin(0, most, last)
        form.addRow("First frame", self.first)
        form.addRow("Last frame", self.last)
        self.spins = {}
        for key, tip in (("count", "Evenly spaced from the first frame to the last"),
                         ("margin", "Along the motion, in the picture's pixels"),
                         ("across", "0: four times the object"), ("scale", "100: the picture's own pixels"),
                         ("gap", "Between the pictures"), ("label_size", "")):
            spin = self._spin(*RANGES[key], self.settings[key])
            spin.setToolTip(tip)
            spin.valueChanged.connect(lambda v, k=key: self._set(k, v))
            self.spins[key] = spin
        self.direction = self._combo("direction", DIRECTIONS)
        self.label = self._combo("label", LABELS)
        form.addRow("Pictures", self.spins["count"])
        form.addRow("Laid out", self.direction)
        self.auto = QCheckBox("Crop to the motion")
        self.auto.setChecked(True)
        self.auto.setToolTip("Untick it to set the part of the picture yourself")
        form.addRow(self.auto)
        form.addRow("Room past the motion (px)", self.spins["margin"])
        form.addRow("Width across it (px)", self.spins["across"])
        w, h = source.size
        self.crop_spins = [self._spin(0, w - 1, 0), self._spin(0, h - 1, 0), self._spin(1, w, w), self._spin(1, h, h)]
        for spin, label in zip(self.crop_spins, ("Left (px)", "Top (px)", "Width (px)", "Height (px)")):
            form.addRow(label, spin)
        form.addRow("Size (%)", self.spins["scale"])
        form.addRow("Gap (px)", self.spins["gap"])
        form.addRow("Gap colour", self._colour("gap_colour"))
        form.addRow("Label", self.label)
        form.addRow("Label height (px)", self.spins["label_size"])
        form.addRow("Label colour", self._colour("label_colour"))
        self.checks = {}
        for key, label in (("outline", "Draw the object's outline"), ("join", "Join its centres with a line")):
            check = QCheckBox(label)
            check.setChecked(self.settings[key])
            check.setEnabled(bool(self.boxes))
            check.toggled.connect(lambda on, k=key: self._set(k, on))
            self.checks[key] = check
            form.addRow(check)
        form.addRow("Line colour", self._colour("line_colour"))
        self.reset = QPushButton("Reset")
        self.reset.setToolTip("Puts the look back to how it came")
        self.reset.setAutoDefault(False)
        self.reset.clicked.connect(self._reset)
        form.addRow(self.reset)
        layout.addWidget(side)
        right = QWidget()
        column = QFormLayout(right)
        column.setContentsMargins(0, 0, 0, 0)
        self.preview = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setWidget(self.preview)
        self.scroll.setMinimumSize(480, 320)
        self.about = QLabel()
        column.addRow(self.scroll)
        column.addRow(self.about)
        column.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        self.save_btn = buttons.addButton("Save Image", QDialogButtonBox.ButtonRole.ActionRole)
        self.copy_btn = buttons.addButton("Copy", QDialogButtonBox.ButtonRole.ActionRole)
        self.save_btn.clicked.connect(lambda: self.save())
        self.copy_btn.clicked.connect(self.copy)
        buttons.rejected.connect(self.reject)
        column.addRow(buttons)
        layout.addWidget(right, 1)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(WAIT_MS)
        self._timer.timeout.connect(self.draw)
        for spin in (self.first, self.last, *self.crop_spins):
            spin.valueChanged.connect(self._later)
        self.auto.toggled.connect(self._later)
        self.resize(1100, 700)
        self._loading = False
        self.draw()

    # --- The controls -----------------------------------------------------------------------------
    def _spin(self, low: int, high: int, value: int) -> QSpinBox:
        spin = QSpinBox()
        spin.setRange(low, high)
        spin.setValue(value)
        return spin

    def _combo(self, key: str, names: dict) -> QComboBox:
        combo = QComboBox()
        for value, name in names.items():
            combo.addItem(name, value)
        combo.setCurrentIndex(combo.findData(self.settings[key]))
        combo.currentIndexChanged.connect(lambda _: self._set(key, combo.currentData()))
        return combo

    def _colour(self, key: str) -> QPushButton:
        button = QPushButton()
        button.setAutoDefault(False)
        button.clicked.connect(lambda: self._pick(key))
        self.colours[key] = button
        self._show_colour(key)
        return button

    def _show_colour(self, key: str) -> None:
        swatch = QPixmap(32, 16)
        swatch.fill(QColor(self.settings[key]))
        self.colours[key].setIcon(swatch)
        self.colours[key].setText(self.settings[key])

    def _pick(self, key: str) -> None:
        picker = QColorDialog(QColor(self.settings[key]), self)
        picker.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        picker.colorSelected.connect(lambda c: self._set(key, c.name()))
        picker.open()

    def _set(self, key: str, value) -> None:
        if self._loading:
            return
        self.settings[key] = value
        app_settings.shared().set("frame_strip", dict(self.settings))
        if key in self.colours:
            self._show_colour(key)
        self._later()

    def _reset(self) -> None:
        self._loading = True
        self.settings = dict(DEFAULTS)
        for key, spin in self.spins.items():
            spin.setValue(DEFAULTS[key])
        for key, combo in (("direction", self.direction), ("label", self.label)):
            combo.setCurrentIndex(combo.findData(DEFAULTS[key]))
        for key, check in self.checks.items():
            check.setChecked(DEFAULTS[key])
        for key in self.colours:
            self._show_colour(key)
        self._loading = False
        app_settings.shared().set("frame_strip", {})
        self._later()

    def _later(self, *_) -> None:
        if not self._loading:
            self._timer.start()

    # --- The image --------------------------------------------------------------------------------
    def crop(self, centres) -> tuple[int, int, int, int]:
        """The part of the picture shown: the motion's, or the one set."""
        w, h = self.source.size
        if not self.auto.isChecked():
            x, y, cw, ch = (spin.value() for spin in self.crop_spins)
            return x, y, min(cw, w - x), min(ch, h - y)
        size = float(np.median([max(b[2], b[3]) for b in self.boxes.values()])) if self.boxes else 0.0
        return auto_crop(centres, size, (w, h), self.settings)

    def draw(self) -> None:
        """Makes the image of what is set now, and shows it."""
        self._timer.stop()
        first, last = sorted((self.first.value(), self.last.value()))
        frames = frames_between(first, last, self.settings["count"])
        centres = np.array([(b[0] + b[2] / 2, b[1] + b[3] / 2) for k, b in self.boxes.items() if first <= k <= last])
        x, y, w, h = crop = self.crop(centres)
        self._loading = True
        for spin, value in zip(self.crop_spins, crop):
            spin.setValue(value)
            spin.setEnabled(not self.auto.isChecked())
        for key in ("margin", "across"):
            self.spins[key].setEnabled(self.auto.isChecked() and bool(self.boxes))
        self._loading = False
        self._tiles = {key: tile for key, tile in self._tiles.items() if key[1] == crop and key[0] in frames}
        for k in frames:
            if (k, crop) not in self._tiles:
                self._tiles[k, crop] = self.source.frame(k)[y:y + h, x:x + w].copy()
        rate = self.source.measure_fps
        labels = [f"{k / rate:.2f}" if self.settings["label"] == "time" and rate > 0 else str(k) for k in frames]
        self.image = compose([self._tiles[k, crop] for k in frames], labels, [self.boxes.get(k) for k in frames],
                             crop, is_row(centres, self.settings["direction"]), self.settings)
        ih, iw = self.image.shape[:2]
        self.preview.setPixmap(QPixmap.fromImage(self._qimage()))
        self.about.setText(f"{len(frames)} pictures, {iw} × {ih} px"
                           + ("" if self.boxes else ". Track an object to crop to its motion"))

    def _qimage(self) -> QImage:
        h, w = self.image.shape[:2]
        return QImage(self.image.data, w, h, 3 * w, QImage.Format.Format_BGR888).copy()

    def copy(self) -> None:
        self.draw()
        QGuiApplication.clipboard().setImage(self._qimage())
        self.about.setText("Copied")

    def save(self, path: str | None = None) -> str | None:
        """Saves the image next to the video (no file is overwritten). Returns its path."""
        self.draw()   # Not the one before the last change
        path = path or project_file.output_path(self.source.path, "_strip", ".png")
        ok, data = cv2.imencode(".png", self.image)
        try:
            with open(path, "wb") as f:   # cv2.imwrite fails on some paths without saying so
                f.write(data.tobytes())
        except OSError as e:
            self.about.setText(f"The image could not be saved: {e}")
            return None
        self.saved = path
        self.about.setText(f"Saved to {path}")
        if self.on_saved is not None:
            self.on_saved(path)
        return path

