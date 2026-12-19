"""Scene group chooser. Checked rows are combined within each file."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QHeaderView, QLabel, QTreeWidget, QTreeWidgetItem, QVBoxLayout

from ..playback.selection import ROOT


class GroupDialog(QDialog):
    def __init__(self, parent, sources, current):
        super().__init__(parent)
        self.setWindowTitle(self.tr("Effect groups"))
        self.resize(520, 460)
        layout = QVBoxLayout(self)
        hint = QLabel(self.tr("Double-click a group to isolate it in its file. Check more to combine them. "
                              "Ungrouped emitters always play."))
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.tree = tree = QTreeWidget(self)
        tree.setHeaderLabels([self.tr("File / group"), self.tr("Emitters")])
        tree.header().setStretchLastSection(False)
        tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        tree.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        tree.setUniformRowHeights(True)
        tree.setExpandsOnDoubleClick(False)
        layout.addWidget(tree)
        self.sources = {}
        for key, source in sources.items():
            if not source["groups"]:
                continue
            name = key.removesuffix(source["suffix"])
            title = self.tr("This effect") if name == ROOT else name
            for suffix in source["suffix"].split("#")[1:]:
                title += self.tr(" / action {0}, item {1}").format(*suffix.split("."))
            top = QTreeWidgetItem(tree, [title, self.tr("{0} ungrouped").format(len(source["ungrouped"]))])
            self.sources[key] = top
            top.setToolTip(0, source["path"] or title)
            top.setFlags(top.flags() | Qt.ItemFlag.ItemIsAutoTristate | Qt.ItemFlag.ItemIsUserCheckable)
            for row in source["groups"]:
                name = row["name"]
                item = QTreeWidgetItem(top, [name, str(len(row["indices"]))])
                item.setToolTip(0, ", ".join(map(str, row["indices"])))
                checked = key not in current or name in current[key]
                item.setCheckState(0, Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
            top.setExpanded(True)
        tree.itemDoubleClicked.connect(self.isolate)
        b = QDialogButtonBox.StandardButton
        buttons = QDialogButtonBox(b.Ok | b.Cancel | b.Reset)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        buttons.button(b.Reset).clicked.connect(self.reset)
        layout.addWidget(buttons)

    def reset(self):
        for top in self.sources.values():
            top.setCheckState(0, Qt.CheckState.Checked)

    def isolate(self, item, column):
        top = item.parent()
        if top is None:
            item.setExpanded(not item.isExpanded())
        else:
            top.setCheckState(0, Qt.CheckState.Unchecked)
            item.setCheckState(0, Qt.CheckState.Checked)

    def selected(self):
        return {key: [top.child(i).text(0) for i in range(top.childCount())
                      if top.child(i).checkState(0) == Qt.CheckState.Checked]
                for key, top in self.sources.items() if top.checkState(0) != Qt.CheckState.Checked}
