"""GAMETRACKER v0.96: Gachafeed RSS subscriber (NTE only)."""
import hashlib
import json
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone, date
from pathlib import Path
from urllib.parse import urlparse

P = Path(__file__).resolve().parents[1] / 'data/codes.json'
URL = 'https://gachafeed.moe/codes.xml'
KST = timezone(timedelta(hours=9))
CODE = re.compile(r'[A-Za-z0-9_-]{4,64}')
NAMES = {'neverness to everness', 'nte', '이환'}
SILVER_NAMES = {'silver palace','silverpalace','실버 팰리스'}

def parse(raw, now=None):
    now = now or datetime.now(KST)
    root = ET.fromstring(raw)
    if root.tag != 'rss' or root.find('channel') is None:
        raise ValueError('Unexpected RSS format')
    records = root.findall('./channel/item')
    result, matched, unsupported = [], 0, 0
    for item in records:
        fields = {x.tag.split('}')[-1]: ''.join(x.itertext()).strip() for x in item}
        title, link = fields.get('title', ''), fields.get('link', '')
        u = urlparse(link)
        m = re.fullmatch(r'(.+?)\s+code\s*:\s*([A-Za-z0-9_-]{4,64})', title, re.I)
        category = fields.get('category', '').casefold().strip()
        path = u.path.strip('/').split('/')
        nte_link = u.scheme == 'https' and u.hostname == 'gachafeed.moe' and path in (['nte','codes'], ['ko','nte','codes'])
        silver_link = u.scheme == 'https' and u.hostname == 'gachafeed.moe' and path in (['silverpalace','codes'], ['ko','silverpalace','codes'])
        names = SILVER_NAMES if silver_link or category in SILVER_NAMES else NAMES
        slug, game = ('silverpalace','silver') if names is SILVER_NAMES else ('nte','nte')
        if not (nte_link or silver_link or category in names or (m and m[1].casefold().strip() in names)):
            continue
        matched += 1
        if not m or not CODE.fullmatch(m[2]) or not (silver_link if game=='silver' else nte_link) or m[1].casefold().strip() not in names:
            unsupported += 1
            continue
        code = m[2]
        desc = fields.get('description', '').strip()
        # The observed feed contains date-only expiry, with no timezone/time.
        # Never invent a time. Keep that day's code until the date has passed in KST.
        # A date-only deadline is stored separately, not as a fabricated exact time.
        expiry_date = ''
        end = ''
        active = True
        d = re.fullmatch(r'Expires\s+(\d{4}-\d{2}-\d{2})\.?', desc, re.I)
        if d:
            try:
                expiry_date = date.fromisoformat(d[1]).isoformat()
                active = expiry_date >= now.astimezone(KST).date().isoformat()
            except ValueError:
                unsupported += 1
                continue
        elif re.fullmatch(r'(?:expired|invalid|inactive)\.?', desc, re.I):
            active = False
        elif desc and not re.fullmatch(r'(?:no expir(?:y|ation)(?: date)?(?: specified| announced| known)?|expiry unknown|expiration unknown|unknown expiry|no known expiry|no expiration date known)\.?', desc, re.I):
            unsupported += 1
            continue
        # RSS entry indicates reported code, not independent in-game validation.
        result.append(dict(id='gf-'+hashlib.sha256((slug+':'+code).encode()).hexdigest()[:20],game=game,type='code',title=code,code=code,end=end,expiryDate=expiry_date,active=active,url=f'https://gachafeed.moe/{slug}/codes/',source='gachafeed'))
    return result, len(records), matched, unsupported

def merge(old, incoming, now):
    merged = {e['id']:e for e in old if isinstance(e,dict) and 'id' in e}
    for e in incoming:
        merged[e['id']] = e
    today = now.astimezone(KST).date().isoformat()
    for e in merged.values():
        if e.get('expiryDate') and e['expiryDate'] < today:
            e['active'] = False
        if e.get('end') and e['end'] <= now.astimezone(KST).strftime('%Y-%m-%dT%H:%M'):
            e['active'] = False
    return list(merged.values())

