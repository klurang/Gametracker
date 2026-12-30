"""Discover individual artwork in official long preview cards; OCR, not fixed slide coordinates.
Successful image scans are cached. Discord is used only when official recap is missing.
"""
import datetime as dt
import hashlib
import io
import json
import os
import re
import subprocess
import urllib.request
from difflib import SequenceMatcher
from pathlib import Path

CACHE=Path('data/zzz-preview.json')
DIR=Path('data/zzz-banners')
CHANNEL='1586984691054022780'
TWITTER_ORIGINAL_CHANNEL='1257845257559736350'
HOSTS={'fastcdn.hoyoverse.com','pbs.twimg.com','cdn.discordapp.com','media.discordapp.net','nng-phinf.pstatic.net'}
def download(url):
    from urllib.parse import urlsplit
    if urlsplit(url).scheme!='https' or urlsplit(url).hostname not in HOSTS:raise ValueError('Unsupported image host')
    req=urllib.request.Request(url,headers={'User-Agent':'Gametracker public news reader','Referer':'https://game.naver.com/'})
    with urllib.request.urlopen(req,timeout=15) as f:
        if urlsplit(f.url).hostname not in HOSTS:raise ValueError('Image redirected off approved host')
        content=f.read(15*1024*1024+1)
    if len(content)>15*1024*1024:raise ValueError('Oversized image')
    return content

def ocr(im,psm=7,lang='kor+eng'):
    buf=io.BytesIO();im.save(buf,'PNG')
    return subprocess.run(['tesseract','stdin','stdout','-l',lang,'--psm',str(psm)],input=buf.getvalue(),capture_output=True,check=True,timeout=12).stdout.decode().strip()

def runs(mask):
    import numpy as np
    ids=np.where(np.diff(np.r_[False,mask,False]))[0]
    return [(int(a),int(b)) for a,b in zip(ids[::2],ids[1::2])]

def frame_bounds(a):
    h,w,_=a.shape
    l=a[:,int(w*.023):int(w*.035)].mean((1,2));r=a[:,int(w*.965):int(w*.977)].mean((1,2))
    return [(s,e) for s,e in runs((l<110)&(r<110)) if e-s>w*.36]

def art_bounds(im):
    import numpy as np
    a=np.array(im.convert('RGB'));h,w,_=a.shape
    panels=frame_bounds(a)
    mid=a[:,int(w*.1):int(w*.9)]
    pale=((mid.min(2)>145)&((mid.max(2)-mid.min(2))<35)).mean(1)>.94
    white=[(s,e) for s,e in runs(pale) if e-s>=w*.009]
    # The frame and full-width pale spacer strips locate the artwork. Do not
    # apply hard-coded coordinates tied to one version or one composite image.
    for i,(s,e) in enumerate(panels):
        if s<.8*w:continue
        pickup=e-s>1.25*w
        bottom=min(h,panels[i+1][0] if i+1<len(panels) else e+int(w*.3))
        candidates=[(b,c) for (_,b),(c,_) in zip(white,white[1:]) if s+.06*w<b<s+(.68 if pickup else .58)*w
                    and c<bottom and (.51*w<c-b<.9*w if pickup else .27*w<c-b<.56*w)]
        if not candidates:continue
        y,z=max(candidates,key=lambda t:t[1]-t[0])
        yield pickup,s,y,z

def crop_art(im,y,z):
    w=im.width;left=int(w*.06);right=int(w*.94)
    y+=max(2,int(w*.003));z-=max(2,int(w*.004))
    width=right-left;height=z-y
    if width/height>16/9:
        nw=int(height*16/9);left+=(width-nw)//2;right=left+nw
    else:
        nh=int(width*9/16);y+=max(0,int((height-nh)*.18));z=y+nh
    return im.crop((left,y,right,z)).resize((640,360))

