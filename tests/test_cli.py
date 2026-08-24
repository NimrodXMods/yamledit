"""CLI behaviour: the script interface, batching, atomicity, and output modes."""
import json
import os
import shutil
import subprocess
import sys

import pytest

from conftest import EXAMPLE_SCHEMAS, REPO_ROOT, TEMPLATES
from yamledit import cli, yamlio


def load(path):
    return yamlio.load(path)


# --- the script interface ------------------------------------------------

def test_single_edit(character, run, capsys):
    assert run(character, script="xp -> +3\n") == 0
    assert load(character)["xp"] == 3
    assert "xp  0 -> 3" in capsys.readouterr().out


def test_batch_applies_every_line(character, run):
    assert run(character, script="hp.max -> 20\nhp.current -> 20\nxp -> +1\n") == 0
    data = load(character)
    assert data["hp"]["max"] == 20
    assert data["hp"]["current"] == 20
    assert data["xp"] == 1


def test_repeated_deltas_on_one_path_accumulate(character, run):
    """Each line must see the previous one's result, not the starting value."""
    assert run(character, script="xp -> +1\nxp -> +1\nxp -> +1\n") == 0
    assert load(character)["xp"] == 3


def test_later_edit_sees_earlier_list_change(character, run, capsys):
    assert run(character, script="gear -> +torch\ngear -> +rope\n"
                                 "gear -> -torch\n") == 0
    assert load(character)["gear"] == ["rope"]
    assert "['torch', 'rope'] -> ['rope']" in capsys.readouterr().out


def test_script_file_with_utf8_bom_is_accepted(character, run, tmp_path):
    """Issue #13: BOM must not become part of the first path."""
    source = tmp_path / "ops.txt"
    source.write_bytes("\ufeffxp -> +3\n".encode("utf-8"))
    assert run(character, "--script", source) == 0
    assert load(character)["xp"] == 3


def test_script_from_a_file(character, run, tmp_path):
    """--script is the door for callers with no usable heredoc."""
    source = tmp_path / "edits.yamledit"
    source.write_text("xp -> +2\ngear -> +torch\n", encoding="utf-8")
    assert run(character, "--script", source) == 0
    assert load(character)["xp"] == 2
    assert load(character)["gear"] == ["torch"]


def test_script_file_and_stdin_agree(character, gmsecret, run, tmp_path):
    """The two doors must produce identical results, not merely both work."""
    text = "xp -> +2\ngear -> +torch\nname -> The Hollow Cabal\n"
    source = tmp_path / "edits.yamledit"
    source.write_text(text, encoding="utf-8")

    other = character.parent / "other.yaml"
    other.write_bytes(character.read_bytes())

    assert run(character, script=text) == 0
    assert run(other, "--script", source) == 0
    assert character.read_bytes() == other.read_bytes()


def test_script_dash_means_stdin(character, run):
    assert run(character, "--script", "-", script="xp -> +1\n") == 0
    assert load(character)["xp"] == 1


def test_missing_script_file_is_refused(character, run, tmp_path):
    assert run(character, "--script", tmp_path / "nope") == 1


def test_empty_script_is_refused(character, run):
    assert run(character, script="") == 1


def test_malformed_line_names_its_line_number(character, run, capsys):
    assert run(character, script="xp -> +1\nhp.current -4\n") == 1
    assert "line 2" in capsys.readouterr().err


def test_a_malformed_line_writes_nothing(character, run):
    """The script is parsed whole before anything is applied."""
    before = character.read_bytes()
    assert run(character, script="xp -> +1\nhp.current -4\n") == 1
    assert character.read_bytes() == before


def test_stdin_is_decoded_as_utf8(tmp_path):
    """Non-ASCII must survive a real pipe, whatever the platform locale is.

    Run as a subprocess with raw bytes, because an in-process StringIO cannot
    reproduce this: sys.stdin defaults to the locale encoding (cp1252 on
    Windows), which silently turned an em-dash into 'â€”'. Prose with em-dashes
    and smart quotes is precisely what the script interface exists to carry, so
    this is the failure the whole design is aimed at.
    """
    document = tmp_path / "c.yaml"
    shutil.copy(TEMPLATES / "character_template.yaml", document)

    environment = dict(os.environ)
    environment["PYTHONPATH"] = str(REPO_ROOT / "src")
    environment["YAMLEDIT_NO_CONFIG"] = "1"
    script = "notes -> An em-dash — and a smart quote “thus”.\n"

    result = subprocess.run(
        [sys.executable, "-m", "yamledit", str(document)],
        input=script.encode("utf-8"), capture_output=True,
        env=environment, cwd=str(REPO_ROOT))

    assert result.returncode == 0, result.stderr.decode("utf-8", "replace")
    assert yamlio.load(document)["notes"] == script.split(" -> ", 1)[1].strip()


def test_output_survives_characters_the_locale_cannot_encode(tmp_path):
    """Reporting a write must never fail after the write has happened.

    stdout also defaults to the locale encoding, so printing a value containing
    CJK or an emoji raised UnicodeEncodeError on a cp1252 console - after the
    file was already written. The caller saw exit 1 and would retry an edit that
    had in fact landed, which is the corruption this tool exists to prevent.
    """
    document = tmp_path / "c.yaml"
    shutil.copy(TEMPLATES / "character_template.yaml", document)

    environment = dict(os.environ)
    environment["PYTHONPATH"] = str(REPO_ROOT / "src")
    environment["YAMLEDIT_NO_CONFIG"] = "1"
    value = "日本語 and ☃"

    result = subprocess.run(
        [sys.executable, "-m", "yamledit", str(document)],
        input="notes -> {}\nnotes -> ?\n".format(value).encode("utf-8"),
        capture_output=True, env=environment, cwd=str(REPO_ROOT))

    assert result.returncode == 0, result.stderr.decode("utf-8", "replace")
    assert value in result.stdout.decode("utf-8")
    assert yamlio.load(document)["notes"] == value


# --- the 2.x argv form is gone and must fail loudly ----------------------

def test_old_argv_form_is_refused(character, run, capsys):
    """A model reaching for the 2.x shape must be corrected, never misparsed."""
    before = character.read_bytes()
    assert run(character, "xp", "+3") == 1
    assert character.read_bytes() == before
    err = capsys.readouterr().err
    assert "stdin" in err
    assert "->" in err


def test_old_get_flag_is_refused(character, run):
    assert run(character, "level", "--get") == 1


def test_old_delete_flag_is_refused(character, run):
    assert run(character, "notes", "--delete") == 1


