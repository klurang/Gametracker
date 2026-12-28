"""Version calendar shared by the official news adapters. Dates are never forecast."""
import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import unicodedata
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

KST=ZoneInfo('Asia/Seoul')
DATA=Path('data')
TMP=Path('.version-input')
LEDGER=DATA/'version-calendar.json'
GAMES=('nte','silver','azur','ww','zzz')
VER=re.compile(r'(?<![\d.])(?:v(?:er\.?)?\s*(\d+\.\d+(?:\.\d+)?)|(\d+\.\d+(?:\.\d+)?)\s*버전)(?![\d.])',re.I)
PRE=re.compile(r'미리\s*보기|프리뷰|방송\s*(?:총?\s*정리|요약)|버전\s*(?:일정표|PV|트레일러|업데이트 소개)|특별\s*방송',re.I)
PATCH=re.compile(r'패치\s*노트|업데이트\s*(?:상세|내용|내역|안내|공지|정보)|버전\s*업데이트\s*$')
SKIP=re.compile(r'긴급|임시\s*점검|핫픽스|버그\s*수정|오류\s*수정|추가\s*점검|점검\s*(?:연장|보상)|사전\s*다운로드')
WHEN=re.compile(r'(?<![\d.])(?:(20\d\d)\s*[년./-]\s*)?(\d{1,2})\s*(?:월\s*(\d{1,2})\s*일|[./-]\s*(\d{1,2})(?![\d.]))')
LIVE=r'(?:정식\s*)?(?:업데이트|출시|오픈|개방|개시|시작|공개|찾아옵니다)'
HOSTS={'nte':{'nte.perfectworld.com','images.nte.perfectworld.com'},
       'silver':{'s.elementagames.com'},'azur':{'dszw1qtcnsa5e.cloudfront.net'},
       'ww':{'nng-phinf.pstatic.net'},'zzz':{'fastcdn.hoyoverse.com'}}
def load(path,default):
    return json.loads(path.read_text(encoding='utf8')) if path.exists() else default

def save(path,value):
    tmp=path.with_suffix('.tmp')
    tmp.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    tmp.replace(path)

def clean(text):
    return re.sub(r'[^\S\n]+',' ',unicodedata.normalize('NFKC',text).replace('\u200b','')).strip()

def version(text):
    found={m[1] or m[2] for m in VER.finditer(clean(text))}
    return next(iter(found)) if len(found)==1 else ''

def heading(text):
    return next((s.strip() for s in text.splitlines()[:40] if len(s)<180 and version(s) and (PRE.search(s) or PATCH.search(s) or '점검' in s)),'')

def kind(title):
    if SKIP.search(title) or not version(title):return ''
    if re.search(r'점검|사전\s*공지',title):return 'maintenance'
    if PRE.search(title):return 'preview'
    if PATCH.search(title) and not re.search('예고|예정|안내 방송|미리보기|소개|사전|개발자|일정 안내|보상|수정 사항|프리로드',title):return 'patch'
    return ''

def label(v,text):
    name=re.search(re.escape(v)+r'\s*버전\s*[「『〈<]([^」』〉>\n]{1,65})[」』〉>]',text)
    return v+' 버전'+(' 「'+name[1]+'」' if name else ' 업데이트')

def dates(title,body,anchor,ocr=False):
    """Only an explicitly labelled date or the date of a version recap title."""
    v=version(title)
    if not v:return set()
    body=re.sub(r'((?:업데이트|출시)\s*(?:일자|예정일|일정|일)?\s*[:：]?)\n+\s*(?=\d)',r'\1 ',body)
    if ocr:body=re.sub(r'업\s*데\s*이\s*트','업데이트',body)
    result=set()
    for i,line in enumerate([title]+clean(body).splitlines()):
        if not line or len(line)>240:continue
        if re.search(r'티저|트레일러 공개|PV 공개|방송 예정|방송 공개|사전 체험|OST|굿즈|상점|스킨',line,re.I):continue
        if VER.search(line) and version(line)!=v:continue
        if re.search(r'픽업|이벤트|모집|튜닝|복각|방송\s*(?:일시|시간)|점검|리딤|쿠폰|마감|등록\s*기간|생방송|라이브|방송\s*(?:예고|시작)|사전\s*(?:예약|다운로드)',line):continue
        if re.search(r'[~～∼]',line):continue
        for m in WHEN.finditer(line):
            if any(a.start()<m.end() and m.start()<a.end() for a in VER.finditer(line)):continue
            left=line[:m.start()].strip()
            right=line[m.end():].strip()
            explicit=(re.match(r'^(?:\([월화수목금토일]\)\s*)?(?:에\s*)?'+LIVE,right)
                      or re.search(r'(?:업데이트|출시|오픈)\s*(?:예정일|일자|일|일정|날짜|예정)?\s*[:：-]?\s*$',left))
            if re.search(r'방송|라이브',line) and not re.search(r'업데이트|출시',line):continue
            if re.search('사전|테스트|방송일|점검',right[:10]):continue
            if not explicit and not (not i and re.search('콘텐츠 미리 보기|버전 PV',title,re.I)
                                     and re.search(r'월.*일',m[0]) and not re.search('방송|예고',title)):continue
            if i and not re.search('업데이트|출시|오픈|개방',line):continue
            if ocr and not re.search('업데이트|출시',line):continue
            if i and not VER.search(line) and not re.search(r'업데이트|출시|버전',line):continue
            if ocr and not m[1] and '월' not in m[0]:continue
            try:
                y=int(m[1] or anchor.year)
                month=int(m[2]);day=int(m[3] or m[4])
                if not m[1] and anchor.month==12 and month==1:y+=1
                if not m[1] and anchor.month==1 and month==12:y-=1
                date=dt.date(y,month,day)
            except ValueError:continue
            if -40<=(date-anchor).days<=75:result.add(date.isoformat())
    return result

