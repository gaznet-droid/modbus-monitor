#!/usr/bin/env python3
"""Dad's Modbus eWeLink adapter. Standard library; no device-control API.

Private config/tokens/state live on the router's root filesystem (0600), never
on exFAT or in the web root. Only cached, selected telemetry is public.
OAuth initiation is a local administrator CLI action, never a public endpoint.
"""
import argparse
from bisect import bisect_right
import base64
import contextlib
import fcntl
import hashlib
import hmac
import json
import math
import os
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

CALLBACK = 'https://modbus.clockmillbarn.uk/api/integrations/ewelink/callback'
DEVICES = [('inverter-1000', '1000 watt inverter'), ('garage-inverter', 'Garage inverter'),
           ('inverter-600', '600 watt inverter'), ('charger-inverter', 'Charger inverter'),
           ('fridge', 'Fridge')]
HOSTS = {'eu':'https://eu-apia.coolkit.cc', 'us':'https://us-apia.coolkit.cc',
         'as':'https://as-apia.coolkit.cc', 'cn':'https://cn-apia.coolkit.cn'}
INTERVAL = 300
HUNDREDTHS = {190, 277, 7032}  # POWR3, MINI-DIM and the Roborock plug report power/voltage/current x100
# POWR316 (UIID 190) plugs also send their own energy counter for the day, dayKwh, in hundredths of a
# kWh (checked 14 Nov 2026 against integrated power). The POWR2 plugs (UIID 32) send none: their
# history only comes back after a command, which this adapter never sends.
DAY_COUNTER = {190}
HOLD_CAP = 600  # an estimate holds each reading until the next one, for at most ten minutes
HOME_KINDS = {'temp', 'door', 'switch'}
HOME_SLUG = re.compile(r'[a-z0-9-]{1,32}')
HOME_PLACE = re.compile(r'(room|door|section):[a-z0-9-]{1,32}')
SCHEMA = '''CREATE TABLE IF NOT EXISTS samples(
 device TEXT NOT NULL, ts INTEGER NOT NULL, payload TEXT NOT NULL,
 PRIMARY KEY(device,ts));
 CREATE TABLE IF NOT EXISTS latest(device TEXT PRIMARY KEY, ts INTEGER NOT NULL, payload TEXT NOT NULL);'''

def atomic_json(path, value):
    path = Path(path)
    fd = os.open(str(path)+'.new', os.O_WRONLY|os.O_CREAT|os.O_TRUNC|os.O_NOFOLLOW, 0o600)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, 'w') as stream:
            json.dump(value, stream, separators=(',', ':'), allow_nan=False)
            stream.flush(); os.fsync(stream.fileno())
        os.replace(str(path)+'.new', path)
    finally:
        with contextlib.suppress(FileNotFoundError): os.unlink(str(path)+'.new')

def private_json(path):
    fd = os.open(path, os.O_RDONLY|os.O_NOFOLLOW)
    with os.fdopen(fd) as stream:
        st = os.fstat(stream.fileno())
        if st.st_mode & 0o077 or st.st_uid != os.geteuid():
            raise RuntimeError('Private configuration permissions are invalid')
        return json.load(stream)

def sign(secret, text):
    return base64.b64encode(hmac.new(secret.encode(), text.encode(), hashlib.sha256).digest()).decode()

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs): return None

class VendorError(Exception):
    def __init__(self, code):
        self.code = code
        super().__init__('eWeLink request unsuccessful')

def number(value, low=None, high=None):
    if isinstance(value, bool): return None
    try: value = float(value)
    except (TypeError, ValueError): return None
    if not math.isfinite(value) or (low is not None and value < low) or (high is not None and value > high): return None
    return value

def metrics(params, uiid=None):
    """Only documented engineering-unit scalar fields. Never guess raw scales."""
    out = {}
    for source, target, low, high in [('power','power_w',-1000000,1000000),
            ('voltage','voltage_v',0,1000), ('current','current_a',0,10000)]:
        value = number(params.get(source))
        if value is not None and uiid in HUNDREDTHS:value/=100
        value = number(value,low,high)
        if value is not None: out[target] = value
    day = number(params.get('dayKwh'), 0, 100000) if uiid in DAY_COUNTER else None
    if day is not None: out['day_kwh'] = day/100
    switch = params.get('switch')
    if switch in ('on', 'off'): out['switch'] = switch
    elif isinstance(params.get('switches'), list):
        states = [p.get('switch') for p in params['switches'] if isinstance(p,dict)]
        if states and all(x in ('on','off') for x in states):
            out['switch'] = 'on' if 'on' in states else 'off'
    return out

