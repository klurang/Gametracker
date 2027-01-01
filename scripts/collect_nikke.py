"""Korean official NIKKE lounge, structured editor JSON; no browser or Discord."""
import datetime as dt
import hashlib
import html
import io
import json
import re
import sys
import urllib.parse as up
import urllib.request as ur
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from zoneinfo import ZoneInfo

import pickup_kind as tags
from event_rules import mark_attendance

KST=ZoneInfo('Asia/Seoul')
ROOT=Path(__file__).resolve().parents[1]
DATA=ROOT/'data/nikke.json'
BANNERS=ROOT/'data/nikke-banners'
MAX_ART_BYTES=20_000_000
API='https://comm-api.game.naver.com/nng_main/'
BOARD='https://game.naver.com/lounge/nikke/board/detail/'
PREVIEW=re.compile(r'(?:특별|프리뷰|예고)\s*(?:생)?방송')
SKIP_BROADCAST=re.compile(r'교환 코드|요약|총정리|당첨|다시 보기|보상|D-DAY|D-\d',re.I)
PICK=re.compile(r'Pick\s*Up\s*모집(?:\s*기간)?\s*안내',re.I)
EXCLUDE=re.compile(r'코스튬|패스|스텝업|특별 모집|캐시 상점|\bpass\b|출석|로그인|\bLogin\b|복귀|충전|유료|STEP\s*UP|아카이브|스토리 라인|생일|상시|영구|웹\s*이벤트|커뮤니티|드롭스',re.I)
REPEAT_EVENT=re.compile(r'시뮬레이션\s*룸\s*[-–—:：]?\s*오버클럭|\bFULL\s*BURST\s*DAY\b|\bDaily\s*Bonus\s*Reward\b',re.I)
DATE=r'(?:(20\d\d)\s*[년/.-]\s*)?(\d{1,2})\s*(?:월|[/.-])\s*(\d{1,2})\s*일?\s*(?:\([월화수목금토일]\))?'
CLOCK=r'(\d{1,2}):(\d{2})(?::\d{2})?'
def clean(s):return re.sub(r'\s+',' ',html.unescape(str(s)).replace('\u200b','').replace('’',"'")).strip()
def token(s):return re.sub(r'[^\w]','',clean(s).casefold()).replace('_','')
def image_url(src):
    u=up.urlsplit(src or '')
    if u.scheme!='https' or u.hostname!='nng-phinf.pstatic.net' or u.username or u.password:return ''
    return up.urlunsplit((u.scheme,u.netloc,u.path,'',''))
def safe_image(src,w,h):
    if not w or not h or w<800 or abs(w/h-16/9)>0.04:return ''
    return image_url(src)
def safe_video_thumbnail(src,w,h):
    u=up.urlsplit(src or '')
    if u.scheme!='https' or u.hostname!='video-phinf.pstatic.net' or u.username or u.password:return ''
    if not w or not h or w<800 or abs(w/h-16/9)>0.04:return ''
    if not re.search(r'\.(?:jpg|jpeg|png|webp)$',u.path,re.I):return ''
    return up.urlunsplit((u.scheme,u.netloc,u.path,'',''))
def long_image(src,w,h):
    if not w or not h or w<800 or h<2*w or w*h>40_000_000:return ''
    return image_url(src)
def crop_name(url):
    return hashlib.sha256(('nikke-event-top-v1|'+url).encode()).hexdigest()[:20]+'.webp'
def download_art(url):
    req=ur.Request(url,headers={'Referer':'https://game.naver.com/','User-Agent':'Mozilla/5.0'})
    with ur.urlopen(req,timeout=8) as response:
        if not image_url(response.geturl()):raise ValueError('Unexpected image host')
        return response.read(MAX_ART_BYTES+1)
