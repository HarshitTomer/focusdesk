import datetime as dt
import json
import os
from pathlib import Path
import socket
import sqlite3
import time
import tempfile

RUN = Path(os.environ.get('XDG_RUNTIME_DIR', '/run/user/'+str(os.getuid()))) / 'focusdesk'
CONF = Path(os.environ.get('XDG_CONFIG_HOME', Path.home()/'.config')) / 'focusdesk'
DATA = Path(os.environ.get('XDG_DATA_HOME', Path.home()/'.local/share')) / 'focusdesk'
BASE = {'profile':'research', 'minutes':25, 'break_minutes':5, 'task':'Advance my current research task',
        'blocked_apps':['discord','com.discordapp.Discord','steam'], 'allowed_apps':['com.system76.CosmicTerm','org.gnome.Evince','code','firefox','google-chrome','chromium','brave-browser'],
        'allowed_sites':['arxiv.org','iitb.ac.in','github.com','overleaf.com'], 'excluded_sites':[],
        'schedule':[{'days':[0,1,2,3,4],'time':'09:30','task':'Advance my current research task','profile':'research'}]}

def write(path, obj):
    fd, tmp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd,'w') as f:
            json.dump(obj,f,indent=2)
        os.replace(tmp,path)
    finally:
        Path(tmp).unlink(missing_ok=True)

def read(path, default):
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return default

def config():
    c = BASE | read(CONF/'settings.json', {})
    if c['profile'] not in ('research','closed') or any(type(c[k]) is not int or not 1<=c[k]<=120 for k in ('minutes','break_minutes')):
        raise ValueError('Check the profile and durations in settings.json')
    for k in ('blocked_apps','allowed_apps','allowed_sites','excluded_sites'):
        if not isinstance(c[k],list) or not all(isinstance(s,str) and s for s in c[k]):
            raise ValueError('Expected a list of names in '+k)
    if not isinstance(c['task'],str) or not isinstance(c['schedule'],list):
        raise ValueError('Check the task and schedule fields')
    for slot in c['schedule']:
        if not isinstance(slot,dict) or not isinstance(slot.get('task',''),str) or not isinstance(slot.get('days'),list):
            raise ValueError('Invalid schedule entry')
        dt.time.fromisoformat(slot['time'])
        if slot.get('profile',c['profile']) not in ('research','closed') or not all(type(x) is int and 0<=x<7 for x in slot['days']):
            raise ValueError('Invalid schedule')
    return c

def setup():
    for path in (RUN,CONF,DATA):
        path.mkdir(parents=True,exist_ok=True, mode=0o700)
    if not (CONF/'settings.json').exists():
        write(CONF/'settings.json', BASE)
    db = sqlite3.connect(DATA/'history.sqlite')
    db.executescript("""
    CREATE TABLE IF NOT EXISTS activity (stamp INTEGER, seconds INTEGER, app TEXT, domain TEXT);
    CREATE INDEX IF NOT EXISTS activity_time ON activity(stamp);
    CREATE TABLE IF NOT EXISTS sessions (start INTEGER PRIMARY KEY, finish INTEGER, task TEXT, profile TEXT, outcome TEXT DEFAULT '', note TEXT DEFAULT '', fatigue INTEGER);
    CREATE TABLE IF NOT EXISTS slots (key TEXT PRIMARY KEY);
    """)
    return db

def guard(op='status', minutes=None):
    with socket.socket(socket.AF_UNIX) as conn:
        conn.settimeout(2)
        conn.connect('/run/focusdesk/control')
        conn.sendall(json.dumps({'op':op,'minutes':minutes}).encode()+b'\n')
        answer=json.load(conn.makefile('r'))
    if 'error' in answer:
        raise ValueError(answer['error'])
    return answer

def due(slot, now, offset):
    t = dt.time.fromisoformat(slot['time'])
    when = now + dt.timedelta(minutes=offset)
    return when.weekday() in slot['days'] and (t.hour,t.minute)==(when.hour,when.minute)

def matches(name, collection):
    return name.casefold() in {s.casefold() for s in collection}

def domain_match(host, names):
    return any(host==s or host.endswith('.'+s) for s in names)

def report(db, days=7):
    since=int(time.time())-days*86400
    apps=db.execute('SELECT app,sum(seconds) FROM activity WHERE stamp>=? GROUP BY app ORDER BY 2 DESC LIMIT 8',(since,)).fetchall()
    sites=db.execute("SELECT domain,sum(seconds) FROM activity WHERE stamp>=? AND domain!='' GROUP BY domain ORDER BY 2 DESC LIMIT 8",(since,)).fetchall()
    results=db.execute('SELECT task,outcome,note FROM sessions WHERE start>=? ORDER BY start DESC LIMIT 8',(since,)).fetchall()
    def rows(rows):
        return '\n'.join(f'{a}   {s//60}m {s%60:02d}s' for a,s in rows) or 'No samples yet'
    text='Foreground activity\n'+rows(apps)+'\n\nSites within browser time\n'+rows(sites)+'\n\nRecent sessions\n'
    text+='\n'.join(' · '.join(x for x in r if x) for r in results) or 'No sessions yet'
    energy=db.execute("SELECT count(*) FROM sessions WHERE start>=? AND fatigue=3",(since,)).fetchone()[0]
    if energy:
        text+=f'\nSessions marked drained: {energy}. Consider a longer break if this keeps recurring.'
    if days>=7 and sites:
        text+=f'\n\nReview\nDoes time on {sites[0][0]} support your current goal?'
    wins=db.execute("SELECT strftime('%H',start,'unixepoch','localtime'),count(*) FROM sessions WHERE start>=? AND outcome='Reached target' GROUP BY 1 HAVING count(*)>=3 ORDER BY 2 DESC LIMIT 1",(since,)).fetchone()
    if wins:
        text+=f'\nYou marked {wins[1]} targets reached in sessions starting around {wins[0]}:00. Try protecting that hour again.'
    return text

def timeline(db):
    start=int(dt.datetime.now().replace(hour=0,minute=0,second=0,microsecond=0).timestamp())
    rows=db.execute('SELECT stamp,seconds,app,domain FROM activity WHERE stamp>=? ORDER BY stamp',(start,))
    spans=[]
    for stamp,sec,app,site in rows:
        label=app+(' · '+site if site else '')
        if spans and spans[-1][2]==label and abs(spans[-1][1]-stamp)<=2:
            spans[-1][1]=stamp+sec
        else:
            spans.append([stamp,stamp+sec,label])
    def clock(ts):
        return dt.datetime.fromtimestamp(ts).strftime('%H:%M')
    return '\n'.join(f'{clock(a)}–{clock(b)}   {label}' for a,b,label in reversed(spans)) or 'Your timeline will appear as you use the laptop.'
