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
HOSTS={'fastcdn.hoyoverse.com','pbs.twimg.com','cdn.discordapp.com','media.discordapp.net'}
def download(url):
    from urllib.parse import urlsplit
    if urlsplit(url).scheme!='https' or urlsplit(url).hostname not in HOSTS:raise ValueError('Unsupported image host')
    req=urllib.request.Request(url,headers={'User-Agent':'Gametracker public news reader'})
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

def art_bounds(im):
    import numpy as np
    a=np.array(im.convert('RGB'));h,w,_=a.shape
    l=a[:,int(w*.023):int(w*.035)].mean((1,2));r=a[:,int(w*.965):int(w*.977)].mean((1,2))
    panels=[(s,e) for s,e in runs((l<110)&(r<110)) if e-s>w*.36]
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

def scan(raw,source):
    from PIL import Image,ImageOps
    import numpy as np
    im=Image.open(io.BytesIO(raw)).convert('RGB');w,h=im.size
    if w<450 or h<w*2 or w*h>40_000_000:return []
    result=[];phase=''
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
            print('ZZZ preview panel',label,name,phase.replace('\n',' ')[:100] if pickup else '')
        except (ValueError,OSError,subprocess.SubprocessError) as exc:print('ZZZ OCR panel skipped',type(exc).__name__)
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
        text=m.get('content','')+' '+ ' '.join(str(e.get('description','')) for e in m.get('embeds',[]))
        if not re.search(r'https://(?:x\.com|twitter\.com)/ZZZ_KO/status/\d+',json.dumps(m),re.I):continue
        if not re.search(r'특별\s*방송|정보\s*일람|총정리',text):continue
        result.extend(e.get('url','') for e in m.get('attachments',[]))
        result.extend(e.get('image',{}).get('url','') for e in m.get('embeds',[]))
    return list(dict.fromkeys(u for u in result if u))[:4]

def process(rows,versions,previews,now,fetch=download):
    from collect_zzz import row,merge,VER,name_key
    cache=json.loads(CACHE.read_text()) if CACHE.exists() else {}
    entries=cache.setdefault('images',{})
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
            if source not in entries:
                try:entries[source]=scan(fetch(source),source)
                except Exception as exc:print('::warning::ZZZ preview image deferred',type(exc).__name__)
            for card in entries.get(source,[]):
                card.update(version=v,anchor=anchor.isoformat())
                known=[e['title'] for e in rows.values() if e['type']==card['kind']]
                candidates=known+new_names if card['kind']=='pickup' else known
                name=match(card['name'],candidates)
                if card['kind']=='pickup':
                    # Only a clean OCR name may introduce a rerun; a phase is
                    # mandatory. Otherwise preserve the crop and match GG later.
                    if not name and re.fullmatch(r'[가-힣]{2,5}',card['name']):name=card['name']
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
                if name:
                    for e in rows.values():
                        if e['type']==card['kind'] and name_key(e['title'])==name_key(name) and e['start'][:10]>=anchor.isoformat() and not e.get('image'):
                            e.update(image=card['image'],imageKind='preview',imageSource=source)
    # Official recap is primary. Discord images are only inspected following an
    # announced broadcast while its official recap is not yet available.
    recaps={re.search(VER,p[1])[1] for p in previews if re.search(VER,p[1])}
    pending=[e for e in rows.values() if e['type']=='broadcast' and (m:=re.search(VER,e['title'])) and m[1] not in recaps and 0<=(now.replace(tzinfo=None)-dt.datetime.fromisoformat(e['start'])).total_seconds()<=48*3600]
    if pending:
        for source in discord():
            if source not in entries:
                try:
                    entries[source]=scan(fetch(source),source)
                    for card in entries[source]:card['anchor']=pending[-1]['start'][:10]
                    # Match known pickup data; don't invent a name from an unrelated embed.
                    for card in entries[source]:
                        if card['kind']!='pickup':continue
                        name=match(card['name'],[r['title'] for r in rows.values() if r['type']=='pickup'])
                        ver=re.search(VER,pending[-1]['title'])[1]
                        period=phase_span(card['phase'],dt.date.fromisoformat(card['anchor']),versions.get(ver,{}))
                        if name and period:
                            merge(rows,row('pickup',name,*period,source,preview=True,image=card['image'],imageKind='preview',imageSource=source))
                except Exception as exc:print('::warning::ZZZ Discord image deferred',type(exc).__name__)
    # Apply validated cached temporary art to newly introduced GG/official rows.
    decorate(rows,entries)
    CACHE.parent.mkdir(exist_ok=True);tmp=CACHE.with_suffix('.tmp');tmp.write_text(json.dumps(cache,ensure_ascii=False,indent=2)+'\n');tmp.replace(CACHE)

def decorate(rows,entries):
    from collect_zzz import name_key
    source_rows=[c for cards in entries.values() for c in cards]
    for e in rows.values():
        if e['type'] not in ('pickup','event') or e.get('image'):continue
        names=[r['title'] for r in rows.values() if r['type']==e['type']]
        possible=[c for c in source_rows if c['kind']==e['type'] and c.get('anchor') and 0<=(dt.date.fromisoformat(e['start'][:10])-dt.date.fromisoformat(c['anchor'])).days<=65 and match(c['name'],names)==e['title']]
        # Multiple crops of a character/event: require a unique match.
        if len(possible)==1:
            c=possible[0];e.update(image=c['image'],imageKind='preview',imageSource=c['source'])
