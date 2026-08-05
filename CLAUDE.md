# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Overview

Single-script tool: `yamledit.py` makes targeted, low-token edits to a YAML file from the CLI. It is
designed to be called *by an LLM*, so both its input and output are deliberately terse.

```
python3 yamledit.py FILE PATH VALUE    # set, delta-adjust, or list append/remove
python3 yamledit.py FILE PATH --get    # print current value only
```

Only external dependency is PyYAML. No build, no test suite, no linter, no packaging configured.
Verify changes by editing a scratch YAML file and reading it back with `--get`.

## Key design points

- **Whole-file round-trip, not format preserving.** `yaml.safe_load` → mutate the loaded object in
  place → `yaml.dump(sort_keys=False, default_flow_style=False)`. Comments, anchors, and original
  quoting/formatting are lost on every write. Any request to preserve them means switching to
  `ruamel.yaml`.
- **Path handling.** `parse_path` (via `PATH_TOKEN_RE`) turns `fronts[0].dangers[1].checked` into a
  token list mixing `str` keys and `int` indices. `navigate` walks all but the last token and returns
  `(parent, final_key)` so the caller reads and assigns through the parent. Paths must already
  exist — `main` rejects anything missing rather than creating keys.
- **Value dispatch in `main` is order-sensitive.** Target is a list → only `+ITEM` / `-ITEM`
  (whole-list overwrite is deliberately blocked); else `is_delta` numeric `+N`/`-N` → arithmetic on
  the current value; else `parse_value` absolute set.
- **`parse_value` vs `parse_item`.** `parse_item` handles the ITEM half of a list op and adds two
  forms beyond scalars: `@FILE` / `@-` loads a full block-style YAML document (the way to append
  entries containing multi-line prose), and `{...}` / `[...]` parses inline flow YAML.
- **`preprocess_argv`** inserts `--` before a leading-`-` third positional so `-rations` isn't parsed
  as an option. Its `known_flags` set must be updated whenever a new CLI flag is added.
- **`<= 0` numeric results print a WARNING line** on purpose — callers rely on it to notice a value
  hitting zero.

## Conventions

- Errors go to stderr with `sys.exit(1)`; success prints exactly one `file: path  old -> new` line.
  Keep output minimal.
- The module docstring doubles as the `--help` epilog — update it whenever behavior changes.
