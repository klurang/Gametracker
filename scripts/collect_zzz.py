"""Zenless public Korean news adapter. One listing supplies article bodies and image URLs."""
import datetime as dt
import hashlib
import json
import re
import sys
import urllib.request
from html.parser import HTMLParser
from pathlib import Path
from zoneinfo import ZoneInfo
from event_rules import mark_attendance
from pickup_kind import previous_round_item, reconcile, identity

KST=ZoneInfo('Asia/Seoul')
BASE='https://zenless.hoyoverse.com/ko-kr/news/'
API='https://sg-public-api-static.hoyoverse.com/content_v2_user/app/3e9196a4b9274bd7/getContentList?iChanId=288&iPageSize=100&iPage=1&sLangKey=ko-kr'
OUT=Path('data/zzz.json')
STAMP=r'20\d{2}/\d{1,2}/\d{1,2}\s+\d{1,2}:\d{2}'
VER=r'(\d+\.\d+)\s*버전'
NAME=r'[「『](.+?)[」』]'
HOST='https://fastcdn.hoyoverse.com/content-v2/nap/'

class Article(HTMLParser):
    def __init__(self,raw):
        super().__init__();self.parts=[];self.images=[];self.feed(raw)
    def handle_starttag(self,tag,attrs):
        if tag in ('p','br','div','li','h2','h3'):self.parts.append('\n')
        if tag=='img':
            src=dict(attrs).get('src','')
            if src.startswith(HOST):
                self.images.append(src);self.parts.append('\nIMG '+src+'\n')
    def handle_data(self,data):self.parts.append(data)
    @property
    def text(self):return ''.join(self.parts)

def fetch(url=API):
    req=urllib.request.Request(url,headers={'User-Agent':'Gametracker public news reader','Accept':'application/json'})
    with urllib.request.urlopen(req,timeout=15) as f:
        j=json.load(f)
    if j.get('retcode')!=0 or not j.get('data',{}).get('list'):raise ValueError('Invalid ZZZ official listing')
    return j['data']['list']

def stamp(s):
    day,clock=s.split()
    if clock.startswith('24:'):
        return (dt.datetime.strptime(day+' 00:'+clock[3:],'%Y/%m/%d %H:%M')+dt.timedelta(days=1)).isoformat(timespec='minutes')
    return dt.datetime.strptime(s,'%Y/%m/%d %H:%M').isoformat(timespec='minutes')

def row(kind,title,start,end,url,**kw):
    key='|'.join([kind,title,start[:10]])
    return dict(id='zzz-'+hashlib.sha256(key.encode()).hexdigest()[:20],game='zzz',type=kind,
                title=title,start=start,end=end,url=url,source='zzz-official',done=False,**kw)

def name_key(s):
    return re.sub(r'[^가-힣a-z0-9]','',s.casefold())

def span(text,versions,v=''):
    halves=re.split(r'[~～∼]',text,maxsplit=1)
    if len(halves)!=2:return None
    a,b=halves
    m=re.search(STAMP,a);n=re.search(STAMP,b)
    vid=re.search(VER,a)
    version=versions.get(vid[1] if vid else v,{})
    start=stamp(m[0]) if m else version.get('open','') if re.search(r'업데이트\s*(?:이후|후)',a) else ''
    end=stamp(n[0]) if n else (version.get('end') or version.get('nextDate','')[:10]) if re.search(r'버전\s*종료|점검\s*전',b) else ''
    return (start,end) if start and end and start<end else None

def patch_info(title,body):
    v=re.search(VER,title)
    a=re.search(r'업데이트 시작 시간\]\s*('+STAMP+r')',body)
    if not v or not a:return None
    end=re.search(re.escape(v[1])+r'\s*버전 종료 시각은\s*('+STAMP+r')',body)
    duration=re.search(r'예상 소요 시간:\s*(\d+)시간',body)
    start=stamp(a[1])
    opening=(dt.datetime.fromisoformat(start)+dt.timedelta(hours=int(duration[1]))).isoformat(timespec='minutes') if duration else start
    return v[1],dict(start=start,open=opening,end=stamp(end[1]) if end else '',title=title)

