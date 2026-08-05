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
        "path": "xp", "old": 0, "new": 2, "warning": None}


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


def test_preprocess_argv_separates_flags_from_positionals():
    assert preprocess_argv(["f.yaml", "gear", "-rations"]) == [
        "--", "f.yaml", "gear", "-rations"]
    assert preprocess_argv(["f.yaml", "hp", "-4", "--json"]) == [
        "--json", "--", "f.yaml", "hp", "-4"]
    assert preprocess_argv(["--schema", "s.json", "f.yaml", "x", "-1"]) == [
        "--schema", "s.json", "--", "f.yaml", "x", "-1"]
