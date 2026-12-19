# Focusdesk · Next phase

**Goal** — Open Focusdesk, identify the next useful action in two seconds and start it in one deliberate action. After an interruption, come back to the same work without reconstructing context.

## Current implementation

The [daily guide](docs/daily-use.md) covers the changed controls. The ten changes below are implemented in the checkout. Native COSMIC verification is still open. Use the scenarios in `tests/test_daily_workflows.py` when changing any of them.

| Area | Behavior to preserve |
| --- | --- |
| 1. Short sessions | Finish after five active minutes returns to Focus. Logging and rest are optional. Paused time does not count toward ten minutes. Natural expiry under ten active minutes also returns to Focus. |
| 2. Ending a break | End break is available from Focus, the panel, the popup, the floating timer and Ctrl+K. Keep notes and release immediately. |
| 3. Timer lengths | Explicit minute buttons start the promised timer. Manual task starts use the selection. Reminders retain their own duration. Suggested starts can be shorter. |
| 4. Identity and drafts | Renaming the selected task retains its ID and links. New task clears the selection. Automatic focus preserves the form. The latest unsaved draft can also be recovered after restart. |
| 5. Skipping | Skip clears the prompt. Real work remains eligible. Skipped generated occurrences do not become new tasks. |
| 6. Switching | Switch task saves the first attempt. Carry the exact remaining seconds or choose a new timer. A failed replacement leaves the original task available. |
| 7. Corrections | Undo completion, a removed reminder, attendance or supported removals. Keep newer edits and hold elapsed reminders. Reopen tasks later. History deletion stays permanent. |
| 8. Opt-in protection | Fresh installs get a weekday reminder. Keep existing automatic schedules. Emergency release cancels queued starts. |
| 9. Planning | Use the earliest linked deadline. Check meals, class travel time and upcoming appointments before suggesting work. Show shortfalls even if a reminder defers a task. |
| 10. Dashboard | Keep the current task and its next action prominent. Preserve keyboard focus on refreshed task rows and keep outcome shortcuts on Focus. |

### Verification for desktop build `f7a847af`

- On a virtual X display, `/usr/bin/python3 -m unittest discover -s tests -v` ran 180 tests. 166 passed, including all 25 new workflow tests. One panel test errored because AyatanaAppIndicator3 was unavailable. JavaScriptCore 6.0 was missing, so 13 browser tests skipped.
- The 13 extension tests passed separately with a temporary Node VM harness. The panel initialization check passed with a test double. Recheck both with native dependencies on COSMIC before release.
- At 680×720, Ready, Active, Break, Tasks and Timetable fit the requested window. GTK reported missing Cairo context conversion, so these measurements cover layout and behavior only. Inspect actual drawing on the target laptop.
- An automatic session preserved an unsaved title, step and 45-minute selection. A queued start stayed stopped after emergency release. A due reminder took priority over a simultaneous break handoff.

## Daily-use improvements after the first ten changes

- **Long lists.** Timer pauses and step counts now load in batches. Tasks skips rebuilding unchanged rows. Ctrl+K searches the complete catalog in memory and renders results in batches of 40. Scrolling or using the arrow keys loads more rows.
- **Measured impact.** On the synthetic 300-task fixture with one timer per task, an unchanged Tasks refresh went from 604 SQL statements and about 393 ms to 7 statements and about 6 ms. A repeated launcher keystroke went from 306 statements and about 104 ms to zero statements and about 18 ms. These are warm virtual GTK measurements. First render and rebuilds after real edits still need attention.
- **Choosing work.** During a break, Ctrl+K can start a task directly while saving the break notes. During focus or pause, an eligible task opens the switch dialog with that exact task selected. Dismissed generated reminders and archived course tasks stay out of the launcher and switch list. Search uses the earlier linked deadline.
- **Changed reminders.** Stale popup actions recheck the original appointment, task and recurring settings before opening a resource, starting, skipping or snoozing. An early manual start with the dashboard loaded offers to restore the personal reminder. A newer booking takes priority. Elapsed reminders return to the log without starting protection.
- **Verification.** The 43 targeted workflow, work-log, launcher and reminder checks passed. Native desktop checks remain open.

