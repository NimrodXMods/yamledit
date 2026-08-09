# AGENTS.md

Guidance for any coding agent working on this repository. `CLAUDE.md` covers
similar ground for Claude Code; this file is the tool-agnostic version and is
not required to stay in lockstep with it.

## What this is

`yamledit` is a CLI for **targeted YAML edits**, designed to be **called by an
LLM**. That drives three non-negotiable properties:

1. **Terse, machine-parseable output** — one `file: path  old -> new` line per
   edit, or a single JSON object under `--json`.
2. **Aggressive write guards** — refuse ambiguous or unsafe mutations rather
   than guess. A wrong silent write is far more expensive than a failed call.
3. **Single-file deliverable** — `dist/yamledit.pyz` and `dist/yamledit.py`
   bundle every dependency as pure Python so the tool runs in ephemeral
   sandboxes with no `pip install`.

Current version lives in `src/yamledit/__init__.py` as `__version__` (only
source of truth). Bump it in the **same commit** as the change.

## Quick commands

```bash
# Setup (Windows paths shown; use bin/ on Unix)
python -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements.txt pytest

# Test
.venv/Scripts/python.exe -m pytest tests/
.venv/Scripts/python.exe -m pytest tests/test_cli.py::test_batch_is_atomic

# Build artifacts
.venv/Scripts/python.exe build.py   # -> dist/yamledit.pyz, dist/yamledit.py

# Run from source
PYTHONPATH=src python -m yamledit FILE <<'EOF'
path -> value
EOF
```

- Source runs need `PYTHONPATH=src` (pytest gets this from `tests/conftest.py`).
- `tests/test_bundle.py` skips when `dist/` is empty — fresh clones test clean.
- Prefer the `.pyz` artifact when exercising the shipped tool.

## Layout

```
src/yamledit/     package (one concern per module)
tests/            pytest suite; contract tests for help, README, version, bundle
build.py          stages pure-Python tree, emits .pyz + self-extracting .py
dist/             built artifacts (generated)
example_assets/   demo schemas/templates only — not canonical schemas
requirements.txt  yamlpath + fastjsonschema (both pure Python)
```

### Module map

| Module | Responsibility |
|--------|----------------|
| `paths.py` | YAML Path resolution via `yamlpath`; write guards (`--all`, `--create`) |
| `ops.py` | Plan/commit verbs; `plan()` returns an inert `Edit` (no mutation yet) |
| `script.py` | Pure script parse: text → operations; file I/O isolated to `_read_file()` |
| `yamlio.py` | Round-trip load/save (ruamel via yamlpath); empty-collection fix |
| `schema.py` | Optional post-edit JSON Schema validation |
| `cli.py` | argparse, apply loop, atomic write, UTF-8 streams, output formatting |
| `config.py` | Optional config file; `artifact_directory()` for next-to-binary discovery |
| `hooks.py` | Post-write hook only; never changes exit code; recursion guard |
| `help_llm.py` | Dense `--help-llm` text (what LLM callers actually read) |

## Design constraints (do not violate)

### Delivery

- **Bundle must stay pure Python.** `build.py` rejects `.exe`/`.so`/`.pyd`/`.dll`
  and ships `.py` sources (not `.pyc`). Do not add deps that pull compiled
  wheels (`jsonschema`, `pydantic` are out; `fastjsonschema` is in).
- **`ruamel` is a PEP 420 namespace package.** zipimport cannot load it without
  a synthesized `ruamel/__init__.py` — `build.py` does this by detection, not
  a hard-coded package list. Dependency bumps often break here first.
- **Never reintroduce PyYAML.** It destroys comments and rewraps prose.
  Round-trip invariants are locked by `tests/test_roundtrip.py`.

### Mutation safety

- **Plan then commit.** `ops.plan()` does not mutate; the apply loop commits.
  That is what makes `--dry-run` truthful and batches abortable.
- **Whole script parses before any apply.** A bad line 9 means line 1 never
  ran. Errors include line numbers.
- **Apply is sequential in memory; write is last.** Later lines see earlier
  results (`xp -> +1` twice adds 2). Schema validation sits between mutation
  and disk. Any failure → file is byte-identical
  (`tests/test_cli.py::test_batch_is_atomic`).
- **List ops mutate `CommentedSeq` in place.** Rebuilding as a plain `list`
  drops comments and anchors.
