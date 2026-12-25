"""Pure PySide6 sub-pages for the WeChat Forwarding Control Center."""

from __future__ import annotations

import json
import os

from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from ui.theme import build_ui_font

from ui.chat_review import ChatReviewPage

from ui.widgets import (
    BodyLabel,
    CaptionLabel,
    CardWidget,
    IconWidget,
    LineEdit,
    ListWidget,
    ModernCheckBox,
    PlainTextEdit,
    PrimaryPushButton,
    PushButton,
    ScrollArea,
    StrongBodyLabel,
    SubtitleLabel,
    ToggleSwitch,
)


class HomePage(QWidget):
    """Dashboard page showing live status, quick actions, and streaming logs."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("homePage")

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 16, 24, 18)
        root.setSpacing(14)

        # Page header
        header = QVBoxLayout()
        header.setSpacing(2)
        header.addWidget(SubtitleLabel("控制台与实时监控", self))
        header.addWidget(
            CaptionLabel(
                "实时监测微信客户端连接、消息转发守护进程与转发流水",
                self,
            )
        )
        root.addLayout(header)

        # Status cards row
        status_row = QHBoxLayout()
        status_row.setSpacing(12)

        self.cardWx = CardWidget(self)
        wx_lay = QHBoxLayout(self.cardWx)
        wx_lay.setContentsMargins(16, 14, 16, 14)
        wx_lay.setSpacing(12)
        self.icoWx = IconWidget("chat", size=28, parent=self.cardWx)
        wx_txt = QVBoxLayout()
        wx_txt.setSpacing(2)
        wx_txt.addWidget(StrongBodyLabel("微信客户端", self.cardWx))
        self.lblWxStatus = BodyLabel("⚪ 检测中...", self.cardWx)
        wx_txt.addWidget(self.lblWxStatus)
        wx_lay.addWidget(self.icoWx)
        wx_lay.addLayout(wx_txt, 1)

        self.cardBot = CardWidget(self)
        bot_lay = QHBoxLayout(self.cardBot)
        bot_lay.setContentsMargins(16, 14, 16, 14)
        bot_lay.setSpacing(12)
        self.icoBot = IconWidget("bot", size=28, parent=self.cardBot)
        bot_txt = QVBoxLayout()
        bot_txt.setSpacing(2)
        bot_txt.addWidget(StrongBodyLabel("转发守护进程", self.cardBot))
        self.lblBotStatus = BodyLabel("⚪ 正在检测...", self.cardBot)
        bot_txt.addWidget(self.lblBotStatus)
        bot_lay.addWidget(self.icoBot)
        bot_lay.addLayout(bot_txt, 1)

        status_row.addWidget(self.cardWx, 1)
        status_row.addWidget(self.cardBot, 1)
        root.addLayout(status_row)

        # noway backend service card (status + start/stop + auto-start option)
        noway_card = CardWidget(self)
        noway_lay = QHBoxLayout(noway_card)
        noway_lay.setContentsMargins(16, 12, 14, 12)
        noway_lay.setSpacing(12)

        self.icoNoway = IconWidget("server", size=28, parent=noway_card)
        noway_txt = QVBoxLayout()
        noway_txt.setSpacing(2)
        noway_txt.addWidget(StrongBodyLabel("noway 服务", noway_card))
        self.lblNowayStatus = BodyLabel("⚪ 检测中...", noway_card)
        noway_txt.addWidget(self.lblNowayStatus)
        noway_lay.addWidget(self.icoNoway)
        noway_lay.addLayout(noway_txt, 1)

        self.chkAutoStartNoway = ModernCheckBox("随转发自动启动", noway_card)
        self.chkAutoStartNoway.setToolTip(
            "勾选后，转发守护进程启动时若 noway 未运行会先自动启动它；\n"
            "取消勾选则仅在手动点击「启动 noway」时启动。"
        )
        self.btnStartNoway = PushButton("play", "启动 noway", noway_card)
        self.btnStopNoway = PushButton("pause", "暂停 noway", noway_card)
        noway_lay.addWidget(self.chkAutoStartNoway)
        noway_lay.addWidget(self.btnStartNoway)
        noway_lay.addWidget(self.btnStopNoway)
        root.addWidget(noway_card)

        # Action bar card
        action_card = CardWidget(self)
        act_lay = QHBoxLayout(action_card)
        act_lay.setContentsMargins(14, 12, 14, 12)
        act_lay.setSpacing(8)

        # 转发守护进程常驻运行（控制中心启动即自动拉起），不再提供「启动转发」按钮；
        # 运行中只保留「停止 / 重启」操作。
        self.btnStop = PrimaryPushButton("pause", "停止", action_card)
        self.btnRestart = PushButton("sync", "重启", action_card)
        self.btnHideWx = PushButton("hide", "隐藏微信至离屏", action_card)
        self.btnShortcut = PushButton("pin", "生成桌面快捷方式", action_card)

        act_lay.addWidget(self.btnStop)
        act_lay.addWidget(self.btnRestart)
        act_lay.addWidget(self.btnHideWx)
        act_lay.addStretch(1)
        act_lay.addWidget(self.btnShortcut)
        root.addWidget(action_card)

        # Log stream card
        log_card = CardWidget(self)
        log_lay = QVBoxLayout(log_card)
        log_lay.setContentsMargins(16, 14, 16, 14)
        log_lay.setSpacing(10)

        log_top = QHBoxLayout()
        log_top.setSpacing(10)
        log_title_box = QVBoxLayout()
        log_title_box.setSpacing(2)
        log_title_box.addWidget(StrongBodyLabel("实时运行日志", log_card))
        log_title_box.addWidget(
            CaptionLabel("实时记录未读红点捕获、好友消息与转发详情（可勾选查看 noway 日志）", log_card)
        )
        log_top.addLayout(log_title_box)
        log_top.addStretch(1)

        self.chkNowayLog = ModernCheckBox("查看 noway 日志", log_card)
        self.chkNowayLog.setToolTip(
            "勾选后下方切换为 noway 服务实时日志（logs/local_stdout.txt，自动去 ANSI 颜色）；\n"
            "取消勾选回到微信转发机器人日志。"
        )
        self.chkAutoScroll = ModernCheckBox("自动滚动", log_card)
        self.chkAutoScroll.setChecked(True)
        self.btnOpenLog = PushButton("document", "打开日志文件", log_card)
        self.btnClearLog = PushButton("delete", "清空日志", log_card)

        log_top.addWidget(self.chkNowayLog)
        log_top.addWidget(self.chkAutoScroll)
        log_top.addWidget(self.btnOpenLog)
        log_top.addWidget(self.btnClearLog)
        log_lay.addLayout(log_top)

        self.txtLog = PlainTextEdit(log_card)
        self.txtLog.setObjectName("logViewer")
        self.txtLog.setReadOnly(True)
        self.txtLog.setMaximumBlockCount(3000)
        self.txtLog.setFont(build_ui_font(12, mono=True))
        log_lay.addWidget(self.txtLog, 1)
        root.addWidget(log_card, 1)


class WhitelistPage(QWidget):
    """Whitelist and blacklist firewall management page."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("whitelistPage")

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 18, 24, 20)
        root.setSpacing(14)

        header = QVBoxLayout()
        header.setSpacing(3)
        header.addWidget(SubtitleLabel("白名单与防扰防火墙", self))
        header.addWidget(
            CaptionLabel(
                "严格控制允许自动处理消息的联系人，物理级隔离群聊、公众号与服务号",
                self,
            )
        )
        root.addLayout(header)

        # Top mode toggle card
        mode_card = CardWidget(self)
        mode_lay = QVBoxLayout(mode_card)
        mode_lay.setContentsMargins(18, 14, 18, 14)
        mode_lay.setSpacing(6)

        self.swWlMode = ToggleSwitch(mode_card)
        self.swWlMode.setOffText("已关闭白名单模式（将转发所有单人好友消息，仅建议测试时使用）")
        self.swWlMode.setOnText("已开启白名单模式（仅转发下方白名单内的指定好友）")
        mode_lay.addWidget(self.swWlMode)

        warn_lbl = CaptionLabel(
            "⚠️ 安全提示：关闭白名单模式后将自动转发所有单人好友消息（群聊识别为启发式无法 100% 拦截），日常使用强烈建议保持开启。",
            mode_card,
        )
        warn_lbl.setTextColor("#c43e1c", "#ff9966")
        warn_lbl.setWordWrap(True)
        mode_lay.addWidget(warn_lbl)
        root.addWidget(mode_card)

        # Dual column lists
        cols = QHBoxLayout()
        cols.setSpacing(14)

        # Left: Whitelist
        wl_card = CardWidget(self)
        wl_lay = QVBoxLayout(wl_card)
        wl_lay.setContentsMargins(18, 15, 18, 16)
        wl_lay.setSpacing(10)
        wl_lay.addWidget(StrongBodyLabel("🟢 允许自动转发的好友白名单", wl_card))

        self.listWl = ListWidget(wl_card)
        wl_lay.addWidget(self.listWl, 1)

        wl_ctrl = QHBoxLayout()
        wl_ctrl.setSpacing(8)
        self.entAddWl = LineEdit(wl_card)
        self.entAddWl.setPlaceholderText("输入好友备注名，回车添加...")
        self.entAddWl.setClearButtonEnabled(True)
        self.btnAddWl = PrimaryPushButton("add", "添加", wl_card)
        self.btnDelWl = PushButton("delete", "删除", wl_card)
        wl_ctrl.addWidget(self.entAddWl, 1)
        wl_ctrl.addWidget(self.btnAddWl)
        wl_ctrl.addWidget(self.btnDelWl)
        wl_lay.addLayout(wl_ctrl)

        # Right: Blacklist
        bl_card = CardWidget(self)
        bl_lay = QVBoxLayout(bl_card)
        bl_lay.setContentsMargins(18, 15, 18, 16)
        bl_lay.setSpacing(10)
        bl_lay.addWidget(
            StrongBodyLabel("🚫 严格屏蔽黑名单（群聊 / 服务号 / 指定联系人）", bl_card)
        )

        self.listBl = ListWidget(bl_card)
        bl_lay.addWidget(self.listBl, 1)

        bl_ctrl = QHBoxLayout()
        bl_ctrl.setSpacing(8)
        self.entAddBl = LineEdit(bl_card)
        self.entAddBl.setPlaceholderText("输入屏蔽名称或前缀，回车添加...")
        self.entAddBl.setClearButtonEnabled(True)
        self.btnAddBl = PushButton("add", "添加", bl_card)
        self.btnDelBl = PushButton("delete", "删除", bl_card)
        bl_ctrl.addWidget(self.entAddBl, 1)
        bl_ctrl.addWidget(self.btnAddBl)
        bl_ctrl.addWidget(self.btnDelBl)
        bl_lay.addLayout(bl_ctrl)

        cols.addWidget(wl_card, 1)
        cols.addWidget(bl_card, 1)
        root.addLayout(cols, 1)


