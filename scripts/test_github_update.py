"""Aktualizacja z GitHuba: check, blokada gita, ZIP — tylko katalog tymczasowy."""

from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.bot.core.state.settings import PROJECT_DIR, begin_test_settings

begin_test_settings()

from backend.bot.log.logger import begin_test_logs, current_log_dir

begin_test_logs()

from backend.web import github_update as upd

LIVE_ROOT = Path(PROJECT_DIR).resolve()
LIVE_LOGS = LIVE_ROOT / "logs"
LIVE_UI = LIVE_LOGS / "ui.log"
LIVE_BOT = LIVE_LOGS / "bot.log"
LIVE_ERR = LIVE_LOGS / "errors.log"


def _live_stamp(path: Path) -> tuple[int, int]:
    if not path.is_file():
        return (0, 0)
    st = path.stat()
    return (int(st.st_mtime_ns), int(st.st_size))


LIVE_BEFORE = {
    "ui": _live_stamp(LIVE_UI),
    "bot": _live_stamp(LIVE_BOT),
    "err": _live_stamp(LIVE_ERR),
}


def _assert_temp(folder: Path) -> None:
    resolved = folder.resolve()
    assert resolved != LIVE_ROOT, "test nie może ruszać żywego folderu bota"
    assert LIVE_ROOT not in resolved.parents, "test nie może ruszać żywego folderu bota"


def _git(cwd: Path, args: list[str]) -> None:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise AssertionError(f"git {args} → {proc.stderr or proc.stdout}")


def _init_repo_with_origin(folder: Path) -> str:
    _assert_temp(folder)
    bare = Path(tempfile.mkdtemp(prefix="ogame-upd-bare-"))
    _git(bare, ["init", "--bare"])
    _git(folder, ["init"])
    _git(folder, ["config", "user.email", "test@example.com"])
    _git(folder, ["config", "user.name", "Test"])
    _git(folder, ["checkout", "-b", "main"])
    (folder / "hello.txt").write_text("v1\n", encoding="utf-8")
    _git(folder, ["add", "hello.txt"])
    _git(folder, ["commit", "-m", "start"])
    _git(folder, ["remote", "add", "origin", str(bare)])
    _git(folder, ["push", "-u", "origin", "main"])
    code, out, err = upd._git(folder, ["rev-parse", "HEAD"])
    assert code == 0, err
    return out.strip()


def test_same_version_no_update() -> None:
    folder = Path(tempfile.mkdtemp(prefix="ogame-upd-same-"))
    _assert_temp(folder)
    sha = _init_repo_with_origin(folder)
    marker = folder / "hello.txt"
    before = marker.read_text(encoding="utf-8")
    called = {"pull": 0, "zip": 0}

    def fake_sha() -> str:
        return sha

    def fake_pull(project: Path) -> str:
        called["pull"] += 1
        (project / "hello.txt").write_text("pulled\n", encoding="utf-8")
        return sha

    def fake_zip(project: Path, remote_short: str) -> str:
        called["zip"] += 1
        (project / "hello.txt").write_text("zip\n", encoding="utf-8")
        return remote_short

    old_sha = upd.fetch_github_main_sha
    old_pull = upd._apply_git_pull
    old_zip = upd._apply_zip
    upd.fetch_github_main_sha = fake_sha
    upd._apply_git_pull = fake_pull
    upd._apply_zip = fake_zip
    try:
        info = upd.check_github_update(folder)
        assert info.get("same") is True, info
        assert info.get("can_update") is False, info
        result = upd.apply_github_update(folder)
        assert result.get("updated") is False, result
        assert result.get("same") is True, result
        assert called["pull"] == 0 and called["zip"] == 0, called
        assert marker.read_text(encoding="utf-8") == before
    finally:
        upd.fetch_github_main_sha = old_sha
        upd._apply_git_pull = old_pull
        upd._apply_zip = old_zip


