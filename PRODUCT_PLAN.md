# Focusdesk product plan

**Help the student finish one meaningful piece of work he chose before the day got noisy.** The first release should protect the start, keep research usable, and leave a trustworthy record of what changed. Judge it by the work he can point to at the end of the day.

This document records the design and evaluation plan for one postgraduate researcher. See [the usage guide](README.md) for the implemented controls. The examples and timing thresholds are starting points for a personal trial. Keep the app local and usable offline.

## What changed in this review

The earlier plan simplified the dashboard but assumed the user had already opened it. Someone who avoids starting can miss the whole intervention. Move the first decision to the previous work session, when the context is still fresh. Put protection on the existing schedule so it can work even if the dashboard stays closed.

| Current behavior | Product decision |
| --- | --- |
| A scheduled timer can expire and count as completed without any work. The home screen emphasizes minutes. | Separate protection time, a confirmed start and the actual result. Include days when work never started. |
| Seven context changes in two minutes can trigger a drift alert. | Keep research quiet. Switching between a paper, code and a terminal is normal. Act on explicit restrictions. |
| Redirects, minimized windows and saved thoughts all increase “impulses caught.” | Remove the score. A redirect can involve an audible background tab. A saved thought may be a useful idea. |
| Saving the break form can record its default “Made progress” and overwrite an earlier next step with blank text. | No preselected outcome. Save only edited fields. Preserve the next step until deliberately changed or cleared. |
| A break restart can fall back to the configured task after a scheduled session. | Continue the exact work item and profile across breaks. A different scheduled task gets its own context. |

Keep the current timer, local history, schedules, Research and Closed work profiles, thought capture and emergency release. Defer the navigation overhaul, floating companion and full keyboard workflow.

## The first release

### 1. Set up the next start while the work is still familiar

At the end of work, offer **Set up next start**. Reuse the existing task and schedule. Allow one optional first action and one optional shortcut to the relevant document, folder or research page. No morning planning form.

| Kind of work | A result worth logging | First action |
| --- | --- | --- |
| Experiment | Save a plot comparing two baselines | Open yesterday's notebook and load run 12 |
| Reading | Write three differences between two methods | Open both methods sections and compare assumptions |
| Problem set | Produce a worked solution or isolate the exact step that fails | Write the known quantities for question 3 |
| Thesis | Draft a paragraph explaining the surprising result | Paste the figure into the draft |

Keep the first action small enough to attempt immediately. It can change without moving the finish line. If the result is unclear, let the student start with the existing task and specify it later. Mark later additions as unplanned for review.

### 2. Protect the time when starting is hardest

Use the existing scheduled heads-up with **Start now**, **Snooze 10 min** and **Skip today**. Show the result, first action and which restrictions will apply. Preserve existing schedules and let the student opt into automatic protection or choose reminder only for each new slot.

At the chosen time, apply scheduled protection under the existing desktop availability checks. Show one compact invitation, even when the main window is closed.

```text
Save a plot comparing two baselines
Open yesterday's notebook and load run 12

[ Open notebook ]     Make it smaller
Research · 25 min     Manage protection
```

- Open only the resource the student explicitly pinned, on a click. Never execute a command, run notebook cells or open a pile of tabs. If unavailable, keep the written step visible and offer to replace the shortcut.
- Without a shortcut, show **Start with this step**. Without a plan, retain **Start 10 min**. Keep the configured duration available. Avoid stopping an engaged student for a mandatory check after ten minutes.
- **Make it smaller** offers a concrete way in, such as “Write one comparison label.” Use editable, local suggestions by work type. Keep the original result visible. If the obstacle is a dependency, offer **Waiting on…** and record what would unblock it.
- If the laptop was locked or asleep, offer the missed plan once on return. Never silently impose a late session. A skip ends reminders for that slot. A snooze retains the original planned time and creates no duplicate plan.

### 3. Intervene only where the student asked for control

