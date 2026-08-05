"""CLI behaviour: batching, atomicity, output modes, and argument handling."""
import json

from yamledit import yamlio
from yamledit.cli import preprocess_argv


def load(path):
    return yamlio.load(path)


def test_single_edit(character, run, capsys):
    assert run(character, "xp", "+3") == 0
    assert load(character)["xp"] == 3
    assert "xp  0 -> 3" in capsys.readouterr().out


def test_batch_applies_every_pair(character, run):
    assert run(character, "hp.max", "20", "hp.current", "20", "xp", "+1") == 0
    data = load(character)
    assert data["hp"]["max"] == 20
    assert data["hp"]["current"] == 20
    assert data["xp"] == 1


def test_repeated_deltas_on_one_path_accumulate(character, run):
    """Each edit must see the previous one's result, not the starting value."""
    assert run(character, "xp", "+1", "xp", "+1", "xp", "+1") == 0
    assert load(character)["xp"] == 3


def test_later_edit_sees_earlier_list_change(character, run, capsys):
    assert run(character, "gear", "+torch", "gear", "+rope",
               "gear", "-torch") == 0
    assert load(character)["gear"] == ["rope"]
    # The reported before/after values chain rather than all showing the
    # document's original state.
    assert "['torch', 'rope'] -> ['rope']" in capsys.readouterr().out


def test_batch_is_atomic(character, run):
    """A failure part-way through must leave the file byte-identical."""
    before = character.read_bytes()
    assert run(character, "xp", "+100", "hp.currnet", "5") == 1
    assert character.read_bytes() == before


def test_schema_failure_leaves_file_untouched(character, run, tmp_path):
    schema = tmp_path / "s.json"
    schema.write_text(json.dumps({
        "type": "object",
        "properties": {"hp": {
            "type": "object", "additionalProperties": False,
            "properties": {"current": {"type": "integer"},
                           "max": {"type": "integer"}}}},
    }), encoding="utf-8")

    before = character.read_bytes()
    assert run(character, "hp.currnet", "5", "--create", "--schema", schema) == 1
    assert character.read_bytes() == before


def test_dry_run_writes_nothing(character, run, capsys):
    before = character.read_bytes()
    assert run(character, "xp", "+5", "--dry-run") == 0
    assert character.read_bytes() == before
    assert "[dry-run]" in capsys.readouterr().out


def test_odd_argument_count_is_rejected(character, run):
    assert run(character, "xp") == 1


def test_get_prints_bare_value(character, run, capsys):
    assert run(character, "level", "--get") == 0
    assert capsys.readouterr().out.strip() == "1"


def test_get_labels_multiple_matches(character, run, capsys):
    assert run(character, "stats.*.score", "--get") == 0
    out = capsys.readouterr().out
    assert "stats.str.score: 0" in out
    assert len(out.strip().splitlines()) == 6


def test_json_output(character, run, capsys):
    assert run(character, "xp", "+2", "--json") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["edits"][0] == {
        "op": "delta", "path": "xp", "old": 0, "new": 2, "warning": None}


def test_json_error_output(character, run, capsys):
    assert run(character, "nope.nope", "1", "--json") == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is False
    assert "error" in payload


def test_zero_warning_is_reported(character, run, capsys):
    assert run(character, "hp.current", "-4") == 0
    assert "WARNING" in capsys.readouterr().out


def test_multi_match_write_needs_all_flag(character, run):
    assert run(character, "stats.*.score", "12") == 1
    assert run(character, "stats.*.score", "12", "--all") == 0
    assert load(character)["stats"]["cha"]["score"] == 12


def test_create_adds_a_nested_key(character, run):
    assert run(character, "coin.gold", "42", "--create") == 0
    assert load(character)["coin"]["gold"] == 42


