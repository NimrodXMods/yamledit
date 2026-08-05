"""The edit verbs: absolute set, numeric delta, and list append/remove.

Ported from the original single-file yamledit. The dispatch order in plan() is
load-bearing and deliberately conservative - see the comment there.

Edits are computed as an inert Edit object first and only written when commit()
is called. That split is what lets --dry-run report exactly what would happen
without touching the document, and it lets the CLI abort a whole batch before
anything has been modified.
"""
import sys

from ruamel.yaml import YAML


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
            raise OpError("cannot assign to the document root")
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

    Normally a scalar via parse_value(), but two extra forms let one operation
    append or remove a whole mapping rather than just a scalar:

      '@FILE' / '@-'    load a full YAML document from FILE (or stdin). Ordinary
                        block-style YAML, so multi-line prose fields work - this
                        is the way to append anything with real text in it.
      '{...}' / '[...]' inline flow-style YAML. Single-line values only.
    """
    if raw.startswith("@"):
        target = raw[1:]
        if target == "-":
            text = sys.stdin.read()
        else:
            with open(target, "r", encoding="utf-8") as handle:
                text = handle.read()
        return _load_yaml_fragment(text)
    if raw[:1] in "{[":
        try:
            return _load_yaml_fragment(raw)
        except Exception:  # noqa: BLE001 - fall back to treating it as a string
            pass
    return parse_value(raw)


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


def plan(old_value, raw_value, path_label):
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
    """
    if raw_value.startswith(CLOBBER_PREFIX):
        new_value = parse_item(strip_clobber(raw_value))
        return Edit(path_label, old_value, new_value,
                    _zero_warning(new_value, path_label), op=OP_SET)

    if isinstance(old_value, list):
        return _plan_list_op(old_value, raw_value, path_label)

    # Any bare assignment onto a mapping would destroy the whole mapping: a
    # scalar replaces it outright, and a '{...}' literal is worse still,
    # becoming a quoted string that merely looks like a mapping. Overwriting a
    # collection is only ever allowed through the explicit '=' form.
    if isinstance(old_value, dict):
        detail = (" (a bare {!r} would be stored as a string)".format(
            raw_value[0]) if raw_value[:1] in "{[" else "")
        raise OpError(
            "{!r} is a mapping{}; use ={} to replace it, or edit a key inside "
            "it".format(path_label, detail, raw_value))

    if is_delta(raw_value):
        if not _is_number(old_value):
            raise OpError(
                "{!r} is not numeric (current value: {!r}), can't apply a "
                "delta".format(path_label, old_value))
        delta = (float(raw_value)
                 if ("." in raw_value or "e" in raw_value.lower())
                 else int(raw_value))
        new_value = old_value + delta
        op = OP_DELTA
    else:
        new_value = parse_value(raw_value)
        op = OP_SET

    return Edit(path_label, old_value, new_value,
                _zero_warning(new_value, path_label), op=op)


def _zero_warning(value, path_label):
    """Callers rely on being told when a number crosses zero."""
    if _is_number(value) and value <= 0:
        return "{} is at or below 0".format(path_label)
    return None


def _plan_list_op(old_value, raw_value, path_label):
    if not raw_value or raw_value[0] not in "+-":
        raise OpError(
            "{!r} is a list; use +ITEM to append, -ITEM to remove an item, or "
            "={} to replace the whole list".format(path_label, raw_value))

    op, item_raw = raw_value[0], raw_value[1:]
    if not item_raw:
        raise OpError(
            "no item given after {!r} for list append/remove".format(op))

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
                "{!r} not found in {!r}, nothing removed".format(
                    item, path_label))
        after = list(before)
        after.remove(item)
        edit_op = OP_REMOVE

        def action(node_coords, _item=item):
            node_coords.node.remove(_item)

    return Edit(path_label, before, after, None, action, op=edit_op)