| Situation | Response |
| --- | --- |
| Working normally | Stay in the panel. Hide the backlog, daily target and routine halfway prompts by default for the trial. Keep time warnings optional. |
| Explicitly blocked site | Show the first action and **Return to work** immediately. Remove the counter and mandatory visual countdown. Offer **Save for later** inline. |
| Return destination unavailable | Offer the pinned resource through the desktop or suggest switching to the work window. Avoid blindly navigating back to a blocked site. |
| A useful site is missing in Closed work | Offer **Allow this site until session ends** for one reviewed hostname, only for browser restrictions. Clear the exception at expiry or release. Never override system blocks or silently edit permanent rules. |
| A distracting thought | Save it in one field, keep the draft on failure and return to the work. Review the list later by choice. |
| Repeated detours | Offer **Make it smaller** on the existing block page. Avoid an extra desktop interruption. Never escalate restrictions automatically. |
| Protection is incomplete | Name the missing capability and offer one repair link. Keep the existing Closed work setup checks. |

Keep **Finish**, **+5 min** and **Emergency Stop** accessible. Make emergency release immediate and independent of reflection. Any optional cooling-off delay belongs on a routine early exit. **Pause tracking** pauses activity sampling. It leaves the timer and restrictions in force. Explain that distinction next to the control.

### 4. Leave a useful work log

At the end, offer a single optional question, **What changed?**

```text
Save a plot comparing two baselines

[ Done ]   [ Progress ]   [ Blocked ]   [ Didn't start ]

Optional result   Run 12 reproduced the discrepancy
Next time         Check the normalization in run 13
```

One tap saves the outcome for this attempt. A later failed attempt cannot erase earlier progress. Done closes the work item and removes it from automatic restart suggestions. No mandatory writing, energy rating or modal before a break. Skipping leaves the outcome **Unknown** and editable later. Record a negative experiment as Done when it answered the planned question. For work away from the laptop, allow **Log work** directly from Today.

**Today** shows the intended result, actual result and next action. Group multiple timers under one work item. Show additional work below the main item. Put time and app history in expandable details. A day can contain substantial progress even when its main result is unfinished.

> **Wednesday · Progress**
>
> Planned to save a plot comparing two baselines. Reproduced the discrepancy in run 12.
>
> **Next** — Check the normalization in run 13.
>
> Two sessions · 45 minutes of protection

For days with no timer, keep the planned result in Today with the same one-tap choices. Don't require the student to explain a missed start.

The app records schedule decisions, session times, selected profile and explicit step changes automatically. Only the student can confirm the result. Opening a file, idle time, clicking Start or running a timer cannot establish that thinking or writing occurred. Never infer the content of research from app activity.

## Why these choices are worth testing

Start with the observable pattern of delaying work. Avoid labeling the student. The cause could be an unclear first move, an unpleasant task, an easy distraction or a real dependency. Let the student choose the help that fits the moment. Learn from the student's actual work patterns.

