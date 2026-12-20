# Focusdesk · Next phase

**Goal** — Open Focusdesk, identify the next useful action in two seconds and start it in one deliberate action. After an interruption, come back to the same work without reconstructing context.

## Active plan · Make today easy to trust

**Virtual implementation complete (`A`–`H`) · baseline `f58f8a8`, v1.14.1 · native checks and experiment remain open.** This is not a phase release claim. All active tickets A–H have passed virtual verification; native COSMIC desktop checks, 150% native scaling, live OS appearance switches, sleep/wake, midnight rollover, anonymized screenshots and the optional experiment remain unchecked. Start here before the historical checklist below. Use the existing GTK3 desktop, database and planner permissions. The examples use sample data. No personal calendar or key is needed.

The morning flow is **open Focus → see the next real commitment and its duration → start or move it**. During work, capture a checkpoint without losing the timer. After an interruption, resume the same task. At night, compare actual work with the plan and leave one next action. Spend the most screen space and implementation time on these paths. Frequency is a product assumption based on the reported friction, with no tracking added.

### Implementation queue

Work down the table in separate, reviewable changes. Each link gives the entry points, behavior and exit checks. Implement one ticket at a time. Preserve earlier decisions when a later ticket changes styling. Only check a ticket after recording the commit and the checks actually performed.

