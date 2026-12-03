"""
The Settings window: PhysTrackX > Settings… (Cmd+,) on macOS, Settings > Settings… (Ctrl+,)
elsewhere. One window for the app, not modal (the assistant's tools wait for the Qt thread, and a
modal window would hold them up). A change applies and is saved at once, as macOS settings are.
"""

from PySide6.QtCore import QCoreApplication, Qt, QTranslator
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import (QCheckBox, QColorDialog, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
                               QFormLayout, QGroupBox, QHBoxLayout, QKeySequenceEdit, QLabel, QPushButton, QScrollArea, QSpinBox,
                               QTabWidget, QVBoxLayout, QWidget)

from . import keybinds
from . import settings as app_settings
from .parent_imports import import_light


class _SettingsName(QTranslator):
    """Qt names the app menu's settings item "Preferences...", as macOS did before Ventura (13); macOS
    apps now say "Settings…". Qt looks the name up through the translators, so this one answers it."""

    def translate(self, context, source, disambiguation=None, n=-1):
        if context == "MAC_APPLICATION_MENU" and source == "Preferences...":
            return "Settings…"
        return None   # Every other text: as Qt has it


_translator: _SettingsName | None = None


def name_settings_item(app: QCoreApplication) -> None:
    """Call once the app exists, before any menu is made."""
    global _translator
    if _translator is None:
        _translator = _SettingsName()
        app.installTranslator(_translator)


