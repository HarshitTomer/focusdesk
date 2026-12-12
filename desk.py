#!/usr/bin/python3
import datetime as dt
import fcntl
import os
import select
import socket
import subprocess
import sys
import time
from pathlib import Path
import gi
gi.require_version('Gtk','3.0')
from gi.repository import Gtk, GLib, Gdk, Gio
import cairo
from core import BASE, CONF, DATA, RUN, config, due, guard, matches, read, report, timeline, setup, write
from cosmic import Desktop

def button(text, fn):
    w=Gtk.Button(label=text)
    w.connect('clicked',lambda _:fn())
    return w

def overlay(title, message, actions=(), duration=6):
    w=Gtk.Window(title='Focusdesk')
    w.set_decorated(False)
    w.set_keep_above(True)
    try:
        gi.require_version('GtkLayerShell','0.1')
        from gi.repository import GtkLayerShell as Layer
        if Layer.is_supported():
            Layer.init_for_window(w)
            Layer.set_layer(w,Layer.Layer.OVERLAY)
            Layer.set_keyboard_mode(w,Layer.KeyboardMode.NONE)
    except (ValueError,ImportError):
        pass
    box=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=12)
    box.set_border_width(26)
    w.add(box)
    head=Gtk.Label()
    head.set_markup('<span size="xx-large" weight="bold">'+GLib.markup_escape_text(title)+'</span>')
    box.pack_start(head,False,False,0)
    body=Gtk.Label(label=message,wrap=True,max_width_chars=54)
    box.pack_start(body,False,False,0)
    row=Gtk.Box(spacing=8)
    box.pack_start(row,False,False,0)
    for caption,fn in actions:
        def click(fn=fn):
            w.destroy()
            fn()
        row.pack_start(button(caption,click),True,True,0)
    w.show_all()
    GLib.timeout_add_seconds(duration,lambda:(w.destroy(),False)[1])
    return w

