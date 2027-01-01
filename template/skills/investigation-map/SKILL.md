---
name: investigation-map
description: Structure, map/checklist/options syntax, and line.py commands for Research Lab investigations. Load when creating or revising pages/investigations/<id>.md or proposing, assigning, merging, or closing investigations.
---

# Investigation pages and maps

An investigation groups experiments that answer one main question. Always call it an **investigation** when writing for the owner (never "line" or "question", which belongs to an individual experiment); the CLI and URLs keep the internal name `line`. Full specification lives in `{{LAB}}/pages/guide/investigations.md`.

## 1. Managing investigations with `line.py`

- List open investigations: `python3 {{LAB}}/tools/line.py list`
- Suggest a new investigation when no open one fits:
  `python3 {{LAB}}/tools/line.py propose "<short title>" --question "<one sentence?>"`
- Assign an experiment folder to an investigation:
  `python3 {{LAB}}/tools/line.py assign <experiment-folder> <id>`
- Merge duplicate suggested investigations (confirmed ones are merged by the owner):
  `python3 {{LAB}}/tools/line.py merge <keep-id> <fold-id> --why "<reason>"`
- Suggest closing when findings hold the answer and no experiment is in flight:
  `python3 {{LAB}}/tools/line.py close-proposal <id> "<reason>"`
- When an owner clicks **Have this planned** on an option, write the experiment proposal as usual and add `experiment: <folder>` to that option in `{{LAB}}/pages/investigations/<id>.md`.

## 2. Page layout (`{{LAB}}/pages/investigations/<id>.md`)

Start with `# <Investigation name>` (matching `lines.json`) and `*Last revised <day.month.year>.*`, then these eight sections in order:

1. **Main question**: one sentence ending with a question mark.
2. **Short status**: begin with `**Open.**`, `**Partly concluded.**`, or `**Concluded.**`, followed by at most 70 words, then an italic `*Concluded when ...*` paragraph.
3. **Why we are looking into this**: at most 120 words and one data-driven figure.
4. **What is going on**: at most 160 words and one or two figures, keeping confirmed mechanism separate from current hypothesis.
5. **How it went**: about 230 words (at most 280), four to six chronological entries starting with bold dates (e.g. `**24.11. Title.**`), no table. May also stand right after section 3.
6. **Narrowing down**: a fenced `map` block.
7. **What is missing, and how to close it**: a fenced `checklist` block followed by a fenced `options` block.
8. **Words used on this page**: `- **Term**: definition.` entries.

Keep total prose between title and folds to 750-880 words (excluding map and captions), at most 10 numbers (dates excluded), captions at most 25 words, and no formulas, bar labels, or code/file names.

## 3. Fenced block formats

- **`map` block**: start each round at column 0 as `<n>. <question> | <dates>`, with indented candidate chips `<mark> <label> | <short note> | <experiment folders>`. Marks: `x` (ruled out), `+` (survived), `~` (partial), `?` (unsettled), `>` (next/untested). For branching, use `split: <question> | <dates>` followed by `lane solved: <name>` or `lane open: <name>`. List unmapped experiments of the investigation as `off: <folder> | <reason>`. Comments start with `#`.
- **`checklist` block**: one line per criterion from *Concluded when ...*, prefixed with `done:` or `not yet:` (optional `| short note`), plus `accepted:` for accepted limits (at most 30 words per line). The status word must be `**Concluded.**` if and only if every criterion is `done:`.
- **`options` block**: two to four options, each starting with `option: <title>` and fields `recommended:` (on exactly one option), `do:`, `closes:` (exact checklist item text or `none: ...`), `cost:` (gist before the first semicolon), `if it works:`, `if not:`, `open:`, optional `kind: stop`, and `experiment: <folder>` once planned (at most 30 words per field).

Run `{{LAB}}/lab check` after edits to confirm section order, limits, map coverage, and checklist/options validity.
