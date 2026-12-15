"""Experimental RSS subscriber. Only explicit NTE codes with unambiguous status are accepted."""
import json, re, sys, urllib.request, hashlib, xml.etree.ElementTree as ET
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
req=urllib.request.Request(URL,headers={'User-Agent':'GAMETRACKER personal RSS subscriber/0.94','Accept':'application/rss+xml, application/xml, text/xml'})
with urllib.request.urlopen(req,timeout=25) as r: raw=r.read(2_000_000)
items=parse(raw)
if not items: raise SystemExit('No recognized explicit NTE code records; retained prior data (feed format unverified).')
old=json.loads(P.read_text()); merged={e['id']:e for e in old['events']}; merged.update({e['id']:e for e in items}); P.write_text(json.dumps({'schema':1,'events':list(merged.values()),'mode':'rss','checked':datetime.now(timezone.utc).isoformat()},ensure_ascii=False,indent=2)+'\n')
