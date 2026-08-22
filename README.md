# yamledit

Targeted, low-token edits to YAML files from the command line, with the full YAML Path
query grammar and writes that don't destroy your file.

Software for LLMs, by LLMs. (Well ok so they needed some human assistance.)

It is built to be driven by an LLM agent. That shapes two things:

- **Output is terse and parseable.** One line per edit, or `--json` for a structured payload.
- **Guards are aggressive.** The expensive failure is not a few extra tokens, it's a silently
  wrong write to a state file that nobody notices for three sessions. Ambiguous edits are
  refused rather than guessed at.

It ships as a **single self-contained file** carrying every dependency, so it runs anywhere
there is a Python interpreter — no `pip install`, no virtualenv, no per-session setup.

---

## Quick start

Operations are read from **stdin**, one per line, as `PATH -> VALUE`:

```bash
python yamledit.pyz sheet.yaml <<'EOF'
hp.current -> -4
hp.current -> ?
EOF
# sheet.yaml: hp.current  20 -> 16
# hp.current: 16
```

### Why stdin

Because the shell is the problem. Passing edits as arguments means every value has to survive
shell quoting *and* yamledit's value grammar *and* YAML escaping, all at once — and prose with
an apostrophe, an em-dash or a `$` in it loses that fight. Inside a **quoted** heredoc
(`<<'EOF'`) the shell expands nothing at all, so there is one grammar to learn and nothing,
anywhere, needs escaping.

## Running it

```bash
# Built artifacts - no dependencies required
python dist/yamledit.pyz FILE < script
python dist/yamledit.py  FILE --script script

# From source - needs the dependencies and PYTHONPATH
PYTHONPATH=src python -m yamledit FILE < script
```

The script can arrive three ways: a heredoc, a plain pipe, or `--script FILE` (`-` means
stdin). The heredoc is the one to teach; the others exist for callers without a POSIX shell,
including harnesses that invoke the binary with no shell at all.

Two artifacts are produced, both from the same staged tree and behaviourally identical:

| Artifact | Size | Notes |
|---|---|---|
| `dist/yamledit.pyz` | ~486 KB | A stdlib zipapp. Prefer this one. |
| `dist/yamledit.py`  | ~667 KB | Self-extracting single `.py`. Imports its deps from an embedded archive **in memory** — nothing is unpacked to disk, so it works on a read-only filesystem. |

Both bundle their dependencies as pure Python source, so they run on any Python 3.10+
regardless of platform or interpreter build. (yamlpath 3.9+ dropped 3.9 and earlier.)

---

## Batching — read this part

Batching is the main reason this tool exists in its current form. Every separate invocation
costs a process spawn *and* a tool-call round trip, and the alternative — reading the whole
file to find one number — costs far more tokens than the edit itself. One script does as many
reads and writes as you want.

### Reads and writes in one script

A read is just another line, written `PATH -> ?`. So a whole dashboard of state, the edits
that act on it, and the confirmation afterwards are a single call:

```bash
yamledit sheet.yaml <<'EOF'
hp.current -> ?
hp.max -> ?
hp.current -> -4
xp -> +1
gear -> +torch
gear -> -rations
debilities -> +shaky
hp.current -> ?
EOF
# hp.current: 20
# hp.max: 20
# sheet.yaml: hp.current  20 -> 16
# sheet.yaml: xp  2 -> 3
# sheet.yaml: gear  ['rope', 'rations'] -> ['rope', 'rations', 'torch']
# sheet.yaml: gear  ['rope', 'rations', 'torch'] -> ['rope', 'torch']
# sheet.yaml: debilities  [] -> ['shaky']
# hp.current: 16
```

Reads can be wildcards or searches, and every match is resolved to its concrete path:

```bash
yamledit sheet.yaml <<'EOF'
stats.*.score -> ?
EOF
# stats.str.score: 0
# stats.dex.score: 0
# ...
```

A script whose only operation is a single read prints the bare value instead, so it stays
trivially consumable:

```bash
HP=$(yamledit sheet.yaml <<'EOF'
hp.current -> ?
EOF
)
```

Different verbs mix freely — deltas, absolute sets, list appends and removals, deletions:

```bash
yamledit gm.yaml <<'EOF'
session_number -> +1
fronts[0].dangers[0].portents[1].checked -> true
pause_state.location -> The Drowned Chapel
scratch -> !delete
EOF
```

Note `pause_state.location` needs no quotes around its multi-word value. The ` -> ` separator
is what makes that unambiguous.

**Lines apply in order, and each sees the last one's result.** `xp -> +1` twice leaves `xp`
two higher, the reported before/after values chain accordingly — as in the `gear` lines above,
where the removal operates on the list the append just produced — and a `?` placed after an
edit reports the edited value.

