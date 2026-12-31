"""GAMETRACKER: Gachafeed RSS subscriber (NTE/Silver) with reviewed expiry correction."""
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
        def norm(x): return re.sub(r'[\s_-]+','',x.casefold())
        aliases = {norm(n):('silverpalace','silver') for n in SILVER_NAMES}
        aliases.update({norm(n):('nte','nte') for n in NAMES})
        aliases.update({norm(n):('wuwa','ww') for n in ('Wuthering Waves','wuwa','명조','명조: 워더링 웨이브')})
        aliases.update({norm(n):('endfield','endfield') for n in ('Arknights: Endfield','Arknights Endfield','endfield','명일방주: 엔드필드')})
        aliases.update({norm(n):('zzz','zzz') for n in ('Zenless Zone Zero','zzz','젠레스 존 제로','젠존제')})
        aliases.update({norm(n):('czn','cza') for n in ('Chaos Zero Nightmare','czn','카오스 제로 나이트메어','카제나')})
        aliases.update({norm(n):('nikke','nikke') for n in ('NIKKE','Goddess of Victory: NIKKE','승리의 여신: 니케','니케')})
        path = u.path.strip('/').split('/')
        link_game = aliases.get(norm(path[-2])) if len(path)>=2 and path[-1]=='codes' and u.scheme=='https' and u.hostname=='gachafeed.moe' else None
        guid = re.fullmatch(r'([^:]+):([A-Za-z0-9_-]{4,64})',fields.get('guid',''))
        signals = [x for x in (link_game, aliases.get(norm(fields.get('category',''))), aliases.get(norm(m[1])) if m else None, aliases.get(norm(guid[1])) if guid else None) if x]
        if not signals: continue
        matched += 1
        def reject(reason):
            print('RSS skipped:',reason,repr({k:fields.get(k,'')[:220] for k in ('title','link','guid','category','description')}))
        if len(set(signals))!=1:
            unsupported += 1; reject('conflicting game identifiers'); continue
        slug,game=signals[0]
        candidates = [x for x in (m[2] if m and aliases.get(norm(m[1]))==signals[0] else None, guid[2] if guid and aliases.get(norm(guid[1]))==signals[0] else None) if x]
        if not candidates or len({x.casefold() for x in candidates})!=1:
            unsupported += 1; reject('missing or conflicting code'); continue
        code=candidates[0]
        desc = fields.get('description', '').strip()
        # The observed feed contains date-only expiry, with no timezone/time.
        # Never invent a time. Keep that day's code until the date has passed in KST.
        # A date-only deadline is stored separately, not as a fabricated exact time.
        expiry_date = ''
        end = ''
        active = True
        d = re.search(r'(?:^|[·•;|]\s*|\s+-\s+)Expires(?:\s+on|:)?\s+(\d{4}-\d{2}-\d{2})\.?\s*$', desc, re.I)
        if d:
            try:
                expiry_date = date.fromisoformat(d[1]).isoformat()
                active = expiry_date >= now.astimezone(KST).date().isoformat()
                if (game,code.upper()) in REVIEWED_EXPIRY:
                    active = REVIEWED_EXPIRY[(game,code.upper())] > now.astimezone(KST).strftime('%Y-%m-%dT%H:%M')
            except ValueError:
                unsupported += 1
                reject('invalid expiry date')
                continue
        elif re.fullmatch(r'(?:expired|invalid|inactive)\.?', desc, re.I):
            active = False
        elif desc and not re.fullmatch(r'(?:no expir(?:y|ation)(?: date)?(?: specified| announced| known)?|expiry unknown|expiration unknown|unknown expiry|no known expiry|no expiration date known)\.?', desc, re.I):
            # Reward-only descriptions do not establish an expiration date.
            if re.search(r'\b(?:expir\w*|invalid|inactive|revoked)\b', desc, re.I):
                unsupported += 1
                reject('unrecognized expiry status')
                continue
            print('RSS code with unknown expiry:', game, code)
        # RSS entry indicates reported code, not independent in-game validation.
        result.append(dict(id='gf-'+hashlib.sha256((slug+':'+code).encode()).hexdigest()[:20],game=game,type='code',title=code,code=code,end=end,expiryDate=expiry_date,active=active,url=f'https://gachafeed.moe/{slug}/codes/',source='gachafeed',note='만료일 미확인 · 게임 내 사용 미검증' if not expiry_date and active else ''))
    return result, len(records), matched, unsupported

# Reviewed launch-code deadline: 2026-12-21 23:59 UTC+8 = 2026-12-22 00:59 KST.
# https://www.gachatiers.com/ko/silver-palace/codes/
REVIEWED_EXPIRY = {('silver', 'SILVERPALACE1214'): '2026-12-22T00:59'}

