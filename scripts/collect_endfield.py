import re,json
def stream(s):
 return ''.join(json.loads(x)[1] for x in re.findall(r'self\.__next_f\.push\((\[1,.*?\])\)</script>',s,re.S))
import html, hashlib, datetime as dt, urllib.request, sys
from pathlib import Path
from event_rules import mark_attendance
from collect_videos import preview_title, preview_notice, merge_broadcast

BASE='https://endfield.gryphline.com/ko-kr/news'
OUT=Path('data/endfield.json')
FIXED_EVENT_ART={'이성 보급':('./data/endfield-banners/25d8a2f9afc7fa0c4b71.webp','https://pbs.twimg.com/media/HXTEoZwbUAAGeMX?format=jpg&name=large')}
STAMP=r'20\d\d/\d{1,2}/\d{1,2}\s+\d\d?:\d\d'
PAIR=re.compile('('+STAMP+r')\s*(?:\([^)]*\))?\s*[~～]\s*('+STAMP+')')

def read(url):
    with urllib.request.urlopen(url,timeout=12) as response:
        return response.read().decode()

def notices(page):
    s=stream(page)
    for m in re.finditer('{"cid":',s):
        x=json.JSONDecoder().raw_decode(s[m.start():])[0]
        if re.fullmatch(r'\d+',str(x['cid'])) and x.get('title'):
            yield str(x['cid']),x['title']

def kst(t):
    return (dt.datetime.strptime(t,'%Y/%m/%d %H:%M')+dt.timedelta(hours=1)).isoformat(timespec='minutes')

def article(page):
    raw=re.sub(r'<(script|style).*?</\1>','',page,flags=re.S)
    text=html.unescape(re.sub(r'\s+',' ',re.sub('<[^>]*>',' ',raw)))
    image=re.search(r'<meta property="og:image" content="(https://web-static\.hg-cdn\.com/upload/image/[^"]+)',raw)
    return text,image[1] if image else ''

def row(kind,title,start,end,url,**kw):
    key='|'.join([kind,title,start[:10]])
    return dict(id='endfield-'+hashlib.sha256(key.encode()).hexdigest()[:20],game='endfield',
                type=kind,title=title,start=start,end=end,url=url,source='endfield-official',done=False,**kw)

def parse(heading,text,url,image,updates):
    if preview_title(heading):
        if e:=preview_notice('endfield',heading,text,url):yield e
        return
    if '버전 업데이트' in heading:
        asia=re.search(r'Asia 서버\s*:\s*(.+?)\s*\(UTC\+8\)',text)
        period=PAIR.search(asia[1]) if asia else None
        if not period:return
        start=kst(period[2])
        name=re.search('「([^」]+)」',heading)
        yield row('update',(name[0]+' ' if name else '')+'버전 업데이트',start,'',url,maintenance=kst(period[1]))
        for section in text.split('■'):
            if not re.match(r'\s*신규 (헤드헌팅|이벤트)',section):continue
            for block in re.split(r' \d+\. ',section)[1:]:
                yield from entries(block.split('·')[0],block,url,'',start)
    else:
        match=re.search(r'「[^」]+」\s*버전 업데이트 후',text)
        start=max((e['start'] for e in updates if match and match[0].split('」')[0] in e['title']),default='')
        yield from entries(heading,text,url,image,start)

def entries(heading,body,url,image,update):
    pickup='헤드헌팅' in heading
    name=re.search(r'6성 오퍼레이터\s*\[([^\]]+)\]' if pickup else '「([^」]+)」',body if pickup else heading)
    if not name or not (pickup or '이벤트' in heading):return
    if not pickup and re.search('출석|통행증|로그인 이벤트',heading):return
    time=re.search(('개방' if pickup else '이벤트')+r' 시간\s*:?\s*([^·▼■]+)',body)
    if not time:return
    span=time[1].split('Americas')[0]
    pairs=[(kst(a),kst(b)) for a,b in PAIR.findall(span)]
    stamps=re.findall(STAMP,span)
    if not pairs:
        a=update if re.search('버전 (업데이트 후|기간)',span) else kst(stamps[0]) if stamps else ''
        b=kst(stamps[-1]) if '업데이트 후' in span and stamps else ''
        if not a or not (b or re.search('점검 전|버전 기간',span)):return
        pairs=[(a,b)]
    for a,b in pairs:
        if b and b<=a:continue
        e=row('pickup' if pickup else 'event',name[1],a,b,url,untilUpdate=not b)
        if image:e['image']=image
        if pickup:
            e.update(pickupKind='rerun' if '재구축' in heading else 'new',preview=False)
            if image:e['imageKind']='official-card'
        else:
            mark_attendance(e,heading,body)
            if re.search(r'웹 이벤트|게임에 로그인|접속만 해도',body):e['taskEligible']=False
        if not e.get('attendance'):yield e

def fixed_event_art(e):
    if e.get('type')=='event' and e.get('title') in FIXED_EVENT_ART:
        path,source=FIXED_EVENT_ART[e['title']]
        e.update(image=path,imageKind='official-card',imageSource=source,cachedBanner=path,cachedSource=path)
    return e

