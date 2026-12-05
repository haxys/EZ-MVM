"""A panel listing every installed shot effect, with a control for each of its options.

Built from the plugins' `params`, so third-party effects get controls without GUI code.
"""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QLabel, QVBoxLayout, QWidget)

from ezmvm.choreography import EffectSpec
from ezmvm.plugins import Param, Registry


def _title(name: str) -> str:
    return name.replace("_", " ").capitalize()


def _places(x: float) -> int:
    """Decimal places a number needs (0.005 -> 3), so a control can show the step and the default."""
    text = f"{x:.6f}".rstrip("0")
    return len(text.split(".")[1]) if "." in text else 0


class EffectsEditor(QWidget):
    edited = Signal()

    def __init__(self, registry: Registry) -> None:
        super().__init__()
        self.registry = registry
        self._loading = False
        self._extra: dict[str, dict] = {}  # options without a control, kept as they were
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.boxes: dict[str, QCheckBox] = {}
        self.forms: dict[str, QWidget] = {}
        self.controls: dict[str, dict[str, tuple[Param, QWidget]]] = {}
        self.warning = QLabel()
        self.warning.setWordWrap(True)
        self.warning.setStyleSheet("color: #d08a00")
        for name in registry.names("effects"):
            cls = registry.get("effects", name)
            box = QCheckBox(_title(name))
            box.setToolTip(cls.description)
            form_w = QWidget()
            form = QFormLayout(form_w)
            form.setContentsMargins(18, 0, 0, 4)
            ctrls = {}
            for p in getattr(cls, "params", ()):
                w = self._control(p)
                w.setToolTip(p.help)
                form.addRow(p.label, w)
                ctrls[p.key] = (p, w)
            form_w.setVisible(False)
            box.toggled.connect(form_w.setVisible)
            box.toggled.connect(self._emit)
            lay.addWidget(box)
            lay.addWidget(form_w)
            self.boxes[name], self.forms[name], self.controls[name] = box, form_w, ctrls
        lay.addWidget(self.warning)
        self.warning.hide()

    def _control(self, p: Param) -> QWidget:
        if p.choices:
            combo = QComboBox()
            for c in p.choices:
                combo.addItem(str(c), c)
            combo.currentIndexChanged.connect(self._emit)
            return combo
        if isinstance(p.default, bool):
            box = QCheckBox()
            box.toggled.connect(self._emit)
            return box
        decimals = 0 if isinstance(p.default, int) else max(2, _places(p.step), _places(p.default))
        spin = QDoubleSpinBox(decimals=decimals, singleStep=p.step)
        spin.setRange(p.lo if p.lo is not None else -1e6, p.hi if p.hi is not None else 1e6)
        spin.setKeyboardTracking(False)  # commit on Enter/leaving the field, not on every keystroke
        spin.valueChanged.connect(self._emit)
        return spin

    @staticmethod
    def _get(p: Param, w: QWidget):
        if isinstance(w, QComboBox):
            return w.currentData()
        if isinstance(w, QCheckBox):
            return w.isChecked()
        assert isinstance(w, QDoubleSpinBox)
        v = w.value()
        return int(v) if isinstance(p.default, int) and not isinstance(p.default, bool) else round(v, 4)

    @staticmethod
    def _set(p: Param, w: QWidget, v) -> None:
        if isinstance(w, QComboBox):
            w.setCurrentIndex(max(0, w.findData(v)))
        elif isinstance(w, QCheckBox):
            w.setChecked(bool(v))
        elif isinstance(w, QDoubleSpinBox):
            w.setValue(float(v))

    def set_specs(self, specs: list[EffectSpec]) -> None:
        self._loading = True
        by_type = {s.type: s for s in specs}
        self._extra = {}
        for name, box in self.boxes.items():
            spec = by_type.get(name)
            box.setChecked(spec is not None)
            opts = dict(spec.options) if spec else {}
            for key, (p, w) in self.controls[name].items():
                self._set(p, w, opts.pop(key, p.default))
            self._extra[name] = opts
        self._loading = False
        self._update_warning()

    def specs(self) -> list[EffectSpec]:
        out = []
        for name, box in self.boxes.items():
            if not box.isChecked():
                continue
            opts = dict(self._extra.get(name, {}))
            for key, (p, w) in self.controls[name].items():
                v = self._get(p, w)
                if v != p.default:
                    opts[key] = v
            out.append(EffectSpec(name, opts))
        return out

    def _update_warning(self) -> None:
        notes = []
        for name, box in self.boxes.items():
            if box.isChecked():
                for p, w in self.controls[name].values():
                    notes += [msg for val, msg in p.warnings if self._get(p, w) == val]
        self.warning.setText(" ".join(notes))
        self.warning.setVisible(bool(notes))

    def _emit(self, *_args) -> None:
        if self._loading:
            return
        self._update_warning()
        self.edited.emit()
