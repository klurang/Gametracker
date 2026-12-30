"""NTE date-free official pickup art. Conservative matching; no paid API by default."""
import argparse
import datetime as dt
import io
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import urlencode, urlsplit, urlunsplit, parse_qsl
from urllib.request import Request, build_opener
from PIL import Image
from pickup_banner_store import (
    DATA, INDEX, RestrictedRedirect, load_index, read_json, save_json,
    stored, register, download, normalize, art_rows,
)

HANDLE = 'NTE_KO'
CHANNEL = '1583076109115986063'
TWITTER_CHANNEL = '1584078085106696333'
TWITTER_ORIGINAL_CHANNEL = '1245984323128131614'
KST = dt.timezone(dt.timedelta(hours=9))
POST_LINK = re.compile(r'https://(?:www\.)?(?:x\.com|twitter\.com)/NTE_KO/status/(\d{10,25})(?![\d\w/])', re.I)
PID = re.compile(r'\d{10,25}')
HEAD = re.compile(r'^\s*(?:「[^」]+」|『[^』]+』)\s*(?:복각\s*)?한정\s*보드\s*(?:복각\s*)?오픈\s*(?:예정|안내|공지|!)?', re.I)
RERUN = re.compile(r'^\s*(?:한정\s*)?S\s*급\s*캐릭터\s*[「『][^」』]+[」』][ \t]*(?:기간\s*한정\s*)?복각(?:[ \t]*(?:예정|안내|공지|오픈)|[ \t]*(?:[!！.]|$))',re.I)
def announcement(body):
    return bool(HEAD.match(body) or (RERUN.match(body.strip().split("\n",1)[0].strip()) and re.search(r'한정\s*보드',body)))
NAME = re.compile(r'(?:한정\s*)?S\s*급\s*캐릭터\s*[「『]([^」』]+)[」』]', re.I)
DATE = re.compile(r'(20\d{2})\s*[/.-]\s*(\d{1,2})\s*[/.-]\s*(\d{1,2})|(?:(20\d{2})\s*년\s*)?(\d{1,2})\s*월\s*(\d{1,2})\s*일')
IMAGE_DATE = re.compile(r'20\d{2}\s*[/.-]\s*\d{1,2}\s*[/.-]\s*\d{1,2}|(?:\d{1,2}\s*월\s*\d{1,2}\s*일)|\d{1,2}\s*[/.-]\s*\d{1,2}\s*(?:~|～|–|—|부터)|\d{1,2}:\d{2}\s*\(?KST', re.I)

from concurrent.futures import ThreadPoolExecutor
from PIL import ImageOps
from urllib.parse import quote_plus
from html.parser import HTMLParser

class SearchLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids=set()
    def handle_starttag(self,tag,attrs):
        if tag=='a':
            link=dict(attrs).get('href') or ''
            m=POST_LINK.match(link)
            if m:self.ids.add(m[1])

def public_bytes(url,limit=5_000_000):
    # Public requests only. Never forward credentials or follow a redirect.
    parsed=urlsplit(url)
    if parsed.scheme!='https' or parsed.netloc not in ('search.yahoo.co.jp','api.fxtwitter.com','pbs.twimg.com'):
        raise ValueError('Unexpected public host')
    r=subprocess.run(['curl','-q','-fsS','--retry','1','--retry-delay','2','--retry-max-time','8','--proto','=https','--connect-timeout','10','--max-time','20',
                      '--max-filesize',str(limit),'--',url],capture_output=True,timeout=32)
    if r.returncode or not 0<len(r.stdout)<=limit:
        raise OSError('public request failed '+str(r.returncode)+' '+r.stderr.decode(errors='replace')[:110])
    return r.stdout

def search_posts(row):
    name=row['title'].replace('"','').strip()
    phrase='복각' if row.get('pickupKind')=='rerun' else '한정 보드'
    query=f'site:x.com/{HANDLE}/status "{name}" "{phrase}"'
    data=public_bytes('https://search.yahoo.co.jp/search?p='+quote_plus(query))
    links=SearchLinks()
    links.feed(data.decode('utf-8',errors='replace'))
    # Filter older runs of the same character before querying individual posts.
    start=dt.date.fromisoformat(row['start'][:10])-dt.timedelta(days=7)
    end=dt.date.fromisoformat(row['end'][:10])
    def posted(pid):
        return dt.datetime.fromtimestamp(((int(pid)>>22)+1288834974657)/1000,KST).date()
    return {pid for pid in links.ids if start<=posted(pid)<=end}

