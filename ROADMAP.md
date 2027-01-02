# Research Lab delivery plan

Baseline is local trial tip93, fcaf0c1b. This audit follows the phase descriptions in roadmap.md and the later decisions in implementation-plan.md in the adjacent research-lab-review checkout. The baseline describes what the code does. The delivery log below records changes since then. A local test, an opt-in feature and a successful deployment are separate milestones. The overlapping task cards and later changes to scope make a percentage misleading.

## Baseline by workstream

| Workstream | Implemented and where to check | Remaining work or evidence |
|---|---|---|
| Phase 0 and general cast | CI in .github/workflows/tests.yml, family validation, atomic chat state, process groups, project CLAUDE block in lab.py, role selection in tools/send.py | P0-7 capture a real Claude hook stream. P0-8 verify agy in isolation, including files and pictures. Measure trial effort before revising estimates. |
| Phase 1a | Owner sessions, session-bound approvals, web policy, private project settings, reviewer bundles, provider choices and queue limits in app/owner.py, websec.py, chat_pick.py, server.py and tools/engines.py | Exercise login, revocation and model switching on a running installation. Verify private words block searches and commits while selected providers can receive prompts. Test offline assets with the local files installed. |
| UI and research | Threads, archive, immediate settings, reviewer consultations, point settlement, Herald inbox, paper freshness and rebuild, and nested run steps have handlers and regression tests. See app/papers_web.py, runview.py and assets/app.js. | UI-21 inline PDF remains on review/inline-paper-pdf at a9e300fa pending browser and CSP checks. UI-62 covers Owl picture input. UI-66 undo is scoped to specific edits. Confirm scope before extending either. Check keyboard, narrow screens and multiple tabs in a browser. |
| LT and review follow-ups | Standing-text checks, preserved conversations, owner lessons, briefing and job receipts are present. app/jobwake.py uses protected receipts. Guard, sandbox, signed review provenance, reading checks and automatic memory settings have code paths. | LT-6 helper events can distort the parent context reading. Verify real compaction and LT-10 lesson refresh. Confirm RF-50 on Linux and keep RF-82 relaxations behind confinement evidence. Review individual RF cases before claiming full coverage. |
| Provider support | Owl, Writer, Herald and eligible reviewers have role-specific choices. Writer resume and fallback have tests. PV-12 exposes Claude windows and provider pauses. | PV-16 and PV-18 have isolated helpers without an enabled production path. PV-17 hook verification precedes PV-9 through PV-11 and PV-19 writing roles. Confirm reset formats and remaining quota sources per provider. |
| MT, SK and HK | app/labmcp.py, tool_schema.py and guard.py implement opt-in typed calls, algebra and external-server policy. Skills and advisory hooks ship with the Lab. | Installed isolated validator dependency is missing. Exercise installed CLI and skill discovery. MT-4 still needs independent review before making MT-5/6 default. MT-7 must restrict state writes without breaking approved tools. Check hook delivery live. |
| Phase 1b and machine reporting | Machine cards, Slurm polling, stop controls, launch-folder grants and bounded remote reads exist. app/bound.py signs launch metadata. tools/jobs.py has standalone submit and accounting helpers. | app/server.py lab_launch warns on drift and runs the stored command. The submit and reconcile helpers lack production callers. Confirm snapshot exclusions, tree agreement, restart accounting, quota, probe promotion and durable ruling signatures. |
| Phase 2 | Recurring schedules, logged USD budget, retry holds, fallback selection, page import, event storage and owner API exist. | Budget checks miss automatic turns. app/events.py due_wakes has no production caller. Run detail still reads raw streams. Complete receipt-backed event history, retry-cap and concurrency acceptance, and decide token versus USD limits and turn deadlines. |
| Phase 3 | Single-server lock, outside paper discovery, hub reporting, opt-in detached Hand checkouts and conservative cleanup are implemented. | Verify actual write confinement beyond changing cwd, Writer access to outside papers, hub port assignment and recovery of interrupted checkouts. Run the two-server test and a week of sustained use. |
| Phase 4 | Pairing codes, redemption API and user service generator exist. | Confirm target host, disk limits, login isolation, pairing, revocation, restart and service operation on the deployment machine. SDK drivers depend on measured rescue frequency. |

## Ordered work and exit criteria

