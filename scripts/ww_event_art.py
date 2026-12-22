"""WW Lounge illustrated notes. Only decorate existing, dated patch events."""
import re, time, subprocess, os
from difflib import SequenceMatcher

INTRO=re.compile(r'^\s*버전\s*업데이트\s*소개\s*[|｜:：-]?\s*(\d+\.\d+)\s*버전')
TEMP='lounge-event-preview'

def frames(a):
    import cv2 as cv, numpy as np
    g=cv.cvtColor(a,cv.COLOR_BGR2GRAY)
    peaks=cv.morphologyEx(g,cv.MORPH_TOPHAT,np.ones((7,7),np.uint8))
    x,y,w,h,s=cv.connectedComponentsWithStats(((peaks>52)&(g>156)).astype('uint8'))[2][1:].T
    good=(x>62)&(x<632)&(w>=2)&(w<=6)&(h>=2)&(h<=6)&(s>=5)
    x=x[good]; y=y[good]+2
    def lines(slope,lo):
        v=np.rint(y+slope*(x-347)).astype(int)
        hist=np.convolve(np.bincount(v.clip(0),minlength=len(a)),np.ones(5),'same')
        for p in np.where(hist>=lo)[0]:
            if hist[p]!=max(hist[max(0,p-4):p+5]):continue
            xs=np.sort(x[abs(v-p)<=2])
            if sum((np.diff(xs)>=16)&(np.diff(xs)<=23))>=9:yield int(p)
    bottoms=list(lines(0,12))
    last=-100
    for p in lines(.030,14):
        if p-last<25:continue
        if any(306<=b-p<=358 for b in bottoms):
            last=p
            yield int(p)

def heading(a,p):
    import cv2 as cv,numpy as np
    roi=a[max(0,p-152):p-11,26:671]
    b,g,r=cv.split(roi)
    mask=((r.astype(int)-g>49)&(g<145)&(r>87)&(b<123)).astype('uint8')*255
    # Remove solid event-type badges before recognition.
    mask=cv.warpAffine(mask,cv.getRotationMatrix2D((320,len(roi)), -1.7,1),(645,len(roi)+15))
    for x,y,w,h,s in cv.connectedComponentsWithStats((mask>120).astype('uint8'))[2][1:]:
        if w>78 and h<49 and s>w*h*.52:mask[y:y+h,x:x+w]=0
    x,y,w,h=cv.boundingRect(mask)
    if w<75 or h<29:return ''
    im=cv.copyMakeBorder(255-mask[y:y+h,x:x+w],14,14,14,14,cv.BORDER_CONSTANT,value=255)
    return subprocess.run(['tesseract','stdin','stdout','-l','kor','--psm','6'],
        input=cv.imencode('.png',im)[1].tobytes(),stdout=subprocess.PIPE,stderr=subprocess.PIPE,
        env={**os.environ,'OMP_THREAD_LIMIT':'1'},timeout=5,check=True).stdout.decode().strip()

def key(title):
    return re.sub('[^가-힣a-z0-9]','',title.lower())

def match(label,names):
    value=key(label)
    scores=sorted(((SequenceMatcher(None,value,n).ratio(),n) for n in names if len(n)>=3),reverse=True)
    if not scores:return
    score,name=scores[0]
    if score<.86 or (len(name)<7 and name!=value):return
    if len(scores)>1 and score-scores[1][0]<.12:return
    return name

def scan(raw,deadline):
    import cv2 as cv,numpy as np
    from PIL import Image
    from io import BytesIO
    with Image.open(BytesIO(raw)) as im:
        w,h=im.size
        if w<550 or h<w*2.5 or w*h>40000000 or h/w>35:return []
    full=cv.imdecode(np.frombuffer(raw,np.uint8),cv.IMREAD_COLOR)
    if full is None:raise ValueError('invalid poster')
    a=cv.resize(full,(694,round(len(full)*694/full.shape[1])))
    out=[]
    for p in frames(a):
        if p<155 or p+330>=len(a):continue
        if time.monotonic()>deadline:raise TimeoutError('OCR budget')
        label=key(heading(a,p))
        if label:out.append([label,p])
    return out

