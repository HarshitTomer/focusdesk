"""A routine belongs to the date you wake up, even with a post-midnight bedtime."""
import datetime as dt

DAY = dt.timedelta(days=1)
DEFAULT_BREAKS = {
    'Morning routine': ('07:30', '08:00'),
    'Breakfast': ('08:00', '08:30'),
    'Lunch': ('12:30', '14:00'),
    'Snacks': ('17:00', '17:30'),
    'Dinner': ('20:00', '20:45'),
    'Wind down': ('23:30', '00:00'),
}


class RoutineConflictError(ValueError):
    """Cross-day routine validation failure identifying conflicting profile keys."""

    def __init__(self, message, keys):
        super().__init__(message)
        self.keys = tuple(keys)


def _profile_key(settings, day):
    if day.isoformat() in settings:
        return day.isoformat()
    if day.weekday() >= 5 and 'weekend' in settings:
        return 'weekend'
    return 'usual'


def initial(meals):
    return {'wake': '07:30', 'bed': '00:00',
            'breaks': {name: span for name, span in meals.items() if span}}


def profile(settings, day):
    return settings[_profile_key(settings, day)]


def clock(day, value):
    try:
        return dt.datetime.combine(day, dt.datetime.strptime(value, '%H:%M').time())
    except (TypeError, ValueError):
        raise ValueError('Use 24-hour times such as 07:30 or 23:00.') from None


def awake(day, data):
    wake, bed = clock(day, data['wake']), clock(day, data['bed'])
    if wake == bed:
        raise ValueError('Wake-up and bedtime must be different.')
    return wake, bed + DAY if bed < wake else bed


def _span(day, wake, bed, name, pair):
    if not name.strip() or not isinstance(pair, list) or len(pair) != 2:
        raise ValueError('Give each routine a name, start time and end time.')
    start, end = (clock(day, t) for t in pair)
    if start < wake:
        start += DAY
    if end <= wake:
        end += DAY
    return start, end, wake <= start < end <= bed


def breaks(day, data):
    wake, bed = awake(day, data)
    for name, pair in data['breaks'].items():
        start, end, valid = _span(day, wake, bed, name, pair)
        if not valid:
            raise ValueError(f'{name} must start and finish between wake-up and bedtime.')
        yield start, end, name


def validate(settings):
    if not isinstance(settings, dict):
        raise ValueError('Check daily routine settings.')
    if not settings:
        return
    if 'usual' not in settings:
        raise ValueError('Set your usual hours first.')
    for key, data in settings.items():
        if not isinstance(data, dict) or not isinstance(data.get('breaks'), dict) or not {'wake', 'bed'} <= data.keys():
            raise ValueError('Check your daily routine times.')
        day = dt.date(2025, 1, 6) if key in ('usual', 'weekend') else dt.date.fromisoformat(key)
        spans = sorted(breaks(day, data))
        for first, second in zip(spans, spans[1:]):
            if first[1] > second[0]:
                raise ValueError(f'{first[2]} and {second[2]} overlap. Adjust one of the times.')
        if key in ('usual', 'weekend'):
            other = 'weekend' if key == 'usual' else 'usual'
            pairs = [(key, other if other in settings else key)]
        else:
            pairs = [(_profile_key(settings, day - DAY), key), (key, _profile_key(settings, day + DAY))]
        for current_key, following_key in pairs:
            if awake(day, settings[current_key])[1] >= clock(day+DAY, settings[following_key]['wake']):
                raise RoutineConflictError('Bedtime must come before the following wake-up.',
                                           (current_key, following_key))


def windows(settings, day):
    """Yield full intervals touching this calendar day with their routine dates."""
    if not settings:
        return
    midnight = dt.datetime.combine(day, dt.time())
    for owner in (day-DAY, day):
        data = profile(settings, owner)
        _, bed = awake(owner, data)
        next_wake = clock(owner+DAY, profile(settings, owner+DAY)['wake'])
        for a, b, name in [*breaks(owner, data), (bed, next_wake, 'Sleep')]:
            if a < midnight+DAY and b > midnight:
                yield a, b, name, owner


def quiet_at(settings, when):
    return next((name for start, end, name, _ in windows(settings, when.date())
                 if start <= when < end), None)