def event(title,body,period,url,image='',preview=False):
    if not period:return None
    e=row('event',title,*period,url,preview=preview)
    if len(period[1])==10:e.update(untilUpdate=True,versionEndKind='estimated')
    mark_attendance(e,title,body)
    # Single login to receive a limited S agent is a gift, not a daily attendance event.
    if re.search(r'(?:로그인\s*(?:시|하면)|무료(?:로)?\s*(?:획득|지급)).{0,55}한정\s*S급\s*에이전트\s*\[',body):
        e['freeCharacter']=True;e.pop('attendance',None)
    if e.get('freeCharacter'):e.pop('taskEligible',None)
    if re.search(r'리두\s*펀드|시즌\s*패스|배틀\s*패스',title):e['seasonPass']=True
    if any(e.get(k) for k in ('attendance','seasonPass','returnEvent','topUpEvent')):return None
    if image:e.update(image=image,imageKind='official-card',imageSource=url)
    return e

def patch_events(body,versions,v,url):
    m=re.search(r'\d+\.\s*신규 이벤트\s*\n(.*?)(?=\n\d+\.\s|\Z)',body,re.S)
    if not m:return
    # A new item has a name on its own line, followed by a description and period.
    for b in re.split(r'\n\s*•\s*',m[1]):
        title,sep,rest=b.strip().partition('\n')
        if not sep or len(title)>100:continue
        p=re.search(r'이벤트 기간\s*:\s*([^\n]+)',rest)
        if p:
            e=event(title,rest,span(p[1],versions,v),url,preview=True)
            if e:yield e

def pickup_sections(body,versions,v):
    """Per-channel period and distinct agent/weapon sections; no global-period requirement."""
    common=re.search(r'변조 이벤트 기간은\s*([^\n]+)',body)
    shared=span(common[1],versions,v) if common else None
    headings=list(re.finditer(r'「([^」]+)」\s*변조 이벤트(?=\s|$)',body))
    for i,m in enumerate(headings):
        text=body[m.end():headings[i+1].start() if i+1<len(headings) else len(body)]
        agent=re.search(r'한정\s*S급\s*에이전트\s*\[([^\]（(]+)[^\n]*',text)
        if not agent:continue
        local=re.search(r'이벤트 기간\s*:\s*([^\n]+)',text)
        period=span(local[1],versions,v) if local else shared
        # Official website: agent description -> banner, not adjacent W-engine.
        pic=re.match(r'\s+IMG (https://[^\s]+)',text[agent.end():])
        images=re.findall(r'^IMG (https://[^\s]+)',text,re.M)
        yield agent[1].strip(),period,pic[1] if pic else images[0] if len(images)==1 else ''

def official_picks(body,versions,v,url):
    for title,period,pic in pickup_sections(body,versions,v):
        if not period:continue
        e=row('pickup',title,*period,url,preview=False,**({'pickupKind':'collab'} if title in ('로빈','카프카') and v=='3.4' else {}))
        if pic:e.update(image=pic,imageKind='official-card',imageSource=url,imageMatch='after-heading-v2')
        if len(period[1])==10:e.update(untilUpdate=True,versionEndKind='estimated')
        yield e

def official_pickup_art(rows,body,versions,v,url,anchor):
    """A missing/changed period format cannot block a verified banner replacement.
    Only a unique, current/near-future round can receive undated art."""
    for title,period,pic in pickup_sections(body,versions,v):
        if not pic or period:continue
        matches=pickup_art_rounds(rows, title, None, anchor, versions, v)
        if len(matches)==1:
            matches[0].update(image=pic,imageKind='official-card',imageSource=url,imageMatch='after-heading-v2')