# --- reads ---------------------------------------------------------------

def test_read_prints_bare_value_when_alone(character, run, capsys):
    """A lone read stays trivially consumable, as --get was."""
    assert run(character, script="level -> ?\n") == 0
    assert capsys.readouterr().out.strip() == "1"


def test_read_labels_multiple_matches(character, run, capsys):
    assert run(character, script="stats.*.score -> ?\n") == 0
    out = capsys.readouterr().out
    assert "stats.str.score: 0" in out
    assert len(out.strip().splitlines()) == 6


def test_reads_and_writes_mix_in_one_call(character, run, capsys):
    run(character, script="hp.current -> 20\n")
    assert run(character, script="hp.current -> ?\nhp.current -> -4\n"
                                 "hp.current -> ?\n") == 0
    out = capsys.readouterr().out
    assert "hp.current: 20" in out
    assert "hp.current  20 -> 16" in out
    assert "hp.current: 16" in out


def test_a_read_alone_writes_nothing(character, run):
    before = character.read_bytes()
    assert run(character, script="level -> ?\n") == 0
    assert character.read_bytes() == before


def test_keyless_scalar_search_error_reprimes_self_ref_syntax(
        character, run, capsys):
    """Issue #4: agents invent list[^"…"]; the error must teach list[.%…]."""
    assert run(character, script='gear[^"torch"] -> ?\n') == 1
    err = capsys.readouterr().err
    assert "not a valid YAML Path" in err
    assert "Missing search operand" in err
    assert 'list[.%' in err
    assert "nothing was written" in err


def test_scalar_list_self_search_replace_and_delete(character, run):
    """Partial match via '.' updates/deletes a scalar list item in place."""
    assert run(character, script="gear -> +Something in the courtyard quiet\n"
                                 "gear -> +Tunnel collapsed\n"
                                 "gear -> +river noise\n") == 0
    assert run(character,
               script='gear[.%"courtyard"] -> courtyard resolved\n') == 0
    assert load(character)["gear"] == [
        "courtyard resolved", "Tunnel collapsed", "river noise"]
    assert run(character, script='gear[.^"Tunnel"] -> !delete\n') == 0
    assert load(character)["gear"] == ["courtyard resolved", "river noise"]


def test_reading_a_missing_path_is_refused(character, run, capsys):
    assert run(character, script="nope.nope -> ?\n") == 1
    err = capsys.readouterr().err
    assert "does not exist" in err
    assert "reads cannot create" in err
    assert "--create" in err
    assert "line 1:" in err


def test_reading_a_wrong_parent_names_the_real_location(character, run, capsys):
    """Issue #19: a read must not be told to fix itself with a write."""
    assert run(character, script="shapeshifter.xp -> ?\n") == 1
    err = capsys.readouterr().err
    assert "Did you mean 'xp'?" in err
    assert "write first with --create" not in err
    assert "line 1:" in err


def test_create_still_works_on_a_near_miss_path(character, run, capsys):
    """The hint decorates a refusal; it must not block an explicit --create."""
    assert run(character, "--create", script="shapeshifter.xp -> =3\n") == 0
    assert load(character)["shapeshifter"]["xp"] == 3


def test_apply_errors_include_script_line_numbers(character, run, capsys):
    """Issue #12: plan/resolve refusals must name the script line."""
    assert run(character, script="xp -> +1\ngear -> sword\n") == 1
    err = capsys.readouterr().err
    assert "line 2:" in err
    assert "is a list" in err

    assert run(character, script="xp -> +1\nnope -> 1\n") == 1
    err = capsys.readouterr().err
    assert "line 2:" in err
    assert "does not exist" in err


# --- atomicity and guards ------------------------------------------------

def test_batch_is_atomic(character, run):
    """A failure part-way through must leave the file byte-identical."""
    before = character.read_bytes()
    assert run(character, script="xp -> +100\nhp.currnet -> 5\n") == 1
    assert character.read_bytes() == before


def test_schema_failure_leaves_file_untouched(character, run, tmp_path, capsys):
    schema = tmp_path / "s.json"
    schema.write_text(json.dumps({
        "type": "object",
        "properties": {"hp": {
            "type": "object", "additionalProperties": False,
            "properties": {"current": {"type": "integer"},
                           "max": {"type": "integer"}}}},
    }), encoding="utf-8")

    before = character.read_bytes()
    assert run(character, "--create", "--schema", schema,
               script="hp.currnet -> 5\n") == 1
    assert character.read_bytes() == before
    err = capsys.readouterr().err
    assert "schema validation failed" in err
    assert "--schema-mode warn" in err


def test_dry_run_writes_nothing(character, run, capsys):
    before = character.read_bytes()
    assert run(character, "--dry-run", script="xp -> +5\n") == 0
    assert character.read_bytes() == before
    assert "[dry-run]" in capsys.readouterr().out


def test_multi_match_write_needs_all_flag(character, run):
    assert run(character, script="stats.*.score -> 12\n") == 1
    assert run(character, "--all", script="stats.*.score -> 12\n") == 0
    assert load(character)["stats"]["cha"]["score"] == 12


def test_create_does_not_bypass_multi_match_guard(character, run, capsys):
    """Issue #10: --create must not treat multi-match as a create target."""
    before = character.read_bytes()
    assert run(character, "--create", script="stats.*.score -> 12\n") == 1
    assert character.read_bytes() == before
    err = capsys.readouterr().err
    assert "matches" in err
    assert "--all" in err
    assert run(character, "--create", "--all",
               script="stats.*.score -> 12\n") == 0
    assert load(character)["stats"]["str"]["score"] == 12


def test_zero_warning_is_reported(character, run, capsys):
    assert run(character, script="hp.current -> -4\n") == 0
    assert "WARNING" in capsys.readouterr().out


# --- values --------------------------------------------------------------

def test_multi_word_value_needs_no_quoting(character, run):
    """The separator is what makes this unambiguous."""
    assert run(character, script="name -> The Hollow Cabal\n") == 0
    assert load(character)["name"] == "The Hollow Cabal"


def test_value_may_contain_a_later_arrow(character, run):
    assert run(character, script="notes -> before -> after\n") == 0
    assert load(character)["notes"] == "before -> after"


def test_list_append_and_remove(character, run):
    assert run(character, script="gear -> +torch\ngear -> +rope\n") == 0
    assert load(character)["gear"] == ["torch", "rope"]
    assert run(character, script="gear -> -torch\n") == 0
    assert load(character)["gear"] == ["rope"]


