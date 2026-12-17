"""Collect recent official non-Shorts uploads using the Videos tab and RSS dates."""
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

def fetch(game, handle):
    result = subprocess.run([sys.executable, '-m', 'yt_dlp', '--flat-playlist', '--playlist-end', '35', '--dump-single-json', '--retries', '3', '--extractor-retries', '3', '--retry-sleep', '10', '--socket-timeout', '20', 'https://www.youtube.com/@'+handle+'/videos'], capture_output=True, text=True, timeout=150)
    if result.returncode: raise RuntimeError(result.stderr[-1000:])
    tab = json.loads(result.stdout)
    entries = [x for x in tab.get('entries', []) if x]
    channel = tab.get('channel_id') or next((x.get('channel_id') for x in entries if x.get('channel_id')), None)
    if not channel or not re.fullmatch(r'UC[\w-]{22}', channel) or not entries: raise ValueError('Videos tab unavailable')
    allowed = {x['id'] for x in entries if x.get('id') and x.get('live_status') not in ('is_live','is_upcoming','was_live','post_live')}
    excluded = set()
    try:
        for e in json.loads(Path('data/'+game+'.json').read_text()).get('events', []):
            if e.get('type') == 'broadcast':
                m = re.search(r'(?:v=|youtu\.be/|/live/)([\w-]{11})', e.get('url',''))
                if m: excluded.add(m[1])
    except (OSError, ValueError): pass
    with urllib.request.urlopen('https://www.youtube.com/feeds/videos.xml?channel_id='+channel, timeout=20) as response:
        return parse_rss(response.read(), game, allowed, excluded)

def main():
    try: old = json.loads(PATH.read_text()).get('events', [])
    except (OSError, ValueError): old = []
    rows = {e['id']:e for e in old}; success = 0
    for game, handle in CHANNELS.items():
        try:
            new = fetch(game, handle)
            rows.update({e['id']:e for e in new}); success += 1
            print(f'Official videos {game} OK: {len(new)} recent entries')
        except Exception as exc: print(f'Official videos {game} unavailable: {exc}')
    if success:
        PATH.parent.mkdir(exist_ok=True)
        tmp=PATH.with_suffix('.tmp'); tmp.write_text(json.dumps({'schema':1,'events':sorted(rows.values(),key=lambda e:(e['start'],e['id']))},ensure_ascii=False,indent=2)+'\n',encoding='utf-8'); tmp.replace(PATH)
    print(f'Official videos success={success}/{len(CHANNELS)}')
    return 0 if success==len(CHANNELS) else 1

if __name__=='__main__': sys.exit(main())
