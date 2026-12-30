"""Korean Lounge announcements and character profiles. No schedule provider calls."""
import datetime as dt
import hashlib
import json
import os
import re
import sys
import time
import urllib.request
from pathlib import Path
import version_calendar as vc
from collect_videos import preview_title, preview_notice, merge_broadcast
from event_rules import mark_attendance
import ww_event_art as event_art
from zoneinfo import ZoneInfo
import pickup_kind as tags

ROOT=Path(__file__).resolve().parents[1]/'data'
DATA=ROOT/'ww.json'
CACHE=ROOT/'ww-cache.json'
BASE='https://game.naver.com/lounge/WutheringWaves/board/'
POST=BASE+'detail/'
CHANNEL='1584596814332563596'
TWITTER_ORIGINAL_CHANNEL='1197145162141409310'
KST=ZoneInfo('Asia/Seoul')
HEAD=re.compile(r'(?m)^\s*\[[^\]\n]+\]\s*(캐릭터|무기)\s*(이벤트|콜라보)\s*튜닝[ \t]*$')
DROPS=re.compile(r'드롭스|\bdrops\b',re.I)
DATE=r'\d{4}(?:년\s*\d+월\s*\d+일|[./-]\d{1,2}[./-]\d{1,2})\s*(?:\([월화수목금토일]\)\s*)?\d{1,2}:\d{2}'
PERIOD=re.compile(r'이벤트\s*기간[\s✦:：]*('+DATE+r'|\d+\.\d+\s*버전\s*업데이트\s*후)\s*[~～∼]\s*('+DATE+')')
IMG=re.compile(r'(?m)^IMAGE (https://nng-phinf\.pstatic\.net/\S+)')
# Public notices and introduction posts verified before this feed was installed.
INITIAL=['8585476','8608811','8608859','8608858','8608884','8609752']
PROFILES={'안나':'8482955','루시엘':'8488241','에이메스':'7132664','모니에':'7009841',
          '데니아':'7460633','청초':'7932756','루시':'7638705','레베카':'7638489'}
FIRST={'8608811':{'안나':'new'},'8608859':{'에이메스':'rerun','모니에':'rerun'}}

def read(path,default):
    return json.loads(path.read_text(encoding='utf8')) if path.exists() else default

def write(path,data):
    tmp=path.with_suffix('.tmp')
    tmp.write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    tmp.replace(path)

def hashid(s):
    return hashlib.sha256(s.encode()).hexdigest()[:20]

def stamp(s):
    return dt.datetime(*map(int,re.findall(r'\d+',s))).isoformat(timespec='minutes')

def item(pid,typ,title,start,end='',key=None):
    return dict(id='ww-'+hashid(typ+'|'+(key or pid+'|'+title)),game='ww',type=typ,
                title=title,start=start,end=end,url=POST+pid,source='ww-official',
                preview=False,note='',code='',done=False)

def update(pid,title,body):
    v=re.search(r'(\d+\.\d+)\s*버전',title)
    times=re.search(r'점검\s*시간[\s:：✦]*('+DATE+r')\s*[~～∼]\s*('+DATE+r'|\d{1,2}:\d{2})',body)
    if not v or not times or '점검' not in title:return
    a=stamp(times[1])
    b=stamp(times[2]) if '년' in times[2] else a[:11]+times[2].zfill(5)
    if b<=a:return
    label=re.search(re.escape(v[1])+r'\s*버전\s*「([^」]+)」',body)
    return item(pid,'update',v[1]+' 버전'+(' 「'+label[1]+'」' if label else ''),a,b,v[1])

def period(body,updates):
    p=PERIOD.search(body)
    if not p:return
    start=updates.get(p[1].split('버전')[0].strip()) if '버전' in p[1] else stamp(p[1])
    end=stamp(p[2])
    if start and start<end:return start,end

EVENT_HEADING=re.compile(r'(?m)^[ \t]*[\[「]([^\]」\n]{1,100})[\]」][^\n]{0,60}이벤트[ \t]*$')
def classify_event(row,heading,body=""):
    if re.search(r'복귀(?:유저|이용자|방랑자|초대|이벤트|지원|혜택|보상|자전용)',normalized(heading)):
        row['returnEvent']=True
    return mark_attendance(row,heading,body)

