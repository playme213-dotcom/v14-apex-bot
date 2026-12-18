"""The one-shot updater compares its embedded manifest and hot-swaps files."""
from __future__ import annotations

import hashlib
import io
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from live import updater  # noqa: E402


class Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _opener(files: dict[str, bytes]):
    def open_request(request, timeout=0):
        suffix = request.full_url.split("/main/", 1)[-1]
        if suffix not in files:
            raise FileNotFoundError(suffix)
        return Response(files[suffix])
    return open_request


def _release(engine: bytes = b"ENGINE = 'new'\n") -> dict[str, bytes]:
    files = {}
    rule_files = {"live/strategy_pool.py", "for_improvement/slot_engine.py"}
    for name in updater.FILES:
        if name in rule_files:
            files[name] = (ROOT / name).read_bytes()
        elif name.endswith(".py"):
            files[name] = f"VALUE = {name!r}\n".encode()
        else:
            files[name] = f"placeholder {name}\n".encode()
    files["live/slot_engine.py"] = engine
    return files


def _install(monkeypatch, files: dict[str, bytes]) -> None:
    monkeypatch.setattr(updater, "FILES", {
        name: hashlib.sha256(payload).hexdigest()
        for name, payload in files.items()
    })


def test_version_is_embedded_in_updater() -> None:
    text = (ROOT / "live" / "updater.py").read_text(encoding="utf-8")
    assert 'VERSION = "' in text
    assert updater.current_version().startswith("v")


def test_release_download_prefers_github_contents_api(monkeypatch) -> None:
    import base64
    import json

    seen = []

    def fake_fetch(url, opener=None):
        seen.append(url)
        return json.dumps({
            "encoding": "base64",
            "content": base64.b64encode(b"fresh payload").decode(),
        }).encode()

    monkeypatch.setattr(updater, "fetch_bytes", fake_fetch)
    payload = updater.fetch_release_bytes("VERSION")
    assert payload == b"fresh payload"
    assert "api.github.com/repos/" in seen[0]
    assert "VERSION" in seen[0] and "ref=main" in seen[0]


def test_updater_downloads_only_changed_files_and_hot_swaps(
        tmp_path: Path, monkeypatch) -> None:
    files = _release(engine=(b"ENGINE = 'new'\n"
                             b"_shared_slot_book = True\n"
                             b"def long_short_conflict(direction):\n"
                             b"    return False\n"))
    _install(monkeypatch, files)
    (tmp_path / "VERSION").write_text("v98.0.0\n", encoding="utf-8")
    target = tmp_path / "live" / "slot_engine.py"
    target.parent.mkdir()
    target.write_text("ENGINE = 'old'\n", encoding="utf-8")
    result = updater.apply_update(tmp_path, "https://example.test/main/",
                                  opener=_opener(files))
    assert result["updated"], result["error"]
    assert "live/slot_engine.py" in result["files"]
    assert not any(name.endswith((".pyc", ".pyo")) for name in result["files"])
    assert "__pycache__" not in result["files"]
    assert target.read_text(encoding="utf-8").startswith("ENGINE = 'new'")
    assert (tmp_path / "VERSION").read_text(encoding="utf-8").strip() == updater.VERSION


def test_updater_declares_board_runtime_dependencies() -> None:
    assert updater.REQUIRED_MODULES["rich"] == "rich"
    assert updater.REQUIRED_MODULES["textual"] == "textual"


def test_legacy_supervisor_hands_off_to_resident_watcher() -> None:
    live = (ROOT / "live" / "start_bot.py").read_text(encoding="utf-8")
    root = (ROOT / "start_bot.py").read_text(encoding="utf-8")
    for source in (live, root):
        assert "V14_LAUNCHER_HANDOFF" in source
        assert "live/start.py" in source or 'os.path.join(SCRIPT_DIR, "start.py")' in source
        assert "os.execv" in source