def test_dashed_list_item_needs_no_escaping(character, run):
    """`-rations` was the original reason argv needed hand-partitioning."""
    run(character, script="gear -> +rations\n")
    assert run(character, script="gear -> -rations\n") == 0
    assert load(character)["gear"] == []


def test_clobber_replaces_a_whole_list(character, run):
    run(character, script="gear -> +torch\n")
    assert run(character, script="gear -> =[]\n") == 0
    assert load(character)["gear"] == []


def test_clobber_replaces_a_mapping(character, run):
    assert run(character, script="hp -> ={current: 3, max: 9}\n") == 0
    assert load(character)["hp"] == {"current": 3, "max": 9}


def test_bare_structured_value_against_a_mapping_is_refused(character, run):
    assert run(character, script="hp -> {current: 3, max: 9}\n") == 1
    assert load(character)["hp"]["current"] == 0


def test_clobber_a_scalar(character, run):
    assert run(character, script="notes -> =plain text\n") == 0
    assert load(character)["notes"] == "plain text"


def test_literal_delete_string_can_be_written(character, run):
    assert run(character, script="notes -> =!delete\n") == 0
    assert load(character)["notes"] == "!delete"


# --- blocks and files ----------------------------------------------------

def test_literal_block_survives_every_punctuation_mark(character, run):
    """The case from dungeon-world-skill#5, now in one call with no escaping."""
    body = "The Cabal's envoy said \"no\" — twice. Costs: 3 coin; see note #4."
    assert run(character, script="notes -> @END\n{}\nEND\n".format(body)) == 0
    assert load(character)["notes"] == body


def test_multi_line_block_is_written_as_a_block_scalar(character, run):
    assert run(character, script="notes -> @END\nline one\nline two\nEND\n") == 0
    assert load(character)["notes"] == "line one\nline two"
    assert "|" in character.read_text(encoding="utf-8")


def test_block_appends_prose_to_a_list(character, run):
    assert run(character, script="gear -> +@END\na long: prose item\nEND\n") == 0
    assert load(character)["gear"] == ["a long: prose item"]


def test_yaml_block_appends_a_mapping(character, run):
    assert run(character, script="gear -> +@@END\nname: rope\nfeet: 50\nEND\n") == 0
    assert load(character)["gear"] == [{"name": "rope", "feet": 50}]


def test_literal_file_sets_verbatim_text(character, run, tmp_path):
    source = tmp_path / "recap.txt"
    source.write_text("It's over — for now.\n", encoding="utf-8")
    assert run(character, script="notes -> @<{}\n".format(source)) == 0
    assert load(character)["notes"] == "It's over — for now."


def test_yaml_file_clobbers_a_list(character, run, tmp_path):
    source = tmp_path / "loadout.yaml"
    source.write_text("- sword\n- shield\n", encoding="utf-8")
    assert run(character, script="gear -> =@@<{}\n".format(source)) == 0
    assert load(character)["gear"] == ["sword", "shield"]


def test_yaml_file_of_the_wrong_shape_is_refused(character, run, tmp_path, capsys):
    """Issue #21: a mapping document must not silently replace a list."""
    source = tmp_path / "front.yaml"
    source.write_text("name: The Hollow Reach\nlevel: campaign\n", encoding="utf-8")
    before = character.read_bytes()
    assert run(character, script="gear -> =@@<{}\n".format(source)) == 1
    assert "top level is a mapping" in capsys.readouterr().err
    assert character.read_bytes() == before


def test_appending_a_yaml_file_that_is_a_list_is_refused(character, run, tmp_path,
                                                         capsys):
    """Issue #21: + appends one item, so a list document is a replace, not this."""
    source = tmp_path / "loadout.yaml"
    source.write_text("- sword\n- shield\n", encoding="utf-8")
    assert run(character, script="gear -> +@@<{}\n".format(source)) == 1
    err = capsys.readouterr().err
    assert "nest the whole document" in err
    assert "=@@<FILE" in err


def test_malformed_inline_item_blames_the_value_not_the_schema(
        character, run, capsys):
    """Issue #20: the stray ')' is the fault; the schema is not."""
    before = character.read_bytes()
    assert run(character, script='gear -> +{name: rope, feet: 50})\n') == 1
    err = capsys.readouterr().err
    assert "does not parse" in err
    assert "schema validation failed" not in err
    assert "line 1:" in err
    assert character.read_bytes() == before


def test_the_value_error_fires_before_schema_validation(character, run, capsys):
    """With --schema loaded, the caller must still be pointed at the value."""
    schema = str(EXAMPLE_SCHEMAS / "character.schema.yaml")
    assert run(character, "--schema", schema,
               script='gear -> +{name: rope})\n') == 1
    err = capsys.readouterr().err
    assert "does not parse" in err
    assert "schema" not in err.replace(schema, "")


def test_create_refuses_a_malformed_inline_value(character, run, capsys):
    assert run(character, "--create", script="newthing -> ={a: 1\n") == 1
    assert "does not parse" in capsys.readouterr().err


def test_a_literal_block_still_stores_brace_leading_text(character, run):
    """The escape hatch the refusal names has to actually work."""
    assert run(character, script="notes -> @END\n{not: yaml: at all})\nEND\n") == 0
    assert load(character)["notes"] == "{not: yaml: at all})"


def test_a_block_may_not_overwrite_a_mapping_without_clobber(character, run):
    assert run(character, script="hp -> @END\ntext\nEND\n") == 1


# --- path discovery (issue #27) ------------------------------------------

def test_paths_listing_prints_paths_without_values(character, run, capsys):
    assert run(character, script="stats.* -> ??\n") == 0
    out = capsys.readouterr().out
    assert "stats.str" in out
    assert ":" not in out  # no values, so no `path: value` separator


def test_wildcards_explore_an_unknown_shape(character, run, capsys):
    """The point of the form: point a wildcard at what you do not know."""
    assert run(character, script="* -> ??\n") == 0
    top = capsys.readouterr().out.split()
    assert "hp" in top and "gear" in top
    # Empty containers are listed too - they are what a session-end write
    # is looking for, and `** -> ?` cannot see them.
    assert "debilities" in top


def test_a_deep_search_lists_the_one_real_path(character, run, capsys):
    assert run(character, script="**.score -> ??\n") == 0
    out = capsys.readouterr().out
    assert "stats.str.score" in out


