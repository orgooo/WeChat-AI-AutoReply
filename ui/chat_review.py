"""Native PySide6 chat review page.

Replaces the embedded noway ``/chat-review`` web page. All data comes from the
local noway HTTP API (plain JSON + Bearer token; the local runtime runs with
``chat_enc_mode=off``).
"""

from __future__ import annotations

import json
import queue
import sys
import threading
import traceback
from datetime import datetime

import requests
from PySide6.QtCore import QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QSizePolicy,
    QStyle,
    QStyledItemDelegate,
    QVBoxLayout,
    QWidget,
)

from ui.theme import LIGHT_PALETTE, build_ui_font
from ui.widgets import (
    BodyLabel,
    CaptionLabel,
    CardWidget,
    ComboBox,
    ConfirmDialog,
    LineEdit,
    ModernCheckBox,
    PrimaryPushButton,
    PushButton,
    ScrollArea,
    StrongBodyLabel,
    SubtitleLabel,
)

# Fixed light semantic colors (chat review page is not theme-aware)
_MUTED = "#667085"
_OK_COLOR = "#067647"
_ERR_COLOR = "#D92D20"

# Extra item role carrying whether the session's partner is in the denial list
_BLOCKED_ROLE = int(Qt.ItemDataRole.UserRole) + 1


def _set_label_color(label, color: str) -> None:
    label.setStyleSheet(f"color: {color};")


def _parse_color(text: str) -> QColor:
    """Parse hex or rgba(...) values."""
    if text.startswith("rgba"):
        inner = text[text.find("(") + 1 : text.find(")")]
        parts = [s.strip() for s in inner.split(",")]
        return QColor(int(parts[0]), int(parts[1]), int(parts[2]), int(float(parts[3]) * 255))
    return QColor(text)


def _fmt_ms(ms) -> str:
    """Format a millisecond timestamp like the web page's zh-CN locale output."""
    try:
        value = int(ms or 0)
    except (TypeError, ValueError):
        value = 0
    if value <= 0:
        return "-"
    try:
        return datetime.fromtimestamp(value / 1000.0).strftime("%Y/%m/%d %H:%M:%S")
    except (OverflowError, OSError, ValueError):
        return "-"


class _ChipLabel(CaptionLabel):
    """Small rounded stat chip in the page header (fixed light styling)."""

    def __init__(self, text: str, parent: QWidget | None = None):
        super().__init__(text, parent)
        self.setAlignment(Qt.AlignCenter)
        self.setMinimumHeight(24)
        p = LIGHT_PALETTE
        self.setStyleSheet(
            "QLabel {"
            f" background-color: {p['input_bg']};"
            f" color: {p['text_secondary']};"
            f" border: 1px solid {p['card_border']};"
            " border-radius: 11px; padding: 2px 9px;"
            "}"
        )


class _DangerButton(PushButton):
    """Red-tinted destructive action button matching the web page's btn-danger."""

    def __init__(self, text: str, parent: QWidget | None = None):
        super().__init__(text, parent=parent)
        self.setMinimumWidth(88)
        p = LIGHT_PALETTE
        bg = "#FEF3F2"
        hover = "#FEE4E2"
        pressed = "#FDD8D5"
        border = "#FECDCA"
        fg = "#D92D20"
        self.setStyleSheet(
            "QPushButton {"
            f" background-color: {bg}; color: {fg}; border: 1px solid {border};"
            " border-radius: 5px; padding: 4px 12px; min-height: 22px;"
            "}"
            "QPushButton:hover {"
            f" background-color: {hover}; border-color: {border};"
            "}"
            "QPushButton:pressed {"
            f" background-color: {pressed}; border-color: {border}; color: {fg};"
            "}"
            "QPushButton:disabled {"
            f" background-color: {p['input_disabled_bg']}; color: {p['text_muted']};"
            f" border-color: {p['card_border']};"
            "}"
        )