def test_default_launch_is_textual_with_ansi_fallback() -> None:
    root = (ROOT / "start_bot.py").read_text(encoding="utf-8")
    live = (ROOT / "live" / "start_bot.py").read_text(encoding="utf-8")
    watcher = (ROOT / "live" / "start.py").read_text(encoding="utf-8")
    assert "V14_ANSI_CONSOLE" in root
    assert "V14_HEADLESS" in root
    assert '"--supervisor-only"' in root
    assert '"--supervisor-only"' in live
    assert "V14_HEADLESS" in watcher


def test_supervisor_resumes_saved_live_mode_and_credentials(monkeypatch) -> None:
    """An updater restart must not silently downgrade LIVE to paper."""
    import start_bot
    from live import start_bot as live_start_bot

    monkeypatch.setenv("DRY_RUN", "false")
    monkeypatch.setenv("AUTO_LIVE", "true")
    monkeypatch.setenv("GATE_API_KEY", "saved-key")
    monkeypatch.setenv("GATE_API_SECRET", "saved-secret")
    for launcher in (start_bot, live_start_bot):
        assert launcher._saved_runtime_mode(default_dry=True) == (
            False, "saved-key", "saved-secret")

    monkeypatch.setenv("DRY_RUN", "true")
    for launcher in (start_bot, live_start_bot):
        assert launcher._saved_runtime_mode(default_dry=False) == (
            True, "saved-key", "saved-secret")


def test_supervisor_only_start_uses_persisted_credentials(monkeypatch) -> None:
    import start_bot

    captured = {}

    class FakeSupervisor:
        def __init__(self, dry_run, api_key, api_secret):
            captured.update(dry_run=dry_run, api_key=api_key,
                            api_secret=api_secret)

        def run(self):
            captured["ran"] = True

    monkeypatch.setattr(start_bot, "BotSupervisor", FakeSupervisor)
    monkeypatch.setattr(start_bot, "prepare_strategy_launch", lambda: True)
    monkeypatch.setattr(start_bot.sys, "argv", ["start_bot.py", "--supervisor-only"])
    monkeypatch.setenv("DRY_RUN", "false")
    monkeypatch.setenv("GATE_API_KEY", "saved-key")
    monkeypatch.setenv("GATE_API_SECRET", "saved-secret")
    start_bot.main()
    assert captured == {
        "dry_run": False, "api_key": "saved-key",
        "api_secret": "saved-secret", "ran": True,
    }


def test_connect_keeps_engine_separate_from_textual_board() -> None:
    text = (ROOT / "connect.sh").read_text(encoding="utf-8")
    assert "tmux new-session -d -s v14engine" in text
    assert "tmux new-session -d -s v14bot" in text
    assert "V14_HEADLESS=1" in text
    assert "v14_board.py" in text


def test_unchanged_release_converges_without_retrying(tmp_path: Path,
                                                      monkeypatch) -> None:
    files = _release()
    _install(monkeypatch, files)
    for name, payload in files.items():
        destination = tmp_path / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(payload)
    result = updater.apply_update(tmp_path, "https://example.test/main/",
                                  opener=_opener(files))
    assert not result["updated"] and not result["error"]
    # Nothing was downloaded, so the release stamp must stay untouched; only a
    # real hot swap is allowed to advance VERSION/MANIFEST.
    assert (tmp_path / "VERSION").read_text().strip() == files["VERSION"].decode().strip()


def test_hash_mismatch_aborts_before_hot_swap(tmp_path: Path,
                                              monkeypatch) -> None:
    files = _release(engine=b"ENGINE = 'good'\n")
    _install(monkeypatch, files)
    sent = dict(files)
    sent["live/slot_engine.py"] = b"ENGINE = 'tampered'\n"
    target = tmp_path / "live" / "slot_engine.py"
    target.parent.mkdir()
    target.write_text("ENGINE = 'original'\n", encoding="utf-8")
    result = updater.apply_update(tmp_path, "https://example.test/main/",
                                  opener=_opener(sent))
    assert not result["updated"]
    assert "hash mismatch" in result["error"]
    assert target.read_text(encoding="utf-8") == "ENGINE = 'original'\n"


