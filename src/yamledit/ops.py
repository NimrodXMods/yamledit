"""The edit verbs: absolute set, numeric delta, and list append/remove.

Ported from the original single-file yamledit. The dispatch order in plan() is
load-bearing and deliberately conservative - see the comment there.

Edits are computed as an inert Edit object first and only written when commit()
is called. That split is what lets --dry-run report exactly what would happen
without touching the document, and it lets the CLI abort a whole batch before
anything has been modified.
"""
from ruamel.yaml import YAML

from yamledit import yamlio


#: Prefix that makes an assignment explicit enough to overwrite a collection.
CLOBBER_PREFIX = "="

#: Value that means "remove this node entirely". To write the literal string,
#: clobber it instead: `=!delete`.
DELETE_SENTINEL = "!delete"


class OpError(Exception):
    """An edit was rejected: wrong type, missing item, or a refused clobber."""


#: Every edit record names its operation explicitly rather than leaving callers
#: to infer one from null-ness. Inference was ambiguous: a created key and an
#: existing key whose value was already null both report `old: null`.
OP_SET = "set"
OP_DELTA = "delta"
OP_APPEND = "append"
OP_REMOVE = "remove"
OP_CREATE = "create"
OP_DELETE = "delete"


class Edit:
    """One pending change: what it would do, and how to actually do it."""

    def __init__(self, path_label, old, new, warning=None, action=None,
                 op=OP_SET):
        self.path = path_label
        self.old = old
        self.new = new
        self.warning = warning
        self.op = op
        self._action = action

    def commit(self, node_coords):
        """Apply this edit to the live document."""
        if self._action is not None:
            self._action(node_coords)
            return
        parent = node_coords.parent
        if parent is None:
            raise OpError(
                "cannot assign to the document root; edit a key path "
                "(e.g. field -> value), not the whole document")
        parent[node_coords.parentref] = self.new


def parse_value(raw):
    """Parse a raw CLI string into bool/int/float/None/str."""
    low = raw.lower()
    if low in ("true", "yes"):
        return True
    if low in ("false", "no"):
        return False
    if low in ("null", "none", "~"):
        return None
    try:
        if "." in raw or "e" in low:
            return float(raw)
        return int(raw)
    except ValueError:
        return raw


def strip_clobber(raw):
    """Remove a leading CLOBBER_PREFIX, if there is one.

    Shared with the CLI's --create branch, which does not go through plan() but
    must strip the prefix identically - leaving it on stored a literal '=' at
    the front of the value.
    """
    if raw.startswith(CLOBBER_PREFIX):
        return raw[len(CLOBBER_PREFIX):]
    return raw


def _load_yaml_fragment(text):
    """Parse a YAML fragment in round-trip mode, so block scalars survive."""
    return YAML(typ="rt").load(text)


def parse_item(raw):
    """Parse the ITEM portion of a +ITEM/-ITEM list operation.

    Normally a scalar via parse_value(), with one extra form:

      '{...}' / '[...]' inline flow-style YAML. Single-line values only.

    Anything larger - multi-line prose, a document from a file - arrives already
    parsed as a payload, resolved by script.py before it ever reaches here.

    Opening with '{' or '[' states the intent unambiguously, so a fragment that
    then fails to parse is a malformed value and is refused as one. Falling back
    to the raw string instead stored the whole malformed text as a list item,
    and the caller found out - if at all - from a schema violation blaming the
    document, several layers away from the stray character that caused it
    (issue #20).
    """
    if raw[:1] in "{[":
        try:
            return _load_yaml_fragment(raw)
        except Exception as exc:  # noqa: BLE001 - any parse failure is the value's
            raise OpError(
                "{!r} opens with {!r} so it is read as inline flow YAML, but it "
                "does not parse ({}). Inline items are single-line flow style: "
                "+{{k: v}} or +[a, b]. For text that merely starts with a "
                "brace, use a literal block: path -> +@END ... END".format(
                    raw, raw[0], _fragment_error_detail(exc))) from exc
    return parse_value(raw)