def patch_events(pid,body,updates):
    heads=list(EVENT_HEADING.finditer(body))
    for idx,h in enumerate(heads):
        block=body[h.end():heads[idx+1].start() if idx+1<len(heads) else None]
        block=re.split(r'(?m)^[ \t]*✦(?!이벤트\s*기간)[^✦\n]+✦[ \t]*$',block,1)[0]
        if '영구 오픈' in block and not PERIOD.search(block):continue
        dates=period(block,updates)
        if not dates:continue
        name=h[1].strip()
        yield classify_event(item(pid,'event',name,*dates,key=pid+'|'+normalized(name)) | {'fromPatch':True},h[0],block)

def parse(pid,title,body,updates):
    heads=list(HEAD.finditer(body))
    if '튜닝' in title or heads:
        for i,h in enumerate(heads):
            if h[1]!='캐릭터':continue
            part=body[h.end():heads[i+1].start() if i+1<len(heads) else None]
            m=re.search(r'5\s*성\s*캐릭터\s*「([^」\n]+)」',part)
            dates=period(part,updates) or period(body[:heads[0].start()],updates)
            if not m or not dates:continue
            name=m[1].strip()
            row=item(pid,'pickup',name,*dates)
            tags.notice(row,h[0]+' '+part[m.start():m.end()])
            if not tags.explicit(row) and name in FIRST.get(pid,{}):
                row.update(pickupKind=FIRST[pid][name],pickupKindSource='reviewed')
            images=IMG.findall(part)
            yield row,images[0] if images else ''
        return
    dates=period(body,updates)
    if dates and DROPS.search(title) and '커뮤니티' not in title:
        version=vc.version(title)
        name=(version+' 버전 ' if version else '')+'라이브 드롭스 이벤트'
        yield item(pid,'event',name,*dates,key=pid),''
        return
    if dates and '이벤트' in title and '커뮤니티' not in title:
        label=re.search(r'[「\[]([^」\]\n]+)[」\]]',title)
        name=label[1] if label else title.split('|')[-1].strip()
        yield classify_event(item(pid,'event',name,*dates,key=pid),title,body),''

def photo(url,kind,key):
    from pickup_banner_store import download
    from PIL import Image
    from io import BytesIO
    from urllib.parse import urlsplit
    hosts={'nng-phinf.pstatic.net'} if kind!='event' else {'pbs.twimg.com','media.discordapp.net','cdn.discordapp.com','images-ext-1.discordapp.net','images-ext-2.discordapp.net'}
    ident=hashid(key+'|'+urlsplit(url).path)
    path=ROOT/'ww-banners'/(kind+'-'+ident+'.webp')
    if not path.exists():
        data=download(url,hosts)
        with Image.open(BytesIO(data)) as im:
            w,h=im.size
            if w*h>36000000 or w<500 or not 1.3<=w/h<=2.5 or getattr(im,'is_animated',False):
                raise ValueError('unexpected banner dimensions')
            im.thumbnail((1920,1200))
            path.parent.mkdir(parents=True,exist_ok=True)
            tmp=path.with_suffix('.tmp')
            im.convert('RGB').save(tmp,'WEBP',quality=88)
            tmp.replace(path)
    return './data/ww-banners/'+path.name

def merge(rows,row):
    if row['type']=='event':
        for old in rows.values():
            if old.get('type')!='event' or normalized(old['title'])!=normalized(row['title']):continue
            if old['start'][:10]!=row['start'][:10] and old['end'][:10]!=row['end'][:10]:continue
            if row.get('fromPatch') and not old.get('fromPatch'):
                if row.get('returnEvent'):old['returnEvent']=True
                if row.get('attendance'):old['attendance']=True
                return old
            row['id']=old['id']
            row.setdefault('fromPatch',False)
            break
    prior=rows.get(row['id']) or tags.previous_round_item(rows.values(),row) or {}
    if prior:
        row=tags.reconcile(prior,row)
        row['id']=prior['id']
    result={**prior,**row}
    rows[result['id']]=result
    return result

def normalized(s):
    return re.sub(r'[\W_]+','',s.casefold())

def forward_snapshot(message,channel,original):
    """Read native Discord forwards from the configured original channel only."""
    ref=message.get('message_reference') or {}
    if ref.get('type')!=1 or str(message.get('channel_id'))!=channel or str(ref.get('channel_id'))!=original:
        return None
    if not re.fullmatch(r'\d+',str(ref.get('message_id',''))):return None
    snapshots=message.get('message_snapshots') or []
    if not isinstance(snapshots,list) or len(snapshots)!=1:return None
    snapshot=snapshots[0]
    return snapshot.get('message') if isinstance(snapshot,dict) and isinstance(snapshot.get('message'),dict) else None