## Phase 2 · version 1.7.0

- Short timers leave breaks optional. The latest Focus draft can be restored for seven days. Check for newer task edits before restoring it.
- Custom meal windows apply to planning and suggestions. The timetable still shows the campus recess. Next Up explains shorter timers and flags a different saved protection mode.
- Search and restore archived tasks without using Done. Restore leaves cancelled reminders off. Immediate Undo can recover the original booking.
- Simultaneous reminders share one popup with a View all action. Class and automatic-start rules still apply.
- Browser history navigation is available while paused or after focus ends. Recovery depends on the browser and site.
- Waiting on accepts a return step. A failed release leaves the task active. Make it smaller keeps the original action until confirmation. Both changes offer Undo.
- Research and Closed work share a selector. The active choice is marked and missing Closed work prerequisites link to setup.

## Phase 3 · version 1.8.0

- **Day** combines class travel, meals, quiet commitments, focus reminders, actual timer intervals and usable gaps. The editor checks the first week for conflicts. Change one occurrence or future repeats. A day routine prompts once at its start. Existing scheduled automation keeps its separate controls.
- The Focus form keeps independent drafts for seven days. Switch task can search similar names, next steps, courses, modes and IDs. Nearby reminders share a prompt. Later automatic starts stay at their scheduled time.
- Editing one task in the 300-task virtual GTK fixture took about 15 ms for the update and refresh. The test changes a first step and reuses unchanged rows. It excludes screen painting and initial widget creation.
- **Temporary draft** in the browser toolbar holds a manual copy of text in a separate tab. There are no extra permissions or automatic form reads.
- Lightweight verification covered the planner, draft switching, reminder timing, task edits, installer file list and browser logic. Native COSMIC, panel behavior and browser navigation on real forms still need verification.

## Phase 4 · version 1.9.0

- **Daily routine** is available from Day and Settings. It shares wake-up, bedtime and optional breaks across Day, Next Up, automatic starts and Study plan. Weekends and individual dates can override the usual template. Existing meal times carry into setup.
- **Changing plans.** Overnight commitments span both calendar dates. Jump by date, preserve keyboard focus on refresh and review a proposed move before saving. The move applies to a single occurrence.
- **Goals.** Planned practice can replace a goal reminder and count toward its target. Skip keeps the separate reminder quiet. Linking retires an already prepared preview.
- **Large lists.** In the synthetic 300-task GTK check, initial widget construction took about 44 ms for 40 rows compared with 313 ms for all 300. Search still scans the full list. The measurement excludes painting.
- **Verification.** Fifteen focused checks passed, including simulated lock, long sleep, unavailable guard and panel icon updates. Sixteen browser logic checks passed using simulated APIs. The cloud Chromium profile blocked loading the unpacked extension. Native COSMIC panel and real-browser reload and discard behavior need device verification.

## Daily planning and desktop improvements · build `00e05a60`

- [x] **Changing sleep patterns.** Review old and proposed break times together before saving. Move only breaks outside the new awake hours, preserving order and duration. Keep times returns to manual editing.
- [x] **Repeated exceptions.** Daily routine lists dated overrides, their hours and the template each reset will restore. Reset and Clear past can be undone before saving. Bulk cleanup protects yesterday until the next wake-up. Exceptions survive history deletion.
- [x] **Day changes.** Move… offers up to five full-length openings on the selected date or the first available date in the following week. Confirm in the editor, then follow the saved date. Future repeats stay in place.
- [x] **Late work.** Keep the calendar-day budget consistent with Goals. Show the daily target, logged minutes, time left and midnight reset. Identify timer minutes between midnight and bedtime within the new date’s total, excluding pauses.

**Workflow fixes.** Midnight goal previews survive the minute before delivery. A ten-minute goal start keeps its promised duration. Old break actions cannot extend a later attempt. Task edits update untouched Focus fields while preserving drafts. Attendance counts extra classes through term end. The Companion clears an old save receipt when a new thought is typed.

