# Example schemas

**These are examples and test fixtures. They are not canonical.**

Nothing in this repository defines the real schema for anyone's data. `yamledit` is
deliberately domain-agnostic: it never embeds a schema, it only ever accepts one via
`--schema`. The authoritative schema for a given document type belongs with that document
type — for the Dungeon World GM skill, that means alongside the skill's own templates, not
here.

These two files exist so that:

1. the end-to-end tests validate against something with realistic structure, and
2. there is a worked example of the **selectively open** pattern to copy from.

They are modelled on the templates in `../yaml_templates/`. If the real schema drifts, these
can be refreshed from it — but they must never be treated as the source of truth.

## The selectively open pattern

A schema that is open everywhere cannot catch a typo. Under `additionalProperties: true`,
`hp.currnet` is simply a valid new field, which is exactly the mistake `--create` makes easy.
A schema that is closed everywhere is worse for these documents, because genuinely new keys
get added all the time as a campaign develops.

So openness is scoped rather than global:

| Scope | Setting | Why |
|---|---|---|
| Top level | open | "Anything can be added as needed" is a real requirement here. |
| `hp`, `load` | **closed** | The shape is fixed. `hp.currnet` must be an error. |
| `stats` and each stat | **closed** | Six known attributes, each `{score, mod}`. |
| `moves` | **closed** | `starting` / `advanced`, nothing else. |
| List item shapes (`portents`, `players`) | **closed** | Fixed record shapes. |
| `npcs`, `steadings`, notes-like fields | open | Extension is the point. |

This is the same approach Kubernetes CRDs take: closed by default, with specific subtrees
explicitly marked as preserving unknown fields.

## Format note

`character.schema.yaml` is YAML and `gmsecret.schema.json` is JSON on purpose — `--schema`
accepts either, and using both here keeps both loader paths covered by the end-to-end tests.
