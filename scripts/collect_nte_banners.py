"""NTE production collector: official Discord crossposts only; native crops, safe manifest merge."""
import json, os, re, hashlib, base64, subprocess, unicodedata, datetime, tempfile
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.parse import urlsplit
from urllib.error import HTTPError
from io import BytesIO
import cv2
import numpy as np
from PIL import Image
from pickup_banner_store import load_index, stored

CHANNEL = '1583076109115986063'
OUT = Path('banner-review')
LIMIT = 25 * 1024 * 1024

def fetch(url, headers=None):
    with urlopen(Request(url, headers={'User-Agent':'Gametracker/1.0', **(headers or {})}), timeout=40) as r:
        b = r.read(LIMIT+1)
    if len(b)>LIMIT: raise ValueError('download too large')
    return b

def detect_initial(im, count):
    # Normalize only the analysis copy. All crops use original pixels.
    w,h=im.size
    if not 1.5 < h/w: raise ValueError('Not a tall preview infographic')
    aw=1080; ah=round(h*aw/w)
    g=np.array(im.convert('L').resize((aw,ah),Image.Resampling.LANCZOS))
    edges=cv2.Canny(g,40,100)
    lines=cv2.morphologyEx(edges,cv2.MORPH_OPEN,np.ones((1,165),np.uint8))
    strength=(lines>0).sum(axis=1)
    rows=np.flatnonzero(strength>=aw*.59)
    groups=[]
    for y in rows:
        if not groups or y-groups[-1][-1]>20: groups.append([])
        groups[-1].append(int(y))
    bounds=[max(gr,key=lambda y:strength[y]) for gr in groups]
    # Find the first complete contiguous frame group independently of expected count.
    chains=[]
    current=[]
    for y in bounds:
        if current and not aw*.43<=y-current[-1]<=aw*.56:
            if len(current)>=2: chains.append(current)
            current=[]
        current.append(y)
    if len(current)>=2: chains.append(current)
    print('FRAME BOUNDARIES (analysis pixels):',bounds)
    if not chains: raise ValueError('No contiguous character frame group')
    chain=chains[0]
    gaps=np.diff(chain)
    if len(chain)!=count+1 or max(gaps)-min(gaps)>=aw*.045:
        raise ValueError(f'First frame group count/spacing mismatch: detected {len(chain)-1}, expected {count}')
    if chain[0]>aw*1.3: raise ValueError('First section not confidently located')
    boxes=[]
    for a,b in zip(chain,chain[1:]):
        # Trim decorative separator, preserve 16:9 without stretching.
        top=round((a+8)*h/ah); bottom=round((b-8)*h/ah)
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
        # Find the mark before choosing the bottom frame. A separator may have
        # several strong edges; only edges containing the whole mark qualify.
        estimate=b+8
        sy=max(0,estimate-95); ey=min(ah,estimate+25); sx=max(0,left-12); ex=min(aw,left+130)
        _,score,_,loc=cv2.minMaxLoc(cv2.matchTemplate(g[sy:ey,sx:ex],template,cv2.TM_CCOEFF_NORMED))
        lx,ly=sx+loc[0],sy+loc[1]
        if score<.65 or not left<=lx<=left+35: raise ValueError(f'NTE logo verification failed: {score:.3f}')
        candidates=range(max(0,estimate-22),min(ah,estimate+23))
        valid=[y+1 for y in candidates if row_strength[y]>.60*width and template.shape[0]<=y+1-ly<=55]
        if not valid: raise ValueError('No lower frame edge containing full logo')
        bottom=min(valid,key=lambda y:(abs(y-(ly+32)),abs(y-estimate)))
        top=bottom-height
        if top<0 or ly+template.shape[0]>bottom: raise ValueError('Logo would be clipped')
        box=(round(left*w/aw),round(top*h/ah),round(right*w/aw),round(bottom*h/ah))
        results.append((box,{'logo_score':round(float(score),4),'logo_xy_analysis':[lx,ly],'frame_analysis':[left,top,right,bottom]}))
    return results,bounds


def normalize(s):
    return re.sub(r'[^0-9a-z가-힣]', '', unicodedata.normalize('NFKC',str(s)).casefold())

