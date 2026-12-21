from __future__ import annotations

import ctypes
import json
import logging
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

import pystray
from PIL import Image, ImageDraw, ImageFont

from backend.web.services.tray_ensure import MUTEX_NAME

ROOT_DIR = (
    Path(sys.executable).resolve().parent
    if getattr(sys, "frozen", False)
    else Path(__file__).resolve().parent
)
LOG_DIR = ROOT_DIR / "logs"
LOG_FILE = LOG_DIR / "tray.log"
PANEL_URL = "http://127.0.0.1:8766/"
STATUS_URL = f"{PANEL_URL}api/status"
START_TIMEOUT_S = 20.0
START_POLL_S = 0.5
STATUS_POLL_S = 2.0
WORKER_CHECK_S = 15 * 60  # co 15 min: ogamebot-pc + plemiona-pc
ICON_SIZE = 64

COLOR_WORK = (46, 160, 67, 255)
COLOR_PAUSE = (232, 140, 36, 255)
COLOR_OFF = (110, 118, 129, 255)
COLOR_TEXT = (255, 255, 255, 255)
COLOR_RING = (20, 24, 28, 255)

_MUTEX_HANDLE = None
_LOG = logging.getLogger("ogame.tray")


def _setup_logging() -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    if _LOG.handlers:
        return
    _LOG.setLevel(logging.INFO)
    handler = logging.FileHandler(LOG_FILE, encoding="utf-8")
    handler.setFormatter(
        logging.Formatter("[%(asctime)s] %(levelname)s: %(message)s")
    )
    _LOG.addHandler(handler)
    _LOG.propagate = False


def _pythonw_path() -> str:
    exe = Path(sys.executable)
    if exe.name.lower() == "python.exe":
        alt = exe.with_name("pythonw.exe")
        if alt.is_file():
            return str(alt)
    return str(exe)


def _ensure_single_instance() -> bool:
    global _MUTEX_HANDLE
    if sys.platform != "win32":
        return True
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.CreateMutexW(None, False, MUTEX_NAME)
    if not handle:
        return True
    _MUTEX_HANDLE = handle
    return kernel32.GetLastError() != 183


