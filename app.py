"""Food Rescue local application. Python 3.10+, no third-party dependencies."""
import argparse, csv, hashlib, hmac, io, json, math, os, secrets, sqlite3, time
from datetime import date, datetime
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlparse, parse_qs
ROOT=Path(__file__).resolve().parent
DB=Path(os.environ.get('FOOD_RESCUE_DB',str(ROOT/'data'/'food_rescue.sqlite3')))
SERVICES=['Breakfast','Lunch','Dinner','Snacks']
SCHEMA='''
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY,name TEXT NOT NULL,email TEXT UNIQUE NOT NULL,password TEXT NOT NULL,role TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY,user_id INTEGER NOT NULL,csrf TEXT NOT NULL,expires REAL NOT NULL);
CREATE TABLE IF NOT EXISTS items(id INTEGER PRIMARY KEY,name TEXT UNIQUE NOT NULL,unit TEXT NOT NULL,kind TEXT NOT NULL,services TEXT NOT NULL,available INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS history(id INTEGER PRIMARY KEY,item_id INTEGER NOT NULL REFERENCES items(id),day TEXT NOT NULL,service TEXT NOT NULL,staying INTEGER NOT NULL,outside INTEGER NOT NULL,occupancy REAL NOT NULL,prepared REAL NOT NULL,consumed REAL NOT NULL,waste REAL NOT NULL,stockout INTEGER NOT NULL,stockout_time TEXT,unmet INTEGER,source TEXT NOT NULL,UNIQUE(item_id,day,service,source));
CREATE TABLE IF NOT EXISTS plans(id INTEGER PRIMARY KEY,item_id INTEGER NOT NULL REFERENCES items(id),day TEXT NOT NULL,service TEXT NOT NULL,staying INTEGER NOT NULL,outside INTEGER NOT NULL,occupancy REAL NOT NULL,source TEXT NOT NULL,forecast REAL,method TEXT NOT NULL,snapshot TEXT NOT NULL,quantity REAL,reason TEXT NOT NULL DEFAULT '',status TEXT NOT NULL DEFAULT 'Draft',version INTEGER NOT NULL DEFAULT 1,approved_by INTEGER,UNIQUE(item_id,day,service,source));
CREATE TABLE IF NOT EXISTS interests(id INTEGER PRIMARY KEY,user_id INTEGER NOT NULL REFERENCES users(id),item_id INTEGER NOT NULL REFERENCES items(id),day TEXT NOT NULL,service TEXT NOT NULL,quantity REAL NOT NULL,UNIQUE(user_id,item_id,day,service));
CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY,actor INTEGER,action TEXT NOT NULL,detail TEXT NOT NULL,at TEXT NOT NULL);
'''
def connect():
 c=sqlite3.connect(DB,timeout=15);c.row_factory=sqlite3.Row;c.execute('PRAGMA foreign_keys=ON');return c
def init():
 DB.parent.mkdir(parents=True,exist_ok=True)
 with connect() as c:c.executescript(SCHEMA)
def password_hash(p,salt=None):
 salt=salt or secrets.token_hex(16)
 return salt+':'+hashlib.pbkdf2_hmac('sha256',p.encode(),salt.encode(),260000).hex()
def verify(p,stored):return hmac.compare_digest(password_hash(p,stored.split(':')[0]),stored)
def audit(c,u,a,d):c.execute('INSERT INTO audit(actor,action,detail,at) VALUES(?,?,?,?)',(u,a,json.dumps(d),datetime.now().astimezone().isoformat()))
def num(d,k,integer=False,maximum=1000000):
 try:v=float(d[k])
 except (KeyError,ValueError,TypeError):raise ValueError(k+' must be a number')
 if not math.isfinite(v) or v<0 or v>maximum or (integer and v!=int(v)):raise ValueError('Invalid '+k)
 return int(v) if integer else v
def dayval(v):
 try:return date.fromisoformat(v).isoformat()
 except (ValueError,TypeError):raise ValueError('Use a valid YYYY-MM-DD date')
def textval(d,k,limit=100):
 v=str(d.get(k,'')).strip()
 if not v or len(v)>limit:raise ValueError(k+' is required (max '+str(limit)+' characters)')
 return v