# Alternative card layout: title, character art, colored name plate, W-engine.
# No dependency on a pale horizontal separator. Geometry is relative to each
# detected frame; accept only a name corroborated by existing pickup data.
def framed_pickups(im,source,known,skip):
    from PIL import ImageOps
    import numpy as np
    from collect_zzz import name_key
    a=np.array(im);w,h=im.size
    names={name_key(n):n for n in known}
    def boundary(s,lo,hi,minimum,first=False):
        l=s+int(w*lo);r=min(h,s+int(w*hi))
        if l<1 or r<=l:return None
        d=np.abs(np.diff(a[l-1:r,int(w*.09):int(w*.91)].astype('int16'),axis=0)).mean(2)
        v=(d>25).mean(1)
        if not len(v) or float(v.max())<minimum:return None
        ids=np.where(v>=max(minimum,float(v.max())*.38))[0]
        return l+int(ids[0] if first else v.argmax())
    def read(s,x,y,x2,y2,scale=2,invert=False,psm=7):
        p=im.crop((int(w*x),s+int(w*y),int(w*x2),s+int(w*y2)))
        p=ImageOps.autocontrast(p.convert('L')).resize((p.width*scale,p.height*scale))
        if invert:p=ImageOps.invert(p)
        if scale==3:p=ImageOps.expand(p,20,fill=0)
        return ''.join(re.findall('[가-힣]+',ocr(p,psm,'kor')))
    result=[]
    for s,e in frame_bounds(a):
        if s<.8*w or not 1.25*w<e-s<3*w or any(abs(s-p)<.10*w for p in skip):continue
        y=boundary(s,.08,.15,.10);z=boundary(s,.72,.78,.18,True)
        if y is None or z is None or not .51*w<z-y<.80*w:continue
        # Short and long agent names need different line widths. Preserve OCR
        # alternatives for later matching when GG is registered after the recap.
        aliases=[]
        for box in [(.20,.775,.62,.90,2,False,7),(.19,.785,.48,.89,2,False,7),(.20,.78,.44,.90,3,True,8)]:
            try:n=read(s,*box)
            except (OSError,ValueError,subprocess.SubprocessError):continue
            if 2<=len(n)<=5 and n not in aliases:aliases.append(n)
            if n in names:break
        if not aliases:continue
        # No speculative schedule creation: this format supplies artwork only.
        exact=[names[n] for n in aliases if n in names]
        if len(set(exact))>1:continue
        name=exact[0] if exact else aliases[0]
        # Remove the inside frame as well as the outer spacer, and retain the
        # top of the portrait (the face) when converting to landscape.
        left,right=int(w*.095),int(w*.905)
        dh=int((right-left)*9/16)
        if z-y<dh:continue
        pic=im.crop((left,y+2,right,y+2+dh)).resize((640,360))
        DIR.mkdir(exist_ok=True,parents=True)
        key=hashlib.sha256((source+'|frame-v2|'+str(s)).encode()).hexdigest()[:20]
        path=DIR/(key+'.webp');pic.save(path,'WEBP',quality=89)
        result.append(dict(kind='pickup',name=name,aliases=aliases,phase='',image='./'+path.as_posix(),source=source,matchMode='exact-name'))
        print('ZZZ framed pickup',name,aliases)
    return result

def card_match(card,names):
    if card.get('matchMode')=='exact-name':
        from collect_zzz import name_key
        found={n for n in names if name_key(n) in {name_key(a) for a in card.get('aliases',[card['name']])}}
        return next(iter(found)) if len(found)==1 else None
    return match(card['name'],names)