def ocr_label(im,box,threshold):
    # Normalize the slanted lettering in the Korean board template.
    patch=im.crop(box).convert('L').point(lambda x:0 if x>threshold else 255)
    patch=patch.transform(patch.size,Image.Transform.AFFINE,(1,-.25,patch.height/8,0,1,0),fillcolor=255)
    buf=io.BytesIO()
    ImageOps.expand(patch,12,255).save(buf,'PNG')
    r=subprocess.run(['tesseract','stdin','stdout','--psm','7','-l','kor'],input=buf.getvalue(),
                     capture_output=True,check=True,timeout=10)
    return re.sub(r'\s+','',normalize(r.stdout.decode()))

def board_labels(im):
    # Locate the gold S next to the board caption, independent of its vertical position.
    import numpy as np
    r,g,b=np.asarray(im.crop((0,200,650,960))).transpose(2,0,1)
    gold=(r>225)&(g>175)&(b<115)
    def runs(mask):
        edges=np.flatnonzero(np.diff(np.r_[False,mask,False]))
        return zip(edges[::2],edges[1::2])
    for y,end in runs(gold.sum(axis=1)>=4):
        if not 24<=end-y<=48:continue
        for x,right in runs(gold[y:end].sum(axis=0)>=3):
            if not 28<=right-x<=53:continue
            top=int(y)+200
            left=int(x)
            yield (left+41,top-8,left+221,top+48)
            yield (left+40,top-8,left+210,top+44)

def board_image(data,title):
    with Image.open(io.BytesIO(data)) as original:
        if original.width<900 or original.height<480 or abs(original.width/original.height-16/9)>.06 or getattr(original,'is_animated',False):
            return False
        im=original.convert('RGB').resize((1920,1080))
    from itertools import islice
    labels=[(240,445,410,497),*islice(board_labels(im),6),(145,692,325,748)]
    if not any(ocr_label(im,box,130)=='한정보드' for box in dict.fromkeys(labels)):
        return False
    name=re.sub(r'\s+','',normalize(title))
    # Require a full name even if an alternative contrast or crop is needed.
    regions=[((1485,874,1780,973),245),((1390,874,1810,973),245),
             ((1280,870,1830,977),245)]
    regions.append(((max(970,1810-90*len(name)),850,1840,951),245))
    left=max(970,1812-88*len(name))
    for right,level in ((1818,234),(1810,242),(1830,234),(1838,234)):
        regions.append(((left,806,right,900),level))
    return bool(name) and any(ocr_label(im,box,level)==name for box,level in regions)

def select_art(urls,title,fetch=None,*,require_board=False):
    fetch=fetch or (lambda url:public_bytes(url,25*1024*1024))
    candidates=[]
    with ThreadPoolExecutor(max_workers=3) as pool:
        images=list(pool.map(fetch,urls))
    for pos,data in enumerate(images,1):
        if (require_board or len(urls)>1) and not board_image(data,title):continue
        if dates_on_art(data):continue
        candidates.append((pos,data))
    if len(candidates)!=1:raise ValueError('No unique verified date-free board banner')
    print('NTE X verified art:',title,'photo',candidates[0][0],'of',len(urls),flush=True)
    return candidates[0][1]


def get_json(host, route, headers=None):
    if host=='api.fxtwitter.com' and not headers:
        return json.loads(public_bytes('https://'+host+route))
    req=Request('https://'+host+route, headers={'User-Agent':'Gametracker/1.0','Accept':'application/json',**(headers or {})})
    with build_opener(RestrictedRedirect({host})).open(req,timeout=10) as r:
        raw=r.read(5_000_001)
    if len(raw)>5_000_000:raise ValueError('Response too large')
    return json.loads(raw)

def post_day(post):
    ts=post.get('created_timestamp')
    if isinstance(ts,(int,float)):
        return dt.datetime.fromtimestamp(ts,KST).date()
    return dt.datetime.strptime(post['created_at'],'%a %b %d %H:%M:%S %z %Y').astimezone(KST).date()

def eligible(events,index,today):
    rows=[]
    for e in events:
        if e.get('game')!='nte' or e.get('type')!='pickup' or not e.get('title'):continue
        try:a=dt.date.fromisoformat(e['start'][:10]);b=dt.date.fromisoformat(e['end'][:10])
        except (KeyError,TypeError,ValueError):continue
        if a-dt.timedelta(days=7)<=today<=b and not stored(index,'nte',e['title']):rows.append(e)
    return rows

