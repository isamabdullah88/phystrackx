"""
Every key the app answers to, in one table (BINDS), and the user's changes to it (the "keybinds"
setting: id -> key, only the changed ones; "" is no key). The Settings window's Keys page edits it.

`shortcut` and `action` give a widget or a menu item its key and keep it up to date when it is changed,
in every open window.
"""

import sys
from dataclasses import dataclass

from PySide6.QtCore import QObject
from PySide6.QtGui import QAction, QKeySequence, QShortcut

from . import settings as app_settings

_CONTROL = "Meta" if sys.platform == "darwin" else "Ctrl"   # Qt's Ctrl is Cmd on a Mac, its Meta is Control


@dataclass(frozen=True)
class Bind:
    id: str
    label: str
    group: str
    default: str             # As QKeySequence reads it
    scope: str = "main"      # Keys need to differ within a kind of window only ("main" or "plot")


def _group(group: str, rows: list, scope: str = "main") -> list[Bind]:
    return [Bind(i, label, group, key, scope) for i, label, key in rows]


BINDS: list[Bind] = [
    *_group("File", [
        ("new_tab", "New Tab", "Ctrl+T"), ("new_window", "New Window", "Ctrl+N"),
        ("reopen_tab", "Reopen Closed Tab", "Ctrl+Shift+T"), ("open_video", "Open Video", "Ctrl+Shift+O"),
        ("open_project", "Open Project", "Ctrl+O"), ("close_window", "Close Window", "Ctrl+Shift+W"),
        ("close_tab", "Close Tab", "Ctrl+W"), ("save", "Save Project", "Ctrl+S"),
        ("save_as", "Save Project As", "Ctrl+Shift+S"), ("settings", "Settings", "Ctrl+,")]),
    *_group("Edit", [("undo", "Undo", "Ctrl+Z"), ("redo", "Redo", "Ctrl+Shift+Z")]),
    *_group("Set up and track", [
        ("import", "Import Video", "I"), ("trim", "Trim", "Y"), ("ruler", "Place Ruler", "F"),
        ("axis", "Place Axis", "G"), ("mark", "Mark Rectangle", "R"), ("circle", "Mark Circle", "C"),
        ("find", "Auto Object", "Z"), ("track", "Track", "T"), ("plots", "Plots", "P"), ("strip", "Frame Strip", "H"),
        ("cancel", "End the tool in use", "Esc")]),
    *_group("Selected object", [
        ("move", "Move", "M"), ("follow", "Follow", "O"), ("trail", "Show Trail", "L"),
        ("delete_point", "Delete Point", "Del"), ("delete_point_2", "Delete Point (second key)", "Backspace"),
        ("mark_point", "Mark Point", "X"),
        ("clear", "Clear Track", "V"), ("remove", "Remove", "D"),
        ("shrink", "Shrink by a pixel", "["), ("grow", "Grow by a pixel", "]")]),
    *_group("Playback", [
        ("play", "Play or pause (stops a working agent)", "Space"), ("back", "One frame back", "Left"),
        ("forward", "One frame forward", "Right"), ("start", "Video Start", "S"), ("end", "Video End", "E"),
        *((f"speed_{i}", f"Speed {p}%", str(i)) for i, p in enumerate((25, 50, 100, 150, 200, 300), 1))]),
    *_group("View", [
        ("sidebar", "Show or hide the sidebar", "B"), ("fit", "Fit the picture", "Ctrl+0"),
        ("zoom_in", "Zoom in", "Ctrl+="), ("zoom_out", "Zoom out", "Ctrl+-")]),
    *_group("Tabs", [
        ("next_tab", "Next Tab", f"{_CONTROL}+Tab"), ("next_tab_2", "Next Tab (second key)", "Ctrl+}"),
        ("previous_tab", "Previous Tab", f"{_CONTROL}+Shift+Tab"),
        ("previous_tab_2", "Previous Tab (second key)", "Ctrl+{"),
        *((f"tab_{n}", f"Tab {n}" if n < 9 else "Last tab", f"Ctrl+{n}") for n in range(1, 10))]),
    *_group("Plot window", [
        ("plot_close", "Close the plot", "Ctrl+W"), ("plot_previous", "Fit model above", "Up"),
        ("plot_next", "Fit model below", "Down")], "plot"),
]
BY_ID = {b.id: b for b in BINDS}


def sequence(bind_id: str) -> QKeySequence:
    changed = app_settings.shared().get("keybinds")
    return QKeySequence(changed.get(bind_id, BY_ID[bind_id].default))


def hint(bind_id: str) -> str:
    """The key as a button shows it: a letter in lower case, no key as nothing."""
    seq = sequence(bind_id)
    plain = seq.toString()
    if len(plain) == 1:
        return plain.lower()
    return plain if "+" not in plain else seq.toString(QKeySequence.SequenceFormat.NativeText)


def speed_hint() -> str:
    """The Speed button's: "1-6" while those are its keys, else the first one to the last."""
    hints = [hint(f"speed_{i}") for i in range(1, 7)]
    return "1-6" if hints == list("123456") else " ".join(h for h in hints if h)


def clash(bind_id: str, seq: QKeySequence) -> Bind | None:
    """The other bind that has this key already, in the same kind of window. Two would both go dead."""
    if seq.isEmpty():
        return None
    return next((b for b in BINDS if b.id != bind_id and b.scope == BY_ID[bind_id].scope
                 and sequence(b.id) == seq), None)


def change(bind_id: str, seq: QKeySequence) -> None:
    """Gives the bind this key (an empty one: none). ValueError if another has it."""
    other = clash(bind_id, seq)
    if other is not None:
        raise ValueError(f"{seq.toString(QKeySequence.SequenceFormat.NativeText)} is already the key of "
                         f"“{other.label}”")
    changed = dict(app_settings.shared().get("keybinds"))
    changed.pop(bind_id, None)
    if seq != QKeySequence(BY_ID[bind_id].default):
        changed[bind_id] = seq.toString()
    app_settings.shared().set("keybinds", changed)


def reset() -> None:
    app_settings.shared().set("keybinds", {})


class _Live(QObject):
    """Calls `apply` now and whenever the keys change, for as long as its parent lives."""

    def __init__(self, parent: QObject, apply) -> None:
        super().__init__(parent)
        self._apply = apply
        app_settings.shared().changed.connect(self._changed)
        apply()

    def _changed(self, key: str) -> None:
        if key == "keybinds":
            self._apply()


def shortcut(bind_id: str, parent, slot) -> QShortcut:
    made = QShortcut(parent)
    made.activated.connect(slot)
    _Live(made, lambda: made.setKey(sequence(bind_id)))
    return made


def action(target: QAction, *bind_ids: str) -> None:
    """Gives a menu item its key (or keys)."""
    _Live(target, lambda: target.setShortcuts([s for s in map(sequence, bind_ids) if not s.isEmpty()]))


def label(button, text) -> None:
    """Keeps a KeyButton's key hint at what `text()` says."""
    def apply() -> None:
        button.key = text()
        button.update()
    _Live(button, apply)
