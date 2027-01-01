---
name: experiment-protocol
description: Protocol for designing, preparing, launching, repairing, and scoring an experiment in the Research Lab. Load when writing an experiment page, declaring a run ready, handling multi-attempt repairs or relaunches, or scoring a finished run.
---

# Experiment protocol

Follow this sequence whenever an experiment is planned, launched, repaired, or scored. Full reference rules live in `{{LAB}}/pages/guide/experiments.md`.

## 1. Write the experiment page before any run

Create `{{LAB}}/pages/experiments/<YYYY-MM-DD>-<short-name>/index.md` (folder names use `YYYY-MM-DD`; prose dates use `28.11.2026`). Include these sections in exact order:

**Question**, **What was known**, **What was compared**, **Setup**, **Bars**, **Results**, **Scored**, **Reading**, **Limits**, **Record**.

- Immediately under the title, add `Repeats: <earlier-folder>` if repeating an earlier experiment (never rewrite a scored page), then `Line: [<investigation name>](/line/<id>)` from `python3 {{LAB}}/tools/line.py list` (optionally `Also: ...`). If no open investigation fits, report that to the Archmage instead of inventing one.
- Format **Setup** as `key: value` lines including at least `script`, `machine request`, `plans` or `cases`, `seeds`, `training length`, and `precision`. On a Slurm cluster, request the partition with the shortest time limit that covers the run.
- Write **Bars** as concrete statements with numeric thresholds that will clearly hold or fail, alongside prior expectations and known limits. A small crash check is allowed first without using its numbers or editing bars afterwards.
- Define unfamiliar terms once at the end under `## Words used on this page` as `- **Term**: definition.`.

## 2. Draft the short proposal

Once **Bars** and **Setup** are final, have the Writer produce `short.md` beside `index.md` (following "The short proposal" in `{{LAB}}/pages/guide/experiments.md`: at most 600 words excluding captions and word list, at most 6 numbers, no formulas or bar labels). Check every number against `index.md` and report which exact bar sits under which question.

## 3. Declare the page ready

From the project root, declare the experiment ready with the exact command the Lab should execute:

    python3 {{LAB}}/tools/experiment.py ready <folder> --where <machine> --minutes <expected> -- <start command>

- Group homogeneous sweeps or seed runs into one Slurm array job (`--array=0-<n-1>` reading `$SLURM_ARRAY_TASK_ID`), not a loop of separate submits.
- A command that submits a batch job or background process must print its job id on its own line (`Submitted batch job N`, `job N`, `<tool>: job N ...`, or the numeric PID alone on a box by ending the command with "& echo $!"). Use `--detaches` after `--minutes` only when the command returns early without printing an id, then close it later with `experiment.py end <folder>`.
- Do not start the job yourself or wait for it. The Lab runs the Judge, waits for the owner's approval click on the page, checks open flags, and launches the stored command itself.
- If an open flag holds the launch, either fix it and run `python3 {{LAB}}/tools/experiment.py flag <id> fixed "<what changed>"` or defer it with `flag <id> notnow "<reason>" --page <folder>`.
- Check status at any time with `python3 {{LAB}}/tools/experiment.py status <folder>`. Withdraw an unwanted ready page with `experiment.py withdraw <folder> "<reason>"`.

## 4. Multi-attempt repairs, relaunches, and overrides

- **Multi-attempt repairs** under fixed bars: pass `--attempts` to `ready` (or run `experiment.py attempts <folder>` while running) so intermediate endings do not trigger scoring. Start each next attempt with `experiment.py relaunch <folder> -- <command>` (or `ready` if the page changed). Once the final attempt starts, run `experiment.py complete <folder>`. Keep every attempt in the record.
- **Stopped and fixed run**: restart under the same bars and ruling with `python3 {{LAB}}/tools/experiment.py relaunch <folder> -- <command>`.
- **Forced launch**: only with the owner's stated reason, run `python3 {{LAB}}/tools/experiment.py launch <folder> --force "<reason>"`. Never record an approval yourself; only the owner's click approves.

## 5. Fetch remote results and score

- Read logs and results from an owner-approved remote folder using relative paths without hidden components or links:
  - `python3 {{LAB}}/tools/machine.py <machine> --log <folder> <rel-path>` (last 100 lines, up to 64 KiB)
  - `python3 {{LAB}}/tools/machine.py <machine> --fetch <folder> <rel-path>` (copies up to 4 MiB to `{{LAB}}/state/fetched/<folder>/<rel-path>`; never overwrites an existing file)
- Compute **Results** with a small script beside the page (no decimal point in its filename) and name that script in **Record**.
- Score every bar under **Scored** against `python3 {{LAB}}/tools/experiment.py approved <folder>` using "holds", "fails", or "not decidable" with the measured value and source file. Never edit **Bars**, **Setup**, or prior expectations. Label extra observations "outside the bars".
- Have the Writer write **Reading** and rewrite `short.md` as the result (at most 900 words, at most 10 numbers, ending the bars section with the italic test count linked to `index.md`). Verify all numbers, run `{{LAB}}/lab check`, and record completion with:

    python3 {{LAB}}/tools/experiment.py score <folder> [--surprise "<bar>: expected holds, failed"]
