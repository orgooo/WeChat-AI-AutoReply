"""PaddleOCR-VL-1.8 本地推理 worker（仅在 127.0.0.1 监听回环 API，不开 WebUI、不开浏览器、不启动网站）。

架构：bot -> 本 worker (127.0.0.1:18099) -> llama-server OpenAI API (127.0.0.1:8118, GGUF, Vulkan/CPU)。
使用 llama-server 原生 chat template（ERNIE4.5-VL 模板）+ --special 保留 <|LOC_xxx|> 特殊坐标 token，
由本 worker 直接解析 0-1000 归一坐标映射回原图尺寸，跳过 PaddleX 额外的 2x 放大（实测更准更快）。
仅依赖 PIL / requests：
  .venv_paddleocr/Scripts/python.exe paddle_vl_ocr_worker.py --port 18099 --ngl 99 --device Vulkan1

接口：
  GET  /health -> {"ok": true, "ready": bool, "model": "PaddleOCR-VL-1.8", "error": ...}
  POST /ocr?mode=spotting -> body 为 PNG 图片字节
    返回 {"items": [[[[x,y],...4点], 文本, 置信度], ...], "elapsed": 秒, "engine": "PaddleOCR-VL-1.8"}
"""
import argparse
import atexit
import base64
import hashlib
import io
import json
import os
import re
import signal
import subprocess
import threading
import time
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# 回环 IPC 强制直连：必须在任何网络库初始化前清掉环境代理
for _pk in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY", "all_proxy"):
    os.environ.pop(_pk, None)
os.environ["NO_PROXY"] = "127.0.0.1,localhost"
os.environ["no_proxy"] = "127.0.0.1,localhost"

from PIL import Image
import requests

_BASE_DIR = os.path.dirname(os.path.abspath(__file__))
_READY = False
_LOAD_ERR = ""
_PREDICT_LOCK = threading.Lock()
_MAX_NEW_TOKENS = 768
# 完全相同像素的 ROI 重复识别直接命中缓存（贪心解码确定性输出，零精度损失）
_RESULT_CACHE_MAX = 64
_RESULT_CACHE = OrderedDict()
_RESULT_CACHE_LOCK = threading.Lock()

_LLAMA_PORT = 8118
_LLAMA_BIN = os.path.join(_BASE_DIR, "llama_cpp_bin", "llama-server.exe")
_MODEL_FILE = os.path.join(_BASE_DIR, "gguf_models", "PaddleOCR-VL-1.8-GGUF.gguf")
_MMPROJ_FILE = os.path.join(_BASE_DIR, "gguf_models", "PaddleOCR-VL-1.8-GGUF-mmproj.gguf")
_NGL = 99
_DEVICE = "Vulkan1"
_CTX_SIZE = 8192
_THREADS = 6
_LLAMA_PROC = None
_LOCAL_HTTP = requests.Session()
_LOCAL_HTTP.trust_env = False

_ANNOT_TEXT_RE = re.compile(r"<\|TEXT_START\|>(.*?)<\|TEXT_END\|>", re.S)
_LOC_BLOCK_RE = re.compile(r"<\|LOC_BEGIN\|>(.*?)<\|LOC_END\|>", re.S)
_LOC_ITEM_RE = re.compile(r"<\|LOC_(\d+)\|>")


def _llama_healthy():
    try:
        r = _LOCAL_HTTP.get(f"http://127.0.0.1:{_LLAMA_PORT}/health", timeout=1.5)
        return r.status_code == 200
    except Exception:
        return False


def _cleanup_llama():
    global _LLAMA_PROC
    p = _LLAMA_PROC
    _LLAMA_PROC = None
    if p is not None and p.poll() is None:
        try:
            p.terminate()
            try:
                p.wait(timeout=5)
            except Exception:
                p.kill()
        except Exception:
            pass


atexit.register(_cleanup_llama)


def _on_signal(signum, frame):
    _cleanup_llama()
    os._exit(0)


signal.signal(signal.SIGINT, _on_signal)
signal.signal(signal.SIGTERM, _on_signal)


