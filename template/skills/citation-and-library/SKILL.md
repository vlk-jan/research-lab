---
name: citation-and-library
description: Protocol for maintaining the Lab Library, tracking read vs. from-memory provenance, checking citations, and reporting prior art. Load when writing Library notes, running literature searches, or verifying citations.
---

# Citations and the Library

Use this procedure whenever you look up literature, add or update notes under `{{LAB}}/pages/library/`, or run a citation check.

## 1. Provenance marks

Label every claim about an external work with how it was verified:

- **read**: opened in this run or recorded in a Library note, backed by an exact quoted passage and its location (section, page, or equation).
- **read (abstract only)** or **fetch summary**: when only an abstract, preview, or fetch summary was seen; claim nothing beyond that text.
- **from memory**: recalled without opening the work. Treat it only as a lead—never supply a quote, page number, or specific result from memory, and never invent a reference.

## 2. Writing a Library note

Always read `{{LAB}}/pages/library/index.md` first and open relevant existing notes. For every work read (directly or via a Searcher), create or update `{{LAB}}/pages/library/<firstauthor><year>-<word>.md` (lowercase, no decimal point, e.g. `runnalls2007-reduction.md`) with these fixed headings:

    # <First author> <year>: <short title>

    ## Citation
    Authors, title, venue, year, and URL where it was read (keep the work's own date format).

    ## How it was read
    Start with "Full text", "Fetch summary", or "Abstract only", then date (e.g. 28.11.2026) and who read it.

    ## What it does
    ## What it does not do
    State only what the text supports; write "not stated" where the work is silent.

    ## Passages relied on
    Quoted passages with exact section, page, or equation locations.

    ## Why it matters to this project
    ## Which of our pages cite it

Add a one-line link under the matching topic in `{{LAB}}/pages/library/index.md` and validate formatting with:

    python3 {{LAB}}/tools/library.py check

## 3. Search depths and outbound privacy

Start at the shallowest level and state which depth was used, never exceeding a caller's `--depth` limit:

1. **shelf**: `{{LAB}}/pages/library/` and project files only; no web access.
2. **search**: web search, one or two `searcher` subagents (one question each), or `web-fetch` for a single page. Verify every Searcher passage has a concrete location in the work.
3. **survey**: multiple Searchers, notes for every read work, and a synthesis page linked in the index (only when explicitly requested).

Any outbound query or URL may contain only titles, authors, and technical terms—never the owner's name, project name, or unpublished project text. Repeat this constraint in every Searcher's brief.

## 4. Citation checks and prior-art alerts

- For a citation check, confirm metadata (authors, title, venue, year) against the publisher, arXiv, or author page; verify each claim against a quoted passage; scrutinize negative claims ("work X lacks Y") most closely; update the Library note and its "Which of our pages cite it" list.
- Rule `fine` when all citations hold, `flag` when metadata differs or a claim could not be verified, and `return` when a claim is unsupported by the cited work. Never rewrite project prose—report with passages.
- When a read work already does what the project believed was new, write its Library note and alert the owner immediately:

      python3 {{LAB}}/tools/library.py found "<citation>" --does "<what it does>" --note <note-file> [--page <our-page>]

- Record non-urgent literature points for the owner with `python3 {{LAB}}/tools/discuss.py add librarian "<title>" --about '<standalone summary>' [--page <page>]` (use single quotes whenever the text contains `\` or `$`).
