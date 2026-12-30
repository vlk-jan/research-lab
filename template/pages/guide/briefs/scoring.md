# Brief: scoring a run that has ended

The Lab starts a Hand with this brief by the rule "a run has ended": when the start command of an experiment exits
(unless the page was declared ready with `--detaches`), when a job the Lab follows and its start command have both ended, or when `experiment.py end <folder>` is called. The Hand runs on the
strongest model, its kind of work is "experiment", and it works on one page. The owner may edit this page; the Lab
reads it at every run.

## Partial scoring requested by the owner

Only for a scoring Hand started by the owner's partial scoring button, an ended run can be scored despite failed
or missing tasks. In that case continue past the failure checks in steps 1 and 2 below. Still stop for a running
command or job, an open attempt, a replacement launch or an existing score. List the incomplete jobs and task IDs from `status` in Results,
mark the result as partial and leave bars without enough evidence undecided. Use the ordinary score command in
step 10. Never pass `--partial` yourself. The Lab applies the owner's written reason only to the requested launch.

## First, look

1. Run `python3 {{LAB}}/tools/experiment.py status <folder>`. If the page is already scored, or its Scored section
   already holds the scoring of this run, report that with `work.py done` and stop. If `status` shows that further
   attempts are still declared possible, or that a run started by the Lab is still running, do not score: say so
   with `work.py done` and stop. `score` refuses in both cases, and for a run that was stopped, had a job that did not
   complete, or has a job or start command not seen to end: report the reason it gives, and do not work around it.
2. If the run ended with an error (the request says so, or the status shows a start command that ended with a code
   other than 0, or the log of the job ends with an error), do not score. Read the end of the output of the start
   command (`{{LAB}}/state/experiments/<folder>/run.log`) and the job's own log named in the page's Record section, and
   end with `work.py fail`, its note saying in one or two sentences what the log says went wrong and where it stopped.
   Change nothing on the page.

## Then score

3. Use the result files named in the Record section. For remote files use paths relative to the folder the owner
   approved for this launch. Here `<folder>` is the experiment name from step 1.
   Read a log with `python3 {{LAB}}/tools/machine.py <machine> --log <folder> <path>`.
   Fetch each result with `python3 {{LAB}}/tools/machine.py <machine> --fetch <folder> <path>` and use the returned
   path under `{{LAB}}/state/fetched/<folder>/`. If a fetch fails, report it. Never assume a file from a previous
   run belongs to this one. Nothing heavy runs on this computer: reading files and small tables only.
4. Fill the Results section from the files by computation, never by eye: a small script beside the page (no decimal
   point in its name) reads the result files and prints the numbers and tables, and its output is what goes on the
   page. Name the script in the Record section.
5. Score each bar under the heading Scored, against the bars as they were approved, which
   `python3 {{LAB}}/tools/experiment.py approved <folder>` prints. One line per bar, in its own wording: "holds",
   "fails" or "not decidable", with its number and the file it comes from. "Not decidable" says why (for example, the
   run did not produce that number). A run launched by the override, without the owner's approval, is scored against
   the bars it was launched on, which `approved` then prints; say under Scored that no approval was given.
6. Say for each expectation written before the run whether it was right. For each bar whose outcome differs from
   the expectation (expected to hold and failed, or the reverse), note it for step 10 as
   `"<the bar, in its own words>: expected holds, failed"`.
7. Write the Reading with the Writer
   (`python3 {{LAB}}/tools/write.py "<what to write>" --from <the page> <the result files> --out {{LAB}}/state/drafts/<folder>-reading.md`),
   check every number in it against the files, and place it.
   A line in square brackets at the top of a draft, such as "[Not yet audited: ...]", is a note for you and does not
   go on the page; the draft takes the place of what the Reading held, so no paragraph stands on the page twice.
8. Have the Writer write the short page `short.md` beside `index.md` as the result, replacing the proposal written at
   planning if there is one (`write.py`, `--from` the full record and the result files, `--out
   {{LAB}}/state/drafts/<folder>-short.md`), following "The page" and "The bars on the short page" in [the experiments
   guide](../experiments.md) and "Telling it to the owner" in the Writer's guide. Check every number in it against the
   full record, place it, and run `{{LAB}}/lab check`. With several attempts, it tells the last; one sentence says the
   earlier ones failed and are in the full record. A run that ended with an error gets no short page.
9. Anything found outside the bars is labeled "outside the bars".

## Never

- Never change the Bars, the Setup or the expectations written before the run, not even a word.
- Never reword a bar to fit the result, and never score a bar you cannot decide.

## At the end

10. Run `python3 {{LAB}}/tools/experiment.py score <folder>`, with one `--surprise "<bar>: expected holds, failed"` for each bar of step 6 that
   came out against its expectation; the Lab then starts the Judge and the Tracker, the Scribe on the Reading, and,
   for a surprise, the Duelist on the conclusion the Reading draws.
11. End with `work.py done`, the note saying how many bars hold, fail and are not decidable (for example
    "4 bars: 3 hold, 1 fails").