def pickup_art_rounds(rows,title,period,anchor,versions,v):
    candidates=[e for e in rows.values() if e['type']=='pickup' and name_key(e['title'])==name_key(title)]
    if period:
        return [e for e in candidates if ((e.get('noticePeriod') or {}).get('start') or e['start'])[:10]==period[0][:10]]
    version=versions.get(v,{})
    start=(version.get('open') or version.get('start') or '')[:10]
    end=(version.get('end') or version.get('nextDate') or '')[:10]
    day=anchor.isoformat() if isinstance(anchor,dt.date) else str(anchor)[:10]
    future=(dt.date.fromisoformat(day)+dt.timedelta(days=14)).isoformat()
    return [e for e in candidates if e['start'][:10]<=future and (e.get('end') or e['start'])[:10]>=day
            and (not start or e['start'][:10]>=start) and (not end or e['start'][:10]<end)]

def announcement(title,body,anchor,url):
    v=re.search(VER,title)
    m=re.search(r'특별 방송이\s*(\d{1,2})월\s*(\d{1,2})일\s*(\d{1,2}:\d{2})\(KST\)',body)
    if not v or not m:return None
    year=anchor.year+(anchor.month==12 and int(m[1])==1)
    when=dt.datetime.fromisoformat(f'{year}-{int(m[1]):02d}-{int(m[2]):02d}T{m[3]}').isoformat(timespec='minutes')
    name=re.search(re.escape(v[1])+r'\s*버전\s*「([^」]+)」',title)
    return row('broadcast',v[1]+' 버전 특별 방송',when,'',url,noticeUrl=url,preview=False,versionTitle=v[1]+' 버전'+(' 「'+name[1]+'」' if name else ' 업데이트'))

def merge(rows,e):
    old=previous_round_item(rows.values(),e) if e['type']=='pickup' else next((r for r in rows.values() if r['type']==e['type'] and name_key(r['title'])==name_key(e['title']) and r['start'][:10]==e['start'][:10]),None)
    if old:
        if e.get('preview') and not old.get('preview'):return
        e['id']=old['id']
        if e['type']=='pickup':
            if old.get('pickupKind') in ('collab','rerun'):e['pickupKind']=old['pickupKind']
            e=reconcile(old,e)
        if old.get('image') and (not e.get('image') or (old.get('imageKind')=='official-card' and e.get('imageKind')!='official-card')):
            for k in ('image','imageKind','imageSource','imageMatch'):
                if k in old:e[k]=old[k]
        if old.get('freeCharacter'):e['freeCharacter']=True
    rows[e['id']]=e

def save(doc):
    OUT.parent.mkdir(exist_ok=True)
    tmp=OUT.with_suffix('.tmp');tmp.write_text(json.dumps(doc,ensure_ascii=False,indent=2)+'\n');tmp.replace(OUT)

