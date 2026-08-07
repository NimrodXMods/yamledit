# yamledit

Targeted, low-token edits to YAML files from the command line, with the full YAML Path
query grammar and writes that don't destroy your file.

It is built to be driven by an LLM agent. That shapes two things:

- **Output is terse and parseable.** One line per edit, or `--json` for a structured payload.
- **Guards are aggressive.** The expensive failure is not a few extra tokens, it's a silently
  wrong write to a state file that nobody notices for three sessions. Ambiguous edits are
  refused rather than guessed at.

It ships as a **single self-contained file** carrying every dependency, so it runs anywhere
there is a Python interpreter — no `pip install`, no virtualenv, no per-session setup.

---

## Quick start

```bash
python yamledit.pyz sheet.yaml hp.current -4
# sheet.yaml: hp.current  20 -> 16

python yamledit.pyz sheet.yaml hp.current --get
# 16
```

## Running it

```bash
# Built artifacts - no dependencies required
python dist/yamledit.pyz FILE PATH VALUE
python dist/yamledit.py  FILE PATH VALUE

# From source - needs the dependencies and PYTHONPATH
PYTHONPATH=src python -m yamledit FILE PATH VALUE
```

Two artifacts are produced, both from the same staged tree and behaviourally identical:

| Artifact | Size | Notes |
|---|---|---|
| `dist/yamledit.pyz` | ~486 KB | A stdlib zipapp. Prefer this one. |
| `dist/yamledit.py`  | ~667 KB | Self-extracting single `.py`. Imports its deps from an embedded archive **in memory** — nothing is unpacked to disk, so it works on a read-only filesystem. |

Both bundle their dependencies as pure Python source, so they run on any Python 3.9+
regardless of platform or interpreter build.

---

## Batching — read this part

Batching is the main reason this tool exists in its current form. Every separate invocation
costs a process spawn *and* a tool-call round trip, and the alternative — reading the whole
file to find one number — costs far more tokens than the edit itself. Both queries and
updates take as many arguments as you want in a single call.

### Batch queries

Pass several paths with `--get`. Each result is labelled, so you can pull a whole dashboard
of state in one call without ever reading the file:

```bash
yamledit sheet.yaml hp.current hp.max xp level --get
# hp.current: 18
# hp.max: 20
# xp: 3
# level: 2
```

Queries can be wildcards or searches, and they compose in the same call:

```bash
yamledit sheet.yaml 'stats.*.score' 'gear' 'debilities' --get
```

With `--json` you get one flat `results` array with every match resolved to its concrete
path — including the individual expansions of a wildcard:

```bash
yamledit sheet.yaml hp.current 'stats.*.score' --get --json
```
```json
{
  "ok": true,
  "file": "sheet.yaml",
  "results": [
    {"path": "hp.current", "value": 18},
    {"path": "stats.str.score", "value": 0},
    {"path": "stats.dex.score", "value": 0}
  ]
}
```

### Batch updates

Pass repeated `PATH VALUE` pairs. A whole combat round, or an entire end-of-session
bookkeeping pass, becomes one call:

```bash
yamledit sheet.yaml hp.current -4 xp +1 gear +torch gear -rations debilities +shaky
# sheet.yaml: hp.current  20 -> 16
# sheet.yaml: xp  2 -> 3
# sheet.yaml: gear  ['rope', 'rations'] -> ['rope', 'rations', 'torch']
# sheet.yaml: gear  ['rope', 'rations', 'torch'] -> ['rope', 'torch']
# sheet.yaml: debilities  [] -> ['shaky']
```

Different verbs mix freely in one batch — deltas, absolute sets, list appends and removals:

```bash
yamledit gm.yaml \
    session_number +1 \
    'fronts[0].dangers[0].portents[1].checked' true \
    pause_state.location "The Drowned Chapel" \
    session_log +@recap.yaml
```

**Edits apply in order, and each sees the last one's result.** `xp +1 xp +1` leaves `xp` two
higher, and the reported before/after values chain accordingly — as in the `gear` lines above,
where the removal operates on the list the append just produced.

**The batch is atomic.** Everything happens to an in-memory copy, and the file is written once
at the very end. If any edit fails — bad path, type mismatch, schema violation — nothing is
written and the file is left byte-identical. There is no half-applied state to clean up.

