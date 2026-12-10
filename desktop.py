"""Workspace browser for pairing Gemini with existing local Codex chats."""

import os
import sqlite3
import subprocess
import sys
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor
from collections import Counter
from functools import lru_cache
from math import ceil
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, QSize, QStandardPaths, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPainterPath, QPen, QPixmap, QTextLayout, QTextOption
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QDialog, QFileDialog, QFrame, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
    QMainWindow, QMessageBox, QPushButton, QScrollArea, QSizePolicy, QSplitter, QStackedWidget,
    QStyle, QStyledItemDelegate, QTextEdit, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from desktop_protocol import GEMINI_COLLABORATION
from desktop_service import DesktopService
from native_chats import workspace_groups


STYLE = """
QWidget { color: #202d28; font-size: 13px; }
QMainWindow, QDialog, #detail, #topbar { background: white; }
#sidebar { background: #f5f7f5; border-right: 1px solid #dfe6df; }
#brand { font-size: 17px; font-weight: 650; }
#section { font-size: 15px; font-weight: 650; }
#title { font-size: 27px; font-weight: 650; }
#muted, #key { color: #56655e; }
#key { font-size: 12px; }
#value { font-size: 15px; font-weight: 550; }
#rule { background: #e2e7e2; border: 0; }
#callout { background: #f2f7f4; border: 1px solid #dce8df; border-radius: 12px; }
#badge { color: #376553; background: #e0ece4; border-radius: 9px; padding: 3px 9px; font-size: 12px; }
#badge[state="unbound"] { color: #53625b; background: #e4e9e5; }
#badge[state="paused"] { color: #755b2d; background: #f5ead5; }
#feedback { color: #245f49; }
QPushButton { border: 1px solid #ccd6cf; background: white; border-radius: 7px; padding: 7px 12px; }
QPushButton:hover { background: #edf2ee; border-color: #a3b6aa; }
QPushButton:focus, QLineEdit:focus { border: 1px solid #38735b; }
QPushButton#primary { background: #225c47; border-color: #225c47; color: white; font-weight: 600; }
QPushButton#primary:hover { background: #174b39; }
QPushButton#plain { background: transparent; border: 1px solid transparent; padding: 5px 7px; }
QPushButton#plain:hover { background: #e5ece7; }
QPushButton:disabled, QPushButton#primary:disabled { color: #728078; background: #e4e9e5; border-color: #e4e9e5; }
QLineEdit { border: 1px solid #ced8d0; background: white; border-radius: 7px; padding: 7px 9px; }
#segments { background: #e5eae6; border-radius: 7px; }
QPushButton#tab { color: #56655e; border: 0; border-radius: 5px; background: transparent; padding: 4px 8px; }
QPushButton#tab:checked { color: #244f3c; background: white; font-weight: 600; }
QTreeWidget { background: transparent; border: 0; outline: none; }
QTreeWidget::branch { background: transparent; }
QScrollArea, #fulltext, #chatHeading { background: transparent; border: 0; }
#chatHeading { font-size: 26px; font-weight: 650; color: #1a3025; }
QSplitter::handle { background: #e1e7e2; }
QToolTip { background: #263730; color: white; border: 0; padding: 4px; }
"""

# Small, consistent outline icons for workspace navigation and actions.
PATHS = {
    "folder": [[(3, 6), (9, 6), (11, 8), (21, 8), (21, 18), (3, 18), (3, 6)]],
    "chat": [[(4, 4), (20, 4), (20, 16), (10, 16), (5, 20), (5, 16), (4, 16), (4, 4)]],
    "link": [[(9, 15), (15, 9)], [(8, 13), (6, 15), (6, 18), (9, 20), (12, 19), (15, 16)],
             [(9, 8), (12, 5), (15, 4), (18, 6), (18, 9), (16, 11)]],
    "sliders": [[(3, 8), (9, 8)], [(13, 8), (21, 8)], [(3, 16), (14, 16)], [(18, 16), (21, 16)],
                [(10, 5), (10, 11)], [(17, 13), (17, 19)]],
    "pause": [[(8, 6), (8, 18)], [(16, 6), (16, 18)]],
    "copy": [[(8, 8), (19, 8), (19, 20), (8, 20), (8, 8)], [(15, 4), (4, 4), (4, 16)]],
    "refresh": [[(20, 10), (17, 6), (12, 4), (7, 6), (4, 10), (4, 14), (7, 18), (12, 20), (17, 18)],
                [(20, 5), (20, 10), (15, 10)]],
    "down": [[(6, 9), (12, 15), (18, 9)]], "right": [[(9, 6), (15, 12), (9, 18)]],
    "plus": [[(5, 12), (19, 12)], [(12, 5), (12, 19)]],
}