**The batch is atomic.** Everything happens to an in-memory copy, and the file is written once
at the very end. If any edit fails — bad path, type mismatch, schema violation — nothing is
written and the file is left byte-identical. There is no half-applied state to clean up.

```bash
yamledit sheet.yaml <<'EOF'
xp -> +100
hp.currnet -> 5
EOF
# ERROR: 'hp.currnet' does not exist, but 'hp' does - this would add a new key to it (use --create)
# ...and xp was NOT incremented.
```

That atomicity is also the reason **`--dry-run` is rarely worth it**: a bad script writes
nothing, so the failure it guards against cannot happen. Reserve it for migration-shaped work
— multi-field restructuring where seeing the whole change set first has real value — and apply
ordinary updates directly.

---

## Documentation for LLM callers

`--help-llm` prints a single dense reference covering everything an agent needs: the script
grammar, exit codes, the full output and JSON contract, every rule that causes a refusal (and
its fix), and the batching guidance. It links the YAML Path specification rather than
reproducing it.

```bash
python yamledit.pyz --help-llm
```

It needs no other arguments. A `SKILL.md` or system prompt should just tell the model to run
that once, rather than embedding a copy of the docs that will drift.

`--help` is the short human orientation: where operations come from, one example, a map of the
value forms, and a pointer here. It deliberately does *not* restate the reference — one copy,
in `--help-llm`, is the copy that gets kept true.

### Finding a path you don't know

`PATH -> ??` lists the paths an expression matches, without their values. Point a wildcard at
the part of the shape you're unsure of, instead of reading the file — which is the cost this
tool exists to avoid:

```bash
yamledit sheet.yaml <<'EOF'
* -> ??
current_location.** -> ??
**.prepared_spells -> ??
EOF
# current_location.party.region
# current_location.party.area
```

`*` lists the top level, `key.**` everything under one key, and `**.name` finds a key at any
depth.

`** -> ??` lists the whole document's shape. `** -> ?` prints every *value* too, so its size
follows what the file holds rather than how many paths it has: against long prose values a full
read can cost more than reading the file outright, while the listing stays proportional to the
number of paths. Where values are short and paths are deep the ordering reverses. Reach for `??`
when you want the shape and `?` when you want the data — which of the two is smaller depends on
the file.

Each path carries its type. With `--schema`, the listing also covers what the file *may* hold
but doesn't yet — which is the other half of "I don't know the path", since an empty `npcs: []`
otherwise hides the item shape an append needs:

```bash
yamledit gmsecret.yaml --schema gmsecret.schema.yaml <<'EOF'
fronts[0].* -> ??
EOF
# fronts[0].name     string
# fronts[0].level    string [adventure|campaign]
# fronts[0].stakes   array  (schema)
# fronts[0].dangers  array  (schema)
```

`(schema)` marks a path the schema defines and the file lacks; array items are spelled `[*]`,
which is a usable path once an item exists. A key no schema defines is visibly not part of this
document type — the cheapest way to notice you're editing the wrong file. If the path resolves
to nothing at all, the schema's answer is given instead of an error, so `npcs.** -> ??` works
before `npcs` exists.

When a path does miss, the error names the closest real paths: an exact match on the leaf key
first (`cleric_spellcasting.prepared_spells` → `class_specifics.cleric_spellcasting.prepared_spells`),
and failing that the nearest spelling (`campaign_name` → `campaign`).

## Path syntax

