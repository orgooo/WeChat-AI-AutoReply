"""Native message-content and block-word pages backed by the local noway HTTP API.

Replaces the embedded noway ``rule_editor.html`` web page. Uses plain JSON POST
with Bearer AUTH_TOKEN (the local noway runtime runs with ``chat_enc_mode=off``),
matching ``ui/chat_review.py``.
"""

from __future__ import annotations

import json
import queue
import sys
import threading
import traceback
from urllib.parse import quote

import requests
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QListWidget,
    QListWidgetItem,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ui.theme import build_ui_font
from ui.widgets import (
    BodyLabel,
    CaptionLabel,
    CardWidget,
    ConfirmDialog,
    LineEdit,
    ModernDialog,
    PlainTextEdit,
    PrimaryPushButton,
    PushButton,
    StrongBodyLabel,
    SubtitleLabel,
    TableWidget,
)

_MUTED = "#667085"
_OK_COLOR = "#067647"
_ERR_COLOR = "#D92D20"
_GROUP_ROLE = int(Qt.ItemDataRole.UserRole)
_ORIG_INDEX_ROLE = int(Qt.ItemDataRole.UserRole) + 1


def _set_label_color(label, color: str) -> None:
    label.setStyleSheet(f"color: {color};")


def _has_control_chars(text: str) -> bool:
    return any(ord(ch) < 32 for ch in text)


def _expand_value(value) -> list[str]:
    """Expand a dict row value; legacy rows may hold a JSON array string."""
    raw = str(value or "").strip()
    if not raw:
        return []
    if raw.startswith("["):
        try:
            arr = json.loads(raw)
        except ValueError:
            arr = None
        if isinstance(arr, list):
            return [str(v).strip() for v in arr if str(v or "").strip()]
    return [raw]


def parse_message_groups(payload: dict) -> dict[str, list[str]]:
    """Convert ``/message-contents`` response into ``{tag: [消息, ...]}``."""
    data = payload.get("data") if isinstance(payload, dict) else None
    groups: dict[str, list[str]] = {}
    if isinstance(data, dict):
        items_iter = data.items()
    elif isinstance(data, list):
        grouped: dict[str, list] = {}
        for row in data:
            if isinstance(row, dict):
                grouped.setdefault(str(row.get("tag") or ""), []).append(row)
        items_iter = grouped.items()
    else:
        items_iter = []

    for tag, rows in items_iter:
        tag_s = str(tag or "").strip()
        if not tag_s or not isinstance(rows, list):
            continue
        values: list[str] = []
        for row in rows:
            if isinstance(row, dict):
                values.extend(_expand_value(row.get("value")))
            else:
                values.extend(_expand_value(row))
        if values:
            groups[tag_s] = values
    return dict(sorted(groups.items(), key=lambda kv: kv[0].lower()))


def parse_block_word_lines(text: str) -> list[dict[str, str]]:
    """Parse ``被屏蔽词 => 替换词1,替换词2`` lines and validate them locally."""
    pairs: list[dict[str, str]] = []
    seen: set[str] = set()
    for i, raw_line in enumerate((text or "").splitlines()):
        line = raw_line.strip()
        if not line:
            continue
        arrow = line.find("=>")
        if arrow < 0:
            raise ValueError(f"第 {i + 1} 行缺少 => 分隔符（格式：被屏蔽词 => 替换词）")
        word = line[:arrow].strip()
        replacement = line[arrow + 2 :].strip()
        if not word or not replacement:
            raise ValueError(f"第 {i + 1} 行的被屏蔽词或替换词为空")
        if len(word) > 64:
            raise ValueError(f"第 {i + 1} 行被屏蔽词超过 64 字符：{word}")
        if len(replacement) > 500:
            raise ValueError(f"第 {i + 1} 行替换词超过 500 字符")
        if _has_control_chars(word) or _has_control_chars(replacement):
            raise ValueError(f"第 {i + 1} 行含非法控制字符")
        if word in seen:
            raise ValueError(f"被屏蔽词重复（第 {i + 1} 行）：{word}")
        seen.add(word)
        pairs.append({"word": word, "replacement": replacement})
    return pairs


def format_block_words(pairs: list[dict]) -> str:
    lines = []
    for p in pairs:
        word = str((p or {}).get("word") or "").strip()
        repl = str((p or {}).get("replacement") or "").strip()
        if word:
            lines.append(f"{word} => {repl}")
    return "\n".join(lines)