```bash
yamledit sheet.yaml xp +100 hp.currnet 5
# ERROR: 'hp.currnet' does not exist (use --create to add it)
# ...and xp was NOT incremented.
```

Use `--dry-run` to see exactly what a batch would do without touching anything.

---

## Documentation for LLM callers

`--help-llm` prints a single dense reference covering everything an agent needs:
invocation forms, exit codes, the full output and JSON contract, every rule that causes a
refusal (and its fix), and the batching guidance. It links the YAML Path specification rather
than reproducing it.

```bash
python yamledit.pyz --help-llm
```

It needs no other arguments. A `SKILL.md` or system prompt should just tell the model to run
that once, rather than embedding a copy of the docs that will drift.

`--help` remains the normal, shorter human help.

## Path syntax

Paths use the [YAML Path](https://github.com/wwkimball/yamlpath) grammar. Dot and slash
notation are equivalent.

| Syntax | Example | Meaning |
|---|---|---|
| key | `hp.current` | a mapping key |
| `[N]` | `fronts[0].dangers[1]` | list index; negatives count from the end |
| `*` | `stats.*.score` | every immediate child |
| `**` | `**.name` | deep traversal at any depth |
| `[key=value]` | `fronts[name=Ragnar]` | search; also `^` `$` `%` `<` `>` `<=` `>=` `=~` |
| `[!...]` | `fronts[!level=campaign]` | negated search |
| keywords | `npcs[has_child(portents)]` | `has_child` `max` `min` `distinct` `unique` `parent` `name` |
| slices | `session_log[0:3]` | ranges |
| collectors | `(gear)+(inventory)` | combine result sets with `+` `-` `&` |
| quoting | `stats."max hp"` | keys with spaces |
| escaping | `key\.with\.dots` | literal dots in a key |
| slash form | `/hp/current` | same as `hp.current` |

## Value syntax

| Form | Effect |
|---|---|
| `+N` / `-N` | numeric delta against the current value — `hp.current -4` |
| `+ITEM` | append to a list |
| `-ITEM` | remove the first matching element from a list |
| `+{k: v}` | append a short mapping (inline flow YAML, single line only) |
| `+@FILE` / `+@-` | append a whole YAML document from a file or stdin — **use this for anything with multi-line prose** |
| `=VALUE` | **clobber** — replace the node outright, including a whole list or mapping |
| `!delete` | remove the node entirely |
| anything else | absolute set; parsed as int/float/bool/null if it looks like one, else a string |

### Clobbering and deleting

Replacing a whole collection and removing a key are both "I really mean it" operations, so
each has explicit syntax. Nothing else can overwrite a list or a mapping.

```bash
yamledit sheet.yaml gear '=[]'                        # empty the list
yamledit sheet.yaml gear '=[sword, shield]'           # replace it outright
yamledit sheet.yaml gear '=@loadout.yaml'             # replace it from a file
yamledit sheet.yaml hp '={current: 3, max: 9}'        # replace a mapping
```

Without the `=`, a structured value is refused rather than stored as a string that merely
looks like a mapping:

```bash
yamledit sheet.yaml hp '{current: 3, max: 9}'
# ERROR: 'hp' is a mapping; a bare '{' would be stored as a string.
#        Use ={current: 3, max: 9} to replace it, or edit a key inside it
```

Deletion comes in two forms. `--delete` takes bare paths, like `--get`:

```bash
yamledit sheet.yaml notes tmp 'npcs[3]' --delete
# sheet.yaml: notes  hi -> (deleted)
# sheet.yaml: tmp  junk -> (deleted)
# sheet.yaml: npcs[3]  {'name': 'Sera'} -> (deleted)
```

…and the `!delete` value lets deletions interleave with edits in a single batch:

```bash
yamledit sheet.yaml notes '!delete' xp +1 hp.current -4
```

Deleting through a multi-match path still needs `--all`, and deletes are atomic and
`--dry-run`-able like any other edit. To store the literal string `!delete`, clobber it:
`notes '=!delete'`.

## Options

| Flag | Effect |
|---|---|
| `--help-llm` | print the dense full reference written for LLM callers |
| `--version` | print the version and exit |
| `--get` | print values instead of editing |
| `--delete` | delete every node matched by the given bare paths |
| `--json` | structured output (`ok`, `edits`/`results`, `schema_violations`) |
| `--dry-run` | report what would change, write nothing |
| `--create` | allow creating paths that don't exist yet (absolute sets only) |
| `--all` | allow one path to edit *every* node it matches |
| `--schema FILE` | validate the edited document before writing |
| `--schema-mode` | `error` (default, aborts the write) or `warn` (writes anyway) |

### Why `--create` and `--all` are opt-in

Both defaults exist to catch typos. Without `--create`, `hp.currnet 5` is an error instead of
a brand-new field nobody notices. Without `--all`, `stats.*.score 12` is refused rather than
quietly rewriting six values at once:

```bash
yamledit sheet.yaml 'stats.*.score' 12
# ERROR: 'stats.*.score' matches 6 nodes; pass --all to edit them all, or narrow the path
```

Any numeric result at or below zero prints a `WARNING` line, so a character hitting 0 HP can't
pass unnoticed.

---

## Output and exit codes

**Exit `0` on success, `1` on any failure** — and a failure always means nothing was written.
Callers can branch on the exit code alone and never need to parse anything.

Human output is one line per change:

```
sheet.yaml: hp.current  20 -> 16
WARNING: hp.current is at or below 0
sheet.yaml: notes  hi -> (deleted)
```

`--json` gives the same information structured:

```json
{
  "ok": true,
  "file": "sheet.yaml",
  "dry_run": false,
  "edits": [
    {"op": "delta", "path": "hp.current", "old": 20, "new": 16, "warning": null},
    {"op": "append", "path": "gear", "old": ["rope"], "new": ["rope", "torch"], "warning": null}
  ]
}
```

`schema_violations` appears only when there are any, and `hook` only when a hook actually ran.
Failures are `{"ok": false, "error": "..."}`. `--get` uses `results` instead of `edits`, with
`path` and `value` per match.

### The `op` field

Every edit record says what happened, rather than leaving you to infer it:

| `op` | Meaning |
|---|---|
| `set` | absolute assignment, including a `=VALUE` clobber |
| `delta` | numeric `+N` / `-N` applied to the previous value |
| `append` | `+ITEM` added to a list |
| `remove` | `-ITEM` taken out of a list |
| `create` | a path that did not exist, added via `--create` |
| `delete` | the node was removed |

**Switch on `op` rather than inferring from nulls** — inference is ambiguous in both directions. A
`create` and a set on a key that was already `null` both report `old: null`; a `delete` and a node
set to `null` both report `new: null`. Only `op` separates them.

---

## Schema validation

`--schema` validates the document *after* the edits and *before* the write, so a violation
aborts the whole batch and leaves the file untouched.

```bash
yamledit sheet.yaml hp.currnet 5 --create --schema character.schema.yaml
# ERROR: schema validation failed: data.hp must not contain {'currnet'} properties
#        (nothing was written)
```

JSON and YAML schema files are both accepted.

**Schemas should be selectively open.** A schema that's open everywhere can't catch a typo —
under `additionalProperties: true`, `hp.currnet` is simply a valid new field. A schema that's
closed everywhere blocks the legitimate growth these documents need. So close the shapes that
are genuinely fixed (`hp`, `stats.str`) and leave the extensible parts open. See
[`example_assets/schemas/README.md`](example_assets/schemas/README.md) for a worked example.

yamledit never embeds a schema — it only ever accepts one. The schemas in this repository are
test fixtures and examples, **not canonical**.

---

## Config file and hooks

A deployment can ship a `yamledit.yaml` beside the artifact to preset options and run a command
after every successful write — useful when something downstream needs regenerating (an HTML view
of the file, say) and you don't want the caller to have to remember.

```yaml
# yamledit.yaml, next to yamledit.pyz
schema: schemas/character.schema.json   # relative paths resolve from THIS file
schema_mode: error                      # error | warn
json: false                             # make --json the default
hook:
  command: [python, render_sheets.py]   # a plain string is also accepted
  timeout: 30                           # seconds; default 30, 0 or null disables it
  enabled: true                         # default true when a command is present
```

Those four keys — `schema`, `schema_mode`, `json`, `hook` — are the whole accepted set; anything
else is an error.

Discovery, first match wins: `$YAMLEDIT_CONFIG`, then `yamledit.yaml` beside the artifact, then
`$XDG_CONFIG_HOME/yamledit/config.yaml`, then `~/.config/yamledit/config.yaml`. **Precedence is
CLI > config > default**, so an explicit flag always wins.

The config is deliberately *not* a mirror of the CLI. It carries settings that have no flag
(`hook.timeout`, `hook.enabled`), and the safety guards `--create` and `--all` can never be set
from it — they're per-call opt-ins precisely because they relax protections, and a config could
switch them on permanently and invisibly. Trying to set them is a hard error. So is any unknown
key, or malformed YAML: a broken config fails loudly rather than being ignored.

### The hook contract

Hooks run **only after a write actually happened** — never on `--get`, `--dry-run`, or a failed
batch — once per invocation, not per edit. The hook receives:

- the edited file's path as its **final argument**;
- `YAMLEDIT_FILE`, `YAMLEDIT_PATHS` (newline-separated), `YAMLEDIT_VERSION`, `YAMLEDIT_HOOK=1` in
  its **environment**;
- the `--json` payload on **stdin** — deltas only (`op`, `path`, `old`, `new`), never file
  contents. Run the same edit with `--json` to see exactly what a hook will get.

A failing hook **warns on stderr but does not change yamledit's exit code**. The write already
succeeded, and reporting failure would tell a caller its edit didn't land and invite a retry that
corrupts state. Timeouts are killed and warned about. `YAMLEDIT_HOOK=1` also acts as a recursion
guard, so a hook that itself calls yamledit runs exactly once instead of forever.

### Environment variables

These stay off the CLI on purpose — every flag is a line in `--help-llm` that every LLM caller
reads every session.

| Variable | Effect |
|---|---|
| `YAMLEDIT_CONFIG` | use this config file |
| `YAMLEDIT_NO_CONFIG` | skip config discovery entirely |
| `YAMLEDIT_NO_HOOK` | load config normally but never run hooks |
| `YAMLEDIT_SHOW_CONFIG` | print the resolved config and its source to stderr |

> **A config file beside the binary means arbitrary code execution on every edit.** Whoever can
> write that file chooses what runs. That's fine when you control the directory — which is the
> intended deployment — but treat an unfamiliar `yamledit.yaml` the way you'd treat an unfamiliar
> script, and use `YAMLEDIT_NO_CONFIG=1` to bypass it.

## Gotchas

- **Git Bash mangles slash-notation paths.** MSYS path conversion silently turns `/hp/current`
  into `C:/Program Files/Git/hp/current`. Either `export MSYS2_ARG_CONV_EXCL='*'` or use
  PowerShell. Dot notation is unaffected.
- **`dist/` is a snapshot.** Re-run `python build.py` after changing anything in `src/`.
- **Running from source needs `PYTHONPATH=src`.** The bundles don't.
- **Quote paths containing `*`, `[`, `(` or `!`** so your shell doesn't expand them.

## Development

```bash
python -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements.txt pytest

.venv/Scripts/python.exe -m pytest tests/       # full suite
.venv/Scripts/python.exe build.py               # build both artifacts
```

`tests/test_bundle.py` skips itself when `dist/` is empty, so tests pass on a fresh clone;
run `build.py` first to exercise the built artifacts too.

Repository layout:

```
src/yamledit/        paths, ops, yamlio, schema, cli
build.py             produces dist/yamledit.pyz and dist/yamledit.py
tests/               suite, plus small fixture schemas in tests/schemas/
example_assets/      example templates and example (non-canonical) schemas
```

See [CLAUDE.md](CLAUDE.md) for architecture notes and the design constraints behind them.

## Dependencies

`yamlpath`, `ruamel.yaml`, `fastjsonschema` (plus `python-dateutil` and `six`, via yamlpath) —
all pure Python, all bundled. The build fails if a compiled binary or `.pyc` ever reaches the
staged tree, because that portability is the whole point.

## Contributing

This project uses [Conventional Commits](https://www.conventionalcommits.org/en/v1.0.0/#specification)

## License

See the [[LICENSE]] file.