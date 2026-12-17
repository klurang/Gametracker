"""Read-only proof of concept for one public official NTE X post."""
import argparse
import json
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit, parse_qsl, urlencode, urlunsplit
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError

HANDLE = 'NTE_KO'
POST_ID = '2130637083043651940'
BASE = f'https://api.fxtwitter.com/{HANDLE}/status/{POST_ID}'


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


def extract(data):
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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--test', action='store_true')
    ap.add_argument('--output', default='sns-test-output')
    args = ap.parse_args()
    if args.test:
        result = extract({'code':200,'tweet':{'id':POST_ID,'author':{'screen_name':HANDLE},'media':{'photos':[{'url':'https://pbs.twimg.com/media/test.jpg?name=small'},{'url':'https://example.com/image.jpg'}]}}})
        assert result['images'] == ['https://pbs.twimg.com/media/test.jpg?name=orig']
        print('SNS fixture test OK')
        return
    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=True)
    print('SNS REQUEST', BASE, flush=True)
    raw, _ = fetch(BASE, 4_000_000, 'application/json')
    result = extract(json.loads(raw))
    (out/'post.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print('SNS ACCOUNT:', result['account'])
    print('SNS CREATED:', result['created_at'])
    print('SNS TEXT:', result['text'])
    print('SNS PHOTO COUNT:', len(result['images']))
    if not result['images']:
        raise RuntimeError('No original photo URLs found')
    downloaded = 0
    for i, url in enumerate(result['images'], 1):
        print(f'SNS PHOTO {i}: {url}', flush=True)
        try:
            data, mime = fetch(url, 30_000_000, 'image/*')
            ext = {'image/jpeg':'.jpg','image/png':'.png','image/webp':'.webp'}.get(mime)
            if not ext:
                raise ValueError(f'Unexpected content type: {mime}')
            path = out/f'photo-{i:02d}{ext}'
            path.write_bytes(data)
            downloaded += 1
            print(f'SNS DOWNLOAD OK {path.name}: {len(data)} bytes', flush=True)
            ocr = subprocess.run(['tesseract', str(path), 'stdout', '-l', 'kor+eng', '--psm', '11'], capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=90)
            (out/f'photo-{i:02d}.txt').write_text(ocr.stdout, encoding='utf-8')
            print(f'SNS OCR {i} exit={ocr.returncode}:\n{ocr.stdout[:5000]}', flush=True)
            if ocr.returncode:
                print(ocr.stderr, flush=True)
        except Exception as exc:
            print(f'SNS PHOTO ERROR {i}: {type(exc).__name__}: {exc}', flush=True)
    print(f'SNS DOWNLOAD SUMMARY: {downloaded}/{len(result["images"])}')
    if downloaded != len(result['images']):
        sys.exit(1)

if __name__ == '__main__':
    main()