def collect(fetch=read,extra=None):
    old=json.loads(OUT.read_text()) if OUT.exists() else {}
    rows={e['id']:e for e in old.get('events',[])}
    items=dict(notices(fetch(BASE)))
    if not items:raise ValueError('Empty Endfield news list')
    items.update(extra or {})
    errors=0
    today=dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).date().isoformat()
    cache={}
    for cid,title in sorted(items.items(),key=lambda p:'버전 업데이트' not in p[1]):
        if not (preview_title(title) or re.search('버전 업데이트 (설명|점검|안내)|헤드헌팅|이벤트',title)) or '출석' in title:continue
        if old.get('checked',{}).get(cid)==[title,today] and rows:
            cache[cid]=[title,today]
            continue
        try:
            url=BASE+'/'+cid
            body,img=article(fetch(url))
            parsed=list(parse(title,body,url,img,[e for e in rows.values() if e['type']=='update']))
            if not parsed:raise ValueError('No schedule parsed')
            for e in parsed:
                if e['type']=='broadcast':
                    merge_broadcast(rows,e)
                    continue
                prev=rows.get(e['id'],{})
                if e['type']=='event' and not prev:
                    # Same guide event, correcting a preview date/name punctuation.
                    normal=lambda t:re.sub(r'[^가-힣a-z0-9]','',t.lower())
                    candidates=[r for r in rows.values() if r['type']=='event' and r.get('preview') and r.get('guideVersion') and normal(r['title'])==normal(e['title']) and abs((dt.date.fromisoformat(r['start'][:10])-dt.date.fromisoformat(e['start'][:10])).days)<=3]
                    if len(candidates)==1:
                        prev=candidates[0];e['id']=prev['id']
                if e['type']=='update' and prev.get('maintenance') and '점검' in title and '설명' in prev['title']:continue
                if prev.get('image') and not prev.get('preview') and not e.get('image') and e['type']!='update':
                    for k in ('url','image','imageKind'):
                        if k in prev:e[k]=prev[k]
                if e['type']=='event' and prev.get('guideVersion') and prev.get('image') and not e.get('image'):
                    for k in ('image','imageKind','cachedBanner','cachedSource'):
                        if prev.get(k):e[k]=prev[k]
                if prev.get('taskEligible') is False:e['taskEligible']=False
                if e['type']=='pickup':
                    from pickup_kind import previous_round_item, reconcile, gg_dates
                    existing=previous_round_item(rows.values(),e)
                    if existing and not existing.get('preview'):
                        e['id']=existing['id']
                        if not e.get('image') and existing.get('imageKind')=='official-card':
                            for field in ('url','image','imageKind'):e[field]=existing[field]
                    if existing and existing.get('preview'):
                        e['id']=existing['id']
                        if existing.get('pickupKind')=='collab':e['pickupKind']='collab'
                    if existing and existing.get('pickupKind')=='collab':e['pickupKind']='collab'
                    if existing and gg_dates(existing):
                        e=reconcile(existing,e)
                    e['imageKind']=e.get('imageKind','')
                    e.setdefault('image','')
                if e['type']=='update':
                    for old in rows.values():
                        if old['type']=='update' and old.get('preview') and old['start'][:10]==e['start'][:10]:
                            e['id']=old['id']
                            break
                    e['preview']=False
                if e['type']=='event' and e.get('image') and img:e['imageKind']='official-card'
                rows[e['id']]=e
            cache[cid]=[title,today]
        except Exception as exc:
            errors+=1
            print('Endfield skipped',cid,exc)
    if not rows:raise ValueError('Empty Endfield feed')
    stops=sorted(e['maintenance'] for e in rows.values() if e.get('maintenance'))
    for e in rows.values():
        fixed_event_art(e)
        if e.get('untilUpdate'):
            end=next((s for s in stops if s>(e.get('noticePeriod',{}).get('start') or e['start'])),'')
            if e.get('noticePeriod') is not None:e['noticePeriod']['end']=end
            e['end']=e.get('ggPeriod',{}).get('end') or end
    doc=dict(schema=1,game='endfield',events=sorted(rows.values(),key=lambda e:(e['start'],e['id'])),checked=cache)
    tmp=OUT.with_suffix('.tmp')
    tmp.write_text(json.dumps(doc,ensure_ascii=False,indent=2)+'\n')
    tmp.replace(OUT)
    print('Endfield notices',len(items),'errors',errors)

if __name__=='__main__':
    if '--test' in sys.argv:
        assert kst('2026/12/31 23:30')=='2027-01-01T00:30'
        assert len(list(entries('「테스트」 이벤트','이벤트 시간: Asia 서버: 2026/12/09 04:00 ~ 2026/12/16 04:00 2026/12/31 04:00 ~ 2027/01/07 04:00 Americas / Europe 서버: 2026/12/09 04:00 ~ 2026/12/16 04:00','','','')))==2
        for start in ('2026-12-09T05:00','2026-12-31T05:00','2027-02-01T05:00'):
            e=dict(type='event',title='이성 보급',start=start,image='old')
            assert fixed_event_art(e)['image']==FIXED_EVENT_ART['이성 보급'][0]
            assert e['imageKind']=='official-card'
        e=dict(type='event',title='다른 이성 보급',image='original')
        assert fixed_event_art(e)==dict(type='event',title='다른 이성 보급',image='original')
    else:collect()
