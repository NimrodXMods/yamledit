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
    assert "read and edit YAML files by path" in capsys.readouterr().out


def test_spec_url_is_present_not_the_whole_grammar(capsys, run):
    run("--help-llm")
    out = capsys.readouterr().out
    assert help_llm.YAMLPATH_SPEC_URL in out
    # The point is to link the specification, not reproduce it. The budget is a
    # proxy for that, and every LLM caller pays it on every invocation, so it is
    # raised only for genuinely new surface - never to make room for prose. 3.0.0
    # took it from 130 to 160 for the script grammar: BLOCKS AND FILES, the
    # heredoc form itself, and the --dry-run guidance. 3.0.2 raised it to 180
    # for scalar-list self-search ([.%"mid"] etc.), which agents otherwise burn
    # failed calls inventing. 4.5.1 is the first time it came *down*: 180 to
    # 155, by spending the advisory sections (when to --dry-run, why atomicity
    # is safe) on contract that was missing instead - the ?? and multi-match
    # read output shapes, =!delete, and the fact that a line has no trailing
    # comment. A ceiling that only ever rises is not a budget.
    assert len(out.splitlines()) < 155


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