- **Emptied collections need flow style.** Block-style empty `[]`/`{}` can be
  written outside the parent mapping and break the file. `yamlio.flow_empty_collections()`
  runs at save time (covers `!delete`, `-ITEM`, and pre-existing empties). See issue #2.
- **Collector matches are `NodeCoords`.** Always read through `paths.value_of()`.

### Script grammar

- Ops arrive on **stdin** or `--script FILE` as `PATH -> VALUE`. Argv carries
  **no** operations. Extra positionals after `FILE` are treated as a 2.x caller
  mistake and explained; `--get`/`--delete` are intercepted before argparse.
- **Scalar list search is already supported** via yamlpath self-ref: use `'.'`
  as the attribute (`list[.%"mid"]`, `list[.="exact"]`, `list[.^"prefix"]`, …).
  Do not invent a parallel yamledit-only syntax for it. Keyless forms like
  `list[^"…"]` are invalid; the error message must re-prime the `'.'` form.
- **Block/file sigils are exceptionless:**
  - one `@` → literal text block
  - two `@` → parsed YAML document
  - `<` → the *only* “read a file” form  
  So `+@notes.yaml` is a block delimited by the line `notes.yaml`, not a file
  read. Guessing from dots is forbidden.
- **Payloads skip value parsing, not guards.** They arrive as `payload` with
  `value` holding only the operator. Prose still cannot clobber a mapping
  without `=`.
- **`ops.plan()` dispatch order matters:**  
  `=VALUE` clobber → else list target (`+`/`-` item only) → else payload set →
  else signed number (delta) → else absolute set.  
  Bare `{...}`/`[...]` against a mapping is refused (would store a lookalike string).
- Empty `raw_value` is reachable via payloads; the emptiness check before the
  mapping-brace test is load-bearing (`""[:1] in "{["` is True).

### I/O and hooks

- **Never trust the platform locale.** Decode stdin from `sys.stdin.buffer` as
  UTF-8; reconfigure stdout/stderr before any output (`use_utf8_output()`).
  Locale bugs show up as mojibake on input or `UnicodeEncodeError` *after* a
  successful write (exit 1 on a landed edit → retry corruption).
- **Hooks run only after a real write** — not on dry-run, not on read-only
  scripts, not on failed batches.
- **Hook failure must not change the exit code.** The write already succeeded;
  reporting failure invites a destructive retry. `YAMLEDIT_HOOK=1` is the
  recursion guard. `YAMLEDIT_PATHS` lists paths that *changed* (reads excluded).

### CLI surface is a budget

Every flag is a permanent line in `--help-llm`, which LLM callers re-read every
session.

- **New config keys do not get a CLI flag by default.** Flags only for
  per-call variation.
- Deployment settings → config file (`hook.timeout`, `hook.enabled`, …).
- Occasional human escape hatches → env vars (invisible to `--help-llm`):
  `YAMLEDIT_CONFIG`, `YAMLEDIT_NO_CONFIG`, `YAMLEDIT_NO_HOOK`,
  `YAMLEDIT_SHOW_CONFIG`.
- Config is **not** a mirror of the CLI. `config.ALLOWED_KEYS` is independent.
- Guard flags (`--create`, `--all`) are **never** config-settable.

When you add a CLI flag: update the real parser **and** `help_llm.py`.
`tests/test_help_llm.py` checks FLAGS ↔ parser in both directions.
`help_llm` text is `.format()`ed — double literal braces.

## Versioning

Semver with a **lower** bar than stock practice:

| Bump | When |
|------|------|
| **major** | Any compatibility break: flag, path/value syntax, output/JSON shape, exit-code meaning. Optional for large features. |
| **minor** | Any new feature, however small, or significant functional change. |
| **patch** | Everything else — bugfixes, refactors that touch behavior-adjacent code. Floor for any code change. |

Compatibility surface is wide on purpose: LLM callers depend on flags, the
`FILE: PATH  OLD -> NEW` line format, JSON keys (`records`, `op`, …), and exit
codes (0 success / 1 failure, nothing written on failure). Changing any of those
is a major even if the Python API is untouched.

Historical notes (do not re-spend these exceptions):

- `2.1.0` swapped JSON `deleted` for explicit `op` as a minor while 2.x was
  unreleased — **that latitude is spent**.
- `3.0.0` moved ops to stdin and collapsed JSON to a single `records` array;
  several breaks were bundled deliberately.

## Output contract

