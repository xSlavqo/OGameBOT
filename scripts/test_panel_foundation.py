"""Fundament panelu: jeden data-setting na klucz + store po zapisie."""

from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.bot.core.state.settings import begin_test_settings

begin_test_settings()

from backend.bot.log.logger import begin_test_logs

begin_test_logs()

HTML = (ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
PANEL_JS = (ROOT / "frontend" / "js" / "panel.js").read_text(encoding="utf-8")
STORE_JS = (ROOT / "frontend" / "js" / "store.js").read_text(encoding="utf-8")

SETTING_RE = re.compile(r'data-setting="([^"]+)"')
JS_FIELD_RE = re.compile(r"<[^>]*data-setting=\"([^\"]+)\"")
CHROME_CANDIDATES = [
    Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
    Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
    Path(os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe")),
]


def _chrome() -> Path:
    for path in CHROME_CANDIDATES:
        if path.is_file():
            return path
    raise AssertionError("brak Chrome do testu store")


def _free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = int(sock.getsockname()[1])
    sock.close()
    if port == 8766:
        return _free_port()
    return port


def test_data_setting_once() -> None:
    """Każdy klucz data-setting występuje w panelu dokładnie raz."""
    html_keys = SETTING_RE.findall(HTML)
    js_keys = JS_FIELD_RE.findall(PANEL_JS)
    counts: dict[str, int] = {}
    for key in html_keys + js_keys:
        counts[key] = counts.get(key, 0) + 1
    dupes = {k: n for k, n in counts.items() if n != 1}
    assert not dupes, f"data-setting nie jest unikalne: {dupes}"
    for dead in (
        "alarm_fs_enabled",
        "expedition_home_planet_id",
        "expedition_slots_limit",
        "account_user",
        "account_password",
        "hub_mode",
        "dispatch_hub_id",
        "hub_auto_sweep_enabled",
    ):
        assert dead not in counts, f"martwe ustawienie nadal w panelu: {dead}"
        assert f'data-setting="{dead}"' not in HTML
    for need in (
        "expedition_enabled",
        "continuous_fs_enabled",
        "dispatch_enabled",
        "autobuild_enabled",
        "lf_build_enabled",
        "lf_discovery_enabled",
        "autoresearch_enabled",
        "dispatch_pack_horizon_m",
        "roi_nanite_eco_min_m",
        "fs_gather_auto",
        "attack_ping_repeat_m",
    ):
        assert need in counts, f"brak pola {need}"


def test_store_source_has_reload_after_save() -> None:
    assert "async set(" in STORE_JS
    assert "await this.load()" in STORE_JS
    assert "isTypingField" in STORE_JS


class _Handler(BaseHTTPRequestHandler):
    store = {
        "roi_nanite_eco_min_m": 300,
        "dispatch_pack_horizon_m": 120,
        "expedition_enabled": True,
    }

    def log_message(self, fmt: str, *args) -> None:
        return

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        if self.path.startswith("/api/settings"):
            payload = {"ok": True, "values": dict(self.store), "ship_catalog": []}
            self._send(200, json.dumps(payload).encode("utf-8"), "application/json")
            return
        if self.path.startswith("/js/store.js"):
            self._send(200, STORE_JS.encode("utf-8"), "application/javascript")
            return
        page = """<!DOCTYPE html><html><body>
<input id="a" type="number" data-setting="roi_nanite_eco_min_m" />
<input id="b" type="number" data-setting="roi_nanite_eco_min_m" />
<input id="c" type="checkbox" data-setting="expedition_enabled" />
<pre id="out">wait</pre>
<script src="/js/store.js"></script>
<script>
(async () => {
  const out = document.getElementById("out");
  try {
    store.refreshBindings();
    await store.load();
    await store.set("roi_nanite_eco_min_m", 99999);
    const a = document.getElementById("a").value;
    const b = document.getElementById("b").value;
    const clipped = String(store.settings.roi_nanite_eco_min_m);
    if (a !== clipped || b !== clipped) throw new Error("pola nie dostaly przycietej wartosci: " + a + "/" + b + "/" + clipped);
    if (clipped !== "10080") throw new Error("serwer nie przycial: " + clipped);
    await store.set("expedition_enabled", false);
    if (document.getElementById("c").checked) throw new Error("checkbox nie wstal ze store");
    out.textContent = "OK";
  } catch (err) {
    out.textContent = "FAIL " + err;
  }
})();
</script>
</body></html>"""
        self._send(200, page.encode("utf-8"), "text/html; charset=utf-8")

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        body = json.loads(raw.decode("utf-8") or "{}")
        if "roi_nanite_eco_min_m" in body:
            n = int(body.get("roi_nanite_eco_min_m") or 0)
            self.store["roi_nanite_eco_min_m"] = max(0, min(10080, n))
        if "expedition_enabled" in body:
            self.store["expedition_enabled"] = bool(body.get("expedition_enabled"))
        if "dispatch_pack_horizon_m" in body:
            n = int(body.get("dispatch_pack_horizon_m") or 120)
            self.store["dispatch_pack_horizon_m"] = max(15, min(1440, n))
        self._send(200, json.dumps({"ok": True, "message": "zapisano"}).encode("utf-8"), "application/json")


def test_store_set_updates_fields_and_clip() -> None:
    """Po set() pola maja nowa wartosc; przyciecie serwera wraca do pola."""
    log_dir = Path(tempfile.mkdtemp(prefix="ogame-panel-store-"))
    log_file = log_dir / "store-test.log"
    port = _free_port()
    server = ThreadingHTTPServer(("127.0.0.1", port), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{port}/"
    chrome = _chrome()
    cmd = [
        str(chrome),
        "--headless=new",
        "--disable-gpu",
        "--no-first-run",
        "--user-data-dir=" + str(log_dir / "chrome-profile"),
        "--virtual-time-budget=8000",
        "--dump-dom",
        url,
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        out = (proc.stdout or "") + "\n" + (proc.stderr or "")
        log_file.write_text(out, encoding="utf-8")
        dumped = proc.stdout or ""
        assert '<pre id="out">OK</pre>' in dumped, out[-2000:]
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    test_data_setting_once()
    test_store_source_has_reload_after_save()
    test_store_set_updates_fields_and_clip()
    print("test_panel_foundation: OK")