**Verification.** At `4bec79e`, 118 targeted checks passed across daily workflows, planning, goals, academics, browser logic and affected app actions. The GTK3 CSS parsing smoke check also passed. The virtual GTK walkthrough covered the routine preview, cleanup and keyboard loop. See section 3 for display coverage.

## Next work in priority order

1. **Desktop verification.** Check real COSMIC panel actions, a lock during reminder delivery, sleep across a timer boundary and the guard going offline. In Chromium and Firefox, test draft memory pressure, cancelling reload, history-disabled forms and restoring a previous tab without recording form data.

2. **Device walkthrough for Day and Ctrl+K.** Use a long list and a duplicate title. Move a selected result beyond row 40, scroll in both directions, press Enter and verify the task ID. Check that Escape returns to the original field. Keep a Day action focused through a minute change and a booking edit. Cover travel boundaries, live timers and midnight rollover.

### Day and launcher measurements

Five-sample medians on virtual X, comparing the working tree based on `14d1a8e` with the earlier launcher selection fix against the same tree with Day row reuse and launcher paging. Times cover synchronous callbacks and exclude painting. The visibility check runs after GTK layout. These are performance measurements only.

| Scenario | Before | After |
| --- | ---: | ---: |
| Day minute change | 9.94 ms, 21 rows built | 1.37 ms, 0 rows built |
| Day refresh after invalidation with unchanged events | 12.88 ms, 21 rows built | 1.66 ms, 0 rows built |
| Clean Day switch | 0.67 ms | 0.67 ms |
| Ctrl+K selection moves from 2 to 280 of 300 | 55.09 ms, 280 rows | 9.47 ms, 40 rows |
| Correct selection visible after layout | 0/5 | 5/5 |

Run `tests/profile_refresh.py` and `tests/profile_launcher.py` with Python 3 and GTK3. The two Day refresh cases still use 23 SQL statements each. Clean switches use zero. Launcher results load in both directions as needed.

Use the sections below as acceptance checks, including regression checks for work that is already implemented.

## 1 · P0 — Trust the timer through interruptions

- [ ] **Establish a device baseline.** Record the build ID, COSMIC version, display scale, browser family and installation type. Use a disposable task, a short timer and a separate test profile. Run the matrix below before changing lifecycle code. Record pass, fail or untested and the exact transition that failed. Keep task text, URLs and personal activity out of diagnostics.
- [x] **Reconcile once on wake.** Trace `desk.py` through `_recover`, `step`, `_recover_expired_focus`, `schedule` and `_break_handoff`. Reconcile the guard and session before selecting a prompt. Use work ID and session start to reject callbacks from a previous attempt. Never infer Done from elapsed time.
- [x] **Resolve competing prompts.** Keep protection failures visible. For routine prompts, verify that an imminent class takes precedence over a fresh work reminder, followed by a break handoff and an optional nudge. Keep displaced work in Today’s log. Respect explicit automatic schedules and their class-pause setting. Never replay an overdue automatic start.

| Device exercise | Expected result |
| --- | --- |
| Start Research, lock, unlock before expiry, then restart the dashboard | One live attempt, correct remaining time, no repeat workspace launch. Panel and floating timer agree. |
| Suspend across focus and break expiry, wake during class, then unlock at lunch | No burst of overlays, stale break prompt or late automatic start. History excludes time beyond the valid attempt. |
| Restart the service during a timer, then repeat after expiry | A matching guard resumes once. Interrupted work offers recovery with its saved step. No duplicate session or invented result. |
| Start Closed Work, disconnect and reconnect the browser | Coverage reflects missing protection and clears on reconnect. An unavailable prerequisite produces an actionable setup path. |
| In Chromium and Firefox, type an unsaved thought, refresh policy, try a research peek and let it expire | Draft and focus survive. The exception expires on time. Saving once creates one thought. |
| Finish normally, use emergency release, then test guard expiry after the app exits | Restrictions clear in each case. Unrelated hosts entries remain intact. Verify rollback failures with isolated fixtures. |
| Type in an editor as a reminder appears | The editor keeps keyboard focus. The overlay accepts input only after deliberate interaction. |

