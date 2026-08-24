"""The stdin script grammar: one operation per line, uniformly PATH -> OP.

The whole point of this layer is that nothing in a script needs escaping, so
most of these tests are punctuation the argv form could not carry.
"""
import pytest

from yamledit import script


def parse(text):
    return script.parse(text)


def test_a_line_splits_into_path_and_value():
    ops = parse("hp.current -> -4\n")
    assert len(ops) == 1
    assert ops[0].path == "hp.current"
    assert ops[0].value == "-4"
    assert ops[0].kind == script.WRITE
    assert ops[0].line == 1


def test_several_lines_keep_their_order():
    ops = parse("xp -> +1\ngear -> +torch\ngear -> -rations\n")
    assert [(op.path, op.value) for op in ops] == [
        ("xp", "+1"), ("gear", "+torch"), ("gear", "-rations")]


def test_question_mark_is_a_read():
    ops = parse("hp.current -> ?\n")
    assert ops[0].kind == script.READ
    assert ops[0].path == "hp.current"


def test_reads_and_writes_mix_in_one_script():
    ops = parse("hp.current -> ?\nhp.current -> -4\nhp.current -> ?\n")
    assert [op.kind for op in ops] == [script.READ, script.WRITE, script.READ]


def test_delete_sentinel_stays_a_write():
    ops = parse("notes -> !delete\n")
    assert ops[0].kind == script.WRITE
    assert ops[0].value == "!delete"


def test_only_the_first_separator_splits():
    """No escape mechanism is needed: later arrows belong to the value."""
    ops = parse("note -> pre -> post\n")
    assert ops[0].path == "note"
    assert ops[0].value == "pre -> post"


def test_a_path_may_contain_spaces_and_brackets():
    ops = parse('fronts[name="Long quoted name"] -> !delete\n')
    assert ops[0].path == 'fronts[name="Long quoted name"]'
    assert ops[0].value == "!delete"


def test_a_value_may_contain_spaces_unquoted():
    """The separator is what removes the need to quote multi-word values."""
    ops = parse("title -> The Hollow Cabal\n")
    assert ops[0].value == "The Hollow Cabal"


def test_surrounding_whitespace_is_trimmed():
    ops = parse("   hp.current   ->   -4   \n")
    assert ops[0].path == "hp.current"
    assert ops[0].value == "-4"


def test_blank_and_comment_lines_are_ignored():
    ops = parse("\n# a comment\nxp -> +1\n\n   # indented comment\n")
    assert len(ops) == 1
    assert ops[0].path == "xp"


def test_line_numbers_count_ignored_lines():
    ops = parse("# comment\n\nxp -> +1\n")
    assert ops[0].line == 3


def test_a_line_without_a_separator_is_refused():
    with pytest.raises(script.ScriptError, match=r"line 1.*spaces around"):
        parse("hp.current -4\n")


def test_arrow_without_spaces_is_refused():
    """Issue #14: PATH->VALUE without spaces is not a valid separator."""
    with pytest.raises(script.ScriptError, match=r"spaces around"):
        parse("hp.current->-4\n")


def test_an_empty_path_is_refused():
    with pytest.raises(script.ScriptError, match=r"line 1.*PATH -> VALUE"):
        parse(" -> +1\n")


def test_an_empty_value_is_refused():
    with pytest.raises(script.ScriptError, match=r"line 1.*path -> \?"):
        parse("xp ->\n")


def test_an_empty_script_is_refused():
    with pytest.raises(script.ScriptError, match=r"empty.*PATH -> VALUE"):
        parse("\n# nothing here\n")


# --- blocks -------------------------------------------------------------

def test_literal_block_becomes_a_verbatim_string():
    ops = parse("session_log -> +@END\nfirst line\nsecond line\nEND\n")
    assert len(ops) == 1
    assert ops[0].value == "+"
    assert ops[0].payload == "first line\nsecond line"


def test_literal_block_keeps_every_punctuation_mark():
    """This is the case from dungeon-world-skill#5."""
    body = "The Cabal's envoy said \"no\" — twice. Costs: 3 coin; see note #4."
    ops = parse("session_log -> +@END\n{}\nEND\n".format(body))
    assert ops[0].payload == body


def test_a_hash_inside_a_block_is_body_text_not_a_comment():
    ops = parse("note -> +@END\n# not a comment\nEND\n")
    assert ops[0].payload == "# not a comment"


def test_a_blank_line_inside_a_block_is_kept():
    ops = parse("note -> +@END\na\n\nb\nEND\n")
    assert ops[0].payload == "a\n\nb"


def test_an_arrow_inside_a_block_is_body_text():
    ops = parse("note -> +@END\nwhatever -> you -> like\nEND\n")
    assert ops[0].payload == "whatever -> you -> like"


def test_yaml_block_is_parsed_as_a_document():
    ops = parse("fronts -> +@@END\nname: The Cabal\ndangers: []\nEND\n")
    assert ops[0].payload == {"name": "The Cabal", "dangers": []}


