"""Guard the README against drifting out of sync with the real surface.

--help-llm already has such a guard (tests/test_help_llm.py), and the README did
not - which is exactly why it fell behind: --version and the whole `op` field
shipped without ever reaching it. These checks are deliberately shallow. They
assert that each name a user could encounter is *mentioned somewhere*, not that
the prose around it is any good, so they catch omissions without turning every
wording change into a test failure.
"""
import pytest

from conftest import REPO_ROOT
from yamledit import config as config_mod, hooks, ops
from yamledit.cli import build_parser

README = (REPO_ROOT / "README.md").read_text(encoding="utf-8")


def flags():
    return sorted({option
                   for action in build_parser()._actions
                   for option in action.option_strings
                   if option.startswith("--") and option != "--help"})


@pytest.mark.parametrize("flag", flags())
def test_every_flag_is_in_the_readme(flag):
    assert flag in README


@pytest.mark.parametrize("key", sorted(config_mod.ALLOWED_KEYS))
def test_every_config_key_is_in_the_readme(key):
    assert key in README


@pytest.mark.parametrize("key", sorted(config_mod.ALLOWED_HOOK_KEYS))
def test_every_hook_key_is_in_the_readme(key):
    assert key in README


@pytest.mark.parametrize("name", [
    config_mod.ENV_CONFIG, config_mod.ENV_NO_CONFIG, config_mod.ENV_NO_HOOK,
    config_mod.ENV_SHOW_CONFIG, hooks.ENV_HOOK, hooks.ENV_FILE,
    hooks.ENV_PATHS, hooks.ENV_VERSION,
])
def test_every_environment_variable_is_in_the_readme(name):
    assert name in README


@pytest.mark.parametrize("op", [
    ops.OP_SET, ops.OP_DELTA, ops.OP_APPEND, ops.OP_REMOVE, ops.OP_CREATE,
    ops.OP_DELETE,
])
def test_every_op_value_is_in_the_readme(op):
    """Match the backticked form, not the bare word.

    `set`, `create` and `delete` are ordinary English that appears throughout
    the prose, so a substring check would pass even with the op values entirely
    undocumented - which is exactly what it did before this was tightened.
    """
    assert "`{}`".format(op) in README


def test_exit_codes_are_documented():
    """Callers branch on the exit code, so it is part of the contract."""
    assert "Exit `0` on success, `1` on any failure" in README


def test_config_basename_is_in_the_readme():
    assert config_mod.CONFIG_BASENAME in README