**Evidence** — Add fixed-clock cases to `tests/test_recovery.py` and `tests/test_app.py` for observed failures. Use `test_guard.py`, `test_cosmic.py` and `test_extension.py` for component behavior. A virtual GTK display cannot certify a COSMIC session.

## 2 · P1 — Carry one task through the day

- [x] **Morning.** Reuse the Ready form and Next Up. Preserve typed text and an explicit selection first. Otherwise show an interrupted task with its saved next step, then a due commitment, then the highest-ranked ready item. Show a future reminder as upcoming until it is due. Reuse `worklog.next_up(ready_only=True)` for suggestions. Keep the generic shortcut free to choose the current priority.
- [x] **Starting.** Make the task, first step, protection profile and actual duration legible before activation. Keep **Just 10 min**, timetable fits and shortened Study Plan starts temporary. Check the next ordinary start and the saved CLI default after each. Preserve opt-in workspace opening for manual starts only.
- [x] **Finding work.** In `launcher.py` (extracted from `ui.py`), review `palette_items` and `_palette_match_score`. Put exact names and course codes ahead of partial matches. Use recent explicit selections to break ties. Distinguish identical titles with course, due date or next step. Keep query and highlighted ID stable across refreshes. Escape returns to the original field.
- [x] **Getting unstuck.** Check **Stuck? → Make it smaller** with an unsaved draft. Cancel leaves the previous step intact. **Waiting on…** removes work from suggestions until unblocked. Preserve text, cursor and selection through tab switches, minute ticks and cancelled dialogs. If a timer changes while a dialog is open, never apply it to another attempt.
- [x] **Evening.** Use **Today’s log → Tomorrow** to set one next action and an editable time. Keep automatic start off by default. Show an existing reminder before replacement. No mandatory wrap-up dialog.

**Walkthrough** — Create two tasks named “Submit lab” in different courses. Start one, add a checklist step, record Progress, block it, switch tabs and restart. Unblock and continue, then schedule tomorrow. Reopen before and after the scheduled time. Expect one work ID, separate attempts, the original goal and workspace, intact saved notes, one pending reminder before it fires and no edits to the other task.

## 3 · P1 — Make the interface easier to scan

- [ ] **Responsive layout on COSMIC.** Verify 100% and native 150% scaling at 1366×768, 1024×768 and 680×720. Virtual X captures near all three sizes covered Ready, Active, Paused, Break, Tasks, Day and Timetable in both themes at normal scale and with a GTK scaling approximation. Below 760 pixels, More holds secondary navigation. Only the timetable grid scrolls sideways. List wraps long course names.
- [x] **Dark appearance.** Shared GTK colors cover CSS, Cairo, timetable tiles, overlays, popovers and focus rings. Status text and symbols accompany color. The 27 sampled text/background pairs per theme exceeded 4.5:1. Headless Chrome checks covered the blocked and draft page layouts and contrast in both themes at 680 pixels.
- [x] **Protection clarity.** Setup distinguishes browser and app control problems and prioritizes blocking service failures. Pausing activity tracking has a separate control.
- [x] **Keyboard loop.** Tab, Shift+Tab, Enter, Space and Escape covered capture through Continue, Stuck?, task menus and emergency release in both Adwaita themes. Alt+E focuses Emergency stop. Space activates it.

**Acceptance** — Complete capture → start → smaller step → break → save → continue without a mouse. Repeat with a long course name in both themes. Check GTK3 CSS parsing with `test_css_loads_cleanly` and verify the controls in `tests/test_ui_smoke.py`.

## 4 · P2 — Make semester decisions consistent