def _format_delta(delta):
    hours, rem = divmod(int(delta.total_seconds() // 60), 60)
    return f'{hours}h {rem:02d}m' if hours and rem else (f'{hours}h' if hours else f'{rem}m')


def _fit_group(group, low, high, *, from_end=False, blocker=None):
    if not group:
        return []
    needed = sum((e - s for s, e, _ in group), dt.timedelta())
    available = high - low
    if needed > available:
        names = ', '.join(name for _, _, name in group)
        where, edge, hint = (
            (f'after {blocker[2]} ({blocker[1]:%H:%M})', f'until {high:%H:%M}', 'move bedtime later')
            if from_end else
            (f'before {blocker[2]} ({blocker[0]:%H:%M})', f'from {low:%H:%M}', 'wake up earlier')
        )
        raise ValueError(f'Cannot fit {names} {where}: need {_format_delta(needed)}, '
                         f'only {_format_delta(available)} free {edge}. '
                         f'Shorten or turn off a break, move {blocker[2]}, or {hint}.')
    # Keep gaps within the group unless the nearest fixed break prevents it.
    delta = high - group[-1][1] if from_end else low - group[0][0]
    if group[-1][1] - group[0][0] <= available:
        return [(s + delta, e + delta, name) for s, e, name in group]
    cursor = high - needed if from_end else low
    packed = []
    for s, e, name in group:
        packed.append((cursor, cursor + (e - s), name))
        cursor += e - s
    return packed


def plan_break_shifts(day, old_data, new_data):
    """Propose minimal break moves for tightened wake/bed without moving valid fixed breaks."""
    if not new_data.get('breaks'):
        return None
    old_wake, old_bed = awake(day, old_data)
    raw_wake, raw_bed = awake(day, new_data)
    # Align the two awake windows even when wake-up moves across midnight.
    shift = max((-DAY, dt.timedelta(), DAY),
                key=lambda d: (max(dt.timedelta(), min(old_bed, raw_bed + d) - max(old_wake, raw_wake + d)), -abs(d)))
    new_wake, new_bed = raw_wake + shift, raw_bed + shift
    if new_wake <= old_wake and new_bed >= old_bed:
        return None
    items = []
    for name, pair in new_data['breaks'].items():
        start, end, valid = _span(day + shift, new_wake, new_bed, name, pair)
        if not valid:
            start, end, valid = _span(day, old_wake, old_bed, name, pair)
        if not valid:
            return None
        items.append((start, end, name))
    items.sort()
    for first, second in zip(items, items[1:]):
        if first[1] > second[0]:
            raise ValueError(f'{first[2]} and {second[2]} overlap. Adjust one of the times.')
    early = [item for item in items if item[0] < new_wake]
    late = [item for item in items if item[0] >= new_wake and item[1] > new_bed]
    fixed = [item for item in items if new_wake <= item[0] and item[1] <= new_bed]
    if not early and not late:
        return None
    total = sum((e - s for s, e, _ in items), dt.timedelta())
    window = new_bed - new_wake
    if total > window:
        raise ValueError(f'Active breaks need {_format_delta(total)}, but wake-up to bedtime is only '
                         f'{_format_delta(window)}. Shorten or turn off a break, or keep a wider awake window.')
    late_need = sum((e - s for s, e, _ in late), dt.timedelta())
    moved_early = _fit_group(early, new_wake, fixed[0][0] if fixed else new_bed - late_need,
                             blocker=fixed[0] if fixed else None)
    moved_late = _fit_group(late, fixed[-1][1] if fixed else (moved_early[-1][1] if moved_early else new_wake),
                            new_bed, from_end=True, blocker=fixed[-1] if fixed else None)
    changes, unchanged, updated = [], [], dict(new_data['breaks'])
    for (old_s, old_e, name), (new_s, new_e, _) in zip(items, moved_early + fixed + moved_late):
        if (old_s, old_e) == (new_s, new_e):
            unchanged.append(name)
        else:
            old_pair, new_pair = [f'{old_s:%H:%M}', f'{old_e:%H:%M}'], [f'{new_s:%H:%M}', f'{new_e:%H:%M}']
            changes.append({'name': name, 'old': old_pair, 'new': new_pair})
            updated[name] = new_pair
    return {'old_wake': old_data['wake'], 'old_bed': old_data['bed'],
            'new_wake': new_data['wake'], 'new_bed': new_data['bed'],
            'changes': changes, 'unchanged': unchanged, 'breaks': updated}


def exceptions(settings, now=None):
    """Return dated override summaries sorted today/upcoming, then most recent past."""
    if not isinstance(settings, dict):
        return []
    now = now or dt.datetime.now()
    today = now.date()
    items = []
    for key, data in settings.items():
        if key in ('usual', 'weekend'):
            continue
        day = dt.date.fromisoformat(key)
        wake, bed = awake(day, data)
        active_until = None
        if day == today - DAY:
            until = max(bed, clock(today, profile(settings, today)['wake'])) if 'usual' in settings else bed
            active_until = until if now < until else None
        status = 'past' if day < today else ('today' if day == today else 'upcoming')
        count = len(data.get('breaks', {}))
        break_text = 'No breaks' if not count else ('1 break' if count == 1 else f'{count} breaks')
        suffix = ' (+1)' if bed.date() > wake.date() else ''
        items.append({'key': key, 'day': day, 'status': status, 'active_until': active_until,
                      'cleanable': status == 'past' and active_until is None,
                      'summary': f"{data['wake']}–{data['bed']}{suffix} · {break_text}"})
    return sorted(items, key=lambda x: (x['day'] < today,
                                        -x['day'].toordinal() if x['day'] < today else x['day'].toordinal()))


def overlaps(settings, start, minutes):
    """Check the whole automatic timer, including its part after midnight."""
    if not settings:
        return False
    end = start + dt.timedelta(minutes=minutes)
    return any(a < end and start < b for day in {start.date(), end.date()}
               for a, b, _, _ in windows(settings, day))