def test_create_writes_a_real_list(character, run):
    """--create must store structure as structure, not as a quoted string.

    Asserted against the file on disk rather than the printed record: the bug
    this covers reported a correctly-parsed list while writing a string, so a
    test on the record or the exit code would have passed throughout.
    """
    assert run(character, "active_combat", "=[{monster: Ghoul, hp: 9}]",
               "--create") == 0
    assert load(character)["active_combat"] == [{"monster": "Ghoul", "hp": 9}]
    assert "'=" not in character.read_text(encoding="utf-8")
    # And the created structure is addressable by a follow-up edit.
    assert run(character, "active_combat[0].hp", "-4") == 0
    assert load(character)["active_combat"][0]["hp"] == 5


def test_create_writes_a_real_mapping(character, run):
    assert run(character, "scratch", "={x: 1}", "--create") == 0
    assert load(character)["scratch"] == {"x": 1}


def test_create_writes_a_bare_collection(character, run):
    """The bare '[...]' form has no existing collection to endanger."""
    assert run(character, "spells", "[fireball, shield]", "--create") == 0
    assert load(character)["spells"] == ["fireball", "shield"]


def test_create_strips_the_clobber_prefix_from_scalars(character, run):
    assert run(character, "title", "=Ghoulbane", "--create") == 0
    assert load(character)["title"] == "Ghoulbane"


def test_create_refuses_a_delta(character, run):
    """There is no current value for a delta to be applied to."""
    assert run(character, "coin.gold", "+5", "--create") == 1


def test_list_append_and_remove_via_cli(character, run):
    assert run(character, "gear", "+torch", "gear", "+rope") == 0
    assert load(character)["gear"] == ["torch", "rope"]
    assert run(character, "gear", "-torch") == 0
    assert load(character)["gear"] == ["rope"]


def test_dashed_list_item_is_not_read_as_a_flag(character, run):
    """`-rations` must be a value, not an unknown option."""
    run(character, "gear", "+rations")
    assert run(character, "gear", "-rations") == 0
    assert load(character)["gear"] == []


def test_clobber_replaces_a_whole_list(character, run):
    run(character, "gear", "+torch")
    assert run(character, "gear", "=[]") == 0
    assert load(character)["gear"] == []


def test_clobber_replaces_a_mapping(character, run):
    assert run(character, "hp", "={current: 3, max: 9}") == 0
    assert load(character)["hp"] == {"current": 3, "max": 9}


def test_bare_structured_value_against_a_mapping_is_refused(character, run):
    """It would be stored as a string that merely looks like a mapping."""
    assert run(character, "hp", "{current: 3, max: 9}") == 1
    assert load(character)["hp"]["current"] == 0


def test_clobber_from_a_file(character, run, tmp_path):
    fragment = tmp_path / "loadout.yaml"
    fragment.write_text("- sword\n- shield\n", encoding="utf-8")
    assert run(character, "gear", "=@{}".format(fragment)) == 0
    assert load(character)["gear"] == ["sword", "shield"]


def test_clobber_a_scalar_still_works(character, run):
    assert run(character, "notes", "=plain text") == 0
    assert load(character)["notes"] == "plain text"


def test_delete_flag_removes_keys(character, run, capsys):
    assert run(character, "notes", "alignment", "--delete") == 0
    data = load(character)
    assert "notes" not in data
    assert "alignment" not in data
    assert "(deleted)" in capsys.readouterr().out


def test_delete_sentinel_mixes_with_edits(character, run):
    assert run(character, "notes", "!delete", "xp", "+2") == 0
    data = load(character)
    assert "notes" not in data
    assert data["xp"] == 2


def test_delete_a_list_element(character, run):
    run(character, "gear", "+a", "gear", "+b", "gear", "+c")
    assert run(character, "gear[1]", "--delete") == 0
    assert load(character)["gear"] == ["a", "c"]


def test_delete_needs_all_for_multiple_matches(character, run):
    assert run(character, "stats.*.score", "--delete") == 1
    assert run(character, "stats.*.score", "--delete", "--all") == 0
    assert "score" not in load(character)["stats"]["str"]