def context(d):
 day=dayval(d.get('day'));service=d.get('service');source=d.get('source')
 if service not in SERVICES:raise ValueError('Invalid service')
 if source not in ['Real','Synthetic']:raise ValueError('Choose Real or Synthetic')
 return day,service,num(d,'staying',True),num(d,'outside',True),num(d,'occupancy',maximum=100),source
def item_for(c,i,service,available=False):
 r=c.execute('SELECT * FROM items WHERE id=?',(i,)).fetchone()
 if not r or service not in json.loads(r['services']):raise ValueError('Item is not mapped to this service')
 if available and not r['available']:raise ValueError('Item is unavailable')
 return r

def features(day,staying,outside,occupancy):
 wd=date.fromisoformat(day).weekday()
 return [1.,staying/100.,outside/100.,occupancy/100.,math.sin(2*math.pi*wd/7),math.cos(2*math.pi*wd/7)]
def fit(rows):
 # Ridge regression via Gaussian elimination. Only caller-selected prior rows enter training.
 xs=[features(r['day'],r['staying'],r['outside'],r['occupancy']) for r in rows];n=6
 a=[[sum(x[i]*x[j] for x in xs)+(0.5 if i==j and i else 0) for j in range(n)] for i in range(n)]
 b=[sum(x[i]*r['consumed'] for x,r in zip(xs,rows)) for i in range(n)]
 for i in range(n):
  pivot=max(range(i,n),key=lambda j:abs(a[j][i]));a[i],a[pivot]=a[pivot],a[i];b[i],b[pivot]=b[pivot],b[i]
  if abs(a[i][i])<1e-10:return None
  scale=a[i][i];a[i]=[v/scale for v in a[i]];b[i]/=scale
  for j in range(n):
   if j==i:continue
   f=a[j][i];a[j]=[x-f*y for x,y in zip(a[j],a[i])];b[j]-=f*b[i]
 return b
def predict(rows,day,staying,outside,occupancy):
 if len(rows)<3:return None,'Manual: insufficient history',None
 if len(rows)<20:return round(sum(r['consumed'] for r in rows)/len(rows),2),'Historical average (3–19 eligible records)',None
 w=fit(rows)
 if w is None:return round(sum(r['consumed'] for r in rows)/len(rows),2),'Historical average (model could not fit)',None
 v=sum(a*b for a,b in zip(w,features(day,staying,outside,occupancy)))
 return round(max(0,v),2),'AI: ridge regression (experimental)',w

def history_row(c,d):
 day,service,staying,outside,occupancy,source=context(d)
 if day>date.today().isoformat():raise ValueError('Outcome date cannot be in the future')
 iid=num(d,'item_id',True);item_for(c,iid,service)
 prepared=num(d,'prepared');consumed=num(d,'consumed');waste=num(d,'waste');stockout=num(d,'stockout',True,1)
 if consumed+waste>prepared+1e-8:raise ValueError('Consumed plus waste exceeds prepared/stocked quantity')
 st=str(d.get('stockout_time','')).strip() or None
 if st:
  try:datetime.strptime(st,'%H:%M')
  except ValueError:raise ValueError('Stockout time must use HH:MM')
 unmet=None if d.get('unmet') in [None,''] else num(d,'unmet',True)
 c.execute('INSERT INTO history(item_id,day,service,staying,outside,occupancy,prepared,consumed,waste,stockout,stockout_time,unmet,source) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',(iid,day,service,staying,outside,occupancy,prepared,consumed,waste,stockout,st,unmet,source))

