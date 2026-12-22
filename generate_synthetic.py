"""Optional synthetic fixture. Writes CSV only; never inserts into the application."""
import csv,random,argparse
from datetime import date,timedelta
p=argparse.ArgumentParser(description=__doc__);p.add_argument('--item-id',type=int,required=True);p.add_argument('--service',choices=['Breakfast','Lunch','Dinner','Snacks'],required=True);p.add_argument('--output',default='synthetic-history.csv');a=p.parse_args();rng=random.Random(42)
with open(a.output,'w',newline='',encoding='utf-8') as f:
 w=csv.writer(f);w.writerow(['item_id','day','service','staying','outside','occupancy','prepared','consumed','waste','stockout','stockout_time','unmet','source'])
 for n in range(60):
  day=date.today()-timedelta(days=60-n);staying=rng.randint(20,80);outside=rng.randint(0,20);occupancy=min(100,staying+10);consumed=round(max(0,staying*1.4+outside*.9+rng.uniform(-5,5)),2);waste=round(rng.uniform(2,8),2);prepared=round(consumed+waste,2)
  w.writerow([a.item_id,day,a.service,staying,outside,occupancy,prepared,consumed,waste,0,'','','Synthetic'])
print('Created',a.output,'with 60 labelled SYNTHETIC rows. These are not hotel observations.')
