import json, re, hashlib
from pathlib import Path
from urllib.parse import urlsplit, urlencode
from io import BytesIO
from PIL import Image
from playwright.sync_api import sync_playwright

OUT=Path('lounge-test-results'); OUT.mkdir(exist_ok=True)
SLUG='Silver_Palace'
ROOT='https://game.naver.com/lounge/'+SLUG
API='https://comm-api.game.naver.com/nng_main/v1'
TARGET='8576419'
records=[]; payloads=[]; matches=[]; images=[]; seen=set(); errors=[]
def save(url,status,data,origin):
    if url in seen: return
    seen.add(url)
    name=f'api-{len(records)+1:03}.json'
    (OUT/name).write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8')
    records.append(dict(url=url,status=status,file=name,origin=origin))
    if status==200: payloads.append((url,data))
    print('API',status,url,'->',name,flush=True)
def walk(x,path=''):
    if isinstance(x,dict):
        yield path,x
        for k,v in x.items(): yield from walk(v,path+'.'+k)
    elif isinstance(x,list):
        for i,v in enumerate(x): yield from walk(v,path+f'[{i}]')
def title_match(s):
    s=re.sub(r'\s+','',s)
    return '기간한정공연' in s and '오프닝' in s

def candidates(obj):
    for path,d in walk(obj):
        for k,v in d.items():
            if not isinstance(v,str): continue
            for u in re.findall(r'https://[^\s<>"\']+',v):
                u=u.replace('&amp;','&'); host=urlsplit(u).hostname or ''
                if (host=='pstatic.net' or host.endswith('.pstatic.net') or host.endswith('.elementagames.com')) and (re.search(r'\.(png|jpe?g|webp|gif)(?:[?#]|$)',u,re.I) or re.search('image|photo|thumbnail|banner',k,re.I)):
                    yield path+'.'+k,u

with sync_playwright() as p:
    browser=p.chromium.launch(headless=True)
    ctx=browser.new_context(locale='ko-KR',viewport={'width':1440,'height':1000})
    page=ctx.new_page()
    def capture(r):
        if r.request.method!='GET' or urlsplit(r.url).hostname!='comm-api.game.naver.com': return
        if not any(k in urlsplit(r.url).path for k in ('/board','/feed','/images')): return
        try: save(r.url,r.status,r.json(),'browser')
        except Exception as e: errors.append(str(e))
    page.on('response',capture)
    try:
        page.goto(ROOT+'/home',wait_until='domcontentloaded',timeout=45000)
        page.wait_for_timeout(5000)
        links=page.get_by_text('주요 정보',exact=False)
        for i in range(min(links.count(),15)):
            el=links.nth(i)
            if el.is_visible() and len(el.inner_text())<30:
                print('BOARD CLICK',el.inner_text(),flush=True)
                el.click(timeout=5000); page.wait_for_timeout(5000); break
        for _ in range(3): page.mouse.wheel(0,850); page.wait_for_timeout(700)
        (OUT/'board-body.txt').write_text(page.locator('body').inner_text(timeout=10000),encoding='utf-8')
        page.screenshot(path=str(OUT/'board.png'),full_page=True,timeout=20000)
        print('BOARD PAGE',page.url,flush=True)
    except Exception as e: errors.append(str(e)); print('BOARD ERROR',e,flush=True)
    # Public list endpoint only, no login, no cookies imported, no access-control bypass.
    def get(url):
        if url in seen: return
        try:
            r=ctx.request.get(url,headers={'Referer':ROOT+'/home','Accept':'application/json'},timeout=15000)
            try: data=r.json()
            except Exception: data={'non_json':True,'preview':r.text()[:300]}
            save(url,r.status,data,'public-list-probe')
        except Exception as e: errors.append(str(e)); print('REQUEST ERROR',url,e,flush=True)
    get(API+'/lounge/'+SLUG+'/board')
    ids=set()
    for url,data in list(payloads):
        if '/board' not in urlsplit(url).path: continue
        for path,d in walk(data):
            if not any(isinstance(v,str) and '주요정보' in re.sub(r'\s+','',v) and len(v)<40 for v in d.values()): continue
            print('BOARD MATCH',path,json.dumps(d,ensure_ascii=False)[:900],flush=True)
            for k,v in d.items():
                if k.lower() in ('boardid','boardno','boardseq','id','board_id') and isinstance(v,(int,str)) and str(v).isdigit(): ids.add(str(v))
    base=API+'/community/lounge/'+SLUG+'/feed'
    get(base+'?'+urlencode({'limit':30,'offset':0}))
    for bid in sorted(ids)[:3]:
        get(base+'?'+urlencode({'boardId':bid,'limit':30,'offset':0}))
    for url,data in list(payloads):
        for path,d in walk(data):
            fields=[(k,v) for k,v in d.items() if isinstance(v,str) and len(v)<300 and (title_match(v) or (str(v)==TARGET and re.search('id|no|seq',k,re.I)))]
            fields += [(k,str(v)) for k,v in d.items() if isinstance(v,int) and str(v)==TARGET and re.search('id|no|seq',k,re.I)]
            if not fields: continue
            found=list(dict.fromkeys(u for _,u in candidates(d)))
            entry={'api':url,'path':path,'matched_fields':fields,'record':d,'image_urls':found}
            matches.append(entry)
            print('POST MATCH',path,fields,'IMAGES',len(found),flush=True)
            for u in found[:8]:
                if any(x['url']==u for x in images): continue
                if len(images)>=20: break
                try:
                    r=ctx.request.get(u,headers={'Referer':ROOT+'/home'},timeout=15000)
                    if not r.ok: print('IMAGE HTTP',r.status,u); continue
                    raw=r.body()
                    if len(raw)>15_000_000: continue
                    with Image.open(BytesIO(raw)) as im: w,h=im.size; fmt=im.format.lower()
                    if w<300 or h<150: continue
                    name=f'candidate-{len(images)+1:02}.{fmt}'
                    (OUT/name).write_bytes(raw)
                    images.append(dict(file=name,url=u,width=w,height=h,sha256=hashlib.sha256(raw).hexdigest(),post_path=path,api=url))
                    print('IMAGE',name,f'{w}x{h}',u,flush=True)
                except Exception as e: print('IMAGE ERROR',str(e)[:200],flush=True)
    browser.close()
(OUT/'report.json').write_text(json.dumps(dict(api=records,board_ids=sorted(ids),matches=matches,images=images,errors=errors),ensure_ascii=False,indent=2),encoding='utf-8')
print('SUMMARY',len(records),'API;',len(ids),'board IDs;',len(matches),'matched records;',len(images),'images',flush=True)
if not images: print('NO MATCHED IMAGE: public listing access or attachment availability is not verified.')
