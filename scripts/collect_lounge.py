import json, re, hashlib
from pathlib import Path
from io import BytesIO
from urllib.parse import urljoin, urlsplit
import requests
from PIL import Image
from playwright.sync_api import sync_playwright

URL='https://game.naver.com/lounge/Silver_Palace/board/detail/8576419'
OUT=Path('lounge-test-results'); OUT.mkdir(exist_ok=True)
report={'url':URL,'api_responses':[],'images':[],'errors':[]}
headers={'User-Agent':'Mozilla/5.0','Referer':URL}
try:
    r=requests.get(URL,headers=headers,timeout=25); (OUT/'static.html').write_text(r.text,encoding='utf-8')
    print('LOUNGE HTTP:',r.status_code,'bytes:',len(r.content),flush=True)
except Exception as e: report['errors'].append(str(e))

with sync_playwright() as p:
    browser=p.chromium.launch(headless=True)
    page=browser.new_page(viewport={'width':1440,'height':1000},locale='ko-KR')
    def capture(response):
        url=response.url
        if 'game.naver.com' not in (urlsplit(url).hostname or '') or response.request.resource_type not in ('xhr','fetch'): return
        if response.request.method!='GET': return
        entry={'url':url,'status':response.status}
        report['api_responses'].append(entry)
        print('LOUNGE API:',response.status,url,flush=True)
        try:
            payload=response.json()
            # Only archive responses associated with the target post, not unrelated user data.
            if '8576419' in url or ('8576419' in json.dumps(payload,ensure_ascii=False) and 'feed' in url.lower()):
                name=f'api-{len(report["api_responses"]):03}.json'
                (OUT/name).write_text(json.dumps(payload,ensure_ascii=False,indent=2),encoding='utf-8'); entry['file']=name
        except Exception: pass
    page.on('response',capture)
    try:
        page.goto(URL,wait_until='domcontentloaded',timeout=45000)
        page.wait_for_timeout(5000)
        for _ in range(8):
            page.mouse.wheel(0,850); page.wait_for_timeout(350)
        page.wait_for_timeout(1500)
        report['title']=page.title(); report['final_url']=page.url
        body=page.locator('body').inner_text(timeout=10000)
        (OUT/'body.txt').write_text(body,encoding='utf-8')
        print('LOUNGE TITLE:',report['title']); print('LOUNGE BODY:',body[:3500])
        (OUT/'rendered.html').write_text(page.content(),encoding='utf-8')
        page.screenshot(path=str(OUT/'page.png'),full_page=True,timeout=20000)
        candidates=page.evaluate('''() => Array.from(document.images).map(i=>({url:i.currentSrc||i.src, original:i.getAttribute('data-original')||i.getAttribute('data-src'), width:i.naturalWidth,height:i.naturalHeight,alt:i.alt,context:i.parentElement?.className?.toString()||''}))''')
        # API payloads may include original image URLs that are absent from the DOM.
        for f in OUT.glob('api-*.json'):
            def walk(x):
                if isinstance(x,dict):
                    for k,v in x.items():
                        if isinstance(v,str) and v.startswith('https://') and (re.search(r'\.(png|jpe?g|webp|gif)(\?|$)',v,re.I) or re.search(r'image|photo|thumbnail',k,re.I)):
                            candidates.append({'url':v,'context':f.name+':'+k})
                        elif isinstance(v,(dict,list)): walk(v)
                elif isinstance(x,list):
                    for v in x: walk(v)
            walk(json.loads(f.read_text(encoding='utf-8')))
        seen=set(); hashes=set()
        for item in candidates:
            raw=item.get('original') or item.get('url') or ''
            u=urljoin(URL,raw)
            if not raw or urlsplit(u).scheme!='https' or u in seen: continue
            seen.add(u)
            if len(seen)>80: break
            try:
                if item.get('width',0) and (item['width']<300 or item.get('height',0)<120): continue
                res=requests.get(u,headers=headers,timeout=15,stream=True); res.raise_for_status()
                data=bytearray()
                for chunk in res.iter_content(65536):
                    data.extend(chunk)
                    if len(data)>20_000_000: raise ValueError('image too large')
                with Image.open(BytesIO(data)) as im: w,h=im.size; fmt=im.format.lower()
                if w<300 or h<120: continue
                digest=hashlib.sha256(data).hexdigest()
                if digest in hashes: continue
                hashes.add(digest)
                name=f'image-{len(report["images"])+1:02}.{fmt}'
                (OUT/name).write_bytes(data)
                entry={**item,'download_url':u,'file':name,'width':w,'height':h,'ratio':round(w/h,3),'bytes':len(data)}
                report['images'].append(entry)
                print(f'LOUNGE IMAGE {name}: {w} x {h} ratio={w/h:.3f} {u}',flush=True)
            except Exception as e: print('LOUNGE IMAGE SKIP:',u,str(e)[:180],flush=True)
    except Exception as e: report['errors'].append(str(e)); print('LOUNGE BROWSER ERROR:',e)
    finally: browser.close()
(OUT/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
print('LOUNGE SUMMARY:',len(report['api_responses']),'API responses;',len(report['images']),'image candidates;',len(report['errors']),'errors')
if not report['images']: print('NO IMAGE FOUND: inspect screenshot, body and API logs; collection not verified.')
