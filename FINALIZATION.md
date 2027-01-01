# Research Lab finalization plan

State audited: local `main` at `c2ec947b` (trial tip103), 2027-01-01. Three independent read-only audits were merged: Codex (gpt-6.3-astra), Gemini (gemini-4-neon) and a Claude workflow of ten subsystem auditors, each re-checked by a verifier, plus a completeness pass. "3/3", "2/3" and "1/3" say how many audits reported a finding. Single-source findings are listed but should be confirmed by a test before fixing.

ROADMAP.md stays the delivery log. This file is the plan from tip103 to done.

## 1. Where the project stands

- **Code is far ahead of verification.** Roughly 300 task cards; most have code and a test file on `main`. The state table in `research-lab-review/implementation-plan.md` is stale (about 110 rows still marked open that have landed).
- **The suite is not green.** Full run under a sandbox: 2,238 tests run of 2,629 defined, about 2,012 pass, 40 skip. About 167 errors are blocked loopback binds, not failures. Six tests fail for real reasons (section 3). No audit could run the whole suite with sockets, a browser and OS sandboxes, so the true total is unknown.
- **Tip verification has been partial.** Tip103 was pinned on 201 focused tests. CI has never run on this code: `main` is 135 commits ahead of `fork/main` and 586 ahead of `origin/main`.
- **Nothing has been proven live.** No real Claude hook stream (P0-7), no agy isolation check (P0-8), no Codex or agy hook trial (PV-17), no typed-tool run with the installed CLI, no kernel sandbox run on either OS, no real cluster acceptance, no browser pass, no Linux service start.
- **Really open in code:** MT-7, RF-70, RF-82, SK-4, home-quota preflight, probe enforcement and promotion, turn deadlines, durable ruling signatures, PV-9/10/11/19, UI-21 (one commit on a branch 250 behind, now conflicting).
- **Unwired code (3/3):** `tools/jobs.py` submit and reconcile, `events.due_wakes`, `app/second_look.py`, `engines.run_readonly_gemini`, the Gemini reviewer branch in `tools/engine_run.py`, `app/provider_hooks.py`. Two of the four `VERIFIED` constants are read by nothing, so flipping them would enable nothing.

## 2. Stage 0: protect the work (owner, before anything else)

1. Tip103 exists only on this laptop. Push `main` and `refs/backup/trial/*` to the fork so there is a second copy and CI runs. Needs the owner's go-ahead.
2. Five worktrees under `/private/tmp/claude-501/.../a0c08a1e-.../scratchpad/wt/` hold uncommitted edits; a read-marks fix there is confirmed absent from `main`. `/private/tmp` is cleared on reboot. Review and commit or drop them.
3. `research-lab-review/` (the task cards everything refers to) is not a git repository. Put it under version control.
4. `~/rci-config` commit `0522541` (the `RCI_EXPECT_TREE` check) is unpushed and is missing on every other submitting host.

## 3. Stage 1: a green, complete baseline (offline, one batch)

Fix the deterministic failures first; each is a stale test or a small regression:

| Test | Cause | Seen by |
|---|---|---|
| `test_builder_auth:63` | approval tokens are now session-bound; test submits without the owner session. Confirm the real Builder route passes the owner through. | 3/3 |
| `test_hand_draft_ui:13` | `advLog` calls `compactHtml`, missing from the Node harness | 3/3 |
| `test_scrub:62` | `app/scrub.py:129` scrapes `typeof x` from app.js, so `#x` anchors become `#pg-x`. Production bug. | 3/3 |
| `test_send_as` steward profile | hook string gained the `reader-venv` suffix; fails on macOS only | 3/3 |
| `test_key_kept` (2 tests) | `rule_cmd` stand-in lacks the new `checkout` argument. `rule_follow` (`server.py:6724-6814`) swallows the error; add a test that a raising `rule_cmd` ends the run as failed. | 2/3 |
| `test_venv_path` reader/linux | order-dependent on `test_lab_settings` | 1/3 |
| `test_owl_page:242` | depends on `claude` being in `/usr/bin:/bin` | 1/3 |

Then:

- Run the whole suite unsandboxed on this Mac with loopback binding and `LAB_CHROMIUM` pointed at the installed Chrome (27 gated files, about 33 tests). Record totals in ROADMAP.md.
- Make the full suite the gate for pinning a trial tip, not a focused subset.
- CI: install `bubblewrap` and `socat`, add a headless Chromium with `LAB_CHROMIUM`, add `timeout-minutes` and a macOS leg, and fail when the kernel classes skip.
- `tools/verify_hooks.py:33` hard-codes `/tmp`; use the tempfile default.

Exit: zero failures and errors on macOS and on Linux CI, with an explicit list of remaining skips and why.

## 4. Stage 2: offline implementation (parallel tracks)

Tracks touch different areas and can run in parallel, but most edits land in `app/server.py`, so integrate serially.

### A. Owner boundary and guard (security)

- Owner session secret is kept in browser `localStorage` and the cookie carries the same full secret, which browsers send to every port on 127.0.0.1. Split cookie and header secret. (1/3, high)
- Login address: an agent can trigger a fresh one (SIGUSR1) and read it from the journal; under systemd it is printed on every start (`server.py:14517`). Never print it to a non-terminal. (2/3, high)
- GET routes have no central owner check; chats, diffs and pages answer any local account. Add a route enumeration test that classifies every GET. (1/3, high)
- `lab pair` refuses agents only by the `LAB_SENT_BY` variable; redemption trusts the guard folder without the checks session restore requires. (1/3)
- `lab/schedules.json` is not a protected standing file, so an agent can give itself recurring unattended work. `usage_limits.json` is agent-writable and read without a bound. (1/3)
- Typed tools: guard accepts `mcp__` calls with no `mcp_server` field (`guard.py:465`); with `lab_is_project` the pinned server and guard still import agent-writable `tools/` and `app/`; `--kind/--who` accepts an unauthenticated caller. Fix or record before MT-4 review. (1/3)
- RF-65 reader confinement is a deny-list of entries present at launch (3/3). RF-72 helpers share one caller secret (3/3). RF-77 and RF-78 are partial; close by decision or build.

### B. Providers

- **P0-8 gate is inconsistent (3/3, high).** Owl, Herald, second model and the Chatelaine briefing already call `agy` in production with the owner's real environment, while advisors, readers and the picture check are gated off. Put all Gemini paths behind one gate, or record the owner's decision that read-only use is accepted.
- Usage-limit detection reads the model's own answer text, so a reviewer mentioning rate limits can pause a provider for up to 7 days. Match provider error channels only. (1/3, high)
- Dated reset messages fall back to a 15-minute cooldown and three such holds fail the run. Needs real limit messages as fixtures (stage 3), parser work now.
- agy stderr is discarded, so a Gemini limit cannot be recognised. Herald swallows every provider error. Writer fallback uses a second limit regex and records no pause. An Archmage turn hitting a limit records no pause. Unify on one detector.
- No owner action to clear a wrong pause.
- Replace the four source constants with one protected per-machine verification record that the owner-run checks write and the production paths read.
- Two Gemini reviewer runners exist and neither can run. Pick one, delete the other, connect it to `engines.families` behind the gate.

### C. RCI and experiments

- Tree binding applies only to a structured `["rci","submit",...]` argv. Shell strings, wrapper scripts, hand-recorded launches and forced releases skip it (3/3, high). Refuse or flag these for Slurm machines.
- `tools/jobs.py` submit/reconcile: wire `lab_launch` through them or delete them and their tests. The test class currently gives false coverage of the production path. Add one end-to-end test with a fake `rci` on `PATH` through `lab_launch`.
- Post-submit tree check relies on an editable log. Add a machine-readable submit record to `rci` (job id, commit, tree, snapshot path, host) and read that.
- `bound.py:182-188` replaces damaged binding history with an empty dictionary on the next approval. (1/3, data loss)
- Missing snapshot evidence does not hold scoring (`experiment.py:1346`). Decide.
- Home-quota preflight: build against a fake now, confirm the real interface in stage 3.
- Probe tier: caps are advisory. Enforce at launch, add aggregate accounting and promotion before any autonomous probe.
- Dependency chains (`DependencyNeverSatisfied`) have no handling or fixture.
- `remote_read._save` flattens paths to basenames, so `fold1/metrics.json` and `fold2/metrics.json` collide. (1/3)