def test_delete_of_missing_path_is_refused(character, run):
    assert run(character, "nope", "--delete") == 1


def test_delete_is_atomic(character, run):
    before = character.read_bytes()
    assert run(character, "notes", "nope", "--delete") == 1
    assert character.read_bytes() == before


def test_delete_dry_run_writes_nothing(character, run):
    before = character.read_bytes()
    assert run(character, "notes", "--delete", "--dry-run") == 0
    assert character.read_bytes() == before


def test_delete_preserves_surrounding_comments(character, run):
    assert run(character, "notes", "--delete") == 0
    assert "# Template character sheet." in character.read_text(encoding="utf-8")


def test_literal_delete_string_can_be_written(character, run):
    assert run(character, "notes", "=!delete") == 0
    assert load(character)["notes"] == "!delete"


def test_get_and_delete_are_mutually_exclusive(character, run):
    assert run(character, "notes", "--get", "--delete") == 1


def test_preprocess_argv_separates_flags_from_positionals():
    assert preprocess_argv(["f.yaml", "gear", "-rations"]) == [
        "--", "f.yaml", "gear", "-rations"]
    assert preprocess_argv(["f.yaml", "hp", "-4", "--json"]) == [
        "--json", "--", "f.yaml", "hp", "-4"]
    assert preprocess_argv(["--schema", "s.json", "f.yaml", "x", "-1"]) == [
        "--schema", "s.json", "--", "f.yaml", "x", "-1"]


# Callers reaching for '--' (which they never need - a dashed value is routed to
# the positionals wherever it appears) put options after it, where they become
# ordinary PATH VALUE pairs. Under --create that exited 0, wrote a key named
# '--schema', and skipped the schema check, all silently.

def test_dashed_value_needs_no_separator(character, run):
    """The reason '--' is unnecessary in the first place."""
    assert run(character, "gear", "+rations") == 0
    assert run(character, "gear", "-rations") == 0
    assert load(character)["gear"] == []


def test_option_as_path_is_refused_even_with_create(character, run, capsys):
    before = character.read_bytes()
    assert run(character, "--", "gear", "-rations", "--schema", "s.json",
               "--create") == 1
    assert character.read_bytes() == before
    assert "looks like an option" in capsys.readouterr().err


def test_boolean_option_as_path_is_refused(character, run):
    assert run(character, "--", "xp", "+1", "--json", "1") == 1


def test_unknown_double_dash_path_is_refused(character, run):
    """A typo'd flag is option-like too, and would otherwise create a key."""
    assert run(character, "--", "xp", "+1", "--shcema", "s.json",
               "--create") == 1


def test_swallowed_value_flag_is_refused(character, run, capsys):
    """--schema in a VALUE slot keeps the pair count even, so it needs its own
    guard: it would validate nothing while appearing to have been requested."""
    before = character.read_bytes()
    assert run(character, "--", "xp", "+1", "notes", "--schema") == 1
    assert character.read_bytes() == before
    assert "never took effect" in capsys.readouterr().err


def test_get_refuses_option_like_paths(character, run):
    assert run(character, "--", "xp", "--json", "--get") == 1


def test_known_boolean_flag_as_value_is_refused(character, run):
    """`xp +1 notes --json` silently stored '--json' as text and produced no
    JSON. A known long option is never a real value."""
    before = character.read_bytes()
    assert run(character, "--", "xp", "+1", "notes", "--json") == 1
    assert character.read_bytes() == before


def test_removing_a_dashed_list_item_still_works(character, run):
    """`--foo` as a VALUE is the removal of the item '-foo', not an option."""
    assert run(character, "gear", "+-foo") == 0
    assert "-foo" in load(character)["gear"]
    assert run(character, "gear", "--foo") == 0
    assert "-foo" not in load(character)["gear"]