def _fragment_error_detail(exc):
    """One short clause from a ruamel parse error.

    ruamel reports with a multi-line caret diagram naming "<unicode string>",
    which is noise to a caller who can see their own value quoted in the
    message. Its MarkedYAMLError carries the useful half on .problem ("expected
    ',' or '}', but got '<stream end>'"); the leading "while parsing a flow
    mapping" context is what a naive first-clause split would keep instead.
    """
    detail = " ".join(str(getattr(exc, "problem", "") or "").split())
    if not detail:
        text = " ".join(str(exc).split())
        detail = text.split(' in "<unicode string>"')[0].strip()
    if len(detail) > 120:
        detail = detail[:117] + "..."
    return detail or "invalid YAML"


def is_delta(raw):
    """True when raw is a signed number like +1 or -4.5 (not '-rations')."""
    if not raw or raw[0] not in "+-":
        return False
    try:
        float(raw)
        return True
    except ValueError:
        return False


def _is_number(value):
    """Numeric for arithmetic purposes. bool is an int subclass; exclude it."""
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def plan(old_value, raw_value, path_label, payload=None):
    """Work out what one edit would do, without doing it.

    Dispatch order is significant and intentionally refuses ambiguity:

    0. Value starts with '=' -> clobber. The one way to overwrite a list or a
       mapping wholesale, and the only way to assign a structured value. Being
       explicit is the point: every other form refuses to replace a collection.
    1. Target is a list -> only +ITEM / -ITEM. A bare value against a list is
       refused rather than silently replacing the whole list with a scalar.
    2. Value looks like a signed number -> arithmetic against the current value.
       This is the common case (`hp.current -4`).
    3. Otherwise -> absolute set.

    `payload` carries an already-resolved value from a block or file form, in
    which case raw_value holds only the operator. It short-circuits every parse
    below but none of the guards: a block still may not overwrite a collection
    without '=', because arriving as prose says nothing about whether clobbering
    the node was intended.
    """
    if raw_value.startswith(CLOBBER_PREFIX):
        new_value = (payload if payload is not None
                     else parse_item(strip_clobber(raw_value)))
        if payload is not None:
            _refuse_payload_type_flip(old_value, payload, path_label)
        else:
            new_value = _keep_temporal_type(old_value, new_value)
        return Edit(path_label, old_value, new_value,
                    _zero_warning(new_value, path_label), op=OP_SET)

    if isinstance(old_value, list):
        return _plan_list_op(old_value, raw_value, path_label, payload)

    # Any bare assignment onto a mapping would destroy the whole mapping: a
    # scalar replaces it outright, and a '{...}' literal is worse still,
    # becoming a quoted string that merely looks like a mapping. Overwriting a
    # collection is only ever allowed through the explicit '=' form.
    if isinstance(old_value, dict):
        # `"" in "{["` is True, so the emptiness check is load-bearing: a
        # payload arrives with an empty raw_value and must not index [0].
        detail = (" (a bare {!r} would be stored as a string)".format(
            raw_value[0]) if raw_value[:1] and raw_value[:1] in "{[" else "")
        raise OpError(
            "{!r} is a mapping{}; use ={} to replace it, or edit a key inside "
            "it".format(path_label, detail, raw_value))

    if payload is not None:
        return Edit(path_label, old_value, payload,
                    _zero_warning(payload, path_label), op=OP_SET)

    if is_delta(raw_value):
        if not _is_number(old_value):
            raise OpError(
                "{!r} is not numeric (current value: {!r}), can't apply a "
                "delta; use {} -> VALUE for an absolute set (deltas are "
                "+N/-N on numbers only)".format(
                    path_label, old_value, path_label))
        delta = (float(raw_value)
                 if ("." in raw_value or "e" in raw_value.lower())
                 else int(raw_value))
        new_value = old_value + delta
        op = OP_DELTA
    else:
        new_value = _keep_temporal_type(old_value, parse_value(raw_value))
        op = OP_SET

    return Edit(path_label, old_value, new_value,
                _zero_warning(new_value, path_label), op=op)


