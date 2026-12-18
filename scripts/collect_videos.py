"""Collect recent official non-Shorts uploads using the Videos tab and RSS dates."""
from concurrent.futures import ThreadPoolExecutor
from urllib.error import HTTPError, URLError
import datetime as dt
import hashlib
import json
import re
import subprocess
import sys
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

CHANNELS = {'nte': 'NTE_KO', 'silver': 'SilverPalace_KO'}
CHANNEL_IDS = {'nte':'UC0042GfGERAl0AzXR0j8TPA','silver':'UC2_90rY9bL2-aAK1Ttox6Pw'}
VIDEO_ID = re.compile(r'[A-Za-z0-9_-]{11}')
PATH = Path('data/videos.json')
NS = {'a': 'http://www.w3.org/2005/Atom', 'yt': 'http://www.youtube.com/xml/schemas/2015'}
KST = dt.timezone(dt.timedelta(hours=9))
BROADCAST = re.compile(r'특별\s*방송|프리뷰\s*방송|생방송|라이브\s*방송|special\s*program|livestream|live\s*stream', re.I)

def parse_rss(raw, game, allowed, excluded):
    rows = []
    for e in ET.fromstring(raw).findall('a:entry', NS):
        vid = e.findtext('yt:videoId', '', NS)
        title = e.findtext('a:title', '', NS).strip()
        if not re.fullmatch(r'[\w-]{11}', vid) or vid not in allowed or vid in excluded or not title or BROADCAST.search(title):
            continue
        stamp = dt.datetime.fromisoformat(e.findtext('a:published', '', NS).replace('Z', '+00:00')).astimezone(KST)
        if stamp > dt.datetime.now(KST):
            continue
        rows.append(dict(id='video-'+hashlib.sha1((game+':'+vid).encode()).hexdigest()[:20], game=game, type='video', title=title, start=stamp.strftime('%Y-%m-%dT%H:%M'), end='', url='https://www.youtube.com/watch?v='+vid, source='official-youtube', done=False))
    return rows

def metadata_row(game, video, channel, excluded):
    vid, title = video.get('id',''), str(video.get('title') or '').strip()
    if not VIDEO_ID.fullmatch(vid) or video.get('channel_id') != channel or vid in excluded or not title or BROADCAST.search(title):
        return None
    if video.get('live_status') not in (None, 'not_live') or video.get('is_live') or video.get('was_live'):
        return None
    # Full metadata timestamp when available; date-only otherwise. Never guess a time.
    try:
        if isinstance(video.get('timestamp'), (float,int)) and video['timestamp'] > 0:
            stamp = dt.datetime.fromtimestamp(video['timestamp'], KST)
            if stamp > dt.datetime.now(KST): return None
            start = stamp.strftime('%Y-%m-%dT%H:%M')
        else:
            stamp = dt.datetime.strptime(video.get('upload_date') or '', '%Y%m%d').date()
            if stamp > dt.datetime.now(KST).date(): return None
            start = stamp.isoformat()
    except (ValueError,OverflowError,OSError,TypeError): return None
    return dict(id='video-'+hashlib.sha1((game+':'+vid).encode()).hexdigest()[:20],game=game,type='video',title=title,start=start,end='',url='https://www.youtube.com/watch?v='+vid,source='official-youtube',done=False)

def full_metadata(vid):
    result=subprocess.run([sys.executable,'-m','yt_dlp','--skip-download','--no-playlist','--dump-single-json','--retries','0','--extractor-retries','0','--socket-timeout','8','https://www.youtube.com/watch?v='+vid],capture_output=True,text=True,timeout=18)
    if result.returncode: raise RuntimeError(result.stderr[-350:])
    doc=json.loads(result.stdout)
    if doc.get('id')!=vid: raise ValueError('Unexpected video ID')
    return doc