class App:
    def __init__(self):
        self.db=setup()
        self.lock=open(RUN/'app.lock','a')
        fcntl.flock(self.lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        try:
            self.cfg=config()
        except (ValueError,KeyError,TypeError,OSError):
            self.cfg=BASE | {'schedule':[]}
            overlay('Invalid settings', 'Fix settings.json. Automatic starts are paused until a valid edit is saved.')
        self.cfgstamp=(CONF/'settings.json').stat().st_mtime_ns
        self.state=read(DATA/'session.json',{})
        self.settings=read(CONF/'preferences.json',{})
        self.desktop=None
        self.window=None
        self.unbroken=0
        self.last_sample=time.time()
        self.last_tick=time.time()
        self.previous_day=''
        self.guard_ok=self.state.get('phase')=='focus'
        self.last_guard=0
        self.last_icon=None
        self.tray=None
        self.degraded=False
        self.cmd=socket.socket(socket.AF_UNIX,socket.SOCK_DGRAM)
        (RUN/'command').unlink(missing_ok=True)
        self.cmd.bind(str(RUN/'command'))
        self.cmd.setblocking(False)
        self.style()
        self.panel()
        self.publish()
        self.observe()
        GLib.timeout_add(500,self.tick)

    def style(self):
        css=Gtk.CssProvider()
        css.load_from_data(b'window {background:#182824;color:#ebf4ea} button {padding:5px 10px} label {color:#ebf4ea}')
        Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(),css,Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

    def panel(self):
        gi.require_version('AyatanaAppIndicator3','0.1')
        from gi.repository import AyatanaAppIndicator3 as AI
        self.tray=AI.Indicator.new('focusdesk','appointment-soon',AI.IndicatorCategory.APPLICATION_STATUS)
        menu=Gtk.Menu()
        for caption,fn in [('Open focus dashboard',self.dashboard),('Start focus',self.start),('Emergency stop',self.stop)]:
            item=Gtk.MenuItem(label=caption)
            item.connect('activate',lambda _,fn=fn:fn())
            menu.append(item)
        menu.show_all()
        self.tray.set_menu(menu)
        self.tray.set_status(AI.IndicatorStatus.ACTIVE)

    def icon(self,phase,sec):
        key=(phase,sec)
        if key==self.last_icon:
            return
        self.last_icon=key
        label=f'{sec//60:02d}:{sec%60:02d}'
        if phase=='ready':
            self.tray.set_icon_full('appointment-soon','Focusdesk ready')
            self.tray.set_label('','')
            return
        # COSMIC status area renders icons even when it ignores indicator labels.
        path=RUN/f'{phase}-{sec}.png'
        if not path.exists():
            img=cairo.ImageSurface(cairo.FORMAT_ARGB32,64,64)
            c=cairo.Context(img)
            c.set_source_rgb(*((0.18,0.66,0.49) if phase=='focus' else (0.22,0.42,0.7)))
            c.paint()
            c.set_source_rgb(1,1,1)
            c.select_font_face('monospace',cairo.FONT_SLANT_NORMAL,cairo.FONT_WEIGHT_BOLD)
            c.set_font_size(32)
            for y,t in [(29,str(sec//60).zfill(2)),(59,str(sec%60).zfill(2))]:
                c.move_to((64-c.text_extents(t).width)/2,y)
                c.show_text(t)
            img.write_to_png(str(path))
        self.tray.set_icon_full(str(path),phase+' '+label)
        self.tray.set_label(label,'00:00')

    def observe(self):
        try:
            self.desktop=Desktop()
            def pump(*_):
                try:
                    self.desktop.read()
                    return True
                except (ValueError,OSError):
                    self.desktop.sock.close()
                    self.desktop=None
                    GLib.timeout_add_seconds(5,self.observe)
                    return False
            GLib.io_add_watch(self.desktop.sock.fileno(),GLib.IO_IN|GLib.IO_HUP,pump)
        except (KeyError,OSError):
            GLib.timeout_add_seconds(5,self.observe)
        return False

    def save(self):
        write(DATA/'session.json',self.state)
        self.publish()

    def publish(self):
        snap={'profile':'off','end':0,'domains':[],'allowed_sites':self.cfg['allowed_sites'],
              'excluded_sites':self.cfg['excluded_sites'],'paused':self.settings.get('paused',False)}
        if self.state.get('phase')=='focus':
            snap.update({k:self.state[k] for k in ('profile','end','domains')})
        write(RUN/'web.json',snap)

    def clients(self):
        now=time.time()
        rows=[]
        for f in RUN.glob('browser-*'):
            try:
                b=read(f,{})
                if 0<=now-b.get('at',0)<8:
                    rows.append(b)
            except (ValueError,OSError):
                pass
        return rows

    def start(self,slot=None):
        if getattr(self,'starting',False):
            return
        if self.state.get('phase')=='focus':
            overlay('Focus is active',self.state['task'])
            return
        slot=slot or {}
        profile=slot.get('profile',self.cfg['profile'])
        if profile=='closed' and not (self.desktop and self.desktop.ready and self.desktop.can_minimize and self.clients()):
            overlay('Closed work needs setup','Connect the browser extension and enable COSMIC window access first.')
            return
        self.starting=True
        w=overlay('Entering focus','Applying the '+profile+' profile…',duration=4)
        def apply():
            try:
                reply=guard('start',self.cfg['minutes'])
                now=int(time.time())
                task=slot.get('task',self.cfg['task'])
                self.state=dict(phase='focus',start=now,end=reply['end'],profile=profile,domains=reply['domains'],task=task,extended=False)
                self.db.execute('INSERT OR REPLACE INTO sessions(start,finish,task,profile) VALUES(?,?,?,?)',(now,reply['end'],task,profile))
                self.db.commit()
                self.guard_ok=True
                self.save()
                previous=self.db.execute("SELECT note FROM sessions WHERE start<? AND task=? AND note!='' ORDER BY start DESC LIMIT 1",(now,task)).fetchone()
                msg=task+ ('\nNext step: '+previous[0] if previous else '')
                if not self.clients():
                    msg+='\nBrowser extension offline. Only exact system host rules apply to websites.'
                if not self.desktop or not self.desktop.can_minimize:
                    msg+='\nApp restrictions unavailable.'
                overlay('Focus started',msg)
            except (OSError,ValueError) as e:
                overlay('Focus could not start',str(e))
            finally:
                self.starting=False
                w.destroy()
            return False
        GLib.idle_add(apply)

    def stop(self):
        try:
            guard('stop')
        except (OSError,ValueError) as e:
            overlay('Check the blocking service',str(e))
            return
        if self.state.get('phase')=='focus':
            self.db.execute('UPDATE sessions SET finish=? WHERE start=?',(int(time.time()),self.state['start']))
            self.db.commit()
        self.state={}
        self.save()
        overlay('Session ended','Your focus rules have been released.')

    def rest(self,now):
        n=self.db.execute("SELECT count(*) FROM sessions WHERE date(start,'unixepoch','localtime')=date('now','localtime')").fetchone()[0]
        minutes=self.cfg['break_minutes']*(3 if n and n%4==0 else 1)
        self.state.update(phase='break',end=int(now)+minutes*60)
        self.save()
        actions=[('Record progress',self.dashboard)]
        if not self.state.get('extended'):
            actions.append(('Finish step · 5 min',self.extend))
        overlay('Time for a break',f'Step away for {minutes} minutes. You can leave a note for when you return.',actions,18)

    def extend(self):
        if self.state.get('phase')!='break' or self.state.get('extended'):
            return
        try:
            reply=guard('start',5)
        except (OSError,ValueError) as e:
            overlay('Extension unavailable',str(e))
            return
        self.state.update(phase='focus',end=reply['end'],extended=True,domains=reply['domains'])
        self.db.execute('UPDATE sessions SET finish=? WHERE start=?',(reply['end'],self.state['start']))
        self.db.commit()
        self.save()

    def sample(self,now):
        delta=int(now-self.last_sample)
        if delta<5 and delta>=0:
            return
        self.last_sample=now
        if self.settings.get('paused') or not 1<=delta<=12 or not self.desktop:
            self.unbroken=0
            return
        app=self.desktop.app
        if self.desktop.idle:
            app='Idle'
            self.unbroken=0
        elif app:
            self.unbroken+=delta
        if not app:
            return
        host=''
        for b in sorted(self.clients(),key=lambda r:r['at'],reverse=True):
            family=b.get('family')
            names=('firefox','librewolf','zen') if family=='firefox' else ('chrome','chromium','brave','vivaldi','edge')
            if b.get('host') and any(n in app.lower() for n in names):
                host=b['host']
                break
        self.db.execute('INSERT INTO activity VALUES(?,?,?,?)',(int(now)-delta,delta,app,host))
        self.db.commit()
        if self.unbroken>=3600 and not self.state.get('phase'):
            overlay('A moment away','You have been active for about an hour. Stand up or look into the distance.')
            self.unbroken=0

    def slot_key(self,day,i):
        return day.isoformat()+'/'+str(i)

    def skip(self,key):
        self.db.execute('INSERT OR IGNORE INTO slots VALUES(?)',(key,))
        self.db.commit()

    def schedule(self,now,gap):
        minute=now.strftime('%Y-%m-%d %H:%M')
        if minute==self.previous_day:
            return
        self.previous_day=minute
        for i,slot in enumerate(self.cfg['schedule']):
            for offset in (2,0):
                if not due(slot,now,offset):
                    continue
                key=self.slot_key((now+dt.timedelta(minutes=offset)).date(),i)
                if self.db.execute('SELECT 1 FROM slots WHERE key=?',(key,)).fetchone():
                    continue
                if offset:
                    if not self.state.get('phase'):
                        overlay('Focus in two minutes',slot.get('task',self.cfg['task']),[('Skip today',lambda k=key:self.skip(k))],20)
                else:
                    self.skip(key)
                    if gap<15 and not self.state.get('phase') and self.desktop and not self.desktop.idle and not locked():
                        self.start(slot)
                    break

    def step(self):
        now=time.time()
        gap=now-self.last_tick
        self.last_tick=now
        stamp=(CONF/'settings.json').stat().st_mtime_ns
        if stamp!=self.cfgstamp:
            self.cfgstamp=stamp
            try:
                self.cfg=config()
                self.publish()
            except (TypeError,KeyError,ValueError) as e:
                overlay('Settings need attention',str(e))
        try:
            cmd=self.cmd.recv(128).decode()
            if cmd in ('dashboard','start','stop'):
                getattr(self,cmd)()
        except BlockingIOError:
            pass
        phase=self.state.get('phase','ready')
        end=self.state.get('end',0)
        if phase=='focus' and (now-self.last_guard>=4 or now>=end):
            self.last_guard=now
            try:
                s=guard()
                self.guard_ok=True
                if not s['end']:
                    if now>=end:
                        self.rest(now) if now-end<120 else self.clear()
                    else:
                        self.clear()
                        overlay('Focus stopped','System rules were released.')
            except (OSError,ValueError):
                if self.guard_ok:
                    overlay('Blocking service unavailable','Check Focusdesk in the panel. System rules may still need recovery.')
                self.guard_ok=False
                if now>=end:
                    self.clear()
        elif phase=='break' and now>=end:
            self.clear()
            if now-end<120:
                overlay('Break complete','Ready for the next step?',[('Start focus',self.start)])
        if self.state.get('phase')=='focus' and self.state['profile']=='closed':
            missing=not (self.desktop and self.desktop.can_minimize and self.clients())
            if missing and not self.degraded:
                overlay('Closed work coverage reduced','Reconnect the browser companion or COSMIC desktop. The system hostname block is still timed.')
            self.degraded=missing
        else:
            self.degraded=False
        if self.state.get('phase')=='focus' and self.desktop and now<self.state['end']:
            app=self.desktop.app
            denied=matches(app,self.cfg['blocked_apps'])
            if self.state['profile']=='closed':
                denied=not matches(app,self.cfg['allowed_apps'])
            if app and denied and not matches(app,['focusdesk','desk.py']):
                self.desktop.minimize()
        self.icon(self.state.get('phase','ready'),max(0,int(self.state.get('end',0)-now+0.99)))
        self.sample(now)
        self.schedule(dt.datetime.fromtimestamp(now),gap)

    def clear(self):
        self.unbroken=0
        self.state={}
        self.save()

    def tick(self):
        try:
            self.step()
        except Exception as e:
            print('Focusdesk:',e,file=sys.stderr,flush=True)
        return True

    def erase(self):
        def confirm():
            self.db.executescript('DELETE FROM activity; DELETE FROM sessions; VACUUM;')
            self.dashboard()
        overlay('Delete saved activity?', 'This clears your recorded timeline, session outcomes and notes.', [('Delete history',confirm),('Keep history',lambda:None)],12)

    def preferences(self):
        dialog=Gtk.Dialog(title='Focus settings',transient_for=self.window,modal=True)
        dialog.add_buttons('Cancel',Gtk.ResponseType.CANCEL,'Save',Gtk.ResponseType.OK)
        box=dialog.get_content_area()
        box.set_spacing(8)
        box.set_border_width(18)
        def field(label,widget):
            box.pack_start(Gtk.Label(label=label,xalign=0),False,False,0)
            box.pack_start(widget,False,False,0)
            return widget
        task=field('Session goal',Gtk.Entry(text=self.cfg['task']))
        mode=field('Default focus profile',Gtk.ComboBoxText())
        for value in ('research','closed'):
            mode.append_text(value)
        mode.set_active(int(self.cfg['profile']=='closed'))
        duration=field('Focus minutes',Gtk.SpinButton.new_with_range(1,120,1))
        duration.set_value(self.cfg['minutes'])
        rest=field('Break minutes',Gtk.SpinButton.new_with_range(1,120,1))
        rest.set_value(self.cfg['break_minutes'])
        # Only edit the built-in weekday slot. Preserve custom slots.
        slots=list(self.cfg['schedule'])
        weekday=next((i for i,s in enumerate(slots) if s['days']==[0,1,2,3,4]),None)
        repeat=Gtk.CheckButton(label='Start automatically Monday–Friday')
        repeat.set_active(weekday is not None)
        box.pack_start(repeat,False,False,0)
        when=field('Weekday start (24-hour local time)',Gtk.Entry(text=slots[weekday]['time'] if weekday is not None else '09:30'))
        dialog.show_all()
        while dialog.run()==Gtk.ResponseType.OK:
            try:
                value=when.get_text().strip()
                if repeat.get_active():
                    value=dt.datetime.strptime(value,'%H:%M').strftime('%H:%M')
                data=config()
                data.update(profile=mode.get_active_text(),task=task.get_text().strip(),minutes=duration.get_value_as_int(),break_minutes=rest.get_value_as_int())
                updated=list(slots)
                if weekday is not None:
                    updated.pop(weekday)
                if repeat.get_active():
                    updated.insert(weekday if weekday is not None else 0,dict(days=[0,1,2,3,4],time=value,profile=data['profile'],task=data['task']))
                data['schedule']=updated
                write(CONF/'settings.json',data)
                self.cfg=data
                self.publish()
                break
            except (ValueError,OSError) as e:
                overlay('Check the settings',str(e))
        dialog.destroy()

    def mark_paper(self):
        # Relabel only the most recent contiguous idle stretch from today.
        midnight=int(dt.datetime.now().replace(hour=0,minute=0,second=0,microsecond=0).timestamp())
        rows=self.db.execute("SELECT rowid,stamp,seconds,app FROM activity WHERE stamp>=? ORDER BY stamp DESC",(midnight,))
        selected=[]
        next_start=None
        for rowid,stamp,seconds,app in rows:
            if not selected and app!='Idle':
                continue
            if app!='Idle' or (next_start is not None and next_start-stamp-seconds>2):
                break
            selected.append((rowid,))
            next_start=stamp
        if selected:
            self.db.executemany("UPDATE activity SET app='Paper / whiteboard' WHERE rowid=?",selected)
            self.db.commit()
            self.dashboard()
        else:
            overlay('No idle period today','A paper-work entry can replace a recorded idle stretch.')

    def dashboard(self):
        if self.window:
            self.window.destroy()
        w=self.window=Gtk.Window(title='Focusdesk')
        w.set_default_size(550,620)
        w.connect('destroy',lambda *_:setattr(self,'window',None))
        scroll=Gtk.ScrolledWindow()
        w.add(scroll)
        box=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=10)
        box.set_border_width(20)
        scroll.add(box)
        def add(widget):
            box.pack_start(widget,False,False,0)
        app=self.desktop.app if self.desktop else 'unavailable'
        add(Gtk.Label(label=f'Foreground: {app}   ·   Browser connections: {len(self.clients())}',xalign=0))
        add(button('Start focus',self.start))
        add(button('Emergency stop',self.stop))
        def pause():
            self.settings['paused']=not self.settings.get('paused',False)
            write(CONF/'preferences.json',self.settings)
            self.publish()
            self.dashboard()
        add(button('Resume tracking' if self.settings.get('paused') else 'Pause tracking',pause))
        def edit():
            editor=Gio.AppInfo.get_default_for_type('text/plain',False)
            if editor:
                editor.launch([Gio.File.new_for_path(str(CONF/'settings.json'))],None)
            else:
                overlay('Open your text editor',str(CONF/'settings.json'))
        add(button('Focus and schedule settings',self.preferences))
        add(button('Edit app IDs, sites and custom schedules',edit))
        tabs=Gtk.Notebook()
        add(tabs)
        for days,title in [(1,'24 hours'),(7,'Week')]:
            tabs.append_page(Gtk.Label(label=report(self.db,days),xalign=0,selectable=True,wrap=True),Gtk.Label(label=title))
        tabs.append_page(Gtk.Label(label=timeline(self.db),xalign=0,selectable=True,wrap=True),Gtk.Label(label='Timeline'))
        add(button('Mark latest idle stretch as paper work',self.mark_paper))
        add(button('Delete local history…',self.erase))
        recent=self.db.execute('SELECT start,task,outcome,note,fatigue FROM sessions ORDER BY start DESC LIMIT 1').fetchone()
        if recent:
            start,task,outcome,note,fatigue=recent
            add(Gtk.Label(label='Latest session · '+task,xalign=0,wrap=True))
            result=Gtk.ComboBoxText()
            choices=['Made progress','Reached target','Blocked']
            for x in choices:
                result.append_text(x)
            result.set_active(choices.index(outcome) if outcome in choices else 0)
            add(result)
            entry=Gtk.Entry(text=note,placeholder_text='Next step when I return')
            add(entry)
            feeling=Gtk.ComboBoxText()
            for x in ['Energy · skip','Fresh','Okay','Drained']:
                feeling.append_text(x)
            feeling.set_active(fatigue or 0)
            add(feeling)
            def record():
                self.db.execute('UPDATE sessions SET outcome=?,note=?,fatigue=? WHERE start=?',(result.get_active_text(),entry.get_text(),feeling.get_active(),start))
                self.db.commit()
                self.dashboard()
            add(button('Save progress',record))
        w.show_all()
        w.present()

def locked():
    sid=os.environ.get('XDG_SESSION_ID')
    try:
        if not sid:
            reply=subprocess.run(['loginctl','show-user',str(os.getuid()),'-p','Display','--value'],capture_output=True,text=True,timeout=1)
            sid=reply.stdout.strip()
            if not sid:
                return True
        reply=subprocess.run(['loginctl','show-session',sid,'-p','LockedHint','--value'],capture_output=True,text=True,timeout=1)
        return reply.returncode!=0 or reply.stdout.strip()!='no'
    except (OSError,subprocess.TimeoutExpired):
        return True

def main():
    os.umask(0o077)
    cmd=sys.argv[1] if len(sys.argv)>1 else 'dashboard'
    if cmd=='release':
        print(guard('stop'))
        return
    if cmd!='daemon':
        with socket.socket(socket.AF_UNIX,socket.SOCK_DGRAM) as s:
            s.sendto(cmd.encode(),str(RUN/'command'))
        return
    GLib.set_prgname('focusdesk')
    app=App()
    Gtk.main()

if __name__=='__main__':
    main()