def test_listing_costs_less_than_the_values(tmp_path, run, capsys):
    """`** -> ??` against `** -> ?`: the whole reason the form exists.

    Measured on a populated document, which is the case that motivated it. On
    a near-empty template the comparison inverts - the type column costs more
    than the empty strings it stands in for - and that is fine: nobody is
    trying to save context on a file with nothing in it.
    """
    target = tmp_path / "d.yaml"
    _long_list(target, run)
    capsys.readouterr()
    assert run(target, script="** -> ??\n") == 0
    without_values = len(capsys.readouterr().out)
    assert run(target, script="** -> ?\n") == 0
    with_values = len(capsys.readouterr().out)
    assert without_values * 2 < with_values


def test_a_listing_writes_nothing(character, run):
    before = character.read_bytes()
    assert run(character, script="** -> ??\n") == 0
    assert character.read_bytes() == before


def test_a_listing_that_matches_nothing_does_not_advise_creating(
        character, run, capsys):
    assert run(character, script="nope.** -> ??\n") == 1
    err = capsys.readouterr().err
    assert "matches nothing" in err
    assert "--create" not in err


def test_listing_records_carry_the_op(character, run, capsys):
    assert run(character, "--json", script="stats.str.* -> ??\n") == 0
    records = json.loads(capsys.readouterr().out)["records"]
    assert {r["op"] for r in records} == {"paths"}
    assert "value" not in records[0]


# --- listing types and schema-defined paths (issue #27) ------------------

GMSECRET_SCHEMA = str(EXAMPLE_SCHEMAS / "gmsecret.schema.yaml")

THIN_GMSECRET = """\
campaign: Woundland
session_number: 14
fronts:
  - name: The Hollow Reach
    level: campaign
pause_state:
  location: the Sahl house
  open_threads: []
"""


@pytest.fixture
def thin(tmp_path):
    """A gmsecret the schema describes far more of than the file holds."""
    target = tmp_path / "thin.yaml"
    target.write_text(THIN_GMSECRET, encoding="utf-8")
    return target


def test_every_listed_path_carries_its_type(thin, run, capsys):
    assert run(thin, script="* -> ??\n") == 0
    out = capsys.readouterr().out
    assert "campaign" in out and "string" in out
    assert "session_number" in out and "integer" in out
    assert "fronts" in out and "array" in out


def test_the_schema_supplies_what_the_file_lacks(thin, run, capsys):
    assert run(thin, "--schema", GMSECRET_SCHEMA, script="* -> ??\n") == 0
    out = capsys.readouterr().out
    assert "npcs" in out and "(schema)" in out
    # ...and a path the file does have is never labelled as a suggestion.
    for line in out.splitlines():
        if line.startswith("campaign"):
            assert "(schema)" not in line


def test_an_empty_array_gets_its_item_shape_from_the_schema(thin, run, capsys):
    """The session-end case: `players: []` hides what an append should look like."""
    assert run(thin, "--schema", GMSECRET_SCHEMA,
               script="players.** -> ??\n") == 0
    out = capsys.readouterr().out
    assert "players[*].name" in out
    assert "players[*].file" in out


def test_an_enum_is_named_on_a_path_the_file_has(thin, run, capsys):
    assert run(thin, "--schema", GMSECRET_SCHEMA,
               script="fronts[0].* -> ??\n") == 0
    assert "[adventure|campaign]" in capsys.readouterr().out


def test_without_a_schema_there_are_no_suggestions(thin, run, capsys):
    assert run(thin, script="* -> ??\n") == 0
    assert "(schema)" not in capsys.readouterr().out


def test_an_empty_container_is_listed_not_hidden(thin, run, capsys):
    """yamlpath cannot see `open_threads: []`; it must not vanish either way."""
    for argv in ((), ("--schema", GMSECRET_SCHEMA)):
        assert run(thin, *argv, script="pause_state.** -> ??\n") == 0
        assert "pause_state.open_threads" in capsys.readouterr().out


def test_one_level_asks_for_one_level(thin, run, capsys):
    """`*` must not answer with the schema's entire tree (issue #29's lesson)."""
    assert run(thin, "--schema", GMSECRET_SCHEMA, script="* -> ??\n") == 0
    out = capsys.readouterr().out
    assert "npcs" in out
    assert "dangers[*].portents" not in out


def test_a_sibling_record_does_not_hide_a_suggestion(tmp_path, run, capsys):
    """One front having an impulse says nothing about whether another does.

    Found by driving a campaign through several sessions rather than by a unit
    test: shape-based de-duplication is right for a `[*]` candidate, where any
    one real item demonstrates the shape, and wrong for a concrete one, where
    it suppressed exactly the "what may I write here" the listing is for.
    """
    target = tmp_path / "two.yaml"
    target.write_text("""\
campaign: X
session_number: 1
fronts:
  - name: Full
    level: adventure
    dangers: [{name: A, type: t, impulse: to spread}]
  - name: Sparse
    level: adventure
    dangers: [{name: B, type: t}]
""", encoding="utf-8")
    assert run(target, "--schema", GMSECRET_SCHEMA,
               script="fronts[1].dangers[0].* -> ??\n") == 0
    out = capsys.readouterr().out
    assert "fronts[1].dangers[0].impulse" in out
    assert "(schema)" in out


def test_a_present_item_does_not_get_a_star_duplicate(thin, run, capsys):
    """The de-duplication the above must not undo."""
    assert run(thin, "--schema", GMSECRET_SCHEMA,
               script="fronts[0].** -> ??\n") == 0
    out = capsys.readouterr().out
    assert "fronts[0].name" in out
    assert "fronts[*].name" not in out


def test_a_missing_key_falls_back_to_the_schema(thin, run, capsys):
    """`npcs.** -> ??` has to work *before* npcs exists - that is the point."""
    assert run(thin, "--schema", GMSECRET_SCHEMA,
               script="players.** -> ??\n") == 0
    assert "players[*].name" in capsys.readouterr().out


def test_a_path_no_schema_describes_still_refuses(thin, run, capsys):
    assert run(thin, "--schema", GMSECRET_SCHEMA, script="zzz.** -> ??\n") == 1
    assert "matches nothing" in capsys.readouterr().err


def test_a_broken_schema_is_reported_not_ignored(thin, run, tmp_path, capsys):
    """A listing must not quietly pretend --schema was not passed.

    The listing itself degrades to file-only rather than raising, and the
    schema failure is reported alongside it, so the caller learns why they got
    no suggestions instead of silently getting a worse answer. Reporting it at
    all is new: the YAML branch of load_schema used to let ruamel's exception
    escape as a traceback, where the JSON branch had always raised SchemaError.

    It is a warning rather than a refusal because the script only reads: a
    schema file that will not parse is not a reason to withhold the listing
    (issue #42). A write still fails on it - see the test below.
    """
    broken = tmp_path / "broken.yaml"
    broken.write_text("this: [is not\n", encoding="utf-8")
    assert run(thin, "--schema", str(broken), script="* -> ??\n") == 0
    captured = capsys.readouterr()
    assert "not valid YAML" in captured.err
    assert captured.out.strip(), "the listing itself must still be printed"


