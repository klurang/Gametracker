"""Read the official Korean version briefing without executing remote JS."""
import ast,datetime as dt,hashlib,io,json,os,re,subprocess,urllib.request,urllib.parse
from pathlib import Path
from zoneinfo import ZoneInfo

KST=ZoneInfo('Asia/Seoul')
PAGE='https://endfield.gryphline.com/version_briefing/latest?source_from=official'
CDN='https://web-static.hg-cdn.com/endfield/webview/_version_briefing/'
STATE=Path('data/endfield-preview.json')
FEED=Path('data/endfield.json')
CHANNEL='1586408375909093530'
TWITTER_ORIGINAL_CHANNEL='1315941758424584232'

def get(url,token=None):
    headers={'User-Agent':'Gametracker/1.0'}
    if token:headers['Authorization']='Bot '+token
    with urllib.request.urlopen(urllib.request.Request(url,headers=headers),timeout=10) as r:
        return r.read(16000000)

def guide(script,src):
    # Only decode a quoted JSON literal. No JS evaluation.
    a=script.index('{"meta":{"version":')-1
    if script[a]!="'":raise ValueError('unknown guide encoding')
    b=script.index("')",a)
    literal=script[a:b+1]
    if re.search(r"(?<!\\)'",literal[1:-1]):raise ValueError('unexpected literal')
    data=json.loads(ast.literal_eval(literal))
    base=src.rsplit('/',1)[0]+'/'
    pattern=r'\w+\.p\+"(assets/imgs/[a-zA-Z0-9_.-]+)"'
    names=dict(re.findall(r'(\w+)='+pattern,script))
    urls={}
    for key,var,path in re.findall(r'"([\w.-]+)":(?:'+pattern+r'|(\w+)(?=[,}]))',script):
        file=var or names.get(path)
        if file:urls[key]=base+file
    def image(o):return urls.get(o.get('assetKey'))
    def ko(o):return o.get('name',{}).get('ko-kr')
    asia=data['loading']['timeByServer']['asia']
    day=dt.datetime.strptime(asia['openTime'].split()[0].replace('-','/'),'%Y/%m/%d').date().isoformat()
    def period(t):
        # Asia server guide clock is UTC+8; do not invent maintenance-end time.
        if not t or t.get('endTimeDisplay')=='alwaysAvailable':return None
        try:
            def stamp(v):
                return (dt.datetime.strptime(v.replace('-','/'),'%Y/%m/%d %H:%M:%S')+dt.timedelta(hours=1)).isoformat(timespec='minutes')
            start,end=stamp(t['openTime']),stamp(t['closeTime'])
        except (KeyError,ValueError,TypeError):return None
        if start[:10]<day or end<=start:return None
        return dict(start=start[:10] if t.get('startsAfterUpdate') else start,end=end,afterUpdate=bool(t.get('startsAfterUpdate')))
    events={}
    for group in ('story','gameplay'):
        for e in data[group]:
            if not ko(e) or not image(e['visual']):continue
            labels=[x.get('ko-kr','') for x in e.get('tags',[]) if isinstance(x,dict)]
            desc=e.get('description',{})
            events[ko(e)]={'image':image(e['visual']),'gift':any(r.get('id','').startswith('chr_') for r in e.get('rewards',[])),
                           'category':group,'labels':labels,'body':desc.get('ko-kr','') if isinstance(desc,dict) else '',
                           'period':period(e.get('timeByServer',{}).get('asia'))}
    rec=next((r for r in data['recommendations'] if r['targetTab']=='characters'),{})
    art=rec.get('visuals',[])
    chars=data['characters']
    portraits={};pickup_periods={}
    for i,c in enumerate(chars):
        if not ko(c) or not c.get('gachaPoolId'):continue
        pic=image(art[i]) if len(art)==len(chars) else image(c['visual'])
        if pic:portraits[ko(c)]=pic
        if p:=period(c.get("gachaTimeByServer",{}).get("asia")):pickup_periods[ko(c)]=p
    if not events and not portraits:raise ValueError('missing guide pictures')
    return dict(schema=2,day=day,src=src,version=data.get("meta",{}).get("version",""),events=events,portraits=portraits,pickupPeriods=pickup_periods)

