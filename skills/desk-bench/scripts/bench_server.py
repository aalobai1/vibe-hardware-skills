#!/usr/bin/env python3
"""Minimal local Desk Bench server: live USB webcam + BOM sidebar + visual annotations + Streamable HTTP MCP.

Run with uv (zero global installs):
  uv run --with pillow python bench_server.py --bom ./bom.json --port 8791

On macOS: auto-compiles cam.swift (stable AVFoundation camera names; run from a terminal with Camera permission).
On Linux: pass --device /dev/v4l/by-id/<camera> (requires opencv-python: uv run --with pillow --with opencv-python ...).
"""
import argparse
import base64
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import platform
import secrets
import socket
import struct
import subprocess
import sys
import threading
import time
from urllib.parse import parse_qs, urlparse

try:
    from PIL import Image, ImageDraw
except ImportError:
    Image = ImageDraw = None

try:
    import cv2
except ImportError:
    cv2 = None


STATE = {
    "frame_jpg": None,
    "frame_ts": 0.0,
    "camera_name": "none",
    "step": "",
    "notes": [],
    "labels": [],
    "click": None,
    "bom_path": None,
    "project": {"where": "", "next": ""},
    "lan_token": None,
}
STATE_LOCK = threading.Lock()
VERSION = 0
VERSION_COND = threading.Condition()


def bump():
    global VERSION
    with VERSION_COND:
        VERSION += 1
        VERSION_COND.notify_all()


def load_bom():
    p = STATE["bom_path"]
    if not p or not Path(p).is_file():
        return []
    try:
        return json.loads(Path(p).read_text())
    except Exception:
        return []


def draw_grid_jpg(raw_jpg: bytes, max_width: int = 1568) -> bytes:
    if Image is None:
        return raw_jpg
    im = Image.open(io.BytesIO(raw_jpg)).convert("RGB")
    if im.width > max_width:
        im = im.resize((max_width, int(im.height * max_width / im.width)))
    draw = ImageDraw.Draw(im)
    w, h = im.size
    for i in range(1, 10):
        x = int(w * i / 10)
        y = int(h * i / 10)
        draw.line([(x, 0), (x, h)], fill=(255, 255, 255), width=1)
        draw.line([(0, y), (w, y)], fill=(255, 255, 255), width=1)
        draw.text((x + 3, 4), f"x.{i}", fill=(255, 220, 0))
        draw.text((4, y + 3), f"y.{i}", fill=(255, 220, 0))
    click = STATE["click"]
    if click:
        cx, cy = int(click["x"] * w), int(click["y"] * h)
        draw.line([(cx - 14, cy), (cx + 14, cy)], fill=(255, 230, 0), width=3)
        draw.line([(cx, cy - 14), (cx, cy + 14)], fill=(255, 230, 0), width=3)
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=82)
    return buf.getvalue()


def look_summary_text() -> str:
    bom = load_bom()
    with STATE_LOCK:
        age = round(time.time() - STATE["frame_ts"], 1) if STATE["frame_ts"] else None
        lines = [
            f"camera: {STATE['camera_name']} (frame_age_s={age})",
            f"step: {STATE['step'] or '(none)'}",
            f"active_notes: {len(STATE['notes'])}",
            f"labels: {json.dumps(STATE['labels'])}",
            f"user_click: {json.dumps(STATE['click'])}",
            f"project: {json.dumps(STATE['project'])}",
            "bom:",
        ]
    for item in bom:
        lines.append(
            f"  - {item.get('id', '?')}: {item.get('name', '?')} "
            f"[{item.get('status', '')}] dims={item.get('dims_mm')} note={item.get('note', '')}"
        )
    return "\n".join(lines) + "\n"