def photo_url(item):
    u=urlsplit(item.get('url',''))
    if u.scheme!='https' or u.netloc!='pbs.twimg.com' or not re.fullmatch(r'/media/[\w.-]+',u.path):return None
    q=dict(parse_qsl(u.query));q['name']='orig'
    return urlunsplit((u.scheme,u.netloc,u.path,urlencode(q),''))

def dates(s,base):
    out=[]
    for m in DATE.finditer(s):
        y,mo,d=m.groups()[:3] if m[1] else m.groups()[3:]
        year=int(y or (out[-1].year if out else base.year))
        day=dt.date(year,int(mo),int(d))
        if y is None and out and day<out[-1]:day=day.replace(year=year+1)
        out.append(day)
    return out

def match(post,rows):
    author=post.get('author') or {}
    if str(author.get('screen_name') or author.get('username') or '').lower()!=HANDLE.lower():return None
    if post.get('reposted_by') or post.get('replying_to') or post.get('replying_to_status'):return None
    pid=str(post.get('id',''));body=post.get('text') or ''
    if not PID.fullmatch(pid) or not isinstance(body,str) or not announcement(body):return None
    if re.search(r'프리뷰|특별\s*방송|무기|아크',body.splitlines()[0]):return None
    # Character names must appear as explicit S-rank characters, not just a hashtag or A-rank mention.
    names={normalize(m[1]) for m in NAME.finditer(body)}
    if len(names)!=1:return None
    period=re.search(r'(?:보드\s*)?오픈\s*기간\s*[:：]?\s*([^\n]+)',body)
    if not period:return None
    day=post_day(post);values=dates(period[1],day)
    if len(values)!=2 or values[0]>=values[1]:return None
    matches=[e for e in art_rows(rows,next(iter(names))) if e['start'][:10]==values[0].isoformat() and e['end'][:10]==values[1].isoformat()]
    if len(matches)!=1 or not values[0]-dt.timedelta(days=7)<=day<=values[1]:return None
    media=post.get('media') or {}
    photos=media.get('photos') or []
    if not 1<=len(photos)<=4 or media.get('videos') or media.get('gifs'):return None
    urls=[photo_url(item) for item in photos]
    if not all(urls) or len(set(urls))!=len(urls):return None
    return matches[0],f'https://x.com/{HANDLE}/status/{pid}',urls

def fx_detail(pid):
    if not PID.fullmatch(pid):raise ValueError('Bad post ID')
    doc=get_json('api.fxtwitter.com',f'/{HANDLE}/status/{pid}')
    post=doc.get('tweet') or doc.get('status')
    if doc.get('code')!=200 or not isinstance(post,dict) or str(post.get('id'))!=pid:raise ValueError('Invalid X detail')
    return post

def dates_on_art(data):
    # OCR dates only; failure to read OCR means review, not automatic approval.
    with Image.open(io.BytesIO(data)) as im:
        w,h=im.size
        if w<900 or h<480 or abs(w/h-16/9)>.06 or getattr(im,'is_animated',False):raise ValueError('Not the standard 16:9 banner')
        im=im.convert('RGB')
        im.thumbnail((1920,1080))
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'art.png';im.save(p)
            result=subprocess.run(['tesseract',str(p),'stdout','-l','kor+eng','--psm','11'],capture_output=True,text=True,timeout=20,check=True)
    if not result.stdout.strip() or 'Failed loading language' in result.stderr:
        raise ValueError('OCR could not verify image text')
    return bool(IMAGE_DATE.search(result.stdout))

DISCORD_LINK = re.compile(r'https://(?:www\.)?(?:x\.com|twitter\.com)/(?:NTE_KO|i(?:/web)?)/status/(\d{10,25})(?!\w)', re.I)
STATE=DATA/'nte-x-discovery.json'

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

def discord_payload(m,channel):
    if (m.get('message_reference') or {}).get('type')==1:
        return forward_snapshot(m,channel,TWITTER_ORIGINAL_CHANNEL) if channel==TWITTER_CHANNEL else None
    if m.get('webhook_id') and int(m.get('flags') or 0)&2 and m.get('type')==0 and str(m.get('channel_id'))==channel:
        return m
    return None

