"""
The tracking methods Track offers, and the dialog that picks one before a run.

The methods are the parent repo's (experiments/rigid): the blob tracker and the whole-clip
(offline) engine from the tracker benchmarks, and NanoTrack, the neural model the app used so far.
Scores on the parent's benchmark (tests/bench_tracker.py; 1.05 is perfect; training clips /
unseen variations / held-out scenes / synthetic balls on real lab footage):

    Whole clip, background, physics    0.96 / 0.93 / 0.72 / 0.70
    Blob tracker, still background     0.79 / 0.71 / 0.62 / 0.83
    Blob tracker                       0.65 / 0.56 / 0.57 / 0.72
    NanoTrack                          fails the dirty-lens and cover scenes (most below 0.5)

Options (blob and whole-clip methods; NanoTrack has the centre, rim and blur ones, applied after it runs):
- background: take away the still background (a camera on a tripod), so static clutter that
  looks like the ball (lens dirt, the tube's edges, a clamp) no longer competes with it.
- physics: after tracking, drop positions that jump off the motion for a frame or two, fill
  hidden stretches with the motion on both sides, and smooth the jitter.
- centre: a shiny ball's highlights pull the found centre 1-3 px toward them, more when motion blur
  smears them; this moves every position to the centre of the ball's round outline (the parent's
  experiments/rigid/ringfit.py; 2.2 px off before, 0.2 px after on Air Trial 2), and keeps the
  selection's offset where the outline is not clear.
- rim: the same, by ringfit's other fit, which keeps near the size marked and looks for an edge that is
  darker (or brighter) inside all round. On small shiny balls the first one shrinks onto the highlights
  (7.8 px for a ball of 12.5). Off by default. It turns the centre option on.
- blur: a fast ball is smeared along its path while the shutter is open; on the frames where that is
  long enough to matter, its smeared outline (and picture) is looked for instead. Two numbers go with
  it (NUMBERS). It works through the centre option, which it turns on. With rim, the shutter can be
  measured from the clip (blur_shutter 0).
"""

from dataclasses import dataclass, field

from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QGroupBox,
                               QHBoxLayout, QLabel, QRadioButton, QVBoxLayout)


@dataclass(frozen=True)
class Method:
    key: str
    title: str
    about: str
    engine: str                 # "offline", "blob" (experiments/rigid/cliptrack.py) or "nanotrack"
    live: bool                  # Positions appear as it runs (otherwise it reads the clip first)
    options: tuple = ()         # Which options apply (see OPTIONS)
    defaults: dict = field(default_factory=dict)  # Option -> on/off for this method


OPTIONS = {
    "background": ("Take away the still background (camera on a tripod)",
                   "Static clutter that looks like the ball (dirt, edges, clamps) stops competing with it."),
    "physics": ("Physics fit after tracking",
                "Drops one-frame jumps, fills hidden stretches from the motion around them, smooths jitter."),
    "centre": ("Find the centre from the ball's round edge",
               "A shiny ball's highlights, smeared when it moves fast, pull the found centre aside by a "
               "few pixels; this fits a circle to the ball's outline on every frame instead."),
    "rim": ("Keep the ball at its marked size",
            "For a small shiny ball whose track sits on its highlights, off its middle. The circle fitted to the "
            "outline stays within 15% of the size you marked, and follows the edge where the ball is darker (or "
            "brighter) than what is around it, not the highlights. Mark the ball's outline tightly. It includes "
            "finding the centre from the round edge."),
    "blur": ("Correct for motion blur",
             "A fast ball is smeared along its path, and the selection drifts off it. Where the ball is fast "
             "enough, this looks for its smeared outline, whose middle is where the ball was halfway through "
             "the exposure. It includes finding the centre from the round edge."),
}


@dataclass(frozen=True)
class Number:
    option: str          # The option it belongs to (shown on only with it)
    label: str
    tip: str
    setting: str         # The engine's name for it
    default: float
    low: float
    high: float
    step: float
    zero: str = ""       # What 0 is called, when it has a meaning of its own


NUMBERS = {
    "blur_shutter": Number("blur", "Shutter open (share of each frame)",
                           "How long the camera's shutter is open, as a share of the time between frames: exposure "
                           "time times frame rate. In dim light a phone's is near 1. “Measure” reads it off the "
                           "clip, from how far the fast ball is smeared; that needs “Keep the ball at its marked "
                           "size” (without it, or with too few fast and slow frames, it stands for 0.5).",
                           "blur_shutter", 0.0, 0.0, 1.0, 0.05, "Measure"),
    "blur_min_px": Number("blur", "Correct smears longer than (px)",
                          "Frames where the ball moves less than this while the shutter is open are tracked "
                          "as usual. Lower corrects slower motion too; higher only the fastest.",
                          "blur_min_px", 2.0, 0.5, 50.0, 0.5),
}