def test_a_broken_schema_still_fails_a_write(thin, run, tmp_path, capsys):
    broken = tmp_path / "broken.yaml"
    broken.write_text("this: [is not\n", encoding="utf-8")
    assert run(
        thin, "--schema", str(broken), script="fronts[0].name -> Vex\n") == 1
    err = capsys.readouterr().err
    assert "not valid YAML" in err
    assert "Traceback" not in err


def test_listing_records_carry_type_and_source(thin, run, capsys):
    assert run(thin, "--schema", GMSECRET_SCHEMA, "--json",
               script="fronts[0].* -> ??\n") == 0
    records = json.loads(capsys.readouterr().out)["records"]
    by_path = {r["path"]: r for r in records}
    assert by_path["fronts[0].name"]["source"] == "file"
    assert by_path["fronts[0].name"]["type"] == "string"
    assert by_path["fronts[0].dangers"]["source"] == "schema"


def test_a_schema_listing_still_writes_nothing(thin, run):
    before = thin.read_bytes()
    assert run(thin, "--schema", GMSECRET_SCHEMA, script="** -> ??\n") == 0
    assert thin.read_bytes() == before


# --- output volume (issue #29) -------------------------------------------

LONG_ITEM = ("The party descended into the hollow reach and found the wound "
             "still bleeding, session {}")


def _long_list(target, run, count=16):
    """A list whose verbatim echo is thousands of characters."""
    script = "".join(
        'deeds -> +{{session: {}, deed: "{}"}}\n'.format(n, LONG_ITEM.format(n))
        for n in range(1, count + 1))
    target.write_text("deeds: []\n", encoding="utf-8")
    assert run(target, script=script) == 0


def test_appending_to_a_long_list_reports_counts_and_the_new_item(
        tmp_path, run, capsys):
    target = tmp_path / "d.yaml"
    _long_list(target, run)
    capsys.readouterr()
    assert run(target, script='deeds -> +{session: 17, deed: "done"}\n') == 0
    out = capsys.readouterr().out
    assert "[16 items] -> [17 items]" in out
    assert "(appended" in out
    assert "session 1," not in out  # no prior item echoed
    assert len(out) < 300


def test_removing_from_a_long_list_names_the_removed_item(
        tmp_path, run, capsys):
    target = tmp_path / "d.yaml"
    _long_list(target, run)
    capsys.readouterr()
    assert run(target, script='deeds -> -{{session: 1, deed: "{}"}}\n'.format(
        LONG_ITEM.format(1))) == 0
    out = capsys.readouterr().out
    assert "[16 items] -> [15 items]" in out
    assert "(removed" in out


def test_clobbering_a_long_list_reports_both_counts(tmp_path, run, capsys):
    target = tmp_path / "d.yaml"
    _long_list(target, run)
    capsys.readouterr()
    assert run(target, script="deeds -> =[a, b, c]\n") == 0
    out = capsys.readouterr().out
    assert "[16 items] -> ['a', 'b', 'c']" in out
    assert "appended" not in out


def test_a_small_list_is_still_echoed_verbatim(character, run, capsys):
    """The threshold is the whole point: short output was never the problem."""
    assert run(character, script="gear -> +torch\n") == 0
    assert "[] -> ['torch']" in capsys.readouterr().out


def test_a_long_scalar_is_truncated_with_its_length(character, run, capsys):
    text = "word " * 60
    assert run(character, script="notes -> {}\n".format(text.strip())) == 0
    out = capsys.readouterr().out
    assert "chars)" in out
    assert len(out) < 200


def test_json_still_carries_every_item(tmp_path, run, capsys):
    """--json is the full-fidelity escape hatch, which is why there is no flag."""
    target = tmp_path / "d.yaml"
    _long_list(target, run)
    capsys.readouterr()
    assert run(target, "--json",
               script='deeds -> +{session: 17, deed: "done"}\n') == 0
    record = json.loads(capsys.readouterr().out)["records"][0]
    assert len(record["old"]) == 16
    assert len(record["new"]) == 17
    assert record["new"][0]["deed"] == LONG_ITEM.format(1)


def test_a_read_is_never_summarised(tmp_path, run, capsys):
    """Asking for a value is asking for all of it."""
    target = tmp_path / "d.yaml"
    _long_list(target, run)
    capsys.readouterr()
    assert run(target, script="deeds -> ?\n") == 0
    out = capsys.readouterr().out
    assert LONG_ITEM.format(1) in out
    assert "items]" not in out


# --- fresh containers (issue #28) ----------------------------------------

def test_subkey_of_an_item_appended_in_the_same_batch_needs_no_create(
        character, run):
    """The typo guard cannot catch anything on a mapping the script just made."""
    assert run(character, script=(
        "gear -> +{name: torch}\n"
        "gear[-1].qty -> 2\n")) == 0
    assert load(character)["gear"][-1] == {"name": "torch", "qty": 2}


def test_freshness_nests(character, run):
    assert run(character, script=(
        "gear -> +{name: torch}\n"
        "gear[-1].detail -> ={sturdy: true}\n"
        "gear[-1].detail.weight -> 1\n")) == 0
    assert load(character)["gear"][-1]["detail"] == {"sturdy": True, "weight": 1}


def test_a_clobbered_container_is_fresh_too(character, run):
    assert run(character, script="hp -> ={current: 5}\nhp.max -> 10\n") == 0
    assert load(character)["hp"] == {"current": 5, "max": 10}


def test_freshness_does_not_leak_to_other_containers(character, run, capsys):
    """An append elsewhere must not license a typo on a pre-existing mapping."""
    before = character.read_bytes()
    assert run(character, script=(
        "gear -> +{name: torch}\n"
        "load.currnet -> 3\n")) == 1
    assert "--create" in capsys.readouterr().err
    assert character.read_bytes() == before


def test_a_missing_top_level_key_is_still_refused(character, run):
    assert run(character, script="gear -> +{name: torch}\nnewthing -> 3\n") == 1


