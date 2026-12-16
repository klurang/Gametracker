"""Experimental RSS subscriber. Only explicit NTE codes with unambiguous status are accepted."""
import json, re, sys, urllib.request, hashlib, xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path
from datetime import datetime, timezone, timedelta
P=Path(__file__).resolve().parents[1]/'data/codes.json'
URL='https://gachafeed.moe/codes.xml'
KST=timezone(timedelta(hours=9))
def parse(raw):
    root=ET.fromstring(raw)
    if root.tag not in ('rss','{http://www.w3.org/2005/Atom}feed'): raise ValueError('Unexpected feed')
    result=[]
    for item in list(root.iter('item'))+list(root.iter('{http://www.w3.org/2005/Atom}entry')):
        fields={x.tag.split('}')[-1]:''.join(x.itertext()).strip() for x in item}
        title=fields.get('title',''); link=fields.get('link',''); game=fields.get('game','')
        if not (re.search(r'neverness\s+to\s+everness|이환',title+' '+game,re.I) or re.search(r'gachafeed\.moe/(?:ko/)?nte/',link)): continue
        code=fields.get('code','')
        if not code:
            m=re.fullmatch(r'(?:Neverness to Everness|이환)\s*[:–—-]\s*([A-Za-z0-9_-]{4,64})',title,re.I)
            if m: code=m[1]
        if not re.fullmatch(r'[A-Za-z0-9_-]{4,64}',code): continue
        status=fields.get('status','').lower(); end=''
        expiry=fields.get('expires') or fields.get('expiry') or fields.get('expiration') or ''
        if expiry:
            try:
                dt=datetime.fromisoformat(expiry.replace('Z','+00:00'))
                if dt.tzinfo is None: continue
                end=dt.astimezone(KST).strftime('%Y-%m-%dT%H:%M')
            except ValueError: continue
        if status in ('expired','inactive','invalid'): active=False
        elif status in ('active','working','valid') or end: active=not end or end>datetime.now(KST).strftime('%Y-%m-%dT%H:%M')
        else: continue
        result.append(dict(id='gf-'+hashlib.sha256(('nte:'+code).encode()).hexdigest()[:20],game='nte',type='code',title=code,code=code,end=end,active=active,url='https://gachafeed.moe/nte/codes/',source='gachafeed'))
    return result
if '--test' in sys.argv:
    x=parse(b'<rss><channel><item><title>Neverness to Everness: TEST123</title><status>active</status></item><item><title>Neverness to Everness: OLD123</title><status>expired</status></item></channel></rss>'); assert len(x)==2 and x[0]['active'] and not x[1]['active']; print('fixture OK'); sys.exit()
schedule=P.with_name('nte.json')
try:
    data=json.loads(schedule.read_text(encoding='utf-8'))
    print('NTE schedule audit: mode=',data.get('mode'),'verified=',data.get('verified'))
    for e in data.get('events',[]):
        print('SCHEDULE',e.get('type'),e.get('title'),e.get('start'),'~',e.get('end'),'kind=',e.get('pickupKind',''), 'preview=',e.get('preview',False))
except (OSError,ValueError) as exc:
    print('Schedule audit unavailable:',exc)
req=urllib.request.Request(URL,headers={'User-Agent':'GAMETRACKER personal RSS subscriber/0.95','Accept':'application/rss+xml, application/xml, text/xml'})
with urllib.request.urlopen(req,timeout=25) as r: raw=r.read(2_000_000)
items=parse(raw)
if not items:
    root=ET.fromstring(raw)
    records=[x for x in root.iter() if x.tag.split('}')[-1] in ('item','entry')]
    print('RSS diagnostic: root=',root.tag,'records=',len(records),'bytes=',len(raw))
    print('Record fields:',dict(Counter(x.tag.split('}')[-1] for item in records for x in item)))
    matches=[]
    for item in records:
        sample=ET.tostring(item,encoding='unicode')
        if re.search(r'neverness|이환|/nte/|\bNTE\b',sample,re.I): matches.append(sample)
    print('Possible NTE records:',len(matches))
    for sample in (matches[:3] if matches else [ET.tostring(x,encoding='unicode') for x in records[:2]]):
        print('Record example:',sample[:1800])
    print('No verified NTE code records; prior data retained. No inference of zero active codes.')
    sys.exit(0)
old=json.loads(P.read_text()); merged={e['id']:e for e in old['events']}; merged.update({e['id']:e for e in items}); P.write_text(json.dumps({'schema':1,'events':list(merged.values()),'mode':'rss','checked':datetime.now(timezone.utc).isoformat()},ensure_ascii=False,indent=2)+'\n')