def scan(raw,source,known=()):
    from PIL import Image,ImageOps
    import numpy as np
    im=Image.open(io.BytesIO(raw)).convert('RGB');w,h=im.size
    if w<450 or h<w*2 or w*h>40_000_000:return []
    result=[];phase='';located=[]
    for pickup,s,y,z in art_bounds(im):
        try:
            if pickup:
                # Saturation separates colored agent name from its pale plate.
                p=im.crop((int(w*.205),int(z+.025*w),int(w*.58),int(z+.145*w)))
                a=np.array(p,dtype='int16');mask=(a.max(2)-a.min(2))>45
                mono=Image.fromarray(np.where(mask,0,255).astype('uint8')).resize((p.width*3,p.height*3))
                name=ocr(mono,7,'kor')
                if not re.search('[가-힣]{2}',name):
                    p=im.crop((int(w*.205),int(z+.04*w),int(w*.58),int(z+.13*w)))
                    a=np.array(p,dtype='int16');mask=(a.max(2)-a.min(2))>45
                    name=ocr(Image.fromarray(np.where(mask,0,255).astype('uint8')).resize((p.width*3,p.height*3)),7,'kor')
                # Full top section contains the separately printed phase date.
                if y-s>.22*w:
                    t=ocr(im.crop((0,s,w,min(im.height,s+int(w*1.24)))),6)
                    lines=[l for l in t.splitlines() if '~' in l and '월' in l and re.search(r'\d{1,2}:\d{2}',l)]
                    phase=lines[0] if len(lines)==1 else ''
                # The next card with no date header inherits the same phase.
                label='pickup'
            else:
                p=im.crop((int(w*.165),max(s,int(y-.115*w)),int(w*.91),int(y-.048*w)))
                name=ocr(ImageOps.autocontrast(p.convert('L')).resize((p.width*2,p.height*2)),7)
                label='event'
            name=' '.join(re.findall(r'[가-힣]+',name))
            if len(name.replace(' ',''))<2:continue
            pic=crop_art(im,y,z)
            DIR.mkdir(exist_ok=True,parents=True)
            key=hashlib.sha256((source+'|'+str(y)).encode()).hexdigest()[:20]
            path=DIR/(key+'.webp');pic.save(path,'WEBP',quality=89)
            result.append(dict(kind=label,name=name,phase=phase if pickup else '',image='./'+path.as_posix(),source=source))
            if pickup:located.append(s)
            print('ZZZ preview panel',label,name,phase.replace('\n',' ')[:100] if pickup else '')
        except (ValueError,OSError,subprocess.SubprocessError) as exc:print('ZZZ OCR panel skipped',type(exc).__name__)
    result.extend(framed_pickups(im,source,known,located))
    return result

def match(name,names):
    from collect_zzz import name_key
    key=name_key(name)
    ranked=sorted(((SequenceMatcher(None,key,name_key(n)).ratio(),n) for n in set(names)),reverse=True)
    if not ranked:return None
    best,n=ranked[0]
    if best==1 or (best>=.73 and len(key)>=3 and (len(ranked)==1 or best-ranked[1][0]>=.16)):return n
    return None

def phase_span(text,anchor,version):
    # OCR month/day only; reject impossible or uncorroborated ranges.
    # OCR sometimes reads the Hangul day suffix as 21 or 2!.
    text=re.sub(r'(\d{1,2})2!(?=\s)',r'\1일',text)
    text=re.sub(r'(?<=월 )([1-9])21(?=\s+\d{1,2}:)',r'\1일',text)
    m=re.search(r'(\d{1,2})월\s*(\d{1,2})\s*일?\s*(업데이트\s*후|\d{1,2}:\d{2}).{0,8}~\s*(\d{1,2})월\s*(\d{1,2})\s*일?\s*(\d{1,2}:\d{2})',text)
    if not m:return None
    def when(month,day,clock):
        y=anchor.year+(anchor.month>=11 and int(month)<=2)
        return dt.datetime.fromisoformat(f'{y}-{int(month):02d}-{int(day):02d}T{clock}').isoformat(timespec='minutes')
    try:
        if '업데이트' in m[3]:
            printed=when(m[1],m[2],'00:00')[:10]
            a=version.get('open') or printed
            if a[:10]!=printed:return None
        else:a=when(m[1],m[2],m[3])
        b=when(m[4],m[5],m[6])
        if not a or not a<b or (dt.datetime.fromisoformat(b)-dt.datetime.fromisoformat(a)).days>70:return None
        if (dt.date.fromisoformat(a[:10])-anchor).days not in range(-2,65):return None
        return a,b
    except ValueError:return None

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