def test():
    now = datetime(2026,12,16,12,tzinfo=KST)
    def item(game, slug, code, desc):
        return f'<item><title>{game} code: {code}</title><link>https://gachafeed.moe/{slug}/codes/</link><guid isPermaLink="false">{slug}:{code}</guid><category>{game}</category><description>{desc}</description></item>'
    def feed(*items): return ('<rss><channel>'+''.join(items)+'</channel></rss>').encode()
    other = item('Epic Seven','epic7','E7WC2026GG','Expires 2026-12-31')
    a = item('Neverness to Everness','nte','TEST123','Expires 2026-12-31')
    b = item('Neverness to Everness','nte','OLD123','Expires 2026-12-15')
    c = item('Neverness to Everness','nte','TODAY123','Expires 2026-12-16')
    d = item('Neverness to Everness','nte','BAD123','Expires 2026-99-99')
    rows,total,matched,bad = parse(feed(other,a,b,c,d),now)
    assert (total,matched,bad)==(5,4,1)
    assert [e['active'] for e in rows]==[True,False,True]
    assert rows[0]['end']=='' and rows[0]['expiryDate']=='2026-12-31'
    assert parse(feed(other),now)==([],1,0,0)
    assert len(merge(rows,rows,now))==3
    assert not merge(rows,[],now+timedelta(days=1))[2]['active']
    assert len(merge(rows,[],now))==3
    assert parse(feed(item('Silver Palace','silverpalace','SPTEST','Expires 2026-12-31')),now)[0][0]['game']=='silver'
    print('RSS format, NTE/Silver filter, no-match, expiry, deduplication and retention tests OK')

def main():
    now = datetime.now(KST)
    req = urllib.request.Request(URL,headers={'User-Agent':'GAMETRACKER personal RSS subscriber/0.96','Accept':'application/rss+xml, application/xml, text/xml'})
    with urllib.request.urlopen(req,timeout=25) as r:
        raw = r.read(2_000_001)
    if len(raw)>2_000_000: raise ValueError('RSS exceeds size limit')
    items,total,matched,unsupported = parse(raw,now)
    old = json.loads(P.read_text(encoding='utf-8'))
    if old.get('schema')!=1 or not isinstance(old.get('events'),list): raise ValueError('Invalid existing code data')
    prior=old['events']
    if not any(e.get('game')=='silver' for e in prior):
        seeds=[]
        for code in ('SP1214','SP777','SP888','SILVERPALACE1214'):
            seeds.append(dict(id='gf-'+hashlib.sha256(('silverpalace:'+code).encode()).hexdigest()[:20],game='silver',type='code',title=code,code=code,end='',expiryDate='2026-12-21' if code=='SILVERPALACE1214' else '',active=True,url='https://gachafeed.moe/silverpalace/codes/',source='gachafeed',note='2026-12-16 출처 확인본 · 게임 내 사용 미검증'))
        prior=merge(prior,seeds,now)
    events = merge(prior,items,now)
    print(f'RSS OK: {total} records; Supported games matched={matched}; parsed={len(items)}; unsupported={unsupported}')
    if matched==0: print('No supported game records in current RSS window; prior records retained (not proof that no active codes exist).')
    if unsupported: print('Unrecognized supported entries skipped; prior records retained.')
    print(f'Stored supported codes: {sum(bool(e.get("active")) for e in events)} reported active, {len(events)} total')
    if events != old['events']:
        payload = dict(schema=1,events=events,mode='rss',checked=now.astimezone(timezone.utc).isoformat())
        tmp=P.with_suffix('.tmp'); tmp.write_text(json.dumps(payload,ensure_ascii=False,indent=2)+'\n',encoding='utf-8'); tmp.replace(P)
    else: print('No data changes; existing JSON retained.')

if __name__=='__main__':
    if '--test' in sys.argv: test()
    else:
        try: main()
        except Exception as exc:
            print('RSS collection failed; prior data retained:',exc,file=sys.stderr)
            sys.exit(1)
