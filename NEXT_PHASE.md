# Focusdesk · Next phase

**Goal** — Open Focusdesk, identify the next useful action in two seconds and start it in one deliberate action. After an interruption, come back to the same work without reconstructing context.

This is a plan for the release after `904b242`. The [daily guide](docs/daily-use.md) describes the shipped app. Start with the first unchecked item. Record observed problems and skip changes where the existing behavior already passes.

| Order | Work | Ready to move on when |
| --- | --- | --- |
| P0 | Reliability on COSMIC | Sleep, lock, restart and browser reconnect preserve work and release protection correctly. |
| P1 | Morning, interruption and evening flows | One task survives the entire day, including a restart, with no duplicate reminders. |
| P1 | Compact layouts and dark appearance | Core actions work at laptop and split-screen sizes with keyboard or mouse. |
| P2 | Semester planning | Next Up, Study Plan and Radar agree about deadlines, workload and attendance. |
| P2 | Maintainability | Measured refresh costs fall without changing user-visible behavior. |

## 1 · P0 — Trust the timer through interruptions

- [ ] **Establish a device baseline.** Record the build ID, COSMIC version, display scale, browser family and installation type. Use a disposable task, a short timer and a separate test profile. Run the matrix below before changing lifecycle code. Record pass, fail or untested and the exact transition that failed. Keep task text, URLs and personal activity out of diagnostics.
- [ ] **Reconcile once on wake.** Trace `desk.py` through `_recover`, `step`, `_recover_expired_focus`, `schedule` and `_break_handoff`. Reconcile the guard and session before selecting a prompt. Use work ID and session start to reject callbacks from a previous attempt. Never infer Done from elapsed time.
- [ ] **Resolve competing prompts.** Keep protection failures visible. For routine prompts, prioritize an imminent class over a fresh work reminder, then a break handoff, then an optional nudge. Keep displaced work in Today’s log. Respect explicit automatic schedules and their class-pause setting. Never replay an overdue automatic start.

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

- [ ] **Morning.** Reuse the Ready form and Next Up. Preserve typed text and an explicit selection first. Otherwise show an interrupted task with its saved next step, then a due commitment, then the highest-ranked ready item. Show a future reminder as upcoming until it is due. Reuse `worklog.next_up(ready_only=True)` for suggestions. Keep the generic shortcut free to choose the current priority.
- [ ] **Starting.** Make the task, first step, protection profile and actual duration legible before activation. Keep **Just 10 min**, timetable fits and shortened Study Plan starts temporary. Check the next ordinary start and the saved CLI default after each. Preserve opt-in workspace opening for manual starts only.
- [ ] **Finding work.** In `ui.py`, review `palette_items` and `_palette_match_score`. Put exact names and course codes ahead of partial matches. Use recent explicit selections to break ties. Distinguish identical titles with course, due date or next step. Keep query and highlighted ID stable across refreshes. Escape returns to the original field.
- [ ] **Getting unstuck.** Keep **Stuck? → Make it smaller** editable. Cancel leaves the previous step intact. **Waiting on…** removes work from suggestions until unblocked. Preserve text, cursor and selection through tab switches, minute ticks and cancelled dialogs. If a timer changes while a dialog is open, never apply it to another attempt.
- [ ] **Evening.** Use **Today’s log → Tomorrow** to set one next action and an editable time. Keep automatic start off by default. Show an existing reminder before replacement. No mandatory wrap-up dialog.

**Walkthrough** — Create two tasks named “Submit lab” in different courses. Start one, add a checklist step, record Progress, block it, switch tabs and restart. Unblock and continue, then schedule tomorrow. Reopen before and after the scheduled time. Expect one work ID, separate attempts, the original goal and workspace, intact saved notes, one pending reminder before it fires and no edits to the other task.

## 3 · P1 — Make the interface easier to scan

- [ ] **Responsive layout.** Capture Ready, Active, Break, Tasks and Timetable at 1366×768, 1024×768 and a 680×720 split-screen target. Check 100% and 150% scaling. At narrow widths collapse secondary navigation first, wrap controls before truncating titles and keep the timer, primary action and emergency release reachable. Allow horizontal scrolling inside a wide timetable only. Keep the list view available.
- [ ] **Dark appearance.** Follow the GTK theme preference. Define shared colors for surfaces, text, selection, warnings and focus rings in `ui.py:APP_CSS`. Check Cairo drawings, course tiles, overlays, popovers and the blocked page. Pair every important color with text or a symbol. Target 4.5:1 contrast for normal text.
- [ ] **Protection clarity.** Distinguish browser offline, missing window access, guard failure and paused activity tracking. Show one specific next action in the existing footer or Setup page. A paused tracker must never imply that protection is off.
- [ ] **Keyboard pass.** Test Tab, Shift+Tab, Enter, Space and Escape across Timer, Stuck?, task menus and dialogs. Check long titles, empty lists and enlarged text. Preserve focus and scroll after a mark or refresh. Keep shortcuts and accessible names discoverable.

**Acceptance** — Complete capture → start → smaller step → break → save → continue without a mouse. Repeat with a long course name in both themes. Check GTK3 CSS parsing with `test_css_loads_cleanly` and verify the controls in `tests/test_ui_smoke.py`.