def ensure_llama_server():
    """确保 llama-server 已在 127.0.0.1 回环端口就绪（--no-webui 纯 API，--special 输出坐标 token）。"""
    global _LLAMA_PROC
    if _llama_healthy():
        print(f"[PaddleOCR-VL-1.8] 复用已运行的 llama-server :{_LLAMA_PORT}", flush=True)
        return True
    for label, p in (("llama-server", _LLAMA_BIN), ("GGUF 模型", _MODEL_FILE), ("mmproj", _MMPROJ_FILE)):
        if not os.path.isfile(p):
            raise FileNotFoundError(f"未找到 {label}: {p}")

    cmd = [
        _LLAMA_BIN,
        "--model", _MODEL_FILE,
        "--mmproj", _MMPROJ_FILE,
        "--alias", "PaddleOCR-VL-1.8-0.9B",
        "--host", "127.0.0.1",
        "--port", str(_LLAMA_PORT),
        "--ctx-size", str(_CTX_SIZE),
        "--parallel", "1",
        "--no-webui",
        "--reasoning", "off",
        "--temp", "0.0",
        "-sp",
        "-t", str(_THREADS),
        "-ngl", str(_NGL),
    ]
    if _NGL > 0 and _DEVICE:
        cmd += ["--device", _DEVICE]

    log_path = os.path.join(_BASE_DIR, "llama_server.log")
    lf = open(log_path, "ab")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    t0 = time.monotonic()
    print(f"[PaddleOCR-VL-1.8] 拉起 llama-server (ngl={_NGL}, device={_DEVICE}, port={_LLAMA_PORT}) ...", flush=True)
    _LLAMA_PROC = subprocess.Popen(
        cmd,
        cwd=os.path.dirname(_LLAMA_BIN),
        stdin=subprocess.DEVNULL,
        stdout=lf,
        stderr=lf,
        creationflags=flags,
    )
    deadline = time.monotonic() + 180.0
    while time.monotonic() < deadline:
        if _LLAMA_PROC.poll() is not None:
            raise RuntimeError(f"llama-server 提前退出 code={_LLAMA_PROC.returncode}，请查看 {log_path}")
        if _llama_healthy():
            print(f"[PaddleOCR-VL-1.8] llama-server 就绪，耗时 {time.monotonic() - t0:.2f}s", flush=True)
            return True
        time.sleep(0.5)
    raise TimeoutError("llama-server 180s 内未就绪")


def _parse_spotting(out, w, h):
    """解析 PaddleOCR-VL spotting 输出，坐标为 0-1000 相对原图比例，映射回 (w, h)。"""
    items = []

    def _add_poly_vals(txt, vals):
        txt = str(txt or "").strip()
        if not txt or len(vals) < 8:
            return
        pts = []
        for j in range(0, 8, 2):
            x = max(0.0, min(float(w), float(vals[j]) / 1000.0 * w))
            y = max(0.0, min(float(h), float(vals[j + 1]) / 1000.0 * h))
            pts.append([round(x, 2), round(y, 2)])
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        if (max(xs) - min(xs)) < 2 or (max(ys) - min(ys)) < 2:
            return
        items.append([pts, txt, 0.95])

    texts = _ANNOT_TEXT_RE.findall(out)
    loc_blocks = _LOC_BLOCK_RE.findall(out)
    for t, lb in zip(texts, loc_blocks):
        vals = [int(v) for v in _LOC_ITEM_RE.findall(lb)][:8]
        _add_poly_vals(t, vals)

    if not items:
        matches = list(_LOC_ITEM_RE.finditer(out))
        last_end = 0
        i = 0
        while i + 7 < len(matches):
            group = matches[i:i + 8]
            vals = [int(m.group(1)) for m in group]
            txt = out[last_end:group[0].start()].strip()
            txt = txt.replace("</s>", "").replace("<|end_of_sentence|>", "").strip()
            _add_poly_vals(txt, vals)
            last_end = group[-1].end()
            i += 8
    return items


def _cache_get(key):
    with _RESULT_CACHE_LOCK:
        hit = _RESULT_CACHE.get(key)
        if hit is None:
            return None
        _RESULT_CACHE.move_to_end(key)
        return hit