def merge(old, incoming, now):
    merged = {e['id']:dict(e) for e in old if isinstance(e,dict) and 'id' in e}
    for e in incoming:
        previous = merged.get(e['id'], {})
        if not e.get('expiryDate') and not e.get('end'):
            e = dict(e)
            for key in ('expiryDate', 'end'):
                if previous.get(key): e[key] = previous[key]
            if previous.get('active') is False: e['active'] = False
        merged[e['id']] = e
    today = now.astimezone(KST).date().isoformat()
    for e in merged.values():
        reviewed = REVIEWED_EXPIRY.get((e.get('game'), str(e.get('code','')).upper()))
        if reviewed:
            e['end'] = reviewed
            e['expiryDate'] = reviewed[:10]
            if e.get('note','').startswith('만료일 미확인'):
                e['note'] = '게임 내 사용 미검증'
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
    assert parse(feed(item('Zenless Zone Zero','zzz','TESTZZZ','Expires 2026-12-31')),now)[0][0]['game']=='zzz'
    assert parse(feed(item('Arknights: Endfield','endfield','TESTEF','Expires 2026-12-31')),now)[0][0]['game']=='endfield'
    assert parse(feed(item('Wuthering Waves','wuwa','TESTWW','Expires 2026-12-31')),now)[0][0]['game']=='ww'
    assert not parse(feed(item('Azur Promilia','azurpromilia','TESTAZ','')),now)[0]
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
    assert parse(feed(item('Silver Palace','silver-palace','SPTEST','Expires 2026-12-31')),now)[0][0]['game']=='silver'
    assert parse(feed('<item><title>New code</title><guid>silver-palace:SPTEST</guid><category>Silver Palace</category><description>Expires on 2026-12-31</description></item>'),now)[0][0]['code']=='SPTEST'
    unknown = parse(feed(item('Silver Palace','silverpalace','JPOOH','Purple Character EXP ×2, Ounces ×20,000')),now)
    assert unknown[2:] == (1,0) and unknown[0][0]['expiryDate'] == '' and unknown[0][0]['active']
    known = parse(feed(item('Silver Palace','silverpalace','JPOOH','Expires 2026-12-31')),now)[0]
    assert merge(known,unknown[0],now)[0]['expiryDate']=='2026-12-31'
    launch, _, matched, bad = parse(feed(item('Silver Palace','silverpalace','SILVERPALACE1214','Reactor Crystal ×1600 · Expires 2026-12-21')),now)
    assert (matched,bad)==(1,0) and len(launch)==1
    generic = parse(feed(item('Silver Palace','silverpalace','FUTURE123','Reward ×10 · Expires 2027-01-10')),now)[0][0]
    assert generic['expiryDate']=='2027-01-10' and generic['end']==''
    assert not merge([generic],[],datetime(2027,1,11,tzinfo=KST))[0]['active']
    corrected = merge([],launch,now)[0]
    assert corrected['end']=='2026-12-22T00:59' and corrected['expiryDate']=='2026-12-22'
    assert merge([corrected],[],datetime(2026,12,22,0,58,tzinfo=KST))[0]['active']
    assert not merge([corrected],[],datetime(2026,12,22,0,59,tzinfo=KST))[0]['active']
    assert merge([corrected],launch,now)[0]['end']==corrected['end']
    print('Reviewed Silver launch expiry tests OK')
    print('RSS format, NTE/Silver/WW filter, no-match, expiry, deduplication and retention tests OK')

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
            seeds.append(dict(id='gf-'+hashlib.sha256(('silverpalace:'+code).encode()).hexdigest()[:20],game='silver',type='code',title=code,code=code,end='',expiryDate='2026-12-22' if code=='SILVERPALACE1214' else '',active=True,url='https://gachafeed.moe/silverpalace/codes/',source='gachafeed',note='2026-12-16 출처 확인본 · 게임 내 사용 미검증'))
        prior=merge(prior,seeds,now)
    # The rolling RSS may no longer include the previously listed code.
    if not any(e.get('game')=='ww' for e in prior+items):
        code='WUTHERINGGIFT'
        prior=prior+[dict(id='gf-'+hashlib.sha256(('wuwa:'+code).encode()).hexdigest()[:20],
            game='ww',type='code',title=code,code=code,end='',expiryDate='',active=True,
            url='https://gachafeed.moe/wuwa/codes/',source='gachafeed',note='2026-12-20 GachaFeed 확인 · 게임 내 사용 미검증')]
    events = merge(prior,items,now)
    print('WW codes RSS',sum(e['game']=='ww' for e in items),'active',sum(e['game']=='ww' and bool(e.get('active')) for e in events))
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
