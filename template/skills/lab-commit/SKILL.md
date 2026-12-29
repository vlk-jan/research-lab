---
name: lab-commit
description: How a commit is prepared in this project, where only the owner commits. Use it when you are asked to prepare or propose a commit, or when a step of git that commits, stages or pushes was refused.
---

# Preparing a commit

You do not commit, push or stage files. You write the message and propose the commit; the owner reads it on the Lab's
commit page and commits there.

1. Look at what changed: `python3 {{LAB}}/tools/commit.py status`, then `git diff`, and `git log` for the style of the
   messages.
2. Write the message to a file under `{{LAB}}/state/scratch/`: a short subject line, an empty line, then what changed and
   why. No co-author line or other trailer.
3. Propose it, as one plain command written out in full, with no shell variable in it:

       python3 {{LAB}}/tools/commit.py propose --message-file <file> --group "<how you grouped the files>" --include <the files or folders it is about>

4. Several commits are proposed in order: each names its files with `--include`, and each after the first has `--after`.
5. Report the subject line and what you left out, and finish without waiting for the owner.
