# Focusdesk for Pop!_OS COSMIC

Plan one result, protect time for it, and record what changed. Focusdesk connects a COSMIC panel timer, browser and app restrictions, recurring reminders, and a local work log. It runs offline. Opening a pinned web link uses your browser as usual.

**[Quick start · Your first session](docs/quick-start.md)** · [Daily guide](docs/daily-use.md)

Open **Focus**, type a task, choose a duration and press **Enter** to start. For an existing booking, click **Start** on its card.

**Set up your day** in **Day → Daily routine**. Set wake-up, bedtime and optional breaks once. Use **Sat & Sun** or **Only [date]** for a different schedule. The routine leaves room for sleep, meals and personal time in Day, Next Up and Study plan. It creates no tasks or completion prompts. Saving your first routine replaces the default planning hours and imports your existing lunch and snack times.

Open **Day** with **Alt+0** to see classes, meals, commitments, reminders and recorded focus in time order. Choose **+ Plan** in a gap to schedule a task, or **+ Plan time** for a custom time. Daily CP practice can remind you to start. Fixed commitments show a reminder at the start. Breaks reserve time quietly. Use **•••** on a routine to change one day, skip it or adjust future days.

Earlier layout previews include the [start screen](docs/previews/ready.png), [active timer](docs/previews/focus.png), [long-term goals](docs/previews/goals.png), [app controls](docs/previews/rules.png), [reminder](docs/previews/popup.png) and [blocked tab](docs/previews/blocked.png) with sample data.

**Upgrading** — End active timers first. Run `bash install.sh` from this branch, then reload the extension in each browser. Existing settings and session history are retained. The first launch adds work records to the local database. Past sessions stay in session history without assigning them guessed results.