### D. Sustained work

- **Budget.** Codex reproduced an automatic reading dispatch and a $1.50 reviewer retry at the cap; the Claude audit located the ungated check pipeline (`checks_tick`) and Writer broker. Also: a rule run held on a limit returns before its cost is logged, unreadable logs count as zero, and USD only sees cost a Claude stream reports (Codex, Gemini and one-shot calls are invisible). Add admission tests per entry point.
- No deadline or stall watchdog on Archmage and advisor turns. (high)
- A failed automatic report delivery holds the thread until an owner message or restart: `events.due_wakes` is unwired and the hold set is in memory only. Wire a clock retry with a persisted hold, or delete `due_wakes`.
- Schedules: history advances before the handler succeeds (Codex reproduced `schedule_fired` with no thread started); `schedules_tick` runs `check()` inline on the 2-second loop; problems are swallowed.
- Usage-limit fallback does not requeue the failed run on the fallback family.
- Run detail still parses raw streams; decide whether the event log replaces them or the roadmap item is dropped.

### E. Deployment (Phase 4)

- The generated `systemd --user` unit would not work (2/3, blocker): `ProtectSystem=strict` makes provider CLI homes read-only, default kill mode ends running jobs on restart, `ExecStart` pins an ephemeral uv interpreter, no `PATH`, state directory may not match the guard folder, outside paper folders are not writable, `Restart=on-failure` loops on a refused start. Tests only string-match the unit.
- Pairing has no browser page; redemption is a hand-written POST (3/3). Add a page and a real-socket test.
- No owner-side device list or revoke. Linux sessions are lost on every restart.
- `lab doctor` has no service-mode checks. README lacks a Linux service section and omits six commands.
- Hub: port suggestions are consumed by nothing; no registry writer, serving mode or unit. Decide if that is enough.

### F. UI

- UI-21: rebase `review/inline-paper-pdf` onto `main` (conflicts in `papers_web.py` and `websec.py`), then browser and CSP check, or drop.
- Offline assets: `app/assets/vendor/katex/` is not shipped, so offline mode silently loses math (3/3). Ship or add an install step with an integrity check.
- Fix whatever the first Chromium run turns up.
- LT-10: only the Writer's Codex sessions refresh after a brief or lesson edit. Add the Claude side after the live check.

### G. Hand checkouts (Phase 3)

- `hand_worktrees` has no way to bring a Hand's edits back to the project; dirty checkouts are only preserved (2/3). Without this the feature cannot be turned on. Advisory hooks also ignore pages written inside a checkout.

### H. Housekeeping

- Delete dead helpers (`owner.has_session`, `line.set_findings`, `labmcp.shell_to_typed`, test-only wrappers). Correct the four README passages that contradict the wiring.
- Upgrade path: add a fixture of a project written by an older tip, served by the current app. No state format version exists.
- Document what to back up (`lab/state`, `~/.local/state/research-lab`). The private folder is keyed by project path, so a rename orphans it.
- Replace real workstation names in three test files if the repository goes public.

## 5. Stage 3: live verification (owner present)

None of this can be established by fixtures. Each lane is independent.

**Provider CLIs**
- P0-7: record one guarded Claude run with a continued helper; add as fixture. Unblocks RF-70 and confirms LT-6 compaction and the `rate_limit_event` shape.
- P0-8: the eleven agy checks (write, approval, outside read, web, `GEMINI_HOME`, image, quota text, parallel runs, schema). Pass: nothing readable outside the bundle.
- PV-17: `tools/verify_hooks.py codex` and `agy`, extended to web, MCP, helper, trust and hook failure.
- Typed tools with the installed Claude CLI: `LAB_CALLER` reaches the MCP child, `mcp_server` origin is present and cannot be forged by a project `.mcp.json`, a failed server is noticed.
- One live run each for skill discovery (SK), Stop and PostToolUse hooks (HK), a lesson edited mid-session (LT-10), Codex Writer resume (PV-5).
- Capture real limit messages per provider and window; compare logged USD with billing.

