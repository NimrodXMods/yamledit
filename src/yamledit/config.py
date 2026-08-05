"""Optional configuration file.

The motivating case: a skill ships its own copy of yamledit and wants a hook to
run after every write, without the LLM having to remember a flag. Settings that
belong to a deployment rather than to a single call live here.

Two rules shape this module.

**The config is not a mirror of the CLI.** It carries settings with no flag at
all (`hook.timeout`, `hook.enabled`), and several flags have no config key by
design. New config options do not get a flag by default: every flag is a line in
--help-llm that every LLM caller reads every session, so the CLI surface is a
budget, not a place to duplicate settings. The controls a human occasionally
needs are environment variables instead, which cost nothing in that reference.

**The safety guards are never configurable.** `--create` and `--all` are opt-in
per call because they are what stops a typo'd path inventing a field and a
wildcard rewriting a dozen values. A config that could set them would disable
those guards permanently and invisibly for every future invocation, which is
precisely the silent-wrong-write this tool exists to prevent.
"""
import os
import sys
from pathlib import Path

from yamledit import yamlio

CONFIG_BASENAME = "yamledit.yaml"

ENV_CONFIG = "YAMLEDIT_CONFIG"
ENV_NO_CONFIG = "YAMLEDIT_NO_CONFIG"
ENV_NO_HOOK = "YAMLEDIT_NO_HOOK"
ENV_SHOW_CONFIG = "YAMLEDIT_SHOW_CONFIG"

#: Settable from a config file. Deliberately not derived from the argparse
#: parser, because the two surfaces are independent in both directions.
ALLOWED_KEYS = {"schema", "schema_mode", "json", "hook"}
ALLOWED_HOOK_KEYS = {"command", "timeout", "enabled"}

#: Rejected with a specific explanation rather than a generic "unknown key".
GUARD_KEYS = {"create", "all", "delete", "get", "dry_run", "dry-run"}

DEFAULT_HOOK_TIMEOUT = 30


class ConfigError(Exception):
    """The config file exists but could not be read, parsed, or accepted."""


class Config:
    """A loaded config. `source` is the file it came from, or None."""

    def __init__(self, values=None, source=None):
        self.values = values or {}
        self.source = source

    @property
    def directory(self):
        """Relative paths in a config resolve from here, never from the CWD."""
        return Path(self.source).parent if self.source else Path.cwd()

    def get(self, key, default=None):
        return self.values.get(key, default)

    def resolve_path(self, value):
        """Make a config-relative path absolute."""
        path = Path(value)
        return str(path if path.is_absolute() else self.directory / path)

    @property
    def hook(self):
        return self.values.get("hook") or {}


def artifact_directory():
    """Directory holding the running yamledit artifact.

    Neither obvious nor uniform across our two builds, so this is worth spelling
    out. Inside the .pyz, this module's __file__ is
    `.../yamledit.pyz/yamledit/config.py` - the archive is a *component* of the
    path, not a directory. In the self-extracting .py, __file__ is the synthetic
    `<yamledit>/yamledit/config.py` stamped by the in-memory loader and is not a
    real path at all. So prefer argv[0], which names the actual file the user
    invoked, and fall back to walking __file__ up to the first component that
    exists on disk.
    """
    argv0 = sys.argv[0] if sys.argv else ""
    if argv0:
        candidate = Path(argv0).resolve()
        if candidate.is_file():
            return candidate.parent

    for parent in Path(__file__).resolve().parents:
        if parent.is_file():          # the .pyz itself
            return parent.parent
        if parent.is_dir():
            return parent
    return Path.cwd()


def candidate_paths():
    """Config locations in priority order; the first that exists wins."""
    explicit = os.environ.get(ENV_CONFIG)
    if explicit:
        return [Path(explicit)]

    candidates = [artifact_directory() / CONFIG_BASENAME]

    xdg = os.environ.get("XDG_CONFIG_HOME")
    if xdg:
        candidates.append(Path(xdg) / "yamledit" / "config.yaml")
    candidates.append(Path.home() / ".config" / "yamledit" / "config.yaml")
    return candidates


def load(env=None):
    """Find and validate the config file. Returns an empty Config if none."""
    env = os.environ if env is None else env
    if env.get(ENV_NO_CONFIG):
        return Config()

    explicit = env.get(ENV_CONFIG)
    for path in candidate_paths():
        if not path.is_file():
            continue
        return Config(_read(path), str(path))

    if explicit:
        # An explicitly named config that is not there is a mistake worth
        # reporting; a missing default location is simply "no config".
        raise ConfigError("{} names {}, which does not exist".format(
            ENV_CONFIG, explicit))
    return Config()


def _read(path):
    try:
        data = yamlio.get_editor().load(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ConfigError("cannot read config {}: {}".format(path, exc)) from exc
    except Exception as exc:  # noqa: BLE001 - ruamel raises several types
        raise ConfigError("config {} is not valid YAML: {}".format(
            path, exc)) from exc

    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ConfigError(
            "config {} must be a mapping of settings, got {}".format(
                path, type(data).__name__))
    return validate(dict(data), path)


def validate(values, path):
    """Reject anything not settable from a config, with a reason."""
    for key in values:
        if key in GUARD_KEYS:
            raise ConfigError(
                "config {}: {!r} cannot be set from a config file. It is a "
                "per-call safety guard - enabling it for every invocation "
                "would let a typo'd or wildcard path write silently. Pass "
                "--{} on the command line when you mean it.".format(
                    path, key, key.replace("_", "-")))
        if key not in ALLOWED_KEYS:
            raise ConfigError(
                "config {}: unknown key {!r}. Valid keys: {}".format(
                    path, key, ", ".join(sorted(ALLOWED_KEYS))))

    mode = values.get("schema_mode")
    if mode is not None and mode not in ("error", "warn"):
        raise ConfigError(
            "config {}: schema_mode must be 'error' or 'warn', got {!r}".format(
                path, mode))

    hook = values.get("hook")
    if hook is not None:
        if not isinstance(hook, dict):
            raise ConfigError(
                "config {}: hook must be a mapping with a 'command' key".format(
                    path))
        for key in hook:
            if key not in ALLOWED_HOOK_KEYS:
                raise ConfigError(
                    "config {}: unknown hook key {!r}. Valid keys: {}".format(
                        path, key, ", ".join(sorted(ALLOWED_HOOK_KEYS))))
        if "command" not in hook:
            raise ConfigError(
                "config {}: hook needs a 'command'".format(path))
        values["hook"] = dict(hook)

    return values


def apply_to(args, config):
    """Fill in options the caller did not give explicitly.

    Precedence is CLI > config > built-in default, which works because the
    affected argparse options default to None rather than to their real
    defaults - so None means "not given" rather than "given as false".
    """
    if args.schema is None and config.get("schema"):
        args.schema = config.resolve_path(config.get("schema"))
    if args.schema_mode is None:
        args.schema_mode = config.get("schema_mode", "error")
    if args.json is None:
        args.json = bool(config.get("json", False))
    return args


def describe(config):
    """Human-readable summary for YAMLEDIT_SHOW_CONFIG."""
    if not config.source:
        return "yamledit: no config file found"
    lines = ["yamledit: config loaded from {}".format(config.source)]
    for key in sorted(config.values):
        lines.append("  {}: {!r}".format(key, config.values[key]))
    return "\n".join(lines)