- [x] **Compare effort with time left.** Use the earlier of the personal and linked assessment deadlines. Deduct recorded timer and manual work once. Compare remaining effort with usable time before the deadline after class travel, meals, appointments, breaks and daily limits. Show unknown estimates as estimates. Use a shortfall to break ties within the same urgency group before considering wider ranking changes.
- [x] **Explain the shortage.** In the existing Study Plan row, show a concrete reason such as “90 min remaining · 40 min free before Fri 16:00 · 50 min short”. Keep direct task and assessment editors. Recompute Next Up, Study Plan and Radar after a save, completion or cancellation. Never change a deadline or book time automatically.
- [x] **Attendance.** Use the same 14-day lookback everywhere. Distinguish unknown attendance from absence. Show how many classes can be missed or must be attended to meet the target. Open the relevant occurrence from Attendance Watch. Preserve notes and undo.

**Fixtures** — Check a cancelled lecture, back-to-back classes ending at 12:30, a 14:00–17:00 lab, an assessment with linked prep, overlapping commitments, a changed deadline and a course with no marked classes. Verify duplicate titles by ID. At 09:00 before a 09:30 class, a 25-minute suggestion still fits to 15 minutes. At 12:25 and 17:05 keep meal time free. Manual timers remain available.

**Completed work.** Planning uses a shared config and plan. A larger shortfall breaks ties at equal urgency and effective ordering time only, and explicit manual order is preserved. Attendance uses the same lookback from today through 14 days ago inclusive for unmarked occurrences while keeping marked semester totals separate, opens the latest ended unmarked occurrence and then recent marked ones, and preserves class notes and Undo.

## 5 · P2 — Reduce refresh work and keep changes reviewable

- [x] Measure SQLite statement count, refresh time and widget rebuilds for idle ticks, minute changes, tab switches and edits. Use the same sample semester before and after. A steady countdown should update the clock without rebuilding task lists.
- [x] Start with the most expensive measured path. Invalidate only affected pages, retain midnight rollover and refresh visible time-sensitive content after wake. Keep draft state separate from rendered widgets.
- [x] Extract one cohesive part of `ui.py` at a time, beginning with the launcher or Ready controls. Keep lifecycle decisions in `desk.py` and ranking in `worklog.py`. Update installer and build identity lists for new desktop modules. Separate behavior changes from file moves.

**Completed work.** Ready uses a minute cache through class end or data change, clean Day is reused, invalidation is work-only where appropriate and dialog refresh runs once. `ui.py` shrank from 5138 to 4618 lines, and `launcher.py` and `overlays.py` are included in the installer and build ID.

**Measured refresh profile (`90c7e8e` vs `c837198`).** Both commits ran the identical `tests/profile_refresh.py` harness (copied into the baseline) on virtual X GTK. Values are 5-sample medians on a synthetic fixture with 5 courses and 40 tasks and cached clients. `win.tick_update` excludes `App.step` and GTK drain, tab switches use `set_current_page`, and task edits call `App.update_work` on Tasks excluding the dialog. Timings are noisy. Columns show before `90c7e8e` (B) to after `c837198` (A) for synchronous ms, SQL statements, refresh calls (`pages`) and task rows (`trows`).

| Event | Sync ms (B→A) | SQL (B→A) | Refresh calls (B→A) | Task rows (B→A) |
| --- | ---: | ---: | ---: | ---: |
| idle steady (p0) | 0.16 → 0.13 | 0 → 0 | 0 → 0 | 0 → 0 |
| idle rollover (p0) | 18.68 → 16.63 | 83 → 38 | 1 → 1 | 0 → 0 |
| Tasks rollover (p8) | 3.95 → 3.68 | 7 → 7 | 1 → 1 | 1 → 1 |
| Day rollover (p9) | 14.86 → 14.77 | 23 → 23 | 1 → 1 | 0 → 0 |
| clean tab Day (p9) | 15.63 → 0.93 | 23 → 0 | 1 → 0 | 0 → 0 |
| dirty tab Day (p9) | 18.43 → 15.98 | 23 → 23 | 1 → 1 | 0 → 0 |
| clean tab Tasks (p8) | 1.14 → 1.12 | 0 → 0 | 0 → 0 | 0 → 0 |
| dirty tab Tasks (p8) | 3.02 → 2.63 | 7 → 7 | 1 → 1 | 0 → 0 |
| task edit (update_work) | 9.08 → 8.53 | 10 → 10 | 1 → 1 | 1 → 1 |
| active steady (p0) | 0.25 → 0.24 | 0 → 0 | 0 → 0 | 0 → 0 |
| active rollover (p0) | 0.25 → 0.23 | 0 → 0 | 0 → 0 | 0 → 0 |