def crop(raw,p):
    from PIL import Image
    from io import BytesIO
    with Image.open(BytesIO(raw)) as im:
        ratio=im.width/694
        unit=int(31*ratio)
        left=(im.width-16*unit)//2
        top=round((p+22)*ratio)
        if top<0 or top+9*unit>im.height:raise ValueError('crop bounds')
        return im.crop((left,top,left+16*unit,top+9*unit)).convert('RGB')

def fetch(url):
    from urllib.request import urlopen, Request
    from urllib.parse import urlsplit
    if not url.startswith('https://nng-phinf.pstatic.net/'):raise ValueError('image host')
    with urlopen(Request(url,headers={'Referer':'https://game.naver.com/'}),timeout=12) as r:
        if urlsplit(r.url).hostname!='nng-phinf.pstatic.net':raise ValueError('redirect')
        data=r.read(24000001)
        if len(data)>24000000:raise ValueError('image too large')
        return data

def decorate(rows,posts,cache,today,root,post_url,images,hashid,deadline):
    from collections import defaultdict
    import hashlib
    folder=root/'ww-banners'
    index=cache.setdefault('eventArtV1',{})
    groups=defaultdict(dict)
    for e in rows:
        if e.get('type')!='event' or e.get('attendance') or not e.get('patchVersion'):continue
        if (e.get('end') or '')[:10]<today:continue
        if e.get('image') and e.get('imageKind')!=TEMP:continue
        groups[e['patchVersion']][key(e['title'])]=e
    seen=set()
    for pid,record in sorted(posts.items(),key=lambda pair:int(pair[0]),reverse=True):
        m=INTRO.match(record['title'])
        if not m or m[1] not in groups or m[1] in seen:continue
        names=groups[m[1]]
        urls=list(dict.fromkeys(images.findall(record['body'])))
        if not urls:continue
        seen.add(m[1])
        hits=defaultdict(list)
        fresh={}
        for url in urls[:12]:
            ident=hashid(url)
            saved=index.get(ident)
            if not saved:
                if time.monotonic()>deadline:return
                try:
                    raw=fetch(url)
                    saved=dict(labels=scan(raw,deadline),digest=hashlib.sha256(raw).hexdigest())
                    index[ident]=saved
                    if any(match(label,names) for label,p in saved["labels"]):fresh[url]=raw
                    print('WW poster',pid,ident,'headings',len(saved['labels']))
                except Exception as ex:
                    print('WW poster skipped',pid,type(ex).__name__,str(ex)[:90])
                    continue
            for label,p in saved['labels']:
                name=match(label,names)
                if name:hits[name].append((url,p,saved['digest']))
        # Do not select a banner if two illustrations match the same title.
        pending=defaultdict(list)
        for name,choices in hits.items():
            if len(choices)!=1:continue
            url,p,digest=choices[0]
            e=names[name]
            path=folder/('event-preview-'+hashid(digest+':'+str(p))+'.webp')
            pending[url].append((p,digest,e,path))
        for url,tasks in pending.items():
            data=fresh.get(url)
            for p,digest,e,path in tasks:
                if not path.exists():
                    if time.monotonic()>deadline:return
                    if data is None:data=fetch(url)
                    if hashlib.sha256(data).hexdigest()!=digest:
                        index.pop(hashid(url),None)
                        break
                    folder.mkdir(parents=True,exist_ok=True)
                    tmp=path.with_suffix('.tmp')
                    crop(data,p).save(tmp,'WEBP',quality=92)
                    tmp.replace(path)
                    print('WW temporary banner',e['title'],pid)
                e.update(image='./data/ww-banners/'+path.name,imageKind=TEMP,imageSource=post_url+pid)