def home_metrics(params, uiid, kind):
    """Home tab sensors: temperature/humidity arrive in hundredths; door lock 1 is open."""
    out = {}
    battery = number(params.get('battery'),0,100)
    if battery is not None: out['battery_pct'] = battery
    if kind == 'temp':
        for source, target, low, high in [('temperature','temperature_c',-60,100), ('humidity','humidity_pct',0,100)]:
            value = number(params.get(source))
            value = number(value/100 if value is not None else None,low,high)
            if value is not None: out[target] = round(value,2)
    elif kind == 'door':
        if params.get('lock') in (0,1) and not isinstance(params.get('lock'),bool):
            out['door'] = 'open' if params['lock'] == 1 else 'closed'
    elif kind == 'switch':
        out.update(metrics(params,uiid))
    return out

def period_energy(readings, start, end, baseline=None):
    """Energy for a period from [(ts, power_w or None, day_kwh or None)] in time order.

    Where the plug sends its own day counter, the energy is the sum of its rises, a fall being the
    plug's midnight restart. That holds for every period, short ones included: Dad, 25 Dec, Past
    8 hours estimated from power readings read 108 Wh against Today's counter-based 99 Wh, and a
    shorter period must never beat the longer one it sits inside. The counter moves in 10 Wh
    steps, so short periods jump in chunks rather than creeping. Before the first counter
    reading, or for plugs without one, power is held from each reading to the next for at most
    HOLD_CAP seconds: an estimate."""
    first = next((i for i, r in enumerate(readings) if r[2] is not None), None)
    if first is None: cut, last = end, None
    elif baseline is not None: cut, last = start, baseline  # a counter reading just before: no estimate
    else: cut, last = readings[first][0], readings[first][2]  # count from the first counter reading
    held, wh = 0, 0.0
    for i, (ts, power, _) in enumerate(readings):
        if ts >= cut: break
        if power is None: continue
        upto = min(readings[i+1][0] if i+1 < len(readings) else end, ts+HOLD_CAP*1000, cut)
        wh += max(0.0, power)*(upto-ts)/3600000
        held += 1
    counted = 0
    if first is not None:
        for _, _, day in readings[first:]:
            if day is None: continue
            wh += (day-last if day >= last else day)*1000
            last, counted = day, counted+1
    if not held and not counted:
        return {'wh': None, 'method': None}
    method = 'counter' if not held else 'mixed' if counted else 'estimate'
    return {'wh': round(wh, 1), 'method': method}

