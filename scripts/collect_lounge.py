import json, re, hashlib
from pathlib import Path
from urllib.parse import urlsplit
from io import BytesIO
import requests
from PIL import Image
from playwright.sync_api import sync_playwright

OUT=Path('lounge-test-results'); OUT.mkdir(exist_ok=True)
PAGES={'lounge':'https://game.naver.com/lounge/Silver_Palace/board/detail/8576419','official-258':'https://silverpalace.elementagames.com/ko-kr/newsDetail?id=258','official-172':'https://silverpalace.elementagames.com/ko-kr/newsDetail?id=172','official-230':'https://silverpalace.elementagames.com/ko-kr/newsDetail?id=230'}
report=[]
image_re=re.compile(r'\.(?:png|jpe?g|webp|gif)(?:[?#]|$)',re.I)
with sync_playwright() as p:
    browser=p.chromium.launch(headless=True)
    for label,url in PAGES.items():
        folder=OUT/label; folder.mkdir(exist_ok=True)
        page=browser.new_page(locale='ko-KR',viewport={'width':1440,'height':1000})
        candidates={}; records=[]; images=[]; errors=[]
        def add(u,source):
            if isinstance(u,str) and u.startswith('https://') and not urlsplit(u).username: candidates.setdefault(u,set()).add(source)
        def walk(x,path=''):
            if isinstance(x,dict):
                for k,v in x.items(): walk(v,path+'.'+k)
            elif isinstance(x,list):
                for i,v in enumerate(x): walk(v,path+f'[{i}]')
            elif isinstance(x,str):
                if x.startswith('https://') and (image_re.search(x) or re.search(r'image|thumbnail|photo|banner|img',path,re.I)): add(x,path)
                for u in re.findall(r'https://[^\s<>"\']+',x):
                    if image_re.search(u): add(u,path)
        def capture(r):
            try:
                if r.request.resource_type not in ('xhr','fetch') or r.request.method!='GET': return
                host=urlsplit(r.url).hostname or ''
                if label=='lounge':
                    if host!='comm-api.game.naver.com' or not any(s in urlsplit(r.url).path for s in ['/images','/board','/popularFeeds','/loungeBanner/','/feed/8576419']): return
                elif not (host=='elementagames.com' or host.endswith('.elementagames.com')): return
                print('API',label,r.status,r.url,flush=True)
                entry={'url':r.url,'status':r.status}; records.append(entry)
                try: payload=r.json()
                except Exception: return
                name=f'api-{len(records):03}.json'; entry['file']=name
                (folder/name).write_text(json.dumps(payload,ensure_ascii=False,indent=2),encoding='utf-8')
                if r.ok: walk(payload,name)
            except Exception as e: errors.append(str(e))
        page.on('response',capture)
        try:
            page.goto(url,wait_until='domcontentloaded',timeout=45000); page.wait_for_timeout(5000)
            for _ in range(6): page.mouse.wheel(0,750); page.wait_for_timeout(400)
            body=page.locator('body').inner_text(timeout=10000); (folder/'body.txt').write_text(body,encoding='utf-8')
            print('PAGE',label,page.title(),body[:600],flush=True)
            for im in page.evaluate('''() => [...document.images].map(i=>({url:i.currentSrc||i.src,original:i.getAttribute('data-src'),w:i.naturalWidth,h:i.naturalHeight}))'''):
                if im['w']>=300 and im['h']>=120: add(im['url'],'DOM'); add(im['original'],'DOM-original')
            (folder/'rendered.html').write_text(page.content(),encoding='utf-8')
            page.screenshot(path=str(folder/'page.png'),full_page=True,timeout=20000)
        except Exception as e: errors.append(str(e)); print('PAGE ERROR',label,e)
        finally: page.close()
        hashes=set()
        for u,sources in list(candidates.items())[:50]:
            try:
                host=urlsplit(u).hostname or ''
                if not any(host==d or host.endswith('.'+d) for d in ('naver.com','naver.net','pstatic.net','elementagames.com','elementa.games')): continue
                with requests.get(u,headers={'Referer':url,'User-Agent':'Mozilla/5.0'},timeout=12,stream=True) as r:
                    r.raise_for_status(); data=bytearray()
                    for chunk in r.iter_content(65536):
                        data.extend(chunk)
                        if len(data)>15_000_000: raise ValueError('size limit')
                with Image.open(BytesIO(data)) as im: w,h=im.size; fmt=im.format.lower()
                if w<300 or h<120: continue
                digest=hashlib.sha256(data).hexdigest()
                if digest in hashes: continue
                hashes.add(digest); name=f'image-{len(images)+1:02}.{fmt}'
                (folder/name).write_bytes(data); images.append({'file':name,'url':u,'width':w,'height':h,'ratio':round(w/h,4),'sources':sorted(sources),'sha256':digest})
                print('IMAGE',label,name,f'{w}x{h}',u,flush=True)
            except Exception as e: print('IMAGE SKIP',label,str(e)[:150],flush=True)
        report.append({'page':label,'url':url,'api':records,'candidates':len(candidates),'images':images,'errors':errors})
        print('SUMMARY',label,len(records),'API',len(candidates),'candidates',len(images),'images',flush=True)
    browser.close()
(OUT/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
