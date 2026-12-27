"""Local pull scheduler. All times are Unix seconds, costs are percentage points."""
import sqlite3
import datetime, json, math, os, pathlib, secrets, subprocess, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = pathlib.Path.home() / '.subscription-allocator'
ROOT.mkdir(mode=0o700, exist_ok=True)
CONFIG = ROOT / 'config.json'
config = json.loads(CONFIG.read_text()) if CONFIG.exists() else {}
sources = {'claude': ['codexbar','usage','--provider','claude','--source','auto','--json-only'],
           **{p:['codexbar','usage','--provider',p,'--json-only'] for p in ('gemini','antigravity')},
           **config.get('commands', {})}
if set(sources).intersection({'codex','spark'}):
    raise ValueError('Reserved pool name')
pools = ['codex','spark',*sources]
lock = threading.Lock()
samples = {}
state = ROOT / 'dispatch.json'
last = json.loads(state.read_text()) if state.exists() else {}

def epoch(x):
    if isinstance(x,str):
        d = datetime.datetime.fromisoformat(x.replace('Z','+00:00'))
        if not d.tzinfo:
            raise ValueError
        return d.timestamp()
    if type(x) not in (float,int) or not math.isfinite(x):
        raise ValueError
    return x

def normalize(data, stamp):
    windows = {}
    for name in ('primary','secondary','tertiary'):
        w = data.get(name)
        if w is None:
            continue
        used = epoch(w['usedPercent'])
        if not 0 <= used <= 100:
            raise ValueError
        windows[name] = dict(remainingPercent=100-used, resetsAt=epoch(w['resetsAt']))
    if not windows:
        raise ValueError
    return dict(updatedAt=epoch(stamp), windows=windows)

def status(sample, previous, now, cost):
    if not sample:
        return dict(status='unknown',tasksPerHour=0)
    ws = sample['windows'].values()
    if not -5 <= now-sample['updatedAt'] < 90 or any(w['resetsAt']<=now for w in ws):
        return dict(**sample,status='stale',tasksPerHour=0)
    if any(w['remainingPercent']<cost for w in ws):
        return dict(**sample,status='insufficient',tasksPerHour=0)
    interval = max(30, math.ceil(max(cost*(w['resetsAt']-now)/w['remainingPercent'] for w in ws)))
    # Recompute using the new rate but keep the original start as anchor.
    due = previous + interval
    return dict(**sample,status='ready' if now>=due else 'waiting',
                nextStartAt=max(now,due),intervalSeconds=interval,tasksPerHour=3600/interval)

def view(now):
    return {p:status(samples.get(p),last.get(p,0),now,costs[p]) for p in pools}

costs = {p:config.get('cost',{}).get(p,0.1) for p in pools}
if not all(0 < c <= 100 for c in costs.values()):
    raise ValueError('Invalid task cost')

def claim(allowed,now):
    rows = view(now)
    ready = [p for p in allowed if rows[p]['status']=='ready']
    if not ready:
        return dict(pool=None,retryAfterSeconds=15)
    p = max(ready,key=lambda p:(rows[p]['tasksPerHour']*(now-last.get(p,now-rows[p]['intervalSeconds'])), -last.get(p,0)))
    temp = state.with_suffix('.tmp')
    temp.write_text(json.dumps({**last,p:now}))
    temp.replace(state)
    last[p] = now
    return dict(pool=p,intervalSeconds=rows[p]['intervalSeconds'])