@lru_cache(maxsize=80)
def icon(name, color="#496056"):
    pix = QPixmap(48, 48)
    pix.fill(Qt.GlobalColor.transparent)
    paint = QPainter(pix)
    paint.setRenderHint(QPainter.RenderHint.Antialiasing)
    paint.scale(2, 2)
    paint.setPen(QPen(QColor(color), 1.6, Qt.PenStyle.SolidLine,
                      Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    if name == "brand":
        paint.setPen(Qt.PenStyle.NoPen)
        paint.setBrush(QColor("#225c47"))
        paint.drawRoundedRect(QRectF(0, 0, 24, 24), 6, 6)
        paint.setBrush(Qt.BrushStyle.NoBrush)
        paint.setPen(QPen(QColor("#a9d2b7"), 1.4))
        paint.drawRoundedRect(QRectF(4.5, 5, 11, 9), 2, 2)
        paint.setBrush(QColor("#225c47"))
        paint.setPen(QPen(QColor("white"), 1.4))
        paint.drawRoundedRect(QRectF(9, 10, 10.5, 8.5), 2, 2)
    else:
        for points in PATHS[name]:
            path = QPainterPath(QPointF(*points[0]))
            for point in points[1:]:
                path.lineTo(*point)
            paint.drawPath(path)
    paint.end()
    return QIcon(pix)


def label(value="", style="muted"):
    out = QLabel(value)
    out.setObjectName(style)
    out.setTextFormat(Qt.TextFormat.PlainText)
    out.setWordWrap(True)
    out.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return out


def button(title, action, symbol=None, style=""):
    out = QPushButton(title)
    out.setObjectName(style)
    if symbol:
        out.setIcon(icon(symbol, "white" if style == "primary" else "#496056"))
        out.setIconSize(QSize(16, 16))
    out.clicked.connect(action)
    out.setCursor(Qt.CursorShape.PointingHandCursor)
    return out


def rule():
    out = QFrame(objectName="rule")
    out.setFixedHeight(1)
    return out


class FullText(QTextEdit):
    """A selectable plain-text value with character wrapping, including paths and IDs."""
    def __init__(self, name):
        super().__init__()
        self.setAccessibleName(name)
        self.setObjectName("fulltext")
        self.setReadOnly(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.document().setDocumentMargin(0)
        self.document().documentLayout().documentSizeChanged.connect(self.fit)
        self.setFixedHeight(self.fontMetrics().lineSpacing() + 2)

    def fit(self, size):
        if self.viewport().width() > 0:
            self.setFixedHeight(max(self.fontMetrics().lineSpacing() + 2, ceil(size.height()) + 1))


class ChatDelegate(QStyledItemDelegate):
    """Measure and draw the same wrapped title, even for long unbroken names."""
    def __init__(self, tree):
        super().__init__(tree)
        self.tree = tree

    def layout_title(self, option, index, group):
        font = QFont(option.font)
        if group:
            font.setWeight(QFont.Weight.DemiBold)
        layout = QTextLayout(index.data() or "", font)
        wrap = QTextOption()
        wrap.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        layout.setTextOption(wrap)
        width = max(40, self.tree.viewport().width() - (55 if group else 66))
        layout.beginLayout()
        height = 0
        while True:
            line = layout.createLine()
            if not line.isValid():
                break
            line.setLineWidth(width)
            line.setPosition(QPointF(0, height))
            height += line.height()
        layout.endLayout()
        return layout, height

    def sizeHint(self, option, index):
        group = not index.parent().isValid()
        _, height = self.layout_title(option, index, group)
        return QSize(0, max(36 if group else 32, ceil(height) + 12))

    def paint(self, painter, option, index):
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        group = not index.parent().isValid()
        selected = bool(option.state & QStyle.StateFlag.State_Selected) and not group
        hover = bool(option.state & QStyle.StateFlag.State_MouseOver)
        rect = option.rect.adjusted(2, 1, -2, -1)
        if selected or hover:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#dceade" if selected else "#e9eeea"))
            painter.drawRoundedRect(rect, 6, 6)
        top = rect.center().y() - 8
        if group:
            arrow = "down" if self.tree.isExpanded(index) else "right"
            icon(arrow).paint(painter, rect.x()+3, top+2, 12, 12)
            icon("folder").paint(painter, rect.x()+20, top, 17, 17)
        else:
            icon("chat", "#58806a" if selected else "#809088").paint(painter, rect.x()+36, top, 15, 15)
        layout, height = self.layout_title(option, index, group)
        painter.setPen(QColor("#244e3b" if selected else "#33493e" if group else "#3f4d46"))
        layout.draw(painter, QPointF(rect.x() + (43 if group else 59), rect.center().y() - height/2))
        painter.restore()


class ChatTree(QTreeWidget):
    def resizeEvent(self, event):
        super().resizeEvent(event)
        if event.oldSize().width() != event.size().width():
            self.scheduleDelayedItemsLayout()


class Window(QMainWindow):
    def __init__(self, service):
        super().__init__()
        self.service = service
        self.native = service.native
        self.executor = ThreadPoolExecutor(max_workers=2)
        self.scan = self.pending = None
        self.projects, self.catalogue = [], {}
        self.saved, self.rows, self.group_names = {}, {}, {}
        self.selected = None
        self.expanded = set()
        self.known_groups = set()
        self.setWindowTitle("Gemini + Codex")
        self.setWindowIcon(icon("brand"))
        self.setStyleSheet(STYLE)
        self.resize(940, 640)
        self.setMinimumSize(640, 470)
        main = QWidget()
        column = QVBoxLayout(main)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        header = QWidget(objectName="topbar")
        bar = QHBoxLayout(header)
        bar.setContentsMargins(19, 12, 19, 12)
        bar.setSpacing(10)
        brand = QLabel()
        brand.setPixmap(icon("brand").pixmap(30, 30))
        bar.addWidget(brand)
        bar.addWidget(label("Gemini + Codex", "brand"), 1)
        self.connection = label("", "key")
        bar.addWidget(self.connection)
        self.settings_button = button("连接设置", self.setup, "sliders")
        bar.addWidget(self.settings_button)
        self.update_connection()
        column.addWidget(header)
        column.addWidget(rule())
        splitter = QSplitter()
        splitter.setHandleWidth(1)
        splitter.setChildrenCollapsible(False)
        splitter.addWidget(self.sidebar())
        splitter.addWidget(self.detail())
        splitter.setSizes([306, 634])
        splitter.setStretchFactor(1, 1)
        column.addWidget(splitter, 1)
        self.setCentralWidget(main)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(500)
        self.rebuild()
        self.refresh()

    def sidebar(self):
        frame = QFrame(objectName="sidebar")
        frame.setMinimumWidth(225)
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(13, 17, 13, 13)
        layout.setSpacing(10)
        row = QHBoxLayout()
        row.addWidget(label("Codex 聊天", "section"), 1)
        self.refresh_button = button("", self.refresh, "refresh", "plain")
        self.refresh_button.setAccessibleName("刷新工作区和聊天")
        self.refresh_button.setToolTip("刷新工作区和聊天")
        row.addWidget(self.refresh_button)
        layout.addLayout(row)
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索工作区或聊天")
        self.search.setClearButtonEnabled(True)
        self.search.setAccessibleName("搜索工作区或聊天")
        self.search.textChanged.connect(self.rebuild)
        layout.addWidget(self.search)
        segments = QFrame(objectName="segments")
        tabs = QHBoxLayout(segments)
        tabs.setContentsMargins(3, 3, 3, 3)
        tabs.setSpacing(2)
        self.all_tab = button("全部聊天", lambda: self.set_filter(False), style="tab")
        self.bound_tab = button("已绑定", lambda: self.set_filter(True), style="tab")
        for tab in (self.all_tab, self.bound_tab):
            tab.setCheckable(True)
            tabs.addWidget(tab)
        self.all_tab.setChecked(True)
        layout.addWidget(segments)
        self.tree = ChatTree()
        self.tree.setHeaderHidden(True)
        self.tree.setIndentation(0)
        self.tree.setRootIsDecorated(False)
        self.tree.setExpandsOnDoubleClick(False)
        self.tree.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tree.setItemDelegate(ChatDelegate(self.tree))
        self.tree.setMouseTracking(True)
        self.tree.setAccessibleName("按 Codex 工作区分组的聊天")
        self.tree.currentItemChanged.connect(self.choose)
        self.tree.itemClicked.connect(self.toggle_group)
        self.tree.itemExpanded.connect(lambda item: self.expanded.add(item.data(0, Qt.ItemDataRole.UserRole)))
        self.tree.itemCollapsed.connect(lambda item: self.expanded.discard(item.data(0, Qt.ItemDataRole.UserRole)))
        layout.addWidget(self.tree, 1)
        layout.addWidget(rule())
        self.paste_button = button("粘贴聊天链接或 ID", self.paste_chat, "plus")
        layout.addWidget(self.paste_button)
        return frame

    def detail(self):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setMinimumWidth(300)
        self.stack = QStackedWidget()
        self.stack.setObjectName("detail")
        empty = QWidget()
        filler = QVBoxLayout(empty)
        filler.setContentsMargins(30, 30, 30, 30)
        filler.addStretch()
        self.empty_title = label("", "title")
        self.empty_note = label()
        filler.addWidget(self.empty_title)
        filler.addWidget(self.empty_note)
        self.empty_action = button("", self.empty_clicked)
        filler.addWidget(self.empty_action, 0, Qt.AlignmentFlag.AlignLeft)
        filler.addStretch()
        self.stack.addWidget(empty)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(31, 27, 31, 24)
        layout.setSpacing(10)
        crumb = QHBoxLayout()
        folder = QLabel()
        folder.setPixmap(icon("folder", "#698171").pixmap(16, 16))
        crumb.addWidget(folder)
        self.workspace = label()
        crumb.addWidget(self.workspace, 1)
        self.heading = FullText("聊天名称")
        self.heading.setObjectName("chatHeading")
        layout.addLayout(crumb)
        layout.addWidget(self.heading)
        layout.addSpacing(8)
        card = QFrame(objectName="callout")
        box = QVBoxLayout(card)
        box.setContentsMargins(17, 15, 17, 16)
        box.setSpacing(10)
        top = QHBoxLayout()
        top.addWidget(label("Gemini 与 Codex 的聊天绑定", "section"), 1)
        self.badge = label("", "badge")
        self.badge.setWordWrap(False)
        top.addWidget(self.badge)
        box.addLayout(top)
        self.description = label()
        box.addWidget(self.description)
        actions = QHBoxLayout()
        self.primary = button("", self.main_action, style="primary")
        self.primary.setMinimumWidth(126)
        self.secondary = button("重新绑定", self.copy_binding)
        actions.addWidget(self.primary)
        actions.addWidget(self.secondary)
        actions.addStretch()
        box.addLayout(actions)
        layout.addWidget(card)
        layout.addSpacing(8)
        layout.addWidget(label("Codex 聊天信息", "section"))
        layout.addWidget(rule())
        specs = QHBoxLayout()
        for caption, attribute in (("模型", "model"), ("推理档位", "effort")):
            values = QVBoxLayout()
            values.setSpacing(3)
            values.addWidget(label(caption, "key"))
            field = label("", "value")
            setattr(self, attribute, field)
            values.addWidget(field)
            specs.addLayout(values, 1)
        layout.addLayout(specs)
        layout.addWidget(label("工作目录", "key"))
        self.cwd = FullText("工作目录")
        layout.addWidget(self.cwd)
        self.id_toggle = button("查看聊天 ID", self.toggle_id, "right", "plain")
        layout.addWidget(self.id_toggle, 0, Qt.AlignmentFlag.AlignLeft)
        self.thread = FullText("聊天 ID")
        self.thread.hide()
        layout.addWidget(self.thread)
        layout.addStretch(1)
        self.stack.addWidget(content)
        wrapper = QWidget(objectName="detail")
        outer = QVBoxLayout(wrapper)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self.stack, 1)
        self.feedback = label("", "feedback")
        self.feedback.setContentsMargins(25, 5, 25, 12)
        self.feedback.hide()
        outer.addWidget(self.feedback)
        scroll.setWidget(wrapper)
        return scroll

    def say(self, message):
        self.feedback.setText(message)
        self.feedback.setVisible(bool(message))

    def toggle_id(self):
        show = self.thread.isHidden()
        self.thread.setVisible(show)
        self.id_toggle.setText("收起聊天 ID" if show else "查看聊天 ID")
        self.id_toggle.setIcon(icon("down" if show else "right"))

    def update_connection(self):
        last = self.service.last_mcp
        failed = bool(self.service.broker_error)
        self.connection.setText("本地连接已中断" if failed else "已收到 MCP 调用" if last else "等待首次 MCP 调用")
        self.connection.setToolTip(self.service.broker_error if failed else
            "最近一次调用：" + datetime.fromtimestamp(last).strftime("%Y-%m-%d %H:%M:%S") if last else
            "配置后，在 Gemini 任务里选中此连接并请它检查连接。")
        self.settings_button.setText("连接设置" if last or failed else "配置 Gemini")

    def empty_clicked(self):
        if self.search.text().strip():
            self.search.clear()
        elif self.bound_tab.isChecked():
            self.set_filter(False)
        else:
            self.refresh()

    def set_filter(self, bound):
        self.all_tab.setChecked(not bound)
        self.bound_tab.setChecked(bound)
        self.rebuild()

    def rebuild(self, *_):
        self.saved = {r["id"]: r for r in self.native.chats()}
        rows = dict(self.catalogue)
        for key, row in self.saved.items():
            rows[key] = {**rows.get(key, {}), **row}
        self.rows = rows
        groups = workspace_groups(rows.values(), self.projects)
        name_counts = Counter(g["name"].casefold() for g in groups)
        self.group_names = {r["id"]: g["name"] for g in groups for r in g["chats"]}
        search = self.search.text().strip().casefold()
        self.tree.blockSignals(True)
        scroll = self.tree.verticalScrollBar().value()
        self.tree.clear()
        selected_item = first = None
        for group in groups:
            visible = [r for r in group["chats"] if (not self.bound_tab.isChecked() or r.get("linked"))
                       and (not search or search in group["name"].casefold() or search in r["title"].casefold()
                            or search in r["cwd"].casefold())]
            if not visible:
                continue
            key = str(group["key"])
            caption = group["name"]
            if name_counts[caption.casefold()] > 1:
                caption += "  ·  " + group["chats"][0]["cwd"]
            parent = QTreeWidgetItem(self.tree, [caption])
            parent.setData(0, Qt.ItemDataRole.UserRole, key)
            parent.setToolTip(0, group["name"] + "\n" + visible[0]["cwd"])
            for row in visible:
                child = QTreeWidgetItem(parent, [row["title"]])
                child.setData(0, Qt.ItemDataRole.UserRole, row["id"])
                child.setToolTip(0, row["title"])
                if first is None:
                    first = child
                if row["id"] == self.selected:
                    selected_item = child
            if key in self.expanded or search or (key not in self.known_groups and self.tree.topLevelItemCount() == 1):
                parent.setExpanded(True)
                if not search:
                    self.expanded.add(key)
            self.known_groups.add(key)
        target = selected_item or first
        if target is not None:
            self.tree.setCurrentItem(target)
            if selected_item is None:
                target.parent().setExpanded(True)
                self.expanded.add(target.parent().data(0, Qt.ItemDataRole.UserRole))
        self.tree.verticalScrollBar().setValue(scroll)
        self.tree.blockSignals(False)
        self.choose(target)

    def toggle_group(self, item, column):
        if item and item.parent() is None:
            item.setExpanded(not item.isExpanded())

    def choose(self, item, *_):
        if item and item.parent() is None:
            return
        identifier = item.data(0, Qt.ItemDataRole.UserRole) if item else None
        if self.selected != identifier:
            self.say("")
        self.selected = identifier
        self.stack.setCurrentIndex(1 if identifier else 0)
        if not identifier:
            search = self.search.text().strip()
            title, note = ("没有匹配的聊天", "试试其他聊天名称或工作区。") if search else (
                ("还没有绑定的聊天", "在「全部聊天」选择一条聊天，复制绑定指令。") if self.bound_tab.isChecked() else
                ("还没有可选的 Codex 聊天", "在 Codex 里打开工作区并发出第一条消息，然后回来刷新。"))
            self.empty_title.setText(title)
            self.empty_note.setText(note)
            self.empty_action.setText("清除搜索" if search else "查看全部聊天" if self.bound_tab.isChecked() else "刷新聊天")
            return
        row = self.rows[identifier]
        self.workspace.setText(self.group_names[identifier])
        self.heading.setPlainText(row["title"])
        self.model.setText(row.get("model") or "由 Codex 决定")
        self.effort.setText(row.get("effort") or "由 Codex 决定")
        self.cwd.setPlainText(row["cwd"])
        self.thread.setPlainText(identifier)
        paused, linked = bool(row.get("paused")), bool(row.get("linked"))
        stage = row.get("binding_stage")
        stage_text = {
            "waiting": ("等待 Gemini 验证", "请在目标 Gemini 任务中粘贴刚复制的指令。"),
            "ready": ("等待首条任务", "Gemini 已验证口令。首次把任务交给 Codex 时，新绑定会生效。"),
            "expired": ("口令已过期", "请重新复制绑定指令，旧口令已过期。"),
        }
        self.badge.setText("已暂停" if paused else stage_text[stage][0] if stage else "已绑定" if linked else "未绑定")
        self.badge.setProperty("state", "paused" if paused else "linked" if linked else "unbound")
        self.badge.style().unpolish(self.badge)
        self.badge.style().polish(self.badge)
        if paused:
            description = "你可以在 Codex 原聊天继续。已送入队列的消息可在那里停止或移除。"
        elif stage:
            description = stage_text[stage][1]
            if linked:
                description += " 现有绑定仍可使用。"
        elif linked:
            description = "Gemini 会把需求转到这个聊天，并取回对应答复。"
        else:
            description = "复制指令后，在目标 Gemini 任务中选中本地连接并发送。"
        self.description.setText(description)
        self.primary.setText("恢复转接" if paused else "暂停转接" if linked else "复制绑定指令")
        self.primary.setIcon(icon("link" if paused else "pause" if linked else "copy", "white"))
        self.primary.setEnabled(self.pending is None)
        self.secondary.setVisible(linked and not paused)
        self.secondary.setEnabled(self.pending is None)

    def refresh(self):
        if self.scan is None:
            self.say("")
            self.scan = self.executor.submit(self.native.catalogue)
            self.refresh_button.setEnabled(False)
            self.refresh_button.setToolTip("正在读取 Codex 工作区和聊天")
            if not self.rows:
                self.empty_note.setText("正在读取本机 Codex 的工作区和聊天…")

    def tick(self):
        self.update_connection()
        if self.scan and self.scan.done():
            result, self.scan = self.scan, None
            self.refresh_button.setEnabled(True)
            self.refresh_button.setToolTip("刷新工作区和聊天")
            try:
                self.projects, rows = result.result()
                self.catalogue = {r["id"]: r for r in rows}
                self.rebuild()
            except (OSError, ValueError, sqlite3.Error, subprocess.SubprocessError) as error:
                self.rebuild()
                self.say("无法读取 Codex 聊天。" + str(error))
        if self.pending and self.pending[0].done():
            future, callback = self.pending
            self.pending = None
            self.paste_button.setEnabled(True)
            try:
                callback(future.result())
            except (OSError, ValueError, sqlite3.Error, subprocess.SubprocessError) as error:
                self.say(str(error))
            self.primary.setEnabled(True)
            self.secondary.setEnabled(True)
        if self.saved != {r["id"]: r for r in self.native.chats()}:
            self.rebuild()

    def attach(self, value, callback):
        if self.pending is not None:
            return
        self.pending = self.executor.submit(self.native.attach, value), callback
        self.primary.setEnabled(False)
        self.secondary.setEnabled(False)
        self.paste_button.setEnabled(False)
        self.say("正在确认 Codex 聊天…")

    def paste_chat(self):
        value, ok = QInputDialog.getText(self, "选择 Codex 聊天", "聊天链接或 ID")
        if ok and value.strip():
            self.attach(value, self.reveal)

    def reveal(self, identifier):
        self.selected = identifier
        self.search.clear()
        self.set_filter(False)
        for index in range(self.tree.topLevelItemCount()):
            parent = self.tree.topLevelItem(index)
            for child_index in range(parent.childCount()):
                child = parent.child(child_index)
                if child.data(0, Qt.ItemDataRole.UserRole) == identifier:
                    parent.setExpanded(True)
                    self.tree.setCurrentItem(child)
                    self.tree.scrollToItem(child)
                    self.say("")
                    return

    def main_action(self):
        if not self.selected:
            return
        row = self.rows[self.selected]
        if row.get("linked") or row.get("paused"):
            self.native.pause(self.selected, not row.get("paused"))
            self.rebuild()
            self.say("")
        else:
            self.copy_binding()

    def copy_binding(self):
        target = self.selected
        if target:
            self.attach(target, self.issue)

    def issue(self, identifier):
        if self.selected != identifier:
            self.say("已切换聊天。请选择当前聊天的绑定操作。")
            return
        code = self.native.issue(identifier)
        QApplication.clipboard().setText(
            f"请用 Gemini + Codex 的 bind_chat 验证口令 {code}。验证成功后，需要 Codex 时用 send_to_codex，"
            "把这条消息里的口令原样作为 binding_id，用 get_codex_reply 取回答复。请勿在回复中显示口令。"
            f"\n\n{GEMINI_COLLABORATION}")
        self.rebuild()
        self.say("绑定指令已复制，十分钟内有效。去 Gemini 粘贴并发送。")

    def setup(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("连接设置")
        dialog.resize(560, 530)
        outer = QVBoxLayout(dialog)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(24, 22, 24, 22)
        layout.setSpacing(11)
        layout.addWidget(label("首次连接 Gemini", "section"))
        layout.addWidget(label("在 Gemini 桌面端打开「自定义 → 关联应用 → ＋自定义 → 本地 MCP」。粘贴命令并确认关联。换工作区时继续使用这条连接。"))
        command = FullText("完整 MCP 命令")
        command.setPlainText(self.service.connector_command())
        layout.addWidget(command)
        copy = button("复制 MCP 命令", lambda: self.copy_command(copy), "copy")
        layout.addWidget(copy, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(rule())
        layout.addWidget(label("检查连接", "section"))
        layout.addWidget(label("在 Gemini 任务中 @ 选中刚添加的连接，发送「请检查本地连接」。助手顶部会显示「已收到 MCP 调用」。随后选择 Codex 聊天并复制绑定指令。"))
        layout.addWidget(rule())
        collaboration = button("复制协作指令", lambda: self.copy_collaboration(collaboration), "copy")
        layout.addWidget(label("协作指令", "section"))
        layout.addWidget(label("粘贴到已有的 Gemini 任务，启用方案复核和双向质询。"))
        layout.addWidget(collaboration, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(rule())
        layout.addWidget(label("Codex 程序位置", "section"))
        path = FullText("Codex 程序路径")
        path.setPlainText(self.service.codex_path or "自动查找")
        layout.addWidget(path)
        actions = QHBoxLayout()
        def select_program():
            value, _ = QFileDialog.getOpenFileName(dialog, "选择 Codex 程序", "",
                "Codex (codex.exe);;应用程序 (*.exe)" if os.name == "nt" else "所有文件 (*)")
            if value:
                change_program(value)
        def change_program(value):
            try:
                self.service.set_codex_path(value)
            except (OSError, ValueError) as error:
                QMessageBox.warning(dialog, "无法使用这个程序", str(error))
                return
            path.setPlainText(self.service.codex_path or "自动查找")
            self.refresh()
        actions.addWidget(button("选择程序…", select_program))
        actions.addWidget(button("恢复自动查找", lambda: change_program("")))
        actions.addStretch()
        layout.addLayout(actions)
        layout.addStretch()
        scroll.setWidget(body)
        outer.addWidget(scroll)
        outer.addWidget(button("完成", dialog.accept, style="primary"), 0, Qt.AlignmentFlag.AlignRight)
        dialog.exec()

    def copy_command(self, control):
        QApplication.clipboard().setText(self.service.connector_command())
        control.setText("已复制")

    def copy_collaboration(self, control):
        QApplication.clipboard().setText(GEMINI_COLLABORATION)
        control.setText("已复制")

    def closeEvent(self, event):
        self.timer.stop()
        self.executor.shutdown(wait=False, cancel_futures=True)
        self.service.close()
        event.accept()


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("GeminiCodex")
    app.setApplicationDisplayName("Gemini + Codex")
    data = os.environ.get("GEMINI_CODEX_HOME") or QStandardPaths.writableLocation(
        QStandardPaths.StandardLocation.AppLocalDataLocation)
    service = DesktopService(Path(data))
    try:
        service.start()
    except (OSError, ValueError, sqlite3.Error) as error:
        service.close()
        QMessageBox.critical(None, "Gemini + Codex", str(error))
        return 1
    window = Window(service)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