def candidates(messages):
    for m in messages:
        if (m.get('message_reference') or {}).get('type')==1:
            m=forward_snapshot(m,CHANNEL,TWITTER_ORIGINAL_CHANNEL)
            if m is None:continue
        else:
            if str(m.get('channel_id'))!=CHANNEL or not m.get('webhook_id') or not (int(m.get('flags',0))&2):continue
            if str((m.get('message_reference') or {}).get('channel_id',TWITTER_ORIGINAL_CHANNEL))!=TWITTER_ORIGINAL_CHANNEL:continue
        embeds=m.get('embeds',[])
        if any(e.get('video') for e in embeds):continue
        text=' '.join([m.get('content','')]+[e.get(k,'') or '' for e in embeds for k in ('title','description','url')])
        posts=set(re.findall(r'https://(?:www\.)?(?:x|twitter)\.com/WW_KR_Official/status/(\d+)',text,re.I))
        if len(posts)!=1:continue
        urls={a['url'] for a in m.get('attachments',[]) if a.get('width')}
        urls.update(e['image']['url'] for e in embeds if e.get('image',{}).get('url'))
        if len(urls)==1:yield normalized(text),next(iter(urls)),next(iter(posts))

def discord():
    token=os.getenv('DISCORD_BOT_TOKEN','').strip()
    if not token or not DATA.exists():
        print('WW Discord skipped: check token and feed')
        return
    request=urllib.request.Request('https://discord.com/api/v10/channels/'+CHANNEL+'/messages?limit=100',
        headers={'Authorization':'Bot '+token,'User-Agent':'DiscordBot (https://github.com/klurang/Gametracker, 1.0)'})
    with urllib.request.urlopen(request,timeout=15) as response:messages=json.load(response)
    doc=read(DATA,{})
    events=[e for e in doc['events'] if e['type']=='event' and not e.get('returnEvent') and not e.get('attendance') and e['end'][:10]>=dt.datetime.now(KST).date().isoformat()]
    posts=list(candidates(messages))
    added=0
    for e in events:
        if e.get('image') and e.get('imageKind')!=event_art.TEMP:continue
        key=normalized(e['title'])
        matches=[(url,pid) for text,url,pid in posts if len(key)>=3 and key in text and
                 sum(normalized(r['title']) in text for r in events)==1]
        if len(matches)!=1:continue
        url,pid=matches[0]
        try:e.update(image=photo(url,'event',e['id']),imageKind='official-event',imageSource='https://x.com/WW_KR_Official/status/'+pid)
        except Exception as ex:
            print('WW Discord image failed',type(ex).__name__)
            continue
        added+=1
    if added:write(DATA,doc)
    print('WW Discord messages',len(messages),'usable',len(posts),'saved',added)

def listing(page,board):
    page.goto(BASE+board,wait_until='domcontentloaded')
    # Never scan sidebar/popular links. Verify the author before navigation.
    selector='table tbody tr a[href*="/WutheringWaves/board/detail/"]'
    page.wait_for_selector(selector,state='attached')
    links=page.locator(selector).evaluate_all(
        r"""links=>links.filter(a=>/GM\s*연구소/.test(a.closest('tr').innerText))
            .map(a=>[a.pathname.split("/").pop(),a.innerText.trim()])""")
    return {pid:title for pid,title in links if pid.isdigit() and title and title!='이미지'}

def notice_read(page,pid,label,budget):
    try:
        return article(page,pid)
    except Exception as ex:
        if type(ex).__name__!='TimeoutError' or not budget[0] or time.monotonic()>budget[1]:
            raise
        budget[0]-=1
        print('WW timed out; retry once',pid,label[:90],str(ex).splitlines()[0][:130])
        fresh=page.context.new_page()
        try:
            fresh.set_default_timeout(22000)
            result=article(fresh,pid)
            print('WW notice recovered',pid)
            return result
        finally:
            fresh.close()