**Verification (at `c837198`).** 85 focused tests passed, including CSS on virtual X. The full suite was not run at that commit; see **Delivery checklist** below for the full-suite run at `54a5ebc`. Live COSMIC, Wayland and device checks remain outstanding.

## Delivery checklist

- [x] Use focused commits in the priority order above (`02defd5`, `dff1d3c`, `54a5ebc`). Review diffs and update the daily guide wherever a control moves. Preserve the existing data and workflows. Use `PRAGMA table_info` for any required idempotent SQLite column migration.
- [x] Keep GTK3 CSS valid, Wayland overlays `ON_DEMAND`, and Chrome MV3 and Firefox MV2 compatible. Guard session storage with `api.storage && api.storage.session`. Preserve guard rollback, panel countdown, auto-hide and optional Closed Work browser minimization.
- [x] Run `python3 -m unittest discover -s tests -q` once after integration. Fix regressions and rerun affected checks. Record the tested commit, results, skipped checks and remaining device checks separately.
- [x] Keep calendar management with Muse. No post-class review popups, new dashboards, gamification or background telemetry. Keep the existing experiment below optional and outside the release criteria.

**Verification (tested code commit `54a5ebc`).** `python3 -m unittest discover -s tests -q` ran 256 tests in 81.331s in an isolated temporary `HOME` on virtual X11. **All 256 passed with no skips**. `git diff --check` was clean. Code coverage spans P0 reconciliation and prompt prioritization (`02defd5`), P1 Ready/draft/temporary-duration/dialog-guard workflows (`dff1d3c`), and P1 launcher ranking, disambiguation, selection and focus retention (`54a5ebc`).

- [ ] Verify native COSMIC and Wayland behavior, panel controls and browser draft/navigation on the devices in the matrix above.

## Muse and Dot · client integration pilot