def test_a_block_terminator_must_match_the_whole_line():
    ops = parse("note -> +@END\nENDING\nEND\n")
    assert ops[0].payload == "ENDING"


def test_an_unterminated_block_is_refused():
    with pytest.raises(script.ScriptError, match=r"END.*exactly the delimiter"):
        parse("note -> +@END\nbody\n")


def test_operations_continue_after_a_block():
    ops = parse("note -> +@END\nbody\nEND\nxp -> +1\n")
    assert len(ops) == 2
    assert ops[1].path == "xp"
    assert ops[1].line == 4


def test_clobber_composes_with_a_block():
    ops = parse("note -> =@END\nbody\nEND\n")
    assert ops[0].value == "="
    assert ops[0].payload == "body"


# --- files --------------------------------------------------------------

def test_literal_file_becomes_a_verbatim_string(tmp_path):
    source = tmp_path / "recap.txt"
    source.write_text("line one\nline two\n", encoding="utf-8")
    ops = parse("session_log -> +@<{}\n".format(source))
    assert ops[0].value == "+"
    assert ops[0].payload == "line one\nline two"


def test_yaml_file_is_parsed_as_a_document(tmp_path):
    source = tmp_path / "front.yaml"
    source.write_text("name: The Cabal\ndangers: []\n", encoding="utf-8")
    ops = parse("fronts -> +@@<{}\n".format(source))
    assert ops[0].payload == {"name": "The Cabal", "dangers": []}


def test_clobber_composes_with_a_file(tmp_path):
    source = tmp_path / "full.yaml"
    source.write_text("a: 1\n", encoding="utf-8")
    ops = parse("root -> =@@<{}\n".format(source))
    assert ops[0].value == "="
    assert ops[0].payload == {"a": 1}


def test_removal_composes_with_a_file(tmp_path):
    source = tmp_path / "item.yaml"
    source.write_text("name: rations\n", encoding="utf-8")
    ops = parse("gear -> -@@<{}\n".format(source))
    assert ops[0].value == "-"
    assert ops[0].payload == {"name": "rations"}


def test_a_missing_file_is_refused_with_its_line(tmp_path):
    with pytest.raises(script.ScriptError, match="line 1"):
        parse("note -> +@<{}\n".format(tmp_path / "nope.txt"))


def test_at_without_a_marker_is_an_ordinary_value():
    """'<' is the only thing that means 'read a file'."""
    ops = parse("email -> a@b.com\n")
    assert ops[0].value == "a@b.com"
    assert ops[0].payload is None


def test_a_dotted_block_name_is_a_delimiter_not_a_path():
    """The rule is exceptionless, so +@notes.yaml opens a block."""
    ops = parse("note -> +@notes.yaml\nbody\nnotes.yaml\n")
    assert ops[0].payload == "body"


# Issue #27: `??` is discovery, so it has to parse as its own kind rather than
# as a write of the literal string "??".
def test_a_double_question_mark_parses_as_a_paths_listing():
    ops = parse("current_location.** -> ??\n")
    assert ops[0].kind == script.PATHS
    assert ops[0].path == "current_location.**"


def test_a_single_question_mark_is_still_a_read():
    assert parse("hp -> ?\n")[0].kind == script.READ


def test_a_longer_question_run_is_an_ordinary_value():
    """Only the exact sentinel is special; '???' is a string."""
    op = parse("note -> ???\n")[0]
    assert op.kind == script.WRITE
    assert op.value == "???"


# --- a @@ body that is really prose (issue #34) --------------------------

PROSE = ('pause_state.situation -> @@SIT\n'
         'Night. The party cracked the seal.\n'
         'The Wound "knows" it. Next: they must run.\n'
         'SIT\n')


def _prose_error():
    with pytest.raises(script.ScriptError) as caught:
        parse(PROSE)
    return str(caught.value)


def test_a_prose_body_under_two_sigils_names_the_one_sigil_form():
    """The fix is dropping a sigil, which the raw parser error never said."""
    message = _prose_error()
    assert "one @ instead of two" in message
    assert "@END ... END" in message


def test_it_still_says_what_the_parser_objected_to():
    assert "mapping values are not allowed here" in _prose_error()


def test_it_does_not_suggest_escaping():
    """The sigils are orthogonal axes; nothing inside a block needs escaping."""
    message = _prose_error().lower()
    assert "escap" not in message and "quote" not in message


def test_the_caret_diagram_is_gone():
    """ruamel's multi-line diagram names '<unicode string>', which is noise."""
    message = _prose_error()
    assert "<unicode string>" not in message
    assert "^" not in message


def test_the_line_number_survives():
    assert _prose_error().startswith("line 1:")


def test_a_genuine_yaml_body_still_parses():
    op = parse("stats -> @@S\nstr: 16\ndex: 12\nS\n")[0]
    assert op.payload == {"str": 16, "dex": 12}