def fine_points(readings, start, end, cap=2000):
    """The readings themselves for step-drawn graphs, as [[ts, power or None]].

    Display only, for graphs that must show sharp on/off edges (Dad, 23-24 Dec:
    the fridge graph was too rounded, on every graph). Short windows keep every
    reading. Longer ones are thinned by time bucket, keeping each bucket's first,
    lowest, highest and last reading in time order, so compressor on/off edges and
    extremes survive while the reply stays bounded. A missing or offline reading,
    or a gap over fifteen minutes, becomes a None point so the line breaks there
    instead of joining across the unknown or dropping to zero."""
    segments, segment = [], []
    for ts, power, _ in readings:
        if power is None or (segment and ts-segment[-1][0] > 900000):
            if segment: segments.append(segment); segment = []
            if power is None: continue
        segment.append([ts, power])
    if segment: segments.append(segment)
    total = sum(len(s) for s in segments)
    if total > cap:
        width = max(1, (end-start)//(cap//4))
        thinned = []
        for segment in segments:
            buckets = {}
            for point in segment: buckets.setdefault(point[0]//width, []).append(point)
            kept = []
            for bucket in buckets.values():
                chosen = {id(bucket[0]), id(bucket[-1]),
                          id(min(bucket, key=lambda p: p[1])), id(max(bucket, key=lambda p: p[1]))}
                kept.extend(p for p in bucket if id(p) in chosen)
            thinned.append(kept)
        segments = thinned
    points = []
    for segment in segments:
        if points: points.append([segment[0][0], None])
        points.extend(segment)
    return points

class Ewelink:
    def __init__(self, storage_directory, guard, config='/etc/modbus-ewelink.json', transport=None):
        self.storage_directory, self.guard = storage_directory, guard
        self.config_path = Path(config)
        self.tokens_path = Path(str(config)+'.tokens')
        self.pending_path = Path(str(config)+'.pending')
        self.budget_path = Path(str(config)+'.budget')
        self.home_path = Path(str(config)+'.home')
        self.lock = threading.RLock()
        self.read_lock = threading.RLock()
        self.history_cache = {}
        self.transport = transport or self._transport
        self.last_request = 0
        self.status = 'Awaiting account authorisation'
        self.stop = threading.Event()
        # Set by the LAN collector (ewelink_local): plugs it heard in the last minute are not overwritten from the cloud.
        self.local_fresh = lambda slug: False

    def config(self):
        data = private_json(self.config_path)
        if data.get('redirect_url') != CALLBACK or not data.get('appid') or not data.get('secret'):
            raise RuntimeError('eWeLink configuration incomplete')
        # This app has a console-verified annual expiry, checked before transport.
        if time.time() >= data.get('app_expires_at',0):
            raise RuntimeError('eWeLink application expired')
        return data

    @contextlib.contextmanager
    def exclusive(self):
        """Serialise token rotation and budget updates across CLI/server processes."""
        with self.lock:
            fd=os.open(str(self.config_path)+'.lock',os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW,0o600)
            try:
                os.fchmod(fd,0o600)
                try:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
                except BlockingIOError:raise RuntimeError('eWeLink operation already in progress') from None
                yield
            finally:os.close(fd)

    def _transport(self, region, method, path, body, headers):
        if region not in HOSTS: raise ValueError('Invalid region')
        request = urllib.request.Request(HOSTS[region]+path, data=body, headers=headers, method=method)
        opener = urllib.request.build_opener(NoRedirect)
        try:
            with opener.open(request, timeout=10) as response:
                payload = response.read(524289)
                if len(payload)>524288: raise RuntimeError('Response too large')
        except urllib.error.HTTPError as error:
            raise VendorError(error.code) from None
        data = json.loads(payload)
        if data.get('error') != 0: raise VendorError(data.get('error'))
        return data['data']

    def request(self, region, method, path, body=None, token=None):
        allowed = {('POST','/v2/user/oauth/token'), ('POST','/v2/user/refresh'),
                   ('GET','/v2/device/thing'), ('POST','/v2/device/thing')}
        if (method,path.split('?')[0]) not in allowed: raise ValueError('API not permitted')
        with self.lock:
            config = self.config()
            now = time.time()
            month, day = time.strftime('%Y-%m',time.gmtime(now)), time.strftime('%Y-%m-%d',time.gmtime(now))
            try: budget = private_json(self.budget_path)
            except FileNotFoundError: budget = {}
            if budget.get('month') != month: budget = {'month':month,'monthly':0,'day':day,'daily':0}
            if budget.get('day') != day: budget.update(day=day,daily=0)
            if budget['monthly']>=12000 or budget['daily']>=400: raise RuntimeError('eWeLink request budget reached')
            # Persist attempts before sending, so retries/restarts cannot reset caps.
            budget['monthly']+=1; budget['daily']+=1
            atomic_json(self.budget_path,budget)
            delay = 1.05-(time.monotonic()-self.last_request)
            if delay>0: time.sleep(delay)
            raw = json.dumps(body,separators=(',',':')).encode() if body is not None else None
            headers = {'X-CK-Appid':config['appid'], 'X-CK-Nonce':secrets.token_hex(4),
                       'Content-Type':'application/json', 'Authorization':('Bearer '+token) if token else 'Sign '+sign(config['secret'],raw.decode() if raw else '')}
            self.last_request = time.monotonic()
            return self.transport(region,method,path,raw,headers)

    def authorize(self):
        """Local authenticated operator creates a ten-minute, one-use flow."""
        with self.exclusive():
            config = self.config()
            state = secrets.token_urlsafe(32)
            atomic_json(self.pending_path, {'hash':hashlib.sha256(state.encode()).hexdigest(),
                                          'expires':time.time()+600})
            seq = str(int(time.time()*1000))
            query = dict(clientId=config['appid'],seq=seq,redirectUrl=CALLBACK,
                         authorization=sign(config['secret'],config['appid']+'_'+seq),
                         grantType='authorization_code',state=state,nonce=secrets.token_hex(4))
            return 'https://c2ccdn.coolkit.cc/oauth/index.html?'+urllib.parse.urlencode(query)

    def callback(self, query):
        with self.exclusive():
            if set(query)!={'state','code','region'} or any(len(x)!=1 for x in query.values()):
                raise ValueError('Invalid callback')
            state,code,region = (query[x][0] for x in ('state','code','region'))
            if len(state)>256 or not 1<=len(code)<=256 or region not in HOSTS: raise ValueError('Invalid callback')
            try: pending = private_json(self.pending_path)
            except FileNotFoundError: raise ValueError('No pending authorisation') from None
            if time.time()>pending['expires'] or not hmac.compare_digest(pending['hash'],hashlib.sha256(state.encode()).hexdigest()):
                raise ValueError('Authorisation expired or invalid')
            os.unlink(self.pending_path) # Consume before exchange; replay is refused.
            result = self.request(region,'POST','/v2/user/oauth/token',
                {'code':code,'redirectUrl':CALLBACK,'grantType':'authorization_code'})
            self.save_tokens(result,region)
            self.status = 'Connected; waiting for first collection'

    def save_tokens(self, result, region):
        now = int(time.time()*1000)
        at,rt = result.get('accessToken',result.get('at')),result.get('refreshToken',result.get('rt'))
        # Refresh contract documents 30/60 days when timestamps are absent.
        ae,re = result.get('atExpiredTime',now+30*86400000),result.get('rtExpiredTime',now+60*86400000)
        if not isinstance(at,str) or not at or not isinstance(rt,str) or not rt or number(ae,now) is None or number(re,now) is None:
            raise RuntimeError('Invalid OAuth token response')
        atomic_json(self.tokens_path,dict(accessToken=at,refreshToken=rt,atExpiredTime=ae,rtExpiredTime=re,region=region))

    def token(self):
        with self.lock:
            t = private_json(self.tokens_path)
            if t['rtExpiredTime']<=time.time()*1000: raise RuntimeError('Account authorisation expired')
            if t['atExpiredTime']<=time.time()*1000+86400000:
                result = self.request(t['region'],'POST','/v2/user/refresh',{'rt':t['refreshToken']},t['accessToken'])
                self.save_tokens(result,t['region']); t = private_json(self.tokens_path)
            return t

    @contextlib.contextmanager
    def database(self, readonly=False):
        self.guard()
        with self.storage_directory() as directory:
            path = '/proc/self/fd/'+str(directory)+'/ewelink.sqlite3'
            db = sqlite3.connect('file:'+path+'?mode=ro' if readonly else path,timeout=3,uri=readonly)
            try:
                if not readonly:
                    db.execute('PRAGMA journal_mode=DELETE');db.execute('PRAGMA synchronous=FULL')
                    db.executescript(SCHEMA)
                db.execute('PRAGMA cache_size=-128')
                yield db
            finally: db.close()

    def home_mapping(self):
        """Private Home-tab mapping (slug -> id, kind, place, name); None when not configured."""
        try: data = private_json(self.home_path)
        except FileNotFoundError: return None
        devices = data.get('devices')
        if not isinstance(devices,dict) or not 1<=len(devices)<=30: raise RuntimeError('Invalid Home mapping')
        for slug,d in devices.items():
            if (not HOME_SLUG.fullmatch(slug) or not isinstance(d,dict) or not isinstance(d.get('id'),str) or not d['id']
                    or d.get('kind') not in HOME_KINDS or not HOME_PLACE.fullmatch(str(d.get('place')))
                    or not isinstance(d.get('name'),str) or not 1<=len(d['name'])<=40):
                raise RuntimeError('Invalid Home mapping')
        return devices

    def collect(self):
        # A single shared request per five minutes, independent of browser traffic.
        with self.exclusive():
            self.guard() # Do not consume API quota when USB is missing.
            config = self.config(); t = self.token()
            mapping = config.get('devices',{})
            if not mapping: raise RuntimeError('Device selection required')
            selected = {slug:(value if isinstance(value,dict) else {'id':value,'item_type':1}) for slug,value in mapping.items()}
            ids = list(dict.fromkeys(x.get('id') for x in selected.values()))
            if len(ids)>5 or any(not isinstance(x,str) or not x for x in ids): raise RuntimeError('Invalid device selection')
            if any(x.get('item_type') not in (1,2) for x in selected.values()): raise RuntimeError('Invalid device type')
            try: home = self.home_mapping()
            except (OSError,RuntimeError,ValueError): home = None # A bad Home mapping must not stop the existing devices.
            schedule_path = Path(str(self.config_path)+'.schedule')
            try: next_cycle = private_json(schedule_path)['next']
            except FileNotFoundError: next_cycle = 0
            if time.time()<next_cycle:
                self.status = 'Connected';return
            atomic_json(schedule_path,{'next':time.time()+INTERVAL})
            if home:
                # The batch call takes at most 10 devices; one list call returns them all in one request.
                ids += [d['id'] for d in home.values()]
                result = self.request(t['region'],'GET','/v2/device/thing?num=30',token=t['accessToken'])
            else:
                result = self.request(t['region'],'POST','/v2/device/thing',
                                      {'thingList':[{'itemType':x['item_type'],'id':x['id']} for x in selected.values()]},t['accessToken'])
            things = {x['itemData']['deviceid']:x['itemData'] for x in result.get('thingList',[]) if x.get('itemType') in (1,2) and isinstance(x.get('itemData'),dict) and x['itemData'].get('deviceid') in ids}
            now = int(time.time()*1000)
            with self.database() as db, db:
                rows = []
                for slug,_ in DEVICES:
                    d = things.get(selected.get(slug,{}).get('id'))
                    if not d: continue # Preserve old sample with its original timestamp.
                    if self.local_fresh(slug): continue # Read over the LAN; the cloud figure is the fallback.
                    uiid=d.get('extra',{}).get('uiid',selected.get(slug,{}).get('uiid'))
                    rows.append((slug,dict(metrics(d.get('params',{}),uiid),online=d.get('online') is True,source='cloud')))
                for slug,h in (home or {}).items():
                    d = things.get(h['id'])
                    if not d: continue
                    rows.append(('home:'+slug,dict(home_metrics(d.get('params',{}),d.get('extra',{}).get('uiid'),h['kind']),online=d.get('online') is True)))
                for slug,value in rows:
                    payload = json.dumps(value,separators=(',',':'),allow_nan=False)
                    db.execute('INSERT OR REPLACE INTO samples VALUES(?,?,?)',(slug,now,payload))
                    db.execute('INSERT OR REPLACE INTO latest VALUES(?,?,?)',(slug,now,payload))
                db.execute('DELETE FROM samples WHERE rowid IN (SELECT rowid FROM samples WHERE ts<? LIMIT 1000)',(now-30*86400000,))
            self.status = 'Connected'
            with self.read_lock:self.history_cache.clear()

    def inventory(self):
        with self.exclusive():
            t = self.token()
            # Explicit operator discovery only, not recurring polling of other devices.
            data = self.request(t['region'],'GET','/v2/device/thing?num=30',token=t['accessToken'])
            return [{'id':x['itemData'].get('deviceid'),'name':x['itemData'].get('name'),
                     'item_type':x['itemType'],'uiid':x['itemData'].get('extra',{}).get('uiid'),
                     'fields':sorted(x['itemData'].get('params',{}))}
                    for x in data.get('thingList',[]) if x.get('itemType') in (1,2)]

    def latest(self):
        with self.read_lock:
            rows = {}
            try:
                with self.database(readonly=True) as db:
                    rows = {r[0]:(r[1],json.loads(r[2])) for r in db.execute('SELECT device,ts,payload FROM latest')}
            except (OSError,RuntimeError,sqlite3.Error): pass
            now = int(time.time()*1000)
            devices = []
            for slug,name in DEVICES:
                ts,value = rows.get(slug,(None,{}))
                devices.append(dict(id=slug,name=name,ts=ts,stale=ts is None or now-ts>900000,**value))
            status=self.status
            if status.startswith('Awaiting') and self.config_path.exists() and self.tokens_path.exists() and any(not x['stale'] for x in devices):status='Connected'
            return dict(status=status,server_time=now,interval_seconds=INTERVAL,devices=devices)

    def home_latest(self):
        """Public read for the Home tab: names, places and readings only, never device ids."""
        with self.read_lock:
            try: home = self.home_mapping()
            except (OSError,RuntimeError,ValueError): home = None
            now = int(time.time()*1000)
            if not home: return dict(configured=False,server_time=now,interval_seconds=INTERVAL,devices=[])
            rows = {}
            try:
                with self.database(readonly=True) as db:
                    rows = {r[0]:(r[1],json.loads(r[2])) for r in db.execute("SELECT device,ts,payload FROM latest WHERE device LIKE 'home:%'")}
            except (OSError,RuntimeError,sqlite3.Error): pass
            devices = []
            for slug,h in home.items():
                ts,value = rows.get('home:'+slug,(None,{}))
                devices.append(dict(id=slug,name=h['name'],kind=h['kind'],place=h['place'],ts=ts,
                                    stale=ts is None or now-ts>900000,**value))
            return dict(configured=True,server_time=now,interval_seconds=INTERVAL,devices=devices)

    def home_history(self, slug):
        """Past 24 hours of one Home temperature sensor. Stored readings only: no vendor calls, never device ids."""
        try: home = self.home_mapping()
        except (OSError,RuntimeError): home = None
        h = (home or {}).get(slug) if isinstance(slug,str) else None
        if not h or h['kind']!='temp': raise ValueError('Invalid Home sensor')
        with self.read_lock:
            self.guard()
            key='home:'+slug
            cached=self.history_cache.get(key)
            if cached and time.monotonic()<cached[1]:return cached[2]
            end=int(time.time()*1000);start=end-86400000
            points=[]
            with self.database(readonly=True) as db:
                for ts,payload in db.execute('SELECT ts,payload FROM samples WHERE device=? AND ts>=? AND ts<=? ORDER BY ts',(key,start,end)):
                    value=json.loads(payload)
                    temperature=number(value.get('temperature_c'),-60,100) if value.get('online') else None
                    if temperature is None:continue
                    points.append([ts,temperature,number(value.get('humidity_pct'),0,100)])
            temps=[p[1] for p in points]
            result=dict(device=slug,name=h['name'],start=start,end=end,interval_seconds=INTERVAL,points=points,
                        min_c=min(temps) if temps else None,max_c=max(temps) if temps else None)
            # collect() clears the cache, so a new reading appears within one cycle.
            self.history_cache[key]=('24h',time.monotonic()+60,result)
            return result

    def history(self, slug, window):
        allowed=('15m','live','2h','4h','8h','today','24h','previous24h','yesterday','7d','30d')
        if slug not in dict(DEVICES) or window not in allowed: raise ValueError('Invalid history query')
        from tuya_cached import period_bounds, generation_bins
        with self.read_lock:
            self.guard()
            now = int(time.time()*1000)
            cached=self.history_cache.get(slug)
            if cached and cached[0]==window and time.monotonic()<cached[1]:return cached[2]
            start,end=period_bounds(window,now)
            bucket=max(300000,(end-start)//500)
            unit='week' if window=='30d' else 'day' if window=='7d' else 'hour'
            def plan(unit):return [dict(start=b['start'],end=b['end'],mean_w=None,samples=0) for b in generation_bins(start,end,unit)]
            plans={'bins':plan(unit)}
            if window=='30d':plans['daily_bins']=plan('day')
            edges={key:[b['end'] for b in rows] for key,rows in plans.items()}
            totals={key:[0.0]*len(rows) for key,rows in plans.items()}
            points={}
            # Local readings arrive every 30 seconds, cloud ones every five minutes. Each five-minute slot
            # is averaged into one reading first, so pages still count readings as five minutes of energy.
            slots={}
            readings=[]
            with self.database(readonly=True) as db:
                before=db.execute('SELECT ts,payload FROM samples WHERE device=? AND ts<? AND ts>=? ORDER BY ts DESC LIMIT 1',
                                  (slug,start,start-3600000)).fetchone()
                rows=db.execute('SELECT ts,payload FROM samples WHERE device=? AND ts>=? AND ts<? ORDER BY ts',(slug,start,end))
                for ts,payload in rows:
                    value=json.loads(payload)
                    power=number(value.get('power_w')) if value.get('online') else None
                    readings.append((ts,power,number(value.get('day_kwh'))))
                    if power is None:continue
                    slot=slots.setdefault(ts//(INTERVAL*1000),[ts,0.0,0])
                    slot[1]+=power;slot[2]+=1
            for ts,slot_total,slot_count in slots.values():
                power=slot_total/slot_count
                group=ts//bucket*bucket
                total,count=points.get(group,(0,0));points[group]=(total+power,count+1)
                for key,bins in plans.items():
                    index=bisect_right(edges[key],ts)
                    if index<len(bins):
                        totals[key][index]+=power;bins[index]['samples']+=1
            for key,bins in plans.items():
                for i,b in enumerate(bins):
                    if b['samples']:b['mean_w']=totals[key][i]/b['samples']
                    b['partial']=b['samples']<max(1,int((b['end']-b['start'])/(INTERVAL*1000))-1)
            baseline=number(json.loads(before[1]).get('day_kwh')) if before else None
            result=dict(device=slug,window=window,start=start,end=end,
                points=[[ts,total/count] for ts,(total,count) in sorted(points.items())],
                bucket_ms=bucket,bucket_unit=unit,energy=period_energy(readings,start,end,
                    baseline),**plans)
            if window in ('15m','live') or slug=='fridge':
                # The readings themselves, for graphs that must show sharp on/off edges.
                # Dad, 24 Dec: the fridge graph was still rounded on the longer views, so
                # the fridge gets them on every window (thinned, edges kept); other plugs
                # keep them on the short windows only, to bound reply sizes. Display only:
                # points, bins and energy above keep the five-minute accounting.
                result['fine_points']=fine_points(readings,start,end)
            # One cached period per device; browser reads never call the vendor.
            self.history_cache[slug]=(window,time.monotonic()+60,result)
            return result

    def day_energy(self, slug, start, end):
        """Energy (Wh) between two times, worked out as history() does for a day; None with no readings.
        Not cached here: the caller keeps finished days."""
        if slug not in dict(DEVICES) or not 0<=start<end: raise ValueError('Invalid energy query')
        query='SELECT ts,payload FROM samples WHERE device=? AND ts<? AND ts>=? ORDER BY ts'
        def day_kwh(payload):return number(json.loads(payload).get('day_kwh'))
        readings=[]
        with self.read_lock, self.database(readonly=True) as db:
            before=db.execute(query+' DESC LIMIT 1',(slug,start,start-3600000)).fetchone()
            for ts,payload in db.execute(query,(slug,end,start)):
                value=json.loads(payload)
                readings.append((ts,number(value.get('power_w')) if value.get('online') else None,number(value.get('day_kwh'))))
        return period_energy(readings,start,end,day_kwh(before[1]) if before else None)['wh']

    def poll(self):
        delay = 0
        while not self.stop.wait(delay):
            try:
                if not self.config_path.exists():
                    self.status = 'Awaiting integration setup'
                elif not self.tokens_path.exists():
                    self.status = 'Awaiting account authorisation'
                else: self.collect()
                delay = INTERVAL
            except VendorError as error:
                self.status = 'Account authorisation required' if error.code in (401,402) else 'eWeLink unavailable; showing stored readings'
                delay = 3600 if error.code in (403,407,412,429) else 900
            except (OSError,RuntimeError,ValueError,KeyError,sqlite3.Error):
                self.status = 'Setup or collection unavailable; showing stored readings'
                delay = 900

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('action',choices=['authorize','inventory','once'])
    parser.add_argument('--config',default='/etc/modbus-ewelink.json')
    args = parser.parse_args()
    if os.geteuid()!=0: raise SystemExit('Run on the router as the local administrator')
    import sys
    sys.path.insert(0,'/usr/local/usr/lib/clockmill')
    import modbus_usb
    adapter = Ewelink(modbus_usb.storage_directory,modbus_usb.check,args.config)
    if args.action=='authorize': print(adapter.authorize())
    elif args.action=='inventory': print(json.dumps(adapter.inventory()))
    else: adapter.collect();print('Selected device collection complete')

if __name__=='__main__': main()
