import unittest,tempfile,threading,urllib.request,urllib.error,http.cookiejar,json
from pathlib import Path
from datetime import date,timedelta
import app
class Client:
 def __init__(self,base):self.base=base;self.op=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()));self.csrf=''
 def call(self,path,data=None):
  req=urllib.request.Request(self.base+'/api/'+path,data=json.dumps(data).encode() if data is not None else None,headers={'Content-Type':'application/json','X-CSRF-Token':self.csrf})
  try:
   with self.op.open(req) as r:return r.status,json.load(r)
  except urllib.error.HTTPError as r:return r.code,json.load(r)
 def login(self,email):
  status,_=self.call('login',{'email':email,'password':'test-password-123'});assert status==200
  _,u=self.call('me');self.csrf=u['csrf']
class AppTest(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();app.DB=Path(self.tmp.name)/'test.db';app.init()
  with app.connect() as c:
   for role in ['manager','chef','guest']:c.execute('INSERT INTO users(name,email,password,role) VALUES(?,?,?,?)',(role,role+'@test.local',app.password_hash('test-password-123'),role))
  self.server=app.ThreadingHTTPServer(('127.0.0.1',0),app.Handler);self.server.attempts={};self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start();self.base='http://127.0.0.1:'+str(self.server.server_port)
  self.manager=Client(self.base);self.manager.login('manager@test.local')
 def tearDown(self):self.server.shutdown();self.server.server_close();self.thread.join();self.tmp.cleanup()
 def item(self):
  self.assertEqual(self.manager.call('items',{'name':'Idli','unit':'pieces','kind':'Food','services':['Breakfast']})[0],201)
  return self.manager.call('state')[1]['items'][0]['id']
 def row(self,i,day=None):return dict(item_id=i,day=day or date.today().isoformat(),service='Breakfast',staying=40,outside=10,occupancy=70,prepared=100,consumed=90,waste=10,stockout=0,source='Synthetic')
 def test_permissions_csrf_and_guest_ownership(self):
  i=self.item();guest=Client(self.base);guest.login('guest@test.local')
  self.assertEqual(guest.call('state')[0],403)
  self.assertEqual(guest.call('items',{'name':'Bad'})[0],403)
  self.assertEqual(guest.call('interests',dict(item_id=i,day=date.today().isoformat(),service='Breakfast',quantity=2))[0],200)
  other=Client(self.base);self.assertEqual(other.call('register',dict(name='Other',email='other@test.local',password='test-password-123'))[0],201);other.login('other@test.local');self.assertEqual(other.call('interests')[1],[])
  old=self.manager.csrf;self.manager.csrf='wrong';self.assertEqual(self.manager.call('history',self.row(i))[0],403);self.manager.csrf=old
  chef=Client(self.base);chef.login('chef@test.local');self.assertEqual(chef.call('availability',dict(id=i,available=0))[0],403)
 def test_outcome_validation_duplicates_and_csv(self):
  i=self.item();r=self.row(i);r['waste']=11;self.assertEqual(self.manager.call('history',r)[0],400);r['waste']=10
  self.assertEqual(self.manager.call('history',r)[0],201);self.assertEqual(self.manager.call('history',r)[0],409)
  cols=list(r);day=(date.today()-timedelta(days=1)).isoformat();r2={**r,'day':day};csv=','.join(cols)+'\n'+','.join(str(r[k]) for k in cols)+'\n'+','.join(str(r2[k]) for k in cols)
  _,result=self.manager.call('import',{'csv':csv});self.assertEqual((result['accepted'],result['rejected']),(1,1))
  with app.connect() as c:self.assertEqual(c.execute('SELECT count(*) FROM history').fetchone()[0],2)
 def test_plan_lifecycle_and_concurrency(self):
  i=self.item();d={k:v for k,v in self.row(i).items() if k in ['day','service','staying','outside','occupancy','source']}
  self.assertEqual(self.manager.call('forecast',d)[1]['created'],1);self.assertEqual(self.manager.call('forecast',d)[1]['created'],0)
  p=self.manager.call('state')[1]['plans'][0];self.assertIsNone(p['forecast'])
  self.assertEqual(self.manager.call('plan',dict(id=p['id'],version=1,action='approve'))[0],400)
  self.assertEqual(self.manager.call('plan',dict(id=p['id'],version=1,action='adjust',quantity=50,reason='Chef estimate'))[0],200)
  self.assertEqual(self.manager.call('plan',dict(id=p['id'],version=1,action='adjust',quantity=60,reason='Stale edit'))[0],409)
  chef=Client(self.base);chef.login('chef@test.local');self.assertEqual(chef.call('plan',dict(id=p['id'],version=2,action='approve'))[0],403)
  self.assertEqual(self.manager.call('plan',dict(id=p['id'],version=2,action='approve'))[0],200)
  self.assertEqual(self.manager.call('plan',dict(id=p['id'],version=3,action='adjust',quantity=5,reason='Bad'))[0],400)
 def test_forecast_evaluation_isolation(self):
  i=self.item()
  for n in range(35):
   day=(date.today()-timedelta(days=40-n)).isoformat();r=self.row(i,day);r['staying']=20+n;r['consumed']=2*r['staying'];r['prepared']=r['consumed']+10;r['stockout']=1 if n==0 else 0
   self.assertEqual(self.manager.call('history',r)[0],201)
  cutoff=(date.today()-timedelta(days=10)).isoformat();_,ev=self.manager.call('evaluate',dict(cutoff=cutoff,source='Synthetic'));self.assertEqual(ev['results'][0]['train'],29);self.assertEqual(ev['results'][0]['test'],5)
  self.assertEqual(self.manager.call('evaluate',dict(cutoff=cutoff,source='Real'))[1]['results'],[])
  self.manager.call('forecast',dict(day=date.today().isoformat(),service='Breakfast',staying=60,outside=10,occupancy=70,source='Synthetic'))
  p=self.manager.call('state')[1]['plans'][0];self.assertIn('ridge',p['method']);snap=json.loads(p['snapshot']);self.assertEqual(len(snap['training_rows']),34);self.assertTrue(all(r['stockout']==0 for r in snap['training_rows']))
 def test_menu_service_mapping(self):
  self.item();self.assertEqual(self.manager.call('items',dict(name='Juice',unit='litres',kind='Fresh drink',services=['Lunch','Dinner']))[0],201)
  _,s=self.manager.call('state');drink=next(i for i in s['items'] if i['name']=='Juice')
  guest=Client(self.base);guest.login('guest@test.local');self.assertEqual(guest.call('interests',dict(item_id=drink['id'],day=date.today().isoformat(),service='Breakfast',quantity=1))[0],400)
  self.manager.call('availability',dict(id=drink['id'],available=0));self.assertEqual(len(guest.call('menu')[1]),1)
if __name__=='__main__':unittest.main(verbosity=2)