def codex():
    messages = [{'id':1,'method':'initialize','params':{'clientInfo':{'name':'allocator','version':'1'}}},
                {'method':'initialized'},{'id':2,'method':'account/rateLimits/read'}]
    with subprocess.Popen(['codex','app-server'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL,text=True) as proc:
        timer = threading.Timer(15,proc.kill)
        timer.start()
        try:
            proc.stdin.write(''.join(json.dumps(m)+'\n' for m in messages))
            proc.stdin.flush()
            for line in proc.stdout:
                msg = json.loads(line)
                if msg.get('id')==2:
                    result = msg['result']
                    return result.get('rateLimitsByLimitId') or {'codex':result['rateLimits']}
        finally:
            timer.cancel()
            proc.kill()
    raise ValueError

def poll(p):
    while True:
        try:
            if p=='codex':
                data = codex()
                for key,w in data.items():
                    name = key.lower().replace('_','-')
                    if name=='codex':
                        target='codex'
                    elif name in ('spark','codex-spark','gpt-5.3-codex-spark'):
                        target='spark'
                    else:
                        continue
                    with lock:
                        record(target,normalize(w,time.time()))
                with lock:
                    if not any('spark' in k.lower() for k in data):
                        samples.pop('spark',None)
            else:
                data = json.loads(subprocess.check_output(sources[p],timeout=45,stderr=subprocess.DEVNULL,stdin=subprocess.DEVNULL))
                if isinstance(data,list):
                    row, = data
                    if row.get('error') or row['provider']!=p:
                        raise ValueError
                    data=row['usage']
                with lock:
                    record(p,normalize(data,data['updatedAt']))
        except Exception as exc:
            print(p,type(exc).__name__,flush=True)
        time.sleep(30)

def record(pool,sample):
    with sqlite3.connect(ROOT/'history.db') as db:
        db.execute("CREATE TABLE IF NOT EXISTS points(pool TEXT, minute INTEGER, remaining REAL, PRIMARY KEY(pool,minute))")
        db.execute("INSERT OR REPLACE INTO points VALUES(?,?,?)",
                   (pool,int(sample['updatedAt']//60),min(w['remainingPercent'] for w in sample['windows'].values())))
        db.execute("DELETE FROM points WHERE minute < ?",(int(time.time()//60)-10080,))
    db.close()
    samples[pool]=sample

def dashboard():
    history={}
    with sqlite3.connect(ROOT/'history.db') as db:
        db.execute("CREATE TABLE IF NOT EXISTS points(pool TEXT, minute INTEGER, remaining REAL, PRIMARY KEY(pool,minute))")
        for p,m,v in db.execute("SELECT pool,minute,remaining FROM points WHERE minute>=? ORDER BY minute",(int(time.time()//60)-1440,)):
            history.setdefault(p,[]).append([m*60,v])
    db.close()
    return dict(pools=view(time.time()),history=history)

class Handler(BaseHTTPRequestHandler):
    def reply(self,code,data):
        body=json.dumps(data).encode()
        self.send_response(code)
        self.send_header('Content-Type','application/json')
        self.send_header('Cache-Control','no-store')
        self.send_header('Content-Length',str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def handle_api(self):
        if self.command=='GET' and self.path in ('/','/dashboard.json'):
            if self.headers.get('Host')!='127.0.0.1:18763' or self.headers.get('Sec-Fetch-Site') not in ('same-origin','none'):
                return self.reply(403,{})
            if self.path=='/':
                body=(pathlib.Path(__file__).parent/'docs/index.html').read_bytes()
                self.send_response(200)
                self.send_header('Content-Type','text/html; charset=utf-8')
                self.send_header('X-Frame-Options','DENY')
                self.send_header('Cache-Control','no-store')
                self.end_headers()
                return self.wfile.write(body)
            if self.headers.get('X-Dashboard')!='1':
                return self.reply(403,{})
            with lock:
                result=dashboard()
            return self.reply(200,result)
        if not secrets.compare_digest(self.headers.get('Authorization','').encode(),b'Bearer '+token):
            return self.reply(401,{})
        if self.command=='GET' and self.path=='/v1/quotas':
            with lock:
                result=view(time.time())
        elif self.command=='POST' and self.path=='/v1/claim':
            try:
                n=int(self.headers.get('Content-Length','0'))
                if not 0<n<=4096:
                    raise ValueError
                allowed=json.loads(self.rfile.read(n))['eligible']
                if not isinstance(allowed,list) or not allowed or not all(x in pools for x in allowed):
                    raise ValueError
            except (ValueError,KeyError,TypeError):
                return self.reply(400,{})
            with lock:
                result=claim(allowed,time.time())
        else:
            return self.reply(404,{})
        self.reply(200,result)
    do_GET=do_POST=handle_api

if __name__=='__main__':
    server=ThreadingHTTPServer(('127.0.0.1',18763),Handler)
    key=ROOT/'token'
    if not key.exists():
        key.write_text(secrets.token_hex(32))
        key.chmod(0o600)
    token=key.read_bytes().strip()
    if not token:
        raise ValueError
    for p in ['codex',*sources]:
        threading.Thread(target=poll,args=(p,),daemon=True).start()
    server.serve_forever()