def article(page,pid):
    response=page.goto(POST+pid,wait_until='domcontentloaded')
    if response and response.status>=400:raise ValueError('HTTP '+str(response.status))
    page.wait_for_selector('.se-main-container',state='attached')
    if not re.search(r'GM\s*연구소',page.locator('body').inner_text().split('새로운 시대')[0].replace('\u200b','')):
        raise ValueError('author unavailable')
    title=page.locator('strong[class*="feed_title"]').first.inner_text().strip()
    parts=page.locator('.se-main-container p,.se-main-container img').evaluate_all("""els=>els.map(e=>{
      if(e.tagName!=='IMG')return e.innerText;
      if(e.naturalWidth && e.naturalHeight && (e.naturalWidth/e.naturalHeight>2.5 || e.naturalWidth<480))return '';
      return 'IMAGE '+(e.dataset.src||e.currentSrc||e.src);
    })""")
    body='\n'.join(parts).replace('\u200b','').replace('\xa0',' ')
    return title,re.sub(r'[^\S\n]+',' ',body).strip()

def profile(title):
    if '공명자 화면' in title:return
    m=re.search(r'[─—━]{2,}\s*([^「」(\[\n]+)',title)
    if m and ('뒤얽힌 별들' in title or '——' in title):return m[1].strip()

def run():
    started=time.monotonic()
    from playwright.sync_api import sync_playwright
    doc=read(DATA,{'schema':1,'game':'ww','events':[],'mode':'automatic'})
    cache=read(CACHE,{'posts':{},'profiles':PROFILES.copy(),'art':{}})
    rows={r['id']:r for r in doc['events']}
    today=dt.datetime.now(KST).date().isoformat()
    errors=0
    with sync_playwright() as pw:
        browser=pw.chromium.launch(headless=True)
        page=browser.new_page(locale='ko-KR',timezone_id='Asia/Seoul')
        page.set_default_timeout(14000)
        links=listing(page,'28')
        try:
            notice=listing(page,'1')
            links.update({i:t for i,t in notice.items() if event_art.INTRO.match(t) or vc.kind(t) or DROPS.search(t) or preview_title(t)})
        except Exception as ex:print('WW patch list unavailable',type(ex).__name__)
        ids=[i for i,t in links.items() if (event_art.INTRO.match(t) or vc.kind(t) or DROPS.search(t) or preview_title(t) or re.search(r'점검|이벤트|캐릭터.*튜닝',t)) and not re.search(r'커뮤니티|댓글 이벤트|^「[^」]+」 무기',t)]
        if not ids:raise RuntimeError('WW Lounge board returned no eligible notices')
        try:
            for pid,title in listing(page,'11').items():
                if name:=profile(title):cache['profiles'][name]=pid
        except Exception as ex:print('WW profiles unavailable',type(ex).__name__);errors+=1
        if today<='2027-02-01':ids.extend(INITIAL+['8602997'])
        for pid,record in cache['posts'].items():
            if event_art.INTRO.match(record['title']) and time.time()-record.get('firstSeen',record['checked'])<75*86400:
                ids.append(pid)
        ids.extend(r['url'].split('/')[-1] for r in rows.values() if r.get('url','').startswith(POST) and r.get('end','')[:10]>=today)
        posts={}
        budget=[2,time.monotonic()+155]
        for pid in dict.fromkeys(ids):
            record=cache['posts'].get(pid,{})
            try:
                if not record or (vc.kind(record.get('title',''))=='patch' and not record.get('eventFormat')) or (preview_title(record.get('title','')) and not record.get('broadcastFormat')) or time.time()-record['checked']>21600 or record.get('label')!=links.get(pid):
                    title,body=notice_read(page,pid,links.get(pid,''),budget)
                    record=dict(title=title,body=body,firstSeen=record.get("firstSeen",int(time.time())),eventFormat=1,broadcastFormat=1,checked=int(time.time()),label=links.get(pid))
                    cache['posts'][pid]=record
                posts[pid]=record
            except Exception as ex:
                print('WW notice unavailable',pid,links.get(pid,'')[:90],type(ex).__name__,str(ex).splitlines()[0][:150] if str(ex) else '', 'cached',bool(record));errors+=1
                if record:posts[pid]=record
        if not posts:raise RuntimeError('WW no readable notices')
        for pid,r in sorted(posts.items(),key=lambda p:int(p[0])):
            if row:=update(pid,r['title'],r['body']):merge(rows,row)
        state=read(ROOT/'version-calendar.json',{}).get('versions',{}).get('ww',{})
        updates={v:s['maintenanceEnd'] for v,s in state.items() if s.get('maintenanceEnd')}
        updates.update({vc.version(e['title']):e['end'] for e in rows.values() if e['type']=='update' and e.get('end')})
        count=0
        for pid,r in sorted(posts.items(),key=lambda p:int(p[0])):
            vc.offer('ww',r['title'],r['body'],POST+pid,IMG.findall(r['body']))
            if vc.kind(r['title'])=='patch':
                batch=list(patch_events(pid,r['body'],updates))
                print('WW patch events',pid,len(batch))
                for row in batch:
                    merge(rows,row)["patchVersion"]=vc.version(r["title"])
                    count+=1
                continue
            if preview_title(r['title']):
                if broadcast:=preview_notice('ww',r['title'],r['body'],POST+pid,source='official-lounge'):
                    merge_broadcast(rows,broadcast)
            if vc.kind(r['title'])=='preview':continue
            found=list(parse(pid,r['title'],r['body'],updates))
            if '캐릭터' in r['title'] and '튜닝' in r['title'] and any(not url for _,url in found):
                print('WW missing card',pid);errors+=1
            if not found and ('캐릭터' in r['title'] and '튜닝' in r['title'] or '이벤트 기간' in r['body'] and '튜닝' not in r['title']):
                print('WW review notice',pid);errors+=1
            for row,url in found:
                e=merge(rows,row)
                count+=1
                if url:
                    try:e.update(image=photo(url,'round',e['id']),imageSource=e['url'],imageKind='official-card')
                    except Exception as ex:print('WW banner unavailable',pid,type(ex).__name__);errors+=1
        for e in rows.values():
            if e['type']!='pickup' or (e.get('end') and e['end'][:10]<today):continue
            name=e['title']
            if name not in cache['art'] and name in cache['profiles']:
                try:
                    pid=cache['profiles'][name]
                    title,body=article(page,pid)
                    if profile(title)!=name:raise ValueError('profile mismatch')
                    choices=IMG.findall(body)
                    for url in choices:
                        try:cache['art'][name]=photo(url,'intro',name);break
                        except ValueError:continue
                    if name not in cache['art']:raise ValueError('no usable image')
                except Exception as ex:print('WW intro unavailable',name,type(ex).__name__);errors+=1
            if name in cache['art'] and e.get('imageKind')!='official-card':
                e.update(image=cache['art'][name],imageKind='preview')
        browser.close()
    try:
        event_art.decorate(rows.values(),posts,cache,today,ROOT,POST,IMG,hashid,min(started+300,time.monotonic()+80))
    except Exception as ex:
        print('WW temporary art unavailable',type(ex).__name__,str(ex)[:100])
    cache['posts']={pid:{**r,'body':r['body'] if preview_title(r['title']) else compact(r['body'])} for pid,r in posts.items()}
    if not count and not updates:raise RuntimeError('WW no recognized schedules')
    tags.classify(rows.values(),doc['events'])
    doc['events']=sorted(rows.values(),key=lambda e:(e['start'],e['id']))
    write(DATA,doc);write(CACHE,cache)
    for e in doc['events']:
        if e['type']=='pickup' and e.get('end','')[:10]>=today:
            print('WW pickup',e['title'],e['start'],e.get('end'),e.get('pickupKind'),e.get('imageKind','missing'))
    print('WW Lounge notices',len(posts),'parsed',count,'profiles',len(cache['art']),'errors',errors)