1. **Correctness first, four independent tasks.** Refuse stale structured RCI approvals before launch, test the installed MCP validation path, separate parent context usage from helpers, and apply budget stops to automatic turns while keeping owner messages available. Require offline regressions for each and test together.
2. **Finish integration.** Route RCI through the agreed snapshot interface and reconcile by job ID using fake submissions and accounting. Exercise matching, changed, unreachable and restarted cases. In parallel connect run history to lifecycle events and protected wake receipts, check retry limits, and verify Hand write boundaries with isolated fixtures.
3. **Prove the boundaries.** Run P0-7, P0-8, PV-17 and the typed CLI trial with the owner. Obtain independent MT-4 review. Verify Linux sandboxing, macOS profiles and model-specific privacy behavior. Keep unverified roles disabled. Then enable eligible readers before granting writing roles or tightening shell access.
4. **Acceptance and rollout.** Verify PDF isolation and the UI in a real browser, then test RCI quota and capped probes with the approved host configuration. Measure uninterrupted use, retries, cost and manual rescues for a week. Verify multi-project recovery, pairing and user services before deployment.

Owner-postponed work includes phone notifications and the external T3 bridge. Internal typed tools are separate. A generated handoff file is undecided given preserved thread history. Do not treat postponed items as release blockers.

## Delivery log

### Trial tip94

- **Correctness batch complete offline.** The isolated tool installation now includes the remote-file validator. Helper output no longer replaces the main turn's context estimate. The daily USD cap defers automatic work including report delivery, consultations and daily writing. Owner chat remains available. Herald passes news through without paid judgment at the cap.
- **RCI preflight implemented.** A structured `rci submit` approval needs its original Git tree and a valid signed binding. Missing or changed evidence cancels the approval. Shell strings and explicit force releases keep their existing behavior. The installed launcher builds a new snapshot without an expected-tree argument, leaving a gap between preflight and snapshot creation.
- **Run recovery partly complete.** The protected receipt remains authoritative. The server emits delivery outcomes after settlement. When raw steps expire, retained jobs and rules can show matching closure data. Events alone cannot restore removed history. Retry counters now stop on malformed data or exhaustion. Ten simultaneous resets with two slots started exactly once each in a simulated queue.
- **Multi-project recovery partly complete.** Interrupted Hands can reuse verified detached checkouts. Writer tests distinguish discovery of outside papers from explicit read grants. The read-only hub suggests stable, distinct launch ports and preserves live assignments. It does not bind ports.

### Trial tip95

- **Hand isolation implemented for guarded Claude jobs, pending live verification.** New detached checkouts use the ignored project directory `.lab-work/<job_id>` so they stay outside protected Claude settings and do not depend on the name of the Lab folder. Recovery moves verified legacy checkouts with their edits intact. The launch builds its sandbox after checkout selection. Hook tests cover ordinary edits, shell redirects, siblings, shared state, links, Git metadata and checkout replacement. The shell denial list covers existing entries at launch. This remains opt-in.
- **RCI restart checks improved.** The existing machine poller already follows recorded job IDs on restart. It now requests allocation records for those IDs and waits for consistent job-specific accounting before scoring. Today's resource metrics remain separate. Fixtures cover partial arrays, conflicts, unreachable machines, cleanup jobs and a single scoring after recovery. No automatic resubmission was added.
- **Unattended work.** Protected report delivery checks the original end time under the same lock as publication. An interrupted batch is retried after restart. A report displayed before a failed receipt write can be repeated. Claude and Codex reset clocks support local time and named zones, with a fresh-process test for one resume.

### Trial tip96

- **Snapshot checks.** Research Lab now uses the launcher's private-index method even when Git status hides untracked files. Structured submissions pass the approved tree through `RCI_EXPECT_TREE`. Local `rci-config` commit `0522541` verifies the snapshot and commit before transfer. A temporary repository with a simulated SSH command exercised a matching dirty tree and rejected a later edit. Other submitting hosts require the launcher update. The binding includes tracked Lab files and excludes ignored inputs.
- **Interrupted launches.** A lost exit status and a missing or incomplete submit record leave the launch pending. A fixture verifies that a later full record recovers the ID without a second launch or duplicate scoring.
- **Parallel jobs.** Hand hooks reject writes through a hard link to another checkout. The two-server hub test checks independent startup, ports and shutdown. Real loopback binding is unavailable in the current test environment.

### Trial tip97