class _NowayApiPage(QWidget):
    """Shared async HTTP plumbing (worker thread + GUI queue + QTimer pump)."""

    def __init__(self, noway_port: int, tokens: dict | None, parent: QWidget | None = None):
        super().__init__(parent)
        self._noway_port = int(noway_port)
        self._auth_token = str((tokens or {}).get("AUTH_TOKEN") or "")
        self._timeout = 30.0
        self._async_results: queue.Queue = queue.Queue()
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(50)
        self._poll_timer.timeout.connect(self._poll_async_results)
        self._poll_timer.start()
        self._busy = False
        self._feedback_card: CardWidget | None = None
        self._lbl_note: BodyLabel | None = None
        self._lbl_err: BodyLabel | None = None

    def _build_feedback_card(self) -> CardWidget:
        card = CardWidget(self)
        lay = QHBoxLayout(card)
        lay.setContentsMargins(14, 8, 14, 8)
        lay.setSpacing(10)
        self._lbl_note = BodyLabel("", card)
        _set_label_color(self._lbl_note, _OK_COLOR)
        self._lbl_note.setWordWrap(True)
        self._lbl_err = BodyLabel("", card)
        _set_label_color(self._lbl_err, _ERR_COLOR)
        self._lbl_err.setWordWrap(True)
        lay.addWidget(self._lbl_note, 1)
        lay.addWidget(self._lbl_err, 1)
        card.setVisible(False)
        self._feedback_card = card
        return card

    def _clear_feedback(self) -> None:
        if self._lbl_note is not None:
            self._lbl_note.setText("")
        if self._lbl_err is not None:
            self._lbl_err.setText("")
        if self._feedback_card is not None:
            self._feedback_card.setVisible(False)

    def _set_note(self, text: str) -> None:
        if self._lbl_note is not None:
            self._lbl_note.setText(text)
        if self._lbl_err is not None:
            self._lbl_err.setText("")
        if self._feedback_card is not None:
            self._feedback_card.setVisible(bool(text))

    def _set_error(self, text: str) -> None:
        if self._lbl_note is not None:
            self._lbl_note.setText("")
        if self._lbl_err is not None:
            self._lbl_err.setText(text)
        if self._feedback_card is not None:
            self._feedback_card.setVisible(bool(text))

    def _confirm(self, title: str, content: str, ok_text: str = "确定") -> bool:
        box = ConfirmDialog(title, content, self)
        box.yesButton.setText(ok_text)
        try:
            return bool(box.exec())
        finally:
            box.deleteLater()

    def _run_async(self, fn, callback) -> None:
        def worker():
            try:
                res = fn()
                self._async_results.put((callback, True, res))
            except Exception as exc:  # surfaced to the GUI thread via queue
                self._async_results.put((callback, False, exc))

        threading.Thread(target=worker, name="noway-native-api", daemon=True).start()

    def _poll_async_results(self) -> None:
        while True:
            try:
                callback, ok, payload = self._async_results.get_nowait()
            except queue.Empty:
                return
            try:
                callback(ok, payload)
            except RuntimeError:
                pass
            except Exception:  # pragma: no cover - defensive UI guard
                if sys.stderr is not None:
                    traceback.print_exc()

    def _api_post(self, path: str, payload=None, params: dict | None = None, timeout: float | None = None):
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
                timeout=timeout or self._timeout,
            )
        except requests.exceptions.Timeout as exc:
            raise RuntimeError("请求 noway 服务超时，请稍后重试") from exc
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


class _SingleMessageDialog(ModernDialog):
    def __init__(self, parent: QWidget | None, title: str, value: str = ""):
        super().__init__(title=title, parent=parent)
        self.setMinimumWidth(560)
        self.viewLayout.addWidget(SubtitleLabel(title, self))
        self.edtValue = LineEdit(self)
        self.edtValue.setText(value)
        self.edtValue.setPlaceholderText("输入消息内容")
        self.viewLayout.addWidget(self.edtValue)
        self.lblError = BodyLabel("", self)
        _set_label_color(self.lblError, _ERR_COLOR)
        self.lblError.setWordWrap(True)
        self.lblError.setVisible(False)
        self.viewLayout.addWidget(self.lblError)
        self.yesButton.setText("保存")

    def validate(self) -> bool:
        v = self.edtValue.text().strip()
        if not v:
            self.lblError.setText("消息内容不能为空")
            self.lblError.setVisible(True)
            return False
        if len(v) > 5000:
            self.lblError.setText("单条消息内容不能超过 5000 字符")
            self.lblError.setVisible(True)
            return False
        return True

    def value(self) -> str:
        return self.edtValue.text().strip()


