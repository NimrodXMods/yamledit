"""Post-write hooks: when they fire, what they receive, and how they fail."""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import REPO_ROOT, TEMPLATES
from yamledit import config as config_mod

FIXTURES = Path(__file__).resolve().parent / "hook_fixtures"
RECORDER = FIXTURES / "record.py"


@pytest.fixture(autouse=True)
def isolate(monkeypatch):
    for name in (
        config_mod.ENV_CONFIG,
        config_mod.ENV_NO_CONFIG,
        config_mod.ENV_NO_HOOK,
        config_mod.ENV_SHOW_CONFIG,
        "YAMLEDIT_HOOK",
    ):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    """A directory with a document, a config, and a place to record hook calls."""
    document = tmp_path / "c.yaml"
    shutil.copy(TEMPLATES / "character_template.yaml", document)
    record = tmp_path / "record.json"
    monkeypatch.setenv("RECORD_TO", str(record))

    def configure(body):
        path = tmp_path / "yamledit.yaml"
        path.write_text(body, encoding="utf-8")
        monkeypatch.setenv(config_mod.ENV_CONFIG, str(path))
        return path

    workspace = type("Workspace", (), {})()
    workspace.dir = tmp_path
    workspace.document = document
    workspace.record = record
    workspace.configure = configure
    workspace.recorded = lambda: json.loads(record.read_text(encoding="utf-8"))
    return workspace


def recorder_config(extra=""):
    return "hook:\n  command: [{}, {}]\n{}".format(
        json.dumps(sys.executable), json.dumps(str(RECORDER)), extra
    )


def test_hook_runs_after_an_edit(workspace, run):
    workspace.configure(recorder_config())
    assert run(workspace.document, script="xp -> +1\n") == 0
    assert workspace.record.exists()


def test_hook_runs_after_a_delete(workspace, run):
    workspace.configure(recorder_config())
    assert run(workspace.document, script="notes -> !delete\n") == 0
    assert workspace.record.exists()


def test_hook_does_not_run_on_get(workspace, run):
    workspace.configure(recorder_config())
    assert run(workspace.document, script="xp -> ?\n") == 0
    assert not workspace.record.exists()


def test_hook_does_not_run_on_dry_run(workspace, run):
    workspace.configure(recorder_config())
    assert run(workspace.document, "--dry-run", script="xp -> +1\n") == 0
    assert not workspace.record.exists()


def test_hook_does_not_run_on_a_failed_batch(workspace, run):
    workspace.configure(recorder_config())
    assert run(workspace.document, script="xp -> +1\nno.such.path -> 1\n") == 1
    assert not workspace.record.exists()


def test_hook_receives_path_env_and_json(workspace, run):
    workspace.configure(recorder_config())
    run(workspace.document, script="xp -> +1\nhp.current -> -4\n")
    seen = workspace.recorded()

    assert seen["argv"] == [str(workspace.document)]
    assert seen["env"]["YAMLEDIT_FILE"] == str(workspace.document.resolve())
    assert seen["env"]["YAMLEDIT_PATHS"].splitlines() == ["xp", "hp.current"]
    assert seen["env"]["YAMLEDIT_HOOK"] == "1"
    assert "YAMLEDIT_VERSION" in seen["env"]

    payload = json.loads(seen["stdin"])
    assert payload["ok"] is True
    assert [e["path"] for e in payload["records"]] == ["xp", "hp.current"]
    assert [e["op"] for e in payload["records"]] == ["delta", "delta"]


def test_paths_env_names_only_what_changed(workspace, run):
    """A read is not a change; a hook rebuilding a view must not see one."""
    workspace.configure(recorder_config())
    run(workspace.document, script="level -> ?\nxp -> +1\n")
    seen = workspace.recorded()
    assert seen["env"]["YAMLEDIT_PATHS"].splitlines() == ["xp"]


def test_paths_env_skips_a_listing_too(workspace, run):
    """A `??` listing is also read-only; it names nothing that changed."""
    workspace.configure(recorder_config())
    run(workspace.document, script="hp -> ??\nxp -> +1\n")
    seen = workspace.recorded()
    assert seen["env"]["YAMLEDIT_PATHS"].splitlines() == ["xp"]


def test_stdin_payload_matches_json_output(workspace, run, capsys):
    """One contract: --json previews exactly what a hook will receive."""
    workspace.configure(recorder_config())
    run(workspace.document, "--json", script="xp -> +1\n")
    printed = json.loads(capsys.readouterr().out)
    from_stdin = json.loads(workspace.recorded()["stdin"])

    printed.pop("hook", None)  # added after the payload is handed to the hook
    assert from_stdin == printed


def test_payload_carries_deltas_not_file_contents(workspace, run):
    workspace.configure(recorder_config())
    run(workspace.document, script="xp -> +1\n")
    payload = json.loads(workspace.recorded()["stdin"])
    assert set(payload["records"][0]) == {"op", "path", "old", "new", "warning"}
    assert "content" not in payload and "document" not in payload


def test_no_hook_env_suppresses(workspace, run, monkeypatch):
    workspace.configure(recorder_config())
    monkeypatch.setenv(config_mod.ENV_NO_HOOK, "1")
    assert run(workspace.document, script="xp -> +1\n") == 0
    assert not workspace.record.exists()