def rss_fallback(game, channel, entries, excluded, old):
    known={e.get('url','').rsplit('v=',1)[-1]:e for e in old if e.get('game')==game and e.get('start')}
    candidates=[x for x in entries[:15] if VIDEO_ID.fullmatch(x.get('id') or '') and x['id'] not in excluded and x.get('live_status') not in ('is_live','is_upcoming','was_live','post_live') and not BROADCAST.search(x.get('title') or '')]
    unknown=[x for x in candidates if x['id'] not in known]
    rows=[]; pending=[]
    for x in unknown:
        # Flat listing metadata is accepted only if the official channel and date are explicit.
        row=metadata_row(game,x,channel,excluded)
        if row:rows.append(row)
        else:pending.append(x['id'])
    # Bounded detail lookups; remaining candidates will be retried next run.
    def fetch_one(vid):
        try:
            obj=full_metadata(vid)
            if obj.get('channel_id')!=channel:raise ValueError('Unexpected channel')
            if obj.get('live_status') in ('is_live','is_upcoming','was_live','post_live') or obj.get('is_live') or obj.get('was_live') or BROADCAST.search(obj.get('title') or ''):return None,True
            row=metadata_row(game,obj,channel,excluded)
            return row,row is not None
        except Exception as exc:
            print(f'Video fallback {game} {vid}: {str(exc)[:160]}',flush=True)
            return None,False
    selected=pending[:6]; complete=len(pending)==len(selected)
    with ThreadPoolExecutor(max_workers=3) as pool:
        for row,ok in pool.map(fetch_one,selected):
            if row:rows.append(row)
            complete=complete and ok
    count_known=sum(x['id'] in known for x in candidates)
    print(f'Video fallback {game}: {len(rows)} new, {count_known} retained, {len(pending)-len(selected)} deferred, complete={complete}',flush=True)
    if not rows and not count_known and not complete:raise RuntimeError('No verified dates from fallback')
    if not rows and not count_known and not candidates:raise RuntimeError('No eligible videos for fallback')
    return rows,complete

def fetch(game, handle, old=()):
    result = subprocess.run([sys.executable, '-m', 'yt_dlp', '--flat-playlist', '--playlist-end', '35', '--dump-single-json', '--retries', '1', '--extractor-retries', '1', '--retry-sleep', '3', '--socket-timeout', '12', 'https://www.youtube.com/@'+handle+'/videos'], capture_output=True, text=True, timeout=65)
    if result.returncode: raise RuntimeError(result.stderr[-1000:])
    tab = json.loads(result.stdout)
    entries = [x for x in tab.get('entries', []) if x]
    channel = tab.get('channel_id') or next((x.get('channel_id') for x in entries if x.get('channel_id')), None)
    if channel != CHANNEL_IDS[game] or not entries: raise ValueError('Videos tab unavailable')
    allowed = {x['id'] for x in entries if x.get('id') and x.get('live_status') not in ('is_live','is_upcoming','was_live','post_live')}
    excluded = set()
    try:
        for e in json.loads(Path('data/'+game+'.json').read_text()).get('events', []):
            if e.get('type') == 'broadcast':
                m = re.search(r'(?:v=|youtu\.be/|/live/)([\w-]{11})', e.get('url',''))
                if m: excluded.add(m[1])
    except (OSError, ValueError): pass
    try:
        with urllib.request.urlopen('https://www.youtube.com/feeds/videos.xml?channel_id='+channel, timeout=12) as response:
            return parse_rss(response.read(), game, allowed, excluded),True
    except (HTTPError,URLError,TimeoutError,ConnectionError,ET.ParseError) as exc:
        print(f'Video RSS {game} unavailable: {exc}; using verified yt-dlp metadata',flush=True)
        return rss_fallback(game,channel,entries,excluded,old)

def main():
    try: old = json.loads(PATH.read_text()).get('events', [])
    except (OSError, ValueError): old = []
    rows = {e['id']:e for e in old}; success = 0; complete_count=0
    for game, handle in CHANNELS.items():
        try:
            new,complete = fetch(game, handle, old)
            rows.update({e['id']:e for e in new}); success += 1; complete_count+=int(complete)
            print(f'Official videos {game} OK: {len(new)} recent entries' + ('' if complete else ' (partial dates; retained prior entries)'))
        except Exception as exc: print(f'Official videos {game} unavailable: {exc}')
    if success:
        PATH.parent.mkdir(exist_ok=True)
        tmp=PATH.with_suffix('.tmp'); tmp.write_text(json.dumps({'schema':1,'events':sorted(rows.values(),key=lambda e:(e['start'],e['id']))},ensure_ascii=False,indent=2)+'\n',encoding='utf-8'); tmp.replace(PATH)
    print(f'Official videos success={success}/{len(CHANNELS)}')
    return 0 if complete_count==len(CHANNELS) else 1

if __name__=='__main__': sys.exit(main())