def collect(items=None,now=None,art=True):
    now=now or dt.datetime.now(KST)
    today=now.date();cut=(today-dt.timedelta(days=75)).isoformat()
    old=json.loads(OUT.read_text()) if OUT.exists() else {}
    rows={e['id']:e for e in old.get('events',[])}
    items=fetch() if items is None else items
    if not items:raise ValueError('Empty ZZZ news')
    versions=old.get('versions',{});parsed=[];previews=[];announces={}
    for x in reversed(items):
        if x.get('dtStartTime','')[:10]<cut:continue
        title=x['sTitle'].strip()
        if not re.search(r'업데이트 공지|기간 한정 채널|이벤트 설명|특별 방송|웹\s*이벤트|드롭스|Drops',title):continue
        a=Article(x['sContent']);url=BASE+str(x['iInfoId'])
        anchor=dt.date.fromisoformat(x['dtStartTime'][:10])
        parsed.append((x,title,a,url,anchor))
        if '업데이트 공지' in title and (info:=patch_info(title,a.text)):
            v,record=info;versions[v]=dict(record,url=url)
            import os
            if os.getenv('GT_VERSIONS')=='1' and Path('.version-input').is_dir():
                with Path('.version-input/zzz.jsonl').open('a',encoding='utf8') as f:
                    print(json.dumps(dict(version=v,title=title.split(' 업데이트 공지')[0],kind='patch',url=url,dates=[record['start'][:10]],anchor=anchor.isoformat(),images=[]),ensure_ascii=False),file=f)
        if '특별 방송 예고' in title and (e:=announcement(title,a.text,anchor,url)):
            announces[re.search(VER,title)[1]]=e;merge(rows,e)
        if '특별 방송' in title and re.search('정보 일람|총정리|요약',title):
            previews.append((x,title,a,url,anchor))
    # Next version uses the actual previous end. If not specified, store a 42-day
    # prediction internally, never override an explicit subsequent patch.
    for v,record in list(versions.items()):
        end=record.get('end') or (dt.datetime.fromisoformat(record['start'])+dt.timedelta(days=42)).isoformat(timespec='minutes')
        record['nextDate']=end
        merge(rows,row('update',record['title'].split(' 업데이트 공지')[0],record['start'][:10],'',record['url'],preview=False,maintenance=record['start'],actualStart=record['open']))
        for nv,ann in announces.items():
            if nv in versions or ann['start'][:10]<=record['start'][:10] or not 0<=(dt.date.fromisoformat(end[:10])-dt.date.fromisoformat(ann['start'][:10])).days<=28:continue
            if record.get('end'):
                merge(rows,row('update',ann.get('versionTitle',nv+' 버전 업데이트'),end[:10],'',ann['noticeUrl'],preview=True,maintenance=end))
    excluded=set()
    for x,title,a,url,anchor in parsed:
        v=re.search(VER,title);v=v[1] if v else ''
        # Exclude even a previously stored event when its detailed notice is
        # published later. Do not suppress other ordinary web/Drop campaigns.
        n=re.search(r'「(.+?)」',title)
        if n and re.search(r'이벤트 설명|웹\s*이벤트|드롭스|Drops',title,re.I):
            probe={'type':'event','game':'zzz','title':n[1]}
            mark_attendance(probe,n[1],a.text)
            if any(probe.get(k) for k in ('returnEvent','topUpEvent','seasonPass')) or (probe.get('attendance') and not probe.get('freeCharacter') and not re.search(r'로그인\s*(?:시|하면).{0,55}한정\s*S급\s*에이전트',a.text)):
                excluded.add(name_key(n[1]))
                continue
        if '업데이트 공지' in title and v in versions:
            for e in patch_events(a.text,versions,v,url):merge(rows,e)
        elif '기간 한정 채널' in title:
            for e in official_picks(a.text,versions,v,url):merge(rows,e)
            official_pickup_art(rows,a.text,versions,v,url,anchor)
        elif '이벤트 설명' in title:
            n=re.search(r'^「(.+)」\s*이벤트 설명',title)
            p=re.search(r'\[이벤트 기간\]\s*([^\n]+)',a.text)
            if n and p:
                e=event(n[1],a.text,span(p[1],versions,v),url,a.images[0] if a.images else '')
                if e:merge(rows,e)
        elif re.search(r'웹\s*이벤트|드롭스|Drops',title,re.I):
            # Web/Drop notices supplement the same scheduled event if the
            # version notice already supplied its start boundary.
            n=re.search(r'「(.+?)」',title)
            prior=next((e for e in rows.values() if e['type']=='event' and n and name_key(e['title'])==name_key(n[1]) and e.get('end','')[:10]>=anchor.isoformat()),None)
            if prior:
                e=dict(prior,url=url,preview=False,taskEligible=False)
                if a.images:e.update(image=a.images[0],imageKind='official-card',imageSource=url)
                merge(rows,e)
            else:
                p=re.search(r'\[이벤트 기간\]\s*([^\n]+)',a.text)
                if n and p and (period:=span(p[1],versions,v)):
                    e=event(n[1],a.text,period,url,a.images[0] if a.images else '')
                    if e:e['taskEligible']=False;merge(rows,e)
    rows={k:e for k,e in rows.items() if e['type']!='event' or (name_key(e['title']) not in excluded and not any(e.get(f) for f in ('attendance','returnEvent','topUpEvent','seasonPass')))}
    if art:
        from zzz_preview import process
        process(rows,versions,previews,now)
    from pickup_kind import classify
    classify(rows.values(),old.get('events',[]))
    # Preserve official round history and any PickupGG values through reconcile.
    doc=dict(schema=1,game='zzz',events=sorted(rows.values(),key=lambda r:(r['start'],r['id'])),versions=versions)
    if not versions or not rows:raise ValueError('No verified ZZZ version/news')
    save(doc);print('ZZZ notices',len(parsed),'errors 0; events',len(rows))
    return doc

