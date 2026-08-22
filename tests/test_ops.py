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


# Issue #20: a value opening with '{' or '[' states its intent. Falling back to
# the raw string stored the malformed text as a list item, and the caller heard
# about it - if at all - from a schema violation blaming the document, layers
# away from the stray character that caused it.
def test_malformed_inline_mapping_is_refused():
    with pytest.raises(ops.OpError) as excinfo:
        ops.plan([], '+{session: 4, title: Recon})', "log")
    message = str(excinfo.value)
    assert "does not parse" in message
    assert "+{k: v}" in message
    assert "'{session: 4, title: Recon})'" in message


def test_unterminated_inline_forms_are_refused():
    with pytest.raises(ops.OpError, match="does not parse"):
        ops.parse_item("{a: 1")
    with pytest.raises(ops.OpError, match="does not parse"):
        ops.parse_item("[a, b")


def test_malformed_inline_clobber_is_refused():
    with pytest.raises(ops.OpError, match="does not parse"):
        ops.plan(["x"], "={a: 1", "gear")


def test_valid_inline_forms_still_parse():
    assert ops.parse_item("{a: 1}") == {"a": 1}
    assert ops.parse_item("[a, b]") == ["a", "b"]
    assert ops.parse_item("{}") == {}
    assert ops.parse_item("[]") == []


def test_a_brace_that_is_not_the_first_character_is_a_string():
    """The guard keys off the opening character only."""
    assert ops.parse_item("hp{") == "hp{"
    assert ops.parse_item("torch [spare]") == "torch [spare]"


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


# Issue #21: a payload comes from a separate document, which is where a caller
# loses track of its top-level shape. A mismatch against a collection target
# used to land silently - the list became a mapping, or the whole document
# became one nested element - reported as success in an echo far too long to
# eyeball. Both shapes are now refused.
def test_clobbering_a_list_with_a_mapping_payload_is_refused():
    with pytest.raises(ops.OpError, match="top level is a mapping"):
        ops.plan(["a", "b"], "=", "dangers", payload={"name": "front"})


def test_clobbering_a_mapping_with_a_list_payload_is_refused():
    with pytest.raises(ops.OpError, match="top level is a list"):
        ops.plan({"a": 1}, "=", "hp", payload=[{"name": "front"}])


def test_appending_a_list_payload_to_a_list_is_refused():
    with pytest.raises(ops.OpError, match="nest the whole document"):
        ops.plan(["a"], "+", "dangers", payload=[{"name": "one"}])


def test_matching_payload_shapes_still_clobber():
    """The guard is about mismatches only; the correct shapes are untouched."""
    assert ops.plan(["a"], "=", "gear", payload=["b", "c"]).new == ["b", "c"]
    assert ops.plan({"a": 1}, "=", "hp", payload={"b": 2}).new == {"b": 2}


def test_inline_clobber_can_still_restructure():
    """An inline value states the new shape in the script, so it stays legal."""
    assert ops.plan(["a"], "={b: 1}", "gear").new == {"b": 1}
    assert ops.plan({"a": 1}, "=[x]", "gear").new == ["x"]


def test_payload_onto_a_scalar_is_not_a_type_flip():
    assert ops.plan("text", "=", "note", payload={"a": 1}).new == {"a": 1}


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


# --- temporal type preservation (issue #40) ------------------------------

def _dated(text):
    from yamledit import yamlio
    return yamlio.get_editor().load("v: {}\n".format(text))["v"]


def test_a_date_target_keeps_its_type():
    from yamledit import yamlio
    assert yamlio.is_date_only(
        ops.plan(_dated("2026-08-22"), "2027-01-31", "p").new)


def test_a_timestamp_target_keeps_its_type():
    from yamledit import yamlio
    new = ops.plan(_dated("2026-08-22T04:00:00"), "2027-01-31T09:00:00", "p").new
    assert yamlio.is_temporal(new) and not yamlio.is_date_only(new)


def test_a_date_is_not_forced_onto_a_timestamp_target():
    """Mismatched precision stays a string rather than inventing a midnight."""
    assert ops.plan(_dated("2026-08-22T04:00:00"), "2027-01-31", "p").new \
        == "2027-01-31"


def test_a_non_date_target_is_untouched():
    assert ops.plan("hello", "2026-08-22", "p").new == "2026-08-22"


def test_unparseable_text_on_a_date_target_stays_a_string():
    assert ops.plan(_dated("2026-08-22"), "tomorrow", "p").new == "tomorrow"


def test_clobber_onto_a_date_also_keeps_the_type():
    from yamledit import yamlio
    assert yamlio.is_date_only(
        ops.plan(_dated("2026-08-22"), "=2027-01-31", "p").new)


def test_a_payload_is_left_as_the_string_it_is():
    """The escape hatch: literal text never becomes a date."""
    from yamledit import yamlio
    edit = ops.plan(_dated("2026-08-22"), "", "p", payload="2027-01-31")
    assert not yamlio.is_temporal(edit.new)
