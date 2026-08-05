# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Overview

`yamledit` makes targeted, low-token edits to YAML files from the CLI. It is designed to be called
*by an LLM*, so its output is terse and machine-parseable and its guards are aggressive — the
expensive failure is not a few extra tokens, it is a silently wrong write to a state file that
nobody notices for three sessions.

The consumer is a skill running in an ephemeral sandbox whose filesystem resets between turns, so
`pip install` at runtime is not available. **That constraint drives the whole design**: the
deliverable is a single self-contained file carrying all its dependencies.

## Commands

```bash
python -m venv .venv && .venv/Scripts/python.exe -m pip install -r requirements.txt pytest
.venv/Scripts/python.exe -m pytest tests/          # full suite
.venv/Scripts/python.exe -m pytest tests/test_cli.py::test_batch_is_atomic   # single test
.venv/Scripts/python.exe build.py                  # -> dist/yamledit.pyz and dist/yamledit.py
```

Running from source needs `PYTHONPATH=src` (`tests/conftest.py` handles this for pytest).
`tests/test_bundle.py` skips itself when `dist/` is empty, so a fresh clone tests clean.

## Architecture

Five modules under `src/yamledit/`, each with one job:

- **`paths.py`** — all path resolution is delegated to `yamlpath`. This is the single most important
  structural decision: it buys the entire YAML Path grammar (8 segment types, 9 search operators,
  7 search keywords, collectors, anchors, slices, dot *and* slash notation) for free. What yamlpath
  has no concept of is an *unsafe* mutation, so `resolve_for_write()` adds the guards: a path
  matching several nodes is refused without `--all`, a path matching nothing is refused without
  `--create`.
- **`ops.py`** — the verbs. `plan()` returns an inert `Edit` rather than mutating; that split is what
  makes `--dry-run` truthful and lets a batch abort before anything has changed.
- **`yamlio.py`** — round-trip load/save.
- **`schema.py`** — optional post-edit JSON Schema validation.
- **`cli.py`** — argparse, the batch driver, and output formatting.
- **`config.py`** — the optional config file. Note `artifact_directory()`: locating "next to the
  script" is genuinely awkward, because inside the `.pyz` `__file__` is
  `.../yamledit.pyz/yamledit/config.py` (the archive is a path *component*, not a directory), and in
  the self-extracting build `__file__` is the synthetic `<yamledit>/...` the in-memory loader
  stamps. Hence `sys.argv[0]` first, with an `__file__` walk-up as fallback.
- **`hooks.py`** — the post-write hook. It fires only after a real write, never on `--get`,
  `--dry-run`, or a failed batch. A failing hook **must not** change the exit code: the write
  already succeeded, and reporting failure would tell the model its edit didn't land and invite a
  retry that corrupts state. `YAMLEDIT_HOOK=1` in the child is the recursion guard — without it a
  hook that calls yamledit re-triggers itself forever.
- **`help_llm.py`** — the `--help-llm` reference. This is the documentation LLM callers actually
  read, so it must stay true: `tests/test_help_llm.py` checks its FLAGS section against the real
  parser in both directions. Add a CLI flag and that test fails until it's documented. It is
  handled in `main()` *before* argparse, since `FILE` is a required positional and the flag has to
  work alone. Note the text is `.format()`ed, so literal braces in it must be doubled.

### Things that will bite you

- **Never reintroduce PyYAML.** The predecessor used `safe_load`/`dump`, which has no
  comment-preserving mode: it silently ate every comment and turned multi-line prose into escaped
  one-liners that degraded further each round-trip. `tests/test_roundtrip.py` exists to keep that
  fixed. `yamlio.get_editor()` reuses yamlpath's `Parsers.get_yaml_editor()` (already sets
  `preserve_quotes=True` and `width=maxsize` — the default width of 80 rewraps prose) and forces
  `explicit_start=False`, since its default would add a `---` to files that never had one.
- **List edits mutate the `CommentedSeq` in place.** Rebuilding a list as a plain `list` would
  discard ruamel's comment and anchor metadata. See the `action` closures in `ops._plan_list_op`.
- **Collector queries return nested `NodeCoords`, not values.** Read values through
  `paths.value_of()`, which unwraps them; using `.node` directly prints object reprs.
- **`ruamel` is a PEP 420 namespace package** and `zipimport` cannot load those. `build.py`
  synthesizes `ruamel/__init__.py` into the staging tree. This is the most likely thing to break
  after a dependency bump, which is why it is detected rather than hard-coded.