def test_hook_enabled_false_suppresses(workspace, run):
    workspace.configure(recorder_config("  enabled: false\n"))
    assert run(workspace.document, script="xp -> +1\n") == 0
    assert not workspace.record.exists()


def test_recursion_guard(workspace, run, monkeypatch):
    """A hook that re-invokes yamledit must not re-trigger itself."""
    workspace.configure(recorder_config())
    monkeypatch.setenv("YAMLEDIT_HOOK", "1")
    assert run(workspace.document, script="xp -> +1\n") == 0
    assert not workspace.record.exists()


def test_failing_hook_warns_but_still_exits_zero(workspace, run, capsys):
    """The write already happened; failing would invite a corrupting retry."""
    workspace.configure(
        "hook:\n  command: [{}, -c, {}]\n".format(
            json.dumps(sys.executable),
            json.dumps("import sys; sys.stderr.write('boom'); sys.exit(3)"),
        )
    )
    assert run(workspace.document, script="xp -> +1\n") == 0

    captured = capsys.readouterr()
    assert "hook exited 3" in captured.err
    assert "boom" in captured.err
    # ...and the edit is on disk regardless.
    from yamledit import yamlio

    assert yamlio.load(workspace.document)["xp"] == 1


def test_missing_hook_command_warns_but_still_exits_zero(workspace, run, capsys):
    workspace.configure("hook:\n  command: [definitely-not-a-real-program]\n")
    assert run(workspace.document, script="xp -> +1\n") == 0
    assert "not found" in capsys.readouterr().err


def test_hook_timeout_is_killed_and_warned(workspace, run, capsys):
    workspace.configure(
        "hook:\n  command: [{}, -c, {}]\n  timeout: 1\n".format(
            json.dumps(sys.executable), json.dumps("import time; time.sleep(30)")
        )
    )
    assert run(workspace.document, script="xp -> +1\n") == 0
    assert "timed out" in capsys.readouterr().err


def test_hook_ignoring_stdin_is_fine(workspace, run, capsys):
    workspace.configure(
        "hook:\n  command: [{}, -c, {}]\n".format(
            json.dumps(sys.executable), json.dumps("pass")
        )
    )
    assert run(workspace.document, script="xp -> +1\n") == 0
    assert "WARNING" not in capsys.readouterr().err


def test_hook_result_appears_in_json(workspace, run, capsys):
    workspace.configure(recorder_config())
    assert run(workspace.document, "--json", script="xp -> +1\n") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["hook"]["returncode"] == 0
    assert payload["hook"]["timed_out"] is False


def test_relative_hook_command_resolves_from_config_dir(workspace, run, monkeypatch):
    """The CWD is deliberately elsewhere; the config's directory is what counts."""
    shutil.copy(RECORDER, workspace.dir / "render.py")
    workspace.configure(
        "hook:\n  command: [{}, render.py]\n".format(json.dumps(sys.executable))
    )
    monkeypatch.chdir(REPO_ROOT)
    assert run(workspace.document, script="xp -> +1\n") == 0
    assert workspace.record.exists()


def test_string_command_is_split(workspace, run):
    workspace.configure(
        'hook:\n  command: "{} {}"\n'.format(
            sys.executable.replace("\\", "/"), str(RECORDER).replace("\\", "/")
        )
    )
    assert run(workspace.document, script="xp -> +1\n") == 0
    assert workspace.record.exists()


def test_hook_runs_once_per_invocation_not_per_edit(workspace, run):
    workspace.configure(
        "hook:\n  command: [{}, -c, {}]\n".format(
            json.dumps(sys.executable),
            json.dumps("import os;open(os.environ['RECORD_TO'], 'a').write('x')"),
        )
    )
    run(workspace.document, script="xp -> +1\nlevel -> 3\ngear -> +rope\n")
    assert workspace.record.read_text(encoding="utf-8") == "x"


def test_real_recursion_is_bounded(workspace, tmp_path):
    """End-to-end: a hook that actually calls yamledit must terminate.

    Run as a subprocess so the guard is exercised through the environment
    rather than through in-process state.
    """
    counter = tmp_path / "count.txt"
    hook = tmp_path / "hook.py"
    hook.write_text(
        "import os, subprocess, sys\n"
        "open({!r}, 'a').write('x')\n"
        "subprocess.run([sys.executable, '-m', 'yamledit', {!r}],\n"
        "               input='level -> +1\\n', text=True)\n".format(
            str(counter), str(workspace.document)
        ),
        encoding="utf-8",
    )
    workspace.configure(
        "hook:\n  command: [{}, {}]\n".format(
            json.dumps(sys.executable), json.dumps(str(hook))
        )
    )

    environment = dict(**{k: v for k, v in __import__("os").environ.items()})
    environment["PYTHONPATH"] = str(REPO_ROOT / "src")
    environment[config_mod.ENV_CONFIG] = str(workspace.dir / "yamledit.yaml")
    result = subprocess.run(
        [sys.executable, "-m", "yamledit", str(workspace.document)],
        input="xp -> +1\n",
        capture_output=True,
        text=True,
        timeout=60,
        env=environment,
        cwd=str(REPO_ROOT),
    )

    assert result.returncode == 0, result.stderr
    assert counter.read_text(encoding="utf-8") == "x"  # exactly one hook run