def discord_ids(m,channel):
    m=discord_payload(m,channel)
    if m is None:return set()
    texts=[m.get('content')]
    for embed in m.get('embeds') or []:
        texts.extend([embed.get('url'),embed.get('description'),embed.get('title')])
        texts.extend(f.get('value') for f in embed.get('fields') or [])
    return set(DISCORD_LINK.findall(' '.join(str(t or '') for t in texts)))

def diagnostic_run():
    return os.getenv('GITHUB_EVENT_NAME')=='workflow_dispatch'

def preview_text(value):
    text=' '.join(str(value or '').split())
    return re.sub(r'https?://\S+', '[link]', text, flags=re.I)[:100].replace('::','∶∶').replace('##[','# [')

def embed_report(message):
    reports=[]; originals=[]
    for item in (message.get('embeds') or [])[:10]:
        desc=item.get('description') or ''
        title=item.get('title') or ''
        body=title+' '+desc
        report={'type':preview_text(item.get('type')), 'title':preview_text(title),
                'description_chars':len(desc),'preview':preview_text(desc),
                'keywords':[w for w in ('한정 보드','복각','오픈 기간','캐릭터 PV') if w in body]}
        for key in ('image','thumbnail','video'):
            media=item.get(key) or {}
            url=media.get('url') or ''
            host=urlsplit(url).hostname or ''
            if url or media.get('proxy_url'):
                report[key]={'url':bool(url),'proxy':bool(media.get('proxy_url')),
                    'host':host if host in ('pbs.twimg.com','video.twimg.com','media.discordapp.net','cdn.discordapp.com') else 'other',
                    'size':f"{int(media.get('width') or 0)}x{int(media.get('height') or 0)}"}
            if key!='video' and not item.get('video') and host=='pbs.twimg.com':
                parts=urlsplit(url)
                fmt=dict(parse_qsl(parts.query)).get('format','')
                query={'name':'orig'}
                if fmt in ('jpg','jpeg','png','webp'):query['format']=fmt
                if parts.scheme=='https' and parts.netloc==host and re.fullmatch(r'/media/[\w-]+(?:\.(?:jpg|jpeg|png|webp))?',parts.path):
                    originals.append(urlunsplit(('https',host,parts.path,urlencode(query),'')))
        reports.append(report)
    return reports,originals

def embed_post(message):
    """Use only a single official crosspost from the dedicated Twitter channel."""
    ids=discord_ids(message,TWITTER_CHANNEL)
    if len(ids)!=1:return None
    pid=next(iter(ids))
    message=discord_payload(message,TWITTER_CHANNEL)
    link=re.compile(r'https://(?:www\.)?(?:twitter\.com|x\.com)/NTE_KO/status/'+pid+r'/?(?:[?#]\S*)?',re.I)
    if not link.fullmatch((message.get('content') or '').strip()):return None
    embeds=message.get('embeds') or []
    if len(embeds)!=1:return None
    item=embeds[0]
    if item.get('video') or item.get('type') not in ('rich','article','link',None):return None
    if item.get('url') and not link.fullmatch(item['url']):return None
    # Never use the account avatar, proxy, or a video thumbnail.
    _,urls=embed_report({'embeds':[{'image':item.get('image') or {}}]})
    if len(urls)!=1:return None
    body=(item.get('description') or '').strip()
    if not announcement(body):return None
    return {'id':pid,'author':{'screen_name':HANDLE},'text':body,
            'created_timestamp':((int(pid)>>22)+1288834974657)/1000,
            'media':{'photos':[{'url':urls[0]}]}}

def diagnose_discord(samples):
    # Metadata only. Download original media only for actual registration.
    print('NTE EMBED samples:',len(samples),flush=True)
    for m,ids in samples:
        try:
            reports,urls=embed_report(m)
            info={'ids':sorted(ids),'embeds':len(reports),'attachments':len(m.get('attachments') or []),
                  'details':reports,'photo_candidates':len(set(urls))}
            print('NTE EMBED',json.dumps(info,ensure_ascii=False),flush=True)
        except Exception as exc:
            print('NTE EMBED diagnostic skipped',sorted(ids),type(exc).__name__,flush=True)

