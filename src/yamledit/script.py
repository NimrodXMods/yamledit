"""The script grammar: one operation per line, uniformly `PATH -> OP`.

This layer exists so that no part of an instruction has to survive the shell.
A script arrives on stdin (typically inside a quoted heredoc, where no expansion
happens at all), through a pipe, or from --script FILE; in every case the text
reaches here byte for byte, so there is exactly one grammar to know and nothing
anywhere needs escaping.

Parsing is deliberately pure - text in, operations out - with the single
exception of the `<` file forms, whose reads are isolated in _read_file(). That
keeps the whole grammar testable without touching a document.

Values are handed on to ops.py untouched, with one exception: the block and file
forms resolve here into an already-parsed `payload`, leaving `value` holding just
the operator. ops.plan() then uses the payload directly instead of parsing a
string, which is what lets a value contain newlines, quotes and arrows freely.
"""
import re

from yamledit import ops

#: Splits PATH from VALUE. Only the first occurrence counts, so a value may
#: contain further arrows without any escape mechanism: `note -> a -> b` sets
#: the string 'a -> b'.
SEPARATOR = "->"

#: Value that means "read this path instead of writing it".
READ_SENTINEL = "?"

#: Value that means "list the paths this expression matches, without their
#: values". Discovery is otherwise only possible by reading the raw file, which
#: is the anti-pattern this tool exists to remove (issue #27) - and `** -> ?`
#: is no answer on a populated document, where echoing every leaf value costs
#: more than the file itself.
PATHS_SENTINEL = "??"

READ = "read"
PATHS = "paths"
WRITE = "write"

#: `[OP]@[@][<]NAME` - the operator is optional (a bare block is an absolute
#: set), one '@' is literal text and two is a parsed YAML document, and '<' -
#: the only file marker in the grammar - makes NAME a filename rather than a
#: block delimiter.
_BLOCK_RE = re.compile(r"^([+\-=]?)@(@?)(<?)(.+)$")


class ScriptError(Exception):
    """A script line could not be parsed. Always names the line number."""


class Op:
    """One parsed operation, ready for the CLI to resolve and apply."""

    def __init__(self, path, value, kind, line, payload=None):
        self.path = path
        self.value = value
        self.kind = kind
        self.line = line
        #: Pre-resolved value for the block and file forms; None otherwise.
        self.payload = payload

    def __repr__(self):  # pragma: no cover - debugging aid
        return "Op({!r} -> {!r}, {}, line {})".format(
            self.path, self.value, self.kind, self.line)


def parse(text):
    """Parse a whole script into a list of Op, or raise ScriptError."""
    lines = text.splitlines()
    operations = []
    index = 0

    while index < len(lines):
        raw = lines[index]
        number = index + 1
        index += 1

        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue

        path, value = _split(stripped, number)
        if value == READ_SENTINEL:
            operations.append(Op(path, value, READ, number))
            continue
        if value == PATHS_SENTINEL:
            operations.append(Op(path, value, PATHS, number))
            continue

        match = _BLOCK_RE.match(value)
        if match is None:
            operations.append(Op(path, value, WRITE, number))
            continue

        operator, doubled, from_file, name = match.groups()
        as_yaml = bool(doubled)
        if from_file:
            body = _read_file(name, number)
        else:
            body, index = _consume_block(lines, index, name, number)
        payload = _load(body, as_yaml, number)
        operations.append(Op(path, operator, WRITE, number, payload))

    if not operations:
        return _fail(
            None,
            "the script is empty - nothing to do; send PATH -> VALUE lines on "
            "stdin (or --script FILE); reads are path -> ?")
    return operations


def _split(stripped, number):
    """Split one line on its first separator, rejecting an empty half."""
    head, found, tail = stripped.partition(" {} ".format(SEPARATOR))
    if not found:
        # A line ending in the separator has no trailing space to match on.
        if stripped.endswith(" " + SEPARATOR):
            return _fail(
                number,
                "no value after {!r}; expected PATH {} VALUE "
                "(reads: path {} ?)".format(
                    SEPARATOR, SEPARATOR, SEPARATOR))
        return _fail(
            number,
            "no {!r} separator (spaces around {} are required). "
            "Every line is `PATH {} VALUE`; to read a path, "
            "use `PATH {} ?`".format(
                SEPARATOR, SEPARATOR, SEPARATOR, SEPARATOR))

    path, value = head.strip(), tail.strip()
    if not path:
        return _fail(
            number,
            "no path before {!r}; expected PATH {} VALUE "
            "(reads: path {} ?)".format(
                SEPARATOR, SEPARATOR, SEPARATOR))
    if not value:
        return _fail(
            number,
            "no value after {!r}; expected PATH {} VALUE "
            "(reads: path {} ?)".format(
                SEPARATOR, SEPARATOR, SEPARATOR))
    return path, value


def _consume_block(lines, index, delimiter, number):
    """Collect body lines up to a line exactly equal to the delimiter.

    Nothing inside a block is interpreted: a '#' is body text, a blank line is
    kept, and an arrow is just an arrow. That is the whole point of the form.
    """
    body = []
    while index < len(lines):
        if lines[index] == delimiter:
            return "\n".join(body), index + 1
        body.append(lines[index])
        index += 1
    return _fail(
        number,
        "block opened here was never closed - no line reading {!r}; "
        "close with a line that is exactly the delimiter".format(delimiter))


def _read_file(name, number):
    try:
        with open(name, "r", encoding="utf-8") as handle:
            text = handle.read()
    except OSError as exc:
        return _fail(number, "could not read {}: {}".format(name, exc))
    # One trailing newline is an artifact of the file ending, not content.
    return text[:-1] if text.endswith("\n") else text


def _load(body, as_yaml, number):
    if not as_yaml:
        return body
    try:
        return ops._load_yaml_fragment(body + "\n")
    except Exception as exc:  # noqa: BLE001 - any parse failure is the caller's
        return _fail(number, _yaml_body_error(exc))


def _yaml_body_error(exc):
    """Name the sigil that fixes a `@@` body that is really prose (issue #34).

    Reaching for @@ on prose is a natural mistake - the sigils differ by one
    character, and prose is full of colons. What came back was ruamel's parser
    talking, with a caret diagram and no mention of the single-@ form that
    fixes it, so the likely next move is re-quoting the prose or escaping the
    colon. Both fail again.

    The two sigils are orthogonal axes, not an escaping problem, so the message
    points at the axis: one @ is literal text, two is a YAML document. That is
    the whole reason the block form exists - nothing inside it needs escaping.
    """
    return (
        "the @@ body is parsed as a YAML document and does not parse ({}). "
        "For prose, use one @ instead of two: `path -> @END ... END` stores "
        "the text exactly as written, colons and all. Two @ is only for a "
        "YAML document.".format(ops._fragment_error_detail(exc)))


def _fail(number, message):
    if number is None:
        raise ScriptError(message)
    raise ScriptError("line {}: {}".format(number, message))
