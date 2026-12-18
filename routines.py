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


def breaks(day, data):
    wake, bed = awake(day, data)
    for name, pair in data['breaks'].items():
        if not name.strip() or not isinstance(pair, list) or len(pair) != 2:
            raise ValueError('Give each routine a name, start time and end time.')
        start, end = (clock(day, t) for t in pair)
        if start < wake:
            start += DAY
        if end <= wake:
            end += DAY
        if not wake <= start < end <= bed:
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


def overlaps(settings, start, minutes):
    """Check the whole automatic timer, including its part after midnight."""
    if not settings:
        return False
    end = start + dt.timedelta(minutes=minutes)
    return any(a < end and start < b for day in {start.date(), end.date()}
               for a, b, _, _ in windows(settings, day))