def collect_links_from_discord(token,channel,backup=None):
    if not token:raise ValueError('DISCORD_BOT_TOKEN missing')
    ids=set();before='';count=0;crossposts=0; samples=[]
    diagnose=channel==TWITTER_CHANNEL and diagnostic_run()
    for _ in range(2):
        batch=get_json('discord.com',f'/api/v10/channels/{channel}/messages?limit=100{before}',{'Authorization':'Bot '+token})
        if not isinstance(batch,list):raise ValueError('Bad Discord response')
        count+=len(batch)
        for m in batch:
            if int(m.get('flags') or 0)&2:crossposts+=1
            links=discord_ids(m,channel)
            ids.update(links)
            if backup is not None and links and channel==TWITTER_CHANNEL:
                try:
                    candidate=embed_post(m)
                    if candidate:backup.setdefault(candidate['id'],candidate)
                except (ValueError,TypeError,AttributeError) as exc:
                    print('NTE EMBED ignored:',type(exc).__name__,flush=True)
            if diagnose and links and len(samples)<5:samples.append((discord_payload(m,channel),links))
        if len(batch)<100:break
        before='&before='+str(batch[-1]['id'])
    print(f'NTE X Discord {channel}: messages={count} crossposts={crossposts} links={len(ids)}',flush=True)
    if diagnose:diagnose_discord(samples)
    return ids

def in_window(pid,rows):
    try:day=dt.datetime.fromtimestamp(((int(pid)>>22)+1288834974657)/1000,KST).date()
    except (OverflowError,OSError,ValueError):return False
    return any(dt.date.fromisoformat(e['start'][:10])-dt.timedelta(days=7)<=day<=dt.date.fromisoformat(e['end'][:10]) for e in rows)

def scope(rows):
    return sorted([e['title'],e['start'][:10],e['end'][:10]] for e in rows)

def read_queue(rows):
    if STATE.exists():
        try:
            d=read_json(STATE)
            if d.get('schema')==1:
                # Recheck old negatives once even when Discord no longer lists them.
                old=[i for i in d['pending']+d['checked'] if PID.fullmatch(i) and in_window(i,rows)]
                print('NTE X migrating previous reviews:',len(old))
                return list(dict.fromkeys(old)),set(),{}
            if d.get('schema')==2:
                return ([i for i in d['pending'] if PID.fullmatch(i) and in_window(i,rows)],
                        set(d['checked']) if d['scope']==scope(rows) else set(),
                        d.get('attempts',{}) if d['scope']==scope(rows) else {})
        except (ValueError,KeyError,TypeError,AttributeError):
            print('::warning::NTE X queue invalid; rediscovering')
    return [],set(),{}

def write_queue(rows,pending,checked,attempts=None):
    if rows or STATE.exists():
        save_json(STATE,dict(schema=2,attempts=attempts or {},scope=scope(rows),pending=pending if rows else [],
                            checked=sorted(checked,key=int,reverse=True)[:500] if rows else []))

def collect_paid_search(token):
    # Opt-in only. Official X API charges for returned resources.
    query='from:NTE_KO "한정 보드" has:images -is:retweet -is:reply'
    doc=get_json('api.x.com','/2/tweets/search/recent?'+urlencode({'query':query,'max_results':10}),{'Authorization':'Bearer '+token})
    if 'errors' in doc and 'data' not in doc:raise ValueError('X API error')
    if not isinstance(doc.get('meta'),dict):raise ValueError('Invalid X API response')
    return {str(p.get('id')) for p in doc.get('data',[]) if PID.fullmatch(str(p.get('id')))}

