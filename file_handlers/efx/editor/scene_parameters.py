"""Preview-only input values for Wilds expressions."""
from __future__ import annotations

import json

from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QHeaderView, QLabel, QLineEdit, QTreeWidget,
                               QTreeWidgetItem, QVBoxLayout)

from ..playback.parameters import curves, describe


class ParameterDialog(QDialog):
    def __init__(self, parent, effect, current):
        super().__init__(parent)
        self.effect, self.edits, self.selected = effect, {}, {}
        self.setWindowTitle(self.tr("External parameters"))
        self.resize(760, 430)
        layout = QVBoxLayout(self)
        hint = QLabel(self.tr('Enter a value or JSON frame keys, e.g. {"0": 0, "30": 1}. '
                              'Numbers and RGBA bytes interpolate. Booleans and joint names switch at the key. '
                              'Blank uses the file default. Expand a row to see the formulas that read it.'))
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.tree = tree = QTreeWidget()
        tree.setHeaderLabels([self.tr("Parameter / reader"), self.tr("Type"), self.tr("File"), self.tr("Preview")])
        for i in range(3):
            tree.header().setSectionResizeMode(i, QHeaderView.ResizeMode.ResizeToContents)
        layout.addWidget(tree)
        info = describe(effect)
        inferred = [dict(name=row["inferred_name"], kind=row["inferred_kind"], default=None, readers=row["readers"])
                    for row in info["undeclared"] if row["inferred_name"]]
        for row in info["parameters"] + inferred:
            name, kind = row["name"], row["kind"]
            label = kind or self.tr("Type {0}").format(row["type"])
            if "range" in row:
                label = "{:g} … {:g}".format(*row["range"])
            default = json.dumps(row["default"]) if kind else ""
            top = QTreeWidgetItem(tree, [name, label, default if row not in inferred else self.tr("Inferred")])
            self.readers(top, row)
            if kind:
                self.edits[name] = edit = QLineEdit()
                edit.setClearButtonEnabled(True)
                edit.setPlaceholderText({"rgba": "[255, 255, 255, 255]", "bool": "true / false",
                                         "joint": '"JointName"'}.get(kind, ""))
                if name in current:
                    edit.setText(json.dumps(current[name]))
                tree.setItemWidget(top, 3, edit)
        for row in info["undeclared"]:
            if not row["inferred_name"]:
                self.readers(QTreeWidgetItem(tree, [f"#{row['hash']:08X}", self.tr("Undeclared")]), row)
        self.warning = QLabel()
        self.warning.setWordWrap(True)
        layout.addWidget(self.warning)
        b = QDialogButtonBox.StandardButton
        buttons = QDialogButtonBox(b.Ok | b.Cancel | b.Reset)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        buttons.button(b.Reset).clicked.connect(self.reset)
        layout.addWidget(buttons)

    def readers(self, top, row):
        for ref in row["readers"]:
            title = "{scope}  #{container}   {type} [{item}]   {slot}".format(**ref)
            child = QTreeWidgetItem(top, [title])
            child.setFirstColumnSpanned(True)

    def reset(self):
        for edit in self.edits.values():
            edit.clear()
        self.warning.clear()

    def accept(self):
        selected = {}
        for name, edit in self.edits.items():
            if text := edit.text().strip():
                try:
                    raw = json.loads(text)
                    curves(self.effect, {name: raw})
                except ValueError as error:
                    self.warning.setText(f"{name} — {error}")
                    edit.setFocus()
                    return
                selected[name] = raw
        self.selected = selected
        super().accept()
