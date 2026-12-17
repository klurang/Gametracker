"""Read-only Discord preview extraction test. No schedule or repository writes."""
import argparse, json, os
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

def detect(im):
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

def run(im, source):
    print('ORIGINAL:',im.size,flush=True)
    boxes,bounds=detect(im)
    report={'source':source,'original_size':list(im.size),'analysis_boundaries':bounds,'method':'horizontal frame detection; first group of four; labels by known test order','crops':[]}
    for i,box in enumerate(boxes):
        crop=im.crop(box).convert('RGB'); name=f'{i+1:02d}.png';crop.save(OUT/name)
        report['crops'].append({'file':name,'fixture_label':NAMES[i],'box':list(box),'size':list(crop.size)})
        print('CROP',NAMES[i],crop.size,box,flush=True)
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