def _cache_put(key, result):
    with _RESULT_CACHE_LOCK:
        _RESULT_CACHE[key] = result
        _RESULT_CACHE.move_to_end(key)
        while len(_RESULT_CACHE) > _RESULT_CACHE_MAX:
            _RESULT_CACHE.popitem(last=False)


def run_ocr(png_bytes, mode="spotting"):
    t_start = time.monotonic()
    # 延迟打开：只读 PNG 头取尺寸，把解码交给随后的 llama-server，避免 worker 内重复解码整图
    im = Image.open(io.BytesIO(png_bytes))
    w0, h0 = im.size
    if w0 < 4 or h0 < 4:
        return {"items": [], "elapsed": 0.0, "engine": "PaddleOCR-VL-1.8-" + mode, "count": 0}

    cache_key = (mode, len(png_bytes), hashlib.blake2b(png_bytes, digest_size=16).digest())
    hit = _cache_get(cache_key)
    if hit is not None:
        res = dict(hit)
        res["items"] = list(hit.get("items") or [])
        res["elapsed"] = round(time.monotonic() - t_start, 4)
        res["cached"] = True
        return res

    b64 = base64.b64encode(png_bytes).decode("ascii")
    prompt_text = "OCR:" if mode == "ocr" else "Spotting:"
    payload = {
        "model": "PaddleOCR-VL-1.8-0.9B",
        "messages": [{
            "role": "user",
            "content": [
                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}},
                {"type": "text", "text": prompt_text},
            ],
        }],
        "max_tokens": _MAX_NEW_TOKENS if mode == "spotting" else min(_MAX_NEW_TOKENS, 1024),
        "temperature": 0.0,
        # 关闭 llama-server 槽位 KV 前缀缓存：OCR 每次 prompt 文本都是同一个「Spotting:」，
        # 开启缓存时 LCP 命中会复用上一张图的部分 KV（日志可见 n_past 截断告警 + 偶发只输出 1 个 EOS
        # 返回空 content），导致明明有字却返回空结果。关掉后每张图独立完整编码，稳定优先。
        "cache_prompt": False,
    }

    t0 = time.monotonic()
    if not _PREDICT_LOCK.acquire(timeout=15.0):
        # busy 由 Handler 映射为 HTTP 503（ok=False），绝不能让客户端当成 200 正常空结果缓存起来
        return {"items": [], "elapsed": round(time.monotonic() - t_start, 4), "busy": True, "error": "predict lock busy", "engine": "PaddleOCR-VL-1.8-" + mode, "count": 0}
    try:
        r = _LOCAL_HTTP.post(f"http://127.0.0.1:{_LLAMA_PORT}/v1/chat/completions", json=payload, timeout=30.0)
        r.raise_for_status()
        j = r.json()
    finally:
        _PREDICT_LOCK.release()
    dt = time.monotonic() - t0

    content = str(((j.get("choices") or [{}])[0].get("message") or {}).get("content") or "")
    if mode == "ocr":
        content = content.replace("</s>", "").strip()
        items = [[[[0, 0], [w0, 0], [w0, h0], [0, h0]], content, 0.95]] if content else []
    else:
        items = _parse_spotting(content, w0, h0)
    result = {
        "items": items,
        "elapsed": round(dt, 4),
        "engine": "PaddleOCR-VL-1.8-" + mode,
        "size": [w0, h0],
        "count": len(items),
        "gen_tps": round(float((j.get("timings") or {}).get("predicted_per_second") or 0.0), 1),
    }
    # 只缓存非空结果：模型偶发漏字/返回空串时绝不能写进缓存，否则同一 ROI 像素不变会永久复用空结果
    if items:
        _cache_put(cache_key, dict(result, items=list(items)))
    return result