- [NIMH on ADHD](https://www.nimh.nih.gov/sites/default/files/documents/health/publications/adhd-2024.pdf) describes difficulties with organization, sustained effort and distraction. [NICE guidance on environmental changes](https://www.nice.org.uk/guidance/ng87/chapter/Recommendations) supports tailoring the surroundings, reducing distractions and using written instructions. Try one visible action and a quieter workspace.
- [A meta-analysis of if–then planning](https://doi.org/10.1080/10463283.2024.2334563) supports linking a situation to a specific action. “When my lab slot begins, I open run 12” gives the reminder a job.
- [Harkin and colleagues' progress-monitoring review](https://pubmed.ncbi.nlm.nih.gov/26479070/) supports recording progress toward a goal. The planning and monitoring studies cover broader populations. They do not establish which settings work for this student.
- [A randomized college ADHD study](https://pubmed.ncbi.nlm.nih.gov/33617367/) found improvements in reported study skills without corresponding GPA gains. Measure actual academic output separately from how organized the app feels.

## How to decide whether Focusdesk helps

**Try the core idea before building it.** Use the current scheduler and Research rules. Put the intended result in the task name and the first action in Tiny next steps. Leave the relevant file ready at the end of the previous session. Disable routine nudges for the test period. Use the short record below even on missed days. This tests the routine. Repeat with the actual redesign before crediting any new UI.

Run a personal trial before adding stricter controls. Pick one comparable study window per planned day. Choose one meaningful, similarly sized result and its deadline in advance. Use the same brief log for both conditions. Pair similar days by work type and available time, then flip a coin for which day in each pair uses the redesign. Start with five pairs. Keep the other day on the usual setup. Record the plan before assigning conditions and fill in the remaining fields after the deadline. Mark late completions separately so yesterday's result cannot change retroactively.

| Daily record | Example |
| --- | --- |
| Setup, work type and available time | Redesign · experiment · 90 min |
| Planned start, deadline and result | 09:30–11:00 · save comparison plot |
| Approximate first real work, reported afterward | 09:42 · loaded run 12 |
| Result by deadline and optional evidence | Done · saved comparison plot |
| Unwanted interruptions from Focusdesk | 1 · halfway reminder |

**Primary measure** — Count planned results confirmed Done by the deadline out of all planned days in each condition. Count a result once even across multiple timers. Keep skipped days and non-starts in the denominator. Report unknown outcomes separately and avoid a verdict if missing reports could erase or reverse the difference. Never turn an unanswered prompt into a claim that no work occurred.

**Secondary checks** — Compare the number of non-starts, median delay from the original plan to reported work among starts with known times, and unwanted interruptions. Record early starts as zero delay. Keep rescheduled days visible. If a task gets smaller during the session, evaluate against the original commitment.

**Decision rule** — Keep the redesign provisionally if more planned results are delivered without more unwanted interruptions. If more gets done but prompts get in the way, repeat with fewer prompts. If results tie but starts improve, repeat the trial before claiming a productivity gain. If work suffers, remove the most disruptive control and test again. Five pairs give a direction for this user, with substantial uncertainty. Check whether differences in deadlines or task difficulty explain the result.

If starts remain the bottleneck, test a real, opt-in study partner for the first ten minutes against working alone. A shared library table is enough. No camera, simulated observer or automatic sharing. If starts improve but results stall, inspect the logged blockers before adding reminders.

## Build order and checks

1. **Work log and continuity.** In `core.py` and `desk.py`, give each planned result a stable ID independent of its title. Link zero or more sessions to it. Keep scheduled time, timer state, confirmed outcome, result text and next action distinct. Preserve historical session outcomes and notes. Keep existing data readable without inventing past commitments. Test skipped slots, same-name tasks, extensions, restarts, blank edits and offline work.
2. **Start and return.** In `desk.py` and `ui.py`, use the same work item for the schedule, dashboard, panel and break restart. Resolve the current action from an explicit restart instruction, then an open step, then the task. Retire used instructions. Offer a compact Today view. Test a closed dashboard, failed protection, missing resources, a missed start and snooze across restart.
3. **Distraction controls.** In `native.py` and `extension/`, publish only the needed action and protection state. Keep private result text and local file paths on the desktop. Test Firefox and Chromium, fresh tabs, stale policies, disconnects, expired exceptions and immediate release. Verify a normal paper–editor–terminal workflow stays quiet.
4. **Run the trial.** Keep the current workflow available for comparison. Verify export and deletion cover the new records and related events. Preserve rules. Keep all records local, respect tracking exclusions and avoid adding screenshots, keystroke recording or document inspection. Run the full test suite and a live COSMIC session before release.
5. **Later, full keyboard control.** Preserve existing shortcuts and standard GTK focus behavior now. Later cover every action from launch through logging, settings and recovery using the keyboard. Test with the mouse disconnected. Defer additional dashboards and companion features until the trial identifies a need.
