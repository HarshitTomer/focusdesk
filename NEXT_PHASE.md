# Focusdesk next phase · Start immediately, trust the time

**Planning only · baseline 44d781a on main · no tickets implemented.** This supersedes the previous phase’s collapsed Custom timer design. [Prior decisions, A–H fixtures and unfinished native checks](PHASE_HISTORY.md) are history. Do not start by replaying that checklist.

**North star.** At 09:16 I can type a task and start, or pick up the work I reserved for 09:00. I can tell which will happen before I press a key. I can close Focusdesk afterwards and still know what to do. Success is meaningful work and a sustainable return tomorrow.

## Give this to an implementer

> Read the product contract, the state table, then only your assigned ticket and its dependencies. Check the current functions by name against main. Implement one ticket, preserve existing safety and permission checks, and leave other modules alone. Use existing components and data. Describe the visible change, any new invariant and what remains unverified. Update the ticket only after the work lands. Do not add a dashboard, new dependency, background polling, analytics or a general framework.

| Order | Ticket | Depends on | Deliverable |
|---|---|---|---|
| 1 | [S1](#s1) · P0 | — | Always-visible start, safe manual entry, reliable keys |
| 2 | [T1](#t1) · P0 | — | Single interpretation of booked time and review state |
| 3 | [T2](#t2) · P0 | T1 | Consistent gaps and suggestions, including shortcuts |
| 4 | [T3](#t3) · P0 | T1 | Current tasks pinned, direct decisions, honest history |
| 5 | [T4](#t4) · P0 | T1 | Safe booking start, failure, concurrency and restart |
| 6 | [S2](#s2) · P0 | S1, T2–T4 | Connect all start surfaces and refresh at boundaries |
| 7 | [F1](#f1) · P1 | S2 | Focus, stuck, switch and return |
| 8 | [F2](#f2) · P1 | S2, F1 | Break and evening handoff |
| 9 | [U1](#u1) · P1 | S2 | Navigation, accessibility, secondary pages and docs |
| 10 | [R1](#r1) · release | All | Scenario review and voluntary personal experiment |

S1 and T1 can start independently. Land the six P0 changes together before calling the daily flow fixed. If time is short, defer styling on secondary pages. Reject work that only changes banner text, sets the expander open by default, or loosens booking eligibility to make a row reappear.

## Product contract

1. **Start is the home screen.** Zero expansions, dialogs or scrolling to enter a title, pick a duration, see the mode or start. Typing a title and pressing Enter starts a new timer. One click starts a current eligible booking. A second click is justified for a real conflict, a stale selection or a destructive change.
2. **Time belongs to the user.** An unstarted booking holds its entire remaining interval. A reminder being shown, suppressed, dismissed by timeout or marked for review does not release it. A deadline, estimate or suggested study block never reserves time.
3. **The same occurrence stays findable.** Tasks → Today, Day, Focus, the launcher and reminder actions agree on identity, time, status and result. A timer is active only after start succeeds. Do not imply work occurred because time passed.
4. **Frequent actions stay visible.** Hide configuration and rare edits. Keep start, move, pause, resume, finish, switch, help when stuck, and emergency release immediately discoverable in their relevant states. No mandatory reflection, new permission or extra prompt on the normal path.
5. **No engagement tricks.** Make the work easy to return to. No points, streaks, variable rewards, shaming, guilt copy, telemetry, dependency on reminders or pressure to skip rest. A productive morning without opening the app counts.

## What broke and how to investigate

Findings from reading the source at the baseline. These are not runtime reproductions. The supplied screenshot shows a suggested task, two claims about open time, and a collapsed manual timer. It does not show the underlying booking, local data, clock, filters or installed revision. Some button labels differ from main. Treat the following example as synthetic.

**Example.** Reserve “Compare imitation learning baselines” from 09:00 to 10:00 with lunch at 12:30. At 09:16 the reminder has appeared but work has not started. Expect a booked task with 44 minutes left. An unrelated “Free window until Lunch” or a 194-minute timer is wrong. Even if a suggestion has the same title, it cannot stand in for the reservation.

| Finding | Why it matters |
|---|---|
| `ui.py` puts `ready_box` in `timer_expand` and presets in the `plan_details` popover. `_refresh_hero_static` collapses it on return. `_on_start_clicked` routes by expansion. | Two layers before changing duration. Ctrl+Enter can start a different item depending on disclosure state. |
| `_morning_candidate` prefers recovery, then any due commitment, then queue, then resume. `agenda.focus_dashboard_view` has another priority order. `_select_work` binds an ID and form submission updates it. | Opening the existing form by default can expose the wrong task and silently turn free typing into a rename. A blank field also falls back to the configured task. |
| `planning.suggestion_window` keeps only starts strictly after now for both appointments and unmaterialized slots. It passes 1 as the default duration. `manual_window` feeds the banner and several start paths. | At 09:00 the reservation can disappear from this calculation. Changing > to >= fixes only one instant. The one-minute fallback cannot support interval checks. |
| `agenda.open_times` subtracts focus events including held/missed. `day_totals` skips held/missed for remaining booked time. `_verified_open_until` exempts review rows and tolerates a gap up to five minutes ahead. | Time can be absent from both open and booked totals. A short remaining reservation or travel buffer can look open. The hero and banner use different sources. Both being wrong for a normal, visible pending booking needs further diagnosis. |
| `desk.schedule` may mark reminders missed while busy or unavailable, or held in quiet time, overlaps or after an hour. `today_tasks_view` prioritizes review over timing. `focus_dashboard_view` excludes review and continued rows from due candidates. | An in-window task can move to Needs attention and lose its direct Start. Review opens a general log. An hour-old 120-minute booking can still have an hour left. |
| `academics_ui.TasksPage._refresh_today` spends one page budget on active, attention, scheduled and due, in that order. `academics.list_tasks` filters some schedule-only sources from general lists. | A current row may be below older reviews or absent in Open while Today still has the occurrence. A task without a deadline depends on the occurrence to appear in Today. |
| `desk.schedule_action` commits requested and refreshes before asynchronous start. `worklog.PENDING_DECISIONS` excludes requested. `agenda.day_events` suppresses a slot preview if its key has ever materialized. | A visible gap is possible during handoff. Interruption in that gap merits investigation. It is not proof this user started or lost a task. |
| `launcher_data.enter_hint` treats noncurrent, non-review reminders as early, including expired ones. `worklog.due_commitment` has no end bound. | Yesterday’s unhandled item can compete with today's work or receive misleading instructions. |
| `desk.start` can consume a pending occurrence for the same work ID on a generic start. Booked starts usually use full duration even if late. | A quick session can displace a later plan or run straight through the next booking. Make intent explicit. |

### Diagnose an apparent disappearance before changing filters

Use a copy or synthetic records. Do not inspect or export personal titles, browsing data or keys unless the owner asks. Trace one **occurrence key**, work ID, local date, effective due, duration source, decision and timer phase through the functions below with the same clock. No logging service.

1. Confirm version in Setup, Tasks view, search/course filter and page limit. Compare unfiltered Today, Day, Open and the reminder log. Capture whether it was a real booking, a due date, or a forecast. Verify any snooze or move and whether the task is done, waiting, archived or deleted.
2. Compare `appointments`, `slots`, the relevant schedule/day block or goal, linked work/course eligibility and actual session intervals. Check missing minutes, study-day duration, local midnight, disabled series and stale requested. Never infer identity by matching title.
3. Follow `day_events → project_event → today_tasks_view → _refresh_today`. If absent in events, inspect eligibility, decision, owner date and preview suppression. If present in rows, inspect grouping, query, course, paging and widget reuse. If only Focus is wrong, compare `_refresh_today_card`, the Day view and the suggestion window.
4. For an eligible pending occurrence whose end is in the future, current code should normally show Scheduled or Needs attention. Moving it to Earlier before its effective end, or losing it from unfiltered Today, is a defect. Moving it into Needs attention is currently deliberate but poor navigation. Nothing in this report establishes deletion.

## Ready screen specification

Wide layout, using example times. Brackets denote controls. A booking takes the first row only while it is current. The new-task field stays in the same top group.

```text
Today · 09:16                                      Log work    Plan time

Booked 09:00–10:00                                Later today
Compare imitation learning baselines              10:00  Lab meeting
Next  Run the baseline on one recorded trial      12:30  Lunch
[Start · 44 min]   [Move]   [Skip]                [Full day]

[What will you work on?                     ]     [Start · 25 min]
[10] [25] [60] [ 25 min ↕ ]  [Research | Closed work]   [Options]
```

In open time the manual row comes first. Reuse its controls. Do not repeat a second big title above it.

```text
Today · 10:35                                      Log work    Plan time
[What will you work on?                     ]     [Start · 25 min]
[10] [25] [60] [ 25 min ↕ ]  [Research | Closed work]   [Options]
[First step, optional                                      ]
Open until 11:20 · Leave for class                 [Use 45 min]

Continue   Compare baselines · Plot trial 2                   [Resume]
Later      11:30 CS 747 · 12:30 Lunch                       [Full day]
```

- One filled primary button. Initially current booking if eligible, otherwise manual. On explicit text entry the manual action becomes primary. Keep both controls visible. Never switch target underneath typing, on popup dismissal or because the clock ticked. A suggestion has a quiet, explicitly named action and never inherits Enter.
- When occupied, suppress the open line, Fit and unrelated recommendation. During a class, meal, break, sleep, travel or fixed event, name the boundary once, including when a booking overlaps. Keep the existing manual override and protection policy explicit. When briefly open, use “Class travel in 6 min” without a fit action. Unbounded time needs no banner.
- On narrow screens stack context below start. Keep both input and Start above later events. Wrap options into a second line, ellipsize long titles after two lines with full accessible text. Never shrink type to fit. Use existing neutral surfaces, one accent, 8 px internal and 16 px section spacing, clear focus rings, no decorative badges. Show 24-hour local times, 24:00 only as a day-end boundary.
- A single optional row may show recovery, continuation or Next Up in that order. Keep later bookings in Later, separate from optional study suggestions. Secondary details include long presets, default break, linked goal, browser options, expanded queue, history and advanced editing. Keep real guard warnings visible.

## State table shared by all tickets

Use half-open intervals [start, end). Keep time, decision, and live execution independent. “Current” here means reserved now, not proof of work.

| Situation | Time and Tasks | Primary action |
|---|---|---|
| No booking, optional suggestion | Open up to nearest true boundary. Nothing scheduled just because of a suggestion. | Start typed work. Suggestion has its own button. |
| Future eligible occurrence | Booked later. Show exact range. | Move or explicit Start early. No implicit early start. |
| Current preview, planned, snoozed or offered | Reserved now, pinned in Today even with no deadline. | Start remaining time or move. |
| Current held or missed | Reserved now with review reason where known. | Review this occurrence inline. Explicit start only after validation, or move/skip. |
| Two overlapping bookings | Reserve the union, show both titles and conflicts. | Choose one explicitly. No guessed shortcut target. |
| Booking overlaps class, travel, fixed time or rest | Both visible, no false gap. | Respect existing restrictions. Offer Move and show when the conflict ends. |
| Requested, awaiting guard | Starting, retained transiently. | Disable repeat starts. Resolve to live or actionable failure. |
| Active or paused | Actual timer in Active now. Paused time earns nothing. Avoid duplicate occurrence. | Pause or Resume. Leave emergency release available. |
| End passed, no start | No further reservation. Unresolved Today item stays visible as “Not started”. | Reschedule, explicitly start now as a new attempt, or skip. Never “Start early”. |
| Moved, skipped, cancelled or completed | Release that interval. A move replaces the keyed occurrence. A skip does not finish or delete work. | Show destination or existing undo when safe. |
| Continuation past midnight | Reserve through actual end, clip for display. Keep canonical owner and key. | Open original occurrence directly if same-day rules prohibit starting here. |
| Deadline only, estimate or forecast | Due today or optional, never booked. | Start or plan time. |

## Implementation tickets

Names introduced below are proposed private helpers, not APIs already present. Prefer small functions in the existing module. Keep GTK out of time calculations. Dependencies refer to the table above.

<a id="s1"></a>
### S1 · Restore immediate manual start

**Files** — `ui.py` including `APP_CSS`, `_build_focus_tab`, `_refresh_hero_static`, `_render_focus_dashboard`, `_on_start_clicked`, `_on_key_press`, `_select_work`, `_sync_ready_pills`. No scheduler changes.

1. Mount the persistent `ready_box` in the top Focus area before optional suggestions, outside `focus_tools`. Keep it built once. Hide only for active, paused and break phases. Split current booking context from the existing optional card so the composer is never below Later today on narrow windows. Remove all `timer_expand` dependencies including grab-focus handlers, draft restore, fit, return from Tasks and queue focus fallback. Do not hide the whole box when removing the expander.
2. Reparent the existing `minutes_spin`, 10/25/60 presets, mode selector and Start directly into the form. Reuse the same signal handlers. Offer 120/240/360, break length, goal selection and browser settings inside Options. Keep one visible one-shot 10-minute action, not both a 10 preset and a duplicate button. 10 selects a one-off duration, then Enter starts. Preserve the usual duration on return. If a user saves a 10-minute default in Options, treat that as explicit. Retain `_ordinary_minutes` semantics for temporary fits.
3. Start ready in new-task mode unless the user explicitly selected work or restored a draft. `selected_work=None`, empty title, no goal, no stale step. Keep profile and normal minutes. Show saved tasks as distinct actions. Never put a morning candidate or configured last task silently in the editable new-title field. Existing-task mode shows the bound title and a visible “New task” reset. Require explicit Edit to rename. Retain the selected ID across capture → start and prevent creating a duplicate.
4. Split form submit from recommendation dispatch. A blank manual start should use a clearly labelled “Start untitled · 25 min” with a neutral session title, never a previous title, and must not overwrite the saved task default. Leave a simple way to name it during work. Preserve intentional goal-only starts with the goal name visible. Do not silently turn an untitled run into progress on a goal.
5. Keep one persistent first-step line, optional. Use the existing draft lifecycle. `_has_active_user_draft` currently compares only two strings. Track explicit selection, goal, mode, minutes and field changes for targeting even if text matches the original. Programmatic refresh must not mark user edits. Keep drafts visible across navigation and restore. Avoid persisting extra state unless required. Never send a stale title over a concurrent edit. Compare the original selected work before update, keep unsaved input on conflict, and show “Task changed · Review”. No update on a mere focus change.
6. Focus the title on intentional open to a blank ready page. Do not take focus on timer tick, notification, tab return, sleep recovery or external update. Make Ctrl+N the existing full capture action, separate from starting immediately. Name it “Save a task” or “New task…” so it is not mistaken for clearing the form. Never create work on keystroke.

**Keyboard contract**

| Context | Behavior |
|---|---|
| Enter in title or first step | Submit exactly the visible form. If a current reservation conflicts, use the inline decision in S2. |
| Ctrl+Enter on ready Focus | Activate the visibly labelled primary action. Typed or intentionally selected form wins. With untouched blank input and a single current eligible booking, start that occurrence. With unresolved conflict, focus its choices. Otherwise start visible manual timer. Never start a suggestion or a future booking implicitly. |
| Enter on a focused button, menu, spin or dialog | Respect native activation or editing. No duplicate submission from the window handler. Ignore IME pre-edit. |
| Ctrl+Shift+Enter | Explicit Next Up only, subject to T2. Never displace a current booking. |
| Ctrl+K, Esc | Open search, then restore cursor, selection and scroll exactly on cancel. |
| Ctrl+P, Ctrl+Space, Alt+E | Preserve thought capture, pause/resume, and keyboard access to emergency stop. Do not repurpose editing shortcuts. |

**Status · Implemented locally on `next-phase` (compile/CSS checks run; runtime/native COSMIC/browser/Wayland checks pending)** — `ui.py`: removed `timer_expand` expander, mounted persistent `ready_box` above `focus_split` (with `focus_booking_box` above composer only for active bookings), reparented inline `10` (one-shot) / `25` / `60` presets, `minutes_spin`, mode toggle and `Options ▾` popover (120/240/360, save default duration, break, goal, minimize browsers), defaulted ready mode to blank new-task (`_select_work(None)`), split `_submit_ready_form` from `Ctrl+Enter` dispatch in `_on_start_clicked`, used neutral `'Focus session'` (`Start untitled`) without overwriting `cfg['task']`, expanded `_has_active_user_draft`, added concurrent-edit conflict detection (`Task changed · Review`), and focused `goal_entry` only on initial blank ready open. Limitations: `_morning_candidate` retained unused pending S2 audit; late-booking override/duration threading deferred to S2; runtime/native COSMIC/Wayland/browser/narrow-window checks pending.

**Finish when** starting a fresh title needs only typing and Enter. A just-captured task keeps its ID, existing titles never change by accident, tabbing through the page never changes the next target, and the form survives a failed start. During S1 keep existing validated booking buttons functional until S2.

<a id="t1"></a>
### T1 · Separate the interval from the reminder

**Files** — `agenda.py`, `worklog.py`, `study.py` as a read-only reference, `academics.py`, `goals.py`, `routines.py` for existing eligibility and boundary rules.

1. Derive the canonical occurrence from `day_events` and `project_event`. Preserve `event_key` and `event_identity`. Distinguish a missing work ID for a preview from a deleted task. Merge a preview and materialized appointment by exact key only. Use snoozed due time, local owner day, true unclipped end and the view’s clipped display times. Do not manufacture appointment records while viewing.
2. Centralize duration resolution for all readers and for the eventual guard request. Explicit positive appointment minutes win. For legacy study records without minutes, derive from the valid study pair’s original deadline minus original planned timestamp, independent of snooze. Otherwise use explicit slot length, existing 10-minute goal fallback, then configured duration. Inspect old study records with both values, document discrepancies and leave stored rows intact. Batch joins or prefetch IDs. Never use estimated effort as the booking length.
3. Add a pure, read-only projection over a day view and a single local `now`. Suggested outputs: `current_bookings[]`, `protected_now[]`, `next_boundary`, `open_until`, `live` and `next_change_at`. Give each focus row independent `timing` (future/current/elapsed), `needs_review`, `reserves_time`, `can_start`, `seconds_left` and a reason when action is restricted. Reuse existing fields where possible. Timings use seconds, including at exactly start and exactly end. Include the previous day’s spill and tomorrow’s first boundary if reachable within the maximum timer.
4. Resolve on the same eligibility set as Day. Include pending planned, snoozed, offered, held, missed and valid slot previews. Exclude removed, done, waiting, archived, trashed, disabled, cancelled, skipped and completed occurrences. Keep actual live time separate. Handle requested via T4. Keep all overlapping identities, reserve the union once. Preserve per-day goal eligibility and travel reserve_from. A policy granting explicit manual override must not relabel a protected period as open.
5. Replace the review exception in `day_totals` with the shared reserve rule. Compute raw availability before rounding. `open_times` may keep its next-five-minute cursor and ten-minute minimum for placing future work. `_verified_open_until` must never infer “open now” from proximity to that rounded gap. Distinguish outside planning hours from booked. Do not subtract booked time from actual work. Keep live, remaining bookings, manual minutes and pauses distinct.

**Status · Implemented locally on `next-phase` (compile/diff-check run; runtime/native checks pending)** — `agenda.py`: added batched `_study_minutes_map`, centralized `resolve_occurrence_minutes` and `appointment_minutes` (explicit positive minutes > legacy study `deadline - planned` > goal 10m > `cfg_minutes`, never 1m), widened appointment lookback in `day_events` to 1440m for legacy study pairs, attached `raw_start`, `minutes_resolved`, `timing` (`future`/`current`/`elapsed`), `reserves_time`, `seconds_left`, and `restriction_reason` on projected rows, removed the `held`/`missed` exception from `day_totals`, added pure `snapshot_from_view` (including class `leave_by` travel buffers, `outside_planning_hours`, `booking_seconds_left`, `next_boundary`, `open_until`, `live`, `next_change_at`), replaced `_verified_open_until`'s 5-min rounding tolerance with `snapshot_from_view`, and attached `snapshot`/`view` to `focus_dashboard_view`. Limitations: `study_days` legacy rows with both `minutes` and study span leave stored rows untouched; `open_times` retains 5-min rounding/10m min for future-slot placement; `planning.py`/UI callers wired in T2/T3/S2.

**Finish when** one snapshot gives the same occurrence and end across projections. A 09:00–10:00 held item at 09:16 has 2,640 reserved seconds, zero earned seconds and no open window. At 10:00 exactly the reservation ends. Repeated reads leave SQLite unchanged.

<a id="t2"></a>
### T2 · Make every recommendation respect reservations

**Files** — `planning.py`, `academics.py`, `worklog.py`, `planning_ui.py`, `ui.py`, `desk.py`, read-only parity check in `planner.py`.

1. Trace `suggestion_window`, `manual_window`, `_pending_appointments_by_day`, `pending_appointments_by_work_day`, `_upcoming_slots` and `_day_free_intervals`. Feed T1 into the immediate path. Pass configured minutes and the current view explicitly from callers. Preserve legacy call signatures with keyword-only additions where needed. Share occurrence duration/eligibility with the forecast path. Avoid repeated Day queries per candidate or a seven-day build on Focus. Keep planning independent of GTK.
2. Represent a current booking as a distinct occupied reason. Return zero available suggestion minutes, a title and actual end. Never overload in_meal or in_class. Adapt `fit_focus_minutes`, `suggestion_fit` and all consumers that expect next_time or ends_at. A zero-minute result must stop dispatch before work creation. Ignoring an advisory meal or break in `manual_window` must still respect bookings, classes, fixed commitments and travel. Keep the existing travel buffer exactly once.
3. In `_refresh_today_card` construct one view first. Pass it to the dashboard and window calculation. Remove string comparison against “Open until …” and the separate competing Free window banner. Render a single fact from the snapshot. Under a reservation suppress unrelated optional starts, including a queue copy of the same occurrence. A matching title is insufficient. Keep an explicit manual escape via S2.
4. Route `_start_next_up`, `desk.start_next`, `_break_handoff`, plan group actions, launcher, panel and CLI next through the same fresh preflight. For a reservation, offer “Open booked task” or “Review booking”. Never auto-switch to the blocked suggestion. Allow deliberate starting of the booked occurrence via the booking path, not the generic suggestion path. Preserve candidate identity on recheck.
5. Compare `planner._windows/_day` and `planning.present_plan` with Day. Keep estimated study suggestions visually separate and out of busy spans. Keep existing REST shape, command grants, write restrictions and optional permissions. Do not widen the planner’s view of personal data.

**Status · Implemented locally on `next-phase` (compile/diff-check run; runtime/native checks pending)** — `planning.py`: removed the 1-minute duration fallback in `suggestion_window`, added optional keyword-only `minutes=` and `view=` (reusing caller's `day_view` with zero extra Day queries), added distinct `in_booking=True` occupied result covering pending appointments (including held/missed) and unmaterialized slots spanning `start <= now < end`, and ensured `manual_window` keeps bookings/classes/fixed/travel occupied even when overriding a meal/break. `academics.py`: `fit_focus_minutes` explicitly returns `0` for `in_booking`/`in_meal`. `worklog.py`: `suggestion_fit` immediately returns `0` with reservation message on `in_booking`. `desk.py`: `start_next`, `_break_handoff`, `start_after_break`, and idle nudge check handle `in_booking` and pass configured minutes. `ui.py`: `_refresh_today_card` builds one `day_view` shared by `manual_window` and `focus_dashboard_view`, drops the `banner_window` string comparison and competing open-window banner during bookings, and `_start_next_up` refuses blocked suggestions before creating work. Limitations: forecast/API parity checks in `planner.py` remain read-only/unmodified; runtime/native checks pending.

**Finish when** every suggestion entry point refuses the 09:16 false gap, fit reappears only after release, and a booking during lunch still blocks unrelated suggestions after a meal override. No 1-minute fallback, duplicate banner or label-dependent logic remains.

<a id="t3"></a>
### T3 · Keep today’s work in sight

**Files** — `agenda.today_tasks_view`, `academics_ui.TasksPage`, `agenda_ui.DayPage`, `ui.py` review handlers.

1. Project a separate `reserved_now` group after Active now but before older attention, upcoming and unscheduled due items. A timed booking occupies exactly one primary group. Attach “Needs review” to the current row without moving it. Keep inactive deadlines and history separate. Use stable occurrence keys for selection, paging, updates and menu focus. Deduplicate the linked deadline by work ID without combining separate bookings.
2. In `_refresh_today` render all current rows outside the ordinary page budget. Recalculate counts, empty states, overdue link and load-more math. Respect search/course filters. If they hide a current row, use a compact “1 current booking hidden · Clear filters” affordance. Never silently reset the user’s query. A shortcut to a specific booking may explicitly reveal it with a return path.
3. In `_today_row`, Day and Focus, show “09:00–10:00 · Not started” plus the action label. Current held/missed rows open an anchored review for that key with Start remaining, Move where supported and Skip occurrence. Do not jump to a general log. Require a fresh explicit decision via `act_on_event`. Keep review gating and stale-action handling intact. Show “Reminder held” without inventing a reason if none is stored.
4. Separate an elapsed unstarted occurrence from completed history. Put unresolved entries under “Not started” below upcoming work, compact by default when numerous, count visible. No automatic Done, rescheduling, new reminder or loss of task. After midnight keep the historical owner and a route to Open for eligible unfinished work. Leave general Open exclusions for synthetic rows alone. Day must link a continued row to its actual original day.
5. Preserve the user’s place through preview → appointment → offered → active → earlier. Reuse widgets by key. On disappearance move focus to the successor or heading, never an unrelated Start. Keep Move and Skip actions scoped to one occurrence and separate series edits. Use existing undo where reversible.

**Status · Implemented locally on `next-phase` (compile/diff-check run; runtime/native checks pending)** — `agenda.py`: `today_tasks_view` separates `reserved_now` (all current focus occurrences including held/missed, pinned in one primary group) and `not_started` (elapsed unstarted occurrences) from `attention`, `scheduled`, `due_today`, and `earlier` (logged work), and tracks `hidden_current_count` before applying query/course filters. `academics_ui.py`: renders `reserved_now` outside the 40-row page budget, displays `hidden_current_bar` (`N current booking(s) hidden · Clear filters`) without resetting the query, adds collapsed `Not started · N` expander, adds anchored `_review_occurrence` dialog per key (`Start remaining (N min)`, `Move…`, `Skip occurrence`, `'Reminder held'`/`'Reminder missed'`), and links continued rows to their original day. `agenda_ui.py`: adds anchored `review_occurrence` dialog replacing general-log navigation and updates continued rows to `Open original day` using `raw_start.date()`. Limitations: Start remaining duration threading through `act_on_event → schedule_action → start` completes in T4/S2; runtime/native checks pending.

**Finish when** an in-window item survives a dismissed popup, an unavailable desktop, 50 older attention items and an unrelated edit. A no-deadline booking remains visible. Review resolves the intended row even with duplicate titles.

<a id="t4"></a>
### T4 · Close the gap between clicking Start and actually starting

**Files** — `desk.py` (`schedule`, `schedule_action`, `act_on_event`, `start`, `_recover`, queued cancellation), `worklog.py` (`decide`, `pending_for`), `agenda.validate_live_event/validate_schedule_action`. Inspect guard contract in `guard.py`, do not alter it.

1. Trace every caller. Prefer keeping an appointment pending until guard success, with a transient in-memory “Starting…” keyed by the occurrence and request token. Prevent a second action, reminder replay or scheduler transition for that key while in flight. Preserve the preview-to-appointment materialization path. If durable requested is necessary, explicitly project it as reserved but non-actionable and reconcile it on startup. Never simply add requested to all pending queries.
2. Validate key, expected decision, due, minutes, mode, work ID, eligibility, source day, phase and current attempt before dispatch and in the delayed callback. Keep the existing stale popup and concurrent edit guards. Use conditional updates and inspect row count. Do not hold a DB transaction over guard IPC. A conflict must not overwrite a newer move, cancellation, completion or planner edit.
3. On guard success, persist the session and consume the exact occurrence in one short transaction where supported. Avoid helpers that commit prematurely. Publish live state and clear Starting after the durable change. On failure, reconcile any lease acquired through existing recovery logic, respect lease ownership, preserve the draft and prior break or paused session, and restore a reviewable booking if it is still the same request. Never silently weaken Closed work.
4. Inspect legacy stranded requested records after existing startup reconciliation. Match durable session/lease evidence conservatively. If uncertain, flag the exact occurrence for manual review, block duplicate starts while unresolved and do not replay an automatic timer, manufacture logged time or infer completion. Never use title equality as evidence.
5. Differentiate “start this occurrence” from “start work on this task”. Preserve an unrelated future reservation for a generic short session. Explicit Start early closes the selected occurrence only. Keep existing follow-up behavior intentional and visible. Preserve slot deduplication and reminder timeout semantics.

**Status · Implemented locally on `next-phase` (compile/diff-check run; runtime/native checks pending)** — `worklog.py`: added `commit=` parameter on `decide` and conditional `decide_if` (inspecting `rowcount` against expected decision/due). `desk.py`: added in-memory `_starting_keys` (guarded in `schedule_action`, `act_on_event`, `schedule`, and cleared on completion/failure/`stop`); kept appointments pending until guard acquisition and DB commit succeed instead of writing durable `'requested'` before IPC; revalidated occurrence and work row before and after guard IPC, running session insert + conditional `decide_if(..., 'protected', commit=False)` in one short transaction (releasing the newly acquired guard lease via `'stop'` and rolling back on concurrent conflict without overwriting newer edits); threaded optional `minutes=` through `act_on_event → schedule_action → start`; preserved future pending reservations on generic manual starts (`pending['due'] <= now`); flagged legacy stranded `'requested'` rows conservatively to `'held'` in `_recover()` without auto-replaying or inventing work. Limitations: `guard.py` unmodified; `apply()` handles `create()` before the short session/consume transaction for brand-new untitled/unbooked work; runtime/native checks pending.

**Finish when** a double activation produces one lease and session, a rejected guard produces neither success nor a lost reservation, and an edit between selection and dispatch wins. Restart during handoff cannot auto-run a second session.

<a id="s2"></a>
### S2 · Join the surfaces and handle late starts

**Files** — `ui.py` (`_act_on_focus_event`, `_start_palette_booking`, `_execute_palette_item`, refresh functions), `desk.py`, `agenda.py`, `agenda_ui.py`, `academics_ui.py`, `launcher.py`, `launcher_data.py`.

1. Compute one explicit action target from user intent and T1. Build the label and the handler from that same target. For an untouched ready screen prioritize current reservation, then visible manual Start. Recovery and resume stay named one-click actions. Remove automatic binding to `_morning_candidate`. Audit all callers of `due_commitment` before retiring or bounding it. The global Start hotkey and CLI retain their documented start/resume intent. They must not unexpectedly submit an unsaved GUI draft.
2. For a late booking offer whole minutes fitting the remaining interval and next harder boundary. Use floor on remaining seconds. A 09:16:00 start for 09:00–10:00 offers 44 minutes. With 1–9 minutes left allow a deliberate short start if supported by the guard. Below a full minute, offer Move or a fresh timer explicitly. Never pass zero. A full-length restart or extension that overlaps another commitment needs an explicit decision. Retain the original booking range in history.
3. Thread the validated, temporary duration through `act_on_event → schedule_action → start` to the actual guard request and session planned_minutes. A UI-only label fix is insufficient. Re-evaluate at execution. If the boundary changed meaningfully, show the new action instead of launching stale work. Do not edit the stored reservation, defaults, or later occurrences. Preserve existing automatic start grace and quiet policy.
4. If the user types different work during a booking, keep the input visible and show an inline choice next to Start, e.g. “Reserved for Baselines until 10:00” with “Start mine anyway” and “Move booking”. No silent skip, delete or completion. Keep eligibility and hard protection rules. A manual override does not grant future suggestions permission to use the same time. Cancel returns to the intact draft.
5. Align launcher metadata, hint and activation. Replace the boolean early/current split with T1 timing and separate review status. Show exact times and explain early starts. Review a selected occurrence directly. When results change preserve identity and require fresh Enter. Esc restores selection. Preserve existing switch and replace-break validation.
6. Use one local timestamp per refresh. In `tick_update`, `_on_tab_switch`, `refresh_all`, `DayPage.is_stale` and launcher revision tracking handle the next boundary, clock jumps, resume from sleep, midnight, external writes and changed settings. Keep minute-level refresh for labels. Invalidate on crossing a real start/end even if seconds are nonzero. Revalidate on invocation regardless of refresh. Avoid per-second full SQL, rebuilding the form, closing an open menu or switching a draft to a newly due task.

**Status · Implemented locally on `next-phase` (compile/diff-check run; runtime/native COSMIC/browser/Wayland checks pending)** — `agenda.py`: added `remaining_booking_minutes` (floor on remaining seconds, clamped to harder boundaries inside `(now, until)`, returning `0` when elapsed) and attached `remaining_minutes` to `focus_dashboard_view` `due_booking` cards. `launcher_data.py`: replaced boolean current/early split with `reminder_timing` (`future`/`current`/`elapsed`) and `reminder_remaining_minutes`; `enter_hint` distinguishes review, current remaining minutes, `< 1 min` left, elapsed `'not started · open booking'`, and future early starts. `agenda_ui.py` & `academics_ui.py`: thread `allow_review=` and validated remaining `minutes=` through `DayPage.act` and `_start_booked_event`, avoid zero-minute starts, open anchored `review_occurrence` on `needs_review`, and include `next_change_at` in `DayPage.is_stale`. `ui.py`: removed dead `_morning_candidate` (sole caller of `worklog.due_commitment`, retained in `worklog.py` for compatibility), added inline `booking_conflict_row` (`"Reserved for … until …"`, `Start mine anyway` / `Move booking`) when typing different work during a booking without modifying the reservation, threaded remaining `minutes=` through `_start_palette_booking` / `_act_on_focus_event` / `alert_start` / `primary_start`, opened anchored occurrence review for single `needs_review`, and invalidated Focus/Tasks/Day in `tick_update` on crossing `next_change_at`. Limitations: F1/F2/U1/R1 not started; `worklog.due_commitment` kept untouched for callers outside runtime; runtime/native COSMIC/browser/Wayland checks pending.

**Finish when** the day row, current task, Focus button, Ctrl+K hint and actual guard duration agree. Enter never starts a different booking than the visible one. Wrong-day and stale actions fail safely with a route back.

<a id="f1"></a>
### F1 · Protect attention during work and switching

**Files** — `ui.py` active controls, `make_smaller`, `_prompt_waiting_on`, `_switch_task`, `_save_checkpoint`, `desk.switch_task`, `overlays.MiniTimer`.

- Keep task, next action, remaining time and end visible. A long research title should not push Pause, Switch, Finish or emergency release offscreen. Put Open work beside the step only when a resource exists. Show Step done only for an actionable step. Keep “I’ve started” optional, visually quiet and distinct from the timer’s actual state. Do not imply task completion when a timer finishes.
- Make “Stuck?” open the existing smaller-step entry directly. Place “Waiting on…” beside it. Enter updates the next action, Esc restores prior focus. No timer restart, duplicate work or mandatory journal. Offer a concrete example such as “Run one failed trial”, never generate arbitrary research instructions or silently overwrite the original objective.
- In Switch, start in search. Show remaining minutes and the existing carry choice. Reuse Ctrl+K selection and validate current session identity. Offer one optional “When I return…” field using the existing checkpoint path. Never require this to switch. Keep unsent text on failed validation. A cancelled switch neither creates a task nor logs work. Avoid orphan tasks if creating new work and acquiring the next lease fails.
- On return show the checkpoint and Open work once. Example: “Trial 2 saved. Compare its success rate with trial 1.” Keep capture via Ctrl+P available without losing the active step. Empty capture must not change focus.
- Floating timer: steady countdown, one phase label, truncated task with full tooltip, Pause/Resume or End break, Hide. No entry, suggestions, animation or focus stealing. Preserve passive pill keyboard mode and centered GtkLayerShell ON_DEMAND transitions.

**Status · Implemented locally on `next-phase` (compile/diff-check run; runtime/native COSMIC/Wayland checks pending)** — `ui.py`: capped `active_task_label`/`active_carry_label` to 2 ellipsized lines with full tooltips so active controls stay visible on narrow screens; made `Stuck?` open the smaller-step entry directly (`'e.g. Run one failed trial'`) with `Waiting on…` beside it; restored prior focus on `Cancel`/`Esc`; added optional `'When I return…'` checkpoint field in Switch dialog while keeping unsent input on validation error. `desk.py`: extended `switch_task` to defer `new_task` creation until after guard acquisition (preventing orphan tasks on failed switch) and persist optional outgoing checkpoint inside the transition transaction. Limitations: `overlays.py` already matched F1 constraints and was left unmodified; runtime/native COSMIC/Wayland checks pending.

**Finish when** a switch away and back preserves the original work ID, action and checkpoint, counts elapsed work once, excludes pauses and keeps the timer usable if the target becomes ineligible.

<a id="f2"></a>
### F2 · Let a break be a break

**Files** — `ui.py` break controls, `save_pending_break_notes`, `_save_break_reflection`, `_refresh_finish_row`, `desk._finish_focus`, `_break_handoff`, `start_after_break`, `worklog.py`, existing Review.

1. Lead with break clock and “Until 10:05”. Keep End break clear. Put Done, Progress, Blocked in one optional row. Keep next step available in one line. Fold topic updates, extra notes, reminders and manual corrections under details. Preserve unsaved fields across page changes, hide, sleep and transition. Never mark Done on timeout.
2. During rest suppress repeated suggestions. At the end, show the current booked task first, otherwise one eligible Continue with checkpoint. A separate quiet “Choose another” opens the existing picker. Recompute after a class, reschedule, early finish or changed task. Do not push a new timer during a protected period. Preserve one handoff at most and existing alert precedence.
3. Clarify Finish vs Stop with actual consequences, including short sessions and cooldown. Treat extension as opt-in. Do not auto-chain work, reward longer timers or accelerate the break. The user can close the app without recording an outcome.
4. In existing Review show actual work separately from unresolved plans. Give each unresolved task one route to reschedule or release the occurrence. Optional “Tomorrow I’ll start by…” saves the task’s existing next action or checkpoint. Do not clone a task or silently book tomorrow. No evening modal or post-class popup.

**Status · Implemented locally on `next-phase` (compile/diff-check run; runtime/native COSMIC/Wayland checks pending)** — `ui.py`: simplified Break screen to lead with clock/`Until HH:MM`/`End break`, one optional row for `Done`/`Progress`/`Blocked` (first 3 outcomes), single-line `Next step` cue, and folded `Result`, extra outcomes, topics, `Waiting on…`, `Set reminder`, and `Save notes` under collapsed `Details` expander; replaced repeated Next Up suggestion on break with quiet `Choose another` picker (`Ctrl+K`) while suppressing Next Up during rest; clarified `Finish` vs `Stop` tooltips (short sessions, break threshold, cooldown); separated `Unresolved plans` and `Actual work` inside `today_slot_box`. Limitations: `desk._break_handoff` left unchanged (already suppresses suggestions during bookings/classes/quiet time); runtime/native COSMIC/Wayland checks pending.

**Finish when** rest requires no input and tomorrow’s next action can be left in one field. “Didn’t start” remains zero work and no missed booking becomes an achievement.

<a id="u1"></a>
### U1 · Apply the hierarchy elsewhere

| Module | Implementation boundary |
|---|---|
| `agenda_ui.py`, `date_time_ui.py`, `routine_ui.py` | Keep Now and Move visible. Jump to the active interval on explicit Today, preserve scroll on refresh. Offer the next two valid move options before custom time, using existing conflict checks. Show travel separately from class. Use 24-hour input, inline errors and keyboard navigation. |
| `academics_ui.py`, `goal_ui.py` | Keep Study, next topic or prep, course task list, goal start and relevant Mark done visible. Show the actual next topic outside a tooltip. If logging is frequent, restore a direct Log work beside progress. Keep edit, archive, timetable exceptions and bulk setup in menus. Never hide starting behind More. |
| `launcher.py`, `launcher_data.py` | Keep the selected action and search text visible. Distinguish identical titles by course, time and ID. Retain paging, accessible names, full titles and query selection. No generic command replacing a precisely matched booking. |
| `ui.py:APP_CSS`, Settings and footer | Use GTK3-supported selectors and existing theme colors. Preserve a high-contrast keyboard outline. Keep quiet status neutral and actionable protection failures prominent. Theme and daily preferences stay visible. Collapse editable rule sets and rare configuration. Never conceal validation failures in collapsed sections. |
| `desk.py`, `cosmic.py`, `overlays.py`, `guard.py` | Preserve the guard contract, heartbeat, lease identity, idle and emergency behavior. Avoid toolkit or Wayland rewrites. No transition should interrupt typing in another app. |
| `extension/`, `chrome_bridge.py`, `native.py` | No planned edits. Preserve Chrome MV3 and Firefox MV2, including `api.storage && api.storage.session`. Respect temporary drafts and existing browser redirect behavior. |
| `planner.py`, `planner_api.py`, `planner_records.py`, `PLANNER.md` | Verify time parity only. No new endpoints, fields requiring expanded grants, Muse permission changes, scheduling jobs or calendar sync. |
| `core.py`, `install.sh`, `version.py` | Prefer no schema or module changes. If unavoidable, use idempotent PRAGMA table_info checks, preserve existing rows and update installer and version manifest together. |
| `README.md`, `docs/daily-use.md`, in-app Quick guide | Match visible names and actual key behavior. Explain starting immediately vs saving for later, late starts, dismissal vs skip, manual overrides, and where to find a held booking. Remove stale “Custom timer” and outdated nested Log work directions only when the new UI lands. |

**Status · Implemented locally on `next-phase` (compile/diff-check run; runtime/native COSMIC/100%/150%/light/dark/browser/Wayland checks pending)** — `ui.py`: updated in-app Quick guide copy to reflect immediate start composer, `Options ▾`, `Start untitled`, late starts, held/missed review, dismissal vs skip, inline manual override, `Stuck?` and Break `Details` (removed stale `Custom timer` copy). `goal_ui.py`: promoted direct `Log work` button on active goal cards while keeping `Edit goal` in `…`. `academics_ui.py`: rendered `Next topic · …` visibly on active course cards outside tooltips. Left `extension/`, `chrome_bridge.py`, `native.py`, `planner*.py`, `core.py`, `install.sh`, `version.py`, `guard.py`, `cosmic.py`, and `overlays.py` unmodified as scoped. `README.md` and `docs/daily-use.md` untouched (handled by parallel docs worker). Limitations: runtime/native COSMIC/scaling/contrast/keyboard checks pending.

**Finish when** all daily actions are reachable with keyboard alone, the default sizes and split-screen layouts remain usable at 100% and 150%, and light and dark states communicate the same information without relying on color.

## Research translated into product choices

These are design hypotheses grounded in published studies and their abstracts. None of the papers evaluated Focusdesk or this individual. The action count, visual hierarchy and timing choices below are product decisions. Avoid treating a fixed timer length or a particular habit timeline as a biological rule.

| Evidence | Decision to try | What could go wrong |
|---|---|---|
| [Sheeran, Listrom & Gollwitzer, 642 tests of implementation intentions](https://doi.org/10.1080/10463283.2024.2334563) found stronger effects for contingent plans and motivated participants. | Pair an existing cue with a user-chosen action. At the booked time show “Open the notebook and run trial 1” alongside Start. Reuse the first step. | A required planning form would become another delay. Keep the step optional. A broad goal such as “make progress” can be replaced by a specific action at any time. |
| [Lally et al., habit formation in daily life](https://doi.org/10.1002/ejsp.674) studied repetition in a consistent context over 12 weeks. Time to automaticity varied markedly. Missing one opportunity did not materially disrupt the process. | Keep the start field, shortcut and context stable. Design for a normal return after missing a session. Suggest using a personal cue such as sitting down after breakfast. | This involved everyday behaviors, not research productivity. Do not promise a 21-day habit or punish skipped days. |
| [Leroy & Glomb, interrupted work and ready-to-resume plans](https://doi.org/10.1287/orsc.2017.1184) found across four studies that planning a return could reduce attention residue and protect performance on the interrupting task under anticipated time pressure. | Offer one optional cue at a switch. Show it at return. Keep notes tied to the correct task. | Extra prompts can be interruptions themselves. Do not require a checkpoint or claim guaranteed faster resumption. |
| [Albulescu et al., micro-break meta-analysis](https://doi.org/10.1371/journal.pone.0272460) found small benefits for vigor and fatigue across the evidence base, with no significant overall performance benefit. Demanding work may need longer recovery. | Keep rest quiet, preserve choice over duration, make it easy to stop for lunch and avoid auto-chaining. | A break packed with logging and next-task decisions can turn into more work. No universal 25/5 prescription. |
| [Ryan & Deci, intrinsic and extrinsic motivation](https://doi.org/10.1006/ceps.1999.1020) discuss autonomy, competence and relatedness in motivation. | Let the user choose the task, control protection within existing policy and see concrete results such as a saved plot. Keep recommendations optional. | Time totals are weak substitutes for competence. Avoid maximizing starts, app opens, blocking events or recorded minutes. |

### A work routine that survives without Focusdesk

- **Before leaving the desk** write one resumption sentence in the existing notebook, editor or checkpoint. “The model runs. Next compare the two failure videos.”
- **At the chosen cue** open the artifact first. If the problem feels large, choose one observable action. “When I sit down after breakfast, I’ll run the evaluation on one example.” Use a short timer only if it helps.
- **During work** park unrelated thoughts on paper or with Ctrl+P. If blocked, shrink the step, ask for the missing input, or switch deliberately after leaving the resumption sentence. A solved blocker is useful progress.
- **At a natural boundary** stop, move, rest or continue intentionally. Check whether something changed in the real work. “Saved failure cases and isolated one likely cause” is more informative than “90 minutes”.
- **After a missed day** resume from the next useful action. Do not rebuild a perfect schedule, compensate with longer sessions, or clear a backlog before starting.

<a id="r1"></a>
## R1 · Acceptance for future implementation

**Status · Local implementation complete (`S1`–`U1` on `next-phase`, base `eafd245`); release/runtime/native checks deferred.**
- Commits: `S1` `a01cbc4`, `T1` `9ac0614`, `T2` `61ce258`, `T3` `8c7d23f`, `T4` `f8bc227`, `S2` `b086531`, `F1` `6b5b3a1`, `F2` `9480068`, `U1` `b2f1ff9`.
- Authorized checks run (none repeated on unchanged files): `python3 -m py_compile` on every ticket's modified Python files (all passed); `git diff --check` scoped to owned files (all passed); `PYTHONPATH=.:tests python3 -m unittest -q test_ui_smoke.UiSmokeTests.test_css_loads_cleanly` run in `S1` when `APP_CSS` changed (1 passed in `0.006s`; `APP_CSS` unchanged thereafter).
- Deferred (not run per scope): full/targeted behavioral unittest suites (`tests/` untouched), 300-task profiles, runtime GTK walkthrough, native COSMIC/Wayland `ON_DEMAND` overlay checks, 100%/150% scaling, light/dark live OS appearance switches, sleep/wake, midnight rollover, Chrome MV3/Firefox MV2 extension checks, `guard.py` IPC/lease fault injection, and the voluntary personal experiment. `README.md`/`docs/` owned by parallel docs worker.

**Nothing below has been run for this plan.** These scenarios are handoff criteria. Use synthetic local data, no personal calendar, keys or live planner writes. Follow the owner’s verification instructions on the implementation turn. The existing relevant files are listed as references, not a request for a full suite or new tests.

| Scenario | Expected result | Existing references under tests/ |
|---|---|---|
| Blank ready screen, suggested task, Ctrl+N capture, restored draft, same title as yesterday | New title + Enter starts once. Capture and restored draft preserve identity. No old task is renamed. Default duration survives a temporary fit. | test_focus_dashboard_ui.py, test_task_capture.py |
| 09:00–10:00, manual reminder, no deadline. Observe 08:59, 09:00, 09:16, 09:59:30, 10:00 | Later → Reserved now → 44 min left → no zero-minute timer → unresolved. No 12:30 free claim while reserved. | test_agenda.py, test_focus_dashboard.py, test_tasks_today.py |
| Same case offered, held, missed, snoozed to 10:15, skipped, moved, cancelled | Current reviews stay pinned. Snooze releases the old interval and reserves the new one. Skip never deletes the task. | test_daily_workflows.py, test_tasks_today_ui.py, test_agenda_ui.py |
| Two identical titles, two overlapping appointments, over 40 earlier reminders, active search and course filter | No merged IDs or hidden current work without explanation. Clearing filters reveals the intended occurrence. No double counting. | test_tasks_today.py, test_tasks_today_ui.py, test_launcher_data.py |
| Class at 11:30, travel from 11:20, meal override, crossing midnight, 120-minute booking held after one hour | Never offer time inside travel, booking or class. End is exclusive. Overnight rows preserve the owner. | test_academics.py, test_planning.py, test_agenda.py |
| Recurring preview materializes, default duration changes, old study duration differs, planner moves while palette is open | One occurrence, common duration, revalidate on action. No stale starts, phantom gaps, or grant changes. | test_study.py, test_planner.py, test_launcher.py, test_refresh.py |
| Double Enter, cancelled queued start, Closed work unavailable, interrupted guard handoff, sleep/wake, process restart | One active attempt at most, failed attempt recoverable, no auto-replay or incorrect release. | test_app.py, test_guard.py, test_recovery.py |
| Switch while paused, unsent checkpoint, break overrun, task finished elsewhere | Preserve elapsed time and notes once, no pause credit or restart of completed work. Return to an eligible target. | test_worklog.py, test_daily_workflows.py |
| Split screen, long titles, large text, native COSMIC, light/dark, keyboard navigation, passive timer | No horizontal clipping of primary actions, lost focus or forced scrolling to start. Inspect GTK3 CSS diagnostics when future verification is authorized. | test_ui_smoke.py including test_css_loads_cleanly, test_cosmic.py |

### Decide whether the design helped

For a voluntary comparison, use a few comparable mornings before and after. No instrumentation. On paper record the following for one intended work block per morning.

| Measure | Decision rule |
|---|---|
| Gestures before work | No expansion or mouse required for typed work. One activation for the eligible current booking. Count a forced search for a missing task as a failure. |
| Time to the first real action | Compare time from sitting down to opening the right file and doing the first step. Report the median and exceptions, not just time to timer start. |
| Accuracy | Any wrong task, accidental rename, false gap, stale start, lost draft or duplicate session blocks rollout. |
| Interruption recovery | After a switch, can the user name and take the next step without reconstructing prior work? If the checkpoint adds friction, simplify or remove the prompt. |
| Quality and autonomy | Record one artifact or learning, whether rest was respected and whether the tool distracted. A day using paper alone is a valid comparison. |

Keep schedule difficulty and class days in mind. A small personal trial informs the next design choice, not a scientific efficacy claim. If starting is faster but wrong-task errors rise, keep the visible composer and revise routing. If review feels like administration, cut fields before adding automation.

**Stopping point.** Ship the P0 slice only after booking trust and direct start both hold. Defer any new productivity feature until those two paths are uneventful. Keep future implementation commits small enough to revert independently without undoing data safety.