def norm(s):return re.sub('[^가-힣a-z0-9]','',s.lower())

def decorate(doc,g):
    from collect_endfield import row,fixed_event_art
    day=g['day']
    updates=[e for e in doc['events'] if e['type']=='update']
    if not any(e['start'][:10]==day for e in updates) and (not updates or max(e['start'][:10] for e in updates)<day):
        doc['events'].append(row('update','버전 업데이트',day,'',PAGE,preview=True))
    # Official guide periods are valid previews before the permitted GG query.
    from event_rules import mark_attendance
    from pickup_kind import previous_round_item,gg_dates,prefer
    v=re.fullmatch(r'v(\d+)d(\d+)',g.get('version',''))
    if v:
        for e in doc['events']:
            if e['type']=='update' and e.get('preview') and e['start'][:10]==day:
                e['title']=v[1]+'.'+v[2]+' 버전 업데이트'
    actual=next((e['start'] for e in doc['events'] if e['type']=='update' and not e.get('preview') and e['start'][:10]==day and 'T' in e['start']),None)
    def from_period(kind,name,p):
        a=actual if p.get('afterUpdate') and actual else p['start']
        e=row(kind,name,a,p['end'],PAGE,preview=True,guideVersion=g.get('version',''))
        if p.get('afterUpdate') and not actual:e['startLabel']='버전 업데이트 후'
        return e
    def add(e):
        old=previous_round_item(doc['events'],e) if e['type']=='pickup' else next((r for r in doc['events'] if r['type']=='event' and norm(r['title'])==norm(e['title']) and r['start'][:10]==e['start'][:10]),None)
        if not old:doc['events'].append(e);return
        gg=gg_dates(old) if e['type']=='pickup' else {}
        if old.get('preview') and old.get('guideVersion'):
            old.update(start=e['start'],end=e['end'])
            if e.get('startLabel'):old['startLabel']=e['startLabel']
            else:old.pop('startLabel',None)
        if gg:
            notice=old.get('noticePeriod') if not old.get('preview') else {'start':e['start'],'end':e['end']}
            # A GG planned card can have only its start; use the guide end
            # as fallback until GG or a confirmed official notice supplies it.
            if old.get('preview') and not old.get('end'):old['end']=e['end']
            prefer(old,gg,notice)
    for name,info in g['events'].items():
        if info.get('category')!='gameplay' or not info.get('period'):continue
        if re.search(r'상시|메인 선행 해제|시즌\s*패스|통행증|복귀|충전|출석',name):continue
        e=from_period('event',name,info['period'])
        mark_attendance(e,name,info.get('body','')+' '+' '.join(info.get('labels',[])))
        if any(e.get(k) for k in ('attendance','returnEvent','topUpEvent','seasonPass')):continue
        if info.get('gift'):e.update(freeCharacter=True,taskEligible=True)
        add(e)
    for name,p in g.get('pickupPeriods',{}).items():
        e=from_period('pickup',name,p)
        e.update(pickupKind='new',pickupKindSource='notice')
        add(e)
    lookup={norm(k):v for k,v in g['events'].items()}
    for e in doc['events']:
        if not e.get('start') or not 0<=(dt.date.fromisoformat(e['start'][:10])-dt.date.fromisoformat(day)).days<=55:continue
        if any(day<u['start'][:10]<=e['start'][:10] for u in updates):continue
        if e['type']=='event':
            info=lookup.get(norm(e['title']))
            if not info:continue
            if info['gift'] and not e.get('attendance') and not e.get('seasonPass'):e.update(freeCharacter=True,taskEligible=True)

    for e in doc['events']:fixed_event_art(e)

