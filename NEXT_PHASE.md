# Focusdesk · Next improvements

## 1. Make the suggested timer match the day

Study Plan reserves lunch and snacks. Next Up checks lunch only when a later class exists, and the shortcut uses the saved duration even when the dashboard shows a different selection. A break button displays a task but asks Next Up to choose again when clicked.

- Share the timetable and meal boundaries across Study Plan, Next Up, the panel, `focusdesk next` and break suggestions. Keep the ten-minute walk to class. Reserve 12:30–14:00 and 17:00–17:30 for meals when suggesting work. Keep a deliberate manual timer available.
- Show the actual duration on the suggested action, for example **Start · 15 min** with **CS 747 at 14:00** nearby. Use the dashboard selection for its buttons and shortcut, and the saved duration for the CLI and panel. A shortened timer applies once.
- Bind a named button to its displayed work, assessment or goal ID. Recheck readiness and time on activation. If the task was completed, snoozed or blocked, refresh the suggestion and leave the timer idle. The generic Next Up shortcut can still choose the latest priority.

**Acceptance** — At 09:00 before a 09:30 lecture, a 25-minute suggestion fits to 15 minutes. At 12:25 with no afternoon class, the suggestion leaves lunch free. At 17:05 a break ends quietly. Changing the task ranking while the break screen is open never starts an unexpected task. Check cancelled classes, a three-hour lab and a short gap between lectures.

## 2. Make interruptions easy to recover from

The daily guide describes **Waiting on** during a break. The control currently appears during focus, and marking **Blocked** alone can leave the same work eligible for another timer.

- After **Blocked**, offer **Waiting on…** inline beside the next-action field. Keep it optional. A task that needs a smaller step can still continue. A task waiting for someone leaves the ready list until unblocked.
- Save the result and next action before changing tasks. Carry the same work ID, checklist, goal and workspace through **Unblock → Continue**. Preserve draft text when a dialog is cancelled or the user switches tabs.
- When a reminder collides with a class or another prompt, keep it accessible in Today’s log. Distinguish a reminder actually shown from one quietly held back. A reminder snoozed into a class should stay quiet through the class and lunch.

**Acceptance** — Capture a blocker using only the keyboard, switch tabs, restart, unblock and resume the same assignment. Verify one work item, separate timer attempts and intact notes. Repeat with two identically named tasks. Check lock, sleep and overlapping reminders without a burst of prompts on return.

## 3. Shorten the semester review loop

- Use the timetable’s 14-day lookback for the unmarked-class count on Focus, which currently uses seven days. Open the first outstanding occurrence from Focus or Attendance Watch. Keep the list expanded and preserve scroll position after each mark. Give keyboard users a way to mark Present and undo a mistake while preserving the note.
- Carry the work or assessment ID and deadline alongside the title and missing minutes in each Study Plan shortfall. Open the corresponding editor directly, even for duplicate titles. Recompute the plan and Radar after an estimate, deadline or completion changes.
- In Today’s log, let the user set the first action for tomorrow on an unfinished item. Reuse the existing reminder editor with automatic start off by default. Show the saved action on return. Keep this user-initiated.

**Acceptance** — Starting from Focus, resolve three missing attendance marks across two weeks, correct one, adjust an unrealistic assignment estimate and prepare tomorrow’s first step. Complete the flow with the keyboard. Check the next morning after a restart for a single task and reminder.

## Verification and rollout

Ship each numbered pass separately. Cover the time boundaries with a fixed local clock, task identity with SQLite fixtures, and keyboard focus and scroll position with GTK smoke tests. Run the full suite once after integration. On Pop!_OS COSMIC, check lock and wake, non-stealing overlays, panel and floating timer, and a real session with Chromium and Firefox. Check browser reconnect, unsaved thoughts and lease expiry. Keep calendar management with Muse and keep class endings free of review prompts.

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