def crop_event_art(url,fetch=download_art):
    # A cached official image never needs to be fetched again.
    url=image_url(url)
    if not url:return ''
    path=BANNERS/crop_name(url)
    if path.is_file():return './data/nikke-banners/'+path.name
    from PIL import Image, ImageOps
    payload=fetch(url)
    if len(payload)>MAX_ART_BYTES:raise ValueError('Image too large')
    with Image.open(io.BytesIO(payload)) as im:
        if im.width*im.height>40_000_000:raise ValueError('Image too large')
        im=ImageOps.exif_transpose(im)
        if not long_image(url,im.width,im.height):return ''
        # Keep the full width and upper 16:9 area, without OCR or stretching text.
        height=round(im.width*9/16)
        out=im.crop((0,0,im.width,height)).convert('RGB')
        out.thumbnail((1920,1080),Image.Resampling.LANCZOS)
        # Exact ratio after integer rounding; at most one pixel trimmed.
        w=min(out.width//16,out.height//9)*16
        h=w*9//16
        if w<800:return ''
        out=out.crop(((out.width-w)//2,0,(out.width-w)//2+w,h))
        BANNERS.mkdir(parents=True,exist_ok=True)
        tmp=path.with_suffix('.tmp')
        try:
            out.save(tmp,format='WEBP',quality=92)
            tmp.replace(path)
        finally:tmp.unlink(missing_ok=True)
    return './data/nikke-banners/'+path.name
def request(path,params):
    req=ur.Request(API+path+'?'+up.urlencode(params),headers={'Referer':'https://game.naver.com/','Origin':'https://game.naver.com','User-Agent':'Mozilla/5.0','Accept':'application/json'})
    with ur.urlopen(req,timeout=12) as response:
        body=json.loads(response.read(20_000_001))
    if body.get('code')!=200 or not isinstance(body.get('content',{}).get('feeds'),list):raise ValueError('Unexpected Lounge response')
    return body['content']['feeds']
def listing(board,limit):
    return request('v1/community/lounge/nikke/feed',dict(offset=0,limit=limit,order='NEW',boardId=board,buffFilteringYN='N'))
def source(item):
    f=item['feed']
    if item.get('user',{}).get('userRoleCode')!='game_manager':return None
    if f.get('loungeId')!='nikke':return None
    doc=json.loads(f['contents'])['document']
    parts=[];images=[];long_images=[];video_thumbnails=[];image_count=0
    for c in doc['components']:
        if c.get('@ctype')=='text':
            for p in c.get('value',[]):
                x=clean(''.join(str(n.get('value','')) for n in p.get('nodes',[])))
                if x:parts.append(x)
        elif c.get('@ctype')=='image':
            image_count+=1
            src,w,h=c.get('src'),c.get('originalWidth',0),c.get('originalHeight',0)
            url=safe_image(src,w,h)
            name=clean(c.get('fileName',''))
            if url:images.append((name,url))
            elif (url:=long_image(src,w,h)):long_images.append((name,url))
        elif c.get('@ctype')=='video':
            thumb=c.get('thumbnail') or {}
            url=safe_video_thumbnail(thumb.get('src'),c.get('originalWidth',0),c.get('originalHeight',0))
            if url:video_thumbnails.append(url)
    return dict(id=f['feedId'],title=clean(f['title']),date=dt.datetime.strptime(f['createdDate'][:8],'%Y%m%d').date(),created=dt.datetime.strptime(f['createdDate'][:14],'%Y%m%d%H%M%S').replace(tzinfo=KST).isoformat(),lines=parts,images=images,long_images=long_images,video_thumbnails=video_thumbnails,image_count=image_count,url=BOARD+str(f['feedId']))
def date_at(m,anchor):
    y=int(m[1] or anchor.year);mo,day=int(m[2]),int(m[3])
    if not m[1]:
        if anchor.month==12 and mo==1:y+=1
        if anchor.month==1 and mo==12:y-=1
    return dt.date(y,mo,day)
def boundary(s,anchor,maintenance=None,after=None):
    m=re.search(DATE,s)
    if not m:return ''
    day=date_at(m,anchor)
    # Official notices sometimes carry the old year at a December/January rollover.
    # Do not infer a correction to explicit published years.
    tail=s[m.end():]
    t=re.search(CLOCK,tail)
    if t:
        try:return dt.datetime.combine(day,dt.time(int(t[1]),int(t[2]))).isoformat(timespec='minutes')
        except ValueError:return ''
    if maintenance and day.isoformat()==maintenance[0][:10] and re.search(r'점검\s*(?:완료|종료)\s*후',tail):return maintenance[1]
    if maintenance and day.isoformat()==maintenance[0][:10] and re.search(r'점검\s*전',tail):return maintenance[0]
    return ''
def period(s,anchor,maintenance=None):
    halves=re.split(r'[~～∼]',s,maxsplit=1)
    if len(halves)!=2:return None
    try:
        a=boundary(halves[0],anchor,maintenance)
        b=boundary(halves[1],dt.date.fromisoformat(a[:10]) if a else anchor,maintenance)
    except ValueError:return None
    return (a,b) if a and b and a<b else None
def row(kind,title,start,end,post,**kw):
    title=clean(title)
    ident=hashlib.sha256((kind+'|'+token(title)+'|'+start[:10]).encode()).hexdigest()[:20]
    return dict(id='nikke-'+ident,game='nikke',type=kind,title=title,start=start,end=end,url=post['url'],source='nikke-official',done=False,preview=False,**kw)
def art(row,post,*,single=False,kind='official-card'):
    name=token(row['title'])
    choices=[u for n,u in post['images'] if name in token(n) and not re.search(r'코스튬|스킨|스킬|모션',n)]
    if not choices and single and len(post['images'])==1:choices=[post['images'][0][1]]
    if choices:
        picked=choices[0]
        if row['type']=='pickup' and kind=='official-card' and any(u==picked and re.search(r'캐릭터.?소개|니케.?소개',n) for n,u in post['images']):kind='preview-card'
        row.update(image=picked,imageKind=kind,imageSource=post['url'])
        if kind=='official-card':row.pop('reusedOfficialArt',None)
        row.pop('_longArt',None)
    elif row['type']=='event' and name=='협동작전' and single and '협동작전' in token(post['title']) and len(post.get('video_thumbnails',[]))==1 and (not row.get('image') or row.get('imageKind')=='official-video-thumb'):
        # The official boss thumbnail is round-specific. Never reuse an earlier round.
        spans={v for line in post['lines'] if (v:=period(line,post['date']))}
        if (row['start'],row['end']) in spans:
            row.update(image=post['video_thumbnails'][0],imageKind='official-video-thumb',imageSource=post['url'])
            row.pop('_longArt',None)
    elif row['type']=='event' and not row.get('image'):
        long=post.get('long_images',[])
        candidates=[u for n,u in long if name in token(n)]
        if not candidates and single and post.get('image_count')==1 and len(long)==1:candidates=[long[0][1]]
        if len(candidates)==1:row['_longArt']=(candidates[0],post['url'])
    return row
def maintenance(post):
    lines=post['lines']
    for i,l in enumerate(lines[:-1]):
        if re.search(r'점검\s*일시',l):
            m=re.search(DATE+r'\s*'+CLOCK+r'\s*[~～∼]\s*'+CLOCK,lines[i+1])
            if m:
                try:
                    d=date_at(m,post['date'])
                    return tuple(dt.datetime.combine(d,dt.time(int(m[j]),int(m[j+1]))).isoformat(timespec='minutes') for j in (4,6))
                except ValueError:pass
    return None
def blocks(lines):
    start=None
    for i,l in enumerate(lines):
        if re.match(r'^\d+\.\s+\S',l):
            if start is not None:yield lines[start:i]
            start=i
    if start is not None:yield lines[start:]
def update(post):
    if not re.search(r'업데이트 소식 사전 안내',post['title']) or re.search('긴급|무점검',post['title']):return [],None
    clock=maintenance(post)
    if not clock:return [],None
    out=[];main='';has_pickup=False
    for block in blocks(post['lines']):
        head=re.sub(r'^\d+\.\s+','',block[0]); body='\n'.join(block[1:])
        char=re.search(r'SSR\s*니케\s*[\[「]([^\]」]+)[\]」].{0,70}(?:(?:모집\s*에|모집에)\s*(재합류|재등장|합류|등장)|(?:을|를).{0,30}(재모집))',body)
        if char:
            item=next((period(l,post['date'],clock) for l in block if re.search(r'▶\s*모집 기간',l)),None)
            if item:
                name=char[1];kind='rerun' if (char[3] or (char[2] or '').startswith('재')) else 'new'
                if re.search(r'콜라보|컬래버|COLLAB',body.split('\n')[0],re.I):kind='collab'
                r=row('pickup',name,*item,post,pickupKind=kind,pickupKindSource='notice')
                out.append(art(r,post));has_pickup=True
            continue
        if re.search(r'(?:풀 보이스 )?스토리 이벤트\s*:',head):
            main=head.split(':',1)[1].strip();title=main
        elif re.search(r'미니 게임\s*:',head):title=head.split(':',1)[1].strip()
        elif EXCLUDE.search(head) or REPEAT_EVENT.search(head) or re.search(r'니케 임시 합류|스토리 이벤트 Part|챌린지 스테이지|애니메이션',head):continue
        else:title=head
        # Multiple explicitly listed windows, but do not treat nested STORY
        # I/II windows as separate events. Limit to dated event sections.
        sub=block[1:]
        nested=next((i for i,l in enumerate(sub) if re.match(r'^\(\d+\)',l)),len(sub))
        sub=sub[:nested]
        for i,l in enumerate(sub):
            if not re.search(r'▶\s*이벤트\s*(?:진행\s*)?기간',l):continue
            if '~' in l or '～' in l:values=[l]
            else:
                values=[]
                for s in sub[i+1:]:
                    if re.match(r'^▶|^※|^-',s):break
                    if '~' in s or '～' in s:values.append(s)
            for j,val in enumerate(values):
                times=period(val,post['date'],clock)
                if not times:continue
                r=mark_attendance(row('event',title,*times,post),head,'\n'.join(sub))
                if re.search(r'(?:SR|SSR)\s*니케\s*[\[「][^\]」]+[\]」](?:를|을)?\s*(?:무료로?\s*)?(?:교환|획득|지급)', '\n'.join(sub)):
                    r['freeCharacter']=True
                if r.get('attendance') or r.get('seasonPass') or r.get('returnEvent') or r.get('topUpEvent'):continue
                out.append(art(r,post))
    if main:out.append(row('update',main+' 업데이트',clock[0],'',post))
    return out, (dict(id=str(post['id']),posted=post['created'],update=clock[0],pickups=[r['title'] for r in out if r['type']=='pickup']) if has_pickup else None)
def broadcast(post):
    title=post['title']
    if not PREVIEW.search(title) or SKIP_BROADCAST.search(title) or not re.search('사전 안내|일정|예고',title):return None
    lines=post['lines']; text='\n'.join(lines)
    for i,l in enumerate(lines):
        if not re.search(r'방송\s*(?:OPEN|일시|시간|시작|일정)',l,re.I):continue
        if '카운트다운' in l:continue
        start=boundary(l,post['date']) or (boundary(lines[i+1],post['date']) if i+1<len(lines) else '')
        if start:
            label=re.sub(r'^.*?승리의 여신\s*:\s*니케[>〉】]?\s*','',title)
            label=re.sub(r'\s*(?:사전 안내|일정 안내|예고).*','',label).strip(' <>')
            url=re.search(r'https://(?:www\.)?(?:youtube\.com/live/|youtu\.be/)[\w-]{11}',text)
            r=row('broadcast',label,start,'',post,noticeUrl=post['url'],confirmedPreview=True)
            if url:r['url']=url[0]
            return r
    return None
def individual_pickup(post,maintenance_times):
    if not PICK.search(post['title']):return None
    name=re.search(r'「([^」]+)」',post['title'])
    if not name:return None
    for l in post['lines']:
        if '~' not in l and '～' not in l:continue
        for clock in [None,*maintenance_times]:
            dates=period(l,post['date'],clock)
            if dates:
                r=row('pickup',name[1],*dates,post)
                if '재모집' in post['title'] or '재등장' in post['title']:r.update(pickupKind='rerun',pickupKindSource='notice')
                return art(r,post,single=True)
    return None
def historical(name,search=request,*,intro=False):
    params=dict(keyword=name,searchOption='COMMUNITY_FEED_TITLE',offset=0,limit=20,loungeId='nikke',orderType='LATEST')
    if not intro:params['boardId']=56
    results=search('v2/search/feeds',params)
    for a in results:
        if a.get('user',{}).get('userRoleCode')!='game_manager':continue
        title=clean(a.get('title',''))
        if intro:
            if not re.search(r'니케 소개|캐릭터 소개|니케소개|캐릭터소개',title) or token(name) not in token(title):continue
        elif not PICK.search(title):continue
        m=re.search(r'「([^」]+)」',clean(a['title']))
        if not intro and (not m or token(m[1])!=token(name)):continue
        im=a.get('image') or {}; meta=json.loads(im.get('imageMetaData') or '{}')
        u=safe_image(im.get('imageUrl'),meta.get('originalWidth',0),meta.get('originalHeight',0))
        if u:return dict(image=u,imageKind='preview-card' if intro else 'official-card',imageSource=BOARD+str(a['feedId']),**({} if intro else {'reusedOfficialArt':True}))
    return {}
def merge(rows,incoming):
    for r in incoming:
        if r['type']=='pickup':
            old=tags.previous_round_item(rows.values(),r) or {}
        else:
            old=rows.get(r['id'],{})
        if old:
            r['id']=old['id']
            if r['type']=='pickup':r=tags.reconcile(old,r)
            if old.get('image') and (not r.get('image') or old.get('imageKind')=='official-card' and r.get('imageKind')!='official-card'):
                for k in ('image','imageKind','imageSource','reusedOfficialArt'):
                    if k in old:r[k]=old[k]
            if old.get('_longArt') and not r.get('image') and not r.get('_longArt'):r['_longArt']=old['_longArt']
            if r['type']=='broadcast' and 'youtube.com' in old.get('url','') and 'youtube.com' not in r['url']:r['url']=old['url']
        rows[r['id']]=r
def run(today=None,fetch=listing,search=request):
    today=today or dt.datetime.now(KST).date()
    doc=json.loads(DATA.read_text()) if DATA.exists() else dict(schema=1,game='nikke',events=[])
    # Three board requests, concurrent; no detail fetch on normal runs.
    with ThreadPoolExecutor(max_workers=3) as pool:
        raw=list(pool.map(lambda x:fetch(*x),[(48,15),(56,30),(11,25)]))
    posts=[[p for a in batch if (p:=source(a))] for batch in raw]
    if not posts[0] or not posts[1]:raise RuntimeError('Missing official boards, retained previous data')
    rows={e['id']:e for e in doc['events'] if not (e['type']=='event' and REPEAT_EVENT.search(e['title']))}
    clock=[x for p in posts[0] if (x:=maintenance(p))]
    signals={}
    for p in reversed(posts[0]):
        if (today-p['date']).days>120:continue
        items,signal=update(p);merge(rows,items)
        if signal:signals[signal['id']]=signal
    for p in reversed(posts[1]):
        item=individual_pickup(p,clock)
        if item and (today-dt.date.fromisoformat(item['end'][:10])).days<=90:merge(rows,[item])
        # Match images only by an exact event or pickup name in the notice title
        # or in the official image filename; never use a shared multi-character banner.
        for r in rows.values():
            if r['type'] not in ('event','pickup') or not r.get('end') or r['end'][:10]<today.isoformat():continue
            if p['date'].isoformat()< (dt.date.fromisoformat(r['start'][:10])-dt.timedelta(days=35)).isoformat():continue
            name=token(r['title'])
            if r['type']=='pickup':
                if PICK.search(p['title']) and (m:=re.search(r'「([^」]+)」',p['title'])) and token(m[1])==name:
                    art(r,p,single=True);continue
                if r.get('imageKind')=='official-card' and not r.get('reusedOfficialArt'):continue
                if re.search('재모집|재등장',p['title']) and len([u for n,u in p['images'] if name in token(n)])==1:art(r,p)
                elif name in token(p['title']) and re.search('니케 소개|캐릭터 소개',p['title']) and not r.get('image'):art(r,p,single=True,kind='preview-card')
            elif name in token(p['title']) and not EXCLUDE.search(p['title']):
                periods={v for line in p['lines'] for mt in [None,*clock] if (v:=period(line,p['date'],mt))}
                same=any(a[:10]==r['start'][:10] and b[:10]==r['end'][:10] for a,b in periods)
                if periods and not same:continue
                if not periods and (re.search(r'레이드|협동작전|FULL BURST',r['title'],re.I) or abs((p['date']-dt.date.fromisoformat(r['start'][:10])).days)>7):continue
                art(r,p,single=True)
    for p in reversed(posts[2]):
        if (b:=broadcast(p)):merge(rows,[b])
    tags.classify(rows.values())
    # One bounded search per missing rerun, cooldown retained only for failures.
    tried=doc.get('artSearch',{})
    # Resolve only after all official notices had a chance to provide landscape art.
    cropped=0
    for r in rows.values():
        candidate=r.pop('_longArt',None)
        if not candidate or r['type']!='event' or r.get('image') or r.get('end','')[:10]<today.isoformat():continue
        url,notice=candidate
        key='event-crop:'+crop_name(url)
        if cropped>=3 or tried.get(key,'')>=today.isoformat():continue
        cropped+=1
        try:
            if (path:=crop_event_art(url)):
                r.update(image=path,imageKind='official-crop',imageSource=notice)
                tried.pop(key,None)
            else:tried[key]=today.isoformat()
        except Exception as e:
            print('NIKKE event crop deferred',r['title'],type(e).__name__)
            tried[key]=today.isoformat()
    count=0
    for r in rows.values():
        if r['type']!='pickup' or r.get('imageKind')=='official-card':continue
        rerun=r.get('pickupKind')=='rerun'
        if not rerun and r.get('image'):continue
        if (r.get('end') or r.get('start',''))[:10]<(today-dt.timedelta(days=14 if rerun else 0)).isoformat():continue
        key=('rerun:' if rerun else 'intro:')+token(r['title'])
        if tried.get(key,'')>=today.isoformat() or count>=3:continue
        if rerun:
            prior=[p for p in rows.values() if p['type']=='pickup' and token(p['title'])==token(r['title']) and p['id']!=r['id'] and p.get('imageKind')=='official-card' and p['start']<r['start']]
            if prior:
                best=max(prior,key=lambda x:x['start']);r.update(image=best['image'],imageKind='official-card',imageSource=best['imageSource'],reusedOfficialArt=True);continue
        count+=1
        try:
            image=historical(r['title'],search,intro=not rerun)
            if image:r.update(image)
            else:tried[key]=today.isoformat()
        except Exception as e:
            print('::warning::NIKKE historical image lookup failed',r['title'],type(e).__name__)
            tried[key]=today.isoformat()
    doc.update(events=sorted(rows.values(),key=lambda r:(r['start'],r['id'])),updateNotices=list(signals.values()),artSearch=tried)
    tmp=DATA.with_suffix('.tmp')
    tmp.write_text(json.dumps(doc,ensure_ascii=False,indent=2)+'\n');tmp.replace(DATA)
    print('NIKKE notices',sum(map(len,posts)),'events',len(rows),'historical searches',count)
def test():
    d=dt.date(2026,12,31)
    assert period('2027/1/1(금) 00:00 ~ 1/22(금) 4:59',d)==('2027-01-01T00:00','2027-01-22T04:59')
    assert period('2026년 12월 31일(목) 점검 완료 후 ~ 2027년 1월 21일(목) 4:59:59',d,('2026-12-31T11:00','2026-12-31T18:00'))==('2026-12-31T18:00','2027-01-21T04:59')
    assert REPEAT_EVENT.search('시뮬레이션 룸 - 오버클럭 모드(시즌 11)')
    assert REPEAT_EVENT.search('시뮬레이션 룸 – 오버클럭 모드(시즌 12)')
    assert REPEAT_EVENT.search('신년 FULL BURST DAY 이벤트')
    assert REPEAT_EVENT.search('신년 Daily Bonus Reward 이벤트')
    assert REPEAT_EVENT.search('주말 한정 FULL BURST DAY 이벤트')
    assert not REPEAT_EVENT.search('협동작전')
    assert safe_video_thumbnail('https://video-phinf.pstatic.net/a.jpg',1920,1080)
    assert not safe_video_thumbnail('https://example.com/a.jpg',1920,1080)
    assert not safe_video_thumbnail('https://video-phinf.pstatic.net/a.jpg',1080,1920)
    assert long_image('https://nng-phinf.pstatic.net/a',2000,6800)
    assert not long_image('https://nng-phinf.pstatic.net/a',1920,1080)
    assert not long_image('https://nng-phinf.pstatic.net/a',800,1200)
    assert not safe_image('https://nng-phinf.pstatic.net/a',1080,1920)
    from pickup_schedule import nikke_due
    state={'ready':{'nikke':'2027-01-01T00:00:00+09:00'},'attempts':{}}
    doc={'updateNotices':[{'id':'123','posted':'2027-01-10T12:30:00+09:00','update':'2027-01-13T11:00'}]}
    now=dt.datetime(2027,1,10,13,tzinfo=KST)
    assert nikke_due(doc,[],now,state,'cloudflare-due-backup')=='nikke|notice|123'
    assert nikke_due(doc,[],now,state,'github-schedule') is None
    state['attempts']['nikke|notice|123']={'count':1,'at':now.isoformat(),'ok':True}
    assert nikke_due(doc,[],now+dt.timedelta(hours=3),state,'cloudflare-due-backup') is None
    state['attempts'].clear()
    b=[dict(type='broadcast',confirmedPreview=True,start='2027-01-09T19:00')]
    assert nikke_due(doc,b,now,state,'cloudflare-due-backup') is None
    assert nikke_due(doc,b,dt.datetime(2027,1,10,1,tzinfo=KST),state,'github-schedule')=='nikke|broadcast|2027-01-09'
    print('NIKKE offline tests OK')
if __name__=='__main__':
    if '--test' in sys.argv:test()
    else:run()
