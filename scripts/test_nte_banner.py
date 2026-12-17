"""Read-only NTE original X banner test; no OCR."""
import argparse
import json
from PIL import Image
from io import BytesIO
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit, parse_qsl, urlencode, urlunsplit
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError

POSTS = {'nte': ('NTE_KO', '2127221079290913087')}


def fetch(url, limit, accept):
    for attempt in range(3):
        try:
            with urlopen(Request(url, headers={'User-Agent': 'Gametracker-SNS-Test/1.0', 'Accept': accept}), timeout=20) as r:
                data = r.read(limit + 1)
                if len(data) > limit:
                    raise ValueError('Response exceeds size limit')
                return data, r.headers.get_content_type()
        except (HTTPError, URLError, TimeoutError) as exc:
            print(f'REQUEST FAILED {attempt+1}/3: {exc}', flush=True)
            if attempt == 2 or (isinstance(exc, HTTPError) and exc.code not in (429, 500, 502, 503, 504)):
                raise
            time.sleep(5 * (attempt + 1))


def extract(data, HANDLE, POST_ID):
    post = data.get('tweet') or data.get('status')
    if data.get('code') != 200 or not isinstance(post, dict):
        raise ValueError('API did not return a public post')
    author = post.get('author') or {}
    handle = author.get('screen_name') or author.get('username') or ''
    if str(post.get('id')) != POST_ID or handle.lower() != HANDLE.lower():
        raise ValueError('Post ID or official account does not match')
    images = []
    for item in (post.get('media') or {}).get('photos', []):
        url = item.get('url', '')
        p = urlsplit(url)
        if p.scheme != 'https' or p.netloc != 'pbs.twimg.com' or not p.path.startswith('/media/'):
            continue
        q = dict(parse_qsl(p.query))
        q['name'] = 'orig'
        original = urlunsplit((p.scheme, p.netloc, p.path, urlencode(q), ''))
        if original not in images:
            images.append(original)
    return {'id': POST_ID, 'account': handle, 'source': f'https://x.com/{HANDLE}/status/{POST_ID}', 'text': post.get('text', ''), 'created_at': post.get('created_at'), 'images': images}


def collect(game, out):
    HANDLE, POST_ID = POSTS[game]
    BASE = f'https://api.fxtwitter.com/{HANDLE}/status/{POST_ID}'
    print('SNS GAME:', game, flush=True)
    out.mkdir(parents=True, exist_ok=True)
    print('SNS REQUEST', BASE, flush=True)
    raw, _ = fetch(BASE, 4_000_000, 'application/json')
    result = extract(json.loads(raw), HANDLE, POST_ID)
    (out/'post.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print('SNS ACCOUNT:', result['account'])
    print('SNS CREATED:', result['created_at'])
    print('SNS TEXT:', result['text'])
    print('SNS PHOTO COUNT:', len(result['images']))
    print('LIMITED BOARD KEYWORD:', '한정 보드' in result['text'])
    print('RERUN KEYWORD:', '복각' in result['text'])
    if not result['images']:
        print('SNS NO PHOTOS: text-only result saved', flush=True)
        return
    downloaded = 0
    result['downloaded'] = []
    for i, url in enumerate(result['images'], 1):
        print(f'SNS PHOTO {i}: {url}', flush=True)
        try:
            data, mime = fetch(url, 30_000_000, 'image/*')
            ext = {'image/jpeg':'.jpg','image/png':'.png','image/webp':'.webp'}.get(mime)
            if not ext:
                raise ValueError(f'Unexpected content type: {mime}')
            path = out/f'photo-{i:02d}{ext}'
            path.write_bytes(data)
            print(f'SNS DOWNLOAD OK {path.name}: {len(data)} bytes', flush=True)
            with Image.open(BytesIO(data)) as img:
                w, h = img.size
                img.verify()
            near = abs(w/h - 16/9) < 0.03
            result['downloaded'].append({'file':path.name,'url':url,'width':w,'height':h,'near_16_9':near,'bytes':len(data)})
            downloaded += 1
            print(f'IMAGE SIZE {w}x{h}; 16:9 candidate={near}', flush=True)
        except Exception as exc:
            print(f'SNS PHOTO ERROR {i}: {type(exc).__name__}: {exc}', flush=True)
    (out/'post.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print(f'SNS DOWNLOAD SUMMARY: {downloaded}/{len(result["images"])}')
    if downloaded != len(result['images']):
        raise RuntimeError("Some image downloads failed")

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--test', action='store_true')
    ap.add_argument('--output', default='sns-test-output')
    ap.add_argument('--game', choices=['all', *POSTS], default='all')
    args = ap.parse_args()
    if args.test:
        for handle, post_id in POSTS.values():
            fixture = {'code':200, 'tweet':{'id':post_id,'author':{'screen_name':handle},'media':{'photos':[{'url':'https://pbs.twimg.com/media/test.jpg?name=small'},{'url':'https://example.com/image.jpg'}]}}}
            assert extract(fixture, handle, post_id)['images'] == ['https://pbs.twimg.com/media/test.jpg?name=orig']
            fixture['tweet']['media'] = {}
            assert extract(fixture, handle, post_id)['images'] == []
        print('SNS fixture test OK')
        return
    games = list(POSTS) if args.game == 'all' else [args.game]
    failures = 0
    for game in games:
        try:
            collect(game, Path(args.output)/game)
        except Exception as exc:
            failures += 1
            print(f'SNS GAME ERROR {game}: {type(exc).__name__}: {exc}', flush=True)
    print(f'SNS GAME SUMMARY: {len(games)-failures}/{len(games)} successful', flush=True)
    sys.exit(bool(failures))

if __name__ == '__main__':
    main()