def main():
    index=load_index(); rows=eligible(read_json(DATA/'nte.json')['events'],index,dt.datetime.now(KST).date())
    print('NTE X pending:', ', '.join(e['title'] for e in rows) or 'none',flush=True)
    if not rows:
        if diagnostic_run():
            try:collect_links_from_discord(os.getenv('DISCORD_BOT_TOKEN','').strip(),TWITTER_CHANNEL)
            except Exception as exc:print('NTE EMBED channel unavailable:',type(exc).__name__,getattr(exc,'code',''))
        write_queue([],[],set())
        return
    pending,checked,attempts=read_queue(rows)
    token=os.getenv('DISCORD_BOT_TOKEN','').strip()
    backup={}
    sources=[('Discord 이환-트위터',lambda:collect_links_from_discord(token,TWITTER_CHANNEL,backup)),
             ('Discord 이환-공지',lambda:collect_links_from_discord(token,CHANNEL))]
    api=os.getenv('X_API_BEARER_TOKEN','').strip()
    if os.getenv('X_API_ENABLED','').lower()=='true' and api:
        sources.append(('official API',lambda:collect_paid_search(api)))
    else:print('NTE X paid API disabled or no token.')
    sources.extend(('search '+row['title'],lambda row=row:search_posts(row)) for row in rows)
    failed=[]; candidates=[]
    with ThreadPoolExecutor(max_workers=5) as pool:
        futures=[(label,pool.submit(fn)) for label,fn in sources]
        for label,future in futures:
            try:
                found=future.result()
                print(f'NTE X {label}: {len(found)} links',flush=True)
                candidates.extend(sorted(found,key=int,reverse=True))
            except Exception as exc:
                failed.append(label)
                print('NTE X unavailable:',label,type(exc).__name__,str(exc)[:120],flush=True)
    prior={v.get('source') for v in index['entries'].values()}
    pending=[i for i in pending if f'https://x.com/{HANDLE}/status/{i}' not in prior]
    candidates=list(dict.fromkeys(i for i in candidates if in_window(i,rows) and i not in checked
                    and f'https://x.com/{HANDLE}/status/{i}' not in prior))
    # Reserve space for new posts even during a prolonged service outage.
    queue=list(dict.fromkeys(pending[:10]+[i for i in candidates if i not in pending]+pending[10:]))
    targets=queue[:20];retry=[];added=0
    print('NTE X review targets:',len(targets),'previously pending:',len(pending),flush=True)
    with ThreadPoolExecutor(max_workers=3) as pool:
        posts=[(pid,pool.submit(fx_detail,pid)) for pid in targets]
        for pid,future in posts:
            try:
                from_embed=False
                try:
                    post=future.result()
                except Exception as detail_error:
                    # Incomplete previews must not turn a transient outage into a negative cache hit.
                    if pid not in backup:raise
                    post=backup[pid]
                    from_embed=True
                    print('NTE X Discord fallback:',pid,type(detail_error).__name__,flush=True)
                matched=match(post,rows)
                if from_embed and not matched:
                    raise ValueError('Incomplete or mismatched Discord announcement')
                if not matched:
                    body=post.get('text') or ''
                    possible=any(normalize(e['title']) in normalize(body) for e in rows)
                    if possible and re.search(r'한정\s*보드|복각',body):
                        attempts[pid]=attempts.get(pid,0)+1
                        print('NTE X unmatched pickup:',pid,'attempt',attempts[pid],
                              'announcement recognized:',announcement(body),flush=True)
                        if attempts[pid]<3:
                            retry.append(pid)
                            continue
                        print('::warning::NTE X unmatched after 3 attempts: '+pid)
                if matched:
                    e,source,urls=matched
                    if not stored(index,'nte',e['title']):
                        data=select_art(urls,e['title'],require_board=from_embed)
                        if register(index,'nte',e['title'],'official-x',source,data):
                            save_json(INDEX,index);added+=1
                            if from_embed:print('NTE EMBED registered:',e['title'],pid,flush=True)
                            print('NTE X registered:',e['title'],source,flush=True)
                checked.add(pid)
            except Exception as exc:
                retry.append(pid)
                print('NTE X retry pending:',pid,type(exc).__name__,str(exc)[:100],flush=True)
    remaining=[e for e in rows if not stored(index,'nte',e['title'])]
    waiting=[i for i in queue[20:]+retry if in_window(i,remaining)]
    same_scope=scope(rows)==scope(remaining)
    write_queue(remaining,waiting,checked if same_scope else set(),
                {i:attempts[i] for i in waiting if same_scope and i in attempts})
    print('NTE X OFFICIAL BANNERS ADDED:',added,flush=True)
    if failed:
        print('::warning::NTE X '+('all sources failed' if len(failed)==len(sources) else 'partial failure')+' - '+', '.join(failed))
    if waiting:print('NTE X queued for next run:',len(waiting))
    if remaining:print('NTE X retaining existing banners:',', '.join(e['title'] for e in remaining))