def start_macos_camera(camera_query: str, width: int, height: int, fps: float):
    scripts_dir = Path(__file__).resolve().parent
    swift_src = scripts_dir / "cam.swift"
    cam_bin = scripts_dir / ".cam-bin"
    if not cam_bin.exists() or cam_bin.stat().st_mtime < swift_src.stat().st_mtime:
        subprocess.run(["swiftc", "-O", str(swift_src), "-o", str(cam_bin)], check=True)
    cams = json.loads(subprocess.check_output([str(cam_bin), "list"], text=True))
    if not cams:
        raise RuntimeError("No cameras found. Grant Camera permission to this terminal in macOS System Settings.")
    chosen = next(
        (c for c in cams if camera_query and (camera_query == c["id"] or camera_query.lower() in c["name"].lower())),
        cams[0],
    )
    STATE["camera_name"] = chosen["name"]

    def reader():
        proc = subprocess.Popen(
            [str(cam_bin), "stream", chosen["id"], str(width), str(height), str(fps)],
            stdout=subprocess.PIPE,
            stderr=sys.stderr,
        )
        while True:
            hdr = proc.stdout.read(4)
            if len(hdr) < 4:
                break
            n = struct.unpack(">I", hdr)[0]
            jpg = proc.stdout.read(n)
            if len(jpg) < n:
                break
            with STATE_LOCK:
                STATE["frame_jpg"] = jpg
                STATE["frame_ts"] = time.time()

    threading.Thread(target=reader, daemon=True).start()


def start_opencv_camera(device: str, width: int, height: int, fps: float):
    if cv2 is None:
        raise RuntimeError("Install opencv-python for Linux/Windows capture (uv run --with pillow --with opencv-python ...).")
    src = int(device) if device.isdigit() else device
    cap = cv2.VideoCapture(src)
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
    if not cap.isOpened():
        raise RuntimeError(f"Could not open camera {device}")
    for _ in range(5):  # Warm up auto-exposure
        cap.read()
    STATE["camera_name"] = str(device)

    def reader():
        gap = 1.0 / max(0.5, fps)
        while True:
            ok, frame = cap.read()
            if ok:
                ok_enc, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 82])
                if ok_enc:
                    with STATE_LOCK:
                        STATE["frame_jpg"] = buf.tobytes()
                        STATE["frame_ts"] = time.time()
            time.sleep(gap)

    threading.Thread(target=reader, daemon=True).start()


