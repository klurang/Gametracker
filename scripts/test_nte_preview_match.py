"""Read-only Discord preview extraction test. No schedule or repository writes."""
import argparse, json, os, re, hashlib, base64, subprocess, unicodedata, datetime, tempfile
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.parse import urlsplit
from urllib.error import HTTPError
from io import BytesIO
import cv2
import numpy as np
from PIL import Image

CHANNEL = '1583076109115986063'
OUT = Path('nte-preview-match-results')
LIMIT = 25 * 1024 * 1024

def fetch(url, headers=None):
    with urlopen(Request(url, headers={'User-Agent':'Gametracker/1.0', **(headers or {})}), timeout=40) as r:
        b = r.read(LIMIT+1)
    if len(b)>LIMIT: raise ValueError('download too large')
    return b

def detect_initial(im, count):
    # Normalize only the analysis copy. All crops use original pixels.
    w,h=im.size
    if not 1.5 < h/w < 16: raise ValueError('Not a tall preview infographic')
    aw=425; ah=round(h*aw/w)
    g=np.array(im.convert('L').resize((aw,ah),Image.Resampling.LANCZOS))
    edges=cv2.Canny(g,40,100)
    lines=cv2.morphologyEx(edges,cv2.MORPH_OPEN,np.ones((1,65),np.uint8))
    strength=(lines>0).sum(axis=1)
    rows=np.flatnonzero(strength>=aw*.59)
    groups=[]
    for y in rows:
        if not groups or y-groups[-1][-1]>8: groups.append([])
        groups[-1].append(int(y))
    bounds=[max(gr,key=lambda y:strength[y]) for gr in groups]
    # Find the first complete contiguous frame group independently of expected count.
    chains=[]
    current=[]
    for y in bounds:
        if current and not aw*.43<=y-current[-1]<=aw*.56:
            if len(current)>=3: chains.append(current)
            current=[]
        current.append(y)
    if len(current)>=3: chains.append(current)
    print('FRAME BOUNDARIES (analysis pixels):',bounds)
    if not chains: raise ValueError('No contiguous character frame group')
    chain=chains[0]
    gaps=np.diff(chain)
    if len(chain)!=count+1 or max(gaps)-min(gaps)>=aw*.045:
        raise ValueError(f'First frame group count/spacing mismatch: detected {len(chain)-1}, expected {count}')
    if chain[0]>ah*.25 or chain[-1]>ah*.75: raise ValueError('First section not confidently located')
    boxes=[]
    for a,b in zip(chain,chain[1:]):
        # Trim decorative separator, preserve 16:9 without stretching.
        top=round((a+3)*h/ah); bottom=round((b-3)*h/ah)
        ch=bottom-top; cw=round(ch*16/9)
        if cw>w*.96 or cw<w*.72: raise ValueError('Unexpected frame width')
        x=(w-cw)//2; boxes.append((x,top,x+cw,bottom))
    return boxes,bounds

# Reference NTE mark from the verified Discord preview, normalized to width 1080.
LOGO_PNG = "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"

def detect(im, count):
    initial,bounds=detect_initial(im, count)
    w,h=im.size; aw=1080; ah=round(h*aw/w)
    g=np.array(im.convert('L').resize((aw,ah),Image.Resampling.LANCZOS))
    edges=cv2.Canny(g,40,100)
    vertical=cv2.morphologyEx(edges,cv2.MORPH_OPEN,np.ones((100,1),np.uint8))
    horizontal=cv2.morphologyEx(edges,cv2.MORPH_OPEN,np.ones((1,150),np.uint8))
    template=cv2.imdecode(np.frombuffer(base64.b64decode(LOGO_PNG),np.uint8),cv2.IMREAD_GRAYSCALE)
    frames=[]
    for x1,y1,x2,y2 in initial:
        a=round(y1*ah/h); b=round(y2*ah/h)
        strength=(vertical[a:b]>0).sum(0)
        left=int(np.argmax(strength[25:160])+25); right=int(np.argmax(strength[920:1055])+920)
        if min(strength[left],strength[right])<.48*(b-a): raise ValueError('Weak side frame: review required')
        frames.append((left,right,a,b))
    left=round(float(np.median([f[0] for f in frames]))); right=round(float(np.median([f[1] for f in frames])))+1
    if any(abs(l-left)>12 or abs(r+1-right)>12 for l,r,_,_ in frames): raise ValueError('Inconsistent side frames')
    width=right-left; height=round(width*9/16)
    row_strength=(horizontal[:,left:right]>0).sum(1)
    results=[]
    for l,r,a,b in frames:
        # First detector trims 3 analysis pixels; recover the original lower edge neighborhood.
        estimate=b+round(3*1080/425)
        candidates=np.arange(max(0,estimate-12),min(ah,estimate+5))
        valid=[int(y) for y in candidates if row_strength[y]>.60*width]
        if not valid: raise ValueError('Lower frame edge missing')
        bottom=min(valid,key=lambda y:abs(y-estimate))+1
        sy=max(0,bottom-85); ey=min(ah,bottom+5); sx=max(0,left-12); ex=min(aw,left+130)
        _,score,_,loc=cv2.minMaxLoc(cv2.matchTemplate(g[sy:ey,sx:ex],template,cv2.TM_CCOEFF_NORMED))
        lx,ly=sx+loc[0],sy+loc[1]
        if score<.65 or not (left<=lx<=left+35 and 20<=bottom-ly<=55): raise ValueError(f'NTE logo verification failed: {score:.3f}')
        top=bottom-height
        if top<0 or ly+template.shape[0]>bottom: raise ValueError('Logo would be clipped')
        box=(round(left*w/aw),round(top*h/ah),round(right*w/aw),round(bottom*h/ah))
        results.append((box,{'logo_score':round(float(score),4),'logo_xy_analysis':[lx,ly],'frame_analysis':[left,top,right,bottom]}))
    return results,bounds