def schedule_groups(events, as_of):
    # Test the next two pickup phases relative to the attachment date, not run date.
    upcoming=[e for e in events if e.get('type')=='pickup' and str(e.get('start',''))[:10]>as_of]
    dates=sorted({str(e['start'])[:10] for e in upcoming})[:2]
    if not dates: raise ValueError('No upcoming phases; wait for schedule data')
    rows=[e for e in upcoming if str(e['start'])[:10] in dates]
    groups=[]
    for date in dates:
        phase=[e for e in rows if str(e['start'])[:10]==date]
        if any(e.get('pickupKind') not in ('new','rerun','collab') or not e.get('title') for e in phase): raise ValueError('Unknown pickup kind/name')
        # Collaboration layout order is unknown: require OCR for every item in this phase.
        if any(e['pickupKind']=='collab' for e in phase):
            groups.append(phase)
            continue
        for kind in ('new','rerun'):
            g=[e for e in phase if e['pickupKind']==kind]
            if g: groups.append(g)
    keys=[(normalize(e['title']),str(e['start'])[:10]) for e in rows]
    if len(keys)!=len(set(keys)) or not rows: raise ValueError('Duplicate or empty pickup schedule')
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
        if pending and any(e['pickupKind']=='collab' for e in group): raise ValueError('Collaboration phase requires exact OCR matches; order is unverified')
        if len(pending)>1: raise ValueError('Multiple same-phase/kind candidates unresolved by OCR')
        if pending: resolved[pending[0]]=(remaining[0],'order_only' if len(group)==1 else 'elimination')
        for i in range(offset,offset+len(group)):
            e,method=resolved[i];start=str(e['start'])[:10]
            matches.append({'title':e['title'],'start':start,'end':str(e.get('end',''))[:10],'key':e['title'].casefold().strip()+'|'+start,'method':method,'pickupKind':e['pickupKind']})
        offset+=len(group)
    return matches


DATA=Path('data')
MAN=DATA/'nte-banner-index.json'
DIR=DATA/'nte-banners'
KST=datetime.timezone(datetime.timedelta(hours=9))
# Existing human-uploaded test is seeded from the verified artifact, never re-read.
# No retroactive ingestion of unrelated old announcements.
CUTOFF=datetime.date(2026,12,18)