- Success: print one edit line per mutation (reads print `path: value`).
- Errors: stderr + exit 1 (under `--json`, a single `{ok: false, ...}` on stdout).
- `--json` success: one object with `ok` and `records`.
- The `<= 0` numeric WARNING is intentional — callers rely on it; do not remove.
- Repo schemas under `example_assets/` and `tests/schemas/` are **fixtures only**.

## Error messages re-prime context

Assume every error is read by an **LLM caller mid-session whose context has
drifted** away from the relevant syntax. A bare "invalid" or "refused" burns
another tool call on a re-guess. Every user-facing error should:

1. **Name what failed** (path, line, rule) — keep the existing terse style.
2. **Re-prime the syntax that usually fixes it** in the same message (example
   form, not a prose tutorial). Prefer the same spelling `--help-llm` teaches.

Examples of the pattern already in the tree:

- Unquoted search with spaces → hint to quote inside the path (`[name="two words"]`).
- Keyless scalar search (`list[^"…"]`) → hint to use `'.'` as the attribute
  (`list[.%"mid"]`, `list[.="exact"]`, …).
- `--create` + `+ITEM` on a missing path → absolute set (`path -> =[item]`).
- Missing read (`path -> ?`) → “reads cannot create”; check path or write with
  `--create`.
- `-ITEM` not in list → `path -> ?` then exact `path -> -exactitem`.

When adding or changing a refusal, ask: *if the model only had this one line of
stderr, could it correct the next attempt without re-reading `--help-llm`?*
If not, extend the message. User-facing script/ops/path errors were audited for
this bar (issue #8); keep new refusals at the same standard. I/O and raw OS
errors stay minimal by design.

## When changing X, also touch Y

| You change… | Also… |
|-------------|--------|
| CLI flag / argparse | `help_llm.py`, version bump, often README |
| Script grammar / value syntax | `tests/test_script.py`, `tests/test_grammar.py`, `--help-llm`, major/minor as appropriate |
| JSON record shape / line format / exit codes | major bump; help_llm; any README examples |
| `ops.plan()` dispatch or guards | `tests/test_ops*.py`, atomic CLI tests |
| yamlio / ruamel settings | `tests/test_roundtrip.py` |
| build packaging / deps | `build.py`, `tests/test_bundle.py`, rebuild `dist/` |
| config keys | `config.ALLOWED_KEYS` + `tests/test_config.py` (not automatically a CLI flag) |
| hooks | `tests/test_hooks.py`; never wire hook failure to exit code |
| version string | only in `src/yamledit/__init__.py` |
| README usage examples | `tests/test_readme.py` may guard them |

## Test map (where to look first)

| Area | Tests |
|------|--------|
| Atomic batch / apply loop | `test_cli.py` |
| Script parse / blocks / files | `test_script.py`, `test_grammar.py` |
| Verb semantics | `test_ops.py`, `test_ops_field.py` |
| Round-trip / comments / prose | `test_roundtrip.py` |
| Schema validation | `test_schema.py` |
| Config | `test_config.py` |
| Hooks | `test_hooks.py` |
| help ↔ parser | `test_help_llm.py` |
| README drift | `test_readme.py` |
| Bundle / pure-Python ship | `test_bundle.py` |
| Version consistency | `test_version.py` |

Run the full suite before claiming done. Prefer a focused test first, then
`pytest tests/`.

## Working style for this repo

- Prefer the smallest change that preserves the contract. This tool’s value is
  **predictable refusal** and **non-destructive failure**, not feature surface.
- Do not “helpfully” reintroduce argv ops, PyYAML, or silent multi-match writes.
- Do not add CLI flags for deployment knobs or rare debug switches.
- Keep modules single-purpose; put path guards in `paths`, verbs in `ops`,
  parsing in `script`, I/O in `yamlio`.
- Commits in this project use conventional-commit style (`fix:`, `feat:`,
  `feat!:`, `doc:`, `chore:`). Match that when asked to commit.
- Do not commit secrets, rewrite unrelated files, or update `dist/` unless the
  task explicitly includes a rebuild/release step.

## Mental model of a successful call

```
read UTF-8 script → parse all lines (fail whole script on first parse error)
  → load YAML (ruamel, preserve comments/quotes)
  → for each op: resolve path → plan Edit → commit in memory
  → optional schema validate
  → if any mutation and not dry-run: save once (flow empty collections)
  → print records
  → if real write: run hook (warn only on failure)
```

Exit 0 only when the call fully succeeded (or dry-run reported cleanly). Exit 1
means the file was not written (except the pathological case of hook/output
bugs after write — those are treated as bugs to prevent, not behaviors to rely on).