def test_a_fresh_parent_does_not_license_a_delta(character, run, capsys):
    """create()'s own refusals still apply; only the flag requirement lifts."""
    assert run(character, script=(
        "gear -> +{name: torch}\n"
        "gear[-1].qty -> +1\n")) == 1
    assert "absolute value" in capsys.readouterr().err


def test_an_auto_create_still_reports_op_create(character, run, capsys):
    assert run(character, "--json", script=(
        "gear -> +{name: torch}\n"
        "gear[-1].qty -> 2\n")) == 0
    records = json.loads(capsys.readouterr().out)["records"]
    assert [r["op"] for r in records] == ["append", "create"]


# --- create --------------------------------------------------------------

def test_create_adds_a_nested_key(character, run):
    assert run(character, "--create", script="coin.gold -> 42\n") == 0
    assert load(character)["coin"]["gold"] == 42


def test_create_writes_a_real_list(character, run):
    """--create must store structure as structure, not as a quoted string."""
    assert run(character, "--create",
               script="active_combat -> =[{monster: Ghoul, hp: 9}]\n") == 0
    assert load(character)["active_combat"] == [{"monster": "Ghoul", "hp": 9}]
    assert "'=" not in character.read_text(encoding="utf-8")
    assert run(character, script="active_combat[0].hp -> -4\n") == 0
    assert load(character)["active_combat"][0]["hp"] == 5


def test_create_writes_a_real_mapping(character, run):
    assert run(character, "--create", script="scratch -> ={x: 1}\n") == 0
    assert load(character)["scratch"] == {"x": 1}


def test_create_writes_a_bare_collection(character, run):
    assert run(character, "--create", script="spells -> [fireball, shield]\n") == 0
    assert load(character)["spells"] == ["fireball", "shield"]


def test_create_strips_the_clobber_prefix_from_scalars(character, run):
    assert run(character, "--create", script="title -> =Ghoulbane\n") == 0
    assert load(character)["title"] == "Ghoulbane"


def test_create_refuses_a_delta(character, run, capsys):
    """There is no current value for a delta to be applied to."""
    assert run(character, "--create", script="coin.gold -> +5\n") == 1
    err = capsys.readouterr().err
    assert "absolute value" in err
    assert "=[item]" in err or '=["Meadcalm"]' in err


def test_create_refuses_append_and_reprimes_absolute_set(character, run, capsys):
    """Issue #3: +ITEM on a missing path needs =[item], not append."""
    assert run(character, "--create",
               script="regions.vale.steadings -> +Meadcalm\n") == 1
    err = capsys.readouterr().err
    assert "absolute value" in err
    assert "+Meadcalm" in err
    assert "=[item]" in err or '=["Meadcalm"]' in err
    assert "nothing was written" in err


def test_create_writes_a_block(character, run):
    assert run(character, "--create", script="backstory -> @END\nOnce.\nEND\n") == 0
    assert load(character)["backstory"] == "Once."


def test_create_refuses_bare_delete_on_missing_path(character, run, capsys):
    """Issue #11: !delete on a missing path must not store the string '!delete'."""
    before = character.read_bytes()
    assert run(character, "--create", script="newkey -> !delete\n") == 1
    assert character.read_bytes() == before
    err = capsys.readouterr().err
    assert "!delete" in err
    assert "=!delete" in err
    assert "newkey" not in load(character)


def test_create_can_still_store_literal_delete_string(character, run):
    """=!delete remains the documented way to write the literal string."""
    assert run(character, "--create", script="tag -> =!delete\n") == 0
    assert load(character)["tag"] == "!delete"


# --- deletion ------------------------------------------------------------

def test_delete_removes_keys(character, run, capsys):
    assert run(character, script="notes -> !delete\nalignment -> !delete\n") == 0
    data = load(character)
    assert "notes" not in data
    assert "alignment" not in data
    assert "(deleted)" in capsys.readouterr().out


def test_delete_mixes_with_edits(character, run):
    assert run(character, script="notes -> !delete\nxp -> +2\n") == 0
    data = load(character)
    assert "notes" not in data
    assert data["xp"] == 2


def test_delete_a_list_element(character, run):
    run(character, script="gear -> +a\ngear -> +b\ngear -> +c\n")
    assert run(character, script="gear[1] -> !delete\n") == 0
    assert load(character)["gear"] == ["a", "c"]


def test_delete_needs_all_for_multiple_matches(character, run):
    assert run(character, script="stats.*.score -> !delete\n") == 1
    assert run(character, "--all", script="stats.*.score -> !delete\n") == 0
    assert "score" not in load(character)["stats"]["str"]


def test_delete_of_missing_path_is_refused(character, run):
    assert run(character, script="nope -> !delete\n") == 1


def test_delete_is_atomic(character, run):
    before = character.read_bytes()
    assert run(character, script="notes -> !delete\nnope -> !delete\n") == 1
    assert character.read_bytes() == before


def test_delete_dry_run_writes_nothing(character, run):
    before = character.read_bytes()
    assert run(character, "--dry-run", script="notes -> !delete\n") == 0
    assert character.read_bytes() == before


def test_delete_preserves_surrounding_comments(character, run):
    assert run(character, script="notes -> !delete\n") == 0
    assert "# Template character sheet." in character.read_text(encoding="utf-8")


def test_a_path_with_spaces_needs_no_shell_quoting(gmsecret, run):
    """Search values with spaces were a documented argv trap; now they are not."""
    assert run(gmsecret, "--create",
               script='fronts -> =[{name: The Hollow Cabal, checked: false}]\n'
                      'fronts[name="The Hollow Cabal"].checked -> true\n') == 0
    assert load(gmsecret)["fronts"][0]["checked"] is True


# --- output --------------------------------------------------------------

def test_json_output(character, run, capsys):
    assert run(character, "--json", script="xp -> +2\n") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["records"][0] == {
        "op": "delta", "path": "xp", "old": 0, "new": 2, "warning": None}


def test_json_carries_reads_and_writes_in_order(character, run, capsys):
    assert run(character, "--json",
               script="level -> ?\nxp -> +2\n") == 0
    records = json.loads(capsys.readouterr().out)["records"]
    assert records[0] == {"op": "read", "path": "level", "value": 1}
    assert records[1]["op"] == "delta"


def test_json_error_output(character, run, capsys):
    assert run(character, "--json", script="nope.nope -> 1\n") == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is False
    assert "error" in payload


def test_json_script_error_output(character, run, capsys):
    """A parse failure must honour --json like any other failure."""
    assert run(character, "--json", script="broken line\n") == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is False