def discord_messages():
    token=os.getenv('DISCORD_BOT_TOKEN')
    if not token:return []
    try:return json.loads(get('https://discord.com/api/v10/channels/'+CHANNEL+'/messages?limit=50',token))
    except Exception as ex:print('::warning::Endfield Discord',type(ex).__name__);return []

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

def broadcast_fallback(doc,messages,now):
    """Official X advance notices via the already configured Discord mirror.
    Do not turn an announcement into a post-broadcast confirmation signal."""
    from collect_videos import preview_notice, merge_broadcast, notice_rank, matching_broadcast
    events={e['id']:e for e in doc['events']}
    for m in reversed(messages):
        if (m.get('message_reference') or {}).get('type')==1:
            m=forward_snapshot(m,CHANNEL,TWITTER_ORIGINAL_CHANNEL)
            if m is None:continue
        elif not m.get('flags',0)&2 or str(m.get('channel_id',CHANNEL))!=CHANNEL:continue
        links=set(re.findall(r'https://(?:www\.)?(?:x\.com|twitter\.com)/AKEndfieldKR/status/(\d+)',json.dumps(m),re.I))
        if len(links)!=1:continue
        pid=next(iter(links))
        stamp=dt.datetime.fromtimestamp(((int(pid)>>22)+1288834974657)/1000,KST)
        if not 0<=(now-stamp).total_seconds()<=30*86400:continue
        parts=[m.get('content','')]+[e.get(k,'') or '' for e in m.get('embeds',[]) for k in ('title','description')]
        text='\n'.join(parts)
        # Locate the actual announcement sentence, not the rest of the promotional copy.
        for line in text.splitlines():
            if not re.search(r'방송(?:이|은|\s*일시|\s*시간)',line):continue
            row=preview_notice('endfield',line,text,'https://x.com/AKEndfieldKR/status/'+pid,stamp.date(),'discord-x')
            if not row:continue
            if row['start']<now.strftime('%Y-%m-%dT%H:%M'):continue
            keys=matching_broadcast('endfield',row,events)
            if any(notice_rank(events[k])==2 for k in keys):continue
            merge_broadcast(events,row)
            break
    doc['events']=list(events.values())

def discover(now,messages=None):
    ids={}
    if messages is None:messages=discord_messages()
    for m in messages:
        if (m.get('message_reference') or {}).get('type')==1:
            m=forward_snapshot(m,CHANNEL,TWITTER_ORIGINAL_CHANNEL)
            if m is None:continue
        elif not m.get('flags',0)&2:continue
        links=re.findall(r'https://(?:www\.)?(?:x\.com|twitter\.com)/AKEndfieldKR/status/(\d+)',json.dumps(m),re.I)
        if len(set(links))==1:ids[links[0]]=m
    try:
        q=urllib.parse.quote_plus('site:x.com/AKEndfieldKR "특별 방송 정보"')
        for pid in re.findall(r'x\.com/AKEndfieldKR/status/(\d+)',get('https://search.yahoo.co.jp/search?p='+q).decode(),re.I):
            ids.setdefault(pid,{})
    except Exception as ex:print('::warning::Endfield search',type(ex).__name__)
    for pid in sorted(ids,key=int,reverse=True)[:10]:
        stamp=dt.datetime.fromtimestamp(((int(pid)>>22)+1288834974657)/1000,KST)
        if not 0<= (now-stamp).total_seconds() <= 48*3600:continue
        try:
            tweet=json.loads(get('https://api.fxtwitter.com/AKEndfieldKR/status/'+pid))['tweet']
            if tweet['author']['screen_name'].lower()!='akendfieldkr' or str(tweet['id'])!=pid:continue
            text=tweet['text']
            photos=[p['url'] for p in tweet['media']['photos']]
        except Exception:
            m=ids[pid]
            text=m.get('content','')+' '.join(e.get('description','') for e in m.get('embeds',[]))
            photos=[e.get('image',{}).get('url','') for e in m.get('embeds',[])]+[e.get('url','') for e in m.get('attachments',[])]
        if not re.search(r'방송.{0,10}(정보|종료|총정리)',text,re.S) or not re.search('헤드헌팅|버전 이벤트',text):continue
        urls=[u for u in photos if re.match(r'https://(?:pbs\.twimg\.com/media/|(?:cdn\.discordapp\.com|media\.discordapp\.net)/attachments/)',u)]
        return dict(pid=pid,at=stamp.isoformat(),url=urls[0] if urls else '',photos=urls)