def compact(body):
    # Persist just the fields used by the offline notice parser.
    lines=[]
    for line in body.splitlines():
        t=line.strip()
        if re.search(DATE,t) or EVENT_HEADING.fullmatch(t) or t.startswith('✦') and t.endswith('✦') or HEAD.fullmatch(t) or IMG.fullmatch(t) or preview_title(t) or re.search(r'방송\s*(?:일시|시간|예정일)',t) or re.search(r'점검\s*시간|이벤트\s*기간|\d+년\s*\d+월|버전\s*업데이트\s*후',t):
            lines.append(t[:1000])
        elif m:=re.search(r'5\s*성\s*캐릭터\s*「[^」]+」|\d+\.\d+\s*버전\s*「[^」]+」',t):
            lines.append(m[0])
    return '\n'.join(lines)

def test():
    drops='⏰이벤트 기간\n2026.12.22(화) 12:00 ~ 2027.01.19(화) 11:59 (KST)'
    title='🎥 『명조:워더링 웨이브』 4.0 버전 라이브 드롭스 이벤트'
    for text in [drops,compact(drops)]:
        e=next(parse('8612468',title,text,{}))[0]
        assert (e['title'],e['start'],e['end'])==('4.0 버전 라이브 드롭스 이벤트','2026-12-22T12:00','2027-01-19T11:59')
    u=update('8585476','4.0 버전 업데이트 점검 사전 공지','✦업데이트 점검 시간: 2026년 12월 22일 05:00 ~ 2026년 12월 22일 12:00')
    assert u['end']=='2026-12-22T12:00'
    updates={'4.0':u['end']}
    sample='[가] 미니 이벤트\n✦이벤트 기간: 4.0 버전 업데이트 후 ~ 2027년 2월 1일 12:59\n[나] 탐색 이벤트\n✦오픈 시간: 4.0 버전 업데이트 후 영구 오픈\n[다] 출석 이벤트\n✦이벤트 기간: 2027년 1월 14일 11:00 ~ 2027년 2월 1일 04:59'
    patch=list(patch_events('7',compact(sample),updates))
    assert [e['title'] for e in patch]==['가','다']
    individual=item('8','event','가',patch[0]['start'],patch[0]['end'],key='8')
    for seq in ([individual,*patch],[*patch,individual]):
        saved={}
        for e in seq:merge(saved,dict(e))
        assert len(saved)==2 and any(e['url']==POST+'8' for e in saved.values())
    periods='✦이벤트 기간✦\n4.0 버전 업데이트 후 ~ 2027년 1월 14일 10:59'
    for label in ('7일 출석 체크','기간 한정 출석 체크','누적 출석','로그인 보상','접속 보상','미니','전투','탐색 의뢰'):
        heading='[다음 버전] '+label+' 이벤트'
        for e in (next(patch_events('1',compact(heading+'\n'+periods),updates)),next(parse('2',heading,periods,updates))[0]):
            assert bool(e.get('attendance'))==(label not in ('미니','전투','탐색 의뢰'))
    def section(name,kind='캐릭터',tag='이벤트'):
        return f'\n[배너] {kind} {tag} 튜닝\nIMAGE https://nng-phinf.pstatic.net/{name}.png\n이벤트 기간 동안 5성 {kind} 「{name}」, 4성 캐릭터 「루미」\n'+periods+'\n'
    body=section('에이메스')+section('무기','무기')+section('모니에')
    rows=list(parse('8608859','4.0 버전 캐릭터/무기 이벤트 튜닝',body,updates))
    assert [e['title'] for e,_ in rows]==['에이메스','모니에']
    assert all(e['title'] in url and e['pickupKind']=='rerun' and e['start']==u['end'] for e,url in rows)
    assert rows==list(parse('8608859','캐릭터 이벤트 튜닝',compact(body),updates))
    collab=next(parse('1','콜라보 튜닝',section('루시',tag='콜라보'),updates))[0]
    assert collab['pickupKind']=='collab'
    event=next(parse('2','이벤트 예고 | 「테스트」 미니 이벤트',periods,updates))[0]
    assert event['title']=='테스트' and not list(parse('2','이벤트',periods,{}))
    assert profile('〈유니버스 인류 기록: 뒤얽힌 별들〉──안나')=='안나'
    assert not profile('공명자 화면 | 〈유니버스 인류 기록: 뒤얽힌 별들〉──안나')
    msg=dict(channel_id=CHANNEL,flags=2,webhook_id='1',content='https://x.com/WW_KR_Official/status/123',
             embeds=[dict(description='테스트',image=dict(url='https://pbs.twimg.com/media/a.jpg'))])
    assert len(list(candidates([msg,dict(msg,channel_id='other'),dict(msg,flags=0)])))==1
    print('WW tests passed: update, character/weapon, collab, period, artwork and Discord')

if __name__=='__main__':
    if '--test' in sys.argv:test()
    elif '--restore' in sys.argv:
        doc=read(DATA,{'events':[]})
        art=read(CACHE,{}).get('art',{})
        changed=False
        for e in doc['events']:
            path=art.get(e['title'],'')
            if (e['type']=='pickup' and not e.get('image') and
                re.fullmatch(r'\./data/ww-banners/intro-[0-9a-f]{20}\.webp',path) and Path(path).is_file()):
                e.update(image=path,imageKind='preview')
                changed=True
        if changed:write(DATA,doc)
    elif '--discord' in sys.argv:discord()
    else:run()