class _MessageGroupDialog(ModernDialog):
    """Add/edit a whole message-content group: Tag (renameable) + one per line."""

    def __init__(
        self,
        parent: QWidget | None,
        old_tag: str | None,
        values: list[str],
        taken_tags: set[str],
    ):
        title = "编辑消息内容配置" if old_tag else "新增消息内容配置"
        super().__init__(title=title, parent=parent)
        self._old_tag = old_tag or ""
        self._taken_tags = set(taken_tags)
        self.setMinimumWidth(640)
        self.viewLayout.addWidget(SubtitleLabel(title, self))

        self.viewLayout.addWidget(StrongBodyLabel("Tag（唯一标识）", self))
        self.edtTag = LineEdit(self)
        self.edtTag.setText(self._old_tag)
        self.edtTag.setPlaceholderText("输入 Tag 名称，如：年龄询问")
        self.viewLayout.addWidget(self.edtTag)
        hint = CaptionLabel("Tag 作为唯一标识；改名保存后会自动同步关联规则中的引用。", self)
        hint.setWordWrap(True)
        self.viewLayout.addWidget(hint)

        self.viewLayout.addWidget(StrongBodyLabel("消息内容（每行一条）", self))
        self.txtValues = PlainTextEdit(self)
        self.txtValues.setPlainText("\n".join(values) if values else "")
        self.txtValues.setMinimumHeight(320)
        self.txtValues.setPlaceholderText("每行一条消息内容，可直接粘贴多行批量录入…")
        self.viewLayout.addWidget(self.txtValues, 1)

        bottom_row = QHBoxLayout()
        self.lblCount = CaptionLabel("", self)
        bottom_row.addWidget(self.lblCount)
        bottom_row.addStretch(1)
        self.lblError = BodyLabel("", self)
        _set_label_color(self.lblError, _ERR_COLOR)
        bottom_row.addWidget(self.lblError, 2)
        self.viewLayout.addLayout(bottom_row)

        self.txtValues.textChanged.connect(self._update_count)
        self.yesButton.setText("保存")
        self._update_count()

    def _collect_values(self) -> list[str]:
        return [ln.strip() for ln in self.txtValues.toPlainText().splitlines() if ln.strip()]

    def _update_count(self) -> None:
        self.lblCount.setText(f"共 {len(self._collect_values())} 条非空消息")

    def validate(self) -> bool:
        tag = self.edtTag.text().strip()
        values = self._collect_values()
        err = ""
        if not tag:
            err = "Tag 不能为空"
        elif len(tag) > 64:
            err = "Tag 不能超过 64 字符"
        elif tag != self._old_tag and tag in self._taken_tags:
            err = f"Tag「{tag}」已存在，请换一个名称"
        elif not values:
            err = "至少需要一条非空消息内容"
        elif any(len(v) > 5000 for v in values):
            err = "存在超过 5000 字符的单条消息，请精简后再保存"

        if err:
            self.lblError.setText(err)
            return False
        self.lblError.setText("")
        return True

    def result_data(self) -> tuple[str, list[str]]:
        return self.edtTag.text().strip(), self._collect_values()


