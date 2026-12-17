"""Read-only Discord preview extraction test. No schedule or repository writes."""
import argparse, json, os, base64
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.parse import urlsplit
from urllib.error import HTTPError
from io import BytesIO
import cv2
import numpy as np
from PIL import Image

CHANNEL = '1583076109115986063'
OUT = Path('nte-discord-preview-results')
NAMES = ['니샤', '일로이', '앨리', '잔홍'] # Test fixture labels only; not automatic recognition.
LIMIT = 25 * 1024 * 1024

def fetch(url, headers=None):
    with urlopen(Request(url, headers={'User-Agent':'Gametracker/1.0', **(headers or {})}), timeout=40) as r:
        b = r.read(LIMIT+1)
    if len(b)>LIMIT: raise ValueError('download too large')
    return b

def detect_initial(im):
    # Normalize only the analysis copy. All crops use original pixels.
    w,h=im.size
    if not 3 < h/w < 8: raise ValueError('Not a tall preview infographic')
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
    # First contiguous group of four landscape frames. Reject ambiguous geometry.
    chains=[]
    for i in range(len(bounds)-4):
        chain=bounds[i:i+5]; gaps=np.diff(chain)
        if np.all((gaps>=aw*.43)&(gaps<=aw*.56)) and max(gaps)-min(gaps)<aw*.045:
            chains.append(chain)
    print('FRAME BOUNDARIES (analysis pixels):',bounds)
    if not chains: raise ValueError('Could not detect four consecutive frames; manual review required')
    chain=chains[0]
    if chain[0]>ah*.25 or chain[-1]>ah*.60: raise ValueError('First section not confidently located')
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

def detect(im):
    initial,bounds=detect_initial(im)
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

def run(im, source):
    print('ORIGINAL:',im.size,flush=True)
    boxes,bounds=detect(im)
    report={'source':source,'original_size':list(im.size),'analysis_boundaries':bounds,'method':'shared vertical frame + lower horizontal edge + NTE logo template verification; first group of four; labels by known test order','output_size':'native crop pixels (no resizing)','crops':[]}
    for i,(box,meta) in enumerate(boxes):
        crop=im.crop(box).convert('RGB'); name=f'{i+1:02d}.png'
        # Preserve original crop pixels; no upscaling or downscaling.
        crop.save(OUT/name)
        report['crops'].append({'file':name,'fixture_label':NAMES[i],'box':list(box),'source_crop_size':list(crop.size),'size':list(crop.size),**meta})
        print('CROP',NAMES[i],crop.size,'saved without resizing',meta,flush=True)
    (OUT/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')

def main():
    ap=argparse.ArgumentParser();ap.add_argument('--local',type=Path);args=ap.parse_args();OUT.mkdir(exist_ok=True)
    if args.local:
        with Image.open(args.local) as im:run(im,'local fixture')
        return
    token=os.environ.get('DISCORD_BOT_TOKEN','').strip()
    if not token:raise RuntimeError('DISCORD_BOT_TOKEN missing')
    try:
        messages=json.loads(fetch(f'https://discord.com/api/v10/channels/{CHANNEL}/messages?limit=30',{'Authorization':'Bot '+token,'User-Agent':'DiscordBot (https://github.com/klurang/Gametracker, 1.0)'}))
    except HTTPError as e:raise RuntimeError(f'Discord API HTTP {e.code}') from None
    for m in messages:
        for a in m.get('attachments',[]):
            u=a.get('url',''); p=urlsplit(u)
            if p.scheme!='https' or p.hostname not in ('cdn.discordapp.com','media.discordapp.net'):continue
            if not str(a.get('filename','')).lower().endswith(('.png','.jpg','.jpeg','.webp')):continue
            # Only the newest tall image; human uploads are allowed for this test.
            if a.get('width') and a.get('height') and not 3<a['height']/a['width']<8:continue
            try:b=fetch(u)
            except HTTPError as e:raise RuntimeError(f'Attachment HTTP {e.code}') from None
            with Image.open(BytesIO(b)) as im:
                if not 3<im.height/im.width<8:continue
                ext={'PNG':'.png','JPEG':'.jpg','WEBP':'.webp'}.get(im.format,'.img')
                (OUT/('original'+ext)).write_bytes(b)
                print('DISCORD ATTACHMENT:',a['id'],'bytes:',len(b),'forwarded:',bool(m.get('webhook_id')))
                run(im,{'message_id':m['id'],'attachment_id':a['id'],'declared_size':[a.get('width'),a.get('height')]});return
    raise RuntimeError('No tall image attachment in latest 30 messages')
if __name__=='__main__':main()