Chrome pairing and the [optional REST service](docs/remote-planner.md) share one desktop planner. See [PLANNER.md](PLANNER.md) for commands, pairing and one-time guidance. The installer leaves all remote grants off by default. Each paired site has broad task access. Optional day planning adds week views, recent effort, goal trends, academic deadlines and one-time Day reservations. Separate permissions for [long-term planning](docs/remote-planner.md#give-muse-long-term-planning-access) cover goals, course records, assessments, prep tasks and planner-created Day series. The [day manager prompt](PLANNER.md#day-manager-instructions-for-muse-or-another-planner) covers a rolling 12-week plan. The owner's preferences in the guide direct the planner's behavior. Per-goal permission enforcement and automatic background planning are future work.

- [ ] Verify the intended web client supports top-level Chrome extension messaging, secure credential storage, persistent instructions and scheduled execution. Give the client the guide once and check that it can fetch live context. A chat-only client needs an adapter.
- [ ] Pair a disposable client in Chrome, create a 30-minute CP reminder, retry after a disconnect, then verify it appears once in Day and still fires with Chrome closed. Record the outcome, reconnect and adapt the next exercise. Check skipped reminders, revocation and recovery from Trash.
- [ ] Test conflicting edits from two clients and a person. Consider adding planner attribution, changes that can be undone, optional enforcement per goal and automatic replanning only if the pilot shows a benefit.
- [ ] Keep calendar ownership in Muse. Focusdesk handles local bookings, timers and progress. Reuse the same operations for Dot. Verify private Serve from the actual cloud client, including vault entry, read-only access, one approved write, replay, revocation and a scheduled run with Chrome closed. Keep MCP and cloud storage deferred.

### Is the guidance useful?

- **CP practice.** Muse books a 30-minute block for one problem and a short explanation. After 24 minutes the student records “failed on duplicate values” and leaves “write a counterexample” as the next step. Muse schedules that step on the next eligible day instead of raising difficulty based on elapsed time. An unknown outcome stays unknown. Respect deliberate skips.
- **Research.** Dot sees “baseline reproduced” and “compare run B” on an authorized task. It can book an available window for that step. If the task is waiting on GPU access, leave it blocked and choose another approved task. Avoid adding a separate calendar, chat screen or new progress form.
- **When to skip the connector.** A fixed daily practice time and unchanged curriculum already fit Goals and Day. The extra integration earns its place if the planner adapts the work to findings, blockers or real schedule changes.

[Four interruption studies](https://doi.org/10.1287/orsc.2017.1184) found that briefly planning a return to work reduced attention residue under anticipated time pressure. A [meta-analysis of 138 randomized studies](https://doi.org/10.1037/bul0000025) found an average benefit from monitoring progress. In contrast, a [college study with over 9,000 students](https://www.nber.org/papers/w25036) found no gains in grades, credits or retention from scheduling and low-touch support. These studies leave the benefit of autonomous scheduling open.

**Personal pilot.** Compare five matched pairs of practice days with the same time budget and similar problem difficulty. Randomize which day uses a fixed reminder and which uses adaptive planning. Agree on a result in advance, such as an accepted solution with a written explanation. Compare results delivered by the deadline, unknown outcomes, unwanted interruptions and manual schedule repairs. Keep the simpler reminder if adaptive planning only increases timer minutes or adds more corrections. Treat this as a personal signal. Use the existing log and optional comparison workflow without enrolling anyone automatically.

## Existing experiment · Does Focusdesk help me finish?

The first release records current work status. That status can change tomorrow. For a fair comparison, capture what the student achieved by a deadline he set before starting. Keep the experiment optional and out of the active work screen.

### Compare study days

1. In **Insights**, plan two comparable days. Enter a small result for each, the dates, a common start time and the number of minutes available. Assign the routines randomly after both commitments are entered. One day follows the student's usual routine. The other adds a Focusdesk reminder for the chosen work. No additional restrictions start automatically. Existing recurring rules apply on both days.
2. Reuse the work log. Show each commitment in Today on its day. Keep the original time and result even if the student snoozes, uses several timers or finishes on paper.
3. After the deadline, the student can report on-time completion, late completion, partial progress, a blocker or a non-start. Let them record approximate delay and unwanted interruptions. Leave unanswered fields unknown. An optional checkbox also fills an empty work log. Correct reports explicitly without rewriting them when the work log changes.
4. Compare only pairs where both deadlines have passed. Include unanswered reports in the totals and flag them. Show the number of real observations behind delays and interruptions. Keep information local and cover the records with export and deletion.

**Acceptance checks** include a timer-free day, skipped reminders, snoozing across restart, completion after a deadline, unavailable reports, duplicate dates, export and deletion. No existing user is enrolled automatically.

### Personal trial

- [ ] Run the optional personal experiment outside the release criteria.

- **Test with five pairs.** Use work with similar scope, such as two paper summaries or two sets of problems. Compare results delivered on time. Inspect unknowns, non-starts, typical delay and interruptions before interpreting any difference. Record unusual deadlines or differences in task difficulty separately. Ten days give a personal signal with considerable uncertainty.
- **Respond to the bottleneck.** If work still starts late, try a short, optional study-partner check-in. If work starts promptly but stalls, inspect blockers and reduce the first step. If reminders interrupt work, reduce them. Try one change at a time.
- **Keyboard control.** Start with planning, capture, resuming and outcome entry. Then cover rule editing, schedules, review and emergency release. Verify the full workflow with the mouse disconnected.

A comparison of two routines cannot isolate the effects of every feature. No productivity claim should follow from timer minutes, blocked windows or simulated test records.