SANDBOX_TEST_TARGET = "帅帅帅帅帅啊"


class SandboxPage(ScrollArea):
    """Offline sandbox: simulate webhook forwarding and a simulated send."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("sandboxPage")

        container = QWidget(self)
        container.setObjectName("scrollContent")
        self.setWidget(container)

        root = QVBoxLayout(container)
        root.setContentsMargins(24, 18, 24, 24)
        root.setSpacing(14)

        header = QVBoxLayout()
        header.setSpacing(3)
        header.addWidget(SubtitleLabel("测试沙盒", container))
        sb_sub = CaptionLabel(
            f"直接测试：把消息转发到 webhook，以及真实给【{SANDBOX_TEST_TARGET}】发送微信消息/照片（测试用户已固定）",
            container,
        )
        sb_sub.setWordWrap(True)
        header.addWidget(sb_sub)
        root.addLayout(header)

        # ---- Card 1: webhook forwarding simulation ----
        hook_card = CardWidget(container)
        hook_lay = QVBoxLayout(hook_card)
        hook_lay.setContentsMargins(18, 14, 18, 16)
        hook_lay.setSpacing(10)
        hook_lay.addWidget(StrongBodyLabel("🔗 Webhook 转发测试", hook_card))

        hook_row = QHBoxLayout()
        hook_row.setSpacing(8)
        hook_row.addWidget(BodyLabel("发送者:", hook_card))
        self.entHookSender = LineEdit(hook_card)
        self.entHookSender.setText(SANDBOX_TEST_TARGET)
        self.entHookSender.setReadOnly(True)
        self.entHookSender.setFixedWidth(120)
        hook_row.addWidget(self.entHookSender)
        hook_row.addWidget(BodyLabel("消息:", hook_card))
        self.entHookText = LineEdit(hook_card)
        self.entHookText.setText("你好呀，在吗")
        self.entHookText.setMinimumWidth(160)
        hook_row.addWidget(self.entHookText, 1)
        hook_row.addWidget(BodyLabel("图片数:", hook_card))
        self.entHookImages = LineEdit(hook_card)
        self.entHookImages.setText("0")
        self.entHookImages.setFixedWidth(48)
        hook_row.addWidget(self.entHookImages)
        self.btnRunHook = PrimaryPushButton("send", "发送", hook_card)
        hook_row.addWidget(self.btnRunHook)
        hook_lay.addLayout(hook_row)

        self.txtHookOut = PlainTextEdit(hook_card)
        self.txtHookOut.setReadOnly(True)
        self.txtHookOut.setMinimumHeight(140)
        self.txtHookOut.setPlaceholderText(
            "结果：发送的 JSON、签名与 HTTP 响应会显示在这里..."
        )
        hook_lay.addWidget(self.txtHookOut)
        root.addWidget(hook_card)

        # ---- Card 2: simulated send to a specified user ----
        send_card = CardWidget(container)
        send_lay = QVBoxLayout(send_card)
        send_lay.setContentsMargins(18, 14, 18, 16)
        send_lay.setSpacing(10)
        send_lay.addWidget(StrongBodyLabel("💬 给指定用户发消息", send_card))

        send_row = QHBoxLayout()
        send_row.setSpacing(8)
        send_row.addWidget(BodyLabel("用户:", send_card))
        self.entSendTarget = LineEdit(send_card)
        self.entSendTarget.setText(SANDBOX_TEST_TARGET)
        self.entSendTarget.setReadOnly(True)
        self.entSendTarget.setFixedWidth(120)
        send_row.addWidget(self.entSendTarget)
        send_row.addWidget(BodyLabel("消息:", send_card))
        self.entSendMsg = LineEdit(send_card)
        self.entSendMsg.setText("晚上一起吃个饭不？")
        self.entSendMsg.setMinimumWidth(160)
        send_row.addWidget(self.entSendMsg, 1)
        self.btnRunSend = PrimaryPushButton("play", "发送", send_card)
        send_row.addWidget(self.btnRunSend)
        send_lay.addLayout(send_row)

        image_row = QHBoxLayout()
        image_row.setSpacing(8)
        image_row.addWidget(BodyLabel("照片:", send_card))
        self.entImagePath = LineEdit(send_card)
        self.entImagePath.setPlaceholderText("选择要发送给该好友的本地图片...")
        self.entImagePath.setClearButtonEnabled(True)
        image_row.addWidget(self.entImagePath, 1)
        self.btnPickImage = PushButton("folder", "选择", send_card)
        image_row.addWidget(self.btnPickImage)
        self.btnRunImage = PrimaryPushButton("photo", "发送照片", send_card)
        image_row.addWidget(self.btnRunImage)
        send_lay.addLayout(image_row)

        self.txtSendOut = PlainTextEdit(send_card)
        self.txtSendOut.setReadOnly(True)
        self.txtSendOut.setMinimumHeight(160)
        self.txtSendOut.setPlaceholderText(
            "结果：发送过程与校验结果会显示在这里..."
        )
        send_lay.addWidget(self.txtSendOut)
        root.addWidget(send_card, 1)

class NowayPage(QWidget):
    """noway 网页的嵌入式视图（QtWebEngine）。

    默认加载 noway 的规则中心页面 `rule_editor.html`（GET /rule-editor）；
    也用于「聊天审查」页：加载 rule-canvas-ui 构建的单文件页面（GET /chat-review），
    通过 `?tab=chatreview` 直达聊天审查页签。两种页面都通过 `?api=` 把 API 根指向
    本地 noway 服务（默认 http://127.0.0.1:6656/api/rule-editor）。

    旧页面里的 AUTH_TOKEN / CHAT_TOKEN 是前端硬编码的，本地启动环境
    （start_all.ps1 / 控制中心的 NOWAY_ENV）用的是 test-* 令牌，两者不同；
    这里在文档创建时注入一段脚本，把 Authorization 改写成当前环境的值
    （rule-editor 接口用 AUTH_TOKEN，/api/enc-key 注册用 CHAT_TOKEN）。
    新版 rule-canvas-ui 还会把令牌放进信封内层，故额外用 `?token=&chat_token=`
    URL 覆盖（api.ts 原生支持）；url_tokens=True 时自动拼上。
    """

    def __init__(
        self,
        noway_dir: str,
        noway_port: int,
        tokens: dict | None = None,
        parent: QWidget | None = None,
        *,
        page_path: str = "/rule-editor",
        page_title: str = "noway 后台管理",
        page_description: str | None = None,
        default_tab: str = "",
        url_tokens: bool = False,
        show_url: bool = True,
    ):
        super().__init__(parent)
        self._noway_dir = noway_dir
        self._noway_port = int(noway_port)
        self._tokens = dict(tokens or {})
        self._page_path = page_path or "/rule-editor"
        self._page_title = page_title
        self._default_tab = default_tab
        self._url_tokens = bool(url_tokens)
        self._show_url = bool(show_url)
        self.setObjectName("chatReviewPage" if default_tab == "chatreview" else "nowayPage")
        self.web = None

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 18, 24, 20)
        root.setSpacing(14)

        header = QVBoxLayout()
        header.setSpacing(3)
        header.addWidget(SubtitleLabel(self._page_title, self))
        if page_description is None:
            page_description = (
                "直接嵌入 noway 规则中心页面（rule_editor.html）：规则链、消息池、服务配置；"
                "聊天审查请用左侧「聊天审查」页。"
                f"数据走本地 noway 服务 http://127.0.0.1:{self._noway_port}/api/rule-editor。"
            )
        cap = CaptionLabel(page_description, self)
        cap.setWordWrap(True)
        header.addWidget(cap)
        root.addLayout(header)

        toolbar = CardWidget(self)
        tb = QHBoxLayout(toolbar)
        tb.setContentsMargins(14, 10, 14, 10)
        tb.setSpacing(8)
        # 地址可编辑：默认是 noway 服务提供的完整页面；也可以填前端 dev server
        # （rule-canvas-ui 的 http://127.0.0.1:5173）做前端开发调试。
        self.entUrl = LineEdit(toolbar)
        self.entUrl.setText(self._page_url().toString())
        self.entUrl.setClearButtonEnabled(True)
        self.btnOpen = PushButton("play", "打开", toolbar)
        self.btnReload = PushButton("sync", "刷新", toolbar)
        self.btnOpenBrowser = PushButton("document", "在浏览器打开", toolbar)
        if self._show_url:
            tb.addWidget(self.entUrl, 1)
            tb.addWidget(self.btnOpen)
        else:
            # 聊天审查页不展示带令牌的完整地址栏，仅保留刷新 / 浏览器打开
            self.entUrl.setParent(None)
            self.btnOpen.hide()
            tb.addStretch(1)
        tb.addWidget(self.btnReload)
        tb.addWidget(self.btnOpenBrowser)
        root.addWidget(toolbar)


        try:
            from PySide6.QtWebEngineCore import QWebEngineScript, QWebEngineSettings
            from PySide6.QtWebEngineWidgets import QWebEngineView
        except Exception as e:  # 未安装 QtWebEngine：给可读提示并保留「浏览器打开」
            root.addWidget(
                BodyLabel(
                    f"无法内嵌网页（QtWebEngine 不可用：{e}），可点「在浏览器打开」。",
                    self,
                )
            )
            self.btnOpen.clicked.connect(self._open_in_browser)
            self.btnReload.clicked.connect(self._open_in_browser)
            self.btnOpenBrowser.clicked.connect(self._open_in_browser)
            return

        self.web = QWebEngineView(self)
        self.web.setMinimumHeight(420)
        st = self.web.settings()
        st.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, True)
        st.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, True)
        self.web.page().scripts().insert(self._token_script(QWebEngineScript))
        self.web.setUrl(self._page_url())
        root.addWidget(self.web, 1)

        self.btnOpen.clicked.connect(self._open_entered)
        self.btnReload.clicked.connect(self.web.reload)
        self.btnOpenBrowser.clicked.connect(self._open_in_browser)

    def _page_url(self):
        from PySide6.QtCore import QUrl, QUrlQuery

        # 页面由 noway 服务自身提供（GET /rule-editor 或 /chat-review），与 API 同源：
        # 没有 CORS 问题，localStorage 也稳定。?api= 指向本地 API 根。
        u = QUrl(f"http://127.0.0.1:{self._noway_port}{self._page_path}")
        q = QUrlQuery()
        q.addQueryItem("api", f"http://127.0.0.1:{self._noway_port}/api/rule-editor")
        if self._default_tab:
            q.addQueryItem("tab", self._default_tab)
        if self._url_tokens:
            auth = str(self._tokens.get("AUTH_TOKEN", "")).strip()
            chat = str(self._tokens.get("CHAT_TOKEN", "")).strip()
            if auth:
                q.addQueryItem("token", auth)
            if chat:
                q.addQueryItem("chat_token", chat)
        u.setQuery(q)
        return u

    def _open_entered(self):
        """打开地址栏里的 URL（可指向 noway 服务页面或前端 dev server）。"""
        from PySide6.QtCore import QUrl

        u = QUrl(self.entUrl.text().strip())
        if u.isValid() and not u.isEmpty() and self.web is not None:
            self.web.setUrl(u)

    def _open_in_browser(self):
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices

        QDesktopServices.openUrl(QUrl(self.entUrl.text().strip()) if self.entUrl.text().strip() else self._page_url())

    def _token_script(self, script_cls):
        auth = str(self._tokens.get("AUTH_TOKEN", ""))
        chat = str(self._tokens.get("CHAT_TOKEN", ""))
        code = (
            "(function(){"
            f"var AUTH = {json.dumps(auth)}, CHAT = {json.dumps(chat)};"
            "var pick = function(u){ return String(u || '').indexOf('/api/enc-key') >= 0 ? CHAT : AUTH; };"
            "if (window.fetch) {"
            "  var of = window.fetch;"
            "  window.fetch = function(input, init) {"
            "    try {"
            "      init = init || {};"
            "      var url = (typeof input === 'string') ? input : ((input && input.url) || '');"
            "      var h = new Headers(init.headers || (input && input.headers) || {});"
            "      h.set('Authorization', 'Bearer ' + pick(url));"
            "      init.headers = h;"
            "    } catch (e) {}"
            "    return of.call(this, input, init);"
            "  };"
            "}"
            "try {"
            "  var xo = XMLHttpRequest.prototype.open, xs = XMLHttpRequest.prototype.setRequestHeader;"
            "  XMLHttpRequest.prototype.open = function(m, u) { this.__dshUrl = u; return xo.apply(this, arguments); };"
            "  XMLHttpRequest.prototype.setRequestHeader = function(k, v) {"
            "    if (String(k).toLowerCase() === 'authorization') { v = 'Bearer ' + pick(this.__dshUrl); }"
            "    return xs.call(this, k, v);"
            "  };"
            "} catch (e) {}"
            "})();"
        )
        s = script_cls()
        s.setName("noway-local-token")
        s.setInjectionPoint(script_cls.InjectionPoint.DocumentCreation)
        s.setWorldId(script_cls.ScriptWorldId.MainWorld)
        s.setRunsOnSubFrames(False)
        s.setSourceCode(code)
        return s

    def reload_web(self):
        """noway 服务启动/停止后由主窗口调用：重新加载内嵌页面。"""
        if self.web is not None:
            self.web.reload()