def discord():
    token=os.getenv('DISCORD_BOT_TOKEN')
    if not token:return []
    req=urllib.request.Request('https://discord.com/api/v10/channels/'+CHANNEL+'/messages?limit=30',headers={'Authorization':'Bot '+token,'User-Agent':'Gametracker'})
    try:
        with urllib.request.urlopen(req,timeout=12) as f:messages=json.load(f)
    except Exception as exc:
        print('::warning::ZZZ Discord fallback unavailable',type(exc).__name__);return []
    result=[]
    for m in messages:
        if (m.get('message_reference') or {}).get('type')==1:
            m=forward_snapshot(m,CHANNEL,TWITTER_ORIGINAL_CHANNEL)
            if m is None:continue
        text=m.get('content','')+' '+ ' '.join(str(e.get('description','')) for e in m.get('embeds',[]))
        if not re.search(r'https://(?:x\.com|twitter\.com)/ZZZ_KO/status/\d+',json.dumps(m),re.I):continue
        if not re.search(r'특별\s*방송|정보\s*일람|총정리',text):continue
        result.extend(e.get('url','') for e in m.get('attachments',[]))
        result.extend(e.get('image',{}).get('url','') for e in m.get('embeds',[]))
    return list(dict.fromkeys(u for u in result if u))[:4]

def verify_official_art(rows,cache,now,fetch=download):
    """Only static landscape banners are usable; cache results by source URL."""
    from concurrent.futures import ThreadPoolExecutor
    from PIL import Image
    seen=cache.setdefault('officialArt',{})
    candidates=[e for e in rows.values() if e.get('imageKind')=='official-card' and e.get('image')]
    # Old pickup associations were unverified. Never let them enter the reusable art cache.
    def clear(e):
        for k in ('image','imageKind','imageSource','imageMatch'):e.pop(k,None)
    for e in candidates:
        if e['type']=='pickup' and e.get('imageMatch') not in ('after-heading-v2','lounge-section-v1'):clear(e)
    candidates=[e for e in candidates if e.get('image')]
    urls=list(dict.fromkeys(e['image'] for e in candidates if e['image'] not in seen))
    def check(url):
        try:
            with Image.open(io.BytesIO(fetch(url))) as im:
                w,h=im.size
                return url, im.format in ('JPEG','PNG','WEBP') and not getattr(im,'is_animated',False) and w>=500 and h>=280 and abs(w/h-16/9)<.12
        except Exception as exc:
            print('ZZZ official art deferred',type(exc).__name__)
            return url,None
    with ThreadPoolExecutor(max_workers=5) as pool:
        for url,result in pool.map(check,urls):
            if result is not None:seen[url]=result
    for e in candidates:
        # If the source is portrait/animated or cannot be verified, the recap
        # crop is eligible instead; never display a complete vertical guide.
        if seen.get(e['image']) is not True:clear(e)

LOUNGE='https://game.naver.com/lounge/ZZZ/board/'
def lounge_cards(title,parts,versions,source):
    """Associate one notice section with its own image, not adjacent weapon art."""
    from collect_zzz import name_key,span,VER
    from event_rules import mark_attendance
    body='\n'.join(p for p in parts if isinstance(p,str))
    version=re.search(VER,title)
    v=version[1] if version else ''
    cards=[]
    if '기간 한정 채널' in title:
        m=re.search(r'변조 이벤트 기간은\s*([^\n]+)',body)
        shared=span(m[1],versions,v) if m else None
        # Lounge order: channel heading → one image → agent/weapon description.
        for i,p in enumerate(parts):
            if not isinstance(p,str) or not re.fullmatch(r'「[^」]+」\s*변조 이벤트',p):continue
            section=[]
            for q in parts[i+1:]:
                if isinstance(q,str) and re.fullmatch(r'「[^」]+」\s*변조 이벤트',q):break
                section.append(q)
                if isinstance(q,str) and '변조 획득 확률' in q:break
            imgs=[q['image'] for q in section if isinstance(q,dict)]
            desc=' '.join(q for q in section if isinstance(q,str))
            n=re.search(r'한정\s*S급\s*에이전트\s*\[([^\]（(]+)',desc)
            local=re.search(r'이벤트 기간\s*:\s*([^\n]+)','\n'.join(q for q in section if isinstance(q,str)))
            period=span(local[1],versions,v) if local else shared
            if n and len(imgs)==1:cards.append(dict(kind='pickup',name=n[1].strip(),period=list(period) if period else None,image=imgs[0],source=source,version=v))
    else:
        n=re.fullmatch(r'「(.+)」\s*이벤트 설명',title)
        if not n:return []
        p=re.search(r'\[이벤트 기간\]\s*([^\n]+)',body)
        period=span(p[1],versions,v) if p else None
        if not period:return []
        probe={'type':'event','game':'zzz','title':n[1]}
        mark_attendance(probe,n[1],body)
        if any(probe.get(k) for k in ('returnEvent','topUpEvent','seasonPass')):return []
        # Graphic header, footer and long animated guide do not qualify.
        imgs=[q['image'] for q in parts if isinstance(q,dict) and q.get('w',0)>=500 and q.get('h',0)>=280 and abs(q['w']/q['h']-16/9)<.12 and not re.search(r'\.gif(?:[?]|$)',q['image'],re.I)]
        if len(imgs)==1:cards.append(dict(kind='event',name=n[1],period=list(period),image=imgs[0],source=source))
    return cards

