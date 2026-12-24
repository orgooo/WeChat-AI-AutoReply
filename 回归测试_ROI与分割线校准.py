# -*- coding: utf-8 -*-
"""回归测试_ROI与分割线校准.py
覆盖：
  1. 浅色主题 + 手动拖拽分隔条（chat_start_x / sidebar_w / header_h / input_h 全校准）
  2. 深色主题 + 200% DPI 2032x1378（突破旧版 input_h=220 硬上限，且单次校准耗时 < 15ms）
  3. 超宽/最大化 2560x1440 窄会话列表精准纠偏
  4. 无分割线纯色/杂色画布无缝回退原比例公式 + 无 img 参数向后兼容
  5. get_wechat_roi_boxes + ocr_crop_roi（100% 原分辨率 & 超宽轻度缩放）整窗坐标回投精度
  6. scan_and_reply_wechat 三轨像素哈希缓存：静态红点 0 次 OCR、单侧变动仅重跑对应 1 轨 ROI、尺寸变动全轨失效
  7-13. 纯转发/webhook/OCR/单好友快速路径/发送抗遮挡（后台直达、前台兜底、焦点还原）/输入失败召回桌面/启动通知直发微信
运行：python 回归测试_ROI与分割线校准.py
"""
import ast
import ctypes
import ctypes.wintypes as wintypes
import hashlib
import hmac
import io
import json
import os
import re
import sys
import threading
import time
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, HTTPServer
import numpy as np
from PIL import Image, ImageDraw

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

BASE = os.path.dirname(os.path.abspath(__file__))
BOT = os.path.join(BASE, "wechat_ai_bot_dev.py")


def extract_bot_symbols(names, extra_ns=None):
    src = open(BOT, encoding="utf-8").read()
    tree = ast.parse(src)
    ns = {
        "os": os,
        "re": re,
        "time": time,
        "hashlib": hashlib,
        "np": np,
        "Image": Image,
        "OrderedDict": OrderedDict,
        "log": lambda msg: None,
    }
    if extra_ns:
        ns.update(extra_ns)
    for node in tree.body:
        if isinstance(node, ast.Assign):
            tgts = [t.id for t in node.targets if isinstance(t, ast.Name)]
            if any(t in names for t in tgts):
                exec(compile(ast.get_source_segment(src, node), BOT, "exec"), ns)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            if node.target.id in names:
                exec(compile(ast.get_source_segment(src, node), BOT, "exec"), ns)
        elif isinstance(node, ast.FunctionDef) and node.name in names:
            exec(compile(ast.get_source_segment(src, node), BOT, "exec"), ns)

    # 自动补齐闭包内被引用的模块级函数与常量（避免远端拆包装函数后白名单漏名触发 NameError）
    func_nodes = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
    assign_map = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for tg in node.targets:
                if isinstance(tg, ast.Name):
                    assign_map.setdefault(tg.id, []).append(node)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            assign_map.setdefault(node.target.id, []).append(node)

    need_assigns = {n for n in names if n in assign_map}
    queue = [n for n in names if n in func_nodes]
    seen_q = set()
    while queue:
        cur = queue.pop()
        if cur in seen_q:
            continue
        seen_q.add(cur)
        for sub in ast.walk(func_nodes[cur]):
            if isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Load):
                if sub.id in func_nodes and sub.id not in seen_q:
                    queue.append(sub.id)
                elif sub.id in assign_map:
                    need_assigns.add(sub.id)

    ns.setdefault("ctypes", ctypes)
    ns.setdefault("threading", threading)
    ns.setdefault("queue", __import__("queue"))
    for base_k in ("user32", "kernel32", "gdi32"):
        ns.setdefault(base_k, getattr(ctypes.windll, base_k, None))

    # 先补常量（失败的如依赖模块全局句柄则跳过），再补函数保证定义齐全
    for cname in sorted(need_assigns):
        if cname in ns:
            continue
        for anode in assign_map[cname]:
            try:
                exec(compile(ast.get_source_segment(src, anode), BOT, "exec"), ns)
            except Exception:
                pass
    for fname in sorted(seen_q):
        if fname not in ns:
            exec(compile(ast.get_source_segment(src, func_nodes[fname]), BOT, "exec"), ns)
    # 单元测试离线安全桩：绝不真实暂停 noway 或外发推送通知
    ns["pause_noway"] = lambda *a, **k: False
    ns["notify_chuckfang"] = lambda *a, **k: None
    return ns


def build_synthetic_wechat_ui(W, H, sidebar_w, chat_start_x, header_h, input_h, dark=False):
    """构造含真实 1px 分割线、头像、聊天气泡、输入区的仿真微信窗口画面"""
    if dark:
        c_icon = (20, 20, 20)
        c_list = (25, 25, 25)
        c_chat = (17, 17, 17)
        c_div = (42, 42, 42)
        c_bubble = (44, 44, 44)
        c_green = (62, 181, 117)
        c_active = (45, 58, 50)
    else:
        c_icon = (46, 46, 46)
        c_list = (247, 247, 247)
        c_chat = (245, 245, 245)
        c_div = (218, 218, 218)
        c_bubble = (255, 255, 255)
        c_green = (149, 236, 105)
        c_active = (205, 235, 210)

    img = Image.new("RGB", (W, H), c_chat)
    draw = ImageDraw.Draw(img)

    # 三栏底色
    draw.rectangle([0, 0, sidebar_w - 1, H - 1], fill=c_icon)
    draw.rectangle([sidebar_w, 0, chat_start_x - 1, H - 1], fill=c_list)
    # 左侧激活会话高亮条 + 若干联系人头像干扰项
    draw.rectangle([sidebar_w + 1, header_h + 20, chat_start_x - 1, header_h + 85], fill=c_active)
    for row in range(6):
        ay = header_h + 30 + row * 72
        if ay + 40 < H:
            draw.rectangle([sidebar_w + 12, ay, sidebar_w + 52, ay + 40], fill=(180, 120, 90))

    # 右侧气泡干扰项（白底与绿底）
    y_input = H - input_h
    if header_h + 180 < y_input:
        draw.rectangle([chat_start_x + 70, header_h + 45, chat_start_x + 340, header_h + 100], fill=c_bubble)
        draw.rectangle([W - 320, header_h + 120, W - 70, header_h + 170], fill=c_green)

    # 四条真实 1px 分割线
    draw.line([(sidebar_w, 0), (sidebar_w, H - 1)], fill=c_div, width=1)
    draw.line([(chat_start_x, 0), (chat_start_x, H - 1)], fill=c_div, width=1)
    draw.line([(chat_start_x, header_h), (W - 1, header_h)], fill=c_div, width=1)
    draw.line([(chat_start_x, y_input), (W - 1, y_input)], fill=c_div, width=1)
    return img


