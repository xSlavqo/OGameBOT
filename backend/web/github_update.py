"""Aktualizacja kodu z GitHuba (main): sprawdzenie wersji, git albo ZIP."""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

from backend.bot.core.state.settings import PROJECT_DIR
from backend.bot.log import logger

GITHUB_REPO = "xSlavqo/OGameBOT"
GITHUB_API_COMMIT = f"https://api.github.com/repos/{GITHUB_REPO}/commits/main"
GITHUB_GIT_URL = f"https://github.com/{GITHUB_REPO}.git"
ZIP_URL = f"https://github.com/{GITHUB_REPO}/archive/refs/heads/main.zip"
_TIMEOUT_S = 60
_GIT_TIMEOUT_S = 30

# Te ścieżki nigdy nie nadpisujemy — ustawienia, sekrety, runtime, Chrome.
_KEEP_FILES = {
    "config/settings.json",
    "backend/integrations/discord/config.json",
}
_KEEP_DIRS = {
    "runtime",
    "logs",
    "chrome-ogame-profil",
    ".git",
    ".venv",
    "venv",
}


def short_hash(value: str) -> str:
    text = str(value or "").strip()
    if not text:
        return "brak"
    return text[:7]


def check_github_update(root: Path | None = None) -> dict[str, Any]:
    """Porównaj lokalny commit z main na GitHubie. Nic nie podmienia."""
    project = Path(root) if root is not None else PROJECT_DIR
    info = _inspect_update(project)
    local_s = short_hash(str(info.get("local") or ""))
    remote_s = short_hash(str(info.get("remote") or ""))
    if info.get("check_ok"):
        logger.notify(
            "Aktualizacja: sprawdzenie (lokalnie %s, GitHub %s)",
            local_s,
            remote_s,
        )
        if info.get("blocked"):
            logger.notify("Aktualizacja: zablokowana: %s", info.get("reason") or "")
    else:
        logger.error("Aktualizacja: błąd: %s", info.get("reason") or "sprawdzenie nieudane")
    return info


def log_update_cancelled() -> None:
    logger.notify("Aktualizacja: anulowana")


def apply_github_update(root: Path | None = None) -> dict[str, Any]:
    """
    Ponowne sprawdzenie → git pull albo ZIP → wynik.
    Nic nie rusza przy błędzie, blokadzie albo tej samej wersji.
    """
    project = Path(root) if root is not None else PROJECT_DIR
    info = _inspect_update(project)
    local_s = short_hash(str(info.get("local") or ""))
    remote_s = short_hash(str(info.get("remote") or ""))
    if info.get("check_ok"):
        logger.notify(
            "Aktualizacja: sprawdzenie (lokalnie %s, GitHub %s)",
            local_s,
            remote_s,
        )
    if not info.get("check_ok"):
        reason = str(info.get("reason") or "sprawdzenie nieudane")
        logger.error("Aktualizacja: błąd: %s", reason)
        return _fail(reason, info)
    if info.get("same"):
        msg = "Masz najnowszą wersję"
        logger.notify("Aktualizacja: %s", msg)
        return {
            "ok": False,
            "updated": False,
            "same": True,
            "message": msg,
            "local": local_s,
            "remote": remote_s,
            "method": "",
        }
    if info.get("blocked"):
        reason = str(info.get("reason") or "aktualizacja zablokowana")
        logger.notify("Aktualizacja: zablokowana: %s", reason)
        return _fail(reason, info, blocked=True)

    method = str(info.get("method") or "zip")
    logger.notify("Aktualizacja: start (%s)", "git pull" if method == "git" else "ZIP")
    try:
        if method == "git":
            new_hash = _apply_git_pull(project)
        else:
            new_hash = _apply_zip(project, remote_s)
        logger.notify("Aktualizacja: pobrano")
        logger.notify("Aktualizacja: podmieniono")
        logger.notify("Aktualizacja: restart")
        shown = short_hash(new_hash or remote_s)
        return {
            "ok": True,
            "updated": True,
            "same": False,
            "blocked": False,
            "message": f"Zaktualizowano do {shown}. Restartuję panel…",
            "local": local_s,
            "remote": shown,
            "method": method,
        }
    except Exception as exc:
        reason = str(exc) or "aktualizacja nieudana"
        logger.error("Aktualizacja: błąd: %s", reason)
        return _fail(reason, info)


def _fail(reason: str, info: dict[str, Any], *, blocked: bool = False) -> dict[str, Any]:
    return {
        "ok": False,
        "updated": False,
        "same": bool(info.get("same")),
        "blocked": blocked or bool(info.get("blocked")),
        "message": reason,
        "local": short_hash(str(info.get("local") or "")),
        "remote": short_hash(str(info.get("remote") or "")),
        "method": str(info.get("method") or ""),
        "reason": reason,
    }