- **RCI and Slurm.** Approval pages describe local snapshots and show GPU, task, node and array requests. Recognized submissions use only scheduler options and the active header of the selected batch script. The Lab checks Slurm export settings for snapshot metadata. `lab doctor` reports whether the local launcher source contains the snapshot variable. Explicit disk quota diagnostics enrich existing alerts. Later failures need a diagnostic and launch marker within the last 64 KiB of the local log.
- **Hand isolation.** Added macOS and Linux checkout tests using the generated denial lists. Settings and hook checks ran locally. Kernel enforcement still needs verification on hosts that can run those sandboxes.
- **Sustained work and pairing.** Provider reset clocks handle the repeated hour at the end of daylight saving time. Invalid zones and skipped clock times use the normal cooldown. An isolated two-device test covers pairing, restart, single-device logout and rejection of reused codes.

### Trial tip98

- **Probe assessment.** Added a separate Slurm partition list, approval preview and a check of the approved Git blob recorded in the event log. Checks cover one request including array concurrency. Aggregate reservations, home quota and promotion remain open. No automatic probe launches.
- **Deployment.** Generated user services let systemd create private state on first start and preserve literal paths in the working directory and command. Linux startup and restart still need a live check.

### Trial tip99

- **RCI records.** Preserve the approved tree with each launch and compare it with the local commit identified by the launcher's report, including on restart. A mismatch warns the owner. Reports from editable logs do not authorize cancellation. Probe advisories now include recent partition time limits from the same cluster. Direct RCI checks failed at DNS resolution, so home quota and MaxArraySize remain unconfirmed.
- **Hand isolation.** A missing checkout blocks tool use. Recovery and cleanup reject a Git pointer copied from another checkout.
- **Recovery and hub.** Queue updates stop if existing data cannot be read or parsed. Pending report delivery retries after recovery. The hub withholds links when multiple projects claim a live port and restores them once the conflict clears.

### Trial tip100

- **Research integrity.** A reported RCI tree mismatch holds automatic and ordinary scoring, including after a restart. An explicitly requested partial score keeps the warning. Missing commit evidence remains inconclusive. The Lab never cancels a remote job based on an editable log.
- **Typed tools and state.** Reject duplicate JSON keys, invalid protocol versions and invalid request IDs before tool dispatch. Shared tool locks no longer truncate existing files and reject links and pipes. The real provider trial and independent MT-4 review are still open.
- **Pairing and sustained work.** Code creation and redemption now share a process lock. Reset messages distinguish milliseconds, minutes and days. Commit-page tests use the same authenticated session to load and submit an action, including a race between two owners' sessions.

### Trial tip101

- **Recovery.** Experiment history, queue and work updates refuse malformed JSON, duplicate keys and unsafe file types. A damaged history holds scoring without blocking unrelated queued work. Hand checkout cleanup requires a readable queue. `lab check` identifies the affected file.
- **Slurm arrays.** The poller retains individually observed task indices across outages and restarts. A completed subset cannot establish success. Tasks never reported individually remain outside this check.
- **Budget.** Record previously unlogged background job charges, account for resumed sessions and retries, and compare totals before display rounding. Replaying a close keeps the original charge date. Actual provider billing still needs live verification.
- **Typed tools.** Consultations and editing tools reject invalid combinations before dispatch. The installed CLI trial and independent review remain open.

### Trial tip102

- **Probe preview.** Compare GPU requests with recent running jobs on the same cluster. Multiply per-node requests by allocated node counts and flag incomplete or stale checks. This remains advisory. Allocations missing from per-node reports, simultaneous starts and queued requests still need authoritative accounting.
- **Writer.** Refresh Codex sessions after brief, lesson or writing guide edits using the existing transcript handoff. The Claude refresh trial remains open.
- **Scheduled rules.** A failed enqueue leaves the rule due. A retained queue entry prevents replay after a crash between enqueue and the schedule history write. This protection expires when the entry leaves the queue.
- **Gemini picture checks.** Recheck staged inputs before dispatch and discard findings when the source image changes. Offline tests only. P0-8 still gates live use.

### Trial tip103

- **Run history.** Show pending or delivered reports using protected receipts matched to the job and end time. This works even when detailed steps have expired or settlement was interrupted.
- **Sustained work.** Respect absolute HTTP dates in Retry-After headers. Omit Claude compaction percentages when the main model’s context window is ambiguous.
- **Gemini reviewers.** Check staged files against project inputs before dispatch and recheck inputs and privacy before saving the review.
- **Provider trials.** Added an owner-run scratch check for file and shell denials. Stand-ins covered ignored denials and missing hooks. Live trust, web, MCP, helper and failure checks remain open. Writing gates stay closed.
- **Verification.** 201 focused tests passed from a clean archive using a local HTTP relay. Three Chromium checks skipped. Real sockets and live provider behavior remain unverified.