def test_broken_release_is_rejected_before_swap(tmp_path: Path,
                                                monkeypatch) -> None:
    files = _release(engine=b"def broken(:\n")
    _install(monkeypatch, files)
    target = tmp_path / "live" / "slot_engine.py"
    target.parent.mkdir()
    target.write_text("ENGINE = 'original'\n", encoding="utf-8")
    result = updater.apply_update(tmp_path, "https://example.test/main/",
                                  opener=_opener(files))
    assert not result["updated"]
    assert "syntax check failed" in result["error"]
    assert target.read_text(encoding="utf-8") == "ENGINE = 'original'\n"


def test_hot_swap_preserves_operator_selection(tmp_path: Path) -> None:
    staging = tmp_path / "staging"
    target = tmp_path / "target"
    for root in (staging, target):
        (root / "strategy_pool").mkdir(parents=True)
        (root / "live" / "strategy_pool").mkdir(parents=True)
    (staging / "strategy_pool" / "selection.json").write_text("remote\n")
    (target / "strategy_pool" / "selection.json").write_text("live\n")
    (staging / "live" / "strategy_pool" / "selection.json").write_text("remote\n")
    (target / "live" / "strategy_pool" / "selection.json").write_text("live\n")
    updater.hot_swap(staging, target)
    assert (target / "strategy_pool" / "selection.json").read_text() == "live\n"
    assert (target / "live" / "strategy_pool" / "selection.json").read_text() == "live\n"


def test_hot_swap_never_copies_compiled_bytecode(tmp_path: Path) -> None:
    staging = tmp_path / "staging"
    target = tmp_path / "target"
    cache = staging / "live" / "__pycache__"
    cache.mkdir(parents=True)
    (staging / "live" / "module.py").write_text("VALUE = 1\n", encoding="utf-8")
    (cache / "module.cpython-312.pyc").write_bytes(b"bytecode")
    (staging / "loose.pyc").write_bytes(b"bytecode")
    updater.hot_swap(staging, target)
    assert (target / "live" / "module.py").is_file()
    assert not (target / "live" / "__pycache__").exists()
    assert not (target / "loose.pyc").exists()


def test_release_rules_validate_slot_book_and_strategy_cap() -> None:
    rules = updater.validate_release_rules(ROOT)
    assert rules["strategy_cap"] == 15
    assert rules["base_slots"] == 3
    assert rules["shared_slots"] is True
    assert rules["tier_counts"] == {1: 1, 2: 1, 5: 1}
    assert rules["slot_classes"] == ["HIGH", "NORMAL", "RISKY"]


