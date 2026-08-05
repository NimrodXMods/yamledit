#!/usr/bin/env python3
"""
yamledit.py - targeted, low-token edits to a YAML file.

Usage:
    python3 yamledit.py FILE PATH VALUE       # set or delta-adjust PATH to VALUE
    python3 yamledit.py FILE PATH --get       # just print the current value

PATH is dotted, with optional [N] list indices, e.g.:
    hp.current
    stats.str.score
    fronts[0].dangers[0].portents[1].checked

VALUE rules:
    - If PATH points at a LIST, VALUE must start with + or -:
        +ITEM  -> append ITEM to the list
        -ITEM  -> remove the first list element equal to ITEM
      ITEM is normally parsed as bool/int/float/null/string, but two other
      forms are recognized, for appending a whole dict/mapping entry (e.g.
      a new session_log entry) rather than just a scalar:
        +{key: value, key2: value2}   -> inline flow-style YAML (one-liner
                                          mappings/lists only - no embedded
                                          newlines, so unsuitable for a
                                          multi-line recap field)
        +@FILE                        -> load a full YAML document from
                                          FILE (a plain block-style YAML
                                          file, so multi-line string fields
                                          work fine) and append/remove that
                                          as the item. Use +@- to read the
                                          YAML document from stdin instead
                                          of a file.
      Any other VALUE against a list is rejected (no accidental clobbering of
      the whole list into a scalar).
    - Otherwise, if VALUE starts with + or - and the rest parses as a number ->
      DELTA (added to the current numeric value). This is the common case:
      `hp.current -4` subtracts 4 and prints the new total.
    - Otherwise -> ABSOLUTE SET. Parsed as int, float, true/false/null if it looks
      like one, else stored as a plain string.

Examples:
    python3 yamledit.py ragnar_warrior.yaml hp.current -4
        -> ragnar_warrior.yaml: hp.current  20 -> 16

    python3 yamledit.py ragnar_warrior.yaml xp +1
        -> ragnar_warrior.yaml: xp  2 -> 3

    python3 yamledit.py mystico_wizard.yaml hp.current -12
        -> mystico_wizard.yaml: hp.current  8 -> -4
           WARNING: hp.current is at or below 0

    python3 yamledit.py campaign_gmsecret.yaml "fronts[0].dangers[0].portents[1].checked" true
        -> campaign_gmsecret.yaml: fronts[0].dangers[0].portents[1].checked  False -> True

    python3 yamledit.py ragnar_warrior.yaml gear +torch
        -> ragnar_warrior.yaml: gear  ['rope', 'rations'] -> ['rope', 'rations', 'torch']

    python3 yamledit.py ragnar_warrior.yaml gear -rations
        -> ragnar_warrior.yaml: gear  ['rope', 'rations', 'torch'] -> ['rope', 'torch']

    python3 yamledit.py campaign_gmsecret.yaml session_log '+{session_number: 4, title: "Aerial recon"}'
        -> appends that mapping as a new session_log entry (short, no
           multi-line fields - fine for inline flow-style YAML)

    python3 yamledit.py campaign_gmsecret.yaml session_log +@new_entry.yaml
        -> loads new_entry.yaml (ordinary block-style YAML, so a multi-line
           recap field is no problem) and appends it as a new session_log
           entry - the way to do this for anything with real prose in it

    python3 yamledit.py ragnar_warrior.yaml hp.current --get
        -> 16

Any numeric field that ends up <= 0 after an edit prints a WARNING line, so you
can't silently miss a character (or anything else numeric) hitting zero.
"""
import argparse
import re
import sys

import yaml

PATH_TOKEN_RE = re.compile(r"([^.\[\]]+)|\[(\d+)\]")


def parse_path(path):
    tokens = []
    for name, idx in PATH_TOKEN_RE.findall(path):
        if name:
            tokens.append(name)
        elif idx != "":
            tokens.append(int(idx))
    if not tokens:
        raise ValueError(f"Couldn't parse path: {path!r}")
    return tokens


def navigate(root, tokens):
    """Return (parent_container, final_key) for the given path tokens."""
    node = root
    for t in tokens[:-1]:
        try:
            node = node[t]
        except (KeyError, IndexError, TypeError) as e:
            raise KeyError(f"Path segment {t!r} not found (or wrong type) while navigating") from e
    return node, tokens[-1]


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