def offer(game,title,body,url,images=(),anchor=None):
    if not TMP.is_dir() or os.getenv('GT_VERSIONS')!='1':return
    title=clean(title)
    typ=kind(title)
    if not typ:return
    if typ=='patch' and re.search(r'픽업|공연|튜닝|이벤트|보상|상점|쿠폰|모집',title):return
    v=version(title)
    day=anchor or dt.datetime.now(KST).date()
    found=dates(title,'',day) or dates(title,body,day)
    if not found and typ=='maintenance':
        for line in clean(body).splitlines():
            if re.search(r'점검\s*(?:일시|시간|기간)',line) and len(line)<130:
                m=WHEN.search(line)
                if m and ('월' in m[0] or m[1]):
                    found.update(dates(title,'업데이트 일자: '+m[0],day))
    entry=dict(version=v,title=label(v,title+'\n'+body[:450]),url=url,kind=typ,
               dates=sorted(found),anchor=day.isoformat(),images=list(dict.fromkeys(
                  src for src in images if isinstance(src,str) and src.startswith('https://')
                  and urlsplit(src).hostname in HOSTS[game]))[:5] if typ=='preview' else [])
    with (TMP/(game+'.jsonl')).open('a',encoding='utf8') as f:
        print(json.dumps(entry,ensure_ascii=False),file=f)

def video(game,title,desc,url,published):
    if not published or not (PRE.search(title) or '버전 소개' in title):return
    v=version(title)
    if not v or SKIP.search(title) or re.search(r'캐릭터|무기|예고 방송|방송 예고',title):return
    found=dates(title,'',published.date()) or dates(title,desc,published.date())
    if len(found)!=1:return
    return dict(game=game,type='update',title=label(v,title+'\n'+desc[:400]),start=next(iter(found)),
        end='',preview=True,source=game+'-official',url=url,done=False,note='',code='',
        id=game+'-'+hashlib.sha256(('version|'+v).encode()).hexdigest()[:20])

def scan(game,url):
    from pickup_banner_store import download
    from PIL import Image,ImageOps
    from io import BytesIO
    data=download(url,HOSTS[game])
    with Image.open(BytesIO(data)) as im:
        if im.width*im.height>42000000 or im.width<450 or im.height<200:return ''
        img=ImageOps.autocontrast(im.crop((0,0,im.width,min(3500,im.height))).convert('L'))
        img.thumbnail((1900,3400))
        buf=BytesIO();img.save(buf,'PNG')
    return subprocess.run(['tesseract','stdin','stdout','-l','kor+eng','--psm','6'],
           input=buf.getvalue(),capture_output=True,timeout=15,check=True).stdout.decode('utf8')

def evidence(day,rows):
    when=dt.date.fromisoformat(day)
    prior=[r['start'][:10] for r in rows if r['type']=='update' and r.get('start') and r['start'][:10]<day]
    gap=(when-dt.date.fromisoformat(max(prior))).days if prior else None
    picks=[r for r in rows if r['type']=='pickup']
    front=any(r.get('start','')[:10]==day for r in picks)
    end=any((r.get('end') or '')[:10] in (day,(when-dt.timedelta(days=1)).isoformat()) for r in picks)
    return gap,front,end