def _keep_temporal_type(old_value, new_value):
    """Store a date back onto a date, rather than a string that looks like one.

    Reading `2026-08-22` and writing the same text back used to replace the
    date with a quoted string, and the report called it a no-op because both
    halves rendered identically (issue #40). The value grammar still has no
    date literal - this only fires where the document already holds a date or
    timestamp, preserving the type that is there for the same reason a write
    preserves comments and quoting.

    A payload never reaches here, so `path -> @END ... END` remains the way to
    make a date field genuinely become a string.
    """
    if not isinstance(new_value, str):
        return new_value
    parsed = yamlio.parse_like(new_value, old_value)
    return new_value if parsed is None else parsed


def _refuse_payload_type_flip(old_value, payload, path_label):
    """Refuse a block/file payload whose top level is the wrong shape (issue #21).

    A payload arrives from a whole separate document, which is exactly where a
    caller loses track of its top-level shape: pass a file holding a mapping
    where the target is a list and the list quietly becomes a mapping, reported
    as a success whose echo is thousands of characters of dense YAML. Nothing
    downstream catches it - an open schema validates the wrong shape happily -
    so the shape contract is enforced here.

    Only payloads are refused. An inline `={{a: 1}}` states the new shape right
    there in the script, so a deliberate restructure keeps a way through.
    """
    if isinstance(old_value, list) and isinstance(payload, dict):
        raise OpError(
            "{!r} is a list, but the block/file top level is a mapping; a "
            "whole document of the wrong shape would replace the list "
            "silently. Give a file whose top level is a list (- item per "
            "line), or state the restructure inline with {} -> ={{k: v}}"
            .format(path_label, path_label))
    if isinstance(old_value, dict) and isinstance(payload, list):
        raise OpError(
            "{!r} is a mapping, but the block/file top level is a list; a "
            "whole document of the wrong shape would replace the mapping "
            "silently. Give a file whose top level is a mapping (key: value "
            "per line), or state the restructure inline with {} -> =[item]"
            .format(path_label, path_label))


def _zero_warning(value, path_label):
    """Callers rely on being told when a number crosses zero."""
    if _is_number(value) and value <= 0:
        return "{} is at or below 0".format(path_label)
    return None


def _plan_list_op(old_value, raw_value, path_label, payload=None):
    if not raw_value or raw_value[0] not in "+-":
        raise OpError(
            "{!r} is a list; use +ITEM to append, -ITEM to remove an item, or "
            "={} to replace the whole list".format(path_label, raw_value))

    op, item_raw = raw_value[0], raw_value[1:]
    if payload is not None:
        if op == "+" and isinstance(payload, list):
            # The document being appended is already a list, so the caller
            # almost certainly means its items, not one nested list as a single
            # element - the silent nesting reported in issue #21. Splicing
            # instead would be a guess; refusing names both readings.
            raise OpError(
                "{!r} is a list and the block/file top level is also a list; "
                "+ appends ONE item, which would nest the whole document as a "
                "single element. To replace the list with it use ={}, or "
                "append its items one +ITEM per line (a genuinely nested list "
                "item is {} -> +[a, b] inline)".format(
                    path_label, raw_value[1:] or "@@<FILE", path_label))
        item = payload
    else:
        if not item_raw:
            raise OpError(
                "no item given after {!r} for list append/remove; "
                "e.g. gear -> +torch or gear -> -rations".format(op))
        item = parse_item(item_raw)
    before = list(old_value)

    if op == "+":
        after = before + [item]
        edit_op = OP_APPEND

        def action(node_coords, _item=item):
            # Mutate the CommentedSeq in place; rebuilding it as a plain list
            # would discard ruamel's comment and anchor metadata for the list.
            node_coords.node.append(_item)
    else:
        if item not in old_value:
            raise OpError(
                "{!r} not found in {!r}, nothing removed; "
                "{} -> ? to list items, or {} -> -exactitem "
                "(must match the full value)".format(
                    item, path_label, path_label, path_label))
        after = list(before)
        after.remove(item)
        edit_op = OP_REMOVE

        def action(node_coords, _item=item):
            node_coords.node.remove(_item)

    return Edit(path_label, before, after, None, action, op=edit_op)