def discover_lounge(rows,versions,cache,now):
    from collect_zzz import name_key
    from playwright.sync_api import sync_playwright
    import time
    posts=cache.setdefault('loungePosts',{})
    active=[e for e in rows.values() if e['type'] in ('pickup','event') and (e.get('end') or e['start'])[:10]>=now.date().isoformat()]
    event_names={name_key(e['title']) for e in active if e['type']=='event'}
    pickup_rounds=[e for e in active if e['type']=='pickup']
    if not active:return
    deadline=time.monotonic()+70
    with sync_playwright() as pw:
        browser=pw.chromium.launch(headless=True)
        try:
            page=browser.new_page(locale='ko-KR',timezone_id='Asia/Seoul')
            page.set_default_timeout(9000)
            page.goto(LOUNGE+'11',wait_until='domcontentloaded',timeout=12000)
            selector='table tbody tr a[href*="/ZZZ/board/detail/"]'
            page.wait_for_selector(selector,state='attached')
            links=page.locator(selector).evaluate_all("""xs=>xs.filter(a=>a.closest('tr').innerText.includes('젠레스존제로')).map(a=>[a.pathname.split('/').pop(),a.innerText.trim()])""")
            for pid,title in links:
                if time.monotonic()>deadline:break
                if not pid.isdigit():continue
                match=re.fullmatch(r'「(.+)」\s*이벤트 설명',title)
                if not ((match and name_key(match[1]) in event_names) or ('기간 한정 채널' in title and pickup_rounds)):continue
                prior=posts.get(pid,{})
                if prior.get('cards') or (now.timestamp()-prior.get('checked',0)<21600 and ('기간 한정 채널' not in title or prior.get('parser')==2)):continue
                try:
                    source=LOUNGE+'detail/'+pid
                    page.goto(source,wait_until='domcontentloaded',timeout=10000)
                    page.wait_for_selector('.se-main-container',state='attached')
                    data=page.evaluate("""()=>({title:document.querySelector('strong[class*="feed_title"]')?.innerText,author:[...document.querySelectorAll('span[class*="_name_"]')].some(e=>e.innerText.trim()==='젠레스존제로'),parts:[...document.querySelectorAll('.se-main-container p,.se-main-container img')].map(e=>e.tagName==='IMG'?{image:e.currentSrc||e.src,w:e.naturalWidth,h:e.naturalHeight}:e.innerText.replace(/\u200b/g,'').trim()).filter(x=>x!=='')})""")
                    if not data['author'] or data['title']!=title:continue
                    # Lazy-loaded dimensions may be absent just after DOM load;
                    # wait for images to settle, not for ads or other network activity.
                    try:page.wait_for_function("()=>[...document.querySelectorAll('.se-main-container img')].every(i=>i.complete)",timeout=4500)
                    except Exception:pass
                    imgs=page.locator('.se-main-container img').evaluate_all("xs=>xs.map(e=>[e.currentSrc||e.src,e.naturalWidth,e.naturalHeight])")
                    sizes={u:(w,h) for u,w,h in imgs}
                    for q in data['parts']:
                        if isinstance(q,dict) and q['image'] in sizes:q['w'],q['h']=sizes[q['image']]
                    cards=lounge_cards(title,data['parts'],versions,source)
                    posts[pid]={'cards':cards,'checked':now.timestamp(),'parser':2}
                    for card in cards:card['seenDate']=now.date().isoformat()
                    print('ZZZ Lounge',pid,title,len(cards),'banner candidates')
                except Exception as exc:print('ZZZ Lounge notice deferred',pid,type(exc).__name__)
        finally:browser.close()