def _inspect_update(project: Path) -> dict[str, Any]:
    local = _local_commit(project)
    try:
        remote = fetch_github_main_sha()
    except Exception as exc:
        return {
            "ok": False,
            "check_ok": False,
            "can_update": False,
            "same": False,
            "blocked": False,
            "local": local,
            "remote": "",
            "local_short": short_hash(local),
            "remote_short": "brak",
            "method": "",
            "reason": str(exc) or "brak połączenia z GitHubem",
            "message": str(exc) or "brak połączenia z GitHubem",
        }

    same = bool(local) and bool(remote) and local.lower() == remote.lower()
    blocked = False
    reason = ""
    method = "zip"
    if _is_git_repo(project):
        method = "git"
        try:
            reason = git_block_reason(project)
        except Exception as exc:
            return {
                "ok": False,
                "check_ok": False,
                "can_update": False,
                "same": False,
                "blocked": False,
                "local": local,
                "remote": remote,
                "local_short": short_hash(local),
                "remote_short": short_hash(remote),
                "method": method,
                "reason": str(exc) or "nie udało się sprawdzić gita",
                "message": str(exc) or "nie udało się sprawdzić gita",
            }
        blocked = bool(reason)
    if same:
        message = "Masz najnowszą wersję"
        can_update = False
    elif blocked:
        message = reason
        can_update = False
    else:
        message = f"masz {short_hash(local)}, na GitHubie jest {short_hash(remote)}"
        can_update = True
    return {
        "ok": True,
        "check_ok": True,
        "can_update": can_update,
        "same": same,
        "blocked": blocked,
        "local": local,
        "remote": remote,
        "local_short": short_hash(local),
        "remote_short": short_hash(remote),
        "method": method,
        "reason": reason,
        "message": message,
    }


def fetch_github_main_sha() -> str:
    """Hash commita main na GitHubie. Najpierw API, potem git ls-remote."""
    api_error = ""
    try:
        return _fetch_github_api_sha()
    except Exception as exc:
        api_error = str(exc) or "GitHub API niedostępne"
    try:
        return _fetch_ls_remote_sha()
    except Exception:
        raise RuntimeError(api_error) from None


def git_block_reason(project: Path) -> str:
    """Pusty tekst = repo czyste. Inaczej powód blokady po polsku."""
    dirty_n = _git_dirty_count(project)
    ahead_n = _git_unpushed_count(project)
    parts: list[str] = []
    if dirty_n == 1:
        parts.append("1 zmieniony plik")
    elif dirty_n > 1:
        parts.append(f"{dirty_n} zmienione pliki")
    if ahead_n == 1:
        parts.append("1 niewypchnięty commit")
    elif ahead_n > 1:
        parts.append(f"{ahead_n} niewypchnięte commity")
    return ", ".join(parts)


def _is_git_repo(project: Path) -> bool:
    git_path = project / ".git"
    if not git_path.exists():
        return False
    code, out, _err = _git(project, ["rev-parse", "--is-inside-work-tree"])
    return code == 0 and out.strip() == "true"


def _local_commit(project: Path) -> str:
    if not _is_git_repo(project):
        return ""
    code, out, _err = _git(project, ["rev-parse", "HEAD"])
    if code != 0:
        return ""
    return out.strip()


def _git_dirty_count(project: Path) -> int:
    code, out, err = _git(project, ["status", "--porcelain"])
    if code != 0:
        raise RuntimeError(err.strip() or "git status nieudany")
    lines = [line for line in out.splitlines() if line.strip()]
    return len(lines)


def _git_unpushed_count(project: Path) -> int:
    code, out, _err = _git(project, ["rev-parse", "--verify", "origin/main"])
    if code == 0:
        rng = "origin/main..HEAD"
    else:
        code_u, _out_u, _err_u = _git(project, ["rev-parse", "--abbrev-ref", "@{u}"])
        if code_u != 0:
            code_h, out_h, _err_h = _git(project, ["rev-list", "--count", "HEAD"])
            if code_h != 0:
                return 0
            try:
                return int(out_h.strip() or "0")
            except ValueError:
                return 0
        rng = "@{u}..HEAD"
    code_c, out_c, err_c = _git(project, ["rev-list", "--count", rng])
    if code_c != 0:
        raise RuntimeError(err_c.strip() or "nie udało się policzyć niewypchniętych commitów")
    try:
        return int(out_c.strip() or "0")
    except ValueError:
        return 0


