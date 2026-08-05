"""Config discovery, validation, and precedence."""
import pytest

from yamledit import config as config_mod


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    """Write a config and point YAMLEDIT_CONFIG at it."""
    def _write(text):
        path = tmp_path / "yamledit.yaml"
        path.write_text(text, encoding="utf-8")
        monkeypatch.setenv(config_mod.ENV_CONFIG, str(path))
        return path
    return _write


@pytest.fixture(autouse=True)
def isolate(monkeypatch):
    """Never let a real config on this machine leak into the tests."""
    for name in (config_mod.ENV_CONFIG, config_mod.ENV_NO_CONFIG,
                 config_mod.ENV_NO_HOOK, config_mod.ENV_SHOW_CONFIG):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(config_mod.ENV_NO_CONFIG, "1")


def test_no_config_by_default():
    assert config_mod.load().source is None


def test_loads_from_env_path(cfg, monkeypatch):
    path = cfg("schema_mode: warn\n")
    monkeypatch.delenv(config_mod.ENV_NO_CONFIG)
    loaded = config_mod.load()
    assert loaded.source == str(path)
    assert loaded.get("schema_mode") == "warn"


def test_no_config_env_wins_over_an_existing_file(cfg):
    cfg("schema_mode: warn\n")
    assert config_mod.load().source is None


def test_missing_explicit_config_is_an_error(tmp_path, monkeypatch):
    monkeypatch.delenv(config_mod.ENV_NO_CONFIG)
    monkeypatch.setenv(config_mod.ENV_CONFIG, str(tmp_path / "absent.yaml"))
    with pytest.raises(config_mod.ConfigError, match="does not exist"):
        config_mod.load()


def test_guard_keys_are_rejected_with_a_reason(cfg, monkeypatch):
    cfg("all: true\n")
    monkeypatch.delenv(config_mod.ENV_NO_CONFIG)
    with pytest.raises(config_mod.ConfigError, match="per-call safety guard"):
        config_mod.load()


@pytest.mark.parametrize("key", ["create", "all", "delete", "get", "dry_run"])
def test_every_guard_key_is_rejected(cfg, monkeypatch, key):
    cfg("{}: true\n".format(key))
    monkeypatch.delenv(config_mod.ENV_NO_CONFIG)
    with pytest.raises(config_mod.ConfigError):
        config_mod.load()


def test_unknown_key_is_rejected(cfg, monkeypatch):
    cfg("colour: blue\n")
    monkeypatch.delenv(config_mod.ENV_NO_CONFIG)
    with pytest.raises(config_mod.ConfigError, match="unknown key"):
        config_mod.load()


def test_unknown_hook_key_is_rejected(cfg, monkeypatch):
    cfg("hook:\n  command: [echo]\n  retries: 3\n")
    monkeypatch.delenv(config_mod.ENV_NO_CONFIG)
    with pytest.raises(config_mod.ConfigError, match="unknown hook key"):
        config_mod.load()


def test_hook_without_command_is_rejected(cfg, monkeypatch):
    cfg("hook:\n  timeout: 5\n")
    monkeypatch.delenv(config_mod.ENV_NO_CONFIG)
    with pytest.raises(config_mod.ConfigError, match="needs a 'command'"):
        config_mod.load()


def test_bad_schema_mode_is_rejected(cfg, monkeypatch):
    cfg("schema_mode: maybe\n")
    monkeypatch.delenv(config_mod.ENV_NO_CONFIG)
    with pytest.raises(config_mod.ConfigError, match="schema_mode"):
        config_mod.load()


def test_malformed_yaml_fails_loudly(cfg, monkeypatch):
    cfg("hook: [unclosed\n")
    monkeypatch.delenv(config_mod.ENV_NO_CONFIG)
    with pytest.raises(config_mod.ConfigError, match="not valid YAML"):
        config_mod.load()


def test_non_mapping_config_is_rejected(cfg, monkeypatch):
    cfg("- a\n- b\n")
    monkeypatch.delenv(config_mod.ENV_NO_CONFIG)
    with pytest.raises(config_mod.ConfigError, match="must be a mapping"):
        config_mod.load()


def test_empty_config_is_fine(cfg, monkeypatch):
    cfg("")
    monkeypatch.delenv(config_mod.ENV_NO_CONFIG)
    assert config_mod.load().values == {}


def test_relative_paths_resolve_from_the_config_directory(tmp_path):
    """Not from the CWD - a skill's working directory is arbitrary."""
    config = config_mod.Config({"schema": "schemas/c.json"},
                               str(tmp_path / "yamledit.yaml"))
    assert config.resolve_path("schemas/c.json") == str(
        tmp_path / "schemas" / "c.json")


def test_absolute_paths_are_left_alone(tmp_path):
    config = config_mod.Config({}, str(tmp_path / "yamledit.yaml"))
    absolute = str(tmp_path / "elsewhere.json")
    assert config.resolve_path(absolute) == absolute


# Precedence: CLI > config > default.

class FakeArgs:
    def __init__(self, **kwargs):
        self.schema = kwargs.get("schema")
        self.schema_mode = kwargs.get("schema_mode")
        self.json = kwargs.get("json")


def test_config_fills_unset_options(tmp_path):
    config = config_mod.Config(
        {"schema_mode": "warn", "json": True}, str(tmp_path / "c.yaml"))
    args = config_mod.apply_to(FakeArgs(), config)
    assert args.schema_mode == "warn"
    assert args.json is True


def test_cli_beats_config(tmp_path):
    config = config_mod.Config(
        {"schema_mode": "warn", "json": True}, str(tmp_path / "c.yaml"))
    args = config_mod.apply_to(FakeArgs(schema_mode="error", json=False),
                               config)
    assert args.schema_mode == "error"
    assert args.json is False


def test_defaults_apply_with_no_config():
    args = config_mod.apply_to(FakeArgs(), config_mod.Config())
    assert args.schema_mode == "error"
    assert args.json is False


def test_config_schema_path_is_resolved(tmp_path):
    config = config_mod.Config({"schema": "s.json"}, str(tmp_path / "c.yaml"))
    args = config_mod.apply_to(FakeArgs(), config)
    assert args.schema == str(tmp_path / "s.json")