def test_parens_in_quoted_search_value_end_to_end(tmp_path, run, capsys):
    """Issue #17: this failed with a completely empty error message."""
    doc = tmp_path / "t2.yaml"
    doc.write_text(
        "items:\n  - name: Foo (bar)\n    hp: 1\n", encoding="utf-8")
    assert run(doc, script='items[name="Foo (bar)"].hp -> 9\n') == 0
    assert load(doc)["items"][0]["hp"] == 9
    capsys.readouterr()
    assert run(doc, script='items[name="Foo (bar)"].hp -> ?\n') == 0
    assert capsys.readouterr().out.strip() == "9"


def test_an_empty_exception_message_never_reaches_the_caller(
        character, run, capsys, monkeypatch):
    """Issue #17: a bare `raise` must not print `ERROR:  (nothing was...)`."""
    def boom(*args, **kwargs):
        raise NotImplementedError

    monkeypatch.setattr(cli.paths, "resolve_for_write", boom)
    assert run(character, script="xp -> 5\n") == 1
    err = capsys.readouterr().err
    assert "NotImplementedError" in err
    assert "ERROR:  " not in err


# --- dates and timestamps (issues #40, #41) ------------------------------

#: Every temporal spelling YAML distinguishes, plus a lookalike string. `zoned`
#: is deliberately `Z` rather than an offset: ruamel shifts an offset-zoned
#: stamp by its own offset on every save, untouched keys included, so a fixture
#: using one would be testing that upstream bug rather than these.
DATES = (
    "d_date: 2026-08-22\n"
    "d_stamp: 2026-08-22T04:00:00\n"
    "d_zoned: 2026-08-22T04:00:00Z\n"
    "d_text: not-a-date\n"
)


@pytest.fixture
def dated(tmp_path):
    target = tmp_path / "dated.yaml"
    target.write_text(DATES, encoding="utf-8")
    return target


def test_read_gives_a_date_the_documents_spelling(dated, run, capsys):
    """`.isoformat()` invented a midnight a date-only scalar never had."""
    assert run(dated, script="d_date -> ?\n") == 0
    assert capsys.readouterr().out.strip() == "2026-08-22"


def test_read_keeps_the_zone(dated, run, capsys):
    """ruamel parks the zone off tzinfo, where isoformat() cannot see it."""
    assert run(dated, script="d_zoned -> ?\n") == 0
    assert capsys.readouterr().out.strip() == "2026-08-22T04:00:00Z"


def test_writing_a_read_value_back_changes_nothing(dated, run):
    """The whole of issue #40: read, write back, file is byte-identical."""
    before = dated.read_text(encoding="utf-8")
    assert run(dated, script=(
        "d_date -> 2026-08-22\n"
        "d_stamp -> 2026-08-22T04:00:00\n"
        "d_zoned -> 2026-08-22T04:00:00Z\n")) == 0
    assert dated.read_text(encoding="utf-8") == before


def test_write_back_keeps_the_date_type(dated, run):
    assert run(dated, script="d_date -> 2027-01-31\n") == 0
    assert yamlio.is_date_only(load(dated)["d_date"])


def test_a_date_field_still_takes_a_non_date(dated, run):
    """Type preservation only fires where the text parses as the same type."""
    assert run(dated, script="d_date -> tomorrow\n") == 0
    assert load(dated)["d_date"] == "tomorrow"


def test_a_string_field_is_not_turned_into_a_date(dated, run):
    """The value grammar gained no date literal; only the target's type counts."""
    assert run(dated, script="d_text -> 2026-08-22\n") == 0
    assert load(dated)["d_text"] == "2026-08-22"
    assert not yamlio.is_temporal(load(dated)["d_text"])


def test_literal_payload_still_forces_a_string(dated, run):
    """The documented escape hatch for genuinely wanting a string."""
    assert run(dated, script="d_date -> @END\n2026-08-22\nEND\n") == 0
    assert not yamlio.is_temporal(load(dated)["d_date"])


def test_a_type_change_is_never_reported_as_a_no_op(dated, run, capsys):
    """`2026-08-22 -> 2026-08-22` while the document changed (issue #40)."""
    assert run(dated, script="d_date -> @END\n2026-08-22\nEND\n") == 0
    out = capsys.readouterr().out
    assert "d_date  2026-08-22 -> 2026-08-22" in out
    assert "WARNING: d_date changed type (date -> string)" in out


def test_a_true_no_op_stays_quiet(dated, run, capsys):
    assert run(dated, script="d_date -> 2026-08-22\n") == 0
    assert "changed type" not in capsys.readouterr().out


def test_listing_types_dates_and_timestamps(dated, run, capsys):
    """`??` called every one of these `string` (issue #41)."""
    assert run(dated, script="* -> ??\n") == 0
    lines = dict(
        line.split(None, 1) for line in capsys.readouterr().out.splitlines())
    assert lines["d_date"].strip() == "date"
    assert lines["d_stamp"].strip() == "timestamp"
    assert lines["d_zoned"].strip() == "timestamp"
    assert lines["d_text"].strip() == "string"


# --- reads are never blocked by the document's own violations (issue #42) ---

#: A schema the fixture cannot satisfy, so every run below starts from a
#: document that is already invalid before yamledit touches it.
UNSATISFIABLE = '{"type": "object", "required": ["a_key_no_document_has"]}'


@pytest.fixture
def failing_schema(tmp_path):
    target = tmp_path / "strict.json"
    target.write_text(UNSATISFIABLE, encoding="utf-8")
    return str(target)


def test_a_read_works_on_a_document_that_fails_its_schema(
        thin, failing_schema, run, capsys):
    """The read is the answer; a pre-existing violation is not a refusal."""
    assert run(thin, "--schema", failing_schema, script="campaign -> ?\n") == 0
    captured = capsys.readouterr()
    assert captured.out.strip() == str(load(thin)["campaign"])
    assert "WARNING: schema:" in captured.err


def test_a_listing_works_on_a_document_that_fails_its_schema(
        thin, failing_schema, run, capsys):
    """`??` is the tool for exploring a broken file - the case that bit hardest."""
    assert run(thin, "--schema", failing_schema, script="* -> ??\n") == 0
    captured = capsys.readouterr()
    assert "campaign" in captured.out
    assert "WARNING: schema:" in captured.err


def test_a_write_is_still_refused(thin, failing_schema, run, capsys):
    before = thin.read_text(encoding="utf-8")
    assert run(thin, "--schema", failing_schema, script="session_number -> +1\n") == 1
    assert "schema validation failed" in capsys.readouterr().err
    assert thin.read_text(encoding="utf-8") == before


