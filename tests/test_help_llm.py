"""--help-llm: the reference LLM callers are pointed at.

Documentation that lies is worse than none, so these check the text against the
real parser rather than just asserting it is non-empty.
"""
import re

from yamledit import help_llm
from yamledit.cli import build_parser


def test_renders_without_a_file_argument(run, capsys):
    """It must be callable with nothing else; FILE is otherwise required."""
    assert run("--help-llm") == 0
    assert "yamledit - read and edit YAML files by path" in capsys.readouterr().out


def test_spec_url_is_present_not_the_whole_grammar(capsys, run):
    run("--help-llm")
    out = capsys.readouterr().out
    assert help_llm.YAMLPATH_SPEC_URL in out
    # The point is to link the specification, not reproduce it.
    assert len(out.splitlines()) < 130


def test_placeholders_are_all_substituted(run, capsys):
    run("--help-llm")
    out = capsys.readouterr().out
    assert "{spec_url}" not in out
    # Literal braces in the JSON and +{k: v} examples must survive .format().
    assert '{"ok": false, "error": "..."}' in out
    assert "+{k: v}" in out


def documented_flags():
    section = help_llm.render().split("FLAGS\n", 1)[1].split("\n\n", 1)[0]
    return set(re.findall(r"^\s+(--[a-z-]+)", section, re.MULTILINE))


def parser_flags():
    flags = set()
    for action in build_parser()._actions:
        flags.update(o for o in action.option_strings if o.startswith("--"))
    return flags


def test_every_documented_flag_exists():
    assert documented_flags() <= parser_flags()


def test_every_flag_is_documented():
    undocumented = parser_flags() - documented_flags() - {"--help", "--help-llm"}
    assert undocumented == set()