HTML_PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
__MANIFEST_LINK__
<title>Desk Bench</title>
<style>
  * { box-sizing: border-box; }
  body { margin: 0; background: #111318; color: #f1f3f7; font: 14px/1.4 system-ui, sans-serif; height: 100vh; display: grid; grid-template-columns: 1fr 300px; }
  @media (max-width: 820px) { body { grid-template-columns: 1fr; grid-template-rows: 1fr auto; } aside { max-height: 32vh; } }
  main { position: relative; display: flex; flex-direction: column; min-width: 0; background: #000; }
  .viewport { position: relative; flex: 1; display: flex; align-items: center; justify-content: center; overflow: hidden; }
  .frame-wrap { position: relative; max-width: 100%; max-height: 100%; }
  #feed { display: block; max-width: 100%; max-height: calc(100vh - 68px); user-select: none; cursor: crosshair; }
  #overlay { position: absolute; inset: 0; width: 100%; height: 100%; pointer-events: none; }
  #stepBar { min-height: 58px; padding: 14px 20px; background: #1b1f29; border-top: 2px solid #ff7a1a; font-size: 19px; font-weight: 700; display: flex; align-items: center; }
  aside { background: #161922; border-left: 1px solid #282d3a; padding: 16px; overflow-y: auto; }
  aside h2 { margin: 0 0 10px; font-size: 12px; text-transform: uppercase; letter-spacing: 0.7px; color: #8c95a8; }
  .bom-item { padding: 8px 10px; background: #1e2330; border-radius: 8px; margin-bottom: 8px; font-size: 13px; }
  .bom-item small { display: block; color: #9aa3b5; }
</style>
</head>
<body>
<main>
  <div class="viewport">
    <div class="frame-wrap">
      <img id="feed" alt="Live desk camera">
      <svg id="overlay" viewBox="0 0 1000 1000" preserveAspectRatio="none"></svg>
    </div>
  </div>
  <div id="stepBar">Waiting for next step...</div>
</main>
<aside>
  <h2>Parts (BOM)</h2>
  <div id="bom"></div>
</aside>
<script>
const params = new URLSearchParams(location.search);
const k = params.get("k");
const q = k ? "?k=" + encodeURIComponent(k) : "";
const feed = document.getElementById("feed");
const overlay = document.getElementById("overlay");
const stepBar = document.getElementById("stepBar");

function refreshFrame() {
  feed.src = "/raw.jpg" + (q ? q + "&t=" : "?t=") + Date.now();
}
setInterval(refreshFrame, 600);
refreshFrame();

function drawState(s) {
  stepBar.textContent = s.step || "Desk ready · click any part to point";
  const els = [];
  for (const l of s.labels || []) {
    els.push(`<rect x="${l.x*1000}" y="${l.y*1000}" width="${l.w*1000}" height="${l.h*1000}" fill="none" stroke="#38bdf8" stroke-width="4"/>`);
    els.push(`<text x="${l.x*1000+6}" y="${Math.max(22, l.y*1000-6)}" fill="#38bdf8" font-size="22" font-weight="700">${l.part || ""}</text>`);
  }
  for (const n of s.notes || []) {
    const col = n.color || "#ff7a1a";
    if (n.type === "arrow") {
      els.push(`<line x1="${n.x1*1000}" y1="${n.y1*1000}" x2="${n.x2*1000}" y2="${n.y2*1000}" stroke="${col}" stroke-width="6"/>`);
      els.push(`<circle cx="${n.x2*1000}" cy="${n.y2*1000}" r="10" fill="${col}"/>`);
      if (n.label) els.push(`<text x="${n.x1*1000}" y="${Math.max(24, n.y1*1000-10)}" fill="${col}" font-size="24" font-weight="700">${n.label}</text>`);
    } else if (n.type === "box") {
      els.push(`<rect x="${n.x*1000}" y="${n.y*1000}" width="${n.w*1000}" height="${n.h*1000}" fill="none" stroke="${col}" stroke-width="5"/>`);
      if (n.label) els.push(`<text x="${n.x*1000+6}" y="${Math.max(24, n.y*1000-8)}" fill="${col}" font-size="22" font-weight="700">${n.label}</text>`);
    } else if (n.type === "point") {
      els.push(`<circle cx="${n.x*1000}" cy="${n.y*1000}" r="11" fill="${col}"/>`);
      if (n.label) els.push(`<text x="${n.x*1000+14}" y="${n.y*1000+6}" fill="${col}" font-size="22" font-weight="700">${n.label}</text>`);
    } else if (n.type === "text") {
      els.push(`<text x="${n.x*1000}" y="${n.y*1000}" fill="${col}" font-size="24" font-weight="700">${n.label || ""}</text>`);
    }
  }
  if (s.click) {
    const cx = s.click.x * 1000, cy = s.click.y * 1000;
    els.push(`<line x1="${cx-18}" y1="${cy}" x2="${cx+18}" y2="${cy}" stroke="#facc15" stroke-width="4"/>`);
    els.push(`<line x1="${cx}" y1="${cy-18}" x2="${cx}" y2="${cy+18}" stroke="#facc15" stroke-width="4"/>`);
  }
  overlay.innerHTML = els.join("");
  document.getElementById("bom").innerHTML = (s.bom || []).map(
    (b) => `<div class="bom-item"><strong>${b.id || ""} · ${b.name || ""}</strong><small>${b.status || ""} ${b.vendor ? "· " + b.vendor : ""}</small></div>`
  ).join("") || "<small style='color:#7d8699'>No bom.json loaded</small>";
}

async function pollState() {
  const r = await fetch("/api/state" + q);
  if (r.ok) drawState(await r.json());
}
pollState();
const es = new EventSource("/events" + q);
es.onmessage = (e) => drawState(JSON.parse(e.data));

feed.onclick = async (e) => {
  if (k) return;  // LAN iPad display is read-only
  const rect = feed.getBoundingClientRect();
  const x = +((e.clientX - rect.left) / rect.width).toFixed(3);
  const y = +((e.clientY - rect.top) / rect.height).toFixed(3);
  await fetch("/api/click", { method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({x, y}) });
};
</script>
</body>
</html>
"""


MCP_TOOLS = [
    {"name": "bench_look", "description": "Capture a fresh desk photo (with 0.1 coordinate grid) plus BOM and click state.", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "bench_annotate", "description": "Draw visual notes (arrow, box, point, text) and one bold step instruction on the desk view.", "inputSchema": {"type": "object", "properties": {"replace": {"type": "boolean"}, "step": {"type": "string"}, "notes": {"type": "array"}}}},
    {"name": "bench_label", "description": "Pin identified part boxes onto the desk view.", "inputSchema": {"type": "object", "properties": {"labels": {"type": "array"}}}},
    {"name": "bench_clear", "description": "Clear active annotations and step text.", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "bench_project", "description": "Read or update active project status (where, next).", "inputSchema": {"type": "object", "properties": {"where": {"type": "string"}, "next": {"type": "string"}}}},
]


def handle_tool(name: str, args: dict):
    if name == "bench_look":
        with STATE_LOCK:
            jpg = STATE["frame_jpg"]
        txt = look_summary_text()
        content = [{"type": "text", "text": txt}]
        if jpg:
            grid = draw_grid_jpg(jpg)
            content.append({"type": "image", "data": base64.b64encode(grid).decode(), "mimeType": "image/jpeg"})
        return content
    if name == "bench_annotate":
        with STATE_LOCK:
            if args.get("replace", True):
                STATE["notes"] = list(args.get("notes", []))
            else:
                STATE["notes"].extend(args.get("notes", []))
            if "step" in args:
                STATE["step"] = str(args["step"])
        bump()
        return [{"type": "text", "text": "Annotations updated."}]
    if name == "bench_label":
        with STATE_LOCK:
            STATE["labels"] = list(args.get("labels", []))
        bump()
        return [{"type": "text", "text": "Labels updated."}]
    if name == "bench_clear":
        with STATE_LOCK:
            STATE["notes"] = []
            STATE["step"] = ""
        bump()
        return [{"type": "text", "text": "Cleared."}]
    if name == "bench_project":
        with STATE_LOCK:
            if "where" in args:
                STATE["project"]["where"] = str(args["where"])
            if "next" in args:
                STATE["project"]["next"] = str(args["next"])
            out = dict(STATE["project"])
        bump()
        return [{"type": "text", "text": json.dumps(out)}]
    raise ValueError(f"Unknown tool: {name}")


def make_handler(read_only_lan: bool):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *a):
            pass

        def _check_access(self) -> bool:
            host = (self.headers.get("Host") or "").split(":")[0].lower()
            origin = self.headers.get("Origin")
            if read_only_lan:
                qs = parse_qs(urlparse(self.path).query)
                if qs.get("k", [""])[0] != STATE["lan_token"]:
                    self.send_error(403, "Invalid or missing pairing key.")
                    return False
                return True
            if host not in ("127.0.0.1", "localhost", "::1"):
                self.send_error(403, "Loopback Host required.")
                return False
            if origin and urlparse(origin).hostname not in ("127.0.0.1", "localhost", "::1"):
                self.send_error(403, "Cross-origin requests blocked.")
                return False
            return True

        def _json(self, obj, code=200):
            body = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if not self._check_access():
                return
            parsed = urlparse(self.path)
            path = parsed.path
            qs = parse_qs(parsed.query)
            if path == "/":
                token = qs.get("k", [""])[0]
                manifest = f'<link rel="manifest" href="/app.webmanifest?k={token}">' if token else ""
                body = HTML_PAGE.replace("__MANIFEST_LINK__", manifest).encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if path == "/app.webmanifest":
                token = qs.get("k", [""])[0]
                start = f"/?k={token}" if token else "/"
                self._json({"name": "Desk Bench", "short_name": "Bench", "start_url": start, "display": "standalone", "background_color": "#111318"})
                return
            if path == "/api/state":
                with STATE_LOCK:
                    payload = {"step": STATE["step"], "notes": STATE["notes"], "labels": STATE["labels"], "click": STATE["click"], "bom": load_bom()}
                self._json(payload)
                return
            if path == "/look.txt":
                body = look_summary_text().encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if path in ("/raw.jpg", "/look.jpg"):
                with STATE_LOCK:
                    jpg = STATE["frame_jpg"]
                if not jpg:
                    self.send_error(503, "Waiting for first camera frame.")
                    return
                body = draw_grid_jpg(jpg) if path == "/look.jpg" else jpg
                self.send_response(200)
                self.send_header("Content-Type", "image/jpeg")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if path == "/events":
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                last = -1
                try:
                    while True:
                        with VERSION_COND:
                            VERSION_COND.wait_for(lambda: VERSION != last, timeout=20)
                            last = VERSION
                        with STATE_LOCK:
                            payload = {"step": STATE["step"], "notes": STATE["notes"], "labels": STATE["labels"], "click": STATE["click"], "bom": load_bom()}
                        self.wfile.write(f"data: {json.dumps(payload)}\n\n".encode())
                        self.wfile.flush()
                except Exception:
                    return
            self.send_error(404)

        def do_POST(self):
            if not self._check_access():
                return
            if read_only_lan:
                self.send_error(403, "LAN display is read-only.")
                return
            path = urlparse(self.path).path
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length) or b"{}")
            if path == "/api/click":
                with STATE_LOCK:
                    STATE["click"] = {"x": float(body["x"]), "y": float(body["y"]), "ts": datetime.now(timezone.utc).isoformat()}
                bump()
                self._json({"ok": True})
                return
            if path == "/api/annotate":
                handle_tool("bench_annotate", body); self._json({"ok": True}); return
            if path == "/api/label":
                handle_tool("bench_label", body); self._json({"ok": True}); return
            if path == "/api/clear":
                handle_tool("bench_clear", body); self._json({"ok": True}); return
            if path == "/api/project":
                res = handle_tool("bench_project", body); self._json(json.loads(res[0]["text"])); return
            if path == "/mcp":
                req_id = body.get("id")
                method = body.get("method", "")
                if req_id is None:
                    self.send_response(202); self.end_headers(); return
                if method == "initialize":
                    self._json({"jsonrpc": "2.0", "id": req_id, "result": {"protocolVersion": "2025-03-26", "capabilities": {"tools": {}}, "serverInfo": {"name": "desk-bench", "version": "0.1.0"}}})
                    return
                if method == "tools/list":
                    self._json({"jsonrpc": "2.0", "id": req_id, "result": {"tools": MCP_TOOLS}})
                    return
                if method == "tools/call":
                    params = body.get("params") or {}
                    try:
                        content = handle_tool(params["name"], params.get("arguments") or {})
                        self._json({"jsonrpc": "2.0", "id": req_id, "result": {"content": content}})
                    except Exception as exc:
                        self._json({"jsonrpc": "2.0", "id": req_id, "result": {"isError": True, "content": [{"type": "text", "text": str(exc)}]}})
                    return
                self._json({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Unknown method: {method}"}})
                return
            self.send_error(404)

    return Handler


def detect_lan_ip() -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    finally:
        s.close()


def main():
    p = argparse.ArgumentParser(description="Local Desk Bench server.")
    p.add_argument("--port", type=int, default=8791)
    p.add_argument("--camera", default="", help="macOS camera name substring or uniqueID.")
    p.add_argument("--device", default="0", help="Linux/Windows OpenCV device path (e.g. /dev/v4l/by-id/...) or index.")
    p.add_argument("--width", type=int, default=1280)
    p.add_argument("--height", type=int, default=720)
    p.add_argument("--fps", type=float, default=2.0)
    p.add_argument("--bom", help="Optional path to bom.json.")
    p.add_argument("--lan", action="store_true", help="Also bind a read-only LAN listener for an iPad display.")
    p.add_argument("--lan-port", type=int, default=8792)
    args = p.parse_args()

    STATE["bom_path"] = args.bom
    if platform.system() == "Darwin":
        start_macos_camera(args.camera, args.width, args.height, args.fps)
    else:
        start_opencv_camera(args.device, args.width, args.height, args.fps)

    if args.lan:
        STATE["lan_token"] = secrets.token_urlsafe(12)
        lan_ip = detect_lan_ip()
        lan_srv = ThreadingHTTPServer((lan_ip, args.lan_port), make_handler(read_only_lan=True))
        threading.Thread(target=lan_srv.serve_forever, daemon=True).start()
        host = socket.gethostname()
        print(f"iPad read-only view: http://{host}:{args.lan_port}/?k={STATE['lan_token']}")
        print(f"   (or by IP):       http://{lan_ip}:{args.lan_port}/?k={STATE['lan_token']}")

    srv = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(read_only_lan=False))
    print(f"Desk Bench UI:  http://127.0.0.1:{args.port}/")
    print(f"MCP endpoint:   http://127.0.0.1:{args.port}/mcp")
    srv.serve_forever()


if __name__ == "__main__":
    main()