def crops(raw,names):
    from PIL import Image
    im=Image.open(io.BytesIO(raw))
    w,h=im.size
    n=round(h*16/(9*w))
    if not 1<=n<=10 or abs(h*16/(9*w)-n)>.04 or w<600:return {}
    hits={name:set() for name in names}
    for top in range(n-2,-2,-2):
        count=1 if top<0 else 2
        top=max(top,0)
        area=im.crop((0,round(top*h/n),w,round((top+count)*h/n))).resize((1000,562*count))
        buf=io.BytesIO();area.save(buf,'PNG')
        out=subprocess.run(['tesseract','stdin','stdout','-l','kor','--psm','11','-c','tessedit_create_tsv=1'],input=buf.getvalue(),
                           stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=15,check=True,env=dict(os.environ,OMP_THREAD_LIMIT='1')).stdout.decode()
        lines={}
        for line in out.splitlines()[1:]:
            t=line.split('\t')
            if len(t)!=12 or t[0]!='5':continue
            lines.setdefault(tuple(t[1:5]),[]).append(t)
        for words in lines.values():
            label=norm(''.join(t[-1] for t in words))
            for name in names:
                if len(norm(name))<2:continue
                if norm(name)==label.rstrip("0") or any(norm(t[-1])==norm(name) and float(t[10])>=40 for t in words):
                    hits[name].add(top+int(words[0][7])//562)
    # Small nameplates may be missed by whole-sheet OCR. Recheck only
    # unclaimed panels in the nameplate region, using the original resolution.
    missing={name for name,panels in hits.items() if not panels}
    if missing:
        claimed=set().union(*hits.values())
        for i in range(n):
            if i in claimed:continue
            panel=im.crop((0,round(i*h/n),w,round((i+1)*h/n)))
            area=panel.crop((int(w*.48),int(panel.height*.52),int(w*.96),int(panel.height*.80)))
            buf=io.BytesIO();area.save(buf,'PNG')
            out=subprocess.run(['tesseract','stdin','stdout','-l','kor','--psm','11'],input=buf.getvalue(),
                               stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=10,check=True,env=dict(os.environ,OMP_THREAD_LIMIT='1')).stdout.decode()
            labels={norm(line) for line in out.splitlines()}
            for name in missing:
                if norm(name) in labels:hits[name].add(i)
    result={}
    for name,panels in hits.items():
        if len(panels)!=1:continue
        i=next(iter(panels))
        if sum(i in a for a in hits.values())!=1:continue
        result[name]=im.crop((0,round(i*h/n),w,round((i+1)*h/n)))
    return result


def rerun_panel_periods(raw,post_day):
    """Read explicit rerun schedules from the same official X pickup overview.
    Require a rerun heading, uniquely confirmed name and two agreeing dates.
    Never infer a character or a date from a partially recognized panel.
    """
    from PIL import Image, ImageOps
    from collect_endfield import kst
    im=Image.open(io.BytesIO(raw));w,h=im.size
    n=round(h*16/(9*w))
    if w<600 or not 1<=n<=10 or abs(h*16/(9*w)-n)>.04:return []
    if w*h>24000000:return []
    def ocr(panel,box,lang,psm,scale=1,gray=False):
        crop=panel.crop(tuple(round(a*b) for a,b in zip(box,(panel.width,panel.height,panel.width,panel.height))))
        if gray:crop=ImageOps.autocontrast(ImageOps.grayscale(crop))
        if scale!=1:crop=crop.resize((crop.width*scale,crop.height*scale))
        buf=io.BytesIO();crop.save(buf,'PNG')
        return subprocess.run(['tesseract','stdin','stdout','-l',lang,'--psm',str(psm)],input=buf.getvalue(),stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=8,check=True,env=dict(os.environ,OMP_THREAD_LIMIT='1')).stdout.decode()
    def names(text):
        return {line.strip() for line in text.splitlines() if re.fullmatch(r'[가-힣]{2,8}',line.strip())}
    def dates(text):
        # Official Endfield Korean briefing banners use the Asia server clock;
        # use the same UTC+8 -> KST conversion as the official notice collector.
        matches=re.findall(r'(20\d{2}/\d{1,2}/\d{1,2})[ .]+(\d{1,2}:\d{2})',text)
        if len(matches)!=2 or '~' not in text:return None
        try:a,b=(kst(' '.join(x)) for x in matches)
        except ValueError:return None
        start,end=dt.date.fromisoformat(a[:10]),dt.date.fromisoformat(b[:10])
        if not 0<=(start-post_day).days<=50 or not 0<(end-start).days<=50 or b<=a:return None
        return (a,b)
    result=[]
    for i in range(n):
        panel=im.crop((0,round(i*h/n),w,round((i+1)*h/n)))
        # The banner label and nameplate are separate from the illustration.
        # Confirm against two OCR readings to avoid registering a name from art.
        label_box=(.60,.24,.97,.42)
        if '재구축' not in norm(ocr(panel,label_box,'kor',11)):continue
        if '재구축' not in norm(ocr(panel,label_box,'kor',11,2)):continue
        name_box=(.60,.62,.83,.76)
        found=names(ocr(panel,name_box,'kor',11)) & names(ocr(panel,name_box,'kor',11,2))
        if len(found)!=1:continue
        first=dates(ocr(panel,(.681,.569,.929,.605),'eng',7,3,True))
        second=dates(ocr(panel,(.682,.571,.929,.603),'eng',7,3,True))
        if not first or first!=second:continue
        result.append(dict(name=next(iter(found)),start=first[0],end=first[1],panel=i))
    return result


def complete_gg_pickups(doc,post):
    """Complete a verified PickupGG row using the saved official X overview."""
    from pickup_kind import gg_dates,prefer,identity
    if not post or not post.get('at'):return
    now=dt.datetime.now(KST)
    stamp=dt.datetime.fromisoformat(post['at'])
    if not 0<=(now-stamp).total_seconds()<3*86400:return
    pending=[e for e in doc['events'] if e.get('type')=='pickup' and e.get('preview') and gg_dates(e)
             and e.get('start') and 0<=(dt.date.fromisoformat(e['start'][:10])-stamp.date()).days<=50
             and (not e.get('image') or not e.get('end'))]
    if not pending:return
    raw_cache={}
    if any(e.get('pickupKind')=='rerun' and not e.get('end') for e in pending):
        periods=post.get('pickupRerunScheduleV1')
        if periods is None:
            url=post.get('url') or next(iter(post.get('photos',[])),'')
            if re.match(r'https://(?:pbs\.twimg\.com/media/|(?:cdn\.discordapp\.com|media\.discordapp\.net)/attachments/)',url):
                try:
                    raw_cache[url]=get(url+('?name=orig' if 'pbs.twimg.com/' in url and '?' not in url else ''))
                    periods=rerun_panel_periods(raw_cache[url],stamp.date())
                    if periods:post['pickupRerunScheduleV1']=periods
                except Exception as ex:print('::warning::Endfield preview end fallback',type(ex).__name__)
        for e in pending:
            if e.get('pickupKind')!='rerun' or e.get('end'):continue
            matches=[x for x in (periods or []) if identity(dict(game='endfield',title=x['name']))==identity(e)
                     and x['start'][:10]==e['start'][:10]]
            if len(matches)!=1:continue
            q=matches[0]
            e['end']=q['end']
            prefer(e,gg_dates(e),{'start':q['start'],'end':q['end']})
    pickup_art(doc,post,raw_cache)


def remove_guide_pickup_art(doc):
    # Do not show square portrait crops as pickup banners. Keep formal banners
    # and any already verified X panels untouched, including official notices.
    for e in doc['events']:
        if e.get('type')!='pickup' or not e.get('preview'):continue
        if e.get('imageKind')=='guide' or str(e.get('image','')).startswith(CDN):
            for field in ('image','imageKind','cachedBanner','cachedSource'):
                e.pop(field,None)


def pickup_art(doc,post,raw_cache=None):
    if raw_cache is None:raw_cache={}
    from PIL import Image, ImageOps
    start=dt.datetime.fromisoformat(post['at']).date()
    rows=[e for e in doc['events'] if e['type']=='pickup' and e.get('preview')
          and e.get('pickupKind') in ('new','rerun','collab') and not e.get('image')
          and e.get('start') and 0<=(dt.date.fromisoformat(e['start'][:10])-start).days<=50]
    if not rows:return
    # Scope the retry budget to this set of unresolved characters, not the old
    # rerun-only counter. Allow late GG rows to use the same preview post.
    key='|'.join(sorted(e['id'] for e in rows))
    attempts=post.setdefault('pickupArtAttempts',{})
    if attempts.get(key,0)>=3:return
    urls=list(dict.fromkeys(u for u in [post.get('url',''),*post.get('photos',[])] if u))
    if not urls:return
    attempts[key]=attempts.get(key,0)+1
    # The pickup overview is normally the first image. Try further sheets if
    # needed, but bound work so an unmatched OCR label cannot stall cf_hour.
    import time
    deadline=time.monotonic()+65
    pending={e['title'] for e in rows}
    for url in urls[:4]:
        if not pending or time.monotonic()>=deadline:break
        if not re.match(r'https://(?:pbs\.twimg\.com/media/|(?:cdn\.discordapp\.com|media\.discordapp\.net)/attachments/)',url):continue
        try:
            if url not in raw_cache:raw_cache[url]=get(url+('?name=orig' if 'pbs.twimg.com/' in url and '?' not in url else ''))
            pics=crops(raw_cache[url],pending)
        except Exception as ex:
            print('::warning::Endfield pickup sheet',type(ex).__name__)
            continue
        for e in rows:
            name=e['title']
            if name not in pending or name not in pics:continue
            path=Path('data/endfield-banners')/(hashlib.sha256((post['pid']+e['id']+'|x-pickup-v2').encode()).hexdigest()[:20]+'.webp')
            path.parent.mkdir(exist_ok=True)
            pic=pics[name].convert('RGB')
            w=min(1280,pic.width,pic.height*16//9)//16*16
            if w<480:continue
            tmp=path.with_suffix('.tmp')
            ImageOps.fit(pic,(w,w*9//16),Image.Resampling.LANCZOS).save(tmp,format='WEBP',quality=93)
            tmp.replace(path)
            e.update(image='./'+str(path),imageKind='preview-crop',cachedBanner='./'+str(path),cachedSource='./'+str(path))
            pending.remove(name)
            print('Endfield X pickup art:',name)
    for name in sorted(pending):print('::warning::Endfield unmatched preview:',name)

def write(p,x):
    tmp=p.with_suffix('.tmp')
    tmp.write_text(json.dumps(x,ensure_ascii=False,indent=2)+'\n')
    tmp.replace(p)

def cache_art(doc):
    from PIL import Image, ImageOps
    folder=Path('data/endfield-banners')
    folder.mkdir(exist_ok=True)
    for e in doc['events']:
        if e.get('type')=='event' and (e.get('imageKind')=='guide' or str(e.get('image','')).startswith(CDN)):
            e.update(image='',imageKind='',cachedBanner='',cachedSource='')
            continue
        url=e.get('image','')
        if not url.startswith('https://web-static.hg-cdn.com/'):continue
        path=folder/(hashlib.sha256(url.encode()).hexdigest()[:20]+'.webp')
        try:
            if not path.exists():
                with Image.open(io.BytesIO(get(url))) as im:
                    if im.width*im.height>24000000:raise ValueError('oversized image')
                    w=min(1280,im.width,im.height*16//9)//16*16
                    pic=ImageOps.fit(im.convert('RGBA'),(w,w*9//16),Image.Resampling.LANCZOS)
                    tmp=path.with_suffix('.tmp')
                    pic.save(tmp,format='WEBP',quality=90)
                    tmp.replace(path)
            e.update(cachedBanner='./'+str(path),cachedSource=url)
        except Exception as exc:
            print('::warning::Endfield image cache',e['id'],type(exc).__name__)


def store_event(pic,key):
    from PIL import ImageOps,Image
    path=Path('data/endfield-banners')/(hashlib.sha256(key.encode()).hexdigest()[:20]+'.webp')
    path.parent.mkdir(exist_ok=True)
    if not path.exists():
        w=min(1280,pic.width,pic.height*16//9)//16*16
        tmp=path.with_suffix('.tmp')
        ImageOps.fit(pic.convert('RGB'),(w,w*9//16),Image.Resampling.LANCZOS).save(tmp,format='WEBP',quality=93)
        tmp.replace(path)
    return './'+str(path)

def read_panel(pic):
    from PIL import Image
    buf=io.BytesIO()
    pic.resize((1152,648),Image.Resampling.BICUBIC).save(buf,'PNG')
    res=subprocess.run(['tesseract','stdin','stdout','-l','kor','--psm','11'],input=buf.getvalue(),
        stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=12,check=True,env=dict(os.environ,OMP_THREAD_LIMIT='1'))
    return norm(res.stdout.decode())

def panel_name(text,names):
    if re.search('통행증|통앵증|시즌패스|배틀패스|자동추천',text):return None
    matched=[]
    for name in names:
        n=norm(name)
        if len(n)<4:continue
        size=max(4,(len(n)+1)//2)
        if any(n[i:i+size] in text for i in range(len(n)-size+1)):matched.append(name)
    return matched[0] if len(matched)==1 else None

def scan_events(g,post):
    from PIL import Image
    if not post or not post.get('photos'):return
    days=(dt.date.fromisoformat(g['day'])-dt.datetime.fromisoformat(post['at']).date()).days
    if not 0<=days<=28:return
    # Save each processed sheet, so later runs only inspect missing sheets.
    done=g.setdefault('sheets',[])
    candidates=[n for n in g['events'] if not re.search('상시|통행증|출석|패스',n)]
    for pos,url in enumerate(post['photos'][:6]):
        key=str(post['pid'])+'-'+str(pos)
        if key in done:continue
        try:
            sheet=Image.open(io.BytesIO(get(url)))
            w,h=sheet.size
            n=round(h*16/(9*w))
            if 1<=n<=8 and abs(h*16/(9*w)-n)<.04 and w>=600 and w*h<=20000000:
                for i in range(n):
                    pic=sheet.crop((0,round(i*h/n),w,round((i+1)*h/n)))
                    name=panel_name(read_panel(pic),candidates)
                    if not name or g['events'][name].get('slide'):continue
                    path=store_event(pic,'x-event-'+key+'-'+str(i))
                    g['events'][name].update(slide=path,panel=[pos,i])
                    print('Endfield X event',name,pos,i)
            done.append(key)
        except Exception as ex:print('::warning::Endfield event sheet',pos,type(ex).__name__)

def event_art(doc,g):
    from PIL import Image
    lookup={norm(k):v for k,v in g['events'].items()}
    for e in doc['events']:
        if e.get('type')!='event' or not e.get('start'):continue
        if not 0<=(dt.date.fromisoformat(e['start'][:10])-dt.date.fromisoformat(g['day'])).days<=55:continue
        if e.get('image') and e.get('imageKind') not in ('guide','event-art','x-event'):continue
        info=lookup.get(norm(e['title']))
        if not info:continue
        path=info.get('slide')
        kind='x-event'
        if not path or not Path(path).is_file():
            kind='event-art'
            url=info['image']
            path=info.get('center')
            if not path or not Path(path).is_file():
                try:
                    im=Image.open(io.BytesIO(get(url)))
                    w,h=im.size
                    if w<800 or h<450:continue
                    # Extract only the original RGB artwork, omitting the UI fade mask and frame.
                    width=min(int(w*.50),int(h*.65*16/9))//16*16
                    height=width*9//16
                    x=int((w-width)*.445)
                    y=int(.055*h)
                    pic=im.crop((x,y,x+width,y+height))
                    if 'A' in im.getbands() and pic.getchannel('A').getextrema()[0]<45:continue
                    path=store_event(pic,'center-v1-'+url)
                    info['center']=path
                except Exception as ex:
                    print('::warning::Endfield art fallback',e['title'],type(ex).__name__)
                    continue
        e.update(image=path,imageKind=kind,cachedBanner=path,cachedSource=path)


def run():
    now=dt.datetime.now(KST)
    state=json.loads(STATE.read_text()) if STATE.exists() else {}
    doc=json.loads(FEED.read_text())
    g=state.get('guide')
    try:
        src=re.search(re.escape(CDN)+r'[\w.-]+/[\w.-]+\.js',get(PAGE).decode())[0]
        if not g or src!=g['src'] or g.get('schema')!=2:
            g=guide(get(src).decode(),src)
            state['guide']=g
    except Exception as ex:print('::warning::Endfield guide unavailable',type(ex).__name__)
    if g:
        decorate(doc,g)
        print('Endfield guide',g['day'],list(g['portraits']),len(g['events']),'event images')
    remove_guide_pickup_art(doc)
    post=state.get('post')
    need_post=not post or not post.get('photos') or now-dt.datetime.fromisoformat(post['at'])>dt.timedelta(days=2)
    from collect_videos import notice_rank
    need_broadcast=not any(e.get('type')=='broadcast' and notice_rank(e)==2 and e.get('start','')>=now.strftime('%Y-%m-%dT%H:%M') for e in doc['events'])
    messages=discord_messages() if need_post or need_broadcast else []
    if need_broadcast:broadcast_fallback(doc,messages,now)
    if need_post:
        post=discover(now,messages)
        if post:state['post']=post
    if post and now-dt.datetime.fromisoformat(post['at'])<dt.timedelta(days=3):
        print('Endfield preview post',post['pid'])
        try:pickup_art(doc,post)
        except Exception as ex:print('::warning::Endfield preview crop',type(ex).__name__)
    if g:
        try:scan_events(g,state.get('post'))
        except Exception as ex:print('::warning::Endfield X event scan',type(ex).__name__)
        event_art(doc,g)
    doc['events'].sort(key=lambda e:(e['start'],e['id']))
    summary=os.getenv('GITHUB_STEP_SUMMARY')
    if summary:
        with open(summary,'a',encoding='utf8') as f:
            print('### 엔드필드 프리뷰',file=f)
            print('- 가이드 기준일 '+(g['day'] if g else '미확인'),file=f)
            print('- X 방송 정리 '+(post['at'] if post else '최근 게시물 미확인'),file=f)
            print('- 임시 이미지 적용 '+str(sum(e.get('imageKind') in ('guide','preview-crop','event-art','x-event') for e in doc['events']))+'건',file=f)
    cache_art(doc)
    write(FEED,doc)
    write(STATE,state)

if __name__=='__main__':run()
