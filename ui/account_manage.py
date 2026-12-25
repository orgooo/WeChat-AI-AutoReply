"""Native account-management page backed by local noway HTTP API.

Reads live health/pause/runtime data from noway's rule-editor and ops APIs.
Supplements ``user_info.uid`` / ``enabled`` via a read-only SQLite query so delete
and enabled-status display match backend semantics. Mutations always go through
noway HTTP endpoints (never direct DB writes).
"""

from __future__ import annotations

import os
import sqlite3
from datetime import datetime
from urllib.parse import quote

import requests
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ui.message_config import (
    _ERR_COLOR,
    _MUTED,
    _NowayApiPage,
    _OK_COLOR,
    _set_label_color,
)
from ui.widgets import (
    BodyLabel,
    CaptionLabel,
    CardWidget,
    LineEdit,
    ModernDialog,
    PlainTextEdit,
    PrimaryPushButton,
    PushButton,
    SpinBox,
    StrongBodyLabel,
    SubtitleLabel,
    TableWidget,
)

_AGE_TO_CODE = {"18以下": 1, "18-23岁": 2, "23以上": 3}


def _to_int(value, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _format_ts(raw) -> str:
    s = str(raw or "").strip()
    if not s:
        return "—"
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone()
        return dt.strftime("%m-%d %H:%M")
    except ValueError:
        return s[:16]


def read_user_info_rows(db_path: str) -> list[dict]:
    """Read-only ``user_info`` rows for uid/enabled fields missing from HTTP JSON."""
    if not db_path or not os.path.exists(db_path):
        return []
    db_uri_path = quote(os.path.abspath(db_path).replace("\\", "/"), safe="/:")
    con = sqlite3.connect(f"file:{db_uri_path}?mode=ro", uri=True, timeout=3.0)
    try:
        rows = con.execute(
            "SELECT uid, id, no, username, enabled, country, age, locked FROM user_info"
        ).fetchall()
    finally:
        con.close()
    out: list[dict] = []
    for uid, alias, no, phone, enabled, country, age, locked in rows:
        alias_s = str(alias or "").strip()
        if not alias_s:
            continue
        no_s = str(no or "").strip()
        age_s = str(age or "").strip()
        out.append(
            {
                "uid": _to_int(uid, -1),
                "no": _to_int(no_s, 9999) if no_s.isdigit() else 9999,
                "no_text": no_s,
                "name": alias_s,
                "phone": str(phone or "").strip(),
                "enabled": bool(enabled),
                "country": str(country or "").strip() or "中国",
                "db_age": age_s if age_s and age_s != "0" else "",
                "db_locked": bool(locked),
            }
        )
    return out


def merge_accounts(user_rows: list[dict], health_payload: dict) -> list[dict]:
    """Merge ``user_info`` rows with ``/pzs-health`` stats, deduplicating stale rows."""
    data = health_payload.get("data") if isinstance(health_payload, dict) else {}
    raw_accounts = data.get("accounts") if isinstance(data, dict) else []
    if not isinstance(raw_accounts, list):
        raw_accounts = []

    best_health: dict[str, tuple[tuple, dict]] = {}
    for a in raw_accounts:
        if not isinstance(a, dict):
            continue
        name = str(a.get("account_name") or "").strip()
        if not name:
            continue
        # Prefer rows actually joined to user_info (has phone + site user_id).
        uid_s = str(a.get("user_id") or "").strip()
        score = (
            1 if str(a.get("phone") or "").strip() else 0,
            1 if uid_s and uid_s != name else 0,
            str(a.get("checked_at") or ""),
        )
        if name not in best_health or score > best_health[name][0]:
            best_health[name] = (score, a)

    merged: list[dict] = []
    if user_rows:
        for u in user_rows:
            name = u["name"]
            h = (best_health.get(name) or (None, {}))[1]
            checked_at = h.get("checked_at")
            health_user_id = str(h.get("user_id") or "").strip() or name
            merged.append(
                {
                    "uid": u["uid"],
                    "no": u["no"],
                    "no_text": str(h.get("account_no") or u["no_text"] or u["no"]),
                    "name": name,
                    "phone": u["phone"] or str(h.get("phone") or ""),
                    "enabled": bool(u["enabled"]),
                    "country": u["country"],
                    "age": str(h.get("age") or u["db_age"] or "—"),
                    "locked": bool(u["db_locked"] or h.get("locked")),
                    "paused": bool(h.get("paused")),
                    "quality_rate": _to_int(h.get("quality_rate"), 0) if checked_at else None,
                    "delta": _to_int(h.get("delta"), 0),
                    "has_checked": bool(checked_at),
                    "checked_at": checked_at,
                    "match_total": _to_int(h.get("match_total"), 0),
                    "match_since": _to_int(h.get("match_total_since_start"), 0),
                    "match_female": _to_int(h.get("match_female"), 0),
                    "captcha_success": _to_int(h.get("captcha_success"), 0),
                    "captcha_attempts": _to_int(h.get("captcha_attempts"), 0),
                    "health_user_id": health_user_id,
                }
            )
    else:
        # Fallback when local DB is unreachable: deduplicated health rows.
        for name, (_, h) in best_health.items():
            uid_s = str(h.get("user_id") or "").strip()
            if uid_s == name and not str(h.get("phone") or "").strip():
                continue
            checked_at = h.get("checked_at")
            merged.append(
                {
                    "uid": -1,
                    "no": _to_int(h.get("account_no"), 9999),
                    "no_text": str(h.get("account_no") or ""),
                    "name": name,
                    "phone": str(h.get("phone") or ""),
                    "enabled": True,
                    "country": str(h.get("country") or "中国"),
                    "age": str(h.get("age") or "—"),
                    "locked": bool(h.get("locked")),
                    "paused": bool(h.get("paused")),
                    "quality_rate": _to_int(h.get("quality_rate"), 0) if checked_at else None,
                    "delta": _to_int(h.get("delta"), 0),
                    "has_checked": bool(checked_at),
                    "checked_at": checked_at,
                    "match_total": _to_int(h.get("match_total"), 0),
                    "match_since": _to_int(h.get("match_total_since_start"), 0),
                    "match_female": _to_int(h.get("match_female"), 0),
                    "captcha_success": _to_int(h.get("captcha_success"), 0),
                    "captcha_attempts": _to_int(h.get("captcha_attempts"), 0),
                    "health_user_id": uid_s or name,
                }
            )
        merged.sort(key=lambda r: r["no"])
    return merged


def account_status_text(a: dict) -> tuple[str, str]:
    if a.get("locked"):
        return "已锁定", _ERR_COLOR
    if not a.get("enabled"):
        return "未启用", _MUTED
    if a.get("paused"):
        return "已暂停", "#B54708"
    return "正常", _OK_COLOR


class _AddAccountDialog(ModernDialog):
    def __init__(self, parent: QWidget | None, pool_blocked_reason: str = ""):
        super().__init__(title="新增账号", parent=parent)
        self.setMinimumWidth(580)
        self.viewLayout.addWidget(SubtitleLabel("新增账号到 noway 账号池", self))

        self.viewLayout.addWidget(StrongBodyLabel("手机号", self))
        self.edtPhone = LineEdit(self)
        self.edtPhone.setPlaceholderText("输入手机号（必填）")
        self.viewLayout.addWidget(self.edtPhone)

        self.viewLayout.addWidget(StrongBodyLabel("登录密码", self))
        self.edtPassword = LineEdit(self)
        self.edtPassword.setPlaceholderText("登录密码（与下方站点密文至少填一项）")
        self.viewLayout.addWidget(self.edtPassword)

        self.viewLayout.addWidget(StrongBodyLabel("站点 idEncrypted 密文（可选）", self))
        self.txtEncrypted = PlainTextEdit(self)
        self.txtEncrypted.setMinimumHeight(85)
        self.txtEncrypted.setPlaceholderText("可选：站点 idEncrypted 密文（只给密文也会被巡检自动识别）")
        self.viewLayout.addWidget(self.txtEncrypted)

        country_row = QHBoxLayout()
        country_row.addWidget(StrongBodyLabel("国家：", self))
        self.edtCountry = LineEdit(self)
        self.edtCountry.setText("中国")
        country_row.addWidget(self.edtCountry)
        self.viewLayout.addLayout(country_row)

        hint = CaptionLabel(
            pool_blocked_reason
            or "说明：账号池变更要求运行集为空；写入占位后即使未启动也会出现在列表里（未启用状态），等下次巡检或启动后启用。",
            self,
        )
        hint.setWordWrap(True)
        self.viewLayout.addWidget(hint)

        self.lblError = BodyLabel("", self)
        _set_label_color(self.lblError, _ERR_COLOR)
        self.lblError.setWordWrap(True)
        self.viewLayout.addWidget(self.lblError)
        self.yesButton.setText("保存")

    def validate(self) -> bool:
        if not self.edtPhone.text().strip():
            self.lblError.setText("手机号不能为空")
            return False
        if not self.edtPassword.text().strip() and not self.txtEncrypted.toPlainText().strip():
            self.lblError.setText("登录密码与站点 idEncrypted 密文至少填一项")
            return False
        self.lblError.setText("")
        return True

    def payload(self) -> dict:
        body: dict = {
            "phone": self.edtPhone.text().strip(),
            "country": self.edtCountry.text().strip() or "中国",
        }
        pwd = self.edtPassword.text().strip()
        enc = self.txtEncrypted.toPlainText().strip()
        if pwd:
            body["password"] = pwd
        if enc:
            body["id_encrypted"] = enc
        return body


class _ChangeAgeDialog(ModernDialog):
    def __init__(self, parent: QWidget | None, account: dict):
        super().__init__(title="修改账号年龄段", parent=parent)
        self.setMinimumWidth(460)
        self.viewLayout.addWidget(SubtitleLabel("修改账号年龄段", self))
        self.viewLayout.addWidget(
            BodyLabel(f"账号：{account['name']}（{account['phone'] or '无手机号'}）", self)
        )
        self.cmbAge = QComboBox(self)
        for label, code in _AGE_TO_CODE.items():
            self.cmbAge.addItem(label, code)
        idx = self.cmbAge.findText(str(account.get("age") or ""))
        self.cmbAge.setCurrentIndex(max(idx, 0))
        self.viewLayout.addWidget(self.cmbAge)
        note = CaptionLabel(
            "提示：平台曾收回匿名改龄接口，若平台侧拒绝，页面会直接显示后端返回的原因。",
            self,
        )
        note.setWordWrap(True)
        self.viewLayout.addWidget(note)
        self.yesButton.setText("提交")

    def age_code(self) -> int:
        return int(self.cmbAge.currentData())


class _StartAccountsDialog(ModernDialog):
    def __init__(self, parent: QWidget | None, active_users: int, age_plan: dict):
        super().__init__(title="启动账号", parent=parent)
        self.setMinimumWidth(520)
        self._mode = None
        self.viewLayout.addWidget(SubtitleLabel("启动 noway 账号", self))

        buckets = []
        data = (age_plan or {}).get("data") if isinstance(age_plan, dict) else None
        if isinstance(data, dict) and isinstance(data.get("buckets"), list):
            buckets = data["buckets"]

        self.lblInfo = BodyLabel(f"当前运行集内已有 {active_users} 个账号。", self)
        self.lblInfo.setWordWrap(True)
        self.viewLayout.addWidget(self.lblInfo)
        self.viewLayout.addWidget(
            StrongBodyLabel("方式一：按年龄段启动未在运行集的可用账号", self)
        )

        self._spins: list[tuple[str, SpinBox, int]] = []
        if buckets:
            for b in buckets:
                age_label = str((b or {}).get("age") or "")
                if not age_label:
                    continue
                available = max(_to_int((b or {}).get("available"), 0), 0)
                row = QHBoxLayout()
                row.addWidget(BodyLabel(f"{age_label}（可启 {available}）", self), 1)
                spin = SpinBox(self)
                spin.setRange(0, available)
                spin.setValue(available)
                row.addWidget(spin)
                self.viewLayout.addLayout(row)
                self._spins.append((age_label, spin, available))
        else:
            self.viewLayout.addWidget(CaptionLabel("暂未获取到年龄段分布，请用下方默认启动。", self))

        self.lblError = BodyLabel("", self)
        _set_label_color(self.lblError, _ERR_COLOR)
        self.lblError.setWordWrap(True)
        self.viewLayout.addWidget(self.lblError)

        div = CardWidget(self)
        div.setFixedHeight(1)
        self.viewLayout.addWidget(div)

        self.viewLayout.addWidget(StrongBodyLabel("方式二：发送默认「？启动」指令", self))
        cmd_hint = CaptionLabel(
            "由 noway 按默认候选拉起浏览器并启动（适合首次启动或希望使用内置默认筛选的场景）。",
            self,
        )
        cmd_hint.setWordWrap(True)
        self.viewLayout.addWidget(cmd_hint)
        self.btnCmdLaunch = PushButton("play", "发送「？启动」默认启动指令", self)
        self.btnCmdLaunch.clicked.connect(self._choose_command)
        self.viewLayout.addWidget(self.btnCmdLaunch)
        self.yesButton.setText("按所选年龄段启动")

    def _choose_command(self) -> None:
        self._mode = "command"
        self.accept()

    def validate(self) -> bool:
        total = sum(spin.value() for _, spin, _ in self._spins)
        if total <= 0:
            self.lblError.setText("所选年龄段启动数量合计为 0，请调整数量或使用下方「？启动」指令")
            return False
        self._mode = "age"
        self.lblError.setText("")
        return True

    def result_data(self) -> tuple[str, dict]:
        if self._mode == "command":
            return "command", {}
        counts = [{"age": label, "count": spin.value()} for label, spin, _ in self._spins]
        return "age", {"counts": counts}


class AccountManagePage(_NowayApiPage):
    """原生「账号管理」页。"""

    def __init__(
        self,
        noway_port: int = 6656,
        tokens: dict | None = None,
        noway_dir: str = "",
        parent: QWidget | None = None,
    ):
        super().__init__(noway_port, tokens, parent)
        self.setObjectName("accountManagePage")
        self._chat_token = str((tokens or {}).get("CHAT_TOKEN") or self._auth_token)
        self._db_path = os.path.join(noway_dir, "data", "noway.db") if noway_dir else ""
        self._timeout = 45.0

        self._accounts: list[dict] = []
        self._selected_name: str | None = None
        self._active_users = 0
        self._paused_users = 0
        self._running_switch = False
        self._age_plan: dict = {}
        self._seq = 0
        self._rendering_table = False

        self._build_ui()
        self._connect_signals()
        self._update_controls()
        self.refresh()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 16, 24, 18)
        root.setSpacing(10)

        header = QHBoxLayout()
        header.setSpacing(12)
        title_box = QVBoxLayout()
        title_box.setSpacing(2)
        title_box.addWidget(SubtitleLabel("账号管理", self))
        desc = CaptionLabel(
            "管理 noway 账号池：查看账号状态、质量分与匹配统计，支持暂停/恢复、改年龄段、"
            "增删账号、启动与全局控制，保存后直接生效。",
            self,
        )
        desc.setWordWrap(True)
        title_box.addWidget(desc)
        header.addLayout(title_box, 1)

        self.lblSummary = BodyLabel("共 - 个账号", self)
        _set_label_color(self.lblSummary, _MUTED)
        self.btnRefresh = PushButton("sync", "刷新", self)
        self.btnAdd = PrimaryPushButton("add", "新增账号", self)
        header.addWidget(self.lblSummary)
        header.addWidget(self.btnRefresh)
        header.addWidget(self.btnAdd)
        root.addLayout(header)
        root.addWidget(self._build_feedback_card())

        pool_card = CardWidget(self)
        pl = QVBoxLayout(pool_card)
        pl.setContentsMargins(14, 10, 14, 10)
        pl.setSpacing(8)

        r1 = QHBoxLayout()
        r1.setSpacing(10)
        self.lblPoolState = StrongBodyLabel("运行集 - 个 · 已暂停 - 个", pool_card)
        self.lblSwitch = BodyLabel("", pool_card)
        _set_label_color(self.lblSwitch, _MUTED)
        r1.addWidget(self.lblPoolState)
        r1.addWidget(self.lblSwitch)
        r1.addStretch(1)
        self.btnHealth = PushButton("sync", "手动巡检（刷质量分）", pool_card)
        self.btnReorder = PushButton("sync", "重排序压实序号", pool_card)
        r1.addWidget(self.btnHealth)
        r1.addWidget(self.btnReorder)
        pl.addLayout(r1)

        r2 = QHBoxLayout()
        r2.setSpacing(8)
        self.btnLaunch = PrimaryPushButton("play", "启动账号…", pool_card)
        self.btnPauseAll = PushButton("pause", "全部暂停", pool_card)
        self.btnResumeAll = PushButton("play", "恢复全部", pool_card)
        r2.addWidget(self.btnLaunch)
        r2.addWidget(self.btnPauseAll)
        r2.addWidget(self.btnResumeAll)
        self.lblPoolHint = CaptionLabel("", pool_card)
        self.lblPoolHint.setWordWrap(True)
        _set_label_color(self.lblPoolHint, _MUTED)
        r2.addWidget(self.lblPoolHint, 1)
        pl.addLayout(r2)
        root.addWidget(pool_card)

        filter_row = QHBoxLayout()
        filter_row.setSpacing(10)
        self.edtFilter = LineEdit(self)
        self.edtFilter.setPlaceholderText("搜索别名或手机号…")
        self.edtFilter.setClearButtonEnabled(True)
        self.cmbState = QComboBox(self)
        for label in ("全部状态", "仅已暂停", "仅正常未暂停", "仅已锁定", "未巡检", "仅未启用"):
            self.cmbState.addItem(label)
        self.cmbSort = QComboBox(self)
        self.cmbSort.addItem("按序号排序", "no")
        self.cmbSort.addItem("按质量分排序", "quality")
        self.cmbSort.addItem("按匹配数排序", "match")
        filter_row.addWidget(self.edtFilter, 1)
        filter_row.addWidget(self.cmbState)
        filter_row.addWidget(self.cmbSort)
        root.addLayout(filter_row)

        table_card = CardWidget(self)
        tl = QVBoxLayout(table_card)
        tl.setContentsMargins(14, 10, 14, 12)
        tl.setSpacing(8)

        sel_bar = QHBoxLayout()
        self.lblSelTitle = StrongBodyLabel("未选中账号（点击表格某一行进行选择）", table_card)
        sel_bar.addWidget(self.lblSelTitle)
        sel_bar.addStretch(1)
        tl.addLayout(sel_bar)

        self.table = TableWidget(table_card)
        headers = ["序号", "别名", "手机号", "年龄段", "状态", "质量分", "匹配 总/次", "验证码 成/试", "上次巡检"]
        self.table.setColumnCount(len(headers))
        self.table.setHorizontalHeaderLabels(headers)
        widths = [52, 60, 125, 88, 80, 86, 96, 100]
        hh = self.table.horizontalHeader()
        for i, w in enumerate(widths):
            hh.setSectionResizeMode(i, QHeaderView.ResizeMode.Fixed)
            self.table.setColumnWidth(i, w)
        hh.setSectionResizeMode(len(headers) - 1, QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setFocusPolicy(Qt.StrongFocus)
        tl.addWidget(self.table, 1)

        ops = QHBoxLayout()
        ops.setSpacing(8)
        self.btnTogglePause = PushButton("暂停选中账号", table_card)
        self.btnAge = PushButton("修改年龄段", table_card)
        self.btnDelete = PushButton("delete", "删除账号", table_card)
        ops.addWidget(self.btnTogglePause)
        ops.addWidget(self.btnAge)
        ops.addWidget(self.btnDelete)
        ops.addStretch(1)
        tip = CaptionLabel("暂停/恢复、删除账号即时写入 noway", table_card)
        _set_label_color(tip, _MUTED)
        ops.addWidget(tip)
        tl.addLayout(ops)
        root.addWidget(table_card, 1)

    def _connect_signals(self) -> None:
        self.btnRefresh.clicked.connect(self.refresh)
        self.btnAdd.clicked.connect(self._add_account)
        self.btnLaunch.clicked.connect(self._launch_accounts)
        self.btnPauseAll.clicked.connect(self._pause_all)
        self.btnResumeAll.clicked.connect(self._resume_all)
        self.btnHealth.clicked.connect(self._run_health_check)
        self.btnReorder.clicked.connect(self._reorder_accounts)
        self.edtFilter.textChanged.connect(self._populate_table)
        self.cmbState.currentIndexChanged.connect(self._populate_table)
        self.cmbSort.currentIndexChanged.connect(self._populate_table)
        self.table.itemSelectionChanged.connect(self._on_selection_changed)
        self.btnTogglePause.clicked.connect(self._toggle_selected_pause)
        self.btnAge.clicked.connect(self._change_selected_age)
        self.btnDelete.clicked.connect(self._delete_selected)

    # ------------------------------------------------------------------
    # Load
    # ------------------------------------------------------------------
    def refresh(self) -> None:
        if self._busy:
            return
        self._busy = True
        self._seq += 1
        seq = self._seq
        self._update_controls()

        def load():
            health = self._api_post("/api/rule-editor/pzs-health", payload={})
            svc = self._api_post("/api/rule-editor/service-status", payload={})
            plan = self._api_post("/api/rule-editor/startup/age-plan", payload={})
            try:
                user_rows = read_user_info_rows(self._db_path)
            except sqlite3.Error:
                user_rows = []
            return health, svc, plan, user_rows

        self._run_async(load, lambda ok, res: self._on_loaded(seq, ok, res))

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
        health, svc, plan, user_rows = res
        self._accounts = merge_accounts(user_rows, health)
        self._age_plan = plan if isinstance(plan, dict) else {}
        s = ((svc or {}).get("data") or {}).get("self") or {}
        self._active_users = _to_int(s.get("active_users"), 0)
        self._paused_users = _to_int(s.get("paused_users"), 0)
        self._running_switch = bool(s.get("running_switch", True))

        enabled_cnt = sum(1 for a in self._accounts if a["enabled"])
        self.lblSummary.setText(f"共 {len(self._accounts)} 个账号（启用 {enabled_cnt}）")
        self.lblPoolState.setText(
            f"运行集 {self._active_users} 个 · 已暂停 {self._paused_users} 个"
        )
        self.lblSwitch.setText(
            "全局运行开关：开启" if self._running_switch else "全局运行开关：关闭"
        )
        self.lblSwitch.setToolTip("运行开关对应 noway 的「?开始 / ?暂停」全局状态")

        if self._active_users > 0:
            self.lblPoolHint.setText(
                f"当前运行集有 {self._active_users} 个账号：新增/删除/重排序暂不可用"
                "（后端要求运行集为空；在「控制台」重启 noway 且尚未启动账号时可操作，暂停不会清空运行集）。"
            )
        else:
            self.lblPoolHint.setText("运行集为空，可进行增删账号或重排序操作。")
        self.lblPoolHint.setToolTip(self.lblPoolHint.text())

        names = {a["name"] for a in self._accounts}
        if self._selected_name not in names:
            self._selected_name = self._accounts[0]["name"] if self._accounts else None
        self._populate_table()
        self._set_note(f"已加载 {len(self._accounts)} 个账号状态")
        self._update_controls()

    # ------------------------------------------------------------------
    # Table rendering
    # ------------------------------------------------------------------
    def _visible_accounts(self) -> list[dict]:
        kw = self.edtFilter.text().strip().lower()
        state_idx = self.cmbState.currentIndex()
        out = []
        for a in self._accounts:
            if kw and kw not in a["name"].lower() and kw not in a["phone"].lower():
                continue
            if state_idx == 1 and not a["paused"]:
                continue
            if state_idx == 2 and (a["paused"] or a["locked"] or not a["enabled"]):
                continue
            if state_idx == 3 and not a["locked"]:
                continue
            if state_idx == 4 and a["has_checked"]:
                continue
            if state_idx == 5 and a["enabled"]:
                continue
            out.append(a)

        mode = self.cmbSort.currentData()
        if mode == "quality":
            out.sort(key=lambda a: (a["quality_rate"] if a["quality_rate"] is not None else -1), reverse=True)
        elif mode == "match":
            out.sort(key=lambda a: a["match_total"], reverse=True)
        else:
            out.sort(key=lambda a: a["no"])
        return out

    def _populate_table(self) -> None:
        rows = self._visible_accounts()
        self._rendering_table = True
        try:
            self.table.clearSelection()
            self.table.setRowCount(0)
            self.table.setRowCount(len(rows))
            select_row = -1
            for r, a in enumerate(rows):
                status_txt, status_color = account_status_text(a)
                q_txt = "未巡检" if a["quality_rate"] is None else (
                    f"{a['quality_rate']} ({a['delta']:+d})" if a["delta"] else str(a["quality_rate"])
                )
                cap_txt = (
                    f"{a['captcha_success']}/{a['captcha_attempts']}"
                    if a["captcha_attempts"] > 0
                    else "—"
                )
                cells = [
                    str(a["no"]),
                    a["name"],
                    a["phone"] or "—",
                    a["age"],
                    status_txt,
                    q_txt,
                    f"{a['match_total']} / {a['match_since']}",
                    cap_txt,
                    _format_ts(a["checked_at"]),
                ]
                tooltip = (
                    f"国家：{a['country']}\n女粉匹配：{a['match_female']}\n"
                    f"本次启动累计：{a['match_since']}\n锁定状态：{'是' if a['locked'] else '否'}"
                )
                for c, val in enumerate(cells):
                    item = QTableWidgetItem(val)
                    item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
                    item.setData(Qt.ItemDataRole.UserRole, a["name"])
                    item.setToolTip(tooltip)
                    if c == 4:
                        item.setForeground(QColor(status_color))
                    if c in (0, 4, 5, 6, 7):
                        item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    self.table.setItem(r, c, item)
                if a["name"] == self._selected_name:
                    select_row = r
            if select_row >= 0:
                self.table.selectRow(select_row)
        finally:
            self._rendering_table = False
        self._update_controls()

    def _selected_account(self) -> dict | None:
        items = self.table.selectedItems()
        name = self._selected_name
        if items:
            name = items[0].data(Qt.ItemDataRole.UserRole) or name
        for a in self._accounts:
            if a["name"] == name:
                return a
        return None

    def _on_selection_changed(self) -> None:
        if self._rendering_table:
            return
        sel = self._selected_account()
        if sel:
            self._selected_name = sel["name"]
        self._update_controls()

    def _update_controls(self) -> None:
        busy = self._busy
        sel = self._selected_account()
        pool_blocked = self._active_users > 0

        self.btnRefresh.setEnabled(not busy)
        self.btnAdd.setEnabled(not busy and not pool_blocked)
        self.btnAdd.setToolTip(
            f"运行集当前有 {self._active_users} 个账号，增删账号需运行集为空" if pool_blocked else ""
        )
        self.btnReorder.setEnabled(not busy and not pool_blocked)
        self.btnReorder.setToolTip(self.btnAdd.toolTip() if pool_blocked else "压实序号并同步改名关联配置")
        self.btnLaunch.setEnabled(not busy)
        self.btnPauseAll.setEnabled(not busy)
        self.btnResumeAll.setEnabled(not busy)
        self.btnHealth.setEnabled(not busy)

        self.btnTogglePause.setEnabled(sel is not None and not busy)
        self.btnAge.setEnabled(sel is not None and not busy)
        can_del = sel is not None and sel.get("uid", -1) >= 0 and not pool_blocked and not busy
        self.btnDelete.setEnabled(can_del)
        del_tip = ""
        if pool_blocked:
            del_tip = f"运行集当前有 {self._active_users} 个账号，删除需运行集为空"
        elif sel and sel.get("uid", -1) < 0:
            del_tip = "无法获取该账号的内部 uid"
        self.btnDelete.setToolTip(del_tip)

        if sel:
            self.lblSelTitle.setText(f"当前选中：{sel['name']}（{sel['phone'] or '无手机号'}）")
            self.btnTogglePause.setText("恢复选中账号" if sel["paused"] else "暂停选中账号")
        else:
            self.lblSelTitle.setText("未选中账号（点击表格某一行进行选择）")
            self.btnTogglePause.setText("暂停选中账号")
        self.table.setEnabled(not busy)

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------
    def _run_action(self, fn, note: str, reload_after: bool = True) -> None:
        if self._busy:
            return
        self._busy = True
        self._clear_feedback()
        self._update_controls()

        def cb(ok: bool, res) -> None:
            self._busy = False
            if ok:
                extra = ""
                if isinstance(res, dict) and isinstance(res.get("data"), dict):
                    extra = str(res["data"].get("message") or "")
                self._set_note(extra or note)
                if reload_after:
                    self.refresh()
                    return
            else:
                self._set_error(str(res))
            self._update_controls()

        self._run_async(fn, cb)

    def _add_account(self) -> None:
        reason = ""
        if self._active_users > 0:
            reason = f"运行集当前有 {self._active_users} 个账号，后端要求运行集为空才能增删账号。"
        dlg = _AddAccountDialog(self, reason)
        try:
            if dlg.exec():
                body = dlg.payload()
                self._run_action(
                    lambda: self._api_post("/api/rule-editor/pzs-health/account", payload=body),
                    f"已新增账号 {body['phone']}（待启动或巡检后生效）",
                )
        finally:
            dlg.deleteLater()

    def _toggle_selected_pause(self) -> None:
        a = self._selected_account()
        if not a or self._busy:
            return
        action = "resume" if a["paused"] else "pause"
        path = f"/api/rule-editor/pzs-health/{quote(a['name'], safe='')}/{action}"
        note = f"已{'恢复' if action == 'resume' else '暂停'}账号「{a['name']}」"
        self._run_action(lambda: self._api_post(path, payload={}), note)

    def _change_selected_age(self) -> None:
        a = self._selected_account()
        if not a or self._busy:
            return
        dlg = _ChangeAgeDialog(self, a)
        try:
            if dlg.exec():
                code = dlg.age_code()
                key = a["health_user_id"] or a["name"]
                path = f"/api/rule-editor/pzs-health/{quote(key, safe='')}/age"
                self._run_action(
                    lambda: self._api_post(path, payload={"age": code}),
                    f"已提交账号「{a['name']}」年龄段修改",
                )
        finally:
            dlg.deleteLater()

    def _delete_selected(self) -> None:
        a = self._selected_account()
        if not a or self._busy or a.get("uid", -1) < 0:
            return
        if not self._confirm(
            "删除账号",
            f"确定从 noway 账号池删除账号「{a['name']}」（手机号 {a['phone'] or '无'}）吗？\n"
            "关联配置会一并清理且不可恢复（仅删除 noway 账号记录，不影响本应用微信转发）。",
            ok_text="删除",
        ):
            return
        uid = int(a["uid"])
        self._run_action(
            lambda: self._api_post(f"/api/rule-editor/pzs-health/account/{uid}/delete", payload={}),
            f"已删除账号「{a['name']}」",
        )

    def _pause_all(self) -> None:
        self._run_action(
            lambda: self._api_post("/api/ops/pause", payload={}),
            "已全部暂停（运行开关已关闭）",
        )

    def _resume_all(self) -> None:
        self._run_action(
            lambda: self._api_post("/api/ops/resume", payload={}),
            "已恢复全部（清空暂停名单并开启运行开关）",
        )

    def _run_health_check(self) -> None:
        if self._busy:
            return
        self._busy = True
        self._clear_feedback()
        self._set_note("正在手动巡检全部启用账号，可能需要数十秒，请稍候…")
        self._update_controls()

        def cb(ok: bool, res) -> None:
            self._busy = False
            if ok:
                self._set_note("手动巡检完成，账号质量分已刷新")
                self.refresh()
            else:
                self._set_error(f"手动巡检未完成：{res}")
            self._update_controls()

        self._run_async(
            lambda: self._api_post("/api/rule-editor/pzs-health/refresh", payload={}, timeout=180.0),
            cb,
        )

    def _reorder_accounts(self) -> None:
        if self._busy or self._active_users > 0:
            return
        if not self._confirm(
            "重排序压实序号",
            "将按当前质量分从低到高重排「一、二、三…」序号，并同步修改话术/规则配置里引用的别名。\n"
            "请确认现在 noway 刚重启、尚未启动账号。确定继续吗？",
            ok_text="确定重排",
        ):
            return
        self._run_action(
            lambda: self._api_post("/api/rule-editor/pzs-health/reorder", payload={}),
            "重排序已完成",
        )

    def _send_default_launch_command(self):
        url = f"http://127.0.0.1:{self._noway_port}/api/chat/send"
        headers = {"Authorization": f"Bearer {self._chat_token}", "Content-Type": "application/json"}
        try:
            resp = requests.post(
                url,
                json={"msg_type": 1, "content": "？启动"},
                headers=headers,
                timeout=15,
            )
        except requests.exceptions.RequestException as exc:
            raise RuntimeError(f"发送启动指令失败：{exc}") from exc
        if resp.status_code >= 400:
            raise RuntimeError(f"发送启动指令失败 HTTP {resp.status_code}：{(resp.text or '')[:160]}")
        return resp.json() if resp.text else {}

    def _launch_accounts(self) -> None:
        dlg = _StartAccountsDialog(self, self._active_users, self._age_plan)
        try:
            if not dlg.exec():
                return
            mode, payload = dlg.result_data()
        finally:
            dlg.deleteLater()

        if mode == "command":
            self._run_action(
                self._send_default_launch_command,
                "已发送「？启动」指令，noway 正在后台拉起账号浏览器（稍后自动刷新）",
                reload_after=False,
            )
        else:
            self._run_action(
                lambda: self._api_post("/api/rule-editor/startup/run-by-age", payload=payload),
                "已提交按年龄段启动计划，账号正在启动（稍后自动刷新）",
                reload_after=False,
            )
        QTimer.singleShot(10000, self.refresh)