class MessageContentPage(_NowayApiPage):
    """原生「消息内容配置」页：管理 noway 话术池（description='消息内容'）。"""

    def __init__(
        self,
        noway_port: int = 6656,
        tokens: dict | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(noway_port, tokens, parent)
        self.setObjectName("messageContentPage")
        self._groups: dict[str, list[str]] = {}
        self._current_tag: str | None = None
        self._seq = 0
        self._rendering_table = False
        self._pending_row_select: int | None = None

        self._build_ui()
        self._connect_signals()
        self._update_controls()
        self.refresh()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 16, 24, 18)
        root.setSpacing(12)

        header = QHBoxLayout()
        header.setSpacing(12)
        title_box = QVBoxLayout()
        title_box.setSpacing(2)
        title_box.addWidget(SubtitleLabel("消息内容配置", self))
        desc = CaptionLabel(
            "管理 noway 消息内容（话术池）：左侧选配置，右侧增删改消息；"
            "整组编辑支持批量录入与 Tag 重命名，保存后即时生效。",
            self,
        )
        desc.setWordWrap(True)
        title_box.addWidget(desc)
        header.addLayout(title_box, 1)

        self.lblSummary = BodyLabel("共 - 个配置", self)
        _set_label_color(self.lblSummary, _MUTED)
        self.btnRefresh = PushButton("sync", "刷新", self)
        self.btnAddGroup = PrimaryPushButton("add", "新增配置", self)
        header.addWidget(self.lblSummary)
        header.addWidget(self.btnRefresh)
        header.addWidget(self.btnAddGroup)
        root.addLayout(header)
        root.addWidget(self._build_feedback_card())

        split = QHBoxLayout()
        split.setSpacing(12)

        # Left: group list
        self.leftCard = CardWidget(self)
        self.leftCard.setFixedWidth(300)
        ll = QVBoxLayout(self.leftCard)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(0)

        lh_wrap = QWidget(self.leftCard)
        lh = QHBoxLayout(lh_wrap)
        lh.setContentsMargins(14, 10, 14, 6)
        lh.addWidget(StrongBodyLabel("配置列表", lh_wrap))
        lh.addStretch(1)
        self.lblGroupCount = CaptionLabel("0 个", lh_wrap)
        _set_label_color(self.lblGroupCount, _MUTED)
        lh.addWidget(self.lblGroupCount)
        ll.addWidget(lh_wrap)

        gf_wrap = QWidget(self.leftCard)
        gf = QHBoxLayout(gf_wrap)
        gf.setContentsMargins(10, 0, 10, 8)
        self.edtGroupFilter = LineEdit(gf_wrap)
        self.edtGroupFilter.setPlaceholderText("搜索 Tag…")
        self.edtGroupFilter.setClearButtonEnabled(True)
        gf.addWidget(self.edtGroupFilter)
        ll.addWidget(gf_wrap)

        div = QFrame(self.leftCard)
        div.setObjectName("sidebarDivider")
        div.setFrameShape(QFrame.NoFrame)
        ll.addWidget(div)

        list_wrap = QWidget(self.leftCard)
        lw = QVBoxLayout(list_wrap)
        lw.setContentsMargins(6, 4, 6, 8)
        self.listGroups = QListWidget(list_wrap)
        self.listGroups.setFocusPolicy(Qt.NoFocus)
        self.lblGroupsEmpty = CaptionLabel("暂无配置", list_wrap)
        self.lblGroupsEmpty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lblGroupsEmpty.setWordWrap(True)
        _set_label_color(self.lblGroupsEmpty, _MUTED)
        lw.addWidget(self.listGroups, 1)
        lw.addWidget(self.lblGroupsEmpty, 1)
        ll.addWidget(list_wrap, 1)
        split.addWidget(self.leftCard)

        # Right: messages of selected group
        self.rightCard = CardWidget(self)
        rl = QVBoxLayout(self.rightCard)
        rl.setContentsMargins(14, 12, 14, 12)
        rl.setSpacing(10)

        sel_row = QHBoxLayout()
        sel_row.setSpacing(8)
        self.lblSelTitle = StrongBodyLabel("未选择配置", self.rightCard)
        self.lblSelInfo = CaptionLabel("", self.rightCard)
        _set_label_color(self.lblSelInfo, _MUTED)
        sel_row.addWidget(self.lblSelTitle)
        sel_row.addWidget(self.lblSelInfo)
        sel_row.addStretch(1)
        self.btnEditGroup = PushButton("edit", "整组编辑 / 重命名", self.rightCard)
        self.btnDelGroup = PushButton("delete", "删除整组", self.rightCard)
        sel_row.addWidget(self.btnEditGroup)
        sel_row.addWidget(self.btnDelGroup)
        rl.addLayout(sel_row)

        add_row = QHBoxLayout()
        add_row.setSpacing(8)
        self.edtNewValue = LineEdit(self.rightCard)
        self.edtNewValue.setPlaceholderText("输入一条新消息内容，回车或点「添加消息」加入当前配置…")
        self.edtNewValue.setClearButtonEnabled(True)
        self.btnAddRow = PrimaryPushButton("add", "添加消息", self.rightCard)
        add_row.addWidget(self.edtNewValue, 1)
        add_row.addWidget(self.btnAddRow)
        rl.addLayout(add_row)

        filter_row = QHBoxLayout()
        filter_row.setSpacing(8)
        self.edtRowFilter = LineEdit(self.rightCard)
        self.edtRowFilter.setPlaceholderText("筛选当前配置内的消息…")
        self.edtRowFilter.setClearButtonEnabled(True)
        self.lblRowCount = CaptionLabel("", self.rightCard)
        _set_label_color(self.lblRowCount, _MUTED)
        filter_row.addWidget(self.edtRowFilter, 1)
        filter_row.addWidget(self.lblRowCount)
        rl.addLayout(filter_row)

        self.table = TableWidget(self.rightCard)
        self.table.setColumnCount(2)
        self.table.setHorizontalHeaderLabels(["#", "消息内容"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(0, 64)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(
            QAbstractItemView.EditTrigger.DoubleClicked
            | QAbstractItemView.EditTrigger.EditKeyPressed
        )
        self.table.setFocusPolicy(Qt.StrongFocus)
        self.table.setToolTip("双击某行消息可直接修改；Enter 提交")
        rl.addWidget(self.table, 1)

        ops_row = QHBoxLayout()
        ops_row.setSpacing(8)
        self.btnEditRow = PushButton("edit", "编辑选中", self.rightCard)
        self.btnDelRows = PushButton("delete", "删除选中", self.rightCard)
        self.btnMoveUp = PushButton("上移", self.rightCard)
        self.btnMoveDown = PushButton("下移", self.rightCard)
        ops_row.addWidget(self.btnEditRow)
        ops_row.addWidget(self.btnDelRows)
        ops_row.addWidget(self.btnMoveUp)
        ops_row.addWidget(self.btnMoveDown)
        ops_row.addStretch(1)
        tip = CaptionLabel("双击消息可直接编辑（Enter 提交）", self.rightCard)
        tip.setToolTip("上移 / 下移每次调整单条消息的位置；双击或「编辑选中」可修改内容。")
        ops_row.addWidget(tip)
        rl.addLayout(ops_row)

        split.addWidget(self.rightCard, 1)
        root.addLayout(split, 1)

    def _connect_signals(self) -> None:
        self.btnRefresh.clicked.connect(self.refresh)
        self.btnAddGroup.clicked.connect(self._add_group)
        self.btnEditGroup.clicked.connect(self._edit_current_group)
        self.btnDelGroup.clicked.connect(self._delete_current_group)
        self.btnAddRow.clicked.connect(self._add_row)
        self.edtNewValue.returnPressed.connect(self._add_row)
        self.edtNewValue.textChanged.connect(self._update_controls)
        self.edtGroupFilter.textChanged.connect(self._populate_groups)
        self.edtRowFilter.textChanged.connect(self._populate_table)
        self.listGroups.itemSelectionChanged.connect(self._on_group_selected)
        self.table.itemSelectionChanged.connect(self._update_controls)
        self.table.cellChanged.connect(self._on_cell_changed)
        self.btnEditRow.clicked.connect(self._edit_selected_row)
        self.btnDelRows.clicked.connect(self._delete_selected_rows)
        self.btnMoveUp.clicked.connect(lambda: self._move_selected_row(-1))
        self.btnMoveDown.clicked.connect(lambda: self._move_selected_row(1))

    # ------------------------------------------------------------------
    # Data loading
    # ------------------------------------------------------------------
    def refresh(self) -> None:
        if self._busy:
            return
        self._busy = True
        self._seq += 1
        seq = self._seq
        self._update_controls()
        self._run_async(
            lambda: self._api_post("/api/rule-editor/message-contents", payload={}),
            lambda ok, res: self._on_loaded(seq, ok, res),
        )

    def reload_web(self) -> None:
        self.refresh()

    def _on_loaded(self, seq: int, ok: bool, res) -> None:
        if seq != self._seq:
            return
        self._busy = False
        if not ok:
            self._set_error(str(res))
            self._update_controls()
            return
        groups = parse_message_groups(res if isinstance(res, dict) else {})
        self._groups = groups
        tags = sorted(groups.keys(), key=lambda s: s.lower())
        if self._current_tag not in groups:
            self._current_tag = tags[0] if tags else None
        self._rebuild_ui_after_change()
        total = sum(len(v) for v in groups.values())
        self._update_summary()
        if groups:
            self._set_note(f"已加载 {len(groups)} 个消息内容配置，共 {total} 条消息")
        else:
            self._set_note("已加载：当前暂无消息内容配置，可点击右上角「新增配置」创建")
        self._update_controls()

    # ------------------------------------------------------------------
    # Rendering helpers
    # ------------------------------------------------------------------
    def _rebuild_ui_after_change(self) -> None:
        self._populate_groups()
        self._populate_table()

    def _update_summary(self) -> None:
        total = sum(len(v) for v in self._groups.values())
        self.lblSummary.setText(f"共 {len(self._groups)} 个配置 · {total} 条消息")

    def _populate_groups(self) -> None:
        keyword = self.edtGroupFilter.text().strip().lower()
        tags = [
            t
            for t in sorted(self._groups.keys(), key=lambda s: s.lower())
            if not keyword or keyword in t.lower()
        ]
        if tags and self._current_tag not in tags:
            self._current_tag = tags[0]
            self._populate_table()
        self.lblGroupCount.setText(f"{len(tags)} / {len(self._groups)} 个")
        prev_block = self.listGroups.blockSignals(True)
        try:
            self.listGroups.clear()
            selected_item = None
            for tag in tags:
                values = self._groups.get(tag, [])
                item = QListWidgetItem(f"{tag}  ({len(values)})")
                item.setData(_GROUP_ROLE, tag)
                preview = " / ".join(values[:2])[:100]
                if preview:
                    item.setToolTip(preview)
                self.listGroups.addItem(item)
                if tag == self._current_tag:
                    selected_item = item
            if selected_item is not None:
                self.listGroups.setCurrentItem(selected_item)
        finally:
            self.listGroups.blockSignals(prev_block)

        has_any = self.listGroups.count() > 0
        self.listGroups.setVisible(has_any)
        self.lblGroupsEmpty.setVisible(not has_any)
        self.lblGroupsEmpty.setText(
            "没有匹配的 Tag" if self._groups else "暂无消息内容配置\n点击右上角「新增配置」创建"
        )
        self._update_summary()
        self._update_controls()

    def _populate_table(self) -> None:
        tag = self._current_tag
        values = list(self._groups.get(tag, [])) if tag in self._groups else []
        keyword = self.edtRowFilter.text().strip().lower()
        visible: list[tuple[int, str]] = [
            (i, v) for i, v in enumerate(values) if not keyword or keyword in v.lower()
        ]

        self.lblSelTitle.setText(tag or "未选择配置")
        self.lblSelInfo.setText(f"{len(values)} 条消息" if tag else "")
        self.lblRowCount.setText(
            f"显示 {len(visible)} / {len(values)} 条" if keyword else f"共 {len(values)} 条"
        )

        self._rendering_table = True
        try:
            self.table.clearSpans()
            self.table.setRowCount(0)
            self.table.setRowCount(len(visible))
            select_rows = set()
            for r, (orig_idx, val) in enumerate(visible):
                num_item = QTableWidgetItem(str(orig_idx + 1))
                num_item.setData(_ORIG_INDEX_ROLE, orig_idx)
                num_item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
                num_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                val_item = QTableWidgetItem(val)
                val_item.setFlags(
                    Qt.ItemFlag.ItemIsEnabled
                    | Qt.ItemFlag.ItemIsSelectable
                    | Qt.ItemFlag.ItemIsEditable
                )
                val_item.setToolTip(val)
                self.table.setItem(r, 0, num_item)
                self.table.setItem(r, 1, val_item)
                if self._pending_row_select is not None and orig_idx == self._pending_row_select:
                    select_rows.add(r)
            if select_rows:
                for r in select_rows:
                    self.table.selectRow(r)
        finally:
            self._rendering_table = False
            self._pending_row_select = None
        self._update_controls()

    def _selected_orig_indices(self) -> list[int]:
        rows = sorted({idx.row() for idx in self.table.selectedIndexes()})
        out: list[int] = []
        for r in rows:
            item0 = self.table.item(r, 0)
            if item0 is not None:
                val = item0.data(_ORIG_INDEX_ROLE)
                if isinstance(val, int):
                    out.append(val)
        return out

    def _update_controls(self) -> None:
        has_tag = bool(self._current_tag) and self._current_tag in self._groups
        sel_indices = self._selected_orig_indices()
        has_sel = bool(sel_indices)
        filtered = bool(self.edtRowFilter.text().strip())
        busy = self._busy

        self.btnRefresh.setEnabled(not busy)
        self.btnAddGroup.setEnabled(not busy)
        self.btnEditGroup.setEnabled(has_tag and not busy)
        self.btnDelGroup.setEnabled(has_tag and not busy)
        self.btnAddRow.setEnabled(has_tag and not busy and bool(self.edtNewValue.text().strip()))
        self.edtNewValue.setEnabled(has_tag and not busy)
        self.btnEditRow.setEnabled(has_tag and len(sel_indices) == 1 and not busy)
        self.btnDelRows.setEnabled(has_tag and has_sel and not busy)
        self.btnMoveUp.setEnabled(has_tag and len(sel_indices) == 1 and not filtered and not busy and sel_indices[0] > 0)
        self.btnMoveDown.setEnabled(
            has_tag
            and len(sel_indices) == 1
            and not filtered
            and not busy
            and sel_indices[0] < len(self._groups.get(self._current_tag or "", [])) - 1
        )
        self.table.setEnabled(not busy)

    # ------------------------------------------------------------------
    # Selection / event handlers
    # ------------------------------------------------------------------
    def _on_group_selected(self) -> None:
        items = self.listGroups.selectedItems()
        if not items:
            return
        tag = items[0].data(_GROUP_ROLE)
        if tag and tag != self._current_tag:
            self._current_tag = str(tag)
            self.edtRowFilter.clear()
            self._populate_table()
        self._update_controls()

    def _on_cell_changed(self, row: int, col: int) -> None:
        if self._rendering_table or self._busy or col != 1 or not self._current_tag:
            return
        item0 = self.table.item(row, 0)
        item1 = self.table.item(row, 1)
        if item0 is None or item1 is None:
            return
        orig_idx = item0.data(_ORIG_INDEX_ROLE)
        values = self._groups.get(self._current_tag)
        if values is None or not isinstance(orig_idx, int) or not (0 <= orig_idx < len(values)):
            return
        new_val = item1.text().strip()
        if not new_val:
            self._set_error("消息内容不能为空，本次修改未保存")
            self._populate_table()
            return
        if len(new_val) > 5000:
            self._set_error("单条消息内容不能超过 5000 字符，本次修改未保存")
            self._populate_table()
            return
        if new_val == values[orig_idx]:
            return
        new_values = list(values)
        new_values[orig_idx] = new_val
        self._save_group_values(
            self._current_tag, self._current_tag, new_values, "已保存修改的消息内容"
        )

    # ------------------------------------------------------------------
    # Mutations (all through group endpoints, matching rule_editor.html)
    # ------------------------------------------------------------------
    def _post_group(self, path_tag: str, body: dict):
        return self._api_post(
            f"/api/rule-editor/message-content/group/{quote(path_tag, safe='')}",
            payload=body,
        )

    def _save_group_values(
        self, old_tag: str, new_tag: str, values: list[str], note: str, clear_input: bool = False
    ) -> None:
        if self._busy:
            return
        self._busy = True
        self._clear_feedback()
        self._update_controls()
        body = {"name": new_tag, "value": values}

        def cb(ok: bool, res) -> None:
            self._busy = False
            if ok:
                if old_tag != new_tag:
                    self._groups.pop(old_tag, None)
                self._groups[new_tag] = list(values)
                self._groups = dict(sorted(self._groups.items(), key=lambda kv: kv[0].lower()))
                self._current_tag = new_tag
                if clear_input:
                    self.edtNewValue.clear()
                self.edtGroupFilter.clear()
                self._rebuild_ui_after_change()
                self._update_summary()
                self._set_note(f"{note}（当前「{new_tag}」共 {len(values)} 条）")
            else:
                self._set_error(f"保存失败：{res}")
            self._update_controls()

        self._run_async(lambda: self._post_group(old_tag, body), cb)

    def _add_group(self) -> None:
        dlg = _MessageGroupDialog(self, None, [], set(self._groups.keys()))
        try:
            if dlg.exec():
                tag, values = dlg.result_data()
                self._save_group_values(tag, tag, values, "已新增配置")
        finally:
            dlg.deleteLater()

    def _edit_current_group(self) -> None:
        tag = self._current_tag
        if not tag or tag not in self._groups:
            return
        taken = set(self._groups.keys()) - {tag}
        dlg = _MessageGroupDialog(self, tag, list(self._groups[tag]), taken)
        try:
            if dlg.exec():
                new_tag, values = dlg.result_data()
                if new_tag == tag and values == self._groups[tag]:
                    self._set_note("内容没有变化")
                    return
                self._save_group_values(tag, new_tag, values, "已更新配置")
        finally:
            dlg.deleteLater()

    def _delete_current_group(self) -> None:
        tag = self._current_tag
        if not tag or tag not in self._groups or self._busy:
            return
        count = len(self._groups[tag])
        if not self._confirm(
            "删除消息内容配置",
            f"确定删除配置「{tag}」（共 {count} 条消息）吗？\n删除后不可恢复，引用该 Tag 的规则需自行调整。",
            ok_text="删除",
        ):
            return
        self._busy = True
        self._clear_feedback()
        self._update_controls()

        def cb(ok: bool, res) -> None:
            self._busy = False
            if ok:
                self._groups.pop(tag, None)
                remaining = sorted(self._groups.keys(), key=lambda s: s.lower())
                self._current_tag = remaining[0] if remaining else None
                self.edtGroupFilter.clear()
                self._rebuild_ui_after_change()
                self._update_summary()
                self._set_note(f"已删除配置「{tag}」")
            else:
                self._set_error(f"删除失败：{res}")
            self._update_controls()

        self._run_async(
            lambda: self._api_post(
                f"/api/rule-editor/message-content/group/{quote(tag, safe='')}/delete",
                payload={},
            ),
            cb,
        )

    def _add_row(self) -> None:
        tag = self._current_tag
        if not tag or tag not in self._groups or self._busy:
            return
        val = self.edtNewValue.text().strip()
        if not val:
            return
        if len(val) > 5000:
            self._set_error("单条消息内容不能超过 5000 字符")
            return
        self._save_group_values(tag, tag, list(self._groups[tag]) + [val], "已添加消息", clear_input=True)

    def _edit_selected_row(self) -> None:
        tag = self._current_tag
        indices = self._selected_orig_indices()
        if not tag or tag not in self._groups or len(indices) != 1 or self._busy:
            return
        idx = indices[0]
        values = list(self._groups[tag])
        dlg = _SingleMessageDialog(self, "编辑消息内容", values[idx])
        try:
            if dlg.exec():
                new_val = dlg.value()
                if new_val != values[idx]:
                    values[idx] = new_val
                    self._save_group_values(tag, tag, values, "已修改消息内容")
        finally:
            dlg.deleteLater()

    def _delete_selected_rows(self) -> None:
        tag = self._current_tag
        indices = self._selected_orig_indices()
        if not tag or tag not in self._groups or not indices or self._busy:
            return
        if not self._confirm(
            "删除选中消息",
            f"确定从「{tag}」中删除选中的 {len(indices)} 条消息吗？",
            ok_text="删除",
        ):
            return
        drop = set(indices)
        values = [v for i, v in enumerate(self._groups[tag]) if i not in drop]
        if not values:
            self._set_error("配置至少保留一条消息；如需清空请使用「删除整组」")
            return
        self._save_group_values(tag, tag, values, f"已删除 {len(indices)} 条消息")

    def _move_selected_row(self, delta: int) -> None:
        tag = self._current_tag
        indices = self._selected_orig_indices()
        if not tag or tag not in self._groups or len(indices) != 1 or self._busy:
            return
        if self.edtRowFilter.text().strip():
            return
        values = list(self._groups[tag])
        i = indices[0]
        j = i + delta
        if not (0 <= j < len(values)):
            return
        values[i], values[j] = values[j], values[i]
        self._pending_row_select = j
        self._save_group_values(tag, tag, values, "已调整顺序")


class BlockWordPage(_NowayApiPage):
    """原生「屏蔽词转换」页：读写 dict 表 tag='block_word' 的替换映射。"""

    def __init__(
        self,
        noway_port: int = 6656,
        tokens: dict | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(noway_port, tokens, parent)
        self.setObjectName("blockWordPage")
        self._seq = 0
        self._dirty = False
        self._loading_text = False
        self._loaded_pairs: list[dict[str, str]] = []

        self._build_ui()
        self._connect_signals()
        self._update_controls()
        self.refresh()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 16, 24, 18)
        root.setSpacing(12)

        header = QHBoxLayout()
        header.setSpacing(12)
        title_box = QVBoxLayout()
        title_box.setSpacing(2)
        title_box.addWidget(SubtitleLabel("屏蔽词转换配置", self))
        desc = CaptionLabel(
            "消息发送前自动按下方映射替换屏蔽词，保存后即时生效；"
            "多个候选替换词用逗号分隔，发送时随机选一个。",
            self,
        )
        desc.setWordWrap(True)
        title_box.addWidget(desc)
        header.addLayout(title_box, 1)

        self.lblCount = BodyLabel("共 - 条映射", self)
        _set_label_color(self.lblCount, _MUTED)
        self.btnRefresh = PushButton("sync", "刷新", self)
        self.btnSave = PrimaryPushButton("save", "保存所有转换规则", self)
        header.addWidget(self.lblCount)
        header.addWidget(self.btnRefresh)
        header.addWidget(self.btnSave)
        root.addLayout(header)

        help_card = CardWidget(self)
        hl = QVBoxLayout(help_card)
        hl.setContentsMargins(16, 12, 16, 12)
        hl.setSpacing(6)
        hl.addWidget(StrongBodyLabel("映射规则（每行一条，格式：被屏蔽词 => 替换词1,替换词2）", help_card))
        rule_cap = CaptionLabel(
            "示例：微信 => 薇心,威信　｜　加我 => 找我,联系我　｜　片姐 => 小姐姐。"
            "被屏蔽词不超过 64 字符且不可重复，替换词不超过 500 字符。"
            "全表替换写入：清空文本框后保存 = 清空全部映射。",
            help_card,
        )
        rule_cap.setWordWrap(True)
        hl.addWidget(rule_cap)
        root.addWidget(help_card)
        root.addWidget(self._build_feedback_card())

        edit_card = CardWidget(self)
        el = QVBoxLayout(edit_card)
        el.setContentsMargins(14, 12, 14, 12)
        el.setSpacing(8)
        self.txtRules = PlainTextEdit(edit_card)
        self.txtRules.setFont(build_ui_font(13))
        self.txtRules.setMinimumHeight(400)
        self.txtRules.setPlaceholderText(
            "微信 => 薇心,威信\n加我 => 找我,联系我\n片姐 => 小姐姐"
        )
        el.addWidget(self.txtRules, 1)
        bottom = QHBoxLayout()
        self.lblDirty = CaptionLabel("", edit_card)
        _set_label_color(self.lblDirty, _MUTED)
        bottom.addWidget(self.lblDirty)
        bottom.addStretch(1)
        el.addLayout(bottom)
        root.addWidget(edit_card, 1)

    def _connect_signals(self) -> None:
        self.btnRefresh.clicked.connect(self.refresh)
        self.btnSave.clicked.connect(self._save)
        self.txtRules.textChanged.connect(self._on_text_changed)

    def is_dirty(self) -> bool:
        return self._dirty

    def refresh(self) -> None:
        if self._busy:
            return
        self._busy = True
        self._seq += 1
        seq = self._seq
        self._clear_feedback()
        self._update_controls()
        self._run_async(
            lambda: self._api_post("/api/rule-editor/block-words/get", payload={}),
            lambda ok, res: self._on_loaded(seq, ok, res),
        )

    def reload_web(self) -> None:
        self.refresh()

    def _on_loaded(self, seq: int, ok: bool, res) -> None:
        if seq != self._seq:
            return
        self._busy = False
        if not ok:
            self._set_error(str(res))
            self._update_controls()
            return
        rows = res.get("data") if isinstance(res, dict) else []
        pairs: list[dict[str, str]] = []
        for r in rows if isinstance(rows, list) else []:
            if not isinstance(r, dict):
                continue
            word = str(r.get("value") or "").strip()
            repl = str(r.get("description") or "").strip()
            if word:
                pairs.append({"word": word, "replacement": repl})
        self._loaded_pairs = pairs
        self._loading_text = True
        try:
            self.txtRules.setPlainText(format_block_words(pairs))
        finally:
            self._loading_text = False
        self._dirty = False
        self._set_note(f"已加载 {len(pairs)} 条屏蔽词转换映射")
        self._update_controls()

    def _on_text_changed(self) -> None:
        if self._loading_text:
            return
        self._dirty = True
        self._update_controls()

    def _update_controls(self) -> None:
        non_empty = sum(1 for ln in self.txtRules.toPlainText().splitlines() if ln.strip())
        self.lblCount.setText(f"当前编辑 {non_empty} 行（已生效 {len(self._loaded_pairs)} 条）")
        self.lblDirty.setText(
            "有未保存的修改 — 点击右上角「保存所有转换规则」后生效"
            if self._dirty
            else "当前内容与已生效配置一致"
        )
        self.btnRefresh.setEnabled(not self._busy)
        self.btnSave.setEnabled(not self._busy)
        self.txtRules.setEnabled(not self._busy)

    def _save(self) -> None:
        if self._busy:
            return
        try:
            pairs = parse_block_word_lines(self.txtRules.toPlainText())
        except ValueError as exc:
            self._set_error(f"保存失败：{exc}")
            return

        if not pairs and self._loaded_pairs:
            if not self._confirm(
                "清空屏蔽词映射",
                f"当前已生效 {len(self._loaded_pairs)} 条映射。\n文本框为空，保存将清空全部映射，确定继续吗？",
                ok_text="清空并保存",
            ):
                return

        self._busy = True
        self._clear_feedback()
        self._update_controls()

        def cb(ok: bool, res) -> None:
            self._busy = False
            if ok:
                self._loaded_pairs = [dict(p) for p in pairs]
                self._dirty = False
                count = (res or {}).get("count", len(pairs)) if isinstance(res, dict) else len(pairs)
                self._set_note(f"屏蔽词转换映射已保存（{count} 条），即时生效")
            else:
                self._set_error(f"保存失败：{res}")
            self._update_controls()

        self._run_async(
            lambda: self._api_post("/api/rule-editor/block-words", payload={"pairs": pairs}),
            cb,
        )