def _apply_git_pull(project: Path) -> str:
    code, out, err = _git(
        project,
        ["pull", "--ff-only", "origin", "main"],
        timeout=_TIMEOUT_S,
    )
    if code != 0:
        detail = (err or out).strip() or "git pull nieudany"
        raise RuntimeError(detail)
    return _local_commit(project)


def _apply_zip(project: Path, remote_short: str) -> str:
    tmp = Path(tempfile.mkdtemp(prefix="ogamebot-update-"))
    zip_path = tmp / "main.zip"
    extract_dir = tmp / "src"
    try:
        _download_zip(zip_path)
        root = _extract_zip(zip_path, extract_dir)
        copied = _copy_tree(root, project)
        logger.info("aktualizacja: podmieniono %s plików z GitHuba", copied)
        return remote_short
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _download_zip(dest: Path) -> None:
    req = urllib.request.Request(
        ZIP_URL,
        headers={"User-Agent": "OGameBOT-updater"},
    )
    try:
        with urllib.request.urlopen(req, timeout=_TIMEOUT_S) as resp:
            dest.write_bytes(resp.read())
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"GitHub HTTP {exc.code}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"brak połączenia z GitHubem ({exc.reason})") from exc
    if not dest.is_file() or dest.stat().st_size < 100:
        raise RuntimeError("pobrany ZIP jest pusty")


def _extract_zip(zip_path: Path, extract_dir: Path) -> Path:
    extract_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path) as zf:
        _safe_extract(zf, extract_dir)
    kids = [p for p in extract_dir.iterdir() if p.name not in (".", "..")]
    if len(kids) == 1 and kids[0].is_dir():
        return kids[0]
    return extract_dir


def _safe_extract(zf: zipfile.ZipFile, dest: Path) -> None:
    """Rozpakuj bez wyjścia poza folder temp (ochrona zip-slip)."""
    dest = dest.resolve()
    for info in zf.infolist():
        name = info.filename.replace("\\", "/")
        if name.startswith("/") or ".." in Path(name).parts:
            raise RuntimeError(f"niebezpieczna ścieżka w ZIP: {info.filename}")
        target = (dest / name).resolve()
        if dest not in target.parents and target != dest:
            raise RuntimeError(f"niebezpieczna ścieżka w ZIP: {info.filename}")
    zf.extractall(dest)


def _copy_tree(src_root: Path, dest_root: Path) -> int:
    copied = 0
    for src in src_root.rglob("*"):
        if not src.is_file():
            continue
        rel = src.relative_to(src_root).as_posix()
        if _keep_local(rel):
            continue
        dest = dest_root / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)
        copied += 1
    if copied <= 0:
        raise RuntimeError("w ZIP nie było plików do podmiany")
    return copied


def _keep_local(rel: str) -> bool:
    path = rel.replace("\\", "/").lstrip("./")
    if path in _KEEP_FILES:
        return True
    top = path.split("/", 1)[0]
    if top in _KEEP_DIRS:
        return True
    if path.endswith(".pyc") or "/__pycache__/" in f"/{path}/":
        return True
    return False


def _fetch_github_api_sha() -> str:
    req = urllib.request.Request(
        GITHUB_API_COMMIT,
        headers={
            "User-Agent": "OGameBOT-updater",
            "Accept": "application/vnd.github+json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=_TIMEOUT_S) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        if exc.code in (403, 429):
            raise RuntimeError("limit GitHuba") from exc
        raise RuntimeError(f"GitHub HTTP {exc.code}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"brak połączenia z GitHubem ({exc.reason})") from exc
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RuntimeError("GitHub zwrócił zły JSON") from exc
    sha = str((data or {}).get("sha") or "").strip()
    if len(sha) < 7:
        raise RuntimeError("GitHub nie podał wersji main")
    return sha


def _fetch_ls_remote_sha() -> str:
    proc = subprocess.run(
        ["git", "ls-remote", GITHUB_GIT_URL, "refs/heads/main"],
        capture_output=True,
        text=True,
        timeout=_TIMEOUT_S,
        check=False,
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip() or "git ls-remote nieudany"
        raise RuntimeError(detail)
    line = (proc.stdout or "").strip().splitlines()
    if not line:
        raise RuntimeError("GitHub nie podał wersji main")
    sha = line[0].split()[0].strip()
    if len(sha) < 7:
        raise RuntimeError("GitHub nie podał wersji main")
    return sha


def _git(
    project: Path,
    args: list[str],
    *,
    timeout: float = _GIT_TIMEOUT_S,
) -> tuple[int, str, str]:
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(project),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError as exc:
        raise RuntimeError("brak programu git") from exc
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("git nie odpowiedział na czas") from exc
    return int(proc.returncode), proc.stdout or "", proc.stderr or ""
