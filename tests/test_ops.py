"""The edit verbs and their guards."""
import pytest

from yamledit import ops


def test_absolute_set_parses_scalars():
    assert ops.plan("x", "42", "p").new == 42
    assert ops.plan("x", "4.5", "p").new == 4.5
    assert ops.plan("x", "true", "p").new is True
    assert ops.plan("x", "null", "p").new is None
    assert ops.plan("x", "hello", "p").new == "hello"


def test_delta_adds_to_current_value():
    assert ops.plan(20, "-4", "hp").new == 16
    assert ops.plan(2, "+1", "xp").new == 3
    assert ops.plan(1.5, "+0.5", "x").new == 2.0


def test_delta_on_non_numeric_is_refused():
    with pytest.raises(ops.OpError, match=r"not numeric.*absolute set"):
        ops.plan("", "-4", "name")


def test_delta_on_bool_is_refused():
    """bool is an int subclass; arithmetic on it is a mistake, not a feature."""
    with pytest.raises(ops.OpError, match=r"not numeric.*\+N/-N"):
        ops.plan(True, "-1", "flag")


def test_zero_crossing_warns():
    assert ops.plan(4, "-4", "hp").warning is not None
    assert ops.plan(8, "-12", "hp").warning is not None
    assert ops.plan(8, "-1", "hp").warning is None


def test_whole_list_overwrite_is_refused():
    """A bare value against a list must not silently replace the list."""
    with pytest.raises(ops.OpError, match="replace the whole list"):
        ops.plan(["rope"], "torch", "gear")


def test_clobber_prefix_replaces_a_list():
    assert ops.plan(["rope"], "=[]", "gear").new == []
    assert ops.plan(["rope"], "=[a, b]", "gear").new == ["a", "b"]


def test_clobber_prefix_replaces_a_mapping():
    assert ops.plan({"a": 1}, "={b: 2}", "m").new == {"b": 2}


def test_bare_structured_value_against_a_mapping_is_refused():
    with pytest.raises(ops.OpError, match="stored as a string"):
        ops.plan({"a": 1}, "{b: 2}", "m")


def test_bare_scalar_against_a_mapping_is_refused():
    """`hp 20` would silently destroy the whole {current, max} mapping."""
    with pytest.raises(ops.OpError, match="is a mapping"):
        ops.plan({"current": 20, "max": 20}, "20", "hp")


def test_delta_against_a_mapping_is_refused():
    with pytest.raises(ops.OpError, match="is a mapping"):
        ops.plan({"current": 20, "max": 20}, "-4", "hp")


def test_list_append_and_remove():
    assert ops.plan(["rope"], "+torch", "gear").new == ["rope", "torch"]
    assert ops.plan(["rope", "torch"], "-rope", "gear").new == ["torch"]


def test_removing_absent_item_is_refused():
    with pytest.raises(ops.OpError) as raised:
        ops.plan(["rope"], "-torch", "gear")
    message = str(raised.value)
    assert "nothing removed" in message
    assert "-> ?" in message
    assert "-exactitem" in message


def test_empty_item_is_refused():
    with pytest.raises(ops.OpError, match=r"no item given.*\+torch"):
        ops.plan(["rope"], "+", "gear")


def test_inline_flow_mapping_item():
    edit = ops.plan([], "+{session: 4, title: Recon}", "log")
    assert edit.new == [{"session": 4, "title": "Recon"}]


def test_payload_appends_without_parsing_the_value():
    """Block and file forms arrive already resolved; the operator is all that
    is left in the value, so nothing about the item can be misread as syntax."""
    edit = ops.plan([], "+", "log", payload="a -> b: 'quoted' — dash")
    assert edit.new == ["a -> b: 'quoted' — dash"]


def test_payload_may_be_multi_line():
    edit = ops.plan([], "+", "log", payload="one\ntwo")
    assert edit.new == ["one\ntwo"]


def test_payload_may_be_a_mapping():
    edit = ops.plan([], "+", "log", payload={"session": 5})
    assert edit.new == [{"session": 5}]


def test_payload_removes_from_a_list():
    edit = ops.plan(["rope", "rations"], "-", "gear", payload="rations")
    assert edit.new == ["rope"]


def test_payload_clobbers_a_collection():
    edit = ops.plan({"a": 1}, "=", "m", payload={"b": 2})
    assert edit.new == {"b": 2}


def test_bare_payload_is_an_absolute_set():
    edit = ops.plan("old", "", "note", payload="new text")
    assert edit.new == "new text"
    assert edit.op == ops.OP_SET


def test_bare_payload_onto_a_collection_is_still_refused():
    """A block does not become a licence to overwrite a mapping; = is."""
    with pytest.raises(ops.OpError, match="is a mapping"):
        ops.plan({"a": 1}, "", "m", payload="text")


def test_is_delta_distinguishes_numbers_from_dashed_items():
    assert ops.is_delta("-4")
    assert ops.is_delta("+1.5")
    assert not ops.is_delta("-rations")
    assert not ops.is_delta("torch")