def parse_item(raw):
    """Parse the ITEM portion of a +ITEM/-ITEM list operation.

    Normally just defers to parse_value() (scalar). Two extra forms let a
    +ITEM/-ITEM append/remove a whole dict/mapping (or nested list), not
    just a scalar:
      '@FILE' / '@-' -> load a full YAML document from FILE (or stdin for
                         '@-') and use that as the item. Block-style YAML,
                         so multi-line string fields work.
      '{...}' / '[...]' -> parse as inline flow-style YAML/JSON. Only
                            useful for short, single-line values.
    """
    if raw.startswith("@"):
        target = raw[1:]
        text = sys.stdin.read() if target == "-" else open(target).read()
        return yaml.safe_load(text)
    if raw[:1] in "{[":
        try:
            return yaml.safe_load(raw)
        except yaml.YAMLError:
            pass  # fall through and treat it as a plain string
    return parse_value(raw)


def is_delta(raw):
    if not raw or raw[0] not in "+-":
        return False
    try:
        float(raw)
        return True
    except ValueError:
        return False


def preprocess_argv(argv):
    """Argparse only auto-accepts a leading '-' token as positional when it
    looks like a negative number (e.g. -4). A value like '-rations' (list
    removal) would otherwise be mistaken for an unrecognized option. If
    there are exactly 3 positional-looking tokens (file, path, value) and
    the value starts with '-', insert '--' to force positional treatment.
    """
    known_flags = {"-h", "--help", "--get"}
    positionals = [a for a in argv if a not in known_flags]
    flags = [a for a in argv if a in known_flags]
    if len(positionals) == 3 and positionals[2].startswith("-"):
        file_, path_, value_ = positionals
        return flags + [file_, path_, "--", value_]
    return argv


def main():
    ap = argparse.ArgumentParser(description="Targeted low-token YAML field edits.",
                                  formatter_class=argparse.RawDescriptionHelpFormatter,
                                  epilog=__doc__)
    ap.add_argument("file", help="YAML file to edit")
    ap.add_argument("path", help="Dotted/indexed path, e.g. hp.current or fronts[0].name")
    ap.add_argument("value", nargs="?", default=None,
                     help="New value, or +N/-N for a delta. Omit with --get.")
    ap.add_argument("--get", action="store_true", help="Just print the current value, don't edit")
    args = ap.parse_args(preprocess_argv(sys.argv[1:]))

    with open(args.file) as f:
        data = yaml.safe_load(f)

    tokens = parse_path(args.path)
    parent, key = navigate(data, tokens)

    if isinstance(parent, dict):
        exists = key in parent
    elif isinstance(parent, list):
        exists = isinstance(key, int) and 0 <= key < len(parent)
    else:
        exists = False

    if not exists:
        print(f"ERROR: {args.path!r} does not exist in {args.file}", file=sys.stderr)
        sys.exit(1)

    old_value = parent[key]

    if args.get:
        print(old_value)
        return

    if args.value is None:
        print("ERROR: no value given (use --get to just read)", file=sys.stderr)
        sys.exit(1)

    if isinstance(old_value, list):
        if not args.value or args.value[0] not in "+-":
            print(f"ERROR: {args.path!r} is a list; use +ITEM to append or "
                  f"-ITEM to remove an item (whole-list overwrite isn't supported)",
                  file=sys.stderr)
            sys.exit(1)
        op, item_raw = args.value[0], args.value[1:]
        if not item_raw:
            print(f"ERROR: no item given after {op!r} for list append/remove", file=sys.stderr)
            sys.exit(1)
        item = parse_item(item_raw)
        new_value = list(old_value)
        if op == "+":
            new_value.append(item)
        else:
            if item not in new_value:
                print(f"ERROR: {item!r} not found in {args.path!r}, nothing removed", file=sys.stderr)
                sys.exit(1)
            new_value.remove(item)
    elif is_delta(args.value):
        if not isinstance(old_value, (int, float)):
            print(f"ERROR: {args.path!r} is not numeric (current value: {old_value!r}), "
                  f"can't apply a delta", file=sys.stderr)
            sys.exit(1)
        delta = float(args.value) if ("." in args.value or "e" in args.value.lower()) else int(args.value)
        new_value = old_value + delta
    else:
        new_value = parse_value(args.value)

    parent[key] = new_value

    with open(args.file, "w") as f:
        yaml.dump(data, f, sort_keys=False, allow_unicode=True, default_flow_style=False)

    print(f"{args.file}: {args.path}  {old_value} -> {new_value}")
    if isinstance(new_value, (int, float)) and new_value <= 0:
        print(f"WARNING: {args.path} is at or below 0")


if __name__ == "__main__":
    main()