**Planner integration.** Start with the [one prompt for Muse](PLANNER.md#one-prompt-for-muse). For a concise technical reference, see the [external AI agent guide](docs/external-agent-guide.md). See [optional REST and Tailscale setup](docs/remote-planner.md) for cloud planners such as Muse. You can separately enable [goals, courses, assessments and repeating schedules](docs/remote-planner.md#give-muse-long-term-planning-access). Read the [one-time client guide](PLANNER.md) for optional Chrome task management, or see [Trash and connected planners](docs/daily-use.md#trash-and-connected-planners) for pairing and recovery.

## Check your build

Click the version in the dashboard footer to open **Settings → Setup & version**. The setup page shows the application folder and warns if its files have changed since launch.

From the project folder, run `python3 desk.py status` to compare the running service with this checkout. After installation, `focusdesk --version` identifies the installed files and `focusdesk status` identifies the running service. If the versions match, compare the eight-character build IDs too. They are calculated from the desktop code, independent of Git and the install path. This check works offline. It does not check GitHub for newer releases.

## Set up on your laptop

1. Clone or extract the repository, open a terminal in the folder, and run `bash install.sh` as your regular user inside COSMIC. Review the scripts first if desired. The installer asks for sudo for Ubuntu packages, root-owned program files, and one system service. Suitable for a single-user laptop with systemd, COSMIC Wayland, and a normal writable `/etc/hosts`. The dashboard starts on login. The initial weekday reminder is at **09:30 in your laptop's timezone** for Research. Automatic starts are optional. Edit or remove it in **Settings → Rules & schedule → Recurring schedules** or in `~/.config/focusdesk/settings.json`.
2. Press **Super+Shift+F**. If you already had custom shortcuts, the installer preserves them. Open **COSMIC Settings → Input Devices → Keyboard → Keyboard Shortcuts → Custom**, choose an unused combination, and set the command to `/usr/local/bin/focusdesk start`. In a terminal, `focusdesk status`, `focusdesk start`, `focusdesk starter` (10m quick start), `focusdesk park "thought"`, `focusdesk stop`, `focusdesk pause`, `focusdesk resume`, and `focusdesk dashboard` are also available (`focusdesk --help` for full usage).
3. Connect the browser you use. For Flatpak Google Chrome or a native `.deb` installation of Chromium, Chrome, or Brave, open its Extensions page, enable Developer mode, choose **Load unpacked**, and select `/usr/local/lib/focusdesk/extension`. Install it in every profile you plan to use. For native Firefox, open `about:debugging#/runtime/this-firefox`, choose **Load Temporary Add-on**, and select `/usr/local/lib/focusdesk/firefox/manifest.json`. Firefox requires reloading this unsigned development extension after each browser restart. The installer detects Flatpak Google Chrome. Other sandboxed browsers are untested.
4. Open **Focusdesk** from the app launcher. Check **Settings → Setup & version** with your browser open to verify COSMIC Wayland protocols, the guard socket, and browser connections. Add **Status Area** to the COSMIC top panel if you normally hide it. The panel dot is green during focus, amber while paused and blue during breaks. Countdown text depends on the panel applet.
5. Try a one-minute session before starting your normal schedule. Set **Focus → minutes** to `1` and start a session with a YouTube tab open. Confirm the tab switches to the focus block page showing your current goal and live timer, ordinary research tabs stay usable, and the hostname resolves normally after expiry.

### When Chrome says offline

With Flatpak Google Chrome installed after Focusdesk, run `bash setup-flatpak-chrome.sh` from this folder as your desktop user. Check **Settings → Setup & version** or `focusdesk status` after a few seconds. If needed, reload Focusdesk Companion in Chrome. The Flatpak helper forwards the extension’s messages through a user-only Unix socket to the installed native host. It needs no browser filesystem override. The socket starts at login.

## Classes, timetable, attendance and tasks

Use **Ctrl+N** or **+ New task** on Focus to capture a task. **Ctrl+K** also offers **New assessment** and **New course by slot**. Press **Ctrl+K** again to replace your search. In Classes, **More…** includes **New course by slot**. Use **…** on active course and goal cards to edit them or find secondary actions. In the grid, **Shift+click** marks a class Present and preserves its note. A regular click opens details. Right-click or press Shift+F10 on a tile for attendance options. New assessment prep tasks pick up the first unfinished topic and the course resource.

Open **Classes** for your timetable and courses.

- **Timetable:** Add courses and weekly Lecture, Lab, Tutorial, or Seminar slots. Mark today’s or past occurrences **Present**, **Absent**, **Excused**, or **No class** in one tap, add extra make-up classes, or mark an entire day as a holiday.
- **Reminders and class-time quietness:** By default, Focusdesk reminds you **30 minutes** before the start of a class or a block of simultaneous/back-to-back classes, stays quiet during the rest of that block (or when your laptop is shut down), and pauses automatic study starts while scheduled classes are active. Configure this in **Settings → Rules & schedule**.
- **Courses & Progress:** Only classes marked **Present** count toward your attendance target (cancelled classes are excluded from held classes). Each course card shows how many more classes you can miss or must attend in a row to reach your target, displays **Next topic · …** visibly when an unfinished topic exists, lets you link a weekly self-study goal, and tracks syllabus topics (**Not started**, **In class**, **Reviewed**, **Mastered**) plus exams/assessments.

Open **Tasks** directly from the top bar to find plain tasks and coursework. Use **Focus → Study plan** for suggested blocks around classes. **Review → Insights** shows weekly progress and courses without logged time.

## Habits, courses and long-term goals

Open **Goals**. Choose a template for CP practice, a semester course or a daily habit. In **Day → + Plan time**, use **Link to goal** to credit practice to an existing goal. This replaces the goal reminder on planned days. You can also use **New goal**. Give it a practical first step, choose a daily or weekly target in minutes or results, and select your practice days. An optional end date includes that day. For example, plan 30 minutes of CP practice each day and 180 minutes per week for one course.

- **Start 10 min** launches a short session linked to that goal. For a more specific result, write it in Focus and select the goal under **Options ▾**. When you choose an unfinished item, its linked goal comes with it. **Edit** on an earlier work item can link all its timers to a goal.
- **Log work** (available directly on active goal cards as well as Focus) adds time outside timers, including on a past date. Enter only additional minutes. A result counts when you explicitly mark an item **Done**. Use **Mark done** for a quick result without starting a timer. Each work item counts once, even if you resume it several times.
- **History and unfinished work** shows four calendar weeks, the timer and manual totals, and the linked work log. Weeks start on Monday in local time. Each daily tile represents one of the last seven days. Green means the daily target was met, or that work was recorded on that day for a weekly goal. Daily consistency uses the current target and selected weekdays since creation.
- Time totals count elapsed timer time and manually entered minutes. They exclude breaks recorded before a five-minute extension and timers marked **Didn't start**. Timers cannot establish whether you were attentive. A timer ending never marks a result done.
- To make a goal harder to skip, choose a reminder time and enable **Start 10 min of Research automatically**. This uses the regular start, snooze and skip controls. Focusdesk checks whether the target has already been met. Locked, idle or busy periods delay the prompt and never trigger a late automatic start. Other schedules stay independent.
- **Edit → Archive** retires a goal and its reminders while keeping its work log. Visit **Past goals** to restore it. If a goal ended, update its end date to make it current again.

## One work session

On **Focus**, the task field, presets (**10** one-shot, **25**, **60**), duration spinner, mode selector and **Start** stay visible at the top without expanding a drawer. Typing a title and pressing **Enter** starts immediately; leaving it blank shows **Start untitled** and never renames saved work. Open **Options ▾** for 120/240/360 presets, saving your default duration, break length, linked goal and browser options. With untouched blank input and a single current eligible booking, **Ctrl+Enter** starts the remaining minutes of that occurrence (and during a booking, typing different work shows **Start mine anyway** or **Move booking** inline). Otherwise **Ctrl+Enter** starts the visible form. **Ctrl+Shift+Enter** starts **Next Up** only when not blocked by an active booking.

Expand **Next Up** to see up to three ready items. Drag a row by its handle to reorder the queue. With a handle focused, **Alt+Up** and **Alt+Down** move the item one place. **Ctrl+Shift+Enter**, **Start Next Up** in the panel, **Ctrl+K → Start Next Up**, and `focusdesk next` start the first ready item. Suggested timers can shorten to fit the remaining minutes on a linked daily goal, an approaching deadline or a free window before a reminder or class. Focusdesk reserves ten minutes for travel to class. During sleep, meals or a personal break, choose **Start anyway** or use the same Next Up shortcut. This leaves the routine unchanged. Classes, fixed commitments and short gaps before reminders still restrict Next Up. Adjust sleep, meals and custom breaks in **Day → Daily routine**. Automatic timers that would overlap those windows stay in the log. Next Up explains when it shortens a suggestion. **Super+Shift+F** starts or resumes your own selection.

The panel dot is green during focus, amber while paused and blue during breaks. If your panel hides the countdown label, open the menu to see the time or enable **Floating timer during focus and breaks**. The floating bar shows the task and remaining time. Click the time to open Focusdesk, use Pause or Resume to control focus, end a break with **End break**, or click × to hide the bar.

The centered start card shows your task, next step, duration and mode. Click its action or **×** to dismiss it. On Wayland, the current app keeps keyboard focus until you focus the prompt. Due reminders, class alerts and fixed commitments fill one screen with a brief fade. Turn off **Full-screen reminders and centered timer alerts** in Rules for compact notices. The fade respects the desktop animation setting.

1. In **Focus**, name a result such as “Save a comparison plot.” Optionally add a first action such as “Load run 12.” Click **Research** or **Closed work** on the card. Focusdesk remembers the mode you chose. Choose **10** for a one-shot timer, **25**, **60**, or enter 1–360 minutes beside **min**. **Options ▾** contains longer presets, the saved default, break length and linked goal. Leave the title blank for **Start untitled**.
2. Click **Set reminder** and choose a preset, or pick a date and type or select a time. Open the same dialog to reschedule or clear it. Reminders and deadlines use the same calendar and time controls, with **Clear** available for optional fields. Manage pinned files, folders and links in **Tasks → ••• → Edit task**. Enable **Open workspace on manual start** there to open them with the timer.
3. **I’ve started** records the first confirmed start. **Stuck?** opens the smaller-step entry directly (with **Waiting on…** beside it) to shrink the step or record a blocker. **Step done** moves to the next unfinished checklist step, and **Save for later** captures a thought from the desktop or a blocked tab.
4. Choose **Finish** to save elapsed time. If you finish or the timer expires before ten active minutes, you return to Focus with optional result buttons and **Take a break**. Pauses do not count. Sessions of ten active minutes or longer start a break. On **Break**, **Done**, **Progress** and **Blocked** are optional in one row (with a single-line next step cue), while extra notes, topics, reminders and corrections sit under **Details**. Rest suppresses repeated suggestions; use **Choose another** (**Ctrl+K**) to pick work or **End break** immediately from Focus, the popup, the panel, the floating timer or **Ctrl+K**. Every fourth qualifying session of the day starts a longer break. Only completed sessions with at least ten minutes of focus count, excluding attempts already marked **Didn't start**. A timer never marks the task Done.
5. **Today’s log** separates **Unresolved plans** from **Actual work** grouped by work item. Use **Continue** to resume an existing item and **Log work** for work without a timer, including paper or whiteboard work. Edit results under Today’s log or **Review → Insights**.

**Switch task** saves the elapsed time, lets you pick or create another task, and offers an optional **When I return…** checkpoint field. Creating a new task during a switch waits until guard acquisition succeeds so a failed switch leaves no orphan task. Keep the remaining time or choose a new duration. Editing a selected title on Focus renames that same task only when intentionally bound and unchanged; concurrent edits trigger **Task changed · Review**. Choose **New task** to start a separate one.

Focusdesk saves unfinished Focus drafts locally when you type. Switch tasks or choose **New task** to set one aside. Choose a draft to restore or discard it. Drafts older than seven days are removed when the draft list refreshes. **Tasks → ••• → Archive** removes a task from suggestions and cancels its reminders. Search **Tasks → Archived** to restore it without scheduling another start.

Use **Undo** or **Ctrl+Z** outside text fields to reverse the latest supported edit, including task completion, attendance and reminder removal. The undo is available in the current dashboard session. **Delete History** is permanent.

Use **Make task** beside a saved thought to add a course, deadline or first step. Cancelling keeps the thought open. Saving the task marks the thought handled.

**Pause focus** (Ctrl+Space in Focusdesk) freezes the countdown and releases app, browser and system blocking. **Resume focus** restores protection for the remaining seconds. Both actions are also available from the panel and as `focusdesk pause-focus` and `focusdesk resume-focus`. Pauses survive a restart and are excluded from time totals.

In **Closed work**, switching to a restricted app pauses focus and opens a prompt even with quiet popups enabled. Click **Return to work** to resume or **Stay paused** to dismiss. You can also click the thought field, type a note and press **Enter** to save it or **Ctrl+Enter** to save it and resume. **Adjust** opens Focusdesk.

**Pause tracking** (`focusdesk pause` and `focusdesk resume`) stops foreground activity sampling. Timers and restrictions continue, and explicit saves, sessions and restriction events are still recorded. **End early** has a configurable delay. **Emergency Stop** releases protection immediately without a reflection form.

## Protection and schedules

Use **Settings → Rules & schedule** or edit `~/.config/focusdesk/settings.json`. Settings reload automatically.

At focus entry, Focusdesk minimizes restricted COSMIC windows and redirects blocked browser tabs, including background tabs. Save unsent work in those tabs before starting. For text you cannot save on the site, click the Companion toolbar icon and paste a copy into **Temporary draft**. Keep that tab open in the same window. Closing, reloading or discarding it can lose the copy. The entry sweep does not count as a detour. After focus ends or while paused, **Back to previous page** uses browser history on request. The companion never reads form fields or saves the original URL. Only text you paste into the draft is held on that page. Browser history and site behavior determine whether edits survive.

- **Research** applies the system hostnames in `/etc/focusdesk/domains` (initially YouTube-related names, editable via `sudoedit /etc/focusdesk/domains`), redirects browser-level `blocked_sites` and minimizes `blocked_apps`.
- In **Open apps**, click **Block in Research** beside the app you want to minimize. Clicking the highlighted button removes that rule. For a tray-only app, open its window first or add its app ID under **Site restrictions, app rules and privacy → Research · blocked apps**. Rules take effect during a focus timer.
- **Closed work** requires browser and COSMIC window access. It permits `allowed_sites` and `allowed_apps`. On a blocked page, **Need this site for work?** lets you review an exact hostname and open its HTTPS homepage. The exception applies in that extension instance until the session ends or the extension restarts. It never overrides system domains or changes permanent settings.
- **Return to work** switches to the last eligible work tab in that window when available. If it is gone or blocked, the page suggests switching windows. The extension keeps only tab IDs and blocked hostnames in memory for this purpose. The pinned resource and result notes stay on the desktop.
- Recurring slots support weekdays, local `HH:MM`, profile, task, first action, pinned resource and automatic or reminder-only behavior. On a fresh install the 09:30 weekday slot is a reminder. Existing slots without `automatic` retain automatic protection. Skipping a reminder leaves the underlying task available. The heads-up offers start, snooze or skip. Snoozes survive restarts. Missed starts prompt once when available instead of imposing a late timer.
- **Quiet popups** is on by default. The dashboard shows routine confirmations inline. Schedules, protection warnings and timer transitions still appear when needed. Simultaneous reminders share one popup. **View all** opens Today’s log with pending items first. The popup leaves keyboard focus in the app you are using.
- Use **Settings → Rules & schedule → Preview popup** to try a reminder without starting a timer. Expand **Timer behavior and alerts** to adjust halfway, wind-down and rapid-switch alerts. These are off on fresh setups. Select **Save preferences** to apply changes.

## Review and privacy

**Review → Insights** shows results and the work log for today, seven days or thirty days. The scheduled summary counts unique work items due in the period, including skipped plans. Unknown outcomes remain visible. Median delay uses confirmed starts only, measured from the first due time in the period. Snoozing preserves that time. This is a current progress view. For a deadline-based personal comparison, use **Compare study days**.

Timer history, app and site breakdowns, editable session logs and energy ratings remain available. **Review → Timeline** groups activity and lets you relabel a recent idle period as paper or whiteboard work.

Data stays in `~/.local/share/focusdesk/history.sqlite`. **Export JSON** includes courses, timetables, attendance logs, syllabus progress, assessments, goals, manual durations, work records, pinned paths and links, schedules for recorded attempts, thoughts, steps, events, up to 10,000 recent sessions and 50,000 activity samples. Treat it as private. **Delete History** clears logs, attendance, assessments, tasks, goals and their reminders, when no timer or break is active. Recurring schedules, settings, processed slot keys and your class timetable definitions are preserved.

## Compare study days

Expand **First steps, resources and day notes** to attach an action, link or folder, course, goal and short note to each day. The note stays in the local comparison and history export.

Open **Review → Insights → Compare study days → Plan two days**. Pick two similar tasks on separate future dates and choose the same starting time and available minutes. Saving randomly assigns one date to your usual routine and the other to a Focusdesk reminder. Both appear in Today’s log on their respective dates. Choose a time outside existing automatic sessions if you want an uninterrupted comparison. Existing schedules stay enabled.

After each deadline, use **Report result** in the comparison. Enter what you achieved by the deadline, optionally adding the delay before you started and any unwanted interruptions from the app. Enter zero when you know it was zero. Leave unknown values blank. You can also fill in a blank work log from the report. Later edits to your work log won't rewrite that report.

The comparison includes all pairs whose two deadlines have passed, independently of the history time filter. Skipped and unreported days stay in the totals. The comparison and reports are local and included in export and deletion. See the [original comparison design](PHASE_HISTORY.md) for background.

## Recovery, verification, and removal

- **Release now:** use **Emergency Stop** in the dashboard/panel or run `focusdesk release`. The root guard service independently releases its owned `/etc/hosts` entries at expiry or when stopped.
- **Admin recovery:** `sudo systemctl stop focusdesk-guard.service`. Its cleanup removes only Focusdesk-tagged hosts lines. If needed, run `sudo /usr/bin/python3 -I /usr/local/lib/focusdesk/guard.py clean` and restart with `sudo systemctl start focusdesk-guard.service`.
- **Diagnostics:** check **Settings → Setup & version**, or run `focusdesk status`, `systemctl --user status focusdesk`, `systemctl status focusdesk-guard`, and `journalctl --user -u focusdesk -b`.
- **Tests:** run `python3 -m unittest discover -s tests -v` in a graphical session. Browser logic tests use JavaScriptCore 6.0 when available and simulate extension APIs.
- **Uninstall:** run `bash uninstall.sh` from the repository folder. Remove the browser extension and keyboard shortcut in their settings. Personal history and settings are retained until deleted.