def ocr_date(game,record,cache,rows,deadline):
    result=set();direct=False
    for src in record['images']:
        key=hashlib.sha256((game+'|'+record['version']+'|'+src).encode()).hexdigest()
        if key not in cache:
            if time.monotonic()>deadline:return
            try:
                text=scan(game,src)
                found=dates(record['title'],text,dt.date.fromisoformat(record['anchor']),True)
                # A matching printed version plus an explicit release label is
                # independent of the cadence, including first and special versions.
                named=any(version(line)==record['version'] and dates(record['title'],line,dt.date.fromisoformat(record['anchor']),True) for line in text.splitlines())
                cache[key]=dict(days=sorted(found),named=named)
            except Exception as ex:
                print('Version OCR deferred',game,record['version'],type(ex).__name__)
                return
        result.update(cache[key]['days'])
        direct |= cache[key]['named']
    if len(result)==1:
        day=next(iter(result))
        gap,front,end=evidence(day,rows)
        if direct or gap in (21,35,42,49) or front or end:return day
    print('Version OCR review',game,record['version'],sorted(result))

# Verified launch dates for games whose opening notices omit the version number.
LAUNCHES={
    'azur': ('1.0','2026-11-26','https://azurpromilia.nexon.com/events/2026/07/milestone'),
}

def consolidate(game,old,rows,records,video_rows,book,today,deadline):
    """Keep the first calendar day. Never derive a release from cadence or pickups."""
    states=book.setdefault('versions',{}).setdefault(game,{})
    cache=book.setdefault('ocr',{})
    other=[r for r in rows if r.get('type')!='update' or not version(r['title'])]
    for r in old+rows:
        if r['type']!='update' or not r.get('start'):continue
        v=version(r['title'])
        if not v:continue
        if v not in states:
            states[v]=dict(row=dict(r),link='preview' if r.get('preview') else 'fallback')
        if r.get('end') and 'T' in r['end']:
            states[v]['maintenanceEnd']=r['end']
    if game in LAUNCHES:
        v,day,url=LAUNCHES[game]
        if v not in states and day<=today.isoformat():
            launch=dict(game=game,type='update',title=v+' 버전 정식 출시',start=day,end='',
                id=game+'-'+hashlib.sha256(('version|'+v).encode()).hexdigest()[:20],
                url=url,preview=False,source=game+'-official',done=False,note='',code='')
            states[v]=dict(row=launch,link='fallback')
            print('Version launch',game,v,day)
    versions=set(states)|{r['version'] for r in records}
    videos={}
    for r in video_rows:
        if r['type']=='update' and r.get('start') and (v:=version(r['title'])):
            if -40<=(dt.date.fromisoformat(r['start'][:10])-today).days<=75:
                versions.add(v);videos.setdefault(v,[]).append(r)
    for v in sorted(versions,key=lambda x:tuple(map(int,x.split('.')))):
        items=[r for r in records if r['version']==v]
        patches=[r for r in items if r['kind']=='patch']
        state=states.get(v)
        if not state:
            identified=[(d,r) for r in items if r['kind']=='preview' for d in r['dates']]
            if not identified:
                identified=[(r['start'][:10],r) for r in videos.get(v,[])]
            if not identified:
                identified=[(d,r) for r in items if r['kind']!='preview' for d in r['dates']]
            if not identified:
                for r in items:
                    if r['images']:
                        d=ocr_date(game,r,cache,other+[s['row'] for s in states.values()],deadline)
                        if d:identified.append((d,r))
            if len({d for d,r in identified})!=1:
                if identified:print('Conflicting release dates, skipped',game,v)
                continue
            day,ref=identified[0]
            row=dict(game=game,type='update',title=ref['title'],start=day,end='',url=ref['url'],
                id=game+'-'+hashlib.sha256(('version|'+v).encode()).hexdigest()[:20],
                preview=True,source=game+'-official',done=False,note='',code='')
            state=states[v]=dict(row=row,link='preview')
        row=state['row']
        row.update(start=row['start'][:10],end='',note='')
        row.pop('startLabel',None)
        if '/channel/' in row.get('url','') and state['link']!='patch':
            resolved=next((r for r in items+videos.get(v,[]) if
                (r.get('kind')=='preview' and row['start'] in r.get('dates',[])) or
                r.get('start','')[:10]==row['start']),None)
            if resolved:row['url']=resolved['url']
        if state['link']=='fallback' and not any(r['url']==row.get('url') for r in patches):
            preview=next((r for r in items if r['kind']=='preview' and row['start'] in r['dates']),None)
            if preview and '정식 출시' not in row['title']:
                row['url']=preview['url'];state['link']='preview'
        if patches and state['link']!='patch':
            state['pending']=patches[0]['url']
        if state.get('pending') and row['start']<=today.isoformat():
            row['url']=state.pop('pending');row['preview']=False;state['link']='patch'
            print('Version patch link',game,v,row['url'])
        for r in items:
            if r['dates'] and row['start'] not in r['dates']:
                print('Version date discrepancy; retained',game,v,row['start'],r['dates'])
        gap,front,end=evidence(row['start'],other+[s['row'] for s in states.values()])
        if items or v in videos:print('Version check',game,v,row['start'],'interval',gap,'pickup start/end',front,end,state['link'])
    return other+[s['row'] for s in states.values()]

