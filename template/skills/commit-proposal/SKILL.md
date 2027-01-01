---
name: commit-proposal
description: Protocol for grouping changes, drafting commit messages, and proposing ordered commits via commit.py for owner approval and Builder review. Load when preparing commits or when a git add, commit, or push step is refused.
---

# Commit proposals

In this project only the owner commits and pushes, through the Lab's `/commit` page. Guarded runs refuse `git add`, `git commit`, `git push`, and history-rewriting git commands; read-only inspection (`git status`, `git diff`, `git log`, `git show`, `git blame`, `git stash list`) plus `git mv` and `git rm --cached` remain available to Hands.

## Steps

1. **Inspect the working tree**: run `python3 {{LAB}}/tools/commit.py status`, `git diff`, and `git log` to match the repository's commit style.
2. **Group logically**: separate unrelated changes into distinct commits instead of combining them into one proposal.
3. **Write the message file**: save the message under `{{LAB}}/state/scratch/` (or have the Writer draft it): a concise subject line, a blank line, then what changed and why. Do not add co-author lines or other trailers.
4. **Propose with one plain command**: write the full command with literal arguments (no shell variables on a line mentioning git or `commit.py`):

       python3 {{LAB}}/tools/commit.py propose --message-file <path> --group "<how the files were grouped>" --include <files or folders>

5. **Order multiple proposals**: when splitting work into several commits, pass `--include` on each proposal and add `--after` to every proposal after the first so the owner commits them in sequence.
6. **Report and finish**: state each proposed subject line and any modified files intentionally left out, then end without waiting. The Builder reviews the proposed diff automatically by rule and flags issues for the owner; turn Builder findings into a repair plan only when the owner asks.