### Trial tip104

- **Owner boundary.** Print the login address only on a terminal, with `lab open` for a running Lab. Schedules and usage-limit state are standing files. Agents cannot run `lab pair` or `lab open`. Every GET route is classified by a test.
- **Providers.** Detect usage limits from error channels only, with one detector and one pause per model family, a cap on waits and a "Resume now" button. Real captured limit messages are still needed.
- **RCI.** Refuse a damaged binding history, record unbound Slurm launches, alert on a failed dependency. An end-to-end test runs a fake cluster from the owner's click.
- **Sustained work.** Admit reading checks, check steps and the Writer broker against the budget, and fail closed on an unreadable cost log. Record a scheduled occurrence before its work starts. Retry report delivery at most three times across restarts.
- **Deployment.** A systemd user unit that keeps agents' children alive, a kept Python for the service, a `/pair` page, `lab doctor` service checks, hash-verified KaTeX files and a CI workflow for Ubuntu and macOS. Not yet run on a real host.
- **State.** Read a state file again when it is replaced during the read. Change `work.json` only under its file lock and leave a damaged list untouched.
- **Experiments.** A planned page whose Results and Scored say only "Not run yet." is no longer shown as scored.
- **Papers.** Show a PDF inline with a per-route content policy.
- **Verification.** 2,714 tests passed on macOS with local Chrome and real loopback sockets, 6 skipped. Live providers, Linux, the service unit and the cluster remain unverified.

### Trial tip105

- **Typed tools.** The guard refuses a tool call that does not name its server, and the server serves only the caller whose secret the run holds. With `lab_is_project`, the guard, the tool server, the page hooks and the reader guard run from a private copy. A run whose tools did not start is stopped and a ruling it recorded is voided. Still off by default and untried with the real CLI.
- **Providers.** `lab verify` keeps the owner's provider checks in one protected per-machine record in place of source constants. One Gemini reviewer runner remains, gated by that record. Advisor chats on Claude start a new session after a brief or lesson edit.
- **RCI.** Unbound Slurm launches are marked also behind wrapper scripts. A home-quota hold and the limits of a declared probe are enforced at launch, with `promote` for the full run. Probes the Lab starts are counted from protected state. Both stay inactive until configured. The real quota command is unconfirmed.
- **Sustained work.** Optional stall and overall limits for chat turns, off by default. A reviewer's run moves once to its fallback on a usage limit.
- **Deployment.** `lab devices` lists and signs out browsers. Sign-ins survive a restart on a protected Linux host. After a run without the sandbox, stored sign-ins cannot be trusted and must be deleted by hand.
- **Hand checkouts.** A finished Hand's edits come back to the project all or nothing through the guard's checks, only with `hand_worktrees` on. Page checks see pages written in a checkout.
- **Housekeeping.** A test serves a project written by the first trial tip. Backup notes, and a doctor hint for a private folder whose project is gone.
- **Verification.** 2,830 tests ran on macOS: 2,814 passed, 6 were skipped and ten Chromium tests failed. Those fail at random on this machine, also on an export of tip104, and each passed in at least one rerun. Live providers, Linux, the service unit and the cluster remain unverified.

### Trial tip106

- **Desktop appearance.** Compact navigation and portraits, named project colors, palette previews and separate light and dark choices. Adds Catppuccin, Nord, Dracula and Solarized.
- **Research pages.** Scored experiments with a short answer show a summary above the reviews. Briefings link to current decisions and background work.
- **Verification.** 115 focused tests passed and five browser checks were skipped. The appearance picker was checked in isolation. Full Chrome integration remains unverified.

### Next implementation batch

1. **RCI rollout.** Verify launcher support on each submitting host. Implement the home-quota preflight against the host’s actual quota interface. Resource summaries are advisory. Enforce probe limits and promotion before enabling autonomous probes. Exercise interrupted submission and accounting on an approved small cluster trial. Decide how to handle changing Lab pages without excluding runnable inputs from snapshot verification.
2. **Hand isolation acceptance.** Verify the OS sandbox on macOS and Linux, including shared tools, scratch directories and paths changed between checks. Keep the feature opt-in.
3. **Sustained work.** Run the hub acceptance test with live sockets. Verify provider reset messages and interrupted delivery under sustained use. Confirm the budget unit and turn deadlines before changing settings.
4. Proceed with the provider, browser and deployment gates in steps 3 and 4 above. Local fixtures cannot establish those results.