def save_json(path, obj):
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_suffix('.tmp')
    tmp.write_text(json.dumps(obj,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    tmp.replace(path)

def official(m):
    # IS_CROSSPOST (bit 1), webhook in the dedicated followed-announcement channel.
    # Ordinary user messages and manually forwarded snapshots are excluded.
    return bool(m.get('webhook_id') and int(m.get('flags',0)) & 2 and m.get('type')==0 and str(m.get('channel_id'))==CHANNEL)

def source_day(m):
    return datetime.datetime.fromisoformat(m['timestamp'].replace('Z','+00:00')).astimezone(KST).date()

def merge_candidates(entries, mapping, crops, source):
    pending=[]
    official_index=load_index()
    for e,crop in zip(mapping,crops,strict=True):
        if stored(official_index,'nte',e['title']): continue
        k=e['key']; old=entries.get(k)
        if old and old.get('end') and old['end']!=e['end']:
            raise ValueError('Existing pickup end date conflicts with new candidate')
        if old: continue # Keep the first accepted banner, including seeded images.
        if not e['end'] or e['end']<=e['start']: raise ValueError('Missing/invalid pickup end date')
        buf=BytesIO();crop.convert('RGB').save(buf,format='WEBP',quality=90,method=6);b=buf.getvalue()
        name=hashlib.sha256(b).hexdigest()[:24]+'.webp'
        pending.append((k,name,b,{'kind':'preview','url':'./data/nte-banners/'+name,'width':crop.width,'height':crop.height,'source':source,'end':e['end']}))
    DIR.mkdir(parents=True,exist_ok=True)
    for k,name,b,v in pending:
        path=DIR/name
        if not path.exists(): path.write_bytes(b)
        entries[k]=v
    return len(pending)

def collect(messages, events, entries, today):
    reports=[]; added=0
    official_index=load_index()
    for m in sorted(messages,key=lambda m:int(m['id'])):
        if not official(m): continue
        day=source_day(m)
        if day<CUTOFF or not 0<=(today-day).days<=35: continue
        for a in m.get('attachments',[]):
            aid=str(a.get('id','')); mid=str(m['id']); source={'message_id':mid,'attachment_id':aid}
            if any(v.get('source')==source for v in entries.values()): continue
            url=a.get('url',''); u=urlsplit(url)
            if u.scheme!='https' or u.hostname not in ('cdn.discordapp.com','media.discordapp.net'): continue
            if not str(a.get('content_type','')).startswith('image/') and Path(a.get('filename','')).suffix.lower() not in ('.jpg','.jpeg','.png','.webp'):continue
            if a.get('size',0)>LIMIT: continue
            if a.get('height') and a.get('width') and a['height']/a['width']<=1.5: continue
            report={'source':source,'as_of':day.isoformat()}
            try:
                # Anchor to the next actual version update, not simply the next pickup.
                # A preview may arrive before the previous version's last phase starts.
                updates=sorted({str(e.get('start',''))[:10] for e in events if e.get('type')=='update' and re.search(r'\d+\.\d+\s*버전',str(e.get('title',''))) and str(e.get('start',''))[:10]>day.isoformat()})
                if not updates: raise ValueError('Next version update date missing; wait for schedule')
                version_start=updates[0]
                version_events=[e for e in events if str(e.get('start',''))[:10]>=version_start and (len(updates)<2 or str(e.get('start',''))[:10]<updates[1])]
                groups=schedule_groups(version_events,day.isoformat())
                rows=[e for g in groups for e in g]
                starts=sorted({datetime.date.fromisoformat(str(e['start'])[:10]) for e in rows})
                # Do not attach a stale preview to a distant version or a known seeded phase.
                if len(starts)!=2 or starts[0].isoformat()!=version_start or (starts[0]-day).days>21 or (starts[-1]-day).days>55: raise ValueError('Upcoming phase dates are incomplete or outside preview window')
                if all(stored(official_index,'nte',e['title']) for e in rows): continue
                keys=[e['title'].casefold().strip()+'|'+str(e['start'])[:10] for e in rows]
                if any(k in entries for k in keys): raise ValueError('Phase already has banners; refusing to mix different previews')
                with Image.open(BytesIO(fetch(url))) as im:
                    if im.height/im.width<=1.5: continue
                    boxes,bounds=detect(im,len(rows)); crops=[im.crop(box) for box,_ in boxes]
                    obs=[read_name(c) for c in crops]; report.update(original_size=list(im.size),ocr=obs,boxes=[list(box) for box,_ in boxes])
                    # Keep review crops only in Actions artifacts, never publish unassigned images.
                    review=OUT/(mid+'-'+aid);review.mkdir(parents=True,exist_ok=True)
                    for i,c in enumerate(crops):c.convert('RGB').save(review/f'{i+1:02d}.png')
                    mapping=match_order(groups,obs)
                    n=merge_candidates(entries,mapping,crops,source);added+=n
                    report.update(status='matched',added=n,mapping=mapping)
            except Exception as exc:
                report.update(status='review_required',reason=str(exc) if isinstance(exc,ValueError) else type(exc).__name__)
            reports.append(report);print(json.dumps(report,ensure_ascii=False))
    return added,reports

def main():
    token=os.getenv('DISCORD_BOT_TOKEN','').strip()
    if not token: raise RuntimeError('DISCORD_BOT_TOKEN missing')
    manifest=json.loads(MAN.read_text(encoding='utf-8'))
    if manifest.get('schema')!=1 or not isinstance(manifest.get('entries'),dict):raise ValueError('Invalid existing banner index')
    events=json.loads((DATA/'nte.json').read_text(encoding='utf-8'))['events']
    headers={'Authorization':'Bot '+token,'User-Agent':'DiscordBot (https://github.com/klurang/Gametracker, 1.0)'}
    messages=[]; before=''
    # Scan recent history, not only the latest message. Retain unresolved messages for retry.
    for _ in range(5):
        batch=json.loads(fetch(f'https://discord.com/api/v10/channels/{CHANNEL}/messages?limit=100'+before,headers))
        if not isinstance(batch,list):raise RuntimeError('Invalid Discord message response')
        messages.extend(batch)
        if len(batch)<100 or (datetime.datetime.now(KST).date()-source_day(batch[-1])).days>35:break
        before='&before='+str(batch[-1]['id'])
    print('Discord messages:',len(messages),'official crossposts:',sum(official(m) for m in messages))
    added,reports=collect(messages,events,manifest['entries'],datetime.datetime.now(KST).date())
    if added:save_json(MAN,manifest)
    save_json(OUT/'report.json',{'added':added,'reports':reports})
    print('NTE BANNERS ADDED:',added)

if __name__=='__main__':main()