class _ElidedLabel(CaptionLabel):
    """Caption label that elides long text to the available width."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__("", parent)
        self._full_text = ""
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setMinimumWidth(40)
        _set_label_color(self, _MUTED)

    def setFullText(self, text: str) -> None:
        self._full_text = str(text or "")
        self.setToolTip(self._full_text)
        self._apply_elide()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._apply_elide()

    def _apply_elide(self) -> None:
        elided = self.fontMetrics().elidedText(
            self._full_text, Qt.TextElideMode.ElideRight, max(10, self.width())
        )
        QLabel.setText(self, elided)


class _ChatScrollArea(ScrollArea):
    """Scroll area that emits when its viewport size changes (for bubble widths)."""

    viewportResized = Signal()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.viewportResized.emit()


class _ChatBubble(QFrame):
    """One WeChat-style chat bubble; right click opens the action menu."""

    def __init__(self, msg: dict, on_context_menu, parent: QWidget | None = None):
        super().__init__(parent)
        self.msg = dict(msg or {})
        self._on_context_menu = on_context_menu
        outbound = str(self.msg.get("direction") or "") == "out"
        self.setObjectName("chatBubbleOut" if outbound else "chatBubbleIn")
        self.setFrameShape(QFrame.NoFrame)
        self.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Minimum)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("右键操作")

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 7, 10, 7)
        lay.setSpacing(3)

        content = str(self.msg.get("content") or "")
        txt = QLabel(content, self)
        txt.setWordWrap(True)
        txt.setFont(build_ui_font(13))
        txt.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        txt.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        txt.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)
        lay.addWidget(txt)

        rule_tag = str(self.msg.get("rule_tag") or "").strip()
        pool_tag = str(self.msg.get("pool_tag") or "").strip()
        if rule_tag or pool_tag:
            meta = " · ".join(part for part in (rule_tag, pool_tag) if part)
            lbl = CaptionLabel(meta, self)
            lbl.setFont(build_ui_font(11))
            lbl.setWordWrap(True)
            _set_label_color(lbl, _MUTED)
            lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            lay.addWidget(lbl)

        site_text = str(self.msg.get("site_text") or "")
        if site_text and site_text != content:
            lbl = CaptionLabel(f"站点回显：{site_text}", self)
            lbl.setFont(build_ui_font(11))
            lbl.setWordWrap(True)
            _set_label_color(lbl, _MUTED)
            lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            lay.addWidget(lbl)

    def contextMenuEvent(self, event) -> None:
        event.accept()
        self._on_context_menu(self.msg, event.globalPos())


class _SessionItemDelegate(QStyledItemDelegate):
    """Paints multi-line WeChat-style session rows from the item's UserRole dict."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._font_title = build_ui_font(13, QFont.Weight.DemiBold)
        self._font_sub = build_ui_font(12, QFont.Weight.Normal)
        self._font_outcome = build_ui_font(11, QFont.Weight.Normal)
        self._font_tag = build_ui_font(11, QFont.Weight.DemiBold)

    def sizeHint(self, option, index) -> QSize:
        fm_title = QFontMetrics(self._font_title)
        fm_sub = QFontMetrics(self._font_sub)
        fm_out = QFontMetrics(self._font_outcome)
        height = fm_title.height() + fm_sub.height() * 2 + fm_out.height() + 6 + 20
        return QSize(240, max(86, height))

    def paint(self, painter: QPainter, option, index) -> None:
        data = index.data(Qt.ItemDataRole.UserRole)
        if not isinstance(data, dict):
            data = {}
        blocked = bool(index.data(_BLOCKED_ROLE))
        p = LIGHT_PALETTE
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)

        painter.save()
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

            pill = QRectF(option.rect).adjusted(5, 2, -5, -2)
            if selected:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(_parse_color(p["selection_bg"]))
                painter.drawRoundedRect(pill, 8, 8)
                border = QColor(p["accent"])
                border.setAlpha(70)
                painter.setPen(QPen(border, 1))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRoundedRect(pill.adjusted(0.5, 0.5, -0.5, -0.5), 8, 8)
            elif hovered:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(_parse_color(p["nav_hover"]))
                painter.drawRoundedRect(pill, 8, 8)

            fm_title = QFontMetrics(self._font_title)
            fm_sub = QFontMetrics(self._font_sub)
            fm_out = QFontMetrics(self._font_outcome)

            content = pill.adjusted(10, 7, -10, -7)
            top = content.top()
            y = top

            badge = str(data.get("msgs") if data.get("msgs") is not None else 0)
            badge_w = max(28.0, float(fm_sub.horizontalAdvance(badge) + 4))
            title_h = float(fm_title.height())
            tag_h = 0.0
            tag_w = 0.0
            tag_gap = 6.0
            if blocked:
                fm_tag = QFontMetrics(self._font_tag)
                tag_w = float(fm_tag.horizontalAdvance("已拉黑") + 12)
                tag_h = float(fm_tag.height() + 4)
            tag_reserve = (tag_w + tag_gap) if blocked else 0.0
            avail_title = max(20.0, content.width() - badge_w - 8.0 - tag_reserve)

            user = str(data.get("user_id") or "-")
            gender = str(data.get("gender") or "-")
            user_draw = fm_title.elidedText(
                user, Qt.TextElideMode.ElideRight, max(12, int(avail_title))
            )
            painter.setFont(self._font_title)
            painter.setPen(QColor(p["accent"] if selected else p["text"]))
            painter.drawText(
                QRectF(content.left(), y, avail_title, title_h),
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                user_draw,
            )

            used = float(fm_title.horizontalAdvance(user_draw))
            remaining = avail_title - used - 2.0
            if remaining > 12.0:
                gender_text = f" · {gender}"
                gender_draw = fm_sub.elidedText(
                    gender_text, Qt.TextElideMode.ElideRight, max(8, int(remaining))
                )
                painter.setFont(self._font_sub)
                painter.setPen(_parse_color(p["text_muted"]))
                painter.drawText(
                    QRectF(content.left() + used + 2.0, y, remaining, title_h),
                    int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                    gender_draw,
                )

            painter.setFont(self._font_sub)
            painter.setPen(_parse_color(p["text_muted"]))
            painter.drawText(
                QRectF(content.right() - badge_w, y, badge_w, title_h),
                int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
                badge,
            )
            if blocked:
                tag_rect = QRectF(
                    content.right() - badge_w - tag_gap - tag_w,
                    y + (title_h - tag_h) / 2.0,
                    tag_w,
                    tag_h,
                )
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor("#FEE4E2"))
                painter.drawRoundedRect(tag_rect, 4, 4)
                painter.setFont(self._font_tag)
                painter.setPen(QColor("#B42318"))
                painter.drawText(
                    tag_rect,
                    int(Qt.AlignmentFlag.AlignCenter),
                    "已拉黑",
                )
            y += title_h + 2.0

            sub_h = float(fm_sub.height())
            first_line = _fmt_ms(data.get("first_ts"))
            painter.setFont(self._font_sub)
            painter.setPen(_parse_color(p["text_muted"]))
            painter.drawText(
                QRectF(content.left(), y, content.width(), sub_h),
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                fm_sub.elidedText(
                    first_line, Qt.TextElideMode.ElideRight, max(10, int(content.width()))
                ),
            )
            y += sub_h + 2.0

            last_line = str(data.get("last_content") or "-")
            painter.setPen(_parse_color(p["text_secondary"]))
            painter.drawText(
                QRectF(content.left(), y, content.width(), sub_h),
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                fm_sub.elidedText(
                    last_line, Qt.TextElideMode.ElideRight, max(10, int(content.width()))
                ),
            )
            y += sub_h + 2.0

            outcome = str(data.get("outcome") or data.get("leave_reason") or "")
            if outcome:
                painter.setFont(self._font_outcome)
                painter.setPen(_parse_color(p["text_muted"]))
                painter.drawText(
                    QRectF(content.left(), y, content.width(), float(fm_out.height())),
                    int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                    fm_out.elidedText(
                        outcome, Qt.TextElideMode.ElideRight, max(10, int(content.width()))
                    ),
                )
        finally:
            painter.restore()