def test(real=None):
    e={'title':'Exe','start':'2026-12-02T12:00','end':'2026-12-23T06:59'}
    p={'id':'1234567890123456789','author':{'screen_name':HANDLE},'created_at':'Mon Nov 30 02:00:01 +0000 2026','text':'「오프라인 알고리즘」 한정 보드 오픈 예정\n한정 S급 캐릭터 「Exe」\n▸보드 오픈 기간\n2026/12/02 버전 업데이트 후 ~ 2026/12/23 06:59(KST)','media':{'photos':[{'url':'https://pbs.twimg.com/media/test.jpg?name=small'}]}}
    assert match(p,[e])[0]==e
    variant={**p,'text':p['text'].replace('Exe','Ｅ·x e')}
    assert match(variant,[e])[0]==e
    assert match(variant,[e,{**e,'title':'E-XE'}]) is None
    assert match({**p,'author':{'screen_name':'other'}},[e]) is None
    assert match({**p,'text':p['text'].replace('2026/12/23','2026/12/24')},[e]) is None
    assert match({**p,'text':p['text'].replace('S급','A급')},[e]) is None
    assert match({**p,'media':{'photos':p['media']['photos']*2}},[e]) is None
    assert match({**p,'text':'프리뷰 특별 방송\n'+p['text']},[e]) is None
    assert match(p,[e,e]) is None
    assert POST_LINK.findall('https://x.com/NTE_KO/status/1234567890123456789?s=20')==[p['id']]
    assert IMAGE_DATE.search('2026/12/02 ~ 2026/12/23')
    assert not IMAGE_DATE.search('Exe 한정 보드')
    rerun={**p,'text':p['text'].replace('「오프라인 알고리즘」 한정 보드 오픈 예정','한정 S급 캐릭터 「Exe」 복각 예정\n한정 보드').replace('보드 오픈 기간','오픈 기간'),
           'media':{'photos':[{'url':f'https://pbs.twimg.com/media/image{i}.jpg'} for i in range(3)]}}
    assert len(match(rerun,[e])[2])==3
    for wording in ('기간 한정 복각!', '기간 한정 복각！','복각 안내','복각!','복각'):
        assert match({**rerun,'text':rerun['text'].replace('복각 예정',wording)},[e])
    assert not announcement('한정 S급 캐릭터 「Exe」 복각 기념 PV\n한정 보드')
    assert not match({**rerun,'text':rerun['text'].replace('한정 보드','패키지')},[e])
    assert not match({**rerun,'media':{'photos':[{'url':'https://example.org/other.jpg'}]}},[e])
    msg=dict(channel_id=TWITTER_CHANNEL,webhook_id='1',flags=2,type=0,
             content='https://x.com/NTE_KO/status/'+p['id']+'?s=20')
    assert discord_ids(msg,TWITTER_CHANNEL)=={p['id']}
    assert not discord_ids(msg,CHANNEL)
    assert not discord_ids(dict(msg,flags=0),TWITTER_CHANNEL)
    assert discord_ids(dict(msg,content='',embeds=[{'url':msg['content']}]),TWITTER_CHANNEL)=={p['id']}
    image={'url':'https://pbs.twimg.com/media/example?format=jpg&name=small','width':914,'height':514}
    report,urls=embed_report({'embeds':[{'description':'니샤 캐릭터 PV','thumbnail':image,'video':{'url':'https://video.twimg.com/clip'}}]})
    assert report[0]['description_chars']==len('니샤 캐릭터 PV') and not urls
    report,urls=embed_report({'embeds':[{'image':image,'description':'한정 보드'}]})
    assert report[0]['image']['size']=='914x514' and len(urls)==1 and 'name=orig' in urls[0]
    assert not embed_report({'embeds':[{'image':{'url':'https://example.org/media/example.jpg'}}]})[1]
    assert embed_report({})==([],[])
    embedded=dict(msg,embeds=[{'description':p['text'],'image':image}])
    assert embed_post(embedded)['id']==p['id']
    assert not embed_post(dict(embedded,channel_id=CHANNEL))
    assert not embed_post(dict(embedded,flags=0))
    assert not embed_post(dict(embedded,content=msg['content'].replace('NTE_KO','other')))
    for extra in ({'video':{'url':'video'}},{'image':None,'thumbnail':image},
                  {'url':'https://x.com/NTE_KO/status/1234567890123456788'}):
        assert not embed_post(dict(msg,embeds=[{**embedded['embeds'][0],**extra}]))
    if real:
        result=match(json.loads(Path(real).read_text())['tweet'],[e]);assert result and result[0]==e
        print('Real official Exe announcement matched:',result[1],result[2])
    print('PASS: X author, title, character, period, unique image, source links and date guard.')

if __name__=='__main__':
    ap=argparse.ArgumentParser();ap.add_argument('--test',action='store_true');ap.add_argument('--fixture')
    a=ap.parse_args();test(a.fixture) if a.test else main()