class Handler(BaseHTTPRequestHandler):
 def log_message(self,*args):pass
 def send(self,status,obj,headers=None):
  raw=json.dumps(obj).encode();self.send_response(status)
  self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(raw)));self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff')
  for k,v in (headers or {}).items():self.send_header(k,v)
  self.end_headers();self.wfile.write(raw)
 def body(self):
  n=int(self.headers.get('Content-Length','0'))
  if n<1 or n>2000000:raise ValueError('Request must be between 1 byte and 2 MB')
  data=json.loads(self.rfile.read(n))
  if not isinstance(data,dict):raise ValueError('Expected JSON object')
  return data
 def user(self,c):
  cookies=dict(x.strip().split('=',1) for x in self.headers.get('Cookie','').split(';') if '=' in x)
  token=cookies.get('fr_session','')
  return c.execute('SELECT u.id,u.name,u.email,u.role,s.csrf FROM users u JOIN sessions s ON u.id=s.user_id WHERE s.token=? AND s.expires>?',(hashlib.sha256(token.encode()).hexdigest(),time.time())).fetchone()
 def do_GET(self):self.handle_request(False)
 def do_POST(self):self.handle_request(True)
 def handle_request(self,post):
  try:
   path=urlparse(self.path).path
   if not path.startswith('/api/'):
    if post:return self.send(405,{'error':'Method not allowed'})
    name={'/':'guest.html','/guest':'guest.html','/admin':'admin.html','/style.css':'style.css','/app.js':'app.js'}.get(path)
    if not name:return self.send(404,{'error':'Not found'})
    raw=(ROOT/'static'/name).read_bytes();self.send_response(200)
    self.send_header('Content-Type',{'html':'text/html','css':'text/css','js':'application/javascript'}[name.split('.')[-1]]+'; charset=utf-8');self.send_header('Content-Length',str(len(raw)))
    self.send_header('Content-Security-Policy',"default-src 'self'; script-src 'self'; style-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'");self.send_header('X-Content-Type-Options','nosniff');self.end_headers();self.wfile.write(raw);return
   with connect() as c:
    u=self.user(c);d=self.body() if post else {}
    if post:
     origin=self.headers.get('Origin')
     if origin and urlparse(origin).netloc!=self.headers.get('Host'):return self.send(403,{'error':'Cross-origin request denied'})
     if path not in ['/api/login','/api/register'] and (not u or not hmac.compare_digest(self.headers.get('X-CSRF-Token',''),u['csrf'])):return self.send(403,{'error':'Session expired. Sign in again.'})
    if path=='/api/login' and post:
     key=self.client_address[0];now=time.time();attempts=self.server.attempts.setdefault(key,[]);attempts[:]=[t for t in attempts if now-t<300]
     if len(attempts)>=15:return self.send(429,{'error':'Too many attempts. Wait five minutes.'})
     attempts.append(now);row=c.execute('SELECT * FROM users WHERE email=?',(str(d.get('email','')).lower().strip(),)).fetchone()
     if not row or not verify(str(d.get('password','')),row['password']):return self.send(401,{'error':'Incorrect email or password'})
     token=secrets.token_urlsafe(32);csrf=secrets.token_urlsafe(32)
     c.execute('DELETE FROM sessions WHERE expires<?',(now,));c.execute('INSERT INTO sessions VALUES(?,?,?,?)',(hashlib.sha256(token.encode()).hexdigest(),row['id'],csrf,now+28800));attempts.clear()
     return self.send(200,{'role':row['role']},{'Set-Cookie':'fr_session='+token+'; HttpOnly; SameSite=Strict; Path=/; Max-Age=28800'+('; Secure' if os.environ.get('COOKIE_SECURE')=='1' else '')})
    if path=='/api/register' and post:
     email=textval(d,'email',200).lower();pw=textval(d,'password',200)
     if '@' not in email or len(pw)<12:raise ValueError('Use an email and password of at least 12 characters')
     c.execute('INSERT INTO users(name,email,password,role) VALUES(?,?,?,?)',(textval(d,'name'),email,password_hash(pw),'guest'));return self.send(201,{'ok':True})
    if path=='/api/me':return self.send(200,dict(u) if u else None)
    if path=='/api/menu' and not post:return self.send(200,[dict(r) for r in c.execute('SELECT * FROM items WHERE available=1')])
    if not u:return self.send(401,{'error':'Please sign in'})
    if path=='/api/logout' and post:
     c.execute('DELETE FROM sessions WHERE user_id=?',(u['id'],));return self.send(200,{'ok':True},{'Set-Cookie':'fr_session=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0'})
    if path=='/api/interests':
     if post:
      if u['role']!='guest':return self.send(403,{'error':'Guest account required'})
      day=dayval(d.get('day'));service=d.get('service');iid=num(d,'item_id',True);item_for(c,iid,service,True)
      if day<date.today().isoformat():raise ValueError('Select today or a future date')
      qty=num(d,'quantity',maximum=100)
      c.execute('INSERT INTO interests(user_id,item_id,day,service,quantity) VALUES(?,?,?,?,?) ON CONFLICT(user_id,item_id,day,service) DO UPDATE SET quantity=excluded.quantity',(u['id'],iid,day,service,qty));return self.send(200,{'ok':True})
     return self.send(200,[dict(r) for r in c.execute('SELECT g.*,i.name,i.unit FROM interests g JOIN items i ON i.id=g.item_id WHERE user_id=? AND quantity>0 ORDER BY day,service',(u['id'],))])
    if u['role'] not in ['manager','chef']:return self.send(403,{'error':'Staff access required'})
    if path=='/api/state' and not post:
     result={}
     for name,sql in [('items','SELECT * FROM items ORDER BY name'),('history','SELECT h.*,i.name,i.unit FROM history h JOIN items i ON i.id=h.item_id ORDER BY day DESC'),('plans','SELECT p.*,i.name,i.unit FROM plans p JOIN items i ON i.id=p.item_id ORDER BY day DESC'),('interests','SELECT g.day,g.service,i.name,i.unit,SUM(g.quantity) quantity FROM interests g JOIN items i ON i.id=g.item_id WHERE g.quantity>0 GROUP BY g.day,g.service,g.item_id'),('audit','SELECT a.*,u.name FROM audit a LEFT JOIN users u ON u.id=a.actor ORDER BY a.id DESC LIMIT 100')]:result[name]=[dict(r) for r in c.execute(sql)]
     return self.send(200,result)
    if path=='/api/items' and post:
     if u['role']!='manager':return self.send(403,{'error':'Manager access required'})
     services=d.get('services');kind=d.get('kind')
     if not isinstance(services,list) or not services or any(s not in SERVICES for s in services):raise ValueError('Select at least one valid service')
     if kind not in ['Food','Fresh drink','Packaged drink']:raise ValueError('Invalid item type')
     c.execute('INSERT INTO items(name,unit,kind,services) VALUES(?,?,?,?)',(textval(d,'name'),textval(d,'unit',30),kind,json.dumps(sorted(set(services)))));audit(c,u['id'],'Item created',{'name':d['name']});return self.send(201,{'ok':True})
    if path=='/api/availability' and post:
     if u['role']!='manager':return self.send(403,{'error':'Manager access required'})
     c.execute('UPDATE items SET available=? WHERE id=?',(num(d,'available',True,1),num(d,'id',True)));audit(c,u['id'],'Availability changed',d);return self.send(200,{'ok':True})
    if path=='/api/history' and post:
     history_row(c,d);audit(c,u['id'],'Outcome recorded',d);return self.send(201,{'ok':True})
    if path=='/api/import' and post:
     reader=csv.DictReader(io.StringIO(textval(d,'csv',1800000)));accepted=0;errors=[]
     for line,row in enumerate(reader,2):
      if line>5002:raise ValueError('Maximum 5000 CSV rows per upload')
      try:history_row(c,row);accepted+=1
      except (ValueError,sqlite3.IntegrityError) as e:errors.append({'line':line,'error':'Duplicate record or invalid item' if isinstance(e,sqlite3.IntegrityError) else str(e)})
     audit(c,u['id'],'CSV imported',{'accepted':accepted,'rejected':len(errors)})
     return self.send(200,{'submitted':accepted+len(errors),'accepted':accepted,'rejected':len(errors),'errors':errors})
    if path=='/api/forecast' and post:
     day,service,staying,outside,occupancy,source=context(d)
     if day<date.today().isoformat():raise ValueError('Planning date must be today or later')
     created=0
     for item in c.execute('SELECT * FROM items WHERE available=1').fetchall():
      if service not in json.loads(item['services']):continue
      rows=[dict(r) for r in c.execute('SELECT * FROM history WHERE item_id=? AND service=? AND source=? AND day<? AND stockout=0 ORDER BY day',(item['id'],service,source,day))]
      val,method,weights=predict(rows,day,staying,outside,occupancy)
      snap={'history_ids':[r['id'] for r in rows],'training_rows':rows,'weights':weights,'model':'ridge-v1','warning':'Stockout rows excluded. Unmet demand is not estimated. Guest interests are not model inputs.'}
      cur=c.execute('INSERT OR IGNORE INTO plans(item_id,day,service,staying,outside,occupancy,source,forecast,method,snapshot,quantity) VALUES(?,?,?,?,?,?,?,?,?,?,?)',(item['id'],day,service,staying,outside,occupancy,source,val,method,json.dumps(snap),val));created+=cur.rowcount
     audit(c,u['id'],'Forecast generated',{'day':day,'service':service,'created':created,'source':source});return self.send(200,{'created':created,'message':'Existing plans preserved; new plans created for eligible items.'})
    if path=='/api/plan' and post:
     pid=num(d,'id',True);version=num(d,'version',True);row=c.execute('SELECT * FROM plans WHERE id=?',(pid,)).fetchone()
     if not row:raise ValueError('Plan not found')
     action=d.get('action')
     if action=='approve':
      if u['role']!='manager':return self.send(403,{'error':'Only a manager can approve'})
      if row['quantity'] is None or row['status']=='Approved':raise ValueError('Enter a quantity before approval; approved plans are locked')
      cur=c.execute("UPDATE plans SET status='Approved',approved_by=?,version=version+1 WHERE id=? AND version=?",(u['id'],pid,version))
     elif action=='adjust':
      if row['status']=='Approved':raise ValueError('Approved plans are locked')
      cur=c.execute('UPDATE plans SET quantity=?,reason=?,version=version+1 WHERE id=? AND version=?',(num(d,'quantity'),textval(d,'reason',500),pid,version))
     else:raise ValueError('Invalid plan action')
     if cur.rowcount!=1:return self.send(409,{'error':'Plan changed. Refresh before saving.'})
     audit(c,u['id'],'Plan '+action,{'before':dict(row),'request':d});return self.send(200,{'ok':True})
    if path=='/api/evaluate' and post:
     cutoff=dayval(d.get('cutoff'));source=d.get('source')
     if source not in ['Real','Synthetic']:raise ValueError('Choose a data source')
     reports=[]
     for it in c.execute('SELECT * FROM items'):
      for service in json.loads(it['services']):
       train=[dict(r) for r in c.execute('SELECT * FROM history WHERE item_id=? AND service=? AND source=? AND day<? AND stockout=0 ORDER BY day',(it['id'],service,source,cutoff))]
       test=[dict(r) for r in c.execute('SELECT * FROM history WHERE item_id=? AND service=? AND source=? AND day>=? AND stockout=0 ORDER BY day',(it['id'],service,source,cutoff))]
       if len(train)<20 or not test:continue
       errors=[];base=[];actual=sum(r['consumed'] for r in test);mean=sum(r['consumed'] for r in train)/len(train)
       for r in test:
        v,_,_=predict(train,r['day'],r['staying'],r['outside'],r['occupancy']);errors.append(abs(v-r['consumed']));base.append(abs(mean-r['consumed']))
       reports.append({'item':it['name'],'unit':it['unit'],'service':service,'train':len(train),'test':len(test),'ai_wape':round(sum(errors)/actual*100,2) if actual else None,'baseline_wape':round(sum(base)/actual*100,2) if actual else None})
     audit(c,u['id'],'Evaluation',{'cutoff':cutoff,'source':source,'reports':reports});return self.send(200,{'source':source,'cutoff':cutoff,'results':reports,'note':'Fixed training period before cutoff. Stockout rows excluded; actual consumption is not uncensored demand. No cross-unit totals.'})
    return self.send(404,{'error':'Endpoint not found'})
  except (ValueError,KeyError,TypeError,json.JSONDecodeError) as e:self.send(400,{'error':str(e)})
  except sqlite3.IntegrityError:self.send(409,{'error':'Duplicate record or invalid reference. Existing data was preserved.'})
  except Exception as e:
   print('Server error:',type(e).__name__,str(e));self.send(500,{'error':'Could not save or load. Check the server console and retry.'})

def main():
 parser=argparse.ArgumentParser();parser.add_argument('--port',type=int,default=8000);parser.add_argument('--host',default='127.0.0.1');parser.add_argument('--create-user',choices=['manager','chef']);args=parser.parse_args();init()
 if args.create_user:
  import getpass
  name=input('Name: ').strip();email=input('Email: ').strip().lower();pw=getpass.getpass('Password (12+ characters): ')
  if not name or '@' not in email or len(pw)<12:raise SystemExit('Invalid name, email or password')
  with connect() as c:c.execute('INSERT INTO users(name,email,password,role) VALUES(?,?,?,?)',(name,email,password_hash(pw),args.create_user))
  print('Staff account created.');return
 server=ThreadingHTTPServer((args.host,args.port),Handler);server.attempts={}
 print(f'Admin: http://{args.host}:{args.port}/admin\nGuest: http://{args.host}:{args.port}/guest\nCtrl+C to stop. Local prototype; no public deployment configured.')
 try:server.serve_forever()
 except KeyboardInterrupt:server.server_close()
if __name__=='__main__':main()
