"""Long-term goals and local calendar accounting for timers and manual work."""
from collections import defaultdict
from contextlib import nullcontext
import datetime as dt
import time

import worklog


def migrate(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS goals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE COLLATE NOCASE,
            period TEXT NOT NULL,
            unit TEXT NOT NULL,
            target INTEGER NOT NULL,
            weekdays TEXT NOT NULL,
            action TEXT NOT NULL,
            reminder TEXT NOT NULL,
            automatic INTEGER NOT NULL,
            until_day TEXT NOT NULL,
            created TEXT NOT NULL,
            archived INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS timer_breaks (
            session INTEGER PRIMARY KEY, paused INTEGER NOT NULL, resumed INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS work_goal ON work_items(goal_id);
    """)


def all_goals(db):
    return worklog.rows(db, 'SELECT * FROM goals ORDER BY archived, name COLLATE NOCASE')


def get(db, gid):
    rows = worklog.rows(db, 'SELECT * FROM goals WHERE id=?', (gid,))
    return rows[0] if rows else None


def save(db, name, period, unit, target, weekdays='0123456', action='', reminder='',
         automatic=False, until_day='', gid=None, today=None, *, commit=True):
    name, action, reminder, until_day = (v.strip() for v in (name, action, reminder, until_day))
    today = today or dt.date.today()
    if not name or len(name) > 70:
        raise ValueError('Give the goal a name of up to 70 characters.')
    if period not in ('daily', 'weekly') or unit not in ('minutes', 'results'):
        raise ValueError('Choose a target type and period.')
    limit = 1440 if period == 'daily' else 10080
    if type(target) is not int or not 1 <= target <= limit:
        raise ValueError(f'Choose a target from 1 to {limit}.')
    if not weekdays or set(weekdays) - set('0123456'):
        raise ValueError('Pick at least one day.')
    if automatic and not reminder:
        raise ValueError('Choose a time for automatic protection.')
    try:
        if reminder:
            reminder = dt.datetime.strptime(reminder, '%H:%M').strftime('%H:%M')
        if until_day:
            until_day = dt.date.fromisoformat(until_day).isoformat()
    except ValueError as exc:
        raise ValueError('Use HH:MM for the time and YYYY-MM-DD for the end date.') from exc
    if until_day and until_day < today.isoformat() and gid is None:
        raise ValueError('Choose an end date today or later.')
    if db.execute('SELECT id FROM goals WHERE name=? AND id!=?', (name, gid or 0)).fetchone():
        raise ValueError('A goal with this name already exists.')
    values = (name, period, unit, target, weekdays, action, reminder, int(automatic), until_day)
    with db if commit else nullcontext():
        if gid is None:
            return db.execute("""INSERT INTO goals
                (name,period,unit,target,weekdays,action,reminder,automatic,until_day,created)
                VALUES (?,?,?,?,?,?,?,?,?,?)""", (*values, today.isoformat())).lastrowid
        db.execute("""UPDATE goals SET name=?,period=?,unit=?,target=?,weekdays=?,action=?,
                      reminder=?,automatic=?,until_day=? WHERE id=?""", (*values, gid))
        return gid


def archive(db, gid, archived=True):
    with db:
        db.execute('UPDATE goals SET archived=? WHERE id=?', (int(archived), gid))
        if archived:
            db.execute(f"""UPDATE appointments SET decision='cancelled'
                WHERE decision IN {worklog.PENDING_SQL} AND work_id IN
                (SELECT id FROM work_items WHERE source='goal reminder' AND goal_id=?)""",
                       (*worklog.PENDING_DECISIONS, gid))


def current(goal, day):
    return not goal['archived'] and (not goal['until_day'] or goal['until_day'] >= day.isoformat())


def on_day(goal, day):
    return current(goal, day) and str(day.weekday()) in goal['weekdays']


def _split_days(start, finish, bucket):
    # Local midnight boundaries also work on 23-hour and 25-hour days.
    while start < finish:
        day = dt.date.fromtimestamp(start)
        midnight = dt.datetime.combine(day + dt.timedelta(days=1), dt.time.min)
        end = min(finish, int(midnight.timestamp()))
        bucket[day] += end - start
        start = end


def pace(goal, now=None):
    """Classify a goal report row as 'Done', 'On track', or 'Behind'."""
    if goal.get('met'):
        return 'Done'
    if now is None:
        now_dt = dt.datetime.now()
    elif isinstance(now, dt.datetime):
        now_dt = now
    elif isinstance(now, dt.date):
        now_dt = dt.datetime.combine(now, dt.time.min)
    else:
        now_dt = dt.datetime.fromtimestamp(now)
    today = now_dt.date()
    if goal['period'] == 'weekly':
        monday = today - dt.timedelta(days=today.weekday())
        created = goal.get('created') or ''
        week_dates = [monday + dt.timedelta(days=i) for i in range(7)]
        due_dates = [d for d in week_dates if on_day(goal, d) and (not created or d.isoformat() >= created)]
        past_due = sum(1 for d in due_dates if d < today)
        total_due = len(due_dates)
        if total_due == 0 or past_due == 0:
            return 'On track'
        if goal['unit'] == 'results':
            expected = int(goal['required'] * past_due / total_due)
        else:
            expected = goal['required'] * past_due / total_due
        return 'On track' if goal['progress'] >= expected else 'Behind'
    if not goal.get('due'):
        return 'On track'
    if goal.get('reminder') and now_dt.strftime('%H:%M') > goal['reminder'] and goal['progress'] == 0:
        return 'Behind'
    if now_dt.hour >= 18 and goal['progress'] < goal['required']:
        return 'Behind'
    return 'On track'


def reports(db, now=None):
    """Only linked work counts. Timers contribute elapsed time, never future minutes."""
    stamp = int(time.time() if now is None else now)
    today = dt.date.fromtimestamp(stamp)
    monday = today - dt.timedelta(days=today.weekday())
    times = defaultdict(lambda: defaultdict(int))
    results = defaultdict(lambda: defaultdict(int))
    manual = defaultdict(int)
    for gid, start, finish, paused, resumed in db.execute("""
            SELECT w.goal_id, s.start, s.finish, b.paused, b.resumed
            FROM sessions s JOIN work_items w ON w.id=s.work_id
            LEFT JOIN timer_breaks b ON b.session=s.start
            WHERE w.goal_id IS NOT NULL AND coalesce(s.outcome,'') != ?
              AND s.start < ?""", ("Didn't start", stamp)):
        for begin, end in worklog.timer_intervals(db, start, finish, paused, resumed, start, stamp):
            _split_days(begin, end, times[gid])
    for gid, minutes, day, done, outcome in db.execute("""
            SELECT goal_id,manual_minutes,manual_day,done_on,outcome
            FROM work_items WHERE goal_id IS NOT NULL"""):
        if minutes and day and day <= today.isoformat() and outcome != "Didn't start":
            times[gid][dt.date.fromisoformat(day)] += minutes * 60
            manual[gid] += minutes * 60
        if outcome == 'Done' and done and done <= today.isoformat():
            results[gid][dt.date.fromisoformat(done)] += 1
    out = []
    for goal in all_goals(db):
        gid = goal['id']
        seconds, completed = times[gid], results[gid]
        def since(data, first):
            return sum(amount for day, amount in data.items() if day >= first)
        counts = seconds if goal['unit'] == 'minutes' else completed
        target = goal['target'] * (60 if goal['unit'] == 'minutes' else 1)
        daily = goal['period'] == 'daily'
        value = since(counts, today if daily else monday)
        week = []
        for i in reversed(range(7)):
            day = today - dt.timedelta(days=i)
            due = (day.isoformat() >= goal['created'] and on_day(goal, day))
            week.append(dict(day=day, seconds=seconds[day], done=completed[day], due=due,
                             met=counts[day] >= target if daily else counts[day] > 0))
        weeks = []
        for i in range(4):
            first = monday - dt.timedelta(weeks=i)
            dates = [first + dt.timedelta(days=d) for d in range(7)]
            weeks.append(dict(start=first, seconds=sum(seconds[d] for d in dates),
                              done=sum(completed[d] for d in dates)))
        entry = dict(goal, today=seconds[today], week=weeks[0]['seconds'], weeks=weeks,
                     month=since(seconds, today.replace(day=1)), total=sum(seconds.values()),
                     manual=manual[gid], done=sum(completed.values()), week_days=week,
                     progress=value, required=target, met=value >= target,
                     due=on_day(goal, today), current=current(goal, today))
        entry['pace'] = pace(entry, now=stamp)
        out.append(entry)
    return out


def pending_today(db, gid):
    """Reuse the work item created when a reminder appeared for this goal."""
    row = db.execute(f"""SELECT a.key FROM appointments a JOIN work_items w ON w.id=a.work_id
                        WHERE w.goal_id=? AND w.source='goal reminder' AND w.outcome!='Done' AND trim(w.waiting_on)=''
                        AND a.decision IN {worklog.PENDING_SQL}
                        AND date(a.planned,'unixepoch','localtime')=?
                        ORDER BY a.planned DESC LIMIT 1""",
                     (gid, *worklog.PENDING_DECISIONS, dt.date.today().isoformat())).fetchone()
    return worklog.appointment(db, row[0]) if row else None


def next_linked_tasks(db, goal_ids=None):
    """Return the next unfinished linked task per goal ID without per-card queries."""
    if goal_ids is not None and not goal_ids:
        return {}
    rows = worklog.rows(db, f"""
        SELECT w.*, MIN(CASE WHEN a.decision IN {worklog.PENDING_SQL} THEN a.due ELSE NULL END) AS next_due
        FROM work_items w
        LEFT JOIN appointments a ON a.work_id = w.id
        WHERE w.goal_id IS NOT NULL
          AND COALESCE(w.archived, 0) = 0
          AND COALESCE(w.trashed_at, 0) = 0
          AND w.outcome != 'Done'
        GROUP BY w.id
        ORDER BY
          CASE WHEN trim(w.waiting_on) = '' THEN 0 ELSE 1 END,
          CASE WHEN next_due IS NOT NULL THEN 0 ELSE 1 END,
          next_due ASC,
          CASE WHEN w.due_at > 0 THEN 0 ELSE 1 END,
          w.due_at ASC,
          w.updated DESC,
          w.id DESC
    """, (*worklog.PENDING_DECISIONS,))
    allowed = set(goal_ids) if goal_ids is not None else None
    out = {}
    for row in rows:
        gid = row['goal_id']
        if allowed is not None and gid not in allowed:
            continue
        if gid not in out:
            out[gid] = row
    return out


def planned_on(db, gid, day):
    # Skipping a planned practice must not reactivate an automatic goal reminder.
    return bool(db.execute('''SELECT 1 FROM day_blocks WHERE goal_id=? AND first_day<=?
        AND (until_day IS NULL OR until_day>?) AND kind='focus'
        AND ((weekdays='' AND first_day=?) OR instr(weekdays,?)>0) LIMIT 1''',
        (gid, day.isoformat(), day.isoformat(), day.isoformat(), str(day.weekday()))).fetchone())


def reminder_slots(db, now, *, reserve_goals=False):
    # Use the same skip, snooze, idle and conflict handling as other schedules.
    if not db.execute("SELECT 1 FROM goals WHERE archived=0 AND reminder!='' LIMIT 1").fetchone():
        return []
    slots = []
    # Long-range conflict checks reserve potential reminders even when this
    # week's target is met. Avoid recalculating all timer history per date.
    day = now.date()
    candidates = all_goals(db) if reserve_goals else reports(db, now.timestamp())
    for g in candidates:
        if not g['reminder'] or g.get('met') or not on_day(g, day):
            continue
        # A deliberate linked plan takes priority over the goal's generic reminder.
        if planned_on(db, g['id'], day):
            continue
        slots.append(dict(goal_id=g['id'], days=[int(d) for d in g['weekdays']], time=g['reminder'],
                          automatic=bool(g['automatic']), task=g['name'], action=g['action'],
                          profile='research'))
    return slots