def apply_lounge(rows,cache,fetch=download,versions=None):
    from collect_zzz import name_key,pickup_art_rounds
    from PIL import Image
    cache.setdefault('officialArt',{})
    cards=[c for p in cache.get('loungePosts',{}).values() for c in p.get('cards',[])]
    for e in rows.values():
        if e['type'] not in ('event','pickup'):continue
        boundary=(e.get('noticePeriod') or {}).get('start') or e['start']
        matched=[c for c in cards if c['kind']==e['type'] and name_key(c['name'])==name_key(e['title']) and ((c.get('period') and c['period'][0][:10]==boundary[:10]) or (not c.get('period') and c['kind']=='pickup' and c.get('seenDate') and [e]==pickup_art_rounds(rows,c['name'],None,c['seenDate'],versions or {},c.get('version',''))))]
        if len({c['image'] for c in matched})!=1:continue
        c=matched[0];u=c['image']
        from urllib.parse import urlsplit
        if urlsplit(u).hostname!='nng-phinf.pstatic.net':continue
        result=cache['officialArt'].get(u)
        if result is None:
            try:
                with Image.open(io.BytesIO(fetch(u))) as im:
                    w,h=im.size
                    result=im.format in ('JPEG','PNG','WEBP') and not getattr(im,'is_animated',False) and w>=500 and h>=280 and abs(w/h-16/9)<.12
                cache['officialArt'][u]=result
            except Exception as exc:print('ZZZ Lounge image deferred',type(exc).__name__);continue
        if result:e.update(image=u,imageKind='official-card',imageSource=c['source'],imageMatch='lounge-section-v1')