| Order | Ticket | Priority | Depends on | User-visible result |
| --- | --- | --- | --- | --- |
| 1 | [A · Protect deletion](#a-protect-deletion) | P0 | None | Review is safe to explore. Reset requires deliberate confirmation. |
| 2 | [B · Separate bookings and suggestions](#b-separate-bookings-and-suggestions) | P0 | None | The screenshot case shows one real booking in Day. Optional ideas stay separate. |
| 3 | [C · Share today's times](#c-share-todays-times) | P0 | B | Day, Tasks and Focus read the same local appointments. |
| 4 | [D · Tasks by time](#d-tasks-by-time) | P0 | C | Today's work is visible in chronological order, even on a crowded semester list. |
| 5 | [G · Appearance](#g-appearance) | P1 | A for Settings placement | Choose System, Light or Dark once. Shipped independently ahead of E–F. |
| 6 | [E · Focus dashboard](#e-focus-dashboard) | P1 | C, D | See what to do now, what comes next and how to continue. |
| 7 | [F · Day and quick actions](#f-day-and-quick-actions) | P1 | C, D, E | Move, skip, find and resume work without recreating a task. |
| 8 | [H · Secondary pages and handoff](#h-secondary-pages-and-handoff) | P2 | A–G | Consistent language, accessibility and checks before release. |

**Implementation order** — Actual implementation sequence was **A, B, C, D, G, E, F, H**. Keep separate commits for pure data logic and GTK rendering when a ticket touches both. Native desktop checks and the optional experiment remain open before any phase release.

### Findings and reproducible case

| Finding | Evidence in this checkout | Consequence |
| --- | --- | --- |
| F1 · A forecast looks booked | `ui.py` places an expandable Study plan under Next Up. `planning_ui._block_row` draws a title, exact interval and step for each computed block. `render_plan` calls the group “Today”. | A person cannot tell whether Muse created appointments. Extra rows can have start actions but rendering them does not schedule work. |
| F2 · The forecast changes at the due minute | `worklog.next_up` sets `not_before` for a future planned/snoozed reminder. At equality it stops qualifying. `planning._pending_appointments_by_day` still excludes its interval. `allocate_item` can then allocate the same effort after it in default-sized pieces. | A due reminder may be followed by a wall of suggestions for exactly that task. Even a future reserved forecast can be shorter than the booking because it is clipped to remaining effort. |
| F3 · Time is hard to find | `academics.list_tasks` sorts by effective deadline and update time, and excludes some generated occurrences. `TasksPage.refresh` slices to 40 before grouping. `_task_row` puts a reminder start in metadata and uses `selected_minutes` for manual Start. | A 90-minute appointment without a deadline can appear under Backlog with “Start · 10 min”, or beyond the first page. The button really requests a manual timer. |
| F4 · A destructive action is understated | `ui.py` puts Delete history beside Export JSON in Review. One warning leads to `worklog.erase`. | It permanently clears open work, plans and connections too. No typed confirmation or item counts. |
| F5 · Totals have different meanings | `DayPage.refresh` sums logged timer slices and focus events. `planner._day` also adds eligible manual work to logged time. When a reminder is consumed it can leave the pending list. | Today's logged total can disagree with the API. A remaining schedule is a poor substitute for an original daily plan. |
| F6 · Theme control is missing | `ui.install_style` already detects GTK appearance and provides two palettes. | An OS change can switch the app, but there is no saved user override. |

**Reproduction on an isolated database.** An API report supplied for task 26 showed one 09:40–11:10 reminder. A synthetic case reproduced all five screenshot times with a single appointment. These inputs demonstrate a possible path. The actual estimate, deadline, reminder state, settings and origin of the 12:10 title on the laptop remain unknown.

1. Follow `tests/test_planning.py` setup with `core.setup` in a temporary directory. Use local Monday 2024-04-01, no configured slots, no routine override, no classes. Let `t` be 09:40, `ts = int(t.timestamp())`.
2. Create `Paper` with `worklog.create(db, 'Paper', 'research', estimate_minutes=40, due_at=ts+150*60, now=ts-3600)`. Book that ID with `worklog.book(db, wid, ts, False, minutes=90)`. Create a second open research task `Other` at `ts-3000` with no estimate or booking.
3. Compare `planning.build_plan(db, now=now, minutes=10, break_minutes=5, daily_minutes=cap)` at 09:39, 09:40 and 09:41 with caps 120 and 480. Compare `agenda.day_events(db, t.date(), dict(schedule=[], minutes=10), now=now)` filtered to focus. Measure `db.total_changes` around reads only.
4. Observed at 09:39, the forecast gives Paper 40 minutes at 09:40. At 09:40 and 09:41 it gives Paper 10 minutes at **11:10, 11:25, 11:40, 11:55** and Other 10 minutes at **12:10**. Both caps produce that pattern. Day has one 90-minute focus event. The reads made zero writes.

The daily target limits allocation. A large target is unnecessary to trigger this. The planner uses the configured block and break lengths, which can differ from the temporary timer selection. Do not lower the target, hide all ten-minute work, create a quiet-time reservation, purge tasks or change Muse permissions to address this case.

**Open question for later** — The due-time transition can affect shortfall estimates as well as displayed blocks. B fixes the visible repetition. Before altering ranking or budget math, compare future, due, held and missed reminders against known deadlines. Treat upcoming capacity, elapsed work and an unstarted past reminder separately. If a shortfall changes incorrectly, add a focused regression case and isolate the calculation fix from the layout work.

### A Protect deletion

- [x] **A1 · Relocate the action and explain the scope.** In `ui.py` remove the erase button from `_build_insights_tab`. Keep **Export JSON** accessible. At the bottom of **Settings → Setup & version** add a collapsed **Data & privacy** section with Export and a separated **Reset local work data…** button. Keep the controls stable across `_refresh_setup` and connection status refreshes. Exclude reset from Ctrl+K, shortcuts, planner commands and routine menus.
- [x] **A2 · Give the owner an accurate preview.** Use a read-only count helper near `worklog.erase`. Show open tasks, all task records including Trash, sessions, goals, assessments, Day blocks and paired clients. Show zeroes. Do not display keys. Group the remaining scope below the counts. Use the current erase function as the authoritative list and add a scope test if it changes.

| In the dialog | What to say |
| --- | --- |
| Permanently erased | Tasks, Trash, steps, saved thoughts, pins/order, drafts, work results, timer and pause history, activity, events, study comparisons, goals, reminders, Day blocks and skips, routine proposal records, attendance, class exceptions and assessments. |
| Reset or disconnected | Topic status and notes, course-to-goal links, planner pairings and receipts. Connected planners will need new credentials. |
| Retained | Courses and regular class timetable, settings including daily routine configuration and dated overrides, protection rules and configured schedules. Previously exported files remain on disk. |

- [x] **A3 · Confirm deliberately.** Dialog title **Permanently reset local work data?** Give **Cancel** initial focus and the default response. Include “This cannot be undone.” Offer **Export JSON…** first, with an explicit note that export is partial and has no automatic restore. `core.export_history` caps sessions at 10,000 and activity rows at 50,000. Never silently save a copy. Cancelled or failed export cannot continue into deletion. Clear any prior confirmation on return.
- [x] **A4 · Prevent accidental confirmation.** Require exact text `RESET` in an initially empty field and an explicit activation of **Reset permanently**. Allow keyboard focus and Space on the enabled button. Enter in the field, Escape, closing, opening another dialog or repeatedly clicking the original button cannot confirm. Recheck the text, current scope and idle state at activation. Block during a start, focus, pause, break or queued handoff. Snapshot the database change counter and counts when opening. If a planner or timer changed the data during review, refresh the preview and clear the entry even when counts match. Avoid a database lock while the dialog is open.
- [x] **A5 · Handle success and failure.** Reuse `_confirm_erase` and the single `worklog.erase` path. Disable repeat submission. Keep drafts and Undo after cancellation or transaction rollback. After committed deletion clear pending draft writes, undo/retry, selection, recovered work and cached rows, then refresh once. Check for stale callbacks repopulating deleted work. Distinguish failure of the post-commit `VACUUM` from a rollback. Report committed deletion even if compaction fails. Keep single-task Trash, Restore and Delete forever distinct. No change to existing grants or erasure scope.

**Exit check** — Use a disposable database only. In `tests/test_ui_smoke.py` cover wrong text, an accidental Enter, double activation, external edit and a timer starting mid-dialog. In `tests/test_worklog.py` and `tests/test_planner.py` check preserved settings/timetable and revoked credentials after one successful reset. Opening Review, navigating away and all cancellation paths leave records untouched.

**Status · Implemented (virtual checks passed; native checks and experiment remain unchecked)**
- Data commit: `905ec87` (`worklog.py`, `tests/test_worklog.py`, `tests/test_planner.py`)
- GTK commit: `0a2e9c1` (`ui.py`, `tests/test_ui_smoke.py`)
- Verified: `git diff --check`
- Verified (disposable `HOME`/XDG dirs, private `dbus-run-session`, `PATH=/tmp/tmp.72fOLDouWx/usr/bin:$PATH`, `xvfb-run -a GDK_BACKEND=x11`, 6 passed):
  `PYTHONPATH=.:tests /usr/bin/python3 -m unittest -q test_worklog.WorkLogTests.test_export_and_clear test_worklog.WorkLogTests.test_erase_counts_snapshot_scope_and_atomic_revalidation test_planner.PlannerTests.test_guide_checklist_and_history_erasure test_planner.PlannerTests.test_erase_revokes_credentials_and_preserves_settings_and_timetable test_ui_smoke.UiSmokeTests.test_css_loads_cleanly test_ui_smoke.UiSmokeTests.test_reset_data_relocation_safety_and_stale_callbacks`
- Unverified: native desktop checks and experiment remain unchecked.

### B Separate bookings and suggestions

- [x] **B1 · Fix the visible ambiguity first.** Rename the collapsed expander to **Study suggestions · optional**. At the top of `planning_ui.render_plan` show “Ideas for free time. Nothing here is booked or starts automatically.” Keep it closed on first load. Do not generate the seven-day plan just to populate the dashboard. Keep shortfalls accessible when suggestions are empty.
- [x] **B2 · Keep planning math separate from presentation.** In `planning.py` distinguish the reminder reservation produced by the first branch of `allocate_item` from ordinary gap allocations. Carry that distinction into `build_plan` without breaking `item_shortfall`, existing tuple consumers or `worklog.next_up` tie-breaking. A reservation in a forecast may be clipped. Never use that clipped interval as a saved booking. Keep the raw allocation available for capacity calculations and existing planner tests.
- [x] **B3 · Build a pure presentation helper.** Give it the raw plan, `now` and eligible appointments indexed by work ID and local day. Exclude reservation rows. For a task with a pending reminder on that day, suppress extra time suggestions for that ID on that day, including due, snoozed, offered, missed and held reminders. Link to the existing booking or review action. If the estimate exceeds the booking, show the remaining estimate and booked duration separately. Preserve any deadline warning. Never subtract scheduled minutes from actual effort. A missed or held reminder earns no completion credit.
- [x] **B4 · Group the remaining ideas.** For other work group by local date and `worklog.candidate_key(item)`, never title. Show one row per group with the first useful next step and optional **View suggested times (N)**. Expanded entries say **Suggested** beside each range. Keep individual ranges distinct across breaks. Show at most three groups at first, then **Show more**. Never hide distinct real appointments or intentional short reminders. Preserve shortfalls, edit links, tomorrow's collapsed groups and an explicit empty state.
- [x] **B5 · Make actions match their promises.** `DashboardWindow._start_block` currently resolves by candidate and day and can pick the first block for a repeated candidate. Offer just one **Start now · N min** per eligible group after checking the current free gap and existing fit rules. Expanded alternatives are informational. Recompute the visible group, deadline and permitted duration at click time. If the work, time or offered duration changed, refresh and require a fresh choice. Do not start a different interval silently. Keep future reminders out of suggested starts. Use the existing task editor for explicit scheduling.

**Exit check** — Add the reproduction to `tests/test_planning.py` and the display expectations to `tests/test_planning_ui.py`. At all three times the actual schedule shows Paper once at 09:40–11:10. The four extra Paper rows disappear. Other can appear only inside optional suggestions. Verify two tasks sharing a name, a legitimate ten-minute appointment, a long estimate, an elapsed reminder, a deadline shortage and an empty day. Confirm no new appointments, tasks, guard requests or timer starts on expand, refresh or midnight rollover. Document any remaining forecast limitation separately from the schedule.

**Status · Implemented (virtual checks passed; native checks and experiment remain unchecked)**
- Data commit: `d1b8bd1` (`planning.py`, `tests/test_planning.py`)
- GTK commit: `e840bee` (`planning_ui.py`, `ui.py`, `tests/test_planning_ui.py`, `tests/test_ui_smoke.py`)
- Verified: `git diff --check`
- Verified (disposable `HOME`/XDG dirs, private `dbus-run-session`, `PATH=/tmp/tmp.72fOLDouWx/usr/bin:$PATH`, `xvfb-run -a GDK_BACKEND=x11`, 34 passed):
  `PYTHONPATH=.:tests /usr/bin/python3 -m unittest -q test_planning test_planning_ui test_ui_smoke.UiSmokeTests.test_css_loads_cleanly test_ui_smoke.UiSmokeTests.test_class_banner_timetable_live_and_edit_course`
- Remaining forecast limitation (separate from bookings): raw `planning.build_plan` / `allocate_item` still allocates default-sized gap blocks for a task after its reserved interval once `now` reaches the due minute (F2). `planning.present_plan` suppresses those extra rows whenever the task has a pending reminder on that day, leaving raw capacity and shortfall calculations unchanged.
- Unverified: native desktop checks and experiment remain unchecked.

### C Share today's times

- [x] **C1 · One read path.** Add a small GTK-free helper in `agenda.py` that projects existing `day_events(db, day, cfg, now, state)` into today's display rows. Pass one local `now` through the refresh. Accept already-fetched events so Day need not query twice. Use `agenda.open_times` for real available intervals. Leave `planner._day` response fields, permission checks and the scheduler unchanged. No HTTP call from the desktop to itself.
- [x] **C2 · Stable identity.** Return a row with a stable identity, kind, title, start, end, full end (`until`), continued flag, conflict, optional work ID, decision, automatic flag and the original event for actions. Use `agenda.event_key(event)` for appointments and slot previews. Preserve identity when a preview becomes an appointment. Keep work ID separately for opening details. Group deadlines by work ID. Actual attempts need their own session identity if made interactive. Never merge by title, nearest time or goal alone.
- [x] **C3 · Explicit meanings.** Use the following mapping everywhere. Use local 24-hour time, end exclusive, and an explicit day outside today. Keep start and end visible even with a long title. For overnight work, show “From yesterday” or “Until 00:30 tomorrow”. Clip daily totals to the displayed date. Never offer a second Start on a continuation.

| Data | Visible copy | Schedule and action rule |
| --- | --- | --- |
| `kind=focus` with appointment | **Reminder** or **Auto-start** · 09:40–11:10 · 90 min | Use the booked minutes and key. Snoozed uses the revised due time. Use the current event duration fallback for legacy rows. |
| `kind=focus` with slot only | **Routine** · time · Reminder or Auto-start | A configured occurrence exists without a work ID. Show it in Day and the Today schedule. Viewing it must never create a task. |
| Held or missed appointment | **Needs review** · original time | Show one clear action to review, move or skip. Keep history and the scheduler's status. Avoid implying a running timer. |
| `live` and `logged` | **Focusing**, **Paused**, **On break** or **Logged** | Only live state means a running session or break. Elapsed log slices do not reserve future time. |
| Class, fixed time, meal, sleep, break | **Class**, **Busy**, actual meal name, **Sleep** or **Break** | Use Day's limits including travel. Show “Leave by” separately from the class start. Keep these out of the task count. |
| Effective task deadline | **Due 16:00** | A deadline consumes no calendar time. It can coexist with a reminder on the same task. |
| Study plan or Next Up | **Suggested** | Exclude from schedule, task counts, free-time subtraction, notifications, protection and API busy intervals. |

- [x] **C4 · Honest totals.** Distinguish **Logged today** (elapsed active seconds plus eligible manual minutes once, matching `planner._day`), **Remaining bookings** (union of future portions of scheduled focus intervals, ignoring held/missed and elapsed portions), **Open time** (Day gaps) and **Daily target** (preference). Reuse existing timer clipping and manual exclusions. Preserve conflicts as separate rows. Do not sum overlapping time twice. Show a live timer separately and document how the current attempt contributes. If fixed-time or class conflicts exist, show **Overlaps** even if the sum looks feasible. Do not claim to know the morning's original plan after bookings are consumed.
- [x] **C5 · Invalidate narrowly.** Reuse `ui.TASK_PAGES`, `_dirty_pages`, `tick_update` and existing `DayPage._sync_rows` behavior. Refresh visible data after a local or connected-planner edit, a reminder transition, timer change, wake, minute boundary or midnight. Batch-load linked work details. Do not query per widget, poll REST, re-render offscreen pages or compute the seven-day plan on a one-second tick. Cache only if existing profiling shows a need.
- [x] **C6 · Define one safe start path before wiring the buttons.** Reuse the validation in `agenda_ui.DayPage.act` and the `schedule_action` method in `desk.py`. Extract a helper that receives the event and its intended day explicitly. Re-read the current appointment or slot, current work, time, eligibility and timer state. If the key, minutes, mode or time changed, show the updated row and stop. Guard queued starts and double clicks. Only an explicit request may call the scheduler. For move actions remember that `DayPage._live_event` checks `self.day`. Navigate to the correct day before calling it or factor the validator to accept a date. A hidden Day tab may still point to next week. Keep the existing manual start and reminder recovery paths separate.

**Exit check** — Compare visible time ranges and IDs to `planner._day` and Day on the same fixture, allowing for class travel in API busy starts and the API's distinct logged total. Cover a preview becoming a reminder, simultaneous bookings, 23:40–00:30, manual work, a pause, a cancelled repeat and a moved reminder. A preview must retain one row and no generated task merely from viewing. If a decision differs between current API busy semantics and the new “remaining” label, preserve the API and explain the label.

**Status · Implemented (virtual checks passed; native checks and experiment remain unchecked)**
- Data commit: `ea0d7e0` (`agenda.py`, `tests/test_agenda.py`)
- GTK commit: `80d5cc5` (`agenda_ui.py`, `desk.py`, `tests/test_agenda_ui.py`)
- Verified: `git diff --check`
- Verified (disposable `HOME`/XDG dirs, private `dbus-run-session`, `PATH=/tmp/tmp.72fOLDouWx/usr/bin:$PATH`, `xvfb-run -a GDK_BACKEND=x11`, 24 passed):
  `PYTHONPATH=.:tests /usr/bin/python3 -m unittest -q test_agenda test_agenda_ui test_refresh.RefreshTests.test_day_clean_switch_skips_rebuild_and_refreshes_when_stale test_refresh.RefreshTests.test_steady_active_countdown_zero_sql_keeps_protection_and_client_status test_daily_workflows.DailyWorkflows.test_phase3_day_plan_uses_class_buffers_and_skip_dates test_daily_workflows.DailyWorkflows.test_phase3_day_reminder_and_quiet_block test_daily_workflows.DailyWorkflows.test_phase3_move_one_day_without_moving_series test_daily_workflows.DailyWorkflows.test_phase4_overnight_and_alternate_time test_daily_workflows.DailyWorkflows.test_phase4_goal_link_replaces_prompt_and_counts_minutes test_daily_workflows.DailyWorkflows.test_paused_live_focus_reserves_remaining_and_day_page test_planner_api test_ui_smoke.UiSmokeTests.test_css_loads_cleanly`
- Unverified: native desktop checks and experiment remain unchecked.

### D Tasks by time

- [x] **D1 · Make Today the initial Tasks view.** Keep page 8. Add **Today** before **Open**. Put **Done** and **All** alongside when they fit. Group **Archived** and **Trash** under a labeled **More views** menu. Keep the active filter named on small screens. Preserve an explicit view until the window closes. A link that asks to reveal a specific task may switch views, with a route back to the previous query. Outside Today, keep Open as the complete backlog path.

Proposed first screen at 09:40 with a due reminder and an idle timer

```text
Tasks                                          [+ New task]
[Today]  Open  Done  All  [More views ▾]
[Search tasks, courses or next steps…]       [All courses ▾]

Scheduled today · 2                               [Open Day]
09:40–11:10   Define the research deliverable   [Start 90 min] [⋯]
90 min        Reminder · Research · Due 28 Dec
              Next · Write the success metric
14:00–14:30   Solve one graph problem                [Move…] [⋯]
30 min        Reminder · Algorithms

Due today · no time booked
Due 17:00     Submit the lab report                [Schedule…] [⋯]

[Earlier today ▸]                       [Browse open tasks]
```

- [x] **D2 · Build the whole result before paging.** In `academics_ui.TasksPage.refresh`, fork Today before current pagination. Combine C's focus events with indexed task metadata and effective deadlines from `academics.list_tasks`. Some schedule/goal/study records are filtered by that function. Keep their events via the agenda even when task metadata is missing. Fetch missing linked records in a batch. Do not weaken the global filter or create placeholder work. Add matching of task IDs for direct links.
- [x] **D3 · Assign groups deterministically.** Show active work first, then outstanding held/missed reminders that need attention, then current/upcoming scheduled work by start and stable key. Put earlier actual work and elapsed appointments under **Earlier today** with clear status. Include unfinished tasks due today without today's appointment under **Due today** sorted by effective deadline then ID. Label a booking on another date if present. Add a compact **Overdue (N)** link to the existing deadline-sorted list. If a scheduled task is also due, show both times on its single row. Keep genuinely separate occurrences. Do not turn every attempt into a new task. Waiting items show **Unblock**. Completed, archived and trashed work cannot appear as actionable suggestions.
- [x] **D4 · Filter and page.** Apply search and course filters to all matching rows, then group and sort, then page in batches of 40. Count all distinct matches per section before slicing. Exclude undetermined courses under an explicit course filter. Reset pagination and scroll on a filter change. Preserve scroll, keyboard focus, open menus and query on a refresh. Include local date, status, start/end, changed course and relevant timer mode in the row signature. A slot preview needs a different key space from integer task IDs.
- [x] **D5 · Separate scheduled and manual starts on every Tasks view.** Display duration beside the interval. A scheduled Start must call the validated appointment path with its own key and minutes. Use **Start early · 90 min** with clear reminder consequences for a future appointment. A manual alternative belongs under **More → Quick start · 10 min** with the existing restore-reminder behavior. Unscheduled items can expose Quick start directly. Retain temporary minute choices, work profile and actual saved estimate. Do not silently convert a 90-minute booking to a ten-minute timer.
- [x] **D6 · Simplify rows.** Reserve a visually aligned time column. Put title first in the content column, one state line and at most one next action. Show whole-task effort, findings, steps, resources and secondary actions in details. Use “Logged 35 min of 2 h estimated” for lifetime effort. Zero estimate means unknown. Keep **Done** reachable and reversible. Use **Schedule…** or **Move…** only when supported for that record. Keep unsupported series edits in Day. Blank state **Nothing scheduled or due today** offers **Browse open tasks** and **New task**. Filtered empty state offers **Clear filters**.

**Exit check** — Seed 80 open tasks with earlier deadlines plus a booked task with no deadline. Today shows the booking on page one without typing. Verify a same-name task in another course, a routine preview, a linked assessment with two deadlines, a booking also due today, a search beyond row 40 and a move to tomorrow. Start the 90-minute booking while the manual selector is 10. Check work ID, duration, profile and one reminder transition. Afterward, the ordinary manual selection is still 10.

**Status · Implemented (virtual checks passed; native checks and experiment remain unchecked)**
- Data commit: `3993dc4` (`agenda.py`, `tests/test_tasks_today.py`)
- GTK commit: `9fdbd40` (`academics_ui.py`, `ui.py`, `tests/test_tasks_today_ui.py`, `tests/test_daily_workflows.py`)
- Verified: `git diff --check`
- Verified (disposable `HOME`/XDG dirs, private `dbus-run-session`, `PATH=/tmp/tmp.72fOLDouWx/usr/bin:$PATH`, `xvfb-run -a GDK_BACKEND=x11`, 31 passed):
  `PYTHONPATH=.:tests /usr/bin/python3 -m unittest -q test_tasks_today test_tasks_today_ui test_agenda test_agenda_ui test_task_capture test_daily_workflows.DailyWorkflows.test_tasks_keep_control_focus_and_refresh_duration test_daily_workflows.DailyWorkflows.test_phase3_switch_and_list_edit test_daily_workflows.DailyWorkflows.test_phase4_routine_editor_and_task_batches test_daily_workflows.DailyWorkflows.test_restore_early_reminder_keeps_timer_and_respects_rebooking test_daily_workflows.DailyWorkflows.test_research_checkpoint_and_effort test_daily_workflows.DailyWorkflows.test_waiting_from_tasks_preserves_step_and_leaves_other_timer_running test_refresh.RefreshTests.test_ready_mode_controls_dirty_tasks_only_on_change test_refresh.RefreshTests.test_steady_active_countdown_zero_sql_keeps_protection_and_client_status test_ui_smoke.UiSmokeTests.test_reset_data_relocation_safety_and_stale_callbacks test_ui_smoke.UiSmokeTests.test_css_loads_cleanly`
- **A–D compact review (baseline `1c79505` vs `9fdbd40`):**
  - Isolated inline reproduction with caps **120** and **480** produced identical results and **zero writes** (`db.total_changes` unchanged).
  - Verified (`-q`, 4 passed): `PYTHONPATH=.:tests /usr/bin/python3 -m unittest -q test_tasks_today test_ui_smoke.UiSmokeTests.test_css_loads_cleanly`

| Time | `1c79505` `planning_ui` rows & actions | `HEAD` `planning.present_plan` + `planning_ui` rows & actions | `HEAD` `agenda.today_tasks_view` |
| --- | --- | --- | --- |
| `09:39` | `Paper`, `Other`; **0** buttons | `Paper 09:40–11:10 · 1h 30m · Booked` (`BTN:Open booking`); `Other 11:10–11:20 · 10m · Suggested` (no start button) | `scheduled=[Paper 09:40–11:10, 90m, event:<key>]`, `earlier=[]`, `due_today=[]` |
| `09:40` | **4× `Paper`**, `Other`; **0** buttons | `Paper 09:40–11:10 · 1h 30m · Booked` (`BTN:Open booking`); `Other 12:10–12:20 · 10m · Suggested` (no start button) | `scheduled=[Paper 09:40–11:10, 90m, event:<key>]`, `earlier=[]`, `due_today=[]` |
| `09:41` | **4× `Paper`**, `Other`; **0** buttons | `Paper 09:40–11:10 · 1h 30m · Booked` (`BTN:Open booking`); `Other 12:10–12:20 · 10m · Suggested` (no start button) | `scheduled=[Paper 09:40–11:10, 90m, event:<key>]`, `earlier=[]`, `due_today=[]` |
| `11:11` | **4× `Paper`**, `Other`; **5** buttons (`BTN:Start`, 4× `BTN:Start early`) | `Paper 09:40–11:10 · 1h 30m · Booked` (`BTN:Open booking`); `Other 12:11–12:21 · 10m · Suggested` (`BTN:Start now · 10 min`) | `scheduled=[]`, `earlier=[Paper 09:40–11:10, 90m, event:<key>]`, `due_today=[Paper, task:1]` |

| Time | Key | Window | Entry | Section | Action |
| --- | --- | --- | --- | --- | --- |
| 09:39 | `f5e199c058fa47e7846620fc9c05ca79` | 09:40–11:10 | Paper · Reminder (due 12:10) | Scheduled | `Start early · 90 min` |
| 09:39 | `b1083e48014d41fdb54fb87d9404aeb7` | 13:00–13:45 | NoDeadline · Reminder | Scheduled | `Start early · 45 min` |
| 09:39 | `2024-04-01/e99451e91f` | 14:00–14:30 | AutoSlot · Routine | Scheduled | `Start early · 30 min` |
| 09:39 | `00190ec95ed04e249f8be6fdee16c0b4` | 16:00–16:30 | MovedByPlanner · Reminder | Scheduled | `Start early · 30 min` |
| 09:40, 09:41 | `f5e199c058fa47e7846620fc9c05ca79` | 09:40–11:10 | Paper · Reminder (due 12:10) | Scheduled | `Start 90 min` |
| 11:11 | `f5e199c058fa47e7846620fc9c05ca79` | 09:40–11:10 | Paper · Reminder (due 12:10) | Earlier | No Start button |

- Unverified: native desktop checks and experiment remain unchecked.

### E Focus dashboard

- [x] **E1 · Refactor in place.** Keep the Focus tab, page 0, existing header, emergency release, launcher and draft widgets. In `_build_focus_tab` and `_refresh_today_card`, use this order while idle. Replace duplicate upcoming lines below Next Up with the small schedule. Keep the Ready form available for capture and custom starts. Reuse widgets between layouts to protect unsaved text.

```text
Focus   Day   Tasks   Classes   Goals   Review   Settings      [Find]
Today · Mon 1 Apr                09:40       Logged 35 min / Target 2 h

REMINDER NOW                                  09:40–11:10 · 90 min
Define the research deliverable
Next · Write the success metric
Research                             [Start 90 min] [Move…] [More]

Later today                                              [Full day]
12:30–13:15   Lunch
14:00–14:30   Solve one graph problem · Reminder
                                            [All today's tasks]

[+ New task]  [Custom timer]  [Log work]
[Next Up ▸]   [Study suggestions ▸]   [Today’s log ▸]
```

- [x] **E2 · Select the primary action.** Live, paused and break screens have precedence. While idle preserve typed input and explicit selection. If another reminder arrives, show a clearly named alert without replacing input. Otherwise prioritize a due commitment, then recovery/resume, then the first eligible Next Up item for a free gap. Keep a future booking labeled **Next at 09:40** until it is due. Surface multiple simultaneous reminders with **View all**. In protected time name the current commitment and its end. Never start an unrequested timer. Preserve manual overrides, automatic schedule settings and existing alarm priorities.
- [x] **E3 · Limit visible content.** Use a single emphasized Start action with duration and profile, a next step, and the latest checkpoint when available. Show the next two real commitments of any kind plus **Full day** and **All today's tasks**. Exclude the featured event by key. Summarize more items as **N more**. If open, show “Open until 12:30” only from a verified gap. Empty day offers capture and the task list. Do not invent a default research title for a schedule. Retain an editable custom timer and existing presets one action away. Keep Next Up ranking, drag and keyboard ordering, Waiting on, Steps, Save a thought, attendance and shortfall warnings accessible without expanding the seven-day plan.
- [x] **E4 · During focus.** Put task, countdown, next step and protection state first. Primary controls **Pause / Resume**, **Finish** and **Checkpoint** remain visible. Keep Switch, Stuck, add time and thought capture reachable. Paused explains the frozen clock. A checkpoint can save a finding or next action independently. Show inline save feedback and preserve the current attempt. Leave the timer visible above any optional details. On break show remaining break time, **Continue**, **End break** and optional result/next-step fields. Never require a form or infer Done from expiry. Keep panel, overlay, keyboard and emergency paths working.
- [x] **E5 · Closing the day.** Put **Log work** and **Tomorrow** in the existing log. Show elapsed time, estimate and latest outcome in separate terms. Tomorrow should name any existing booking before replacement and preserve work ID. Keep the last unfinished action visible on return. No new daily review screen.

**Exit check** — On a fresh open, identify the next commitment and whether it is automatic within two seconds. A due reminder can start in one deliberate action. On a day with no bookings, start available work without visiting Settings. Repeat with a draft, conflicting reminders, an active timer, a pause and a break. Switch tabs during unsaved text entry and while Muse moves the next event. No lost selection, duplicated task, surprising start or overwritten draft.

**Status · Implemented (virtual checks passed; native checks and experiment remain unchecked)**
- Data commit: `4ea1d73` (`agenda.py`, `tests/test_focus_dashboard.py`)
- GTK commit: `c4753c4` (`academics_ui.py`, `ui.py`, `tests/test_daily_workflows.py`, `tests/test_focus_dashboard_ui.py`)
- Verified: `git diff --check`
- Verified (virtual 680×720 minimum window width 456, focus box min 350 natural 509)
- Verified (disposable `HOME`/XDG dirs, private `dbus-run-session`, `PATH=/tmp/tmp.72fOLDouWx/usr/bin:$PATH`, `xvfb-run -a GDK_BACKEND=x11`, 37 passed):
  `PYTHONPATH=.:tests /usr/bin/python3 -m unittest -q test_focus_dashboard test_focus_dashboard_ui test_planning_ui test_tasks_today_ui test_ui_smoke.UiSmokeTests.test_css_loads_cleanly test_ui_smoke.UiSmokeTests.test_class_banner_timetable_live_and_edit_course test_daily_workflows.DailyWorkflows.test_morning_priority_preserves_draft_and_shows_upcoming test_daily_workflows.DailyWorkflows.test_temporary_short_starts_keep_usual_and_cli_default test_daily_workflows.DailyWorkflows.test_next_up_uses_configured_plan_options_and_keeps_manual_order test_daily_workflows.DailyWorkflows.test_tomorrow_shows_existing_reminder_and_defaults_auto_off test_refresh.RefreshTests.test_steady_active_countdown_zero_sql_keeps_protection_and_client_status test_refresh.RefreshTests.test_ready_mode_controls_dirty_tasks_only_on_change`
- Unverified: native desktop checks and experiment remain unchecked.

### F Day and quick actions

- [x] **F1 · A readable Day.** Keep page 9 as the complete timeline. Preserve Today, date picker and arrows, move Daily routine into a labeled overflow only if needed, retain **+ Plan time**. Show one compact Now/Next line and C's time summary. Earlier today stays collapsed unless opened. Use a consistent time column for upcoming commitments. A gap is a quiet line with duration and **+ Plan**, never a task card. Current work gets a text label and a left accent. Show a travel boundary before class and label overlapping commitments. The most important actions must remain visible with a two-line title.
- [x] **F2 · Reuse the actual booking.** For **+ Plan** from a gap offer **Existing task** first, then **New task** and the existing Day block types. Pass the gap as a suggestion to the appropriate editor. If an existing task has a pending booking, show the original time and **Move existing reminder**. Require a save. Never silently fork an item or alter a repeating series. Keep existing single-date, future-repeat, cancellation and Undo rules. If the duration does not fit, show why and suggest another opening via `agenda.move_options` where supported.
- [x] **F3 · Make common actions discoverable.** Current eligible reminder gets **Start N min**. A future movable one gets **Move…**. If it overlaps, include the conflicting name and time as text. Other choices belong in **More** with specific labels like **Skip this occurrence** and **Edit future repeats**. After saving, show the new date and time and a route to it. When an open edit is stale, show “This booking changed. Review the new time.” and leave the newer data intact. Use **Connected planner** only where provenance is supported. A task's source alone cannot prove who last moved it. Keep routine proposals in the existing Day review with before/after and local Approve or Reject.
- [x] **F4 · Launcher.** In `launcher.palette_items` add **Today's tasks** and **Open today in Day** as navigation commands. In `ui._execute_palette_item` explicitly select Today or call `day_page.navigate(0)`. Preserve Ctrl+K, Ctrl+N, existing tab shortcuts and Ctrl+Shift+Enter. For work results put the next actual reminder time before due metadata, plus a course or step for duplicate names. Show what Enter will do. Route a scheduled start through C's validated action and keep manual timer behavior for unbooked work. While paused/active reuse the current switch dialog. A break must save its notes. Preserve waiting and blocked behavior. No destructive commands.
- [x] **F5 · Fast lookup.** Attach time metadata once at catalog creation or invalidation. Keep keystroke matching in memory, preserve selected identity across edits and page in both directions. Escape restores the source field, selection and scroll position. Do not create a second result for the same task just because it has a reminder.

**Exit check** — Start in Day on a future date. Use Ctrl+K to show today's tasks. Move a booking, cancel a second move, then have a planner change it while the dialog is open. Verify a single current reminder, time parity across pages and no change to a similarly named task. Repeat with a recurring event, a conflict, an empty gap and a saved routine proposal. No new planner rights.

**Status · Implemented (virtual checks passed; native checks and experiment remain unchecked)**
- Data commit: `5b91155` (`agenda.py`, `launcher_data.py`, `install.sh`, `version.py`, `tests/test_agenda.py`, `tests/test_launcher_data.py`)
- GTK commit: `06b5538` (`agenda_ui.py`, `launcher.py`, `ui.py`, `tests/test_agenda_ui.py`, `tests/test_launcher.py`)
- Verified: `git diff --check`
- Verified: `bash -n install.sh`
- Verified (`-q`, 3 passed):
  `PYTHONPATH=.:tests /usr/bin/python3 -m unittest -q test_ui_smoke.UiSmokeTests.test_version_and_installed_files test_ui_smoke.UiSmokeTests.test_launcher_and_browser_icon_assets test_ui_smoke.UiSmokeTests.test_css_loads_cleanly`
- Verified (disposable `HOME`/XDG dirs, private `dbus-run-session`, `PATH=/tmp/tmp.72fOLDouWx/usr/bin:$PATH`, `xvfb-run -a GDK_BACKEND=x11`, 28 passed):
  `PYTHONPATH=.:tests /usr/bin/python3 -m unittest -q test_agenda test_launcher_data test_launcher test_agenda_ui test_daily_workflows.DailyWorkflows.test_launcher_filters_skipped_occurrences_and_switches_by_id test_daily_workflows.DailyWorkflows.test_launcher_searches_beyond_initial_page_without_reloading_catalog test_daily_workflows.DailyWorkflows.test_phase3_day_reminder_and_quiet_block test_daily_workflows.DailyWorkflows.test_phase3_move_one_day_without_moving_series test_daily_workflows.DailyWorkflows.test_paused_live_focus_reserves_remaining_and_day_page test_daily_workflows.DailyWorkflows.test_archive_preserves_history_and_hides_reminders test_refresh.RefreshTests.test_day_clean_switch_skips_rebuild_and_refreshes_when_stale test_refresh.RefreshTests.test_steady_active_countdown_zero_sql_keeps_protection_and_client_status test_ui_smoke.UiSmokeTests.test_palette_exact_course_outranks_prefix_and_partial test_ui_smoke.UiSmokeTests.test_palette_preserves_highlight_and_restores_focus_on_esc test_ui_smoke.UiSmokeTests.test_css_loads_cleanly`
- Unverified: native checks and experiment remain unchecked.

### G Appearance

- [x] **G1 · Persist one choice.** In `core.BASE` add `theme` with value `system`. Normalize only `system`, `light`, `dark` in `validate_config`. Missing, invalid or non-string values safely fall back to System without disabling protection or rewriting the file at startup. Keep other settings intact. This is a desktop setting. No database migration, browser permission, REST field or connector setup.
- [x] **G2 · Visible control.** Put **Appearance → Theme** near the top of **Settings → Rules & schedule** above the long app lists. A single labeled three-choice control shows **System / Light / Dark**. In System show “Currently dark” or “Currently light”. Changing it applies immediately with `app.update_config`, independent of the behavior form's Save button. Avoid callbacks during initial binding, external reload or rollback. On save failure restore the persisted selection and colors and show an inline reason. Keep any other edited preferences untouched.
- [x] **G3 · One style provider.** Keep `ui._COLORS`, `_palette_css`, `_RULES`, `_paint` and the GTK3 provider. Split `install_style` into idempotent registration and a callable refresh that knows the current choice. The existing early return on a second installation must not swallow a user switch. Register the two GTK notifications only once. System follows actual GTK background and dark preference, including named dark themes. Explicit choices win over both notifications. Returning to System must re-read GTK immediately. Avoid changing desktop-wide settings or reading the app's own forced background as the system preference.
- [x] **G4 · Wire all entry points.** Use `desk.py` startup `style()`, successful `update_config` and the settings-file reload path. Compare the resolved palette before reloading CSS. Repaint custom Cairo surfaces, class tiles and visible overlays. Keep existing windows, the active session, entered text, scroll position and keyboard focus. Handle no-display startup. Inspect GTK native entries, selectors, menus, disabled controls, dialog buttons, selection colors and popovers against the opposite OS theme. Style app surfaces through scoped roles where the native theme leaks. Do not force browser pages or the desktop shell to follow an app-only choice.

**Exit check** — With OS dark, choose Light, reopen the window and restart the process. Switch the OS and confirm forced mode holds. Repeat with OS light and Dark. Choose System and change the OS live. Repeat toggles during a paused timer and an unsaved draft, with invalid settings and a failed save. Verify no extra signal handlers, CSS errors, lost state or timer changes. Cover config in `tests/test_core.py`, styles in `tests/test_ui_smoke.py` and desktop reload in `tests/test_app.py`.

**Status · Implemented (virtual checks passed; native checks and experiment remain unchecked)**
- Data commit: `a4c6412` (`core.py`, `tests/test_core.py`)
- GTK commit: `e466c4a` (`desk.py`, `ui.py`, `tests/test_app.py`, `tests/test_ui_smoke.py`)
- Verified: `git diff --check`
- Verified (disposable `HOME`/XDG dirs, private `dbus-run-session`, `PATH=/tmp/tmp.72fOLDouWx/usr/bin:$PATH`, `xvfb-run -a GDK_BACKEND=x11`, 8 passed):
  `PYTHONPATH=.:tests /usr/bin/python3 -m unittest -q test_core.CoreTests.test_config_defaults_and_validation test_core.CoreTests.test_theme_defaults_normalization_and_no_rewrite test_ui_smoke.UiSmokeTests.test_css_loads_cleanly test_ui_smoke.UiSmokeTests.test_palette_contrast_light_and_dark test_ui_smoke.UiSmokeTests.test_theme_provider_single_registration_and_os_override test_ui_smoke.UiSmokeTests.test_appearance_theme_control_live_switch_and_rollback test_app.AppIntegrationTests.test_theme_startup_reload_and_restart_persistence test_app.AppIntegrationTests.test_ui_hide_on_focus_and_minimize_browsers_settings_sync`
- Unverified: native desktop checks and experiment remain unchecked.

### H Secondary pages and handoff

- [x] **H1 · Apply one visual hierarchy.** Use existing type and color roles. Start with 16–20 logical pixels of page padding, 12 between sections, 8 between related controls and 4 between title and helper text. Use tabular time digits where supported. Give each section a heading, a short explanation only if needed and one prominent action. Separate neighboring rows with a subtle rule. Use accent for the current action, warning for conflicts and danger for irreversible actions. Every state gets text. Avoid decorative charts, duplicate summaries and nested scroll areas. Keep blank, filtered, loading, saved, stale and error states distinguishable. Show an actionable error instead of a false empty state if a read fails.
- [x] **H2 · Adapt to width.** Above 1000 logical pixels allow the Focus schedule beside the current task if both retain readable text and a clear keyboard order. Otherwise stack them. Under 760 keep Focus, Day, Tasks, search and emergency access visible, use the existing More navigation, wrap controls and move secondary actions into menus. At 680×720 no horizontal scrolling outside the timetable grid. Preserve duration, start/end and the primary action before truncating metadata. Wrap long titles to two lines and make full text available through keyboard-accessible details. Use at least 32 logical pixels for common targets and larger primary buttons. Respect font scaling and reduced available height.
- [x] **H3 · Less-used surfaces.** Goals shows weekly progress, remaining target and the next linked task. Classes prioritizes the next class, travel and relevant assessment. Courses opens the existing linked prep task. Review separates work results, time and activity, retains export and links to the log for corrections. Settings groups appearance, notifications, rules and recurring schedules with clear headings. Keep connection diagnostics and planner permissions under Setup & version. Update help text, tooltips, launcher labels and `docs/daily-use.md` in the same change as each moved control. Avoid a navigation rewrite, a second dashboard, mandatory logging, a new calendar, cloud dependencies or changes to guard policy.
- [x] **H4 · Keyboard and accessibility.** Preserve physical notebook page IDs and `NAV_TAB_ORDER`. Keep named accessible buttons for icon-only actions, with the task and time in the accessible name. Make focus visible and stable through a minute tick, edit and theme switch. Tab follows visible reading order. Escape cancels the innermost action first. Never rely on hover or color alone. Target at least 4.5:1 normal text contrast and 3:1 for important control boundaries and focus indicators in each theme.

**Status · Implemented (virtual checks passed; native checks and experiment remain unchecked)**
- Data commit: `79825e4` (`academics.py`, `goals.py`, `tests/test_academics.py`, `tests/test_goals.py`)
- GTK commit: `b60adf9` (`academics_ui.py`, `goal_ui.py`, `ui.py`, `tests/test_ui_smoke.py`)
- Verified: `git diff --check`
- Verified (disposable `HOME`/XDG dirs, private `dbus-run-session`, virtual `xvfb-run -a GDK_BACKEND=x11`, 40 passed):
  `PYTHONPATH=.:tests /usr/bin/python3 -m unittest -q test_goals test_academics test_ui_smoke.UiSmokeTests.test_css_loads_cleanly test_ui_smoke.UiSmokeTests.test_palette_contrast_light_and_dark test_ui_smoke.UiSmokeTests.test_ticket_h_secondary_pages_responsive_and_keyboard test_ui_smoke.UiSmokeTests.test_keyboard_shortcuts_headless test_ui_smoke.UiSmokeTests.test_goal_setup_log_and_timer test_ui_smoke.UiSmokeTests.test_dashboard_interactive_callbacks_and_tabs test_ui_smoke.UiSmokeTests.test_class_banner_timetable_live_and_edit_course test_ui_smoke.UiSmokeTests.test_theme_provider_single_registration_and_os_override test_ui_smoke.UiSmokeTests.test_appearance_theme_control_live_switch_and_rollback test_ui_smoke.UiSmokeTests.test_reset_data_relocation_safety_and_stale_callbacks`
- Verified (targeted H unit tests on disposable virtual Xvfb, private `dbus-run-session`, `Ran 4 tests in 1.724s — OK`):
  `PYTHONPATH=.:tests /usr/bin/python3 -m unittest -q test_academics.AcademicsTests.test_course_prep_tasks_and_next_class_overview test_goals.GoalTests.test_next_linked_tasks_prioritizes_ready_scheduled_and_excludes_archived_done test_ui_smoke.UiSmokeTests.test_css_loads_cleanly test_ui_smoke.UiSmokeTests.test_ticket_h_secondary_pages_responsive_and_keyboard`

#### Handoff · Virtual verification vs deferred checks

Not a phase release claim. Virtual checks for A–H passed on disposable Xvfb with private D-Bus and mocked protection. Deferred outside virtual scope: native COSMIC desktop checks, native 150% scaling, live OS appearance switches, sleep/wake, midnight rollover, anonymized visual screenshots and the optional personal experiment.

#### 300-task profile comparison (`1c79505` vs `b60adf9`)

- **Method**: 5-sample medians on isolated `git archive` copies of `1c79505` and `b60adf9`. `tests/profile_refresh.py` was copied to `tests/profile300.py` with only the seed changed from `range(40)` to `range(300)`. Run on disposable `HOME`/XDG dirs and private `dbus-run-session` / Xvfb via `/usr/bin/python3 tests/profile300.py` and `/usr/bin/python3 tests/profile_launcher.py`.
- **Launcher (`profile_launcher.py`)**: `1c79505` median `11.74 ms`, 40 rows, selected task visible `5/5`; `b60adf9` median `11.43 ms`, 40 rows, selected task visible `5/5`.

| Event | `1c79505` ms | `b60adf9` ms | `1c79505` sql | `b60adf9` sql | `1c79505` pages | `b60adf9` pages | `1c79505` trows | `b60adf9` trows | `1c79505` drows | `b60adf9` drows |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| idle steady (p0) | 0.12 | 0.13 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| idle rollover (p0) | 120.15 | 124.13 | 38 | 64 | 1 | 1 | 0 | 0 | 0 | 0 |
| Tasks rollover (p8) | 7.69 | 7.73 | 7 | 34 | 1 | 1 | 1 | 0 | 0 | 0 |
| Day rollover (p9) | 1.48 | 2.29 | 24 | 27 | 1 | 1 | 0 | 0 | 0 | 0 |
| clean tab Day (p9) | 2.28 | 1.55 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| dirty tab Day (p9) | 3.71 | 4.25 | 24 | 27 | 1 | 1 | 0 | 0 | 0 | 0 |
| clean tab Tasks (p8) | 3.25 | 1.43 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| dirty tab Tasks (p8) | 7.82 | 9.08 | 7 | 34 | 1 | 1 | 0 | 0 | 0 | 0 |
| task edit (update_work) | 12.34 | 14.60 | 10 | 37 | 1 | 1 | 1 | 0 | 0 | 0 |
| active steady (p0) | 0.26 | 0.23 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| active rollover (p0) | 0.23 | 0.22 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

#### Cold-open dashboard callback (300 tasks, 5 samples, paint excluded)

- **Setup**: Isolated `git archive 1c79505` and `git archive b60adf9` copies seeded using the same `tests/profile_refresh.py` structure scaled to 300 tasks (`295` open, `5` done), measuring synchronous `app.dashboard()` callback time and SQLite statement count before any `Gtk.main_iteration_do` drain on disposable Xvfb with private `dbus-run-session`.

| Commit | Median ms (min–max) | Median SQL (min–max) |
| --- | ---: | ---: |
| `1c79505` | `262.70` (`254.74–273.28`) | `158` (`158–158`) |
| `b60adf9` | `287.45` (`283.78–292.16`) | `187` (`187–187`) |
| **Delta** | **`+24.75 ms` (`+9.4%`)** | **`+29` (`+18.4%`)** |

Within the 20% median regression threshold (not investigated further).

#### Virtual GTK walkthrough (`b60adf9`)

- **Scope**: Ready, Active, Paused, Break, Tasks (p8), Day (p9), Settings (p3) at `680x720`, `1024x768`, `1366x768` in both `light` and `dark` palettes (42 checks) with synthetic long course/task/step/block names and mocked guard on private Xvfb; windows closed programmatically via `win.destroy()`.
- **Window sizes & allocations**: `win.get_size()` matched every requested size (`680x720`, `1024x768`, `1366x768`). Actual GTK allocations included normal CSD frame/shadow padding: `690x778`–`690x779` (for `680x720`), `1034x826`–`1034x827` (for `1024x768`), `1376x826`–`1376x827` (for `1366x768`).
- **Minimum widths (`get_preferred_width`)**: At `680x720`, Ready/Break/Tasks/Day = `456`, Settings = `469`, Paused = `588`, Active = `595` (all `< 680`). At `1024x768`/`1366x768`, Ready/Break/Tasks/Day/Settings = `578`, Active/Paused = `687`.
- **Navigation & split**: `0` nav issues (`more_nav` visible only at `< 760`; Focus/Day/Tasks/Find visible at all sizes); `0` split issues (`focus_split` horizontal at `> 1000`, vertical otherwise).
- **Horizontal overflow**: `41/42` clean on first pass. The 1 flagged item (`dark 680x720 Ready`, `upper=1004.0, page_size=680.0`) occurred immediately after shrinking from `light 1366x768 Settings`; a focused re-check after the resize transition settled confirmed `orient=vertical`, `upper=680.0`, `page=680.0` (`0` overflow).
- **Accessible `Alt+E`**: `12/12` passed on Active and Paused across both palettes and all 3 sizes (`visible=True`, `a11y_name="Emergency stop"`, `handled=True`, `focused=True`). On Break (`6/6`), `emergency_btn` is hidden and `Alt+E` returns `False` by design (`ui.py:1932`, `ui.py:2791`).
- **Unverified**: native COSMIC desktop checks, 150% native scaling, live OS appearance switches, sleep/wake, midnight rollover, anonymized visual screenshots and the optional personal experiment remain unchecked.

### Release checks for the implementer

These are proposed acceptance checks. Prior measurements later in this file describe older builds. Capture a fresh baseline on the same machine before implementing the affected ticket.

| Frequent job | Before or risk | Required result |
| --- | --- | --- |
| Check the morning plan | Forecast can repeat Paper four times after the reminder | One 09:40–11:10 booking. No later Paper entries in the schedule. No writes from viewing. |
| Find today's tasks | Deadline grouping and the 40-row cutoff | One navigation action from Focus, no search or extra filter on first open. Timed work visible before backlog. |
| Start and resume | Manual default can obscure the appointment duration | One explicit action for a due booking. Same work ID, correct minutes, profile and recovery behavior. |
| Capture and continue | Long forms or refresh can interrupt thought | Ctrl+N accepts a title alone. Checkpoint remains optional. Return to the same task and next step. |
| Resolve a clash | A stale edit could apply to a moved reminder | One identified conflict, direct Move when supported, confirmation, and no duplicate booking. |
| Review safely | A single warning precedes a broad erase | No reset in Review. Reset needs scope review, typed confirmation and deliberate activation. |
| Change appearance | Follows desktop only | System / Light / Dark works live and persists without affecting drafts or protection. |

1. **For each ticket** use temporary data and only the relevant checks. For example, run `PYTHONPATH=.:tests /usr/bin/python3 -m unittest test_planning test_planning_ui` for B on a display with GTK3. For C–F use relevant cases in `test_daily_workflows`, `test_task_capture`, `test_ui_smoke`, `test_launcher`, `test_refresh` and `test_planner_api`. Add one regression per confirmed defect. Do not erase, schedule or start anything in the owner's live profile.
2. **At the A–D review** compare the reproduction before and after at 09:39, 09:40, 09:41 and after 11:10. Include a no-deadline reminder, an auto-start slot and a reminder moved by a planner. Use a test double for protection. Record the exact saved keys, displayed times and actions. If a real extra appointment exists, investigate its source separately. Never hide it with title deduplication.
3. **Before integration** use `tests/profile_refresh.py` and `tests/profile_launcher.py` with the same 300-task sample and five-run medians. Compare SQL counts, widgets rebuilt, cold open, unchanged minute, a single edit, clean tab switch and selection past result 40. Keep zero SQL per search keystroke, no full-list rebuilds on countdown ticks and no fresh queries for clean Day switches. Investigate median regressions over 20% when also over 5 ms. Record callback times separately from actual painting.
4. **Before release** walk Ready, Active, Paused, Break, Tasks, Day and Settings at 680×720, 1024×768 and 1366×768, light and dark, 100% and native 150% scaling on COSMIC. Include long names, keyboard-only navigation, OS appearance changes, sleep/wake and midnight. Verify Alt+E still reaches emergency release. Compare anonymized screenshots using the same data. List virtual checks separately from native desktop checks. Update the guide and record unresolved issues before marking the phase complete.
5. Keep desktop changes local to existing modules where practical. If adding a runtime module, update `install.sh` and `version.DESKTOP_FILES`. Keep each ticket independently revertible. Roll back the presentation change if necessary without modifying the user's tasks, configured schedules, theme-independent settings or planner permissions.

---

## Earlier implementation and regression reference

The notes below describe previous releases, outstanding device checks and longer-term experiments. Preserve these behaviors unless a ticket above deliberately revises the presentation or safety flow. Use the active queue above for implementation order.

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

## Outstanding device checks from earlier releases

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