METHODS = [
    Method("offline", "Whole clip (recommended)",
           "Reads the clip, finds candidates in every frame, and picks the path that fits the motion "
           "over the whole clip. Gets through covers, look-alikes and dirty lenses. Slower; the path "
           "shown while it reads is its best so far, and can still change.",
           "offline", False, ("background", "physics", "centre", "rim", "blur"),
           {"background": True, "physics": True, "centre": True}),
    Method("blob_background", "Blob tracker with still background (live)",
           "Follows the ball frame by frame as a round blob, after taking away what does not move. "
           "Fast, and best on real footage so far; can lose the ball behind a long cover.",
           "blob", True, ("background", "physics", "centre", "rim", "blur"),
           {"background": True, "physics": False, "centre": True}),
    Method("blob", "Blob tracker (live)",
           "The same, on the picture as it is. For a moving camera.",
           "blob", True, ("physics", "centre", "rim", "blur"), {"physics": False, "centre": True}),
    Method("nanotrack", "NanoTrack neural model (live)",
           "A small neural network that follows any object's look (not only balls). The method used "
           "so far; it struggles with small shiny balls, dirt and covers.",
           "nanotrack", True, ("centre", "rim", "blur")),
]
BY_KEY = {m.key: m for m in METHODS}
DEFAULT = "offline"


def engine_settings(method: Method, options: dict) -> dict:
    """The parent engine's settings for a method and its options (cliptrack / BlobSettings names)."""
    on = {k: options.get(k, method.defaults.get(k, False)) for k in method.options}
    values = {}
    if on.get("background"):
        values["background_mix"] = 1.0
    if on.get("physics"):
        values["physics"] = True
    if on.get("blur"):
        values["blur_correction"] = True
        for name, number in NUMBERS.items():
            values[number.setting] = float(options.get(name, number.default))
    if on.get("rim"):
        values["ring_rim"] = True
    if on.get("centre") or on.get("rim") or on.get("blur"):
        values["selection_offset"] = True
        values["ring_centre"] = True
    return values


WIDTH = 480   # Of the Track dialog, px


class TrackDialog(QDialog):
    """Pick a method and its options; Track (Enter) starts the run."""

    def __init__(self, parent, method: str, options: dict, count: int, frames: int) -> None:
        super().__init__(parent)
        self.setWindowTitle("Track")
        self.options = dict(options)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(f"Track {count} object{'s' if count != 1 else ''} over {frames} frames with:"))
        self.group = QButtonGroup(self)
        self.radios = {}
        for m in METHODS:
            radio = QRadioButton(m.title)
            radio.setToolTip(m.about)
            self.group.addButton(radio)
            self.radios[m.key] = radio
            layout.addWidget(radio)
            about = QLabel(m.about)
            about.setWordWrap(True)
            about.setContentsMargins(24, 0, 0, 6)
            layout.addWidget(about)
        box = QGroupBox("Options")
        inner = QVBoxLayout(box)
        self.checks, self.numbers = {}, {}
        for key, (label, tip) in OPTIONS.items():
            check = QCheckBox(label)
            check.setToolTip(tip)
            check.toggled.connect(lambda on, k=key: self._set(k, on))
            self.checks[key] = check
            inner.addWidget(check)
            for name, number in NUMBERS.items():
                if number.option == key:
                    row = QHBoxLayout()
                    row.setContentsMargins(24, 0, 0, 0)
                    text = QLabel(number.label)
                    spin = QDoubleSpinBox()
                    spin.setRange(number.low, number.high)
                    spin.setSingleStep(number.step)
                    spin.setDecimals(2 if number.step < 0.1 else 1)
                    spin.setSpecialValueText(number.zero)   # Shown at its least value, when not empty
                    for widget in (text, spin):
                        widget.setToolTip(number.tip)
                    spin.valueChanged.connect(lambda value, k=name: self._set(k, value))
                    row.addWidget(text, 1)
                    row.addWidget(spin)
                    inner.addLayout(row)
                    self.numbers[name] = spin
        layout.addWidget(box)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.track_btn = buttons.addButton("Track", QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.track_btn.setDefault(True)   # Once it is in the dialog: before, Enter pressed Cancel
        for key, radio in self.radios.items():
            radio.toggled.connect(lambda on, k=key: on and self._choose(k))
        self.radios.get(method, self.radios[DEFAULT]).setChecked(True)
        self._choose(self.method)
        # Its whole height: left to itself, Qt stops at two thirds of the screen and squashes the options
        self.setMinimumWidth(WIDTH)
        self.resize(WIDTH, layout.heightForWidth(WIDTH))

    @property
    def method(self) -> str:
        for key, radio in self.radios.items():
            if radio.isChecked():
                return key
        return DEFAULT

    def _set(self, key: str, on) -> None:
        self.options.setdefault(self.method, {})[key] = on
        self._enable_numbers()

    def _enable_numbers(self) -> None:
        for name, spin in self.numbers.items():
            spin.setEnabled(self.checks[NUMBERS[name].option].isChecked())

    def _choose(self, key: str) -> None:
        """Shows the options that apply to the method, set as last chosen for it (or its defaults)."""
        m = BY_KEY[key]
        chosen = self.options.get(key, {})
        for name, check in self.checks.items():
            check.blockSignals(True)
            check.setEnabled(name in m.options)
            check.setChecked(name in m.options and chosen.get(name, m.defaults.get(name, False)))
            check.blockSignals(False)
        for name, spin in self.numbers.items():
            spin.blockSignals(True)
            spin.setValue(chosen.get(name, NUMBERS[name].default))
            spin.blockSignals(False)
        self._enable_numbers()

    def chosen(self) -> tuple[str, dict]:
        """(method key, its options) as picked."""
        m = BY_KEY[self.method]
        options = {k: self.checks[k].isChecked() for k in m.options}
        options.update({k: round(spin.value(), 3) for k, spin in self.numbers.items() if options.get(NUMBERS[k].option)})
        return m.key, options