MESSAGE = '1583168963435700254'  # Existing human-uploaded message, test only.
ATTACHMENT = '1583168963083509830'

def normalize(s):
    return re.sub(r'[^0-9a-z가-힣]', '', unicodedata.normalize('NFKC',str(s)).casefold())

def schedule_groups(events, as_of):
    # Test the next two pickup phases relative to the attachment date, not run date.
    upcoming=[e for e in events if e.get('type')=='pickup' and str(e.get('start',''))[:10]>as_of]
    dates=sorted({str(e['start'])[:10] for e in upcoming})[:2]
    if len(dates)!=2: raise ValueError('Expected two upcoming phases; wait for schedule data')
    rows=[e for e in upcoming if str(e['start'])[:10] in dates]
    groups=[]
    for date in dates:
        phase=[e for e in rows if str(e['start'])[:10]==date]
        if any(e.get('pickupKind') not in ('new','rerun') or not e.get('title') for e in phase): raise ValueError('Unknown pickup kind/name')
        for kind in ('new','rerun'):
            g=[e for e in phase if e['pickupKind']==kind]
            if g: groups.append(g)
    keys=[(normalize(e['title']),str(e['start'])[:10]) for e in rows]
    if len(keys)!=len(set(keys)) or not 2<=len(rows)<=12: raise ValueError('Duplicate or unsupported pickup count')
    return groups

def read_name(crop):
    # OCR only the name strip, never modify the saved image.
    w,h=crop.size
    roi=crop.crop((round(w*.105),round(h*.805),round(w*.37),round(h*.875)))
    gray=np.array(roi.convert('L').resize((roi.width*3,roi.height*3),Image.Resampling.LANCZOS))
    _,bw=cv2.threshold(gray,0,255,cv2.THRESH_BINARY+cv2.THRESH_OTSU)
    with tempfile.TemporaryDirectory() as d:
        p=Path(d)/'name.png'; Image.fromarray(255-bw).save(p)
        try:
            proc=subprocess.run(['tesseract',str(p),'stdout','-l','kor+eng','--psm','7','tsv'],capture_output=True,text=True,timeout=15,check=True)
            words=[]; conf=[]
            for line in proc.stdout.splitlines()[1:]:
                cols=line.split('\t',11)
                if len(cols)==12 and cols[11].strip() and float(cols[10])>=0:
                    words.append(cols[11]);conf.append(float(cols[10]))
            return {'text':' '.join(words),'confidence':min(conf) if conf else 0}
        except (OSError,subprocess.SubprocessError,ValueError) as exc:
            return {'text':'','confidence':0,'error':type(exc).__name__}

