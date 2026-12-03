"""
The app's settings (the Settings window, settings_dialog.py), kept between runs: a small JSON file
in ~/.phystrackx beside the recent list. PHYSTRACK_QT_HOME moves the folder (the tests use it).

Each setting has a default, and a value read back that is missing or of the wrong kind falls back to
it. `changed` tells whoever shows a setting (such as the assistant's Reasoning checkbox) to show the
new value.
"""

import json
import logging
import os
import re

from PySide6.QtCore import QObject, Signal

logger = logging.getLogger(__name__)

DEFAULTS = {
    "show_reasoning": False,   # The assistant docks show a thinking model's reasoning
    "max_tokens": 400,         # The longest reply the assistant's model may write, reasoning included
    "retry_context_limit": True,  # Retry once with a compact current-request prompt on input overflow
    "ruler_opacity": 8,        # Percent: the dark bar beside the ruler's white line
    # How the overlays look (the Display page). Opacities in percent; "auto" is each object's own colour
    "ruler_line_opacity": 100, "ruler_color": "#ffffff",
    "axes_opacity": 100, "axis_x_color": "#ff4d4d", "axis_y_color": "#4dff88",
    "trail_opacity": 100, "trail_color": "auto",
    "object_opacity": 100, "object_color": "auto",
    "upscale": 0,              # Samples per screen pixel the overlays are drawn with (0: off; UPSCALES)
    "point_error_px": 0.5,     # Picture pixels: the random error of every tracked point, per axis
    "default_fit": "auto",     # The model a plot shows first ("auto" or a key of core.fit.MODELS)
    "max_threads": os.cpu_count() or 1,   # The most threads tracking may use
    "frame_strip": {},         # The look of the Frame Strip: frame_strip.DEFAULTS' keys, those set
    "keybinds": {},            # The keys the user changed: keybinds.py id -> key ("": none)
}
MAX_TOKENS_RANGE = (100, 32768)
LOOKS = tuple(k for k in DEFAULTS if k.endswith(("_opacity", "_color")))
UPSCALES = (0, 2, 4, 8)
CPU_COUNT = os.cpu_count() or 1
POINT_ERROR_MAX = 50.0


def settings_file() -> str:
    home = os.environ.get("PHYSTRACK_QT_HOME") or os.path.join(os.path.expanduser("~"), ".phystrackx")
    return os.path.join(home, "settings-qt.json")


def _valid(key: str, value) -> bool:
    if key == "max_tokens":
        return isinstance(value, int) and not isinstance(value, bool) and \
            MAX_TOKENS_RANGE[0] <= value <= MAX_TOKENS_RANGE[1]
    number = isinstance(value, (int, float)) and not isinstance(value, bool)
    if key.endswith("_color"):
        return isinstance(value, str) and (value == DEFAULTS[key] or bool(re.fullmatch("#[0-9a-f]{6}", value)))
    if key.endswith("_opacity"):
        return isinstance(value, int) and number and 0 <= value <= 100
    if key == "upscale":
        return isinstance(value, int) and number and value in UPSCALES
    if key == "max_threads":
        return isinstance(value, int) and number and 1 <= value <= CPU_COUNT
    if key == "point_error_px":
        return number and 0 <= value <= POINT_ERROR_MAX
    if key == "keybinds":
        return isinstance(value, dict) and all(isinstance(x, str) for pair in value.items() for x in pair)
    if key == "frame_strip":
        from .frame_strip import valid   # Here: it imports this module
        return valid(value)
    if key == "default_fit":
        return isinstance(value, str)   # Checked against core.fit's models where used (scipy loads late)
    return isinstance(value, type(DEFAULTS[key]))


def default_model() -> str:
    """The fit model a plot starts with: the one picked in the Settings, or the app's own choice."""
    from .parent_imports import import_light
    fitting = import_light("core.fit")   # Here: it loads scipy, which the app's start must not wait for
    chosen = shared().get("default_fit")
    return chosen if chosen in fitting.MODELS else fitting.DEFAULT_MODEL


class Settings(QObject):
    changed = Signal(str)   # The key that changed

    def __init__(self) -> None:
        super().__init__()
        self._values = dict(DEFAULTS)
        try:
            with open(settings_file(), encoding="utf-8") as f:
                saved = json.load(f)
        except (OSError, ValueError):
            saved = {}
        if isinstance(saved, dict):
            for key, value in saved.items():
                if key in DEFAULTS and _valid(key, value):
                    self._values[key] = value

    def get(self, key: str):
        return self._values[key]

    def set(self, key: str, value) -> None:
        if not _valid(key, value):
            raise ValueError(f"bad value for setting {key!r}: {value!r}")
        if self._values[key] == value:
            return
        self._values[key] = value
        try:
            os.makedirs(os.path.dirname(settings_file()), exist_ok=True)
            with open(settings_file(), "w", encoding="utf-8") as f:
                json.dump(self._values, f, indent=2)
        except OSError:
            logger.exception("Could not save the settings")
        self.changed.emit(key)


_shared: Settings | None = None


def shared() -> Settings:
    """The app's settings (create them on the Qt thread)."""
    global _shared
    if _shared is None:
        _shared = Settings()
    return _shared