class _Server(ThreadingHTTPServer):
    allow_reuse_address = False
    daemon_threads = True

    def handle_error(self, request, client_address):
        # 客户端超时先断开（走 RapidOCR 兜底）时服务端回写会触发 10053/10054，属正常竞态，不刷 Traceback
        import sys
        et = sys.exc_info()[0]
        if et in (ConnectionResetError, ConnectionAbortedError, BrokenPipeError, TimeoutError):
            return
        super().handle_error(request, client_address)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        return  # 静默访问日志

    def _send_json(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        try:
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except Exception:
            pass

    def do_GET(self):
        if self.path.startswith("/health"):
            self._send_json(200, {"ok": True, "ready": _READY, "model": "PaddleOCR-VL-1.8", "error": _LOAD_ERR, "llama_ready": _llama_healthy()})
        else:
            self._send_json(404, {"ok": False, "error": "not found"})

    def do_POST(self):
        if not self.path.startswith("/ocr"):
            self._send_json(404, {"ok": False, "error": "not found"})
            return
        if not _READY:
            self._send_json(503, {"ok": False, "error": _LOAD_ERR or "model loading"})
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
            png_bytes = self.rfile.read(length)
            mode = "ocr" if "mode=ocr" in self.path else "spotting"
            result = run_ocr(png_bytes, mode=mode)
            if result.get("busy"):
                result["ok"] = False
                self._send_json(503, result)
                return
            result["ok"] = True
            self._send_json(200, result)
        except Exception as e:
            import traceback
            traceback.print_exc()
            self._send_json(500, {"ok": False, "error": repr(e)})


def _init_backend():
    global _READY, _LOAD_ERR
    try:
        ensure_llama_server()
        # 用接近真实聊天 ROI 分辨率的空白图预热视觉编码器/计算图（约 280 图像 token），
        # 避免启动后第一条真实 OCR 请求才触发一次性的 Vulkan 管线编译开销
        buf = io.BytesIO()
        Image.new("RGB", (420, 520), (245, 245, 245)).save(buf, format="PNG", compress_level=1)
        try:
            run_ocr(buf.getvalue(), mode="spotting")
        except Exception as we:
            print(f"[PaddleOCR-VL-1.8] 预热请求异常（忽略）: {we}", flush=True)
        _READY = True
        print(f"[PaddleOCR-VL-1.8] 后端就绪（llama-server :{_LLAMA_PORT}, ngl={_NGL}）", flush=True)
    except Exception as e:
        import traceback
        _LOAD_ERR = repr(e)
        traceback.print_exc()
        print(f"[PaddleOCR-VL-1.8] 后端初始化失败: {e}", flush=True)


def main():
    global _LLAMA_PORT, _LLAMA_BIN, _MODEL_FILE, _MMPROJ_FILE, _NGL, _DEVICE, _CTX_SIZE, _THREADS, _MAX_NEW_TOKENS
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=18099)
    ap.add_argument("--llama-port", type=int, default=8118)
    ap.add_argument("--llama-bin", default=_LLAMA_BIN)
    ap.add_argument("--model-file", default=_MODEL_FILE)
    ap.add_argument("--mmproj-file", default=_MMPROJ_FILE)
    ap.add_argument("--ngl", type=int, default=99)
    ap.add_argument("--device", default="Vulkan1")
    ap.add_argument("--ctx-size", type=int, default=8192)
    ap.add_argument("--threads", type=int, default=6)
    ap.add_argument("--max-new-tokens", type=int, default=768)
    ap.add_argument("--model-dir", default=None)
    ap.add_argument("--cpu-threads", type=int, default=None)
    args = ap.parse_args()
    _LLAMA_PORT = int(args.llama_port)
    _LLAMA_BIN = args.llama_bin
    _MODEL_FILE = args.model_file
    _MMPROJ_FILE = args.mmproj_file
    _NGL = int(args.ngl)
    _DEVICE = args.device
    _CTX_SIZE = int(args.ctx_size)
    _THREADS = int(args.threads)
    _MAX_NEW_TOKENS = max(64, int(args.max_new_tokens))

    srv = _Server((args.host, args.port), Handler)
    threading.Thread(target=_init_backend, daemon=True).start()
    print(f"[PaddleOCR-VL-1.8] worker 已监听 http://{args.host}:{args.port}（仅本机回环 API）", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        _cleanup_llama()


if __name__ == "__main__":
    main()