def test_release_rules_reject_a_stale_slot_book(tmp_path: Path) -> None:
    import shutil
    shutil.copytree(ROOT / "live", tmp_path / "live",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    (tmp_path / "for_improvement").mkdir()
    base = (ROOT / "for_improvement" / "slot_engine.py").read_text(encoding="utf-8")
    base = base.replace("(3, 5, gov_ceil, 1.0 / 3.0, \"RISKY\"),", "")
    (tmp_path / "for_improvement" / "slot_engine.py").write_text(
        base, encoding="utf-8")
    try:
        updater.validate_release_rules(tmp_path)
    except ValueError as exc:
        assert "base slots" in str(exc)
    else:
        raise AssertionError("stale slot book was accepted")


def test_rule_breaking_release_is_rejected_before_swap(
        tmp_path: Path, monkeypatch) -> None:
    files = _release(engine=(b"ENGINE = 'new'\n"
                             b"_shared_slot_book = True\n"
                             b"def long_short_conflict(direction):\n"
                             b"    return False\n"))
    pool = (ROOT / "live" / "strategy_pool.py").read_text(encoding="utf-8")
    files["live/strategy_pool.py"] = pool.replace(
        "MAX_ENABLED_STRATEGIES = 15", "MAX_ENABLED_STRATEGIES = 16",
        1).encode()
    _install(monkeypatch, files)
    target = tmp_path / "live" / "slot_engine.py"
    target.parent.mkdir()
    target.write_text("ENGINE = 'original'\n", encoding="utf-8")
    result = updater.apply_update(tmp_path, "https://example.test/main/",
                                  opener=_opener(files))
    assert not result["updated"]
    assert "strategy cap must be 15" in result["error"]
    assert target.read_text(encoding="utf-8") == "ENGINE = 'original'\n"
    assert not (tmp_path / "live" / "strategy_pool.py").exists()


def test_connect_validates_strategy_cap_and_slot_book() -> None:
    text = (ROOT / "connect.sh").read_text(encoding="utf-8")
    assert "MAX_ENABLED_STRATEGIES" in text
    assert "slot book mismatch" in text
    assert "expected = {1: 1, 2: 1, 3: 1, 4: 1, 5: 1}" in text
    assert "expected_budgets = {1: 30.0, 2: 25.0, 3: 20.0, 4: 15.0, 5: 10.0}" in text
    assert "tier budget mismatch" in text


def test_start_py_uses_a_temporary_one_shot_updater() -> None:
    text = (ROOT / "live" / "start.py").read_text(encoding="utf-8")
    assert "mkstemp" in text
    assert "runner.unlink" in text
    assert "fetch_remote_updater" in text
    assert '"--quiet"' in text
    assert "stdout=subprocess.DEVNULL" in text


def test_start_py_reads_remote_manifest_and_detects_drift() -> None:
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "live_start_manifest_test", ROOT / "live" / "start.py")
    start = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(start)
    source = ('VERSION = "v99.0.0"\n'
              'FILES: dict[str, str] = {"a.txt": "abc", '
              '"../escape.txt": "bad"}\n')
    manifest = start.embedded_manifest(source)
    assert manifest == {"a.txt": "abc"}
    original = start.ROOT_DIR
    start.ROOT_DIR = ROOT
    try:
        assert "for_improvement/slot_engine.py" not in start.drifted_files(
            {name: updater.FILES[name]
             for name in ("for_improvement/slot_engine.py",)})
        assert start.drifted_files({"for_improvement/slot_engine.py": "0"})
    finally:
        start.ROOT_DIR = original


def test_start_py_reads_github_contents_before_cached_raw_url() -> None:
    text = (ROOT / "live" / "start.py").read_text(encoding="utf-8")
    assert "api.github.com/repos/" in text
    assert '?ref=main' in text
    assert "base64.b64decode" in text
    assert "contents API:" in text
    assert "raw:" in text


def test_connect_launcher_restarts_instead_of_reattaching() -> None:
    text = (ROOT / "connect.sh").read_text(encoding="utf-8")
    assert "tmux new -A -s v14bot" not in text
    assert "restart_remote_bot" in text
    assert "tmux kill-session -t v14bot" in text


def test_one_shot_runner_is_deleted_even_when_patching(tmp_path: Path) -> None:
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "live_start_test", ROOT / "live" / "start.py")
    start = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(start)
    seen = {}

    def fake_run(command, **kwargs):
        runner = Path(command[1])
        seen["path"] = runner
        seen["exists_during_run"] = runner.exists()
        seen["env_log"] = kwargs["env"].get("LOG_DIR")
        return type("Result", (), {"returncode": 0})()

    original_run = start.subprocess.run
    start.subprocess.run = fake_run
    try:
        code = start.run_one_shot_updater("VERSION = 'v99.0.0'\n")
    finally:
        start.subprocess.run = original_run
    assert code == 0
    assert seen["exists_during_run"]
    assert not seen["path"].exists()
    assert seen["env_log"] == str(start.LOG_DIR)