def test_a_mixed_script_is_still_refused(thin, failing_schema, run):
    """One write makes the whole script a write; reads do not launder it."""
    assert run(thin, "--schema", failing_schema,
               script="campaign -> ?\nsession_number -> +1\n") == 1


def test_the_refusal_advice_only_reaches_writes(thin, failing_schema, run, capsys):
    """'--schema-mode warn to write anyway' misdescribed a read-only script."""
    assert run(thin, "--schema", failing_schema, script="campaign -> ?\n") == 0
    assert "write anyway" not in capsys.readouterr().err


def test_violations_reach_json_on_a_read(thin, failing_schema, run, capsys):
    assert run(thin, "--schema", failing_schema, "--json",
               script="campaign -> ?\n") == 0
    body = json.loads(capsys.readouterr().out)
    assert body["ok"] is True
    assert body["schema_violations"]


def test_a_read_only_script_writes_nothing_even_while_warning(
        thin, failing_schema, run):
    before = thin.read_text(encoding="utf-8")
    assert run(thin, "--schema", failing_schema, script="* -> ??\n") == 0
    assert thin.read_text(encoding="utf-8") == before


# --- one line per change, whatever the value holds (issue #39) -----------

def _lines(capsys):
    return [ln for ln in capsys.readouterr().out.splitlines() if ln]


def test_a_multiline_value_is_summarised(tmp_path, run, capsys):
    target = tmp_path / "nl.yaml"
    target.write_text("notes: x\nother: 1\n", encoding="utf-8")
    assert run(target, script="notes -> @N\nfirst line\nsecond line\nN\nother -> 2\n") == 0
    lines = _lines(capsys)
    assert len(lines) == 2, lines
    assert "first line... (2 lines, 22 chars)" in lines[0]
    assert all(str(target) in line for line in lines), "every line keeps its prefix"


def test_a_single_line_block_payload_is_not_summarised(tmp_path, run, capsys):
    """A trailing newline is not a second line - block payloads all carry one."""
    target = tmp_path / "nl.yaml"
    target.write_text("other: 1\n", encoding="utf-8")
    assert run(target, script="other -> @N\njust one line\nN\n") == 0
    assert "-> just one line" in _lines(capsys)[0]


def test_a_multiline_read_in_a_script_is_summarised(tmp_path, run, capsys):
    target = tmp_path / "nl.yaml"
    target.write_text("notes: |\n  first line\n  second line\nother: 1\n",
                      encoding="utf-8")
    assert run(target, script="notes -> ?\nother -> ?\n") == 0
    lines = _lines(capsys)
    assert len(lines) == 2, lines
    # 23, not 22: a `|` block scalar keeps the trailing newline a payload lacks.
    assert lines[0] == "notes: first line... (2 lines, 23 chars)"


def test_a_bare_single_read_stays_verbatim(tmp_path, run, capsys):
    """Documented as capturable from a shell, so it is never abbreviated."""
    target = tmp_path / "nl.yaml"
    target.write_text("notes: |\n  first line\n  second line\n", encoding="utf-8")
    assert run(target, script="notes -> ?\n") == 0
    # Printed exactly as stored, block scalar's own trailing newline included.
    assert capsys.readouterr().out == "first line\nsecond line\n\n"


def test_a_long_single_line_read_is_still_verbatim(tmp_path, run, capsys):
    """Length never abbreviates a read; only newlines do."""
    target = tmp_path / "long.yaml"
    long_value = "w" * (cli.MAX_SHOWN * 2)
    target.write_text("a: {}\nb: 1\n".format(long_value), encoding="utf-8")
    assert run(target, script="a -> ?\nb -> ?\n") == 0
    assert _lines(capsys)[0] == "a: {}".format(long_value)


def test_json_keeps_the_whole_multiline_value(tmp_path, run, capsys):
    target = tmp_path / "nl.yaml"
    target.write_text("notes: x\n", encoding="utf-8")
    assert run(target, "--json",
               script="notes -> @N\nfirst line\nsecond line\nN\n") == 0
    body = json.loads(capsys.readouterr().out)
    assert body["records"][0]["new"] == "first line\nsecond line"


def test_the_value_budget_bounds_each_rendering(tmp_path, run, capsys):
    """MAX_SHOWN is per value and a line carries two of them, so the bound is
    on the rendering rather than on the line, which also carries the path."""
    assert len(cli._render_value("z" * 10_000)) <= cli.MAX_SHOWN
    assert len(cli._render_value("z\n" * 10_000)) <= cli.MAX_SHOWN

    target = tmp_path / "long.yaml"
    target.write_text("a: {}\n".format("w" * (cli.MAX_SHOWN + 1)), encoding="utf-8")
    assert run(target, script="a -> {}\n".format("z" * (cli.MAX_SHOWN + 1))) == 0
    line = _lines(capsys)[0]
    assert line.count("chars)") == 2, "both sides summarised"


# --- an empty OLD must be visible (issue #37) ----------------------------

def test_an_empty_old_value_is_spelled(tmp_path, run, capsys):
    """`campaign   -> X` had a hole where OLD belongs."""
    target = tmp_path / "e.yaml"
    target.write_text('campaign: ""\n', encoding="utf-8")
    assert run(target, script="campaign -> Woundland\n") == 0
    assert "campaign  '' -> Woundland" in capsys.readouterr().out


def test_an_empty_new_value_is_spelled(tmp_path, run, capsys):
    """Both halves of the line go through the same rendering."""
    target = tmp_path / "e.yaml"
    target.write_text("campaign: Woundland\n", encoding="utf-8")
    assert run(target, script="campaign -> @E\n\nE\n") == 0
    assert "Woundland -> ''" in capsys.readouterr().out
    assert load(target)["campaign"] == ""


def test_an_empty_string_is_distinguishable_from_null(tmp_path, run, capsys):
    target = tmp_path / "e.yaml"
    target.write_text('a: ""\nb:\n', encoding="utf-8")
    assert run(target, script="a -> x\nb -> y\n") == 0
    out = capsys.readouterr().out
    assert "a  '' -> x" in out
    assert "b  None -> y" in out


def test_json_still_carries_a_bare_empty_string(tmp_path, run, capsys):
    target = tmp_path / "e.yaml"
    target.write_text('campaign: ""\n', encoding="utf-8")
    assert run(target, "--json", script="campaign -> Woundland\n") == 0
    assert json.loads(capsys.readouterr().out)["records"][0]["old"] == ""