def _ensure_cursor_workers() -> None:
    """Start/check: ogamebot-pc + plemiona-pc (ensure-bot-workers.ps1)."""
    home = Path(os.environ.get("USERPROFILE", ""))
    script = home / ".cursor" / "ensure-bot-workers.ps1"
    if not script.is_file():
        script = home / ".cursor" / "start-ogamebot-worker.ps1"
    if not script.is_file():
        script = ROOT_DIR / "scripts" / "start_cursor_worker.ps1"
    if not script.is_file():
        _LOG.warning("tray: brak skryptu cursor worker (%s)", script)
        return
    try:
        subprocess.Popen(
            [
                "powershell.exe",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-WindowStyle",
                "Hidden",
                "-File",
                str(script),
            ],
            cwd=str(ROOT_DIR),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        _LOG.info("tray: ensure cursor workers %s", script)
    except Exception as exc:
        _LOG.warning("tray: nie udalo sie ensure cursor workers: %s", exc)


def _load_font(size: int) -> ImageFont.ImageFont:
    for name in ("segoeuib.ttf", "tahomabd.ttf", "arialbd.ttf", "segoeui.ttf", "arial.ttf"):
        path = Path(r"C:\Windows\Fonts") / name
        if path.is_file():
            try:
                return ImageFont.truetype(str(path), size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def _draw_circle_icon(*, fill: tuple[int, int, int, int], text: str = "") -> Image.Image:
    image = Image.new("RGBA", (ICON_SIZE, ICON_SIZE), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    pad = 2
    draw.ellipse((pad, pad, ICON_SIZE - pad - 1, ICON_SIZE - pad - 1), fill=fill)
    draw.ellipse(
        (pad, pad, ICON_SIZE - pad - 1, ICON_SIZE - pad - 1),
        outline=COLOR_RING,
        width=2,
    )
    label = str(text or "").strip()
    if not label:
        return image

    for size in (28, 24, 20, 17, 14, 12, 10):
        font = _load_font(size)
        bbox = draw.textbbox((0, 0), label, font=font)
        tw = bbox[2] - bbox[0]
        th = bbox[3] - bbox[1]
        if tw <= ICON_SIZE - 14 and th <= ICON_SIZE - 14:
            x = (ICON_SIZE - tw) / 2 - bbox[0]
            y = (ICON_SIZE - th) / 2 - bbox[1] - 1
            draw.text((x, y), label, font=font, fill=COLOR_TEXT)
            break
    return image


class TrayLauncher:
    def __init__(self) -> None:
        self._process: subprocess.Popen[bytes] | None = None
        self._lock = threading.Lock()
        self._icon: pystray.Icon | None = None
        self._stop = threading.Event()
        self._mode = "off"  # off | work | soft
        self._last_icon_key: tuple[str, str] | None = None
        self._title = "OGameBOT"

    def run(self) -> None:
        self._ensure_server_started()
        threading.Thread(
            target=self._worker_watch_loop,
            name="tray-cursor-worker",
            daemon=True,
        ).start()
        self._icon = pystray.Icon(
            "ogamebot",
            _draw_circle_icon(fill=COLOR_OFF),
            self._title,
            menu=pystray.Menu(
                pystray.MenuItem("Otworz panel", self._on_open_panel),
                pystray.MenuItem("Start bota", self._on_start_bot),
                pystray.MenuItem("Soft stop", self._on_soft_stop),
                pystray.MenuItem("Restart kodu", self._on_restart_backend),
                pystray.MenuItem("Zamknij serwer", self._on_shutdown_backend),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("Wyjdz z ikonki", self._on_exit_tray),
            ),
        )
        threading.Thread(
            target=self._status_loop,
            name="tray-status",
            daemon=True,
        ).start()
        _LOG.info("tray: start ikonki")
        self._icon.run()
        self._stop.set()

    def _worker_watch_loop(self) -> None:
        """Od razu + co WORKER_CHECK_S: upewnij sie, ze workery zyja."""
        while not self._stop.is_set():
            _ensure_cursor_workers()
            self._stop.wait(timeout=WORKER_CHECK_S)

    def _status_loop(self) -> None:
        while not self._stop.is_set():
            self._poll_status()
            self._refresh_icon()
            self._stop.wait(timeout=STATUS_POLL_S)

    def _poll_status(self) -> None:
        try:
            request = urllib.request.Request(
                STATUS_URL,
                headers={"Accept": "application/json"},
            )
            with urllib.request.urlopen(request, timeout=1.5) as response:
                raw = response.read().decode("utf-8", errors="replace")
            data = json.loads(raw)
        except Exception:
            with self._lock:
                self._mode = "off"
            return

        if not isinstance(data, dict):
            data = {}
        alive = bool(data.get("alive"))
        soft = bool(data.get("soft_stop"))

        with self._lock:
            if not alive:
                self._mode = "off"
            elif soft:
                self._mode = "soft"
            else:
                self._mode = "work"

    def _refresh_icon(self) -> None:
        icon = self._icon
        if icon is None:
            return

        with self._lock:
            mode = self._mode

        if mode == "work":
            fill = COLOR_WORK
            title = "OGameBOT — bot pracuje"
            text = ""
        elif mode == "soft":
            fill = COLOR_PAUSE
            title = "OGameBOT — soft stop"
            text = "S"
        else:
            fill = COLOR_OFF
            title = "OGameBOT — bot wylaczony"
            text = ""

        key = (mode, text)
        if key == self._last_icon_key and title == self._title:
            return
        self._last_icon_key = key
        self._title = title
        try:
            icon.icon = _draw_circle_icon(fill=fill, text=text)
            icon.title = title
        except Exception as exc:
            _LOG.warning("tray: nie udalo sie odswiezyc ikony %s", exc)

    def _ensure_server_started(self) -> bool:
        if self._server_alive():
            _LOG.info("tray: serwer juz dziala")
            return True
        return self._start_server_process()

    def _start_server_process(self) -> bool:
        with self._lock:
            if self._server_alive():
                return True
            proc = self._process
            if proc is not None and proc.poll() is None:
                _LOG.info("tray: proces juz istnieje (pid=%s)", proc.pid)
            else:
                if getattr(sys, "frozen", False):
                    command = [str(sys.executable)]
                else:
                    command = [_pythonw_path(), str(ROOT_DIR / "main_ogamebot.py")]
                _LOG.info("tray: start procesu %s", command)
                self._process = subprocess.Popen(
                    command,
                    cwd=str(ROOT_DIR),
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    stdin=subprocess.DEVNULL,
                    close_fds=False,
                )
        deadline = time.time() + START_TIMEOUT_S
        while time.time() < deadline:
            if self._server_alive():
                _LOG.info("tray: serwer odpowiada")
                return True
            time.sleep(START_POLL_S)
        _LOG.warning("tray: serwer nie odpowiada po starcie")
        return False

    def _server_alive(self) -> bool:
        try:
            request = urllib.request.Request(
                STATUS_URL,
                headers={"Accept": "application/json"},
            )
            with urllib.request.urlopen(request, timeout=1.5) as response:
                return 200 <= response.status < 300
        except Exception:
            return False

    def _post(self, path: str) -> bool:
        if not self._ensure_server_started():
            _LOG.warning("tray: nie mozna polaczyc z serwerem przed %s", path)
            return False
        url = f"{PANEL_URL}api/control/{path.lstrip('/')}"
        request = urllib.request.Request(url, data=b"{}", method="POST")
        request.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(request, timeout=4.0) as response:
                ok = 200 <= response.status < 300
                _LOG.info("tray: POST %s -> %s", path, response.status)
                return ok
        except urllib.error.HTTPError as exc:
            _LOG.warning("tray: POST %s HTTP %s", path, exc.code)
            return False
        except Exception as exc:
            _LOG.warning("tray: POST %s blad %s", path, exc)
            return False

    def _on_open_panel(self, icon: pystray.Icon, item: pystray.MenuItem) -> None:
        del icon, item
        threading.Thread(target=self._open_panel, name="tray-open-panel", daemon=True).start()

    def _open_panel(self) -> None:
        self._ensure_server_started()
        webbrowser.open(PANEL_URL)
        _LOG.info("tray: otwieram panel")

    def _on_start_bot(self, icon: pystray.Icon, item: pystray.MenuItem) -> None:
        del icon, item
        threading.Thread(target=self._post, args=("start",), name="tray-start", daemon=True).start()

    def _on_soft_stop(self, icon: pystray.Icon, item: pystray.MenuItem) -> None:
        del icon, item
        threading.Thread(target=self._post, args=("soft-stop",), name="tray-soft-stop", daemon=True).start()

    def _on_restart_backend(self, icon: pystray.Icon, item: pystray.MenuItem) -> None:
        def _reload() -> None:
            self._post("reset")
            time.sleep(0.5)
            _LOG.info("tray: restart kodu — zamykam ikonke (serwer odpali nowa)")
            self._stop.set()
            icon.stop()

        threading.Thread(target=_reload, name="tray-reload", daemon=True).start()
        del item

    def _on_shutdown_backend(self, icon: pystray.Icon, item: pystray.MenuItem) -> None:
        del item

        def _shutdown() -> None:
            self._post("shutdown")
            time.sleep(0.8)
            icon.notify("Serwer OGameBOT zatrzymany.", "OGameBOT")
            _LOG.info("tray: serwer zatrzymany")

        threading.Thread(target=_shutdown, name="tray-shutdown", daemon=True).start()

    def _on_exit_tray(self, icon: pystray.Icon, item: pystray.MenuItem) -> None:
        del item
        _LOG.info("tray: wyjscie z ikonki")
        self._stop.set()
        icon.stop()


def main() -> None:
    _setup_logging()
    if not _ensure_single_instance():
        _LOG.info("tray: druga instancja wykryta - koncze")
        return
    TrayLauncher().run()


if __name__ == "__main__":
    main()