def test():
    versions={'3.4':dict(open='2026-12-02T12:00',end='2027-01-13T07:00')}
    assert span('3.4 버전 업데이트 후 ~ 2027/01/12 15:59(KST)',versions)==('2026-12-02T12:00','2027-01-12T15:59')
    assert not event('출석','누적 7일 로그인 시 보상',('2026-12-02','2027-01-01'),'u')
    assert event('특별한 손님','로그인 시 한정 S급 에이전트 [로빈] 획득',('2026-12-02','2027-01-01'),'u')['freeCharacter']
    assert not event('시사회 답례','누적 충전 시 보상',('2026-12-02','2027-01-01'),'u')
    assert not event('복귀 초대','복귀 또는 신규 로프꾼 초대 시 보상',('2026-12-02','2027-01-01'),'u')
    assert not event('리두 펀드','',('2026-12-02','2027-01-01'),'u')
    from zzz_preview import phase_span
    assert phase_span('변조 기간: 1월 121 13:00 ~ 1월 12일 15:59(KST)',dt.date(2026,11,20),versions['3.4'])==('2027-01-01T13:00','2027-01-12T15:59')
    assert phase_span('변조 기간: 1월 13일 업데이트 후 ~ 2월 2일 15:59(KST)',dt.date(2026,12,30),{})==('2027-01-13','2027-02-02T15:59')
    assert patch_info('3.4 버전 업데이트 공지','[업데이트 시작 시간] 2026/12/02 07:00(KST) 예상 소요 시간: 5시간 3.4 버전 종료 시각은 2027/01/13 07:00(KST)')[1]['end']=='2027-01-13T07:00'
    notice=('「채널 A」 변조 이벤트\n이벤트 기간: 2027/01/01 13:00(KST) ~ 2027/01/21 15:59(KST)\n'
            '한정 S급 에이전트 [캐릭터A(전기)]의 변조 획득 확률 증가\nIMG https://example.test/a.jpg\n'
            '「무기」 변조 이벤트\n한정 S급 W-엔진 [무기]\nIMG https://example.test/w.jpg\n'
            '「채널 B」 변조 이벤트\n이벤트 기간: 2027/01/01 13:00(KST) ~ 2027/01/12 15:59(KST)\n'
            '한정 S급 에이전트 [캐릭터B(물리)]의 변조 획득 확률 증가\nIMG https://example.test/b.jpg')
    parsed=list(official_picks(notice,versions,'3.4','u'))
    assert [(p['title'],p['end'],p['image']) for p in parsed]==[
        ('캐릭터A','2027-01-21T15:59','https://example.test/a.jpg'),
        ('캐릭터B','2027-01-12T15:59','https://example.test/b.jpg')]
    e=parsed[0];e['ggPeriod']={'start':e['start'],'end':e['end']}
    rr={e['id']:e}
    no_period='「채널 A」 변조 이벤트\n한정 S급 에이전트 [캐릭터A(전기)]\nIMG https://example.test/new.jpg'
    official_pickup_art(rr,no_period,versions,'3.4','u',dt.date(2026,12,30))
    assert e['image']=='https://example.test/new.jpg' and e['end']=='2027-01-21T15:59'
    from zzz_preview import lounge_cards,card_match
    parts=['「채널 A」 변조 이벤트',{'image':'https://example.test/a.jpg'},'이벤트 기간: 2027/01/01 13:00(KST) ~ 2027/01/21 15:59(KST)','한정 S급 에이전트 [캐릭터A(전기)]의 변조 획득 확률 증가']
    assert lounge_cards('3.4 버전 기간 한정 채널',parts,versions,'u')[0]['period'][1]=='2027-01-21T15:59'
    assert card_match({'name':'유기','aliases':['유기','휴기'],'matchMode':'exact-name'},['휴기'])=='휴기'
    print('ZZZ parser tests OK')

if __name__=='__main__':
    if '--test' in sys.argv:test()
    else:collect()