## 4 · P2 — Make semester decisions consistent

- [ ] **Compare effort with time left.** Use the earlier of the personal and linked assessment deadlines. Deduct recorded timer and manual work once. Compare remaining effort with usable time before the deadline after class travel, meals, appointments, breaks and daily limits. Show unknown estimates as estimates. Use a shortfall to break ties within the same urgency group before considering wider ranking changes.
- [ ] **Explain the shortage.** In the existing Study Plan row, show a concrete reason such as “90 min remaining · 40 min free before Fri 16:00 · 50 min short”. Keep direct task and assessment editors. Recompute Next Up, Study Plan and Radar after a save, completion or cancellation. Never change a deadline or book time automatically.
- [ ] **Attendance.** Use the same 14-day lookback everywhere. Distinguish unknown attendance from absence. Show how many classes can be missed or must be attended to meet the target. Open the relevant occurrence from Attendance Watch. Preserve notes and undo.

**Fixtures** — Check a cancelled lecture, back-to-back classes ending at 12:30, a 14:00–17:00 lab, an assessment with linked prep, overlapping commitments, a changed deadline and a course with no marked classes. Verify duplicate titles by ID. At 09:00 before a 09:30 class, a 25-minute suggestion still fits to 15 minutes. At 12:25 and 17:05 keep meal time free. Manual timers remain available.

## 5 · P2 — Reduce refresh work and keep changes reviewable

- [ ] Measure SQLite statement count, refresh time and widget rebuilds for idle ticks, minute changes, tab switches and edits. Use the same sample semester before and after. A steady countdown should update the clock without rebuilding task lists.
- [ ] Start with the most expensive measured path. Invalidate only affected pages, retain midnight rollover and refresh visible time-sensitive content after wake. Keep draft state separate from rendered widgets.
- [ ] Extract one cohesive part of `ui.py` at a time, beginning with the launcher or Ready controls. Keep lifecycle decisions in `desk.py` and ranking in `worklog.py`. Update installer and build identity lists for new desktop modules. Separate behavior changes from file moves.

## Delivery checklist

- [ ] Ship in the order above, in focused commits. Review diffs and update the daily guide wherever a control moves. Preserve the existing data and workflows. Use `PRAGMA table_info` for any required idempotent SQLite column migration.
- [ ] Keep GTK3 CSS valid, Wayland overlays `ON_DEMAND`, and Chrome MV3 and Firefox MV2 compatible. Guard session storage with `api.storage && api.storage.session`. Preserve guard rollback, panel countdown, auto-hide and optional Closed Work browser minimization.
- [ ] Run `python3 -m unittest discover -s tests -v` once after integration. Fix regressions and rerun affected checks. Record the tested commit, results, skipped checks and remaining device checks separately.
- [ ] Keep calendar management with Muse. No post-class review popups, new dashboards, gamification or background telemetry. Keep the existing experiment below optional and outside the release criteria.

## Existing experiment · Does Focusdesk help me finish?

The first release records current work status. That status can change tomorrow. For a fair comparison, capture what the student achieved by a deadline he set before starting. Keep the experiment optional and out of the active work screen.

### Compare study days

1. In **Insights**, plan two comparable days. Enter a small result for each, the dates, a common start time and the number of minutes available. Assign the routines randomly after both commitments are entered. One day follows the student's usual routine. The other adds a Focusdesk reminder for the chosen work. No additional restrictions start automatically. Existing recurring rules apply on both days.
2. Reuse the work log. Show each commitment in Today on its day. Keep the original time and result even if the student snoozes, uses several timers or finishes on paper.
3. After the deadline, the student can report on-time completion, late completion, partial progress, a blocker or a non-start. Let them record approximate delay and unwanted interruptions. Leave unanswered fields unknown. An optional checkbox also fills an empty work log. Correct reports explicitly without rewriting them when the work log changes.
4. Compare only pairs where both deadlines have passed. Include unanswered reports in the totals and flag them. Show the number of real observations behind delays and interruptions. Keep information local and cover the records with export and deletion.

**Acceptance checks** include a timer-free day, skipped reminders, snoozing across restart, completion after a deadline, unavailable reports, duplicate dates, export and deletion. No existing user is enrolled automatically.

### Personal trial

- **Test with five pairs.** Use work with similar scope, such as two paper summaries or two sets of problems. Compare results delivered on time. Inspect unknowns, non-starts, typical delay and interruptions before interpreting any difference. Record unusual deadlines or differences in task difficulty separately. Ten days give a personal signal with considerable uncertainty.
- **Respond to the bottleneck.** If work still starts late, try a short, optional study-partner check-in. If work starts promptly but stalls, inspect blockers and reduce the first step. If reminders interrupt work, reduce them. Try one change at a time.
- **Keyboard control.** Start with planning, capture, resuming and outcome entry. Then cover rule editing, schedules, review and emergency release. Verify the full workflow with the mouse disconnected.

A comparison of two routines cannot isolate the effects of every feature. No productivity claim should follow from timer minutes, blocked windows or simulated test records.