def prepare():
    TMP.mkdir(exist_ok=True)
    for g in GAMES:
        (TMP/(g+'.jsonl')).unlink(missing_ok=True)
        save(TMP/(g+'.json'),[r for r in load(DATA/(g+'.json'),{}).get('events',[]) if r['type']=='update'])

def finish():
    import collect_videos
    archive=collect_videos.cache_read()
    book=load(LEDGER,{})
    deadline=time.monotonic()+65
    for g in GAMES:
        path=DATA/(g+'.json')
        if not path.exists():continue
        payload=load(path,{})
        before=load(TMP/(g+'.json'),[])
        src=TMP/(g+'.jsonl')
        items=[json.loads(l) for l in src.read_text(encoding='utf8').splitlines()] if src.exists() else []
        videos=collect_videos.fresh_rows(archive[g])[1] if g in archive else []
        rows=consolidate(g,before,payload['events'],items,videos,book,dt.datetime.now(KST).date(),deadline)
        print('Version calendar',g,'stored',len(book['versions'][g]),'notices',len(items),'PV',sum(r.get('type')=='update' for r in videos))
        original=payload['events']
        by_id={r['id']:r for r in rows}
        ordered=[by_id.pop(r['id']) for r in original if r['id'] in by_id]+list(by_id.values())
        if ordered!=original:
            payload['events']=ordered
            save(path,payload)
    save(LEDGER,book)

def test():
    import copy
    from unittest.mock import patch
    today=dt.date(2026,12,12)
    first='버전 콘텐츠 미리 보기 | 4.0 버전 「테스트」 12월 22일 업데이트'
    assert dates(first,'',today)=={'2026-12-22'}
    assert dates('4.0 버전 프리뷰 방송 요약','업데이트 일자: 1월 3일',today)=={'2027-01-03'}
    assert not dates('4.0 버전 프리뷰 방송 요약','이벤트 12월 22일 오픈\n복각 12월 24일 시작',today)
    assert not dates('4.0 버전 방송 예고','12월 12일 방송 시작',today)
    assert not kind('4.0 버전 긴급 점검 업데이트 공지')
    assert version('2.10 버전')=='2.10' and version('3.8 버전과 4.0 버전')==''
    assert kind('4.0 버전 업데이트 점검 사전 공지')=='maintenance'
    assert kind('4.0 버전 업데이트 상세 내역')=='patch'
    assert kind('버전 업데이트 소개 | 4.0 버전 콘텐츠')=='preview'
    for game in GAMES:
        state={}
        rec=dict(version='4.0',title='4.0 버전 「테스트」',kind='preview',url='preview',
                 anchor=today.isoformat(),dates=['2026-12-22'],images=[])
        patchnote=dict(rec,url='notes',kind='patch',dates=[])
        def resolve(events,items,day=today):
            rows=consolidate(game,copy.deepcopy(events),events,items,[],state,day,time.monotonic()+5)
            if game=='azur':
                launches=[r for r in rows if version(r['title'])=='1.0']
                assert len(launches)==1 and launches[0]['start']=='2026-11-26'
                rows=[r for r in rows if r not in launches]
            return rows
        e=resolve([],[rec])[0]
        original=copy.deepcopy(e)
        assert resolve([e],[patchnote])[0]['url']=='preview'
        changed=dict(e,start='2026-12-23T05:00',end='2026-12-23T12:00',url='maintenance')
        final=resolve([changed],[],dt.date(2026,12,22))[0]
        assert final==dict(original,url='notes',preview=False)
        assert resolve([final],[rec])[0]==final
        assert state['versions'][game]['4.0']['maintenanceEnd']==changed['end']
        day=dt.date(2026,12,22)
        for gap in (21,35,42,49):
            assert evidence((day+dt.timedelta(days=gap)).isoformat(),[final])[0]==gap
        assert len(resolve([final],[]))==1
        scanrow=dict(rec,version='5.0',title='5.0 버전',images=['sample'],dates=[])
        with patch(__name__+'.scan',return_value='2027년 2월 2일 업데이트') as mock:
            assert len(resolve([final],[scanrow]))==2
            assert len(resolve([final],[scanrow]))==2 and mock.call_count==1
        with patch(__name__+'.scan',return_value='2027년 2월 2일 업데이트\n2027년 2월 4일 업데이트'):
            assert len(resolve([final],[dict(scanrow,version='6.0',title='6.0 버전')]))==2
    print('Version calendar tests OK: 4 games, stable dates, patch links, OCR cache, ambiguity and cadence')

if __name__=='__main__':
    if sys.argv[1]=='test':
        import io,contextlib
        with contextlib.redirect_stdout(io.StringIO()):test()
        print('Version calendar offline tests OK')
    else:{'prepare':prepare,'finish':finish}[sys.argv[1]]()