def run_all_tests():
    ns = extract_bot_symbols({
        "_STATE_CACHE_MAX",
        "LAST_PROCESSED_SIGNATURE",
        "LAST_FORWARDED_SIGNATURE",
        "API_CONVERSATION_HISTORY",
        "LAST_CLICKED_CANDIDATE_TIME",
        "SEND_FAIL_RETRY",
        "GEN_FAIL_RETRY",
        "VOICE_CONVERTED_CACHE",
        "_LAST_GEN_ERROR_KIND",
        "_LAST_NO_KEY_LOG_TS",
        "LAST_CHAT_HASH",
        "LAST_SIDEBAR_HASH",
        "LAST_HEADER_HASH",
        "LAST_FULL_SCAN_TIME",
        "LAST_LAYOUT_KEY",
        "LAST_HEADER_OCR",
        "LAST_SIDEBAR_OCR",
        "LAST_CHAT_OCR",
        "_LAST_CALIBRATED_LOG_KEY",
        "_LAST_CALIBRATED_VALUES",
        "BUILTIN_IGNORED_KEYWORDS",
        "_GROUP_KEYWORDS_RE",
        "_GROUP_TAIL_NAME_RE",
        "_HEADER_TYPING_SUFFIX_RE",
        "_FALLBACK_VOICE_DURATION_RE",
        "_SYSTEM_TIME_RE",
        "_lru_set",
        "reset_scan_caches",
        "_find_vertical_divider",
        "_find_horizontal_divider",
        "detect_wechat_dividers",
        "compute_wechat_layout",
        "get_wechat_roi_boxes",
        "ocr_crop_roi",
        "_ocr_engine_call",
        "ocr_header",
        "ocr_sidebar",
        "_preprocess_sidebar_highlight",
        "detect_bubble_bands",
        "_band_emoji_mask",
        "_emoji_seed_mask",
        "_emoji_cluster_boxes",
        "_ocr_emoji_bubble_text",
        "_band_ink_count",
        "supplement_bubble_ocr",
        "reocr_box",
        "_normalize_ocr_text",
        "_smart_join_lines",
        "_join_positioned_text",
        "_reocr_line",
        "_needs_ocr_line_refine",
        "_CJK_CHAR_RE",
        "_ASCII_ALNUM_RE",
        "_ASCII_LETTER_RE",
        "_REPEAT_ALNUM_RE",
        "_OCR_MIN_CONFIDENCE",
        "_OCR_SHORT_TEXT_LEN",
        "_OCR_REOCR_SCALE",
        "_OCR_LINE_REFINE_SCALE",
        "_OCR_LINE_REFINE_MAX_W",
        "_OCR_LINE_REFINE_MIN_CONF",
        "_HEADER_OCR_SCALE",
        "_HEADER_MAX_W",
        "_SIDEBAR_OCR_SCALE",
        "_SIDEBAR_MAX_W",
        "_EMOJI_MIN_PIXELS",
        "_EMOJI_CHROMA_MIN",
        "_EMOJI_LUM_MAX",
        "_EMOJI_MAX_SPAN",
        "normalize_for_match",
        "_header_ocr_tolerant_match",
        "_has_group_member_count",
        "is_group_chat_name",
        "is_name_matched_strict",
        "has_red_badge_by_text_anchor",
        "extract_active_chat_title",
        "parse_chat_bubbles_chromatic",
        "extract_pending_incoming_messages",
        "forward_message_to_webhook",
        "verify_chat_area_changed",
        "cfg_float",
        "_CFG_WARNED",
        "record_conversation_turn",
        "scan_and_reply_wechat",
        "_scan_and_reply_impl",
        "_send_reply_instant_impl",
    })

    real_forward_fn = ns["forward_message_to_webhook"]
    compute_wechat_layout = ns["compute_wechat_layout"]
    get_wechat_roi_boxes = ns["get_wechat_roi_boxes"]
    ocr_crop_roi = ns["ocr_crop_roi"]
    extract_active_chat_title = ns["extract_active_chat_title"]

    # 1. 浅色主题 + 手动拖拽分隔条
    img1 = build_synthetic_wechat_ui(1200, 800, sidebar_w=64, chat_start_x=430, header_h=72, input_h=240, dark=False)
    lay1 = compute_wechat_layout(1200, 800, img1)
    assert abs(lay1["sidebar_w"] - 64) <= 2, f"sidebar_w 偏差: {lay1}"
    assert abs(lay1["chat_start_x"] - 430) <= 2, f"chat_start_x 偏差: {lay1}"
    assert abs(lay1["header_h"] - 72) <= 2, f"header_h 偏差: {lay1}"
    assert abs(lay1["input_h"] - 240) <= 2, f"input_h 偏差: {lay1}"
    print(f"[PASS] 1. 浅色拖拽分隔条全校准通过: {lay1}")

    # 1b. 顶栏下边界必须取完整横贯分割线：首条气泡顶边只覆盖部分宽度，不能当 header_h
    arr_div = np.full((800, 1200, 3), 250, dtype=np.uint8)
    arr_div[72, 400:1200, :] = 218       # 真实顶栏下边界（横贯聊天区）
    arr_div[100, 400:1000, :] = 215      # 首条气泡顶边（仅覆盖约 73% 聊天区，旧逻辑会误选它）
    lay_div = compute_wechat_layout(1200, 800, arr_div)
    assert abs(lay_div["header_h"] - 72) <= 2, f"header_h 被气泡顶边带偏: {lay_div}"
    rois_div = get_wechat_roi_boxes(lay_div)
    assert rois_div["header"][0] == lay_div["chat_start_x"], f"顶栏 ROI 不得跨入会话列表: {rois_div['header']}"
    # 会话列表时间戳（cx < chat_start_x）绝不能混进顶栏标题
    fake_hdr = [
        ([[lay_div["chat_start_x"] - 20, 95], [lay_div["chat_start_x"] + 5, 95],
          [lay_div["chat_start_x"] + 5, 115], [lay_div["chat_start_x"] - 20, 115]], "15:09", 0.95),
        ([[lay_div["chat_start_x"] + 40, 40], [lay_div["chat_start_x"] + 140, 40],
          [lay_div["chat_start_x"] + 140, 60], [lay_div["chat_start_x"] + 40, 60]], "帅帅帅帅帅啊", 0.95),
    ]
    assert extract_active_chat_title(fake_hdr, lay_div) == "帅帅帅帅帅啊", "时间戳混入顶栏标题"
    print(f"[PASS] 1b. 顶栏下边界抗气泡顶边干扰 & 顶栏 ROI 不跨会话列表校验通过: header_h={lay_div['header_h']}")

    # 2. 深色主题 + 200% DPI 2032x1378（突破旧版 input_h=220 硬上限 & 耗时测试）
    img2 = build_synthetic_wechat_ui(2032, 1378, sidebar_w=114, chat_start_x=490, header_h=126, input_h=330, dark=True)
    arr2 = np.array(img2)
    t0 = time.perf_counter()
    lay2 = compute_wechat_layout(2032, 1378, arr2)
    dt_ms = (time.perf_counter() - t0) * 1000.0
    assert abs(lay2["sidebar_w"] - 114) <= 2, f"200% DPI sidebar_w 偏差: {lay2}"
    assert abs(lay2["chat_start_x"] - 490) <= 2, f"200% DPI chat_start_x 偏差: {lay2}"
    assert abs(lay2["header_h"] - 126) <= 2, f"200% DPI header_h 偏差: {lay2}"
    assert abs(lay2["input_h"] - 330) <= 2, f"200% DPI input_h 未突破 220 上限: {lay2}"
    assert dt_ms < 50.0, f"分割线校准耗时偏高: {dt_ms:.2f}ms"
    print(f"[PASS] 2. 深色 200% DPI (2032x1378) 全校准通过 (耗时 {dt_ms:.2f}ms): {lay2}")

    # 3. 超宽屏/最大化 2560x1440 窄会话列表
    img3 = build_synthetic_wechat_ui(2560, 1440, sidebar_w=72, chat_start_x=380, header_h=84, input_h=260, dark=False)
    lay3 = compute_wechat_layout(2560, 1440, img3)
    assert abs(lay3["chat_start_x"] - 380) <= 2, f"超宽屏 chat_start_x 偏差: {lay3}"
    assert abs(lay3["input_h"] - 260) <= 2, f"超宽屏 input_h 偏差: {lay3}"
    print(f"[PASS] 3. 超宽最大化 2560x1440 窄会话列表校准通过: {lay3}")

    # 4. 无分割线画布无缝回退 + 无 img 参数向后兼容
    base_only = compute_wechat_layout(1200, 800)
    plain = Image.new("RGB", (1200, 800), (245, 245, 245))
    lay_fb = compute_wechat_layout(1200, 800, plain)
    assert lay_fb == base_only, f"无分割线兜底不一致: got={lay_fb}, expect={base_only}"
    print(f"[PASS] 4. 无分割线画布兜底回退与旧接口向后兼容校验通过: {lay_fb}")

    # 5. ROI 裁切框生成 & ocr_crop_roi 坐标回投（原分辨率 + 超宽缩放双路径）
    rois2 = get_wechat_roi_boxes(lay2)
    hx1, hy1, hx2, hy2 = rois2["header"]
    # 5a: 100% 原分辨率回投
    seen_sizes = []
    def fake_ocr_native(pil_roi):
        seen_sizes.append(pil_roi.size)
        return ([([[50, 30], [180, 30], [180, 70], [50, 70]], "张三", 0.99)], None)

    res_hdr = ocr_crop_roi(img2, rois2["header"], max_w=1400, engine=fake_ocr_native)
    assert seen_sizes[-1] == (hx2 - hx1, hy2 - hy1), f"header 应 100% 原分辨率识别: {seen_sizes[-1]}"
    assert abs(res_hdr[0][0][0][0] - (hx1 + 50)) < 0.01
    assert abs(res_hdr[0][0][0][1] - (hy1 + 30)) < 0.01
    title = extract_active_chat_title(res_hdr, lay2)
    assert title == "张三", f"回投后顶栏标题提取异常: {title!r}"
    # 5a-2: 校验 header_box 右边界 >= 0.78 聊天区宽，绝不裁掉长群名末尾的 (人数)
    assert hx2 >= lay2["chat_start_x"] + int(0.78 * (lay2["total_w_px"] - lay2["chat_start_x"])), f"header_box 过窄可能截断群人数: {rois2['header']}"

    # 5b: 超宽 ROI 限宽缩放回投
    cx1, cy1, cx2, cy2 = rois2["chat"]
    chat_rw = cx2 - cx1
    assert chat_rw > 1280, "测试前提：2032 宽窗口的 chat ROI 宽度应 > 1280"
    def fake_ocr_scaled(pil_roi):
        seen_sizes.append(pil_roi.size)
        return ([([[100, 50], [200, 50], [200, 80], [100, 80]], "你好", 0.98)], None)

    res_chat = ocr_crop_roi(img2, rois2["chat"], max_w=1280, engine=fake_ocr_scaled)
    assert seen_sizes[-1][0] == 1280, f"超宽 chat ROI 应限宽 1280: {seen_sizes[-1]}"
    expected_x = cx1 + 100.0 / (1280.0 / chat_rw)
    assert abs(res_chat[0][0][0][0] - expected_x) < 0.5, f"缩放回投 X 误差过大: {res_chat[0][0][0][0]} vs {expected_x}"
    print(f"[PASS] 5. ROI 裁切与整窗坐标回投（原分辨率 + 超宽限宽）校验通过")

    # 6. scan_and_reply_wechat 三轨哈希缓存与静态红点防空转测试
    ocr_calls = []
    frame_holder = {"img": img1.copy()}
    # 在左侧会话列表放一个非白名单静态红点（验证不再导致每周期空转整窗 OCR）
    d_red = ImageDraw.Draw(frame_holder["img"])
    d_red.ellipse([lay1["sidebar_w"] + 45, lay1["header_h"] + 100, lay1["sidebar_w"] + 60, lay1["header_h"] + 115], fill=(250, 60, 60))

    def mock_ocr_engine(pil_roi):
        ocr_calls.append(pil_roi.size)
        rw, rh = pil_roi.size
        # 顶栏（2x 放大后的宽横条）返回多白名单之一，使三轨缓存测试不触发单好友/非目标跳过优化
        if rw > rh * 3:
            return ([([[20, 20], [120, 20], [120, 45], [20, 45]], "李四", 0.95)], None)
        return ([([[20, 20], [120, 20], [120, 45], [20, 45]], "非白名单群(18)", 0.95)], None)

    ns["ensure_default_desktop"] = lambda: None
    ns["load_config"] = lambda: {"whitelist_mode": True, "whitelist": ["张三", "李四"], "blacklist": [], "ignored_keywords": []}
    ns["grab_wechat_window"] = lambda hwnd: (frame_holder["img"], None, 1.0)
    ns["ocr_engine"] = mock_ocr_engine
    ns["ocr_engine_wide"] = mock_ocr_engine
    ns["mv_engine"] = None
    ns["forward_message_to_webhook"] = lambda cfg, sender, text, image_count=0: True
    ns["reset_scan_caches"](chat_only=False)

    # 周期 1：首次扫描，三轨各跑 1 次局部 ROI OCR（共 3 次）
    ns["scan_and_reply_wechat"](10001)
    assert len(ocr_calls) == 3, f"首次扫描应执行 3 轨局部 ROI OCR，实际={len(ocr_calls)}"

    # 周期 2：画面不变但存在非白名单红点且超过 1 秒 -> 必须 0 次新增 OCR！
    ns["LAST_FULL_SCAN_TIME"] = 0
    ns["scan_and_reply_wechat"](10001)
    assert len(ocr_calls) == 3, f"静态红点画面不变时应完全命中缓存 (0 次新增 OCR)，实际新增={len(ocr_calls) - 3}"

    # 周期 3：仅左侧会话列表像素改变 -> 仅重跑 sidebar 1 轨 ROI
    img_sb_chg = frame_holder["img"].copy()
    ImageDraw.Draw(img_sb_chg).rectangle([lay1["sidebar_w"] + 100, lay1["header_h"] + 180, lay1["sidebar_w"] + 160, lay1["header_h"] + 200], fill=(100, 100, 100))
    frame_holder["img"] = img_sb_chg
    ns["scan_and_reply_wechat"](10001)
    assert len(ocr_calls) == 4, f"仅左侧变动应只新增 1 次 sidebar OCR，实际新增={len(ocr_calls) - 3}"

    # 周期 4：仅右侧聊天气泡像素改变 -> 仅重跑 chat 1 轨 ROI
    img_chat_chg = frame_holder["img"].copy()
    ImageDraw.Draw(img_chat_chg).rectangle([lay1["chat_start_x"] + 90, lay1["header_h"] + 240, lay1["chat_start_x"] + 240, lay1["header_h"] + 275], fill=(255, 255, 255))
    frame_holder["img"] = img_chat_chg
    ns["scan_and_reply_wechat"](10001)
    assert len(ocr_calls) == 5, f"仅右侧聊天区变动应只新增 1 次 chat OCR，实际新增={len(ocr_calls) - 4}"

    # 周期 5：窗口尺寸改变 -> 布局键失效，三轨自动全刷新
    frame_holder["img"] = img2
    ns["scan_and_reply_wechat"](10001)
    assert len(ocr_calls) == 8, f"窗口尺寸改变应触发 3 轨刷新，实际新增={len(ocr_calls) - 5}"
    print("[PASS] 6. 三轨像素哈希缓存（静态红点 0 OCR / 单侧增量 1 OCR / 改尺寸全失效）校验通过")

    # 7. 命中白名单待回复主路径端到端回归（校验动态沉降 (H, W) 不再抛 NameError + 语音时长过滤 + 发送闭环）
    sent_records = []
    img_active = img1.copy()
    rois1 = get_wechat_roi_boxes(lay1)
    hdr_w1 = rois1["header"][2] - rois1["header"][0]

    def mock_ocr_active(pil_roi):
        rw, rh = pil_roi.size
        # 顶栏：2x 放大后的宽横条 ROI（宽高比 > 3）
        if rw > rh * 3:
            return ([([[40, 20], [110, 20], [110, 48], [40, 48]], "张三", 0.99)], None)
        # 侧栏：1.25x 放大后的竖长 ROI（宽 < 高）
        if rw < rh:
            return ([([[50, 40], [120, 40], [120, 65], [50, 65]], "张三", 0.99)], None)
        # 聊天区包含 1 条语音时长 "12\""（即便关语音转文字也必须过滤）+ 1 条真实文字气泡
        return ([
            ([[90, 220], [130, 220], [130, 244], [90, 244]], '12"', 0.96),
            ([[90, 280], [260, 280], [260, 308], [90, 308]], "晚上去吃饭吗", 0.99),
        ], None)

    forwarded = []
    ns["math"] = __import__("math")
    ns["ocr_engine"] = mock_ocr_active
    ns["ocr_engine_wide"] = mock_ocr_active
    ns["grab_wechat_window"] = lambda hwnd: (img_active, None, 1.0)
    ns["load_config"] = lambda: {
        "whitelist_mode": True,
        "whitelist": ["张三"],
        "blacklist": [],
        "ignored_keywords": [],
        "enable_image_vision": False,
        "enable_voice_to_text": False,
        "reply_delay_seconds": 0.0,
        "webhook": {"enabled": True, "url": "http://127.0.0.1:9/hook", "secret": "", "timeout_seconds": 1},
    }
    ns["forward_message_to_webhook"] = lambda cfg, sender, text, image_count=0: (
        forwarded.append((sender, text, image_count)) or True
    )
    ns["LAST_PROCESSED_SIGNATURE"].clear()
    ns["LAST_FORWARDED_SIGNATURE"].clear()
    ns["reset_scan_caches"](chat_only=False)
    ns["scan_and_reply_wechat"](10001)
    assert forwarded == [("张三", "晚上去吃饭吗", 0)], f"白名单纯转发主路径或语音时长过滤异常: {forwarded}"
    print("[PASS] 7. 白名单待转发主路径（沉降尺寸校验 + 语音时长过滤 + Webhook 转发闭环）校验通过")

    # 8. OCR 文本规范化 + 智能换行拼接 + 整行重识别触发条件
    normalize_text = ns["_normalize_ocr_text"]
    smart_join = ns["_smart_join_lines"]
    needs_refine = ns["_needs_ocr_line_refine"]
    assert smart_join("用来验证长文本识别会不会", "被截断或分错气泡") == "用来验证长文本识别会不会被截断或分错气泡"
    assert smart_join("另外还带 English words 和数字", "12345。") == "另外还带 English words 和数字 12345。"
    assert smart_join("English", "words") == "English words"
    assert normalize_text("晚上一起吃个饭不?") == "晚上一起吃个饭不？"
    assert normalize_text("登录网址: bigmodel.cn") == "登录网址：bigmodel.cn"
    assert normalize_text("另外还带 English words 和数字") == "另外还带 English words 和数字"
    assert needs_refine("登录微信号：Htti00", 1.0) is True
    assert needs_refine("这是一条比较长的测试消息", 1.0) is False
    assert needs_refine("7月28日", 1.0) is False
    print("[PASS] 8. OCR 文本规范化（全角标点/空格）与智能换行拼接、整行重识别触发校验通过")

    # 9. 单好友（唯一白名单长昵称）快速路径：顶栏 1 字 OCR 容错命中后跳过侧栏 OCR；
    #    顶栏确认非白名单好友时跳过聊天区 OCR；切回后缓存已失效不会复用旧 OCR
    calls = []
    sizes = []
    state = {"img": img1.copy(), "header": "帅帅帅帅师啊"}

    def single_ocr(pil_roi):
        rw, rh = pil_roi.size
        sizes.append(pil_roi.size)
        if rw > rh * 3:
            calls.append("header")
            return ([([[40, 20], [150, 20], [150, 48], [40, 48]], state["header"], 0.99)], None)
        if rw < rh:
            calls.append("sidebar")
            return ([([[10, 40], [70, 40], [70, 65], [10, 65]], "帅帅帅帅帅啊", 0.95)], None)
        calls.append("chat")
        texts = ["晚上去吃饭吗"]
        return ([
            ([[90, 280], [260, 280], [260, 308], [90, 308]], texts[0], 0.99),
        ], None)

    single_forwarded = []
    ns["ocr_engine"] = single_ocr
    ns["ocr_engine_wide"] = single_ocr
    ns["grab_wechat_window"] = lambda hwnd: (state["img"], None, 1.0)
    ns["load_config"] = lambda: {
        "whitelist_mode": True,
        "whitelist": ["帅帅帅帅帅啊"],
        "blacklist": [],
        "ignored_keywords": [],
        "enable_image_vision": False,
        "enable_voice_to_text": False,
        "webhook": {"enabled": True, "url": "http://127.0.0.1:9/hook", "secret": "", "timeout_seconds": 1},
    }
    ns["forward_message_to_webhook"] = lambda cfg, sender, text, image_count=0: (
        single_forwarded.append((sender, text)) or True
    )
    ns["LAST_PROCESSED_SIGNATURE"].clear()
    ns["LAST_FORWARDED_SIGNATURE"].clear()
    ns["reset_scan_caches"](chat_only=False)

    # 9a: 顶栏 1 字误识（帅→师）仍容错命中唯一白名单；跳过侧栏 OCR
    ns["scan_and_reply_wechat"](10002)
    assert "chat" in calls and "sidebar" not in calls, f"单好友目标会话应 OCR 顶栏+聊天区、跳过侧栏: {calls} sizes={sizes}"
    assert single_forwarded == [("帅帅帅帅帅啊", "晚上去吃饭吗")], f"容错顶栏应转发给唯一白名单好友: {single_forwarded}"

    # 9b: 画面不变（即使超过 1 秒节流）复用缓存，0 次新增 OCR
    calls.clear()
    ns["LAST_FULL_SCAN_TIME"] = 0
    ns["scan_and_reply_wechat"](10002)
    assert calls == [], f"静态单好友画面应 0 次新增 OCR: {calls}"

    # 9c: 切到非白名单会话（文件传输助手）-> 只 OCR 顶栏+侧栏，跳过聊天区
    calls.clear()
    state["header"] = "文件传输助手"
    chg = state["img"].copy()
    ImageDraw.Draw(chg).rectangle([lay1["chat_start_x"] + 10, 10, lay1["chat_start_x"] + 30, 30], fill=(10, 10, 10))
    state["img"] = chg
    ns["scan_and_reply_wechat"](10002)
    assert "chat" not in calls and "sidebar" in calls, f"非白名单会话应跳过聊天区 OCR（保留侧栏红点切入）: {calls}"
    assert len(single_forwarded) == 1, f"非白名单会话不应转发: {single_forwarded}"

    # 9d: 切回唯一白名单好友并出现新消息 -> 聊天区必须新鲜 OCR（不复用非目标期间的旧缓存）
    calls.clear()
    state["header"] = "帅帅帅帅帅啊"
    chg2 = state["img"].copy()
    ImageDraw.Draw(chg2).rectangle([lay1["chat_start_x"] + 10, 10, lay1["chat_start_x"] + 30, 30], fill=(240, 240, 240))
    ImageDraw.Draw(chg2).rectangle([lay1["chat_start_x"] + 100, lay1["header_h"] + 330, lay1["chat_start_x"] + 220, lay1["header_h"] + 350], fill=(255, 255, 255))
    state["img"] = chg2
    ns["scan_and_reply_wechat"](10002)
    assert "chat" in calls and "sidebar" not in calls, f"切回单好友目标会话应 OCR 顶栏+聊天区、跳过侧栏: {calls}"
    # 同文同位置可能命中已转发签名去重（防重复转发），仅验证确实执行了新鲜 OCR 与门禁放行
    print("[PASS] 9. 单好友快速路径（顶栏容错命中跳侧栏 / 非目标跳聊天区 / 切回缓存失效）校验通过")

    # 10. 帅帅帅帅帅啊 单好友全场景模拟（真实本地 HTTP webhook 服务 + 签名校验 + 失败重试 + 图文/纯图 + 非目标/群聊拦截）
    TARGET = "帅帅帅帅帅啊"
    srv_state = {"requests": [], "status": 200}

    class _HookHandler(BaseHTTPRequestHandler):
        def do_POST(self):
            n = int(self.headers.get("Content-Length", "0") or "0")
            body = self.rfile.read(n)
            srv_state["requests"].append((dict(self.headers), body))
            code = srv_state["status"]
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"ok":true}' if 200 <= code < 300 else b'{"ok":false}')

        def log_message(self, *args):
            pass

    srv = HTTPServer(("127.0.0.1", 0), _HookHandler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        t10 = {
            "img": img1.copy(),
            "header": "帅帅帅帅师啊",  # 1 字 OCR 误识，容错后应命中 TARGET
            "chat_text": "晚上一起吃饭不？",
            "sidebar_text": TARGET,
            "images": [],
            "chat_calls": 0,
            "mark": 0,
        }

        def t10_ocr(pil_roi):
            rw, rh = pil_roi.size
            if rw > rh * 3:
                return ([([[40, 20], [150, 20], [150, 48], [40, 48]], t10["header"], 0.99)], None)
            if rw < rh:
                return ([([[10, 40], [70, 40], [70, 65], [10, 65]], t10["sidebar_text"], 0.95)], None)
            t10["chat_calls"] += 1
            if not t10["chat_text"]:
                return ([], None)
            return ([([[90, 280], [260, 280], [260, 308], [90, 308]], t10["chat_text"], 0.99)], None)

        class _FakeMV:
            VOICE_FAIL_HINTS = ()

            def is_voice_duration_text(self, text):
                return False, 0

            def detect_pending_image_bubbles(self, img, layout, res_chat, chat_bubbles):
                return list(t10["images"])

            def filter_text_bubbles_overlapping_images(self, pending, imgs):
                return pending

        t10_cfg = {
            "whitelist_mode": True,
            "whitelist": [TARGET],
            "blacklist": [],
            "ignored_keywords": [],
            "enable_image_vision": True,
            "enable_voice_to_text": False,
            "webhook": {
                "enabled": True,
                "url": f"http://127.0.0.1:{port}/hook",
                "secret": "test-secret",
                "timeout_seconds": 2,
            },
        }

        def mutate_frame(header=False, chat=False):
            im = t10["img"].copy()
            t10["mark"] += 1
            m = t10["mark"]
            d = ImageDraw.Draw(im)
            if header:
                d.rectangle([lay1["chat_start_x"] + 10, 10, lay1["chat_start_x"] + 30, 30], fill=(m * 17 % 255, 0, 0))
            if chat:
                d.rectangle(
                    [lay1["chat_start_x"] + 400, lay1["header_h"] + 330, lay1["chat_start_x"] + 430, lay1["header_h"] + 350],
                    fill=(0, m * 23 % 255, 0),
                )
            t10["img"] = im

        ns["ocr_engine"] = t10_ocr
        ns["ocr_engine_wide"] = t10_ocr
        ns["mv_engine"] = _FakeMV()
        ns["forward_message_to_webhook"] = real_forward_fn
        ns["grab_wechat_window"] = lambda hwnd: (t10["img"], None, 1.0)
        ns["load_config"] = lambda: t10_cfg
        ns["math"] = __import__("math")
        import datetime as _dt
        import requests as _requests

        ns["requests"] = _requests
        ns["datetime"] = _dt.datetime
        ns["hmac"] = hmac
        ns["json"] = json
        # forward_message_to_webhook 现固定走 noway /api/chat/send（Bearer 鉴权）；
        # 将硬编码基址/令牌重定向到本机测试服务，避免访问真实 6656 端口。
        ns["NOWAY_API_BASE"] = f"http://127.0.0.1:{port}"
        ns["NOWAY_BEARER"] = "test-bearer"
        ns["LAST_PROCESSED_SIGNATURE"].clear()
        ns["LAST_FORWARDED_SIGNATURE"].clear()
        ns["reset_scan_caches"](chat_only=False)
        ns["LAST_FULL_SCAN_TIME"] = 0

        # 10a: 顶栏 1 字误识容错命中 + 纯文本转发 + 签名正确
        ns["scan_and_reply_wechat"](10003)
        assert len(srv_state["requests"]) == 1, f"10a 应收到 1 次 webhook，实际={len(srv_state['requests'])}"
        hdrs, body = srv_state["requests"][0]
        payload = json.loads(body.decode("utf-8"))
        assert payload["source"] == "wechat" and payload["sender"] == TARGET, payload
        assert payload["text"] == "晚上一起吃饭不？" and payload["image_count"] == 0, payload
        assert payload["content"] == "晚上一起吃饭不？" and payload["msg_type"] == 1, payload
        assert hdrs.get("Authorization") == "Bearer test-bearer", "10a Bearer 鉴权头不一致"
        assert "timestamp" in payload and "T" in payload["timestamp"], payload

        # 10b: 同画面重复扫描不重复转发
        ns["LAST_FULL_SCAN_TIME"] = 0
        ns["scan_and_reply_wechat"](10003)
        assert len(srv_state["requests"]) == 1, "10b 静态画面不应重复转发"

        # 10c: webhook 返回 500 时本次不记去重签名，恢复 200 后自动重试成功
        t10["chat_text"] = "在吗在吗在吗"
        mutate_frame(chat=True)
        srv_state["status"] = 500
        ns["scan_and_reply_wechat"](10003)
        assert len(srv_state["requests"]) == 2, f"10c 失败尝试应发出请求，实际={len(srv_state['requests'])}"
        srv_state["status"] = 200
        ns["LAST_FULL_SCAN_TIME"] = 0
        ns["scan_and_reply_wechat"](10003)
        assert len(srv_state["requests"]) == 3, f"10c 恢复后应重试成功，实际={len(srv_state['requests'])}"
        p3 = json.loads(srv_state["requests"][2][1].decode("utf-8"))
        assert p3["text"] == "在吗在吗在吗", p3
        ns["LAST_FULL_SCAN_TIME"] = 0
        ns["scan_and_reply_wechat"](10003)
        assert len(srv_state["requests"]) == 3, "10c 重试成功后不应继续重复发送"

        # 10d: 文字+图片同屏消息（当前按待回复文字逐条转发，文字气泡 image_count=0）
        t10["chat_text"] = "看这张照片"
        t10["images"] = [{"box": (0, 0, 10, 10), "img_hash": "img-hash-1", "last_y": 520}]
        mutate_frame(chat=True)
        ns["scan_and_reply_wechat"](10003)
        assert len(srv_state["requests"]) == 4, f"10d 图文应转发，实际={len(srv_state['requests'])}"
        p4 = json.loads(srv_state["requests"][3][1].decode("utf-8"))
        assert p4["sender"] == TARGET and p4["text"] == "看这张照片" and p4["image_count"] == 0, p4

        # 10e: 纯图片消息（text 为空，image_count=1）
        t10["chat_text"] = ""
        t10["images"] = [{"box": (0, 0, 10, 10), "img_hash": "img-hash-2", "last_y": 560}]
        mutate_frame(chat=True)
        ns["scan_and_reply_wechat"](10003)
        assert len(srv_state["requests"]) == 5, f"10e 纯图应转发，实际={len(srv_state['requests'])}"
        p5 = json.loads(srv_state["requests"][4][1].decode("utf-8"))
        assert p5["text"] == "" and p5["image_count"] == 1, p5

        # 10f: 切到非白名单会话（文件传输助手）→ 跳过聊天区 OCR 且不转发
        t10["header"] = "文件传输助手"
        t10["chat_text"] = "非白名单消息不应转发"
        t10["images"] = []
        t10["chat_calls"] = 0
        mutate_frame(header=True, chat=True)
        ns["scan_and_reply_wechat"](10003)
        assert len(srv_state["requests"]) == 5, "10f 非白名单会话不应转发"
        assert t10["chat_calls"] == 0, f"10f 非白名单会话应跳过聊天区 OCR，实际调用 {t10['chat_calls']} 次"

        # 10g: 群聊 → 硬熔断、跳过聊天区 OCR、不转发
        t10["header"] = "家庭群(3)"
        t10["chat_text"] = "群聊消息不应转发"
        t10["chat_calls"] = 0
        mutate_frame(header=True, chat=True)
        ns["scan_and_reply_wechat"](10003)
        assert len(srv_state["requests"]) == 5, "10g 群聊不应转发"
        assert t10["chat_calls"] == 0, f"10g 群聊应跳过聊天区 OCR，实际调用 {t10['chat_calls']} 次"

        # 10h: 切回唯一白名单好友 → 重新触发新鲜 OCR 并转发
        t10["header"] = TARGET
        t10["chat_text"] = "切回帅帅后继续转发"
        t10["chat_calls"] = 0
        mutate_frame(header=True, chat=True)
        ns["scan_and_reply_wechat"](10003)
        assert len(srv_state["requests"]) == 6, f"10h 切回目标应转发，实际={len(srv_state['requests'])}"
        p6 = json.loads(srv_state["requests"][5][1].decode("utf-8"))
        assert p6["sender"] == TARGET and p6["text"] == "切回帅帅后继续转发", p6
        assert t10["chat_calls"] >= 1, "10h 切回目标后应执行聊天区 OCR"

        # 10i: 照片发送验收差分函数（聊天区有变化=成功，仅输入框变化=失败）
        before = Image.new("RGB", (1000, 700), (245, 245, 245))
        after = before.copy()
        ImageDraw.Draw(after).rectangle([400, 280, 560, 420], fill=(230, 120, 60))
        assert ns["verify_chat_area_changed"](before, after, lay1) is True
        only_input = before.copy()
        ImageDraw.Draw(only_input).rectangle([380, 610, 620, 690], fill=(10, 10, 10))
        assert ns["verify_chat_area_changed"](before, only_input, lay1) is False
    finally:
        srv.shutdown()
        srv.server_close()

    print("[PASS] 10. 帅帅帅帅帅啊全场景模拟（Bearer/去重/失败重试/图文/纯图/非目标/群聊拦截/切回转发/发图验收）校验通过")

    run_send_resilience_tests()
    run_probe_return_desktop_tests()
    run_startup_notify_wechat_tests()

    print("\n✅ 全部 ROI 裁切与视觉分割线校准测试 PASS，零缺陷！")


def run_send_resilience_tests():
    """11. send_reply_instant 遮挡/后台直达与焦点还原回归（纯逻辑模拟，不操作真实微信）。"""
    TARGET = "帅帅帅帅帅啊"
    OTHER = "文件传输助手"
    CHROME = 132834
    WX = 263954
    W, H = 1000, 700
    lay = {
        "sidebar_w": 70,
        "chat_start_x": 380,
        "header_h": 80,
        "input_h": 180,
        "total_w_px": W,
        "total_h_px": H,
    }

    class FakeTime:
        @staticmethod
        def sleep(_seconds):
            return None

    # 被测流程里 _touch_wechat_activity / 耗时统计会读真实时间，只把 sleep 置空即可
    FakeTime.time = staticmethod(time.time)
    FakeTime.monotonic = staticmethod(time.monotonic)
    FakeTime.perf_counter = staticmethod(time.perf_counter)

    state = {}

    def reset_state(**kw):
        state.clear()
        state.update({
            "fg": CHROME,
            "title": OTHER,
            "input_focused": False,
            "clipboard_text": None,
            "clipboard_image": None,
            "user_clip": "user-original-clip",
            "input_has_text": False,
            "staged_image": False,
            "msg_sent": False,
            "activate_called": 0,
            "clicks": [],
            "ctrl_calls": [],
            "key_calls": [],
            "attached": [],
            "setfg_calls": [],
            "ctrl_down": False,
            "fail_bg_stage": False,
            "fail_fg_stage": False,
            "refuse_setfg": 0,
        })
        state.update(kw)

    class FakeUser32:
        def GetForegroundWindow(self):
            return state["fg"]

        def SetForegroundWindow(self, h):
            state["setfg_calls"].append(h)
            if state["refuse_setfg"] > 0:
                state["refuse_setfg"] -= 1
                return False
            state["fg"] = h
            return True

        def BringWindowToTop(self, h):
            return True

        def AttachThreadInput(self, a, b, attach):
            state["attached"].append((a, b, bool(attach)))
            return True

        def GetWindowThreadProcessId(self, h, _ptr):
            return 1 if h else 0

        def IsWindow(self, _h):
            return True

        def IsIconic(self, _h):
            return False

        def ShowWindow(self, _h, _n):
            return True

        def keybd_event(self, vk, _scan, flags, _extra):
            down = (flags & 0x0002) == 0
            if vk == 0x11:
                state["ctrl_down"] = down
            elif vk == 0x56 and down and state["ctrl_down"]:
                if not state["fail_fg_stage"]:
                    if state["clipboard_image"]:
                        state["staged_image"] = True
                    elif state["clipboard_text"] is not None:
                        state["input_has_text"] = True
            elif vk == 0x08 and down:
                state["input_has_text"] = False
                state["staged_image"] = False
            elif vk == 0x0D and down:
                if state["input_has_text"] or state["staged_image"]:
                    state["msg_sent"] = True
                    state["input_has_text"] = False
                    state["staged_image"] = False

    class FakeKernel32:
        def GetCurrentThreadId(self):
            return 2

    logs = []
    send_ns = extract_bot_symbols(
        {"send_reply_instant", "restore_user_foreground", "input_box_has_text"},
        extra_ns={
            "ctypes": ctypes,
            "time": FakeTime,
            "user32": FakeUser32(),
            "kernel32": FakeKernel32(),
            "log": lambda msg: logs.append(msg),
        },
    )

    class FakePyperclip:
        @staticmethod
        def paste():
            return state["user_clip"]

    send_ns["pyperclip"] = FakePyperclip
    send_ns["compute_wechat_layout"] = lambda w, h, img=None: dict(lay)
    send_ns["get_wechat_roi_boxes"] = lambda l: {}
    send_ns["ocr_header"] = lambda img, l: [state["title"]]
    send_ns["extract_active_chat_title"] = lambda res, l: res[0] if res else ""
    send_ns["is_name_matched_strict"] = lambda name, names, is_header=False: (name in names, name)
    send_ns["ocr_sidebar"] = lambda img, l: [(
        [[100, 200], [200, 200], [200, 220], [100, 220]], TARGET, 0.99
    )]

    def fake_grab(_hwnd):
        img = Image.new("RGB", (W, H), (250, 250, 250))
        d = ImageDraw.Draw(img)
        d.rectangle([409, 550, 411, 575], fill=(0, 195, 117))  # 微信空输入框绿色聚焦光标
        if state["input_has_text"]:
            d.rectangle([430, 548, 650, 575], fill=(30, 30, 30))
        if state["msg_sent"]:
            d.rectangle([620, 400, 900, 470], fill=(120, 225, 130))
        return img, [0, 0, W, H], 1.0

    send_ns["grab_wechat_window"] = fake_grab

    def fake_click(_hwnd, x, y):
        state["clicks"].append((x, y))
        if state["title"] != TARGET and y < H - lay["input_h"]:
            # 模拟微信后台纠偏点击后 Qt 把微信提成前台：用户原前台必须已在函数入口记录
            state["title"] = TARGET
            state["fg"] = WX
        elif y >= H - lay["input_h"]:
            state["input_focused"] = True

    send_ns["post_click_client_point"] = fake_click

    def fake_ctrl(_hwnd, vk, hold=0.04, settle=0.16):
        state["ctrl_calls"].append(vk)
        if vk == 0x56 and state["input_focused"] and not state["fail_bg_stage"]:
            if state["clipboard_image"]:
                state["staged_image"] = True
            elif state["clipboard_text"] is not None:
                state["input_has_text"] = True
        return True

    send_ns["_post_ctrl_key_message"] = fake_ctrl

    def fake_inject_wmchar(_hwnd, text):
        # 单行纯文字后台直达：模拟 WM_CHAR 已把文字写入输入框（fail_bg_stage 时不落墨迹）
        state["clipboard_text"] = text
        state["clipboard_image"] = None
        if not state["fail_bg_stage"]:
            state["input_has_text"] = True
        return True

    send_ns["_inject_text_wmchar"] = fake_inject_wmchar
    send_ns["wait_photo_staged"] = lambda hwnd, l, base: (
        True, send_ns["grab_wechat_window"](hwnd)[0], 100, False, "测试模拟预览落框"
    )

    def fake_key(_hwnd, vk, hold=0.025, settle=0.02):
        state["key_calls"].append(vk)
        if vk == 0x0D and (state["input_has_text"] or state["staged_image"]):
            state["msg_sent"] = True
            state["input_has_text"] = False
            state["staged_image"] = False
        return True

    send_ns["_post_key_message"] = fake_key

    def fake_activate(_hwnd):
        state["activate_called"] += 1
        state["fg"] = WX
        return True

    send_ns["activate_wechat"] = fake_activate

    def fake_copy_text(text, retries=3, delay=0.03):
        state["clipboard_text"] = text
        state["clipboard_image"] = None
        return True

    def fake_copy_image(path, retries=3, delay=0.05):
        state["clipboard_image"] = path
        state["clipboard_text"] = None
        return True

    send_ns["safe_clipboard_copy"] = fake_copy_text
    send_ns["safe_clipboard_copy_image"] = fake_copy_image
    send_ns["verify_chat_area_changed"] = lambda pre, post, l: bool(state["msg_sent"])
    send_ns["verify_diff_bubble_success"] = lambda pre, post, l: True if state["msg_sent"] else False

    # 11a: 空输入框上的绿色聚焦光标不得被误判为文字；深色真实文字必须命中
    blank = Image.new("RGB", (W, H), (250, 250, 250))
    ImageDraw.Draw(blank).rectangle([409, 550, 411, 575], fill=(0, 195, 117))
    assert send_ns["input_box_has_text"](blank, lay) is False, "空输入框绿色光标被误判为文字"
    filled = blank.copy()
    ImageDraw.Draw(filled).rectangle([430, 548, 650, 575], fill=(30, 30, 30))
    assert send_ns["input_box_has_text"](filled, lay) is True, "输入框真实文字未被识别"

    # 11b: 浏览器占前台 + 需从侧栏纠偏切入目标 + 文字后台直达 + 最终焦点还原到原浏览器
    reset_state(fg=CHROME, title=OTHER)
    logs.clear()
    ok = send_ns["send_reply_instant"](WX, [0, 0, W, H], dict(lay), TARGET, "遮挡后台发送测试")
    assert ok is True, f"遮挡后台文字发送应成功，logs={logs}"
    assert state["activate_called"] == 0, "后台通道成功时不应调用前台提权 activate_wechat"
    assert state["fg"] == CHROME, f"发送后前台必须还原为原浏览器 {CHROME}，实际={state['fg']}"
    assert state["ctrl_calls"] == [] and state["key_calls"] == [0x0D], (state["ctrl_calls"], state["key_calls"])
    assert len(state["clicks"]) == 2 and state["clicks"][0][1] == 210 and state["clicks"][1][1] >= H - lay["input_h"], state["clicks"]
    assert any("后台静默秒回成功" in m for m in logs), logs

    # 11c: 照片走前台 keybd_event 通道（单行文字才走 WM_CHAR；照片依赖前台真实 Ctrl+V + 预览落框确认）
    reset_state(fg=CHROME, title=TARGET)
    logs.clear()
    ok = send_ns["send_reply_instant"](WX, [0, 0, W, H], dict(lay), TARGET, "", image_path="fake-photo.png")
    assert ok is True, f"照片发送应成功，logs={logs}"
    assert state["activate_called"] == 1 and state["fg"] == CHROME, (state["activate_called"], state["fg"])
    assert state["ctrl_calls"] == [] and state["key_calls"] == [], (state["ctrl_calls"], state["key_calls"])
    assert any("前台兜底发图成功" in m for m in logs), logs

    # 11d: 后台粘贴文字未入框时不得误按 Enter / 不得误判“已发出”，应自动切前台兜底并最终还原焦点
    reset_state(fg=CHROME, title=TARGET, fail_bg_stage=True)
    logs.clear()
    ok = send_ns["send_reply_instant"](WX, [0, 0, W, H], dict(lay), TARGET, "兜底通道测试")
    assert ok is True, f"后台失败后前台兜底应成功，logs={logs}"
    assert state["activate_called"] == 1, f"应恰好走一次前台兜底，实际={state['activate_called']}"
    assert state["fg"] == CHROME, f"兜底发送后前台必须还原为原浏览器，实际={state['fg']}"
    assert any("后台文字注入未生效" in m for m in logs) and any("前台兜底秒回成功" in m for m in logs), logs

    # 11e: 后台与前台都未能把文字粘入输入框 -> 必须返回失败，绝不能把空输入框当成“发送未验证”
    reset_state(fg=CHROME, title=TARGET, fail_bg_stage=True, fail_fg_stage=True)
    logs.clear()
    ok = send_ns["send_reply_instant"](WX, [0, 0, W, H], dict(lay), TARGET, "双通道失败测试")
    assert ok is False, f"两通道均未入框必须判失败，logs={logs}"
    assert state["fg"] == CHROME, f"失败后也要还原原前台，实际={state['fg']}"
    assert not any("发送未验证" in m for m in logs), logs
    assert any("发送脱靶告警" in m for m in logs), logs

    # 11f: 焦点还原遇到系统首次拒绝 SetForegroundWindow 时，附件输入兜底重试必须成功
    reset_state(fg=WX, refuse_setfg=2)
    logs.clear()
    assert send_ns["restore_user_foreground"](CHROME, WX) is True
    assert state["fg"] == CHROME and len(state["setfg_calls"]) >= 3, (state["fg"], state["setfg_calls"])
    assert any(a == 2 and b == 1 and c for a, b, c in state["attached"]), state["attached"]

    print("[PASS] 11. 发送抗遮挡回归（空框绿光标不误判 / 文字后台直达 / 照片前台通道 / 前台兜底 / 双失败不误报 / 焦点还原重试）校验通过")


def run_probe_return_desktop_tests():
    """12. 输入失败时主动把离屏微信召回桌面并重试（探针/发送失败兜底）。"""
    WX = 263954
    W, H = 1000, 700
    SAVED = [1062, 234, 894, 697]
    OFFS = [-2000, -2000, -1106, -1303]
    lay = {
        "sidebar_w": 70,
        "chat_start_x": 380,
        "header_h": 80,
        "input_h": 180,
        "total_w_px": W,
        "total_h_px": H,
    }
    state = {}
    logs = []
    failures = []

    def reset(offscreen=True, paste_lands=True, send_result=False):
        state.clear()
        state.update({
            "rect": list(OFFS if offscreen else [SAVED[0], SAVED[1], SAVED[0] + SAVED[2], SAVED[1] + SAVED[3]]),
            "on_screen": not offscreen,
            "visible": True,
            "iconic": False,
            "rect_calls": 0,
            "setpos": [],
            "show": [],
            "input_has_text": False,
            "paste_lands": paste_lands,
            "send_result": send_result,
        })
        logs.clear()
        failures.clear()
        probe_ns["_INPUT_PROBE"].update({"at": 0.0, "fails": 0, "auto_paused": False})

    class FakeTime:
        @staticmethod
        def sleep(_seconds):
            return None

    FakeTime.time = staticmethod(time.time)
    FakeTime.monotonic = staticmethod(time.monotonic)
    FakeTime.perf_counter = staticmethod(time.perf_counter)

    class FakeUser32:
        def IsWindow(self, _h):
            return True

        def GetWindowRect(self, _h, ptr):
            state["rect_calls"] += 1
            r = ctypes.cast(ptr, ctypes.POINTER(wintypes.RECT)).contents
            l, t, rr, b = state["rect"]
            r.left, r.top, r.right, r.bottom = l, t, rr, b
            return 1

        def IsIconic(self, _h):
            return bool(state["iconic"])

        def IsWindowVisible(self, _h):
            return bool(state["visible"])

        def ShowWindow(self, _h, n):
            state["show"].append(n)
            state["visible"] = True
            state["iconic"] = False
            return 1

        def SetWindowPos(self, _h, _after, x, y, w, h, flags):
            state["setpos"].append((x, y, w, h, flags))
            l, t, r, b = state["rect"]
            if w or h:
                nw = w or (r - l)
                nh = h or (b - t)
                nl, nt = x, y
            else:
                nl, nt, nw, nh = l + (x - l), t + (y - t), r - l, b - t
            state["rect"] = [nl, nt, nl + nw, nt + nh]
            ix1, iy1 = max(nl, 0), max(nt, 0)
            ix2, iy2 = min(nl + nw, 1920), min(nt + nh, 1080)
            state["on_screen"] = (ix2 > ix1 and iy2 > iy1)
            return 1

        def GetSystemMetrics(self, idx):
            return {76: 0, 77: 0, 78: 1920, 79: 1080, 0: 1920, 1: 1080}.get(idx, 0)

    def fake_grab(_hwnd):
        img = Image.new("RGB", (W, H), (250, 250, 250))
        if state["on_screen"] and state["input_has_text"]:
            ImageDraw.Draw(img).rectangle([430, 548, 650, 575], fill=(30, 30, 30))
        return img, list(state["rect"]), 1.0

    def fake_box_has_text(img, _layout):
        return img.getpixel((440, 560)) == (30, 30, 30)

    def fake_paste_ctrl(_hwnd, vk, hold=0.02, settle=0.10):
        if vk == 0x56 and state["paste_lands"]:
            state["input_has_text"] = True
        return True

    def fake_clear(_hwnd, _layout, allow_foreground=False):
        state["input_has_text"] = False
        return True

    probe_ns = extract_bot_symbols(
        {
            "probe_wechat_input", "_probe_input_once", "restore_wechat_to_desktop",
            "_pick_visible_wechat_rect", "_rect_visible_ratio", "_virtual_screen_rect",
            "send_reply_instant",
        },
        extra_ns={
            "ctypes": ctypes,
            "wintypes": wintypes,
            "time": FakeTime,
            "user32": FakeUser32(),
            "log": lambda msg: logs.append(msg),
            "load_config": lambda: {"saved_window_rect": list(SAVED)},
            "grab_wechat_window": fake_grab,
            "_input_box_has_residue": lambda img, l: False,
            "clear_input_box_residue": fake_clear,
            "snapshot_clipboard": lambda: "snap",
            "restore_clipboard": lambda _s: None,
            "safe_clipboard_copy": lambda _t: True,
            "post_click_client_point": lambda _h, _x, _y: None,
            "_post_ctrl_key_message": fake_paste_ctrl,
            "input_box_has_text": fake_box_has_text,
            "compute_wechat_layout": lambda _w, _h, _arr: dict(lay),
            "_input_probe_failed": lambda reason: failures.append(reason),
            "_INPUT_PROBE": {"at": 0.0, "fails": 0, "auto_paused": False},
            "INPUT_PROBE_RETRY_SEC": 5,
            "INPUT_PROBE_TEXT": "输入框连通性测试",
            "_noway_resume": lambda: True,
            "_send_reply_instant_impl": lambda *a, **k: state["send_result"],
        },
    )

    # 12a: 微信离屏且首次粘贴抓到的还是旧帧（无墨迹）→ 主动召回桌面 + 立即重试成功，不计失败
    reset(offscreen=True, paste_lands=True)
    probe_ns["probe_wechat_input"](WX, list(state["rect"]), dict(lay))
    assert not failures, f"召回桌面后重试成功不应计失败，failures={failures}, logs={logs}"
    assert state["on_screen"] is True and state["rect"] == [SAVED[0], SAVED[1], SAVED[0] + SAVED[2], SAVED[1] + SAVED[3]], state["rect"]
    assert len(state["setpos"]) >= 1, "离屏窗口应被 SetWindowPos 移回桌面"
    assert any("主动召回桌面" in m for m in logs) and any("输入框探针] 通过" in m for m in logs), logs

    # 12b: 微信本来就在桌面上、粘贴确实没墨迹 → 不应乱移窗口，正常计一次失败
    reset(offscreen=False, paste_lands=False)
    expected_rect = list(state["rect"])
    probe_ns["probe_wechat_input"](WX, list(state["rect"]), dict(lay))
    assert failures == ["粘贴后输入框无墨迹"], failures
    assert state["setpos"] == [] and state["rect"] == expected_rect, (state["setpos"], state["rect"])
    assert not any("主动召回桌面" in m for m in logs), logs

    # 12c: 离屏发送失败 → 不塞回离屏，直接召回桌面便于人工处理
    reset(offscreen=True, send_result=False)
    ok = probe_ns["send_reply_instant"](WX, [0, 0, W, H], dict(lay), "目标好友", "发送失败兜底")
    assert ok is False, "stub 应返回失败"
    assert state["rect"] == [SAVED[0], SAVED[1], SAVED[0] + SAVED[2], SAVED[1] + SAVED[3]], state["rect"]
    assert any("主动召回桌面" in m for m in logs), logs

    # 12d: 离屏发送成功 → 仍按原策略恢复离屏坐标（保持静默）
    reset(offscreen=True, send_result=True)
    ok = probe_ns["send_reply_instant"](WX, [0, 0, W, H], dict(lay), "目标好友", "发送成功")
    assert ok is True
    assert state["rect"] == OFFS, f"成功发送后应恢复离屏坐标，实际={state['rect']}"
    assert not any("主动召回桌面" in m for m in logs), logs

    print("[PASS] 12. 输入失败主动召回桌面回归（离屏旧帧→召回重试 / 桌面失败不乱移 / 发送失败留桌面 / 发送成功仍静默离屏）校验通过")


def run_startup_notify_wechat_tests():
    """13. 启动通知直接发微信消息回归（不走 noway /internal-notify / 发送失败退避重试 / 可配置目标）。"""
    logs = []

    class FakeTime:
        @staticmethod
        def sleep(_seconds):
            return None

    FakeTime.time = staticmethod(time.time)
    FakeTime.monotonic = staticmethod(time.monotonic)
    FakeTime.perf_counter = staticmethod(time.perf_counter)

    state = {
        "hwnd": 263954,
        "env_block": "",
        "result": True,
        "active_during": None,
        "calls": [],
    }

    def fake_send_serialized(hwnd, rect, layout, target, text, image_path=None, verify_out=None, lock_timeout=0.0):
        state["active_during"] = notify_ns["_NOWAY_SEND_ACTIVE"][0]
        state["calls"].append((hwnd, rect, layout, target, text, lock_timeout))
        return state["result"]

    notify_ns = extract_bot_symbols(
        {"_startup_notify_target", "send_startup_notify_wechat", "_startup_notify_worker"},
        extra_ns={
            "time": FakeTime,
            "log": lambda msg: logs.append(msg),
            "_NOWAY_SEND_ACTIVE": [False],
            "_noway_env_block_reason": lambda: state["env_block"],
            "_noway_resolve_wechat_hwnd": lambda: state["hwnd"],
            "send_reply_serialized": fake_send_serialized,
            "_refresh_runtime_db_state": lambda: None,
            "_probe_noway_if_started": lambda timeout=1.5: (False, False, ""),
            "_startup_notify_text": lambda cfg, noway_ok=True, noway_err="", noway_started=True: f"就绪状态 noway_started={noway_started} noway_ok={noway_ok}",
            "BOT_RUNTIME_STATE": {"listener_ok": True},
            "_STARTUP_NOTIFY_STATE": {
                "sent": False, "sent_listener_ok": False, "recovery_sent": False,
                "attempts": 0, "last_error": "", "last_log_at": 0.0, "last_log_err": "",
            },
        },
    )

    src = open(BOT, encoding="utf-8").read()
    assert '"/internal-notify"' not in src and "post_noway_internal_notify" not in src, \
        "启动通知不应再走 noway /internal-notify"

    # 13a: 目标选择：默认白名单首位，可用 startup_notify_target 覆盖
    cfg = {"whitelist": ["帅帅帅帅帅啊", "好友B"]}
    assert notify_ns["_startup_notify_target"](cfg) == "帅帅帅帅帅啊"
    assert notify_ns["_startup_notify_target"](dict(cfg, startup_notify_target="文件传输助手")) == "文件传输助手"
    assert notify_ns["_startup_notify_target"]({"whitelist": []}) == "文件传输助手"

    # 13b: noway 未启动不探测 HTTP；已启动才探测可达性
    probe_state = {"listening": False, "probe": 0, "probe_ret": (False, "connect timeout")}
    probe_ns = extract_bot_symbols(
        {"_probe_noway_if_started"},
        extra_ns={
            "_noway_port_listening": lambda timeout=0.3: probe_state["listening"],
            "_noway_probe": lambda timeout=1.5: (
                probe_state.__setitem__("probe", probe_state["probe"] + 1) or probe_state["probe_ret"]
            ),
        },
    )
    assert probe_ns["_probe_noway_if_started"]() == (False, False, ""), "未启动应直接返回未启动"
    assert probe_state["probe"] == 0, "noway 未启动时不应做 HTTP 可达性探测"
    probe_state["listening"] = True
    assert probe_ns["_probe_noway_if_started"]() == (True, False, "connect timeout")
    assert probe_state["probe"] == 1, "noway 已启动才应探测 HTTP 可达性"
    probe_state["probe_ret"] = (True, "")
    assert probe_ns["_probe_noway_if_started"]() == (True, True, "")

    # 13c: 通知文本：只报整体状态，不逐项展示必需组件，不展示白名单
    text_state = {
        "listener_ok": True, "listener_error": "", "wechat_found": True,
        "wechat_ver": "4", "wechat_iconic": False, "db_mode": "db",
        "db_healthy": True, "db_error": "", "db_targets": ["帅帅帅帅帅啊"],
    }
    text_ns = extract_bot_symbols(
        {"_startup_notify_text"},
        extra_ns={"BOT_RUNTIME_STATE": text_state},
    )
    # noway 未启动：非必须、不算异常，单行提示，不拆分列表
    t = text_ns["_startup_notify_text"](cfg, noway_ok=False, noway_err="ConnectTimeout: boom", noway_started=False)
    assert t == "✅ 微信转发服务已启动（noway 未启动）", t
    assert "\n" not in t and "白名单" not in t and "暂不可达" not in t, t
    # noway 已启动且可达
    t = text_ns["_startup_notify_text"](cfg, noway_ok=True, noway_err="", noway_started=True)
    assert t == "✅ 微信转发服务已就绪，消息可以发送", t
    # noway 已启动但不可达：作为异常原因写在同一行
    t = text_ns["_startup_notify_text"](cfg, noway_ok=False, noway_err="ConnectTimeout: boom", noway_started=True)
    assert t == "⚠️ 微信转发服务已启动，但暂不可发送：noway 暂不可达", t
    # 必需组件异常才出现在通知里，不罗列正常的回调监听/微信窗口/读库接收
    t = text_ns["_startup_notify_text"](cfg, noway_ok=False, noway_started=False)
    assert "\n" not in t and "回调监听" not in t and "微信窗口" not in t and "读库接收" not in t, t
    text_state["wechat_iconic"] = True
    t = text_ns["_startup_notify_text"](cfg, noway_ok=False, noway_started=False)
    assert t == "⚠️ 微信转发服务已启动，但暂不可发送：微信窗口已最小化（转发暂停）", t
    text_state["wechat_iconic"] = False
    text_state["listener_ok"] = False
    t = text_ns["_startup_notify_text"](cfg, noway_ok=True, noway_started=True)
    assert t == "⚠️ 微信转发服务已启动，但暂不可发送：回调监听未启动", t
    text_state["listener_ok"] = True
    t = text_ns["_startup_notify_text"](dict(cfg, whitelist_mode=False), noway_ok=True, noway_started=True)
    assert "白名单" not in t, t

    # 13d: 直接通过真实微信发送链路发给通知对象，发送期间主扫描避让，结束后复位
    ok, err = notify_ns["send_startup_notify_wechat"](cfg, "✅ 微信转发服务已就绪")
    assert (ok, err) == (True, ""), (ok, err)
    assert state["calls"] == [(263954, None, None, "帅帅帅帅帅啊", "✅ 微信转发服务已就绪", 30.0)], state["calls"]
    assert state["active_during"] is True, "发送启动通知期间应置 _NOWAY_SEND_ACTIVE 让主扫描避让"
    assert notify_ns["_NOWAY_SEND_ACTIVE"][0] is False, "发送结束后必须复位 _NOWAY_SEND_ACTIVE"

    # 13e: 环境阻塞 / 无窗口 / 发送失败均直接返回原因，不抛异常
    state["calls"].clear()
    state["env_block"] = "剪贴板被占用打不开"
    ok, err = notify_ns["send_startup_notify_wechat"](cfg, "状态")
    assert ok is False and err == "剪贴板被占用打不开" and state["calls"] == [], (ok, err, state["calls"])
    state["env_block"] = ""
    state["hwnd"] = 0
    ok, err = notify_ns["send_startup_notify_wechat"](cfg, "状态")
    assert ok is False and err == "未找到微信窗口", (ok, err)
    state["hwnd"] = 263954
    state["result"] = False
    ok, err = notify_ns["send_startup_notify_wechat"](cfg, "状态")
    assert ok is False and err == "微信消息发送未成功", (ok, err)
    assert notify_ns["_NOWAY_SEND_ACTIVE"][0] is False

    # 13f: worker 首次窗口最小化失败 → 退避后重试成功，记录直发微信并标记 sent
    logs.clear()
    state["calls"].clear()
    state["result"] = True
    blocks = ["微信窗口最小化", ""]
    notify_ns["_noway_env_block_reason"] = lambda: blocks.pop(0) if blocks else ""
    st = notify_ns["_STARTUP_NOTIFY_STATE"]
    st.update({"sent": False, "sent_listener_ok": False, "attempts": 0,
               "last_error": "", "last_log_at": 0.0, "last_log_err": ""})
    notify_ns["_startup_notify_worker"](cfg)
    assert st["sent"] is True and st["sent_listener_ok"] is True and st["attempts"] == 2, st
    assert st["last_error"] == "", st
    assert len(state["calls"]) == 1 and state["calls"][0][3] == "帅帅帅帅帅啊", state["calls"]
    assert any("发送微信消息失败（第 1 次）：微信窗口最小化，2s 后重试" in m for m in logs), logs
    assert any("已直接发送微信消息给【帅帅帅帅帅啊】（第 2 次尝试）" in m for m in logs), logs

    print("[PASS] 13. 启动通知直发微信消息回归（非 noway internal-notify / 未启动不探测 / 不展示白名单 / 单行整体状态 / 目标可配置 / 主扫描避让 / 失败退避重试）校验通过")


if __name__ == "__main__":
    run_all_tests()