def match_order(groups, observations):
    rows=[e for g in groups for e in g]
    if len(rows)!=len(observations): raise ValueError('Image count mismatch')
    names={normalize(e['title']) for e in rows}
    matches=[]; offset=0
    for group in groups:
        used=set(); pending=[]; resolved={}
        for i in range(offset,offset+len(group)):
            obs=observations[i]; t=normalize(obs['text'])
            # Exact name, or name followed by Latin subtitle; do not use fuzzy guesses.
            hits={n for n in names if n and (t==n or re.fullmatch(re.escape(n)+r'[a-z]+',t))}
            hit=next(iter(hits)) if len(hits)==1 and obs['confidence']>=55 else None
            candidates=[e for e in group if normalize(e['title'])==hit]
            if hit and (len(candidates)!=1 or hit in used): raise ValueError(f'OCR/order conflict at image {i+1}')
            if hit:
                used.add(hit);resolved[i]=(candidates[0],'order+ocr')
            else: pending.append(i)
        remaining=[e for e in group if normalize(e['title']) not in used]
        if len(pending)>1: raise ValueError('Multiple same-phase/kind candidates unresolved by OCR')
        if pending: resolved[pending[0]]=(remaining[0],'order_only' if len(group)==1 else 'elimination')
        for i in range(offset,offset+len(group)):
            e,method=resolved[i];start=str(e['start'])[:10]
            matches.append({'title':e['title'],'start':start,'end':str(e.get('end',''))[:10],'key':e['title'].casefold().strip()+'|'+start,'method':method,'pickupKind':e['pickupKind']})
        offset+=len(group)
    return matches

def run(im, text, events, source, as_of):
    groups=schedule_groups(events,as_of)
    boxes,bounds=detect(im,sum(map(len,groups)))
    observations=[read_name(im.crop(box)) for box,_ in boxes]
    report={'source':source,'original_size':list(im.size),'boundaries':bounds,'method':'native crop + frame/logo + schedule phase/kind order + optional name OCR','as_of':as_of,'ocr':observations,'crops':[]}
    try: mapping=match_order(groups,observations); report['status']='matched'
    except ValueError as exc: mapping=None; report.update(status='review_required',reason=str(exc))
    entries={}
    for i,(box,meta) in enumerate(boxes):
        crop=im.crop(box).convert('RGB'); path=OUT/f'{i+1:02d}.png';crop.save(path)
        row={'file':path.name,'size':list(crop.size),'match':mapping[i] if mapping else None,'box':list(box),**meta};report['crops'].append(row)
        if mapping:
            e=mapping[i]; name=hashlib.sha256(path.read_bytes()).hexdigest()[:24]+'.png'; dest=OUT/'nte-banners'/name;dest.parent.mkdir(exist_ok=True);dest.write_bytes(path.read_bytes());entries[e['key']]={'kind':'preview','url':'./data/nte-banners/'+name,'width':crop.width,'height':crop.height,'source':source,'end':e['end']}
    (OUT/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    (OUT/'nte-banner-index.json').write_text(json.dumps({'schema':1,'entries':entries},ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=False,indent=2))
    return bool(mapping)

def main():
    ap=argparse.ArgumentParser();ap.add_argument('--local',type=Path);ap.add_argument('--as-of',default='2026-12-17');ap.add_argument('--schedule',type=Path,default=Path('data/nte.json'));args=ap.parse_args();OUT.mkdir(exist_ok=True)
    events=json.loads(args.schedule.read_text(encoding='utf-8'))['events']
    if args.local:
        with Image.open(args.local) as im: ok=run(im,'',events,'local fixture',args.as_of)
    else:
        token=os.environ.get('DISCORD_BOT_TOKEN','').strip()
        if not token: raise RuntimeError('DISCORD_BOT_TOKEN missing')
        headers={'Authorization':'Bot '+token,'User-Agent':'DiscordBot (https://github.com/klurang/Gametracker, 1.0)'}
        m=json.loads(fetch(f'https://discord.com/api/v10/channels/{CHANNEL}/messages/{MESSAGE}',headers))
        a=next((a for a in m.get('attachments',[]) if str(a.get('id'))==ATTACHMENT),None)
        if not a: raise RuntimeError('Original test attachment missing')
        u=a['url'];p=urlsplit(u)
        if p.scheme!='https' or p.hostname not in ('cdn.discordapp.com','media.discordapp.net'):raise ValueError('Unexpected attachment URL')
        b=fetch(u);(OUT/'original.img').write_bytes(b)
        with Image.open(BytesIO(b)) as im:ok=run(im,m.get('content',''),events,{'message_id':MESSAGE,'attachment_id':ATTACHMENT},datetime.datetime.fromisoformat(m['timestamp']).astimezone(datetime.timezone(datetime.timedelta(hours=9))).date().isoformat())
    if not ok:raise SystemExit('REVIEW REQUIRED: see report.json; no banner mapping published')
if __name__=='__main__':
    try: main()
    except ValueError as exc:
        OUT.mkdir(exist_ok=True); (OUT/'error.json').write_text(json.dumps({'status':'review_required','reason':str(exc)},ensure_ascii=False),encoding='utf-8'); raise