def test_dirty_repo_blocked() -> None:
    folder = Path(tempfile.mkdtemp(prefix="ogame-upd-dirty-"))
    sha = _init_repo_with_origin(folder)
    (folder / "hello.txt").write_text("brudne\n", encoding="utf-8")
    called = {"n": 0}

    def fake_sha() -> str:
        return "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"

    def boom(*_a, **_k):
        called["n"] += 1
        raise AssertionError("nie wolno aktualizować brudnego repo")

    old_sha = upd.fetch_github_main_sha
    old_pull = upd._apply_git_pull
    old_zip = upd._apply_zip
    upd.fetch_github_main_sha = fake_sha
    upd._apply_git_pull = boom
    upd._apply_zip = boom
    try:
        info = upd.check_github_update(folder)
        assert info.get("blocked") is True, info
        assert "zmienion" in str(info.get("reason") or ""), info
        result = upd.apply_github_update(folder)
        assert result.get("ok") is False, result
        assert result.get("blocked") is True, result
        assert called["n"] == 0, called
        assert (folder / "hello.txt").read_text(encoding="utf-8") == "brudne\n"
        assert sha
    finally:
        upd.fetch_github_main_sha = old_sha
        upd._apply_git_pull = old_pull
        upd._apply_zip = old_zip


def test_unpushed_commit_blocked() -> None:
    folder = Path(tempfile.mkdtemp(prefix="ogame-upd-ahead-"))
    _init_repo_with_origin(folder)
    (folder / "hello.txt").write_text("v2\n", encoding="utf-8")
    _git(folder, ["add", "hello.txt"])
    _git(folder, ["commit", "-m", "lokalny"])
    called = {"n": 0}

    def fake_sha() -> str:
        return "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"

    def boom(*_a, **_k):
        called["n"] += 1
        raise AssertionError("nie wolno aktualizować przy niewypchniętym commicie")

    old_sha = upd.fetch_github_main_sha
    old_pull = upd._apply_git_pull
    old_zip = upd._apply_zip
    upd.fetch_github_main_sha = fake_sha
    upd._apply_git_pull = boom
    upd._apply_zip = boom
    try:
        info = upd.check_github_update(folder)
        assert info.get("blocked") is True, info
        assert "niewypchnięty commit" in str(info.get("reason") or ""), info
        result = upd.apply_github_update(folder)
        assert result.get("blocked") is True, result
        assert called["n"] == 0, called
        assert (folder / "hello.txt").read_text(encoding="utf-8") == "v2\n"
    finally:
        upd.fetch_github_main_sha = old_sha
        upd._apply_git_pull = old_pull
        upd._apply_zip = old_zip


def test_clean_repo_uses_git_pull() -> None:
    folder = Path(tempfile.mkdtemp(prefix="ogame-upd-pull-"))
    _init_repo_with_origin(folder)
    called = {"pull": 0, "zip": 0}
    remote = "cccccccccccccccccccccccccccccccccccccccc"

    def fake_sha() -> str:
        return remote

    def fake_pull(project: Path) -> str:
        called["pull"] += 1
        (project / "pulled.txt").write_text("ok\n", encoding="utf-8")
        return remote

    def fake_zip(project: Path, remote_short: str) -> str:
        called["zip"] += 1
        raise AssertionError("czyste repo ma iść ścieżką git pull")

    old_sha = upd.fetch_github_main_sha
    old_pull = upd._apply_git_pull
    old_zip = upd._apply_zip
    upd.fetch_github_main_sha = fake_sha
    upd._apply_git_pull = fake_pull
    upd._apply_zip = fake_zip
    try:
        info = upd.check_github_update(folder)
        assert info.get("can_update") is True, info
        assert info.get("method") == "git", info
        result = upd.apply_github_update(folder)
        assert result.get("ok") is True, result
        assert result.get("method") == "git", result
        assert called["pull"] == 1 and called["zip"] == 0, called
        assert (folder / "pulled.txt").is_file()
    finally:
        upd.fetch_github_main_sha = old_sha
        upd._apply_git_pull = old_pull
        upd._apply_zip = old_zip


