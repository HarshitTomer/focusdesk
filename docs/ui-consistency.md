# Focusdesk UI consistency plan

## Changes in this pass

- Day and Tasks use a 1 px outline, 4 px status edge and 10 px corners for highlighted schedule rows. Action pills have a visible outline. Horizontal number controls round their outside corners.
- Focus, Day, Tasks and the launcher use the same booking availability calculation. Check a blocked booking, a booking with 59 seconds left, and an overnight continuation.
- Due invitations, class alerts and fixed commitments use one full-screen prompt on one display. The card fades in over 420 ms when GTK animations are enabled. A two-minute preview stays smaller. An ordinary timeout dismisses the prompt without selecting an action.

## Screen review

The ten dashboard pages share an 18 px inset and a centered content area capped at 1080 px. Resizing recomputes the compact layout after GTK finishes allocating widgets. This keeps the desktop gutters out of the minimum width when returning to a smaller window.

| Surface | Changes and checks |
| --- | --- |
| Focus and timer states | Keep Start visible on resize. Align the timer divider across all actions. Hide the empty tools panel during breaks. |
| Tasks and Day | Center action buttons vertically beside wrapped titles. Keep current status visible in text. |
| Classes, Courses and Goals | Use short weekday and date headings with a full-date tooltip. Let the action rows stack on smaller screens. The timetable retains horizontal scrolling for dense schedules. |
| Review and Settings | Align outer edges, selected navigation, first dividers and grouped controls. Check both secondary tabs in each section. |
| Launcher and reminders | Keep the launcher outline around the viewport while scrolling. Give the calendar and time picker room in the reminder editor. Hide the error row until it has text. |

### Verification

GTK renders used temporary data under Xvfb in both themes at 680 × 720 and 1280 × 800. The review included empty and populated pages, active and paused sessions, breaks, the launcher and the reminder dialog. The reminder pickers were also rendered with 1.25× text scaling and 2× GTK scaling. Text scaling only approximates fractional desktop scaling.

The targeted tests cover resize and keyboard focus, theme and contrast, picker bounds, booking actions, pause and break, overlay dismissal and interruption limits.

### Remaining native checks

On COSMIC, check the prompt on one and two monitors, including panel coverage, on-demand keyboard focus, actual fractional display scaling, disabled animations and compact mode. Check that a keyboard shortcut in another app never accepts a reminder. Verify dismissal leaves the previous app usable.

### Product check

For five ordinary workdays, note any time you have to hunt for the next action, dismiss an unwanted interruption or reconstruct where you stopped. Prioritize repeated problems that delay starting, protecting or resuming a session. Keep this observation local and optional.