def process(rows,versions,previews,now,fetch=download):
    from collect_zzz import row,merge,VER,name_key
    cache=json.loads(CACHE.read_text()) if CACHE.exists() else {}
    entries=cache.setdefault('images',{})
    revisions=cache.setdefault('imageScanRevision',{})
    verify_official_art(rows,cache,now,fetch)
    try:discover_lounge(rows,versions,cache,now)
    except Exception as exc:print('::warning::ZZZ Lounge lookup deferred',type(exc).__name__)
    for x,title,article,url,anchor in previews[-2:]:
        v=re.search(VER,title)
        if not v:continue
        v=v[1]
        if (now.date()-anchor).days>65:continue
        version=versions.get(v,{})
        new_names=[]
        m=re.search(r'신규 에이전트\s*(.+?)\s*(?:출시|등장)',article.text)
        if m:new_names=re.findall(r'「([^」]+)」',m[1])
        sources=article.images
        for source in sources:
            if source not in entries or (not entries[source] and revisions.get(source)!=2):
                try:
                    fresh=scan(fetch(source),source,[r['title'] for r in rows.values() if r['type']=='pickup']+new_names)
                    # Preserve previously successful cards; no repeated hourly OCR.
                    existing=entries.get(source,[])
                    entries[source]=fresh if fresh else existing
                    revisions[source]=2
                except Exception as exc:print('::warning::ZZZ preview image deferred',type(exc).__name__)
            for card in entries.get(source,[]):
                card.update(version=v,anchor=anchor.isoformat())
                known=[e['title'] for e in rows.values() if e['type']==card['kind']]
                candidates=known+new_names if card['kind']=='pickup' else known
                name=card_match(card,candidates)
                if card['kind']=='pickup':
                    # Only a clean OCR name may introduce a rerun; a phase is
                    # mandatory. Otherwise preserve the crop and match GG later.
                    if not name and card.get('matchMode')!='exact-name' and re.fullmatch(r'[가-힣]{2,5}',card['name']):name=card['name']
                    period=phase_span(card['phase'],anchor,version)
                    if name and period:
                        if '업데이트' in card['phase'] and not version:
                            day=period[0][:10]
                            existing=next((r for r in rows.values() if r['type']=='update' and r['start'][:10]==day),None)
                            if not existing:merge(rows,row('update',v+' 버전 업데이트',day,'',url,preview=True))
                            else:
                                if existing.get('preview'):existing['url']=url
                        e=row('pickup',name,*period,url,preview=True,pickupKind='new' if name in new_names else 'rerun',image=card['image'],imageKind='preview',imageSource=source)
                        if name in ('로빈','카프카') and v=='3.4':e['pickupKind']='collab'
                        if '업데이트' in card['phase'] and 'T' not in period[0]:e['startLabel']='버전 업데이트 후'
                        merge(rows,e)
                if name and card.get('matchMode')!='exact-name':
                    for e in rows.values():
                        if e['type']==card['kind'] and name_key(e['title'])==name_key(name) and e['start'][:10]>=anchor.isoformat() and not e.get('image'):
                            e.update(image=card['image'],imageKind='preview',imageSource=source)
    # Official recap is primary. Discord images are only inspected following an
    # announced broadcast while its official recap is not yet available.
    recaps={re.search(VER,p[1])[1] for p in previews if re.search(VER,p[1])}
    pending=[e for e in rows.values() if e['type']=='broadcast' and (m:=re.search(VER,e['title'])) and m[1] not in recaps and 0<=(now.replace(tzinfo=None)-dt.datetime.fromisoformat(e['start'])).total_seconds()<=48*3600]
    if pending:
        for source in discord():
            if source not in entries or (not entries[source] and revisions.get(source)!=2):
                try:
                    entries[source]=scan(fetch(source),source,[r['title'] for r in rows.values() if r['type']=='pickup'])
                    revisions[source]=2
                    for card in entries[source]:card['anchor']=pending[-1]['start'][:10]
                    # Match known pickup data; don't invent a name from an unrelated embed.
                    for card in entries[source]:
                        if card['kind']!='pickup':continue
                        name=card_match(card,[r['title'] for r in rows.values() if r['type']=='pickup'])
                        ver=re.search(VER,pending[-1]['title'])[1]
                        period=phase_span(card['phase'],dt.date.fromisoformat(card['anchor']),versions.get(ver,{}))
                        if name and period:
                            merge(rows,row('pickup',name,*period,source,preview=True,image=card['image'],imageKind='preview',imageSource=source))
                except Exception as exc:print('::warning::ZZZ Discord image deferred',type(exc).__name__)
    # Apply validated cached temporary art to newly introduced GG/official rows.
    decorate(rows,entries)
    apply_lounge(rows,cache,fetch,versions)
    CACHE.parent.mkdir(exist_ok=True);tmp=CACHE.with_suffix('.tmp');tmp.write_text(json.dumps(cache,ensure_ascii=False,indent=2)+'\n');tmp.replace(CACHE)

def decorate(rows,entries):
    from collect_zzz import name_key
    source_rows=[c for cards in entries.values() for c in cards]
    def round_ok(c,e):
        if c.get('matchMode')!='exact-name':return True
        v=c.get('version')
        updates=sorted((r for r in rows.values() if r['type']=='update'),key=lambda r:r['start'])
        begin=next((r['start'][:10] for r in updates if v and re.match(re.escape(v)+r'\s*버전',r['title'])),None)
        end=next((r['start'][:10] for r in updates if begin and r['start'][:10]>begin),None)
        candidates=[r for r in rows.values() if r['type']=='pickup' and name_key(r['title'])==name_key(e['title'])
                    and 0<=(dt.date.fromisoformat(r['start'][:10])-dt.date.fromisoformat(c['anchor'])).days<=65
                    and (not begin or r['start'][:10]>=begin) and (not end or r['start'][:10]<end)]
        return len(candidates)==1 and candidates[0]['id']==e['id']
    for e in rows.values():
        if e['type'] not in ('pickup','event') or e.get('image'):continue
        names=[r['title'] for r in rows.values() if r['type']==e['type']]
        possible=[c for c in source_rows if c['kind']==e['type'] and c.get('anchor') and 0<=(dt.date.fromisoformat(e['start'][:10])-dt.date.fromisoformat(c['anchor'])).days<=65 and card_match(c,names)==e['title'] and round_ok(c,e)]
        # Multiple crops of a character/event: require a unique match.
        if len(possible)==1:
            c=possible[0];e.update(image=c['image'],imageKind='preview',imageSource=c['source'])