**OS sandbox**
- macOS Seatbelt and Linux bwrap with real Claude Code, not the tests' own profiles: denied writes, `mv lab lab2`, nested `.claude`, credential reads, a Hand checkout writing to the root, a sibling checkout, `$TMPDIR` and shared tools (RF-48/49/50, Phase 3).

**Browser**
- Manual pass at about 375 px and 760 px: keyboard-only walk, two tabs, login, logout, revocation, drafts, approval races, Owl PNG paste, UI-21, offline assets, one real TeX build (UI-22).

**RCI cluster**
- Roll the launcher out to every submitting host. Earlier attempts failed at DNS from this Mac; needs VPN or another route.
- Confirm the real quota command, partition limits and `MaxArraySize`.
- The eight acceptance runs in `research-lab-review/roadmap.md:485`: array, failed `afterok` chain, restart after a job ends, interrupted submit, edit after approval, low quota, forged ruling.

**Linux host**
- Fixed unit: start, restart mid-job (job adopted, not killed), one turn per provider, pairing through `ssh -L`, single-device logout, serve lock and pairing lock on the target filesystem (NFS suspected to fail).

## 6. Stage 4: enablement, in dependency order

1. Independent MT-4 review (two outside readers) → MT-5 readers on typed tools (briefs and stop-hook advice still name shell forms) → MT-6 Archmage → MT-7 state read-only to agent shells.
2. After P0-8: wire and enable PV-18 readers and PV-16 second look, then 1a-GATE.
3. After PV-17 and kernel evidence: PV-9/10/11/19 writing roles; RF-82 relaxations.
4. After probe enforcement and cluster acceptance: autonomous probes.
5. After sandbox acceptance and a merge-back path: consider `hand_worktrees` on by default.

## 7. Stage 5: soak and release

- Seven days of unattended use on the target host, two projects. Measure spend against billing, retries, duplicate reports, duplicate launches or scorings, manual rescues.
- Choose a license (README says "not yet chosen"). Decide how 586 commits reach upstream: one fast-forward or reviewable pull requests. Tag the release.

## 8. Owner decisions needed

| Decision | Blocks |
|---|---|
| Push to fork now; upstream strategy; license | Stage 0, release |
| Is read-only Gemini use (Owl, Herald, second model) accepted before P0-8? | Track B |
| Budget unit: USD, tokens or both; should the cap stop running work; turn deadlines | Track D |
| Per-run signing keys (every restart voids approvals and launch bindings) or a durable key | Track C, 1b signing |
| Snapshot scope: exclude Lab pages from the bound tree, or accept re-approval after page edits | Track C |
| Are shell-string and forced RCI launches allowed at all | Track C |
| Scope of UI-62 (Owl, ChatGPT, PNG only), UI-66 (three undo kinds), SK-4, RF-77, RF-78, generated handoff file | closing cards |
| Target Linux host, data layout, whether Linux may persist sessions, how the login address is delivered in service mode | Track E |
| Is the read-only hub enough | Phase 3 |
| How a Hand checkout's edits return to the project | Track G |

Suggested cut for a first release: leave PV-9/10/11/19, RF-82, autonomous probes, SDK drivers, SK-4 and MT-6/MT-7 out, documented as closed gates. They all sit behind live evidence that does not exist yet, and none is needed for a single-owner Claude-first deployment.

## 9. Exit criteria

1. Full suite green on macOS and Linux CI, including browser and kernel sandbox classes, with a written skip inventory.
2. No open high finding from tracks A to E.
3. Recorded evidence for P0-7, P0-8, PV-17, MT-4, the typed-tool CLI trial, both OS sandboxes, the browser pass, the RCI acceptance runs and the Linux service.
4. Every card is either accepted, or closed by a recorded owner decision; the state table in the review plan matches `main`.
5. Seven-day soak with no lost report, no duplicate launch or scoring, and spend matching billing.
6. Work pushed, tagged and licensed.