class SettingsDialog(QDialog):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Settings")
        self.settings = app_settings.shared()
        outer = QVBoxLayout(self)
        self.pages = QTabWidget()
        outer.addWidget(self.pages)
        general = QWidget()
        layout = QVBoxLayout(general)
        self.pages.addTab(general, "General")
        self._add_measuring(layout)
        self._add_tracking(layout)

        assistant = QGroupBox("Assistant")
        form = QFormLayout(assistant)
        self.reasoning = QCheckBox("Show the model's reasoning")
        self.reasoning.setToolTip("Thinking models only (such as qwen3:4b). The same as the Reasoning box "
                                  "in the Assistant panel.")
        self.reasoning.toggled.connect(lambda on: self.settings.set("show_reasoning", on))
        form.addRow(self.reasoning)
        self.max_tokens = QSpinBox()
        self.max_tokens.setRange(*app_settings.MAX_TOKENS_RANGE)
        self.max_tokens.setSingleStep(100)
        self.max_tokens.setSuffix(" tokens")
        self.max_tokens.valueChanged.connect(lambda n: self.settings.set("max_tokens", n))
        form.addRow("Reply length cap", self.max_tokens)
        note = QLabel("The longest reply the model may write in one turn, its reasoning included. "
                      "A thinking model needs more (2000 or so). A higher cap does not slow replies down: "
                      "the model stops when it is done.")
        note.setWordWrap(True)
        form.addRow(note)
        layout.addWidget(assistant)
        layout.addStretch(1)
        self._add_display()
        self._add_keys()

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.close)
        buttons.button(QDialogButtonBox.StandardButton.Close).setAutoDefault(False)   # Enter can be a key typed
        outer.addWidget(buttons)

        self.settings.changed.connect(self._show)
        self._show()

    def _add_measuring(self, layout) -> None:
        box = QGroupBox("Measuring and plots")
        form = QFormLayout(box)
        self.point_error = QDoubleSpinBox()
        self.point_error.setRange(0, app_settings.POINT_ERROR_MAX)
        self.point_error.setDecimals(2)
        self.point_error.setSingleStep(0.1)
        self.point_error.setSuffix(" px")
        self.point_error.setToolTip("How precisely a tracked point sits on the object, in x and in y, in the "
                                    "picture's pixels. It goes into the error bars, the fits and the CSV files.")
        self.point_error.valueChanged.connect(lambda v: self.settings.set("point_error_px", round(v, 2)))
        form.addRow("Error of each point (±)", self.point_error)
        fitting = import_light("core.fit")   # Here, not at the top: it loads scipy
        self.default_fit = QComboBox()
        self.default_fit.addItem(f"Auto ({fitting.MODELS[fitting.DEFAULT_MODEL].label})", "auto")
        for key, model in fitting.MODELS.items():
            self.default_fit.addItem(model.label, key)
        self.default_fit.setToolTip("The fit a new plot starts with. The plot's own table still switches it.")
        self.default_fit.activated.connect(
            lambda i: self.settings.set("default_fit", self.default_fit.itemData(i)))
        form.addRow("Default plot fit", self.default_fit)
        layout.addWidget(box)

    def _add_tracking(self, layout) -> None:
        box = QGroupBox("Tracking")
        form = QFormLayout(box)
        self.max_threads = QSpinBox()
        self.max_threads.setRange(1, app_settings.CPU_COUNT)
        self.max_threads.setSuffix(f" of {app_settings.CPU_COUNT}")
        self.max_threads.valueChanged.connect(lambda n: self.settings.set("max_threads", n))
        form.addRow("Most threads to use", self.max_threads)
        note = QLabel("From the next track on. The positions are the same whatever the number. Each frame's "
                      "search needs the frame before it, so part of the work stays on one thread and the "
                      "processor is never quite full.")
        note.setWordWrap(True)
        form.addRow(note)
        layout.addWidget(box)

    def _add_display(self) -> None:
        """The Display page: the opacity and colour of everything drawn over the picture."""
        page = QWidget()
        layout = QVBoxLayout(page)
        self.opacities, self.colours = {}, {}
        for title, rows in (
                ("Trails", (("trail_opacity", "Opacity"), ("trail_color", "Colour"))),
                ("Objects (outline, number and dot)", (("object_opacity", "Opacity"), ("object_color", "Colour"))),
                ("Axes", (("axes_opacity", "Opacity"), ("axis_x_color", "x axis colour"),
                          ("axis_y_color", "y axis colour"))),
                ("Ruler", (("ruler_line_opacity", "Opacity (line, ticks, label)"), ("ruler_color", "Colour"),
                           ("ruler_opacity", "Dark bar opacity")))):
            box = QGroupBox(title)
            form = QFormLayout(box)
            for key, label in rows:
                form.addRow(label, self._opacity(key) if key.endswith("_opacity") else self._colour(key))
            layout.addWidget(box)
        self.upscale = QComboBox()
        for n in app_settings.UPSCALES:
            self.upscale.addItem(f"{n}×" if n else "Off", n)
        self.upscale.setToolTip("Draws everything over the picture with this many samples per screen pixel, so\n"
                                "lines have smooth edges. Uses more graphics memory. The video's own pixels\n"
                                "are not changed.")
        self.upscale.activated.connect(lambda _: self.settings.set("upscale", self.upscale.currentData()))
        box = QGroupBox("All of them")
        QFormLayout(box).addRow("Upscaled rendering", self.upscale)
        layout.addWidget(box)
        layout.addStretch(1)
        reset = QPushButton("Reset Display")
        reset.setAutoDefault(False)
        reset.clicked.connect(lambda: [self.settings.set(k, app_settings.DEFAULTS[k]) for k in (*app_settings.LOOKS, "upscale")])
        layout.addWidget(reset)
        self.reset_display_btn = reset
        self.ruler_opacity = self.opacities["ruler_opacity"]
        self.pages.addTab(page, "Display")

    def _opacity(self, key: str) -> QSpinBox:
        spin = QSpinBox()
        spin.setRange(0, 100)
        spin.setSingleStep(5)
        spin.setSuffix(" %")
        spin.setToolTip("0 % is clear, 100 % is solid")
        spin.valueChanged.connect(lambda n: self.settings.set(key, n))
        self.opacities[key] = spin
        return spin

    def _colour(self, key: str) -> QWidget:
        """A button showing the colour (a click picks another), and one back to the default."""
        row = QWidget()
        line = QHBoxLayout(row)
        line.setContentsMargins(0, 0, 0, 0)
        button, back = QPushButton(), QPushButton("Default")
        for b in (button, back):
            b.setAutoDefault(False)
        button.clicked.connect(lambda: self._pick_colour(key))
        back.clicked.connect(lambda: self.settings.set(key, app_settings.DEFAULTS[key]))
        line.addWidget(button, 1)
        line.addWidget(back)
        self.colours[key] = button
        return row

    def _pick_colour(self, key: str) -> None:
        value = self.settings.get(key)
        picker = QColorDialog(QColor("#ffd400" if value == "auto" else value), self)
        picker.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        picker.colorSelected.connect(lambda c: self.settings.set(key, c.name()))
        picker.open()   # Holds up this window only, not the trials
        self.picker = picker

    @staticmethod
    def _show_colour(button, value: str) -> None:
        if value == "auto":
            button.setText("Each object's own")
            button.setIcon(QIcon())
            return
        swatch = QPixmap(32, 16)
        swatch.fill(QColor(value))
        button.setText(value)
        button.setIcon(QIcon(swatch))

    def _add_keys(self) -> None:
        """The Keys page: every key (keybinds.BINDS), changed by clicking its box and pressing the new one."""
        page = QWidget()
        layout = QVBoxLayout(page)
        note = QLabel("Click a box and press the new key. The × in it leaves the action without a key.")
        note.setWordWrap(True)
        layout.addWidget(note)
        rows = QWidget()
        column = QVBoxLayout(rows)
        self.key_edits, forms = {}, {}
        for bind in keybinds.BINDS:
            if bind.group not in forms:
                box = QGroupBox(bind.group)
                forms[bind.group] = QFormLayout(box)
                column.addWidget(box)
            edit = QKeySequenceEdit()
            edit.setMaximumSequenceLength(1)
            edit.setClearButtonEnabled(True)
            edit.keySequenceChanged.connect(lambda seq, b=bind.id: self._key_changed(b, seq))
            forms[bind.group].addRow(bind.label, edit)
            self.key_edits[bind.id] = edit
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setWidget(rows)
        layout.addWidget(area, 1)
        self.key_message = QLabel()
        self.key_message.setWordWrap(True)
        self.key_message.setStyleSheet("color: #c0392b;")
        layout.addWidget(self.key_message)
        self.reset_keys_btn = QPushButton("Reset All Keys")
        self.reset_keys_btn.setAutoDefault(False)
        self.reset_keys_btn.clicked.connect(self._reset_keys)
        layout.addWidget(self.reset_keys_btn)
        self.pages.addTab(page, "Keys")

    def _key_changed(self, bind_id: str, seq) -> None:
        self.key_message.setText("")
        try:
            keybinds.change(bind_id, seq)
        except ValueError as e:
            self.key_message.setText(f"{e}. Change that one first.")
            self._show_keys()   # The box goes back to the key it had

    def _reset_keys(self) -> None:
        self.key_message.setText("")
        keybinds.reset()

    def _show_keys(self) -> None:
        for bind_id, edit in self.key_edits.items():
            seq = keybinds.sequence(bind_id)
            if edit.keySequence() != seq:
                edit.blockSignals(True)
                edit.setKeySequence(seq)
                edit.blockSignals(False)

    def _show(self, _key: str = "") -> None:
        """Shows the current values (also when changed elsewhere, such as the panel's Reasoning box)."""
        for widget, value in (*((spin, self.settings.get(key)) for key, spin in self.opacities.items()),
                              (self.point_error, self.settings.get("point_error_px")),
                              (self.default_fit, self.settings.get("default_fit")),
                              (self.max_threads, self.settings.get("max_threads")),
                              (self.reasoning, self.settings.get("show_reasoning")),
                              (self.max_tokens, self.settings.get("max_tokens"))):
            widget.blockSignals(True)
            if isinstance(widget, QCheckBox):
                widget.setChecked(value)
            elif isinstance(widget, QComboBox):
                widget.setCurrentIndex(max(0, widget.findData(value)))   # A model since removed shows as Auto
            else:
                widget.setValue(value)
            widget.blockSignals(False)
        self._show_keys()
        self.upscale.setCurrentIndex(self.upscale.findData(self.settings.get("upscale")))
        for key, button in self.colours.items():
            self._show_colour(button, self.settings.get(key))


_dialog: SettingsDialog | None = None


def show() -> SettingsDialog:
    """Opens the Settings window, or brings it to the front if open."""
    global _dialog
    if _dialog is None:
        _dialog = SettingsDialog()
    _dialog.show()
    _dialog.raise_()
    _dialog.activateWindow()
    return _dialog