def test_no_git_uses_zip() -> None:
    folder = Path(tempfile.mkdtemp(prefix="ogame-upd-zip-"))
    _assert_temp(folder)
    (folder / "hello.txt").write_text("stare\n", encoding="utf-8")
    called = {"pull": 0, "zip": 0}
    remote = "dddddddddddddddddddddddddddddddddddddddd"

    def fake_sha() -> str:
        return remote

    def fake_pull(project: Path) -> str:
        called["pull"] += 1
        raise AssertionError("bez gita nie wolno robić git pull")

    def fake_zip(project: Path, remote_short: str) -> str:
        called["zip"] += 1
        (project / "hello.txt").write_text("nowe\n", encoding="utf-8")
        return remote_short

    old_sha = upd.fetch_github_main_sha
    old_pull = upd._apply_git_pull
    old_zip = upd._apply_zip
    upd.fetch_github_main_sha = fake_sha
    upd._apply_git_pull = fake_pull
    upd._apply_zip = fake_zip
    try:
        info = upd.check_github_update(folder)
        assert info.get("method") == "zip", info
        assert info.get("can_update") is True, info
        result = upd.apply_github_update(folder)
        assert result.get("ok") is True, result
        assert result.get("method") == "zip", result
        assert called["zip"] == 1 and called["pull"] == 0, called
        assert (folder / "hello.txt").read_text(encoding="utf-8") == "nowe\n"
    finally:
        upd.fetch_github_main_sha = old_sha
        upd._apply_git_pull = old_pull
        upd._apply_zip = old_zip


def test_network_error_changes_nothing() -> None:
    folder = Path(tempfile.mkdtemp(prefix="ogame-upd-net-"))
    _assert_temp(folder)
    marker = folder / "hello.txt"
    marker.write_text("zostaje\n", encoding="utf-8")
    called = {"n": 0}

    def fake_sha() -> str:
        raise RuntimeError("brak połączenia z GitHubem (timed out)")

    def boom(*_a, **_k):
        called["n"] += 1
        raise AssertionError("przy błędzie sieci nic nie podmieniamy")

    old_sha = upd.fetch_github_main_sha
    old_pull = upd._apply_git_pull
    old_zip = upd._apply_zip
    upd.fetch_github_main_sha = fake_sha
    upd._apply_git_pull = boom
    upd._apply_zip = boom
    try:
        info = upd.check_github_update(folder)
        assert info.get("check_ok") is False, info
        assert "brak połączenia" in str(info.get("reason") or ""), info
        result = upd.apply_github_update(folder)
        assert result.get("ok") is False, result
        assert called["n"] == 0, called
        assert marker.read_text(encoding="utf-8") == "zostaje\n"
    finally:
        upd.fetch_github_main_sha = old_sha
        upd._apply_git_pull = old_pull
        upd._apply_zip = old_zip


def test_logs_stay_in_temp() -> None:
    log_dir = current_log_dir().resolve()
    assert log_dir != LIVE_LOGS.resolve()
    ui = log_dir / "ui.log"
    assert ui.is_file(), "brak ui.log w katalogu testu"
    text = ui.read_text(encoding="utf-8")
    assert "Aktualizacja: sprawdzenie" in text, text
    # bot.log na żywo rośnie, bo bot działa — test nie może dopisać ui.log.
    assert _live_stamp(LIVE_UI) == LIVE_BEFORE["ui"], (_live_stamp(LIVE_UI), LIVE_BEFORE["ui"])
    live_ui = LIVE_UI.read_text(encoding="utf-8", errors="replace") if LIVE_UI.is_file() else ""
    assert "Aktualizacja: start (git pull)" not in live_ui
    assert "Aktualizacja: start (ZIP)" not in live_ui


if __name__ == "__main__":
    test_same_version_no_update()
    test_dirty_repo_blocked()
    test_unpushed_commit_blocked()
    test_clean_repo_uses_git_pull()
    test_no_git_uses_zip()
    test_network_error_changes_nothing()
    test_logs_stay_in_temp()
    print("test_github_update: OK")