- **The bundle must stay pure Python.** `build.py` fails the build if any `.exe`/`.so`/`.pyd`/`.dll`
  reaches the staged tree, and ships `.py` sources rather than `.pyc` (bytecode is pinned to one
  interpreter's magic number). This is also why `jsonschema` and `pydantic` are disqualified as
  dependencies — both pull compiled Rust wheels. `fastjsonschema` is pure Python with zero deps.
- **`preprocess_argv` partitions argv by hand** and inserts `--`, because argparse rejects a
  leading-`-` positional like `-rations` as an unknown option. Its `BOOLEAN_FLAGS`/`VALUE_FLAGS`
  sets must be updated whenever a CLI option is added, or that option will be parsed as a path.

### Ordering rules that matter

- The value dispatch in `ops.plan()` is order-sensitive: `=VALUE` → clobber (checked first, so it
  can bypass the collection guards); else list target → `+ITEM`/`-ITEM` only; else signed-number →
  delta arithmetic; else absolute set. A bare `{...}`/`[...]` against a mapping is refused, because
  the absolute-set branch would store it as a string that merely looks like a mapping — that was a
  real bug, not a hypothetical.
- Deletion has two entry points that must stay in sync: the `--delete` flag (bare paths, via
  `run_delete`) and the `!delete` sentinel value inside a normal batch. Both funnel through
  `cli.delete_matches()`, so guards and reporting are shared.
- In `cli.run_edit()`, planning happens before any mutation, mutation happens only in memory, and
  the file is written last. Schema validation sits between mutation and write. Any failure at any
  stage means the file is never touched — `tests/test_cli.py::test_batch_is_atomic` asserts the file
  is byte-identical.

## The CLI surface is a budget

**A new config option does not get a CLI flag by default.** Add a flag only when something genuinely
needs to vary per call. Every flag is a line in `--help-llm`, which every LLM caller reads every
session, so flags cost context on every invocation forever.

Consequences worth knowing before you add anything:

- Settings that belong to a deployment rather than a call go in the config file. `hook.timeout` and
  `hook.enabled` have no flag and are not getting one.
- Controls a human needs occasionally — escape hatches, debugging — are environment variables, which
  are invisible to `--help-llm`: `YAMLEDIT_CONFIG`, `YAMLEDIT_NO_CONFIG`, `YAMLEDIT_NO_HOOK`,
  `YAMLEDIT_SHOW_CONFIG`.
- The config is **not** a mirror of the CLI in either direction. `config.ALLOWED_KEYS` is its own
  table, deliberately not derived from the argparse parser.
- The guard flags (`--create`, `--all`) are never settable from config. They are per-call opt-ins
  precisely because they disable protections; a config could switch them on permanently and
  invisibly for every future invocation.

## Versioning

Semver, defined in `src/yamledit/__init__.py` as `__version__` — the single source of truth,
surfaced by `--version` and in the `--help-llm` header.

**Bump it in the same commit as the change.** The thresholds here are deliberately lower than
stock semver:

| Part | When |
|---|---|
| **major** | Required for any compatibility break — a changed flag, path or value syntax, output/JSON shape, or exit-code meaning. Optional for a subjectively large feature addition. |
| **minor** | Any new feature at all, however small, or a significant functional change. |
| **patch** | Everything else. Any bugfix, any touching of the code at all — a patch bump is the floor, not an exception. |

One documented exception, so it isn't mistaken for the policy being ignored: `2.1.0` replaced the
`deleted` flag in JSON records with an explicit `op` field — an output-contract break that would
normally force a major. It was taken as a minor because 2.x had never been released or consumed and
the shape was still in flux. **That latitude is now spent**: the output shape is settled, and
breaking it from here does require a major.

`2.0.0` is the rewrite of the original single-file script; that rewrite broke compatibility
(new flags, `=` clobber syntax, YAML Path grammar), hence the major.

Note the compatibility surface is unusually wide here: LLM callers depend on the flags, the
`FILE: PATH  OLD -> NEW` line format, the JSON keys, and the exit codes. Changing any of those
is a major bump even if the Python API is untouched.

## Conventions

- Errors go to stderr and return 1; success prints one `file: path  old -> new` line per edit.
  Under `--json` both go to stdout as a single object with an `ok` field.
- The `<= 0` numeric WARNING is intentional and callers rely on it — don't "clean it up".
- Schemas in this repo are **test fixtures only**, never canonical; the real schema for any document
  type lives with that document type. See `example_assets/schemas/README.md`.