Paths use the [YAML Path](https://github.com/wwkimball/yamlpath) grammar. Dot and slash
notation are equivalent.

| Syntax | Example | Meaning |
|---|---|---|
| key | `hp.current` | a mapping key |
| `[N]` | `fronts[0].dangers[1]` | list index; negatives count from the end |
| `*` | `stats.*.score` | every immediate child |
| `**` | `**.name` | deep traversal at any depth |
| `[key=value]` | `fronts[name=Ragnar]` | search a list of maps by field; also `^` `$` `%` `<` `>` `<=` `>=` `=~` |
| `[.=…]` `[.^…]` `[.$…]` `[.%…]` | `open_threads[.%"courtyard"]` | same operators on a **scalar** list (`.` = the item itself). Setting that path replaces the item; `!delete` removes it |
| `[!...]` | `fronts[!level=campaign]` | negated search |
| keywords | `npcs[has_child(portents)]` | `has_child` `max` `min` `distinct` `unique` `parent` `name` |
| slices | `session_log[0:3]` | ranges |
| collectors | `(gear)+(inventory)` | combine result sets with `+` `-` `&` |
| quoting | `stats."max hp"` | keys with spaces |
| escaping | `key\.with\.dots` | literal dots in a key |
| slash form | `/hp/current` | same as `hp.current` |

## Value syntax

Every line is `PATH -> VALUE`. The **first** ` -> ` splits the line, so later ones simply
belong to the value: `note -> a -> b` sets the string `a -> b`. Blank lines and lines whose
**first** character is `#` are ignored — but there are no *trailing* comments, so
`hp.current -> 5  # heal` sets the string `5  # heal`. Annotate around a script, never inside
one.

| Form | Effect |
|---|---|
| `?` | **read** this path instead of writing it |
| `??` | **list** the paths this expression matches, with their types |
| `+N` / `-N` | numeric delta against the current value — `hp.current -> -4` |
| `+ITEM` | append to a list |
| `-ITEM` | remove the first matching element from a list |
| `+{k: v}` | append a short mapping (inline flow YAML, single line only) |
| `=VALUE` | **clobber** — replace the node outright, including a whole list or mapping |
| `!delete` | remove the node entirely |
| anything else | absolute set; parsed as int/float/bool/null if it looks like one, else a string. Spaces need no quoting |

### Blocks and files

Anything multi-line, or anything structured, comes from a block or a file. Two orthogonal
axes — the sigil picks the flavour, `<` picks the source:

| | inline block | from a file |
|---|---|---|
| **literal text** | `@NAME` … `NAME` | `@<FILE` |
| **parsed YAML** | `@@NAME` … `NAME` | `@@<FILE` |

All four combine with `+`, `-` and `=`. **`<` is the only thing that ever means "read a
file"**, which is what makes the rule exceptionless: `notes -> @recap.yaml` opens a block
terminated by a line reading `recap.yaml`, not a file.

A literal block is the answer to any awkward value. Its body is stored exactly as written and
comes back out as a `|` block scalar:

```bash
yamledit gm.yaml <<'EOF'
session_log -> +@LOGEND
The Cabal's envoy said "no" — twice. Costs: 3 coin; see note #4.

A second paragraph, stored verbatim: colons, quotes, blank lines and all.
LOGEND
fronts -> +@@<new_front.yaml
EOF
```

### Clobbering and deleting

Replacing a whole collection and removing a key are both "I really mean it" operations, so
each has explicit syntax. Nothing else can overwrite a list or a mapping.

```bash
yamledit sheet.yaml <<'EOF'
gear -> =[]
gear -> =[sword, shield]
gear -> =@@<loadout.yaml
hp -> ={current: 3, max: 9}
EOF
```

In order: empty the list, replace it outright, replace it from a file, replace a mapping.

Without the `=`, a structured value is refused rather than stored as a string that merely
looks like a mapping:

```bash
yamledit sheet.yaml <<'EOF'
hp -> {current: 3, max: 9}
EOF
# ERROR: 'hp' is a mapping; a bare '{' would be stored as a string.
#        Use ={current: 3, max: 9} to replace it, or edit a key inside it
```

Deletion is the `!delete` value, so it interleaves with edits in one script:

```bash
yamledit sheet.yaml <<'EOF'
notes -> !delete
npcs[3] -> !delete
xp -> +1
EOF
# sheet.yaml: notes  hi -> (deleted)
# sheet.yaml: npcs[3]  {'name': 'Sera'} -> (deleted)
# sheet.yaml: xp  2 -> 3
```

Deleting through a multi-match path still needs `--all`, and deletes are atomic and
`--dry-run`-able like any other edit. To store the literal string `!delete`, clobber it:
`notes -> =!delete`.

## Options

| Flag | Effect |
|---|---|
| `--help-llm` | print the dense full reference written for LLM callers |
| `--version` | print the version and exit |
| `--script FILE` | read the script from `FILE` instead of stdin (`-` means stdin) |
| `--json` | structured output (`ok`, `records`, `schema_violations`) |
| `--dry-run` | report what would change, write nothing |
| `--create` | allow creating paths that don't exist yet (absolute sets only) |
| `--all` | allow one path to edit *every* node it matches |
| `--schema FILE` | validate the edited document before writing |
| `--schema-mode` | `error` (default, aborts the write) or `warn` (writes anyway) |

### Why `--create` and `--all` are opt-in

Both defaults exist to catch typos. Without `--create`, `hp.currnet -> 5` is an error instead
of a brand-new field nobody notices. The one exception is a container the same script created:
after `gear -> +{name: torch}`, the line `gear[-1].qty -> 2` needs no flag, because a mapping
authored two lines ago has no prior shape for a key to be a typo of. Without `--all`, `stats.*.score -> 12` is refused rather
than quietly rewriting six values at once:

```bash
yamledit sheet.yaml <<'EOF'
stats.*.score -> 12
EOF
# ERROR: 'stats.*.score' matches 6 nodes; pass --all to edit them all, or narrow the path
```

Any numeric result at or below zero prints a `WARNING` line, so a character hitting 0 HP can't
pass unnoticed. A second `WARNING` covers the opposite problem: when an edit changes a value's
*type* but both spellings render identically — a date replaced by the string of that same date —
the line above it would read `2026-08-22 -> 2026-08-22` and look like nothing happened, so the
type change is named explicitly.

---

## Output and exit codes

**Exit `0` on success, `1` on any failure** — and a failure always means nothing was written.
A malformed *command line* (an unknown flag, no `FILE`) exits `2`, from argparse, before any
script is read. Callers can branch on the exit code alone and never need to parse anything.

Human output is one line per operation:

```
hp.current: 20
sheet.yaml: hp.current  20 -> 16
WARNING: hp.current is at or below 0
sheet.yaml: notes  hi -> (deleted)
```

A value too large to be worth echoing is summarised rather than printed in full — appending
one item to a list of sixteen prose paragraphs should not cost sixteen paragraphs of output.
A value containing newlines is summarised however short it is, because "one line per
operation" is what makes the output safe to split on newlines, and a raw multi-line value
would emit continuation lines carrying no `FILE: PATH` prefix:

```
sheet.yaml: deeds  [16 items] -> [17 items] (appended {'session': 17, 'deed': 'They sealed the ...)
```

Small values are untouched, and length never summarises a read (`path -> ?`) — asking for a
value is asking for all of it. Only newlines do, and only for a read sitting among other
operations; a script whose sole operation is one read prints the value bare and verbatim, so
it stays capturable straight from a shell. `--json` always carries the full `old` and `new`.

`--json` gives the same information structured, as a single `records` array in script order
carrying reads and writes together:

```json
{
  "ok": true,
  "file": "sheet.yaml",
  "dry_run": false,
  "records": [
    {"op": "read", "path": "hp.current", "value": 20},
    {"op": "delta", "path": "hp.current", "old": 20, "new": 16, "warning": null},
    {"op": "append", "path": "gear", "old": ["rope"], "new": ["rope", "torch"], "warning": null}
  ]
}
```

`schema_violations` appears only when there are any, and `hook` only when a hook actually ran.
Failures are `{"ok": false, "error": "..."}`.

### The `op` field

Every record says what happened, rather than leaving you to infer it:

| `op` | Meaning |
|---|---|
| `read` | a `?` query; carries `value` instead of `old`/`new` |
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
yamledit sheet.yaml --create --schema character.schema.yaml <<'EOF'
hp.currnet -> 5
EOF
# ERROR: schema validation failed: data.hp must not contain {'currnet'} properties
#        (nothing was written)
```

A script of only reads and `??` listings writes nothing, so there is no write for a schema to
guard: a violation the document already had is reported as a warning *beside* the answer rather
than as a refusal that suppresses it. That matters most for `??`, since a file that fails
validation is exactly when you need to look inside it. A schema that won't compile is treated
the same way on a read.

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

Hooks run **only after a write actually happened** — never on a read-only script, a
`--dry-run`, or a failed script — once per invocation, not per operation. The hook receives:

- the edited file's path as its **final argument**;
- `YAMLEDIT_FILE`, `YAMLEDIT_PATHS` (newline-separated, and naming only paths that actually
  changed — reads are excluded), `YAMLEDIT_VERSION`, `YAMLEDIT_HOOK=1` in its **environment**;
- the `--json` payload on **stdin** — deltas only (`op`, `path`, `old`, `new`), never file
  contents. Run the same script with `--json` to see exactly what a hook will get.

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
- **Quote the heredoc delimiter.** `<<'EOF'`, not `<<EOF`. Unquoted, the shell expands `$`,
  backticks and backslashes inside the body, which is the entire problem stdin exists to
  avoid.
- **I/O is UTF-8 regardless of your locale.** The script is decoded as UTF-8 and output is
  written as UTF-8, so em-dashes, smart quotes and CJK survive a Windows console that would
  otherwise mangle or reject them.
- **A search value containing spaces still needs quotes *inside* the path** —
  `fronts[name="The Hollow Cabal"]`. That is the YAML Path grammar, not the shell, so the
  heredoc does not save you there.

## Development

```bash
python -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements.txt pytest

.venv/Scripts/python.exe -m pytest tests/       # full suite
.venv/Scripts/python.exe build.py               # build both artifacts
```

CI (GitHub Actions) runs the same pytest suite on pull requests and on pushes to
`main`, across Python 3.10–3.13. Optional Discord pass/fail notifications use the
`DISCORD_WEBHOOK` repository secret.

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

See the [LICENSE.md](LICENSE.md) file.