class ChatReviewPage(QWidget):
    """Native chat review page backed by the local noway HTTP API.

    Features match ``ChatReviewPanel.tsx``: header stats, time/account/keyword
    filters, session list, WeChat-style detail view, right-click message
    actions (copy / deny phrase / always deny / block user), and pre-checks so
    completed actions are disabled or hidden.
    """

    def __init__(
        self,
        noway_port: int = 6656,
        tokens: dict | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self._noway_port = int(noway_port)
        self._auth_token = str((tokens or {}).get("AUTH_TOKEN") or "")
        self._timeout = 10.0
        self.setObjectName("chatReviewPage")

        # ---- state ----
        self._meta: dict = {}
        self._items: list[dict] = []
        self._sel: dict | None = None
        self._detail: dict | None = None
        self._detail_loading = False
        self._detail_failed = False
        self._always_set: set[str] = set()
        self._denied_pids: set[str] = set()
        self._blocked_local_adds: set[str] = set()
        self._phrase_denied = False
        self._pid_denied = False
        self._pid_checking = False
        self._list_loading = False
        self._action_busy = False
        self._populating_sessions = False
        self._note = ""
        self._err = ""
        self._bubbles: list[_ChatBubble] = []

        # request / callback sequencing (stale responses are ignored)
        self._meta_seq = 0
        self._always_seq = 0
        self._denied_seq = 0
        self._sessions_seq = 0
        self._session_seq = 0
        self._menu_seq = 0

        # thread -> UI queue polled by a QTimer on the GUI thread
        self._async_results: queue.Queue = queue.Queue()
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(50)
        self._poll_timer.timeout.connect(self._poll_async_results)
        self._poll_timer.start()

        self._build_ui()
        self._connect_signals()
        self._apply_chat_styles()
        self._update_stats()
        self._update_selected_header()
        self._update_controls()
        self.refresh()

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 16, 24, 18)
        root.setSpacing(12)

        # Header: title + description on the left, stats chips on the right
        header = QHBoxLayout()
        header.setSpacing(12)
        title_box = QVBoxLayout()
        title_box.setSpacing(2)
        title_box.addWidget(SubtitleLabel("聊天审查", self))
        desc = CaptionLabel(
            "回顾 noway 聊天记录，按时间、账号与关键词筛选；在消息上右键可复制、"
            "加入黑名单、永久拒绝或拉黑对方。",
            self,
        )
        desc.setWordWrap(True)
        title_box.addWidget(desc)
        header.addLayout(title_box, 1)

        chips = QHBoxLayout()
        chips.setSpacing(6)
        self.lblMetaTotal = _ChipLabel("共 - 条消息", self)
        self.lblMetaToday = _ChipLabel("今日 -", self)
        self.lblMetaTodayChats = _ChipLabel("今日会话 -", self)
        chips.addWidget(self.lblMetaTotal)
        chips.addWidget(self.lblMetaToday)
        chips.addWidget(self.lblMetaTodayChats)
        header.addLayout(chips, 0)
        root.addLayout(header)

        # Toolbar: filters
        self.toolCard = CardWidget(self)
        tl = QHBoxLayout(self.toolCard)
        tl.setContentsMargins(14, 10, 14, 10)
        tl.setSpacing(8)

        self.cmbRange = ComboBox(self.toolCard)
        self.cmbRange.addItem("今天", "today")
        self.cmbRange.addItem("近 24 小时", "24h")
        self.cmbRange.addItem("近 7 天", "7d")
        self.cmbRange.addItem("全部", "")
        self.cmbRange.setFixedWidth(120)
        self.cmbRange.setToolTip("时间范围")

        self.cmbAccount = ComboBox(self.toolCard)
        self.cmbAccount.addItem("全部账号", "")
        self.cmbAccount.setMinimumWidth(105)
        self.cmbAccount.setMaximumWidth(150)
        self.cmbAccount.setToolTip("账号")

        self.edtKeyword = LineEdit(self.toolCard)
        self.edtKeyword.setPlaceholderText("关键词…")
        self.edtKeyword.setClearButtonEnabled(True)
        self.edtKeyword.setMinimumWidth(130)
        self.edtKeyword.setToolTip("搜索会话内任意消息（输入后自动查询，也可按回车/点查询）")

        self.chkWithReply = ModernCheckBox("只看有回复", self.toolCard)
        self.chkWithReply.setToolTip("仅显示对方与我方都有消息的会话")

        self.btnQuery = PrimaryPushButton("search", "查询", self.toolCard)
        self.btnQuery.setMinimumWidth(86)

        tl.addWidget(self.cmbRange)
        tl.addWidget(self.cmbAccount)
        tl.addWidget(self.edtKeyword, 1)
        tl.addWidget(self.chkWithReply)
        tl.addWidget(self.btnQuery)
        root.addWidget(self.toolCard)

        # Feedback bar (result / error)
        self.msgCard = CardWidget(self)
        ml = QHBoxLayout(self.msgCard)
        ml.setContentsMargins(14, 8, 14, 8)
        ml.setSpacing(8)
        self.lblNote = BodyLabel("", self.msgCard)
        _set_label_color(self.lblNote, _OK_COLOR)
        self.lblNote.setWordWrap(True)
        self.lblNote.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.lblErr = BodyLabel("", self.msgCard)
        _set_label_color(self.lblErr, _ERR_COLOR)
        self.lblErr.setWordWrap(True)
        self.lblErr.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        ml.addWidget(self.lblNote, 1)
        ml.addWidget(self.lblErr, 1)
        self.msgCard.setVisible(False)
        root.addWidget(self.msgCard)

        # Split: session list (left) + chat detail (right)
        split = QHBoxLayout()
        split.setSpacing(12)

        self.leftCard = CardWidget(self)
        self.leftCard.setFixedWidth(320)
        ll = QVBoxLayout(self.leftCard)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(0)

        left_head = QWidget(self.leftCard)
        lh = QHBoxLayout(left_head)
        lh.setContentsMargins(14, 10, 14, 10)
        lh.setSpacing(8)
        lh.addWidget(StrongBodyLabel("会话", left_head))
        lh.addStretch(1)
        self.lblSessionCount = CaptionLabel("0 个", left_head)
        _set_label_color(self.lblSessionCount, _MUTED)
        lh.addWidget(self.lblSessionCount)
        ll.addWidget(left_head)

        left_div = QFrame(self.leftCard)
        left_div.setObjectName("sidebarDivider")
        left_div.setFrameShape(QFrame.NoFrame)
        ll.addWidget(left_div)

        list_wrap = QVBoxLayout()
        list_wrap.setContentsMargins(3, 4, 3, 6)
        list_wrap.setSpacing(0)
        self.listSessions = QListWidget(self.leftCard)
        self.listSessions.setItemDelegate(_SessionItemDelegate(self.listSessions))
        self.listSessions.setUniformItemSizes(True)
        self.listSessions.setSpacing(0)
        self.listSessions.setMouseTracking(True)
        self.listSessions.viewport().setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.listSessions.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.listSessions.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.listSessions.setSelectionMode(QListWidget.SelectionMode.SingleSelection)
        self.listSessions.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        self.lblSessionsEmpty = CaptionLabel("加载中…", self.leftCard)
        _set_label_color(self.lblSessionsEmpty, _MUTED)
        self.lblSessionsEmpty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lblSessionsEmpty.setWordWrap(True)
        self.listSessions.setVisible(False)
        self.lblSessionsEmpty.setVisible(True)

        list_wrap.addWidget(self.listSessions, 1)
        list_wrap.addWidget(self.lblSessionsEmpty, 1)
        ll.addLayout(list_wrap, 1)

        self.rightCard = CardWidget(self)
        rl = QVBoxLayout(self.rightCard)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(0)

        right_head = QWidget(self.rightCard)
        rh = QHBoxLayout(right_head)
        rh.setContentsMargins(14, 10, 14, 10)
        rh.setSpacing(8)
        rh.addWidget(StrongBodyLabel("会话详情", right_head))
        self.lblSelInfo = _ElidedLabel(right_head)
        rh.addWidget(self.lblSelInfo, 1)
        self.btnBlock = _DangerButton("拉黑此人", right_head)
        rh.addWidget(self.btnBlock, 0)
        rl.addWidget(right_head)

        right_div = QFrame(self.rightCard)
        right_div.setObjectName("sidebarDivider")
        right_div.setFrameShape(QFrame.NoFrame)
        rl.addWidget(right_div)

        self.chatScroll = _ChatScrollArea(self.rightCard)
        self.chatScroll.setWidgetResizable(True)
        self.chatBody = QWidget()
        self.chatBody.setObjectName("chatReviewBody")
        self.chatLayout = QVBoxLayout(self.chatBody)
        self.chatLayout.setContentsMargins(12, 12, 12, 12)
        self.chatLayout.setSpacing(8)
        self.chatScroll.setWidget(self.chatBody)
        rl.addWidget(self.chatScroll, 1)

        split.addWidget(self.leftCard, 0)
        split.addWidget(self.rightCard, 1)
        root.addLayout(split, 1)

    def _connect_signals(self) -> None:
        self.cmbRange.currentIndexChanged.connect(self._on_filter_changed)
        self.cmbAccount.currentIndexChanged.connect(self._on_filter_changed)
        self.chkWithReply.toggled.connect(self._on_filter_changed)
        self.btnQuery.clicked.connect(self._on_query_clicked)
        self.edtKeyword.returnPressed.connect(self._on_query_clicked)
        self._keyword_timer = QTimer(self)
        self._keyword_timer.setSingleShot(True)
        self._keyword_timer.setInterval(350)
        self._keyword_timer.timeout.connect(self._load_sessions)
        self.edtKeyword.textChanged.connect(self._on_keyword_changed)
        self.listSessions.currentItemChanged.connect(self._on_current_session_changed)
        self.btnBlock.clicked.connect(self._block_user)
        self.chatScroll.viewportResized.connect(self._on_chat_viewport_resized)

    # ------------------------------------------------------------------
    # Async plumbing
    # ------------------------------------------------------------------
    def _run_async(self, fn, callback) -> None:
        """Run *fn* on a daemon thread and deliver (ok, payload) on the UI thread."""
        results = self._async_results

        def worker() -> None:
            try:
                results.put((callback, True, fn()))
            except Exception as exc:  # noqa: BLE001 - shown verbatim in the UI
                results.put((callback, False, exc))

        threading.Thread(target=worker, name="chat-review-api", daemon=True).start()

    def _poll_async_results(self) -> None:
        while True:
            try:
                callback, ok, payload = self._async_results.get_nowait()
            except queue.Empty:
                return
            try:
                callback(ok, payload)
            except RuntimeError:
                # Widget/C++ side already gone during shutdown.
                pass
            except Exception:  # pragma: no cover - defensive UI guard
                if sys.stderr is not None:
                    traceback.print_exc()

    def _api_post(self, path: str, payload=None, params: dict | None = None):
        """POST JSON to the local noway service and mirror web parseBusiness()."""
        url = f"http://127.0.0.1:{self._noway_port}{path}"
        headers = {
            "Authorization": f"Bearer {self._auth_token}",
            "Content-Type": "application/json",
        }
        try:
            resp = requests.post(
                url,
                params=params,
                json=payload if payload is not None else {},
                headers=headers,
                timeout=self._timeout,
            )
        except requests.exceptions.Timeout as exc:
            raise RuntimeError("请求 noway 服务超时") from exc
        except requests.exceptions.ConnectionError as exc:
            raise RuntimeError(
                f"无法连接 noway 服务（127.0.0.1:{self._noway_port}），请确认 noway 已启动"
            ) from exc
        except requests.exceptions.RequestException as exc:
            raise RuntimeError(f"请求 noway 服务失败：{exc}") from exc

        text = resp.text or ""
        try:
            data = resp.json() if text else {}
        except ValueError:
            if resp.status_code >= 400:
                raise RuntimeError(f"HTTP {resp.status_code}：{text[:200]}") from None
            data = text
        if isinstance(data, dict) and data.get("success") is False:
            raise RuntimeError(str(data.get("error") or f"HTTP {resp.status_code}"))
        if resp.status_code >= 400:
            if isinstance(data, dict) and data.get("error"):
                raise RuntimeError(str(data.get("error")))
            raise RuntimeError(f"HTTP {resp.status_code}：{text[:200]}")
        return data

    # ------------------------------------------------------------------
    # Refresh / metadata / filters / sessions
    # ------------------------------------------------------------------
    def refresh(self) -> None:
        """Reload meta, always-deny set and sessions (entering page / noway restart)."""
        self._clear_feedback()
        self._load_meta()
        self._load_always_deny()
        self._load_denied_pids()
        self._load_sessions()

    def reload_web(self) -> None:
        """Compatibility alias for callers that used to reload the web view."""
        self.refresh()

    def _load_meta(self) -> None:
        self._meta_seq += 1
        token = self._meta_seq

        def cb(ok: bool, res) -> None:
            if token != self._meta_seq:
                return
            if not ok:
                self._set_error(str(res))
                return
            self._meta = res if isinstance(res, dict) else {}
            self._update_stats()
            self._populate_accounts(self._meta.get("accounts"))

        self._run_async(
            lambda: self._api_post("/api/chat-review/meta", payload={}),
            cb,
        )

    def _populate_accounts(self, accounts) -> None:
        current = str(self.cmbAccount.currentData() or "")
        names = [str(a) for a in accounts] if isinstance(accounts, list) else []
        self.cmbAccount.blockSignals(True)
        try:
            self.cmbAccount.clear()
            self.cmbAccount.addItem("全部账号", "")
            for name in names:
                if name:
                    self.cmbAccount.addItem(name, name)
            idx = self.cmbAccount.findData(current)
            self.cmbAccount.setCurrentIndex(idx if idx >= 0 else 0)
        finally:
            self.cmbAccount.blockSignals(False)

    def _load_always_deny(self) -> None:
        self._always_seq += 1
        token = self._always_seq

        def cb(ok: bool, res) -> None:
            if token != self._always_seq or not ok:
                return
            rows = res.get("data") if isinstance(res, dict) else None
            if not isinstance(rows, list):
                return
            values: set[str] = set()
            for row in rows:
                if isinstance(row, dict):
                    values.add(str(row.get("value") or "").strip())
            self._always_set = values

        self._run_async(
            lambda: self._api_post("/api/rule-editor/always-deny/get", payload={}),
            cb,
        )

    def _fetch_all_denied_pids(self) -> set[str]:
        """Collect every pid in the runtime denial list (paged, 100 per request)."""
        pids: set[str] = set()
        offset = 0
        page_size = 100
        # Safety cap: 500 pages * 100 = 50k entries, far above the live list size.
        for _ in range(500):
            res = self._api_post(
                "/api/chat-review/denied",
                payload={},
                params={"offset": offset, "limit": page_size},
            )
            body = res.get("data") if isinstance(res, dict) else None
            if not isinstance(body, dict):
                break
            items = body.get("items")
            if isinstance(items, list):
                for row in items:
                    if isinstance(row, dict):
                        pid = str(row.get("pid") or "").strip()
                        if pid:
                            pids.add(pid)
            total = body.get("total")
            offset += page_size
            if isinstance(total, int):
                if offset >= total:
                    break
            elif not isinstance(items, list) or len(items) < page_size:
                break
        return pids

    def _load_denied_pids(self) -> None:
        """Load denial-list pids so left sessions can be marked 「已拉黑」."""
        self._denied_seq += 1
        token = self._denied_seq

        def cb(ok: bool, res) -> None:
            if token != self._denied_seq or not ok:
                return
            fetched = res if isinstance(res, set) else set()
            self._denied_pids = fetched | set(self._blocked_local_adds)
            self._apply_blocked_roles()

        self._run_async(self._fetch_all_denied_pids, cb)

    def _set_pid_blocked(self, pid: str, blocked: bool) -> None:
        pid = str(pid or "").strip()
        if not pid:
            return
        changed = False
        if blocked:
            if pid not in self._denied_pids:
                self._denied_pids.add(pid)
                changed = True
        else:
            self._blocked_local_adds.discard(pid)
            if pid in self._denied_pids:
                self._denied_pids.discard(pid)
                changed = True
        if changed:
            self._apply_blocked_roles()

    def _apply_blocked_roles(self) -> None:
        """Refresh the per-item blocked flag so the delegate repaints the tag."""
        for row in range(self.listSessions.count()):
            item = self.listSessions.item(row)
            data = item.data(Qt.ItemDataRole.UserRole)
            if not isinstance(data, dict):
                continue
            pid = str(data.get("partner_pid") or "").strip()
            item.setData(_BLOCKED_ROLE, bool(pid and pid in self._denied_pids))
        self.listSessions.viewport().update()

    def _update_stats(self) -> None:
        def val(key: str) -> str:
            v = self._meta.get(key)
            return str(v) if v is not None else "-"

        self.lblMetaTotal.setText(f"共 {val('total')} 条消息")
        self.lblMetaToday.setText(f"今日 {val('today')}")
        self.lblMetaTodayChats.setText(f"今日会话 {val('today_chats')}")

    def _on_filter_changed(self, *_args) -> None:
        if hasattr(self, "_keyword_timer"):
            self._keyword_timer.stop()
        self._load_sessions()

    def _on_keyword_changed(self, _text: str) -> None:
        self._keyword_timer.start(350)

    def _on_query_clicked(self) -> None:
        self._keyword_timer.stop()
        self._load_sessions()

    def _load_sessions(self) -> None:
        if hasattr(self, "_keyword_timer"):
            self._keyword_timer.stop()
        self._sessions_seq += 1
        token = self._sessions_seq
        self._list_loading = True
        self._clear_error()
        if not self._items:
            self.lblSessionsEmpty.setText("加载中…")
        self._update_controls()

        range_key = str(self.cmbRange.currentData() or "")
        account = str(self.cmbAccount.currentData() or "")
        keyword = self.edtKeyword.text().strip()
        with_reply = self.chkWithReply.isChecked()
        params: dict = {"range": range_key, "limit": "100"}
        if account:
            params["user_id"] = account
        if keyword:
            params["q"] = keyword
        if with_reply:
            params["with_reply"] = "true"

        def cb(ok: bool, res) -> None:
            if token != self._sessions_seq:
                return
            self._list_loading = False
            if not ok:
                self._set_error(str(res))
                if not self._items:
                    self.lblSessionsEmpty.setText("没有会话")
                    self.lblSessionsEmpty.setVisible(True)
                    self.listSessions.setVisible(False)
                self._update_controls()
                return
            items = res.get("items") if isinstance(res, dict) else None
            self._items = [it for it in items if isinstance(it, dict)] if isinstance(items, list) else []
            self._populate_sessions(self._items)
            self._clear_selection()
            self._update_controls()

        self._run_async(
            lambda p=params: self._api_post("/api/chat-review/sessions", params=p),
            cb,
        )

    def _populate_sessions(self, items: list[dict]) -> None:
        self._populating_sessions = True
        self.listSessions.blockSignals(True)
        try:
            self.listSessions.clear()
            for it in items:
                item = QListWidgetItem()
                item.setData(Qt.ItemDataRole.UserRole, it)
                pid = str(it.get("partner_pid") or "").strip()
                item.setData(_BLOCKED_ROLE, bool(pid and pid in self._denied_pids))
                self.listSessions.addItem(item)
            self.listSessions.setCurrentRow(-1)
            self.listSessions.clearSelection()
        finally:
            self.listSessions.blockSignals(False)
            self._populating_sessions = False
        self.lblSessionCount.setText(f"{len(items)} 个")
        if items:
            self.listSessions.setVisible(True)
            self.lblSessionsEmpty.setVisible(False)
            self.listSessions.scrollToTop()
        else:
            self.lblSessionsEmpty.setText("没有会话")
            self.lblSessionsEmpty.setVisible(True)
            self.listSessions.setVisible(False)

    def _on_current_session_changed(self, current, _previous) -> None:
        if self._populating_sessions or current is None:
            return
        data = current.data(Qt.ItemDataRole.UserRole)
        if isinstance(data, dict):
            self._open_session(data)

    def _clear_selection(self) -> None:
        self._sel = None
        self._detail = None
        self._detail_loading = False
        self._detail_failed = False
        self._phrase_denied = False
        self._pid_denied = False
        self._pid_checking = False
        self._session_seq += 1
        self._menu_seq += 1
        self._update_selected_header()
        self._render_chat_detail()
        self._update_controls()

    def _open_session(self, it: dict) -> None:
        self._sel = it
        self._detail = None
        self._detail_loading = True
        self._detail_failed = False
        self._phrase_denied = False
        self._pid_denied = False
        pid = str(it.get("partner_pid") or "").strip()
        self._pid_checking = bool(pid)
        self._session_seq += 1
        token = self._session_seq
        self._menu_seq += 1
        self._clear_feedback()
        self._update_selected_header()
        self._render_chat_detail()
        self._update_controls()

        params = {
            "chat_id": str(it.get("chat_id") or ""),
            "user_id": str(it.get("user_id") or ""),
        }

        def detail_cb(ok: bool, res, t=token) -> None:
            self._on_detail_loaded(t, ok, res)

        self._run_async(
            lambda p=params: self._api_post("/api/chat-review/session", params=p),
            detail_cb,
        )

        if pid:
            body = {"pid": pid, "keyword": "", "pool": "拒绝-其他"}

            def pid_cb(ok: bool, res, t=token) -> None:
                self._on_pid_checked(t, ok, res)

            self._run_async(
                lambda b=body: self._api_post("/api/chat-review/denied/check", payload=b),
                pid_cb,
            )
        else:
            self._update_controls()

    def _on_detail_loaded(self, token: int, ok: bool, res) -> None:
        if token != self._session_seq:
            return
        self._detail_loading = False
        if not ok:
            self._detail_failed = True
            self._set_error(str(res))
            self._render_chat_detail()
            self._update_controls()
            return
        self._detail = res if isinstance(res, dict) else {}
        self._detail_failed = False
        self._render_chat_detail()
        self._update_controls()

    def _on_pid_checked(self, token: int, ok: bool, res) -> None:
        if token != self._session_seq:
            return
        self._pid_checking = False
        if ok and isinstance(res, dict):
            denied = bool(res.get("denied"))
            self._pid_denied = denied
            if self._sel is not None:
                self._set_pid_blocked(str(self._sel.get("partner_pid") or ""), denied)
        self._update_controls()

    # ------------------------------------------------------------------
    # UI state helpers
    # ------------------------------------------------------------------
    def _update_controls(self) -> None:
        busy = self._list_loading or self._action_busy
        self.btnQuery.setEnabled(not busy)
        self.btnQuery.setText("查询中…" if self._list_loading else "查询")
        self._update_block_button()

    def _update_block_button(self) -> None:
        if not hasattr(self, "btnBlock"):
            return
        denied = self._sel is not None and self._pid_denied
        self.btnBlock.setText("已拉黑" if denied else "拉黑此人")
        enabled = (
            self._sel is not None
            and not (self._list_loading or self._action_busy)
            and not self._pid_denied
            and not self._pid_checking
        )
        self.btnBlock.setEnabled(enabled)
        if self._sel is None:
            tip = "先选择一条会话"
        elif self._pid_denied:
            tip = "该用户已在拒绝名单"
        elif self._pid_checking:
            tip = "正在检查黑名单状态…"
        elif self._list_loading or self._action_busy:
            tip = "正在处理，请稍候"
        else:
            tip = "把该会话的对方加入拒绝名单"
        self.btnBlock.setToolTip(tip)

    def _update_selected_header(self) -> None:
        if not hasattr(self, "lblSelInfo"):
            return
        if self._sel:
            uid = str(self._sel.get("user_id") or "")
            cid = str(self._sel.get("chat_id") or "")
            self.lblSelInfo.setFullText(f"{uid} · {cid}")
        else:
            self.lblSelInfo.setFullText("点左侧会话")

    def _sync_feedback(self) -> None:
        self.lblNote.setText(self._note)
        self.lblNote.setVisible(bool(self._note))
        self.lblErr.setText(self._err)
        self.lblErr.setVisible(bool(self._err))
        self.msgCard.setVisible(bool(self._note or self._err))

    def _clear_feedback(self) -> None:
        self._note = ""
        self._err = ""
        self._sync_feedback()

    def _clear_error(self) -> None:
        if self._err:
            self._err = ""
            self._sync_feedback()

    def _set_note(self, text: str) -> None:
        self._note = str(text or "")
        self._err = ""
        self._sync_feedback()

    def _set_error(self, text: str) -> None:
        self._note = ""
        self._err = str(text or "")
        self._sync_feedback()

    # ------------------------------------------------------------------
    # Chat detail rendering
    # ------------------------------------------------------------------
    def _clear_layout(self, layout) -> None:
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
            else:
                sub = item.layout()
                if sub is not None:
                    self._clear_layout(sub)

    def _bubble_max_width(self) -> int:
        width = self.chatScroll.viewport().width()
        if width <= 0:
            width = 520
        return max(220, int(width * 0.82))

    def _render_chat_detail(self) -> None:
        self._bubbles = []
        self._clear_layout(self.chatLayout)
        placeholder = ""
        detail = self._detail
        sel = self._sel
        if sel is None:
            placeholder = "点左侧一条会话"
        elif self._detail_failed:
            placeholder = "加载失败"
        elif detail is None:
            placeholder = "加载中…"

        if placeholder:
            self.chatLayout.addStretch(1)
            lbl = CaptionLabel(placeholder, self.chatBody)
            lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            _set_label_color(lbl, _MUTED)
            lbl.setWordWrap(True)
            self.chatLayout.addWidget(lbl)
            self.chatLayout.addStretch(1)
            return

        max_width = self._bubble_max_width()
        messages = detail.get("messages") if isinstance(detail, dict) else None
        if not isinstance(messages, list):
            messages = []
        for msg in messages:
            if not isinstance(msg, dict):
                continue
            bubble = _ChatBubble(msg, self._on_bubble_context_menu, self.chatBody)
            bubble.setMaximumWidth(max_width)
            row = QWidget(self.chatBody)
            row_lay = QHBoxLayout(row)
            row_lay.setContentsMargins(0, 0, 0, 0)
            row_lay.setSpacing(0)
            if str(msg.get("direction") or "") == "out":
                row_lay.addStretch(1)
                row_lay.addWidget(
                    bubble, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop
                )
            else:
                row_lay.addWidget(
                    bubble, 0, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop
                )
                row_lay.addStretch(1)
            self.chatLayout.addWidget(row)
            self._bubbles.append(bubble)

        outcome = detail.get("outcome") if isinstance(detail, dict) else None
        if isinstance(outcome, dict):
            outcome_text = str(
                outcome.get("session_outcome") or outcome.get("content") or "-"
            )
            leave_reason = str(outcome.get("leave_reason") or "")
            if leave_reason:
                outcome_text += f"（{leave_reason}）"
            quality_rate = outcome.get("quality_rate")
            if quality_rate is not None:
                outcome_text += f" · 质量分 {quality_rate}"
            lbl = CaptionLabel(f"结局：{outcome_text}", self.chatBody)
            lbl.setWordWrap(True)
            _set_label_color(lbl, _MUTED)
            self.chatLayout.addWidget(lbl)

        self.chatLayout.addStretch(1)
        QTimer.singleShot(0, self._apply_bubble_widths)

    def _apply_bubble_widths(self) -> None:
        max_width = self._bubble_max_width()
        for bubble in list(self._bubbles):
            try:
                if bubble.maximumWidth() != max_width:
                    bubble.setMaximumWidth(max_width)
                    bubble.updateGeometry()
            except RuntimeError:
                pass

    def _on_chat_viewport_resized(self) -> None:
        self._apply_bubble_widths()

    # ------------------------------------------------------------------
    # Fixed light chat styling
    # ------------------------------------------------------------------
    def _apply_chat_styles(self) -> None:
        p = LIGHT_PALETTE
        self.chatBody.setStyleSheet(
            "QFrame#chatBubbleIn {"
            f" background-color: {p['input_bg']};"
            f" border: 1px solid {p['card_border']};"
            " border-radius: 10px;"
            "}"
            "QFrame#chatBubbleOut {"
            f" background-color: {p['selection_bg']};"
            f" border: 1px solid {p['card_border_bottom']};"
            " border-radius: 10px;"
            "}"
        )
        self.chatBody.update()

    def _menu_style(self) -> str:
        p = LIGHT_PALETTE
        return (
            "QMenu {"
            f" background-color: {p['card_bg']}; color: {p['text']};"
            f" border: 1px solid {p['card_border_bottom']};"
            " border-radius: 8px; padding: 4px;"
            "}"
            "QMenu::item { padding: 7px 22px 7px 12px; border-radius: 4px; }"
            "QMenu::item:selected {"
            f" background-color: {p['selection_bg']}; color: {p['text']};"
            "}"
            "QMenu::item:disabled {"
            f" color: {p['text_muted']};"
            "}"
        )

    # ------------------------------------------------------------------
    # Right-click message actions
    # ------------------------------------------------------------------
    def _on_bubble_context_menu(self, msg: dict, global_pos) -> None:
        if self._sel is None:
            return
        content = str(msg.get("content") or "").strip()
        inbound = str(msg.get("direction") or "") != "out"
        self._menu_seq += 1
        token = self._menu_seq
        sel = self._sel
        body = {
            "pid": str(sel.get("partner_pid") or ""),
            "keyword": content if inbound else "",
            "pool": "拒绝-其他",
        }

        def cb(ok: bool, res) -> None:
            if token != self._menu_seq or self._sel is not sel:
                return
            if ok and isinstance(res, dict):
                denied = bool(res.get("denied"))
                self._pid_denied = denied
                self._phrase_denied = bool(res.get("keyword_exists"))
                self._set_pid_blocked(str(sel.get("partner_pid") or ""), denied)
            else:
                self._pid_denied = False
                self._phrase_denied = False
            self._update_controls()
            self._show_bubble_menu(msg, global_pos)

        self._run_async(
            lambda b=body: self._api_post("/api/chat-review/denied/check", payload=b),
            cb,
        )

    def _make_bubble_menu(self, msg: dict) -> QMenu:
        """Build the context menu for *msg* with completed actions hidden."""
        content = str(msg.get("content") or "")
        inbound = str(msg.get("direction") or "") != "out"
        menu = QMenu(self)
        menu.setStyleSheet(self._menu_style())

        copy_act = menu.addAction("复制")
        copy_act.setData("copy")
        if inbound and content and not self._phrase_denied:
            act = menu.addAction("加入黑名单")
            act.setData("deny_phrase")
            act.setEnabled(not self._action_busy)
        if inbound and content and content.strip() not in self._always_set:
            act = menu.addAction("永久拒绝")
            act.setData("always_deny")
            act.setEnabled(not self._action_busy)
        if not self._pid_denied:
            act = menu.addAction("拉黑此人")
            act.setData("block_user")
            act.setEnabled(not self._action_busy)
        return menu

    def _show_bubble_menu(self, msg: dict, global_pos) -> None:
        content = str(msg.get("content") or "")
        menu = self._make_bubble_menu(msg)
        chosen = menu.exec(global_pos)
        menu.deleteLater()
        if chosen is None:
            return
        action = chosen.data()
        if action == "copy":
            self._copy_text(content)
        elif action == "deny_phrase":
            self._deny_phrase(content)
        elif action == "always_deny":
            self._always_deny(content)
        elif action == "block_user":
            self._block_user()

    def _copy_text(self, text: str) -> None:
        try:
            clipboard = QApplication.clipboard()
            if clipboard is None:
                raise RuntimeError("clipboard unavailable")
            clipboard.setText(text)
            self._set_note("已复制")
        except Exception:
            self._set_error("复制失败（系统不允许访问剪贴板）")

    # ------------------------------------------------------------------
    # Disposition actions
    # ------------------------------------------------------------------
    def _run_action(self, label: str, request_fn, on_success=None) -> None:
        """Clear feedback, call the API, then show result/error like React's act()."""
        if self._action_busy:
            return
        self._note = ""
        self._err = ""
        self._sync_feedback()
        self._action_busy = True
        self._update_controls()

        def cb(ok: bool, res) -> None:
            self._action_busy = False
            if ok:
                data = res
                if isinstance(res, dict) and res.get("data") is not None:
                    data = res.get("data")
                if isinstance(data, str):
                    text = data
                else:
                    try:
                        text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
                    except (TypeError, ValueError):
                        text = str(data)
                if len(text) > 160:
                    text = text[:160] + "…"
                self._note = f"{label}：{text}"
                self._err = ""
                if on_success is not None:
                    try:
                        on_success(res)
                    except Exception:  # pragma: no cover - defensive
                        if sys.stderr is not None:
                            traceback.print_exc()
                self._sync_feedback()
            else:
                self._note = ""
                self._err = f"{label}失败：{res}"
                self._sync_feedback()
            self._update_controls()

        self._run_async(request_fn, cb)

    def _block_user(self) -> None:
        sel = self._sel
        if sel is None or self._action_busy:
            return
        uid = str(sel.get("user_id") or "")
        cid = str(sel.get("chat_id") or "")
        dialog = ConfirmDialog(
            "拉黑此人",
            f"拉黑这个对象？\n账号 {uid} · 会话 {cid}\n（加入拒绝名单，以后不再匹配到他）",
            self,
            ok_text="拉黑",
        )
        try:
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return
        finally:
            dialog.deleteLater()
        payload = {"action": "block_user", "user_id": uid, "chat_id": cid}
        pid = str(sel.get("partner_pid") or "").strip()

        def on_success(_res) -> None:
            if pid:
                self._blocked_local_adds.add(pid)
                self._set_pid_blocked(pid, True)
            if self._sel is sel:
                self._pid_denied = True
                self._pid_checking = False

        self._run_action(
            "拉黑此人",
            lambda: self._api_post("/api/chat-review/mark", payload=payload),
            on_success,
        )

    def _deny_phrase(self, content: str) -> None:
        sel = self._sel
        uid = str(sel.get("user_id") or "") if sel else ""
        cid = str(sel.get("chat_id") or "") if sel else ""
        payload = {
            "action": "deny_phrase",
            "user_id": uid,
            "chat_id": cid,
            "content": content,
        }

        def on_success(_res) -> None:
            if self._sel is sel:
                self._phrase_denied = True

        self._run_action(
            "加入黑名单",
            lambda: self._api_post("/api/chat-review/mark", payload=payload),
            on_success,
        )

    def _always_deny(self, content: str) -> None:
        payload = {"value": content}

        def on_success(_res) -> None:
            self._always_set.add(content.strip())
            # Invalidate any older always-deny list fetch that raced this add.
            self._always_seq += 1

        self._run_action(
            "加入永久拒绝",
            lambda: self._api_post("/api/rule-editor/always-deny", payload=payload),
            on_success,
        )
