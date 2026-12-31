"""Silver Palace official notices: bounded discovery, explicit dates, retain snapshot."""
import datetime as dt, hashlib, json, os, re, sys, urllib.request, urllib.parse, signal, time
from html.parser import HTMLParser
import xml.etree.ElementTree as ET
from urllib.error import HTTPError, URLError
from pathlib import Path
import silver_chart as sc
import version_calendar as vc
from event_rules import mark_attendance
import schedule_time as st
import pickup_kind as tags
ROOT=Path(__file__).resolve().parents[1]; DATA=ROOT/'data/silver.json'
BASE='https://silverpalace.elementagames.com/ko-kr/'
CACHE_PATH=ROOT/'data/silver-collector-cache.json'
CACHE_TTL=6*3600
def load_cache():
 try:
  cache=json.loads(CACHE_PATH.read_text())
  if cache.get('schema')==4 and all(isinstance(cache.get(k),dict) for k in ('cards','details','ocr')):return cache
 except (OSError,ValueError,AttributeError):pass
 return {'schema':4,'cards':{},'details':{},'ocr':{}}
def fresh(record,now=None):
 try:return 0<=(time.time() if now is None else now)-record['checked']<CACHE_TTL
 except (KeyError,TypeError):return False
def save_cache(cache):
 # Local repository-only cache, not published to Pages.
 for key,limit in (('cards',300),('details',300),('ocr',100)):
  cache[key]=dict(sorted(cache[key].items(),key=lambda it:it[1].get('checked',0),reverse=True)[:limit])
 tmp=CACHE_PATH.with_suffix('.tmp');tmp.write_text(json.dumps(cache,ensure_ascii=False,indent=2)+'\n');tmp.replace(CACHE_PATH)
def list_dates(text):
 lines=[x.strip() for x in text.splitlines() if x.strip()]
 return {lines[i+2]:lines[i] for i in range(len(lines)-2) if re.fullmatch(r'\d{4}-\d{2}-\d{2}',lines[i]) and lines[i+1] in ('뉴스','공지사항','이벤트')}
def card_key(title,date,thumbnail):
 return hashlib.sha256(json.dumps([title,date,thumbnail],ensure_ascii=False).encode()).hexdigest()

KST=dt.timezone(dt.timedelta(hours=9)); LAUNCH='2026-12-14T12:00'
class Page(HTMLParser):
 def __init__(self): super().__init__(convert_charrefs=True); self.parts=[]; self.links=[]; self.skip=0
 def handle_starttag(self,t,a):
  a=dict(a)
  if t in ('script','style'): self.skip+=1
  if t=='a' and a.get('href'): self.links.append(a['href'])
  if t in ('p','br','div','li','h1','h2','h3','section'): self.parts.append('\n')
 def handle_endtag(self,t):
  if t in ('script','style'): self.skip=max(0,self.skip-1)
  if t in ('p','div','li','h1','h2','h3','section'): self.parts.append('\n')
 def handle_data(self,d):
  if not self.skip: self.parts.append(d)
def get(url):
 with urllib.request.urlopen(urllib.request.Request(url,headers={'User-Agent':'GAMETRACKER personal schedule reader/1.02'}),timeout=15) as r:
  raw=r.read(2_000_001)
 if len(raw)>2_000_000: raise ValueError('page too large')
 p=Page();p.feed(raw.decode('utf-8','replace'));return p,raw.decode('utf-8','replace')
def entry(kind,title,start,end,url,**kw):
 return dict(id='silver-'+hashlib.sha256((kind+'|'+title+'|'+start[:10]).encode()).hexdigest()[:20],game='silver',type=kind,title=title,start=start,end=end,url=url,source='silver-official',code='',note='',done=False,preview=False,**kw) if not kw else {**entry(kind,title,start,end,url),**kw}
D=r'(\d{4})\s*[년./-]\s*(\d{1,2})\s*[월./-]\s*(\d{1,2})\s*일?\s+(\d{1,2}):(\d{2})(?::\d{2})?'
def stamp(m): return dt.datetime(*map(int,m.groups())).isoformat(timespec='minutes')
def parse_original(text,url):
 text=text.replace('\\~','~').replace('～','~'); lines=[re.sub(r'\s+',' ',x).strip() for x in text.splitlines() if x.strip()]; out=[]
 heading=next((x for x in lines if re.search(r'「[^」]+」\s*(?:기간 한정 공연|(?:출석(?: 체크)? |로그인 |접속 )?이벤트 안내|안내)',x) and len(x)<100),None)
 if not heading:
  if 'Global Launch FAQs' in text:
   m=re.search(r'officially launch on (\d{4})/(\d{1,2})/(\d{1,2}) at (\d{1,2}):(\d{2}) \(UTC\+8\)',text)
   if m:
    a=dt.datetime(*map(int,m.groups()),tzinfo=dt.timezone(dt.timedelta(hours=8))).astimezone(KST).replace(tzinfo=None).isoformat(timespec='minutes')
    return [entry('update','1.0 버전 정식 출시',a,'',url)]
  return out
 name=re.search(r'「([^」]+)」',heading)[1]; kind='pickup' if '기간 한정 공연' in heading else 'event'
 if kind=='event' and re.search(r'상시|영구',heading):return out
 if kind=='pickup':
  m=re.search(r'한정\s*5성\s*캐릭터\s*「([^」]+)」',text)
  if not m:return out
  name=m[1]
 for i,line in enumerate(lines):
  marker=re.search(r'\[(?:오픈|이벤트)\s*기간\]',line)
  if not marker:continue
  s=st.normal(' '.join([line[marker.end():],*lines[i+1:i+3]])).strip()
  if '~' not in s:
   if not re.search('상시|영구',s):st.review('silver',name,s)
   continue
  begin,last=s.split('~',1)
  start=re.search(D,begin); end=re.search(D,last)
  launch=not start and re.search(r'서버 오픈 후|1\.0 버전 업데이트 이후',begin)
  try:
   if start:a=stamp(start)
   elif launch:a=LAUNCH
   else:st.review('silver',name,s);continue
   if end and not last[:end.start()].strip():b=stamp(end)
   elif kind=='event' and re.match(r'\s*(?:별도\s*(?:안내|공지)|추후\s*(?:안내|공지)|종료\s*(?:일|일시|시간)?\s*미정|미정)',last):
    b=''
   elif re.match(r'\s*(?:상시|영구)',last):continue
   else:st.review('silver',name,s);continue
   left=st.label(begin[start.end():]) if start else ''
   right=st.label(last[end.end():]) if b else ''
   if not b and not left:left='KST'
   a,b,note=st.korean_range('silver',a,b,left,right,fixed_start=bool(launch),context=name)
   row=entry(kind,name,a,b,url,note=note)
   if kind=='pickup':tags.notice(row,heading+' '+next((x for x in lines if m[0] in x),''))
   out.append(mark_attendance(row,heading,text));break
  except (ValueError,OverflowError):st.review('silver',name,s);continue
 return out

CHANNEL='UC2_90rY9bL2-aAK1Ttox6Pw'
ATOM={'a':'http://www.w3.org/2005/Atom','m':'http://search.yahoo.com/mrss/','yt':'http://www.youtube.com/xml/schemas/2015'}
DATE=r'(\d{4})\s*[년./-]\s*(\d{1,2})\s*[월./-]\s*(\d{1,2})\s*일?'
BROADCAST=r'(?:특별\s*방송|프리뷰\s*방송|프리뷰\s*특별\s*방송)'
def broadcast(title,text,url):
 if not re.search(BROADCAST+'|정식 출시 프리뷰',title):return []
 for line in text.splitlines():
  if not re.search(BROADCAST,line):continue
  m=re.search(DATE+r'\s+(\d{1,2}):(\d{2})\s*\((KST|UTC\+8|UTC\+9)\)',line)
  if not m:continue
  try:
   zone=dt.timezone(dt.timedelta(hours=8 if m[6]=='UTC+8' else 9))
   start=dt.datetime(*map(int,m.groups()[:5]),tzinfo=zone).astimezone(KST).replace(tzinfo=None).isoformat(timespec='minutes')
  except ValueError:continue
  v=re.search(r'(\d+\.\d+)\s*버전',title+' '+line)
  name=v[1]+' 버전 특별 방송' if v else '정식 출시 프리뷰 특별 방송' if '정식 출시' in title else title.strip()
  return [entry('broadcast',name,start,'',url,noticeUrl=url)] if url.startswith(BASE) else [entry('broadcast',name,start,'',url)]
 return []
def youtube_page_rows(raw):
 # Only explicit scheduled stream timestamps, never video publication dates.
 m=re.search(r'(?:var\s+)?ytInitialData\s*=\s*',raw)
 if not m:return []
 root,_=json.JSONDecoder().raw_decode(raw[m.end():].lstrip())
 out=[]; seen=set(); stack=[root]
 while stack:
  obj=stack.pop()
  if isinstance(obj,list):stack.extend(obj);continue
  if not isinstance(obj,dict):continue
  stack.extend(obj.values())
  vid=obj.get('videoId',''); title=obj.get('title',{}); upcoming=obj.get('upcomingEventData',{})
  if not isinstance(title,dict) or not isinstance(upcoming,dict):continue
  name=title.get('simpleText') or ''.join(x.get('text','') for x in title.get('runs',[]) if isinstance(x,dict))
  if not isinstance(vid,str) or not re.fullmatch(r'[A-Za-z0-9_-]{11}',vid) or vid in seen or not re.search(BROADCAST,name):continue
  try:start=dt.datetime.fromtimestamp(int(upcoming['startTime']),KST).replace(tzinfo=None).isoformat(timespec='minutes')
  except (ValueError,KeyError,TypeError,OverflowError,OSError):continue
  v=re.search(r'(\d+\.\d+)\s*버전',name)
  title=v[1]+' 버전 특별 방송' if v else '정식 출시 프리뷰 특별 방송' if '정식 출시' in name else name
  out.append(entry('broadcast',title,start,'','https://www.youtube.com/watch?v='+vid));seen.add(vid)
 return out

def preview_rows(text,url):
 # Explicit character, phase and date range on the same line or in one short block.
 # Image-only timetables and unlabeled date ranges are deliberately not guessed.
 if not re.search(r'예정|프리뷰|버전 일정표|픽업 일정',text):return []
 out=[]; lines=[x.strip() for x in text.splitlines() if x.strip()]
 for i,line in enumerate(lines):
  m=re.search(r'(?:한정\s*5성\s*캐릭터|픽업\s*캐릭터)\s*[:：]?\s*「([^」]+)」',line)
  if not m:continue
  # Stop before the next character's entire heading, including any tag prefix.
  part=[line]
  for following in lines[i+1:i+3]:
   if re.search(r'(?:한정\s*5성\s*캐릭터|픽업\s*캐릭터|이벤트)\s*[:：]?\s*[「『]',following):break
   part.append(following)
  block=' '.join(part); d=re.search(DATE+r'(?:\s+\d{1,2}:\d{2}(?::\d{2})?)?\s*[~～–]\s*'+DATE,block)
  if not d or not re.search(r'예정|전반|후반|1차|2차',block):continue
  try:a=dt.date(*map(int,d.groups()[:3])).isoformat(); b=dt.date(*map(int,d.groups()[3:])).isoformat()
  except ValueError:continue
  if b<a:continue
  extra={'preview':True,'note':'공식 예고 날짜 · 정확한 시간은 정식 공지 기준'}
  fragment=re.split(r'(?:한정\s*5성\s*캐릭터|픽업\s*캐릭터)',block[m.end():],1)[0]
  out.append(tags.notice(entry('pickup',m[1],a,b,url,**extra),line+' '+fragment))
 return out
class NoticeImages(HTMLParser):
 def __init__(self):super().__init__(convert_charrefs=True);self.images=[]
 def handle_starttag(self,t,attrs):
  a=dict(attrs)
  if t=='img':self.images.append((a.get('data-src') or a.get('src') or '',a.get('alt','')+' '+a.get('title','')))
def image_url(src,url):
 u=urllib.parse.urljoin(url,src);p=urllib.parse.urlparse(u)
 if p.scheme=='https' and p.hostname and not re.search(r'logo|icon|avatar|sprite|loading|qrcode|footer|header',p.path,re.I):return u
 return ''
def attach_image(row,raw,url,article_images=()):
 if row['type'] not in ('pickup','event'):return row
 p=NoticeImages();p.feed(raw); named=set(); scoped=set()
 for src,label in p.images:
  u=image_url(src,url)
  if u and src and row['title'] in label:named.add(u)
 for im in article_images:
  u=image_url(im.get('src',''),url)
  if not u or not im.get('src'):continue
  w,h=im.get('w',0),im.get('h',0)
  if row['type']=='event':
   if min(w,h)<160 or w*h<100000:continue
  elif w<500 or h<200 or not 1.25<=w/h<=3.5:continue
  if row['title'] in im.get('label',''):named.add(u)
  scoped.add(u)
 # One unambiguous wide article image may be used for a single formal schedule.
 candidates=named or (scoped if len(scoped)==1 and not row.get('preview') else set())
 if len(candidates)==1:row={**row,'image':next(iter(candidates)),'imageSource':url}
 return row

ARTICLE_IMAGES_JS=r"""() => {
 const heading=[...document.querySelectorAll('h1,h2,h3,h4')].find(e=>/기간 한정|이벤트 안내|탐정의 지령|버전 일정표|특별 방송|업데이트|패치 노트/.test(e.innerText||''));
 let root=document.querySelector('article');
 if(!root && heading){let p=heading.parentElement; for(let i=0;p&&i<6;i++,p=p.parentElement){if(p===document.body||p.querySelector('nav,footer'))break;if(p.querySelector('img') && (p.innerText||'').length>50){root=p;break;}}}
 if(!root)return [];
 const out=[];
 const walker=document.createTreeWalker(root,NodeFilter.SHOW_ELEMENT|NodeFilter.SHOW_TEXT);
 let context='';
 while(walker.nextNode()){
  const e=walker.currentNode;
  if(e.nodeType===3){
   const t=e.textContent.trim();
   if(/[「【\[]/.test(t)&&!/이벤트 기간|오픈 기간/.test(t))context=t.slice(0,100);
  }else if(e.tagName==='IMG'){
   const src=e.currentSrc||e.getAttribute('data-src')||e.src||'';
   if(src)out.push({src,label:[e.alt,e.title].filter(Boolean).join(' '),context,w:e.naturalWidth,h:e.naturalHeight});
   context='';
  }
 }
 return out.slice(0,50);
}"""

def parse(text,url,raw='',article_images=()):
 lines=[x.strip() for x in text.splitlines() if x.strip()]
 title=next((x for x in lines if re.search(BROADCAST+'|정식 출시 프리뷰',x) and len(x)<110),'')
 rows=parse_original(text,url)+broadcast(title,text,url)+preview_rows(text,url)
 # Avoid a preview replacing a formal notice in the same payload.
 formal={(r['type'],r['title'],r['start'][:10]) for r in rows if not r.get('preview')}
 return [attach_image(r,raw,url,article_images if len(rows)==1 else ()) for r in rows if not r.get('preview') or (r['type'],r['title'],r['start'][:10]) not in formal]

def notice_events(text,url,images,thumbnail,update,day):
 rows=[];hints=[]
 blocks=list(sc.sections(text))
 for name,heading,*lines in blocks:
  if not sc.allowed({'title':heading}):continue
  body='\n'.join(lines)
  body=re.sub(r'(?m)^[◆◇\s]*(?:이벤트|오픈)\s*기간\s*[:：]', '[이벤트 기간] ',body)
  part=parse_original('「'+name+'」 이벤트 안내\n'+body,url)
  matching=[im for im in images if im.get('src') and im.get('w',0)>=400 and im.get('h',0)>=160 and
            (sc.norm(name) in sc.norm(im.get('label','')) or sc.norm(name) in sc.norm(im.get('context','')))]
  pic=image_url(matching[0]['src'],url) if len(matching)==1 else ''
  kind='official-section'
  if not update and len(blocks)==1 and thumbnail:pic=thumbnail;kind='official-card'
  if pic and not part and day:hints.append(dict(name=name,image=pic,url=url,kind=kind,day=day))
  for row in part:
   if not sc.allowed(row):continue
   if pic:row.update(image=pic,imageKind=kind,imageSource=url)
   if update:row['updateSection']=True
   rows.append(row)
 return rows,hints

def merge(prior,row):
 if row.get("preview") and prior and not prior.get("preview"):return prior
 if prior and row.get('chartPending'):return prior
 if prior and row.get('updateSection') and not prior.get('chartPending') and not prior.get('updateSection') and prior.get('end'):
  if row.get('image') and not prior.get('image'):return {**prior,**{k:row[k] for k in ('image','imageKind','imageSource')}}
  return prior
 row=tags.reconcile(prior,row)
 result={**prior,**row}
 if not row.get('chartPending'):result.pop('chartPending',None)
 if not row.get('updateSection'):result.pop('updateSection',None)
 if row.get('image') and not row.get('imageKind') and prior.get('imageKind')=='character-intro':result.pop('imageKind',None)
 if prior.get('image') and (not row.get('image') or (prior.get('imageKind')=='official-card' and row.get('imageKind')!='official-card')):
  for key in ('image','imageSource','imageKind'):
   if key in prior:result[key]=prior[key]
 if '시간대 확인 필요' in row.get('note',''):
  for k in ('start','end'):
   if len(row.get(k,''))==10 and prior.get(k,'')[:10]==row[k]: result[k]=prior[k]
 return result

# The official detail API supplies the full article HTML, title, poster and date.
# Only use verified Elementa hosts; no browser is launched on successful API reads.
def official_image(src,url=BASE):
 if not src:return ''
 u=image_url(src,url)
 host=urllib.parse.urlparse(u).hostname or ''
 return u if host=='elementagames.com' or host.endswith('.elementagames.com') else ''

class DetailHTML(Page):
 def __init__(self):
  super().__init__();self.images=[];self.context=''
 def handle_starttag(self,t,attrs):
  super().handle_starttag(t,attrs)
  if t!='img' or self.skip:return
  a=dict(attrs);src=official_image(a.get('data-src') or a.get('src') or '')
  if not src:return
  def dimension(k):
   v=a.get(k,'')
   return int(v) if re.fullmatch(r'[0-9]{1,5}',v or '') else 0
  self.images.append(dict(src=src,label=' '.join((a.get('alt',''),a.get('title',''))),context=self.context,w=dimension('width'),h=dimension('height')))
  self.context=''
 def handle_data(self,data):
  super().handle_data(data)
  if not self.skip and re.search(r'[「【\[]',data) and not re.search(r'이벤트 기간|오픈 기간',data):
   self.context=data.strip()[:100]

def image_dimensions(im):
 # Read only enough of the image to identify dimensions; chart OCR still owns
 # complete downloads. Unknown sizes are never guessed.
 if im.get('w') and im.get('h'):return im
 try:
  from PIL import ImageFile
  req=urllib.request.Request(im['src'],headers={'User-Agent':'Gametracker public news reader'})
  with urllib.request.urlopen(req,timeout=6) as r:
   if not official_image(r.url):return im
   parser=ImageFile.Parser()
   for _ in range(8):
    data=r.read(16384)
    if not data:break
    parser.feed(data)
    if parser.image:
     im.update(w=parser.image.width,h=parser.image.height);break
 except (OSError,ValueError,ImportError):pass
 return im

def direct_detail(url,fetch=None):
 import subprocess
 detail_id=next(iter(discover(url)),'')
 if not detail_id:raise ValueError('missing detail id')
 api=urllib.parse.urljoin(BASE,'/server/index.php/home/news_detail')+'?'+urllib.parse.urlencode({'lang':'ko-kr','id':detail_id})
 if fetch is None:
  def fetch(u):
   return subprocess.run(['curl','-fsS','--connect-timeout','5','--max-time','12','--max-filesize','2097152',u],capture_output=True,timeout=15,check=True).stdout
 payload=json.loads(fetch(api));d=payload.get('data')
 if payload.get('code')!=0 or not isinstance(d,dict) or str(d.get('id'))!=detail_id:raise ValueError('invalid detail response')
 title=d.get('title','').strip();raw=d.get('content');day=d.get('publish_date','')
 if not title or not isinstance(raw,str) or not raw.strip():raise ValueError('empty article')
 dt.date.fromisoformat(day)
 p=DetailHTML();p.feed(raw)
 text=title+'\n'+day+'\n'+''.join(p.parts)
 if not ''.join(p.parts).strip() and not p.images:raise ValueError('empty article content')
 # Keep source order and context. No need to measure chart/preview images,
 # which have their own OCR and verification path.
 images=p.images[:50]
 if images and not re.search(r'버전\s*일정표|특별\s*방송|프리뷰',title):
  from concurrent.futures import ThreadPoolExecutor
  with ThreadPoolExecutor(max_workers=min(4,len(images))) as pool:images=list(pool.map(image_dimensions,images))
 return (url,text,raw,images),dict(title=title,date=day,thumbnail=official_image(d.get('banner_img') or d.get('cover') or ''))

def detail_pages(urls,thumbnails,metadata):
 from concurrent.futures import ThreadPoolExecutor
 failed=[]
 with ThreadPoolExecutor(max_workers=5) as pool:
  futures=[pool.submit(direct_detail,u) for u in urls]
  for url,future in zip(urls,futures):
   try:
    result,meta=future.result()
    i=next(iter(discover(url)))
    metadata[i]=meta
    if meta['thumbnail']:thumbnails[i]=meta['thumbnail']
    print('Silver detail API OK:',i,flush=True)
    yield result
   except Exception as exc:
    print('Silver detail API unavailable; browser fallback:',url,type(exc).__name__,flush=True);failed.append(url)
 if failed:
  yield from rendered_pages(failed)

def rendered_pages(urls):
 from playwright.sync_api import sync_playwright
 with sync_playwright() as pw:
  browser=pw.chromium.launch(headless=True)
  page=browser.new_page(locale='ko-KR')
  page.route('**/*',lambda route: route.abort() if route.request.resource_type in ('media','font') else route.continue_())
  observed=set()
  def response(r):
   try:
    if r.request.resource_type in ('xhr','fetch') and 'elementagames.com' in (urllib.parse.urlparse(r.url).hostname or '') and 'json' in r.headers.get('content-type',''):
     body=r.text()
     if len(body)<2_000_000: observed.update(discover(body.replace('\\/','/')))
   except Exception: pass
  page.on('response',response)
  for url in urls:
   try:
    observed.clear()
    page.goto(url,wait_until='domcontentloaded',timeout=10000)
    try: page.wait_for_function("document.body && document.body.innerText.length > 500",timeout=4000)
    except Exception: pass
    page.wait_for_timeout(250)
    raw=page.content()+' '+ ' '.join('newsDetail?id='+i for i in observed)
    if '/news?' in url or url.endswith('/news'):
     print('Silver list text:',repr(page.locator('body').inner_text(timeout=5000)[:1500]))
     print('Silver list controls:',repr(page.locator('a,button,[role=button],[onclick]').evaluate_all('(els) => els.slice(0,40).map(e => ({text:e.innerText, href:e.getAttribute("href"), onclick:e.getAttribute("onclick")}))'))[:2500])
    images=page.evaluate(ARTICLE_IMAGES_JS)
    yield url,page.locator('body').inner_text(timeout=5000),raw,images
   except Exception as exc: print('Silver browser error:',url,str(exc)[:300])
  browser.close()

def list_titles(text):
 lines=[x.strip() for x in text.splitlines() if x.strip()]
 return list(dict.fromkeys(lines[i+2] for i in range(len(lines)-2)
  if re.fullmatch(r'\d{4}-\d{2}-\d{2}',lines[i]) and lines[i+1] in ('뉴스','공지사항','이벤트')))

# Match a list thumbnail to its own heading, never to a neighbouring card.
CARD_IMAGE_JS = r"""(heading) => {
 const visible=e=>e.getBoundingClientRect().width>0 && e.getBoundingClientRect().height>0;
 const pickup=/기간 한정 공연|한정 5성 캐릭터|픽업/.test(heading.innerText||'');
 const eligible=(w,h)=>pickup?w>=180&&h>=90&&w/h>=1.15&&w/h<=3.8:w>=90&&h>=90&&w*h>=16200;
 for(let node=heading.parentElement, depth=0;node && depth<7 && node!==document.body;node=node.parentElement,depth++){
  if(node.querySelectorAll('h3').length!==1)break;
  const hits=[];
  for(const e of node.querySelectorAll('img, [style], picture source')){
   if(e.tagName==='IMG'){
    const r=e.getBoundingClientRect();
    const w=e.naturalWidth||r.width, h=e.naturalHeight||r.height;
    const src=e.currentSrc||e.getAttribute('data-src')||e.getAttribute('src');
    if(src && visible(e) && eligible(w,h))hits.push({src,w,h});
   }else if(visible(e)){
    const r=e.getBoundingClientRect();const bg=getComputedStyle(e).backgroundImage;
    const m=bg.match(/^url\(["']?(.*?)["']?\)$/);
    if(m && eligible(r.width,r.height))hits.push({src:m[1],w:r.width,h:r.height});
   }
  }
  if(hits.length){const distinct=[...new Set(hits.map(x=>x.src))];return distinct.length===1?hits[0]:null;}
 }
 return null;
}"""

def card_image(heading):
 try:
  im=heading.evaluate(CARD_IMAGE_JS,timeout=2000)
  if not im:return ''
  url=image_url(im.get('src',''),BASE)
  host=urllib.parse.urlparse(url).hostname or ''
  return url if host=='elementagames.com' or host.endswith('.elementagames.com') else ''
 except Exception:return ''

def card_banner(row,thumbnail,url):
 # A single schedule parsed from this exact notice may inherit its own card image.
 if thumbnail and row.get('type') in ('pickup','event') and not row.get('preview'):
  return {**row,'image':thumbnail,'imageSource':url,'imageKind':'official-card'}
 return row

LIST_PAGES=(('events',1),('events',2),('news',1),('latest',1),('latest',2))

def silver_list_page(category,page):
 import subprocess
 params={'lang':'ko-kr'}
 if category!='latest':params['type']=category
 params.update(page=page,size=6)
 url=urllib.parse.urljoin(BASE,'/server/index.php/home/news_list')+'?'+urllib.parse.urlencode(params)
 raw=subprocess.run(['curl','-fsS','--connect-timeout','12','--max-time','18',
   '--max-filesize','2097152',url],capture_output=True,timeout=20,check=True).stdout
 payload=json.loads(raw)
 if payload.get('code')!=0:raise ValueError('unexpected news_list response')
 return payload['data']

def direct_discovery(cache):
 from concurrent.futures import ThreadPoolExecutor
 with ThreadPoolExecutor(max_workers=5) as pool:
  pages=list(pool.map(lambda pair:silver_list_page(*pair),LIST_PAGES))
 selected={}; totals={}; seen=set()
 for (category,page),data in zip(LIST_PAGES,pages):
  total=int(data['total_page'])
  if total<1 or totals.setdefault(category,total)!=total:raise ValueError('page count changed')
  if page>total:continue
  rows=data['list']
  if int(data['current_page'])!=page or not isinstance(rows,list) or not 1<=len(rows)<=6 or (page<total and len(rows)!=6):
   raise ValueError(f'incomplete {category} page {page}')
  for item in rows:
   i=str(item['id']);title=item['title'].strip(); date=item['publish_date']
   if not re.fullmatch('[0-9]+',i) or not title or (category,i) in seen or (category!='latest' and item['category']!=category):
    raise ValueError('invalid or duplicate list card')
   seen.add((category,i))
   if str(item.get('is_draft','0'))=='1':continue
   if category!='events' and not re.search(r'픽업|공연|이벤트|버전|방송|프리뷰|출시|점검|지령|독백|업데이트|패치\s*노트',title):continue
   if i in selected:continue
   dt.date.fromisoformat(date)
   thumb=image_url(item['banner_img'],BASE)
   host=urllib.parse.urlparse(thumb).hostname or ''
   if not thumb or not (host=='elementagames.com' or host.endswith('.elementagames.com')):
    raise ValueError('missing official thumbnail '+i)
   selected[i]=(title,date,thumb)
 if not selected:raise ValueError('no matching notices')
 # Commit only after all pages validate. Never extend the detail TTL on a list hit.
 for i,(title,date,thumb) in selected.items():
  key=card_key(title,date,thumb)
  previous=cache['cards'].get(key,{})
  if previous.get('id')!=i or not fresh(previous):
   cache['details'].pop(i,None)
   cache['cards'][key]={'id':i,'title':title,'date':date,'checked':time.time()}
  for old in [k for k,v in cache['cards'].items() if k!=key and v.get('id')==i]:
   del cache['cards'][old]
 print('Silver direct listing OK: notices=',len(selected),'ids=',sorted(selected,key=int),flush=True)
 return set(selected),{i:v[2] for i,v in selected.items()}

def silver_discovery(deadline,cache):
 try:return direct_discovery(cache)
 except Exception as exc:
  print('Silver direct listing failed; browser fallback:',str(exc)[:180],flush=True)
  return click_discovery(deadline,cache)

def click_discovery(deadline=None,cache=None):
 from playwright.sync_api import sync_playwright
 found=set(); thumbnails={}; seen_titles=set(); deadline=deadline or time.monotonic()+150
 cache=cache if cache is not None else load_cache(); cards=cache["cards"]
 with sync_playwright() as pw:
  browser=pw.chromium.launch(headless=True)
  context=browser.new_context(locale='ko-KR')
  page=context.new_page()
  context.route('**/*',lambda route: route.abort() if route.request.resource_type in ('media','font') else route.continue_())
  def activate(locator):locator.evaluate('(el) => el.click()',timeout=4000)
  def select_category(category):
   # Only click the tab button, not the identical category badge inside a card.
   tab=page.locator('button').filter(has_text=re.compile(r'^\s*'+re.escape(category)+r'\s*$'))
   tab.first.wait_for(state='attached',timeout=6000)
   if tab.count()!=1:
    visible=page.locator('button:visible').filter(has_text=re.compile(r'^\s*'+re.escape(category)+r'\s*$'))
    if visible.count()!=1:raise RuntimeError('ambiguous category tab: '+category)
    tab=visible
   activate(tab.first)
  def read_titles():return list_titles(page.locator('body').inner_text(timeout=2500))
  def stable_titles(previous=None):
   last=None
   for _ in range(32):
    if time.monotonic()>=deadline:raise TimeoutError('discovery budget reached')
    current=read_titles()
    if current and current==last and (previous is None or current!=previous):return current
    last=current;page.wait_for_timeout(250)
   raise RuntimeError('list did not change or populate')
  def load(category,n):
   page.goto(BASE+'news',wait_until='domcontentloaded',timeout=8000)
   before=stable_titles()
   if category!='최신':
    select_category(category);before=stable_titles(before)
   if n>1:
    button=page.locator('button.pager').filter(has_text=re.compile('^'+str(n)+'$')).first
    if not button.count():button=page.get_by_role('button',name=str(n),exact=True).first
    if not button.count():return []
    activate(button);before=stable_titles(before)
   return before
  # Events contain the real pickup/event cover images. News and latest remain fallback sources.
  for category,limit in [('이벤트',2),('뉴스',1),('최신',2)]:
   if time.monotonic()>=deadline:
    print('Silver category unavailable:',category,'discovery budget reached',flush=True);break
   for n in range(1,limit+1):
    if time.monotonic()>=deadline:
     print('Silver category unavailable:',category,n,'discovery budget reached',flush=True);break
    try:
     titles=load(category,n)
     if not titles:break
     print('Silver category:',category,'page=',n,'titles=',len(titles),flush=True)
     dates=list_dates(page.locator('body').inner_text(timeout=2500))
     for title in titles[:6]:
      if time.monotonic()>=deadline:
       print('Silver category unavailable:',category,n,'discovery budget reached',flush=True);break
      if title in seen_titles:continue
      # Skip unrelated guidance in fallback lists, but retain actual event and broadcast notices.
      if category!='이벤트' and not re.search(r'픽업|공연|이벤트|버전|방송|프리뷰|출시|점검|지령|독백|업데이트|패치\s*노트',title):continue
      try:
       if read_titles()!=titles:
        if load(category,n)!=titles:raise RuntimeError('category list changed')
       heading=page.locator('h3').filter(has_text=re.compile('^'+re.escape(title)+'$')).last
       if not heading.count():continue
       thumb=card_image(heading)
       date=dates.get(title,'')
       key=card_key(title,date,thumb)
       record=cards.get(key,{})
       if date and fresh(record) and re.fullmatch(r'\d+',str(record.get('id',''))):
        i=str(record['id']);found.add(i);seen_titles.add(title)
        if thumb and (i not in thumbnails or category=='이벤트'):thumbnails[i]=thumb
        print('Silver card cache hit:',title,i,flush=True);continue
       previous=set(context.pages);activate(heading);target=page;hit=set()
       for _ in range(16):
        if time.monotonic()>=deadline:break
        new=[p for p in context.pages if p not in previous]
        if new:target=new[-1]
        hit=discover(target.url)
        if hit:break
        target.wait_for_timeout(250)
       if hit and urllib.parse.urlparse(target.url).hostname=='silverpalace.elementagames.com':
        found.update(hit)
        seen_titles.add(title)
        if date and len(hit)==1:
         i=next(iter(hit)); cards[key]={'id':i,'title':title,'date':date,'checked':time.time()}
         # New/changed list fingerprint or periodic card refresh forces a fresh detail.
         cache['details'].pop(i,None)
        for i in hit:
         if thumb and (i not in thumbnails or category=='이벤트'):thumbnails[i]=thumb
        print('Silver card found:',title,sorted(hit),'thumbnail=',bool(thumb),flush=True)
       else:print('Silver card no detail:',title,flush=True)
       if target is not page:target.close()
      except Exception as exc:print('Silver card failed:',title,str(exc).splitlines()[0][:120],flush=True)
    except Exception as exc:print('Silver category unavailable:',category,n,str(exc).splitlines()[0][:120],flush=True)
  browser.close()
 return found,thumbnails

def discover(raw):
 return set(re.findall(r'newsDetail(?:/)?\?id=(\d+)',raw))

# Reviewed official 1.0 timetable. Coordinates are normalized to the published
# image, not guessed from OCR. Unknown images never inherit these coordinates.
CHART_URL='https://s.elementagames.com/official/image/20261205/8077de49bfb34f8b913060a0b593fb6f.jpg'
EVENT_CHART='https://s.elementagames.com/official/image/20261211/53f5dd647beb4c31b645495a1ebdb87e.jpg'
CHART_NOTICE=BASE+'newsDetail?id=210'
BANNER_DIR=ROOT/'data'/'silver-banners'
PUBLIC_BANNERS='https://klurang.github.io/Gametracker/data/silver-banners/'
CHART_ROWS=[('신데렐라','2026-12-14','2027-01-04',(100,222,313,274)),('붉은 장미','2027-01-04','2027-01-25',(313,222,527,274)),('분젠','2027-01-25','',(528,278,743,330))]
# Character introductions are temporary pickup art only, never formal banners.
INTRO_CHANNEL='1587720679019778088'
INTRO_OFFICIAL_CHANNEL='1374243044127412234'
INTRO_INDEX=BANNER_DIR/'character-intros.json'
INTRO_KIND='character-intro'
INTRO_POST=re.compile(r'https://(?:www\.)?(?:x|twitter)\.com/SilverPalace_KO/status/(\d+)',re.I)
INTRO_TITLE=re.compile(r'캐릭터\s*소개\s*[|｜]{1,2}\s*([^\n·ㆍ•|｜<>]{1,40})\s*[·ㆍ•]',re.I)
INTRO_MEDIA={'pbs.twimg.com','cdn.discordapp.com','media.discordapp.net'}
INTRO_LIMIT=12_000_000

def intro_key(name):
 return re.sub(r'\s+','',str(name)).casefold()

def intro_index():
 try:
  d=json.loads(INTRO_INDEX.read_text(encoding='utf-8'))
  if d.get('schema')==1 and isinstance(d.get('entries'),dict):return d
 except (OSError,ValueError,AttributeError):pass
 return {'schema':1,'entries':{}}

def intro_valid(item):
 filename=item.get('file','')
 return bool(re.fullmatch(r'intro-[a-f0-9]{24}\.webp',filename) and
             INTRO_POST.fullmatch(item.get('source','')) and (BANNER_DIR/filename).is_file())

def intro_message(message):
 # Native Discord forwarding contains an immutable original message snapshot.
 # Only trust forwards directly from the configured official source channel.
 if str(message.get('channel_id'))!=INTRO_CHANNEL:return None
 ref=message.get('message_reference') or {}
 if ref.get('type')==1:
  if str(ref.get('channel_id'))!=INTRO_OFFICIAL_CHANNEL:return None
  if not re.fullmatch(r'\d+',str(ref.get('message_id',''))):return None
  snapshots=message.get('message_snapshots') or []
  if not isinstance(snapshots,list) or len(snapshots)!=1:return None
  snapshot=snapshots[0]
  if not isinstance(snapshot,dict) or not isinstance(snapshot.get('message'),dict):return None
  return snapshot['message']
 # Preserve the original official crosspost path, unchanged.
 if message.get('webhook_id') and int(message.get('flags',0))&2:return message
 return None

def intro_candidates(message):
 message=intro_message(message)
 if message is None:return
 embeds=message.get('embeds',[])
 if any(e.get('video') for e in embeds):return
 parts=[message.get('content','')]+[str(e.get(k) or '') for e in embeds for k in ('title','description','url')]
 posts=set(INTRO_POST.findall('\n'.join(parts)))
 # Never infer identity from image order or from unrelated body text.
 names={intro_key(m[1].strip(' *「」『』[]')):m[1].strip(' *「」『』[]') for part in parts for m in INTRO_TITLE.finditer(part)}
 if len(posts)!=1 or len(names)!=1:return
 images={}
 for a in message.get('attachments',[])+[e.get('image',{}) for e in embeds]:
  url=a.get('url','');u=urllib.parse.urlsplit(url)
  if u.scheme!='https' or u.hostname not in INTRO_MEDIA or not u.path.startswith(('/media/','/attachments/')):continue
  w,h=a.get('width') or 0,a.get('height') or 0
  if w and h and (w<500 or not 1.70<=w/h<=1.85):continue
  if a.get('size',0)>INTRO_LIMIT:continue
  images[(u.hostname,u.path)]=url
 if 0<len(images)<=4:yield next(iter(names.values())),next(iter(posts)),list(images.values())

def intro_art(data):
 from PIL import Image
 import io
 with Image.open(io.BytesIO(data)) as im:
  if im.width<500 or not 1.70<=im.width/im.height<=1.85 or im.width*im.height>30_000_000:return None
  out=io.BytesIO();im.convert('RGB').save(out,format='WEBP',quality=92,method=4)
  return out.getvalue(),im.width,im.height

def store_intro(index,name,post,art):
 raw,w,h=art
 key=intro_key(name);filename='intro-'+hashlib.sha256(raw).hexdigest()[:24]+'.webp'
 BANNER_DIR.mkdir(parents=True,exist_ok=True)
 dest=BANNER_DIR/filename
 if not dest.exists():
  tmp=dest.with_suffix('.tmp');tmp.write_bytes(raw);tmp.replace(dest)
 index['entries'][key]={'name':name,'file':filename,'source':'https://x.com/SilverPalace_KO/status/'+str(post),'width':w,'height':h}

def save_intros(index):
 BANNER_DIR.mkdir(parents=True,exist_ok=True)
 tmp=INTRO_INDEX.with_suffix('.tmp');tmp.write_text(json.dumps(index,ensure_ascii=False,indent=2)+'\n',encoding='utf-8');tmp.replace(INTRO_INDEX)

# Official X event notices have the event name in their text heading.
# Reuse the existing Discord request, not OCR or another browser session.
EVENT_X_TITLE=re.compile(r'^\s*[*#✦◆◇『「【]+\s*([^」』】\n]+)[」』】]\s*이벤트\s*안내(?:[\s*]|$)',re.M)
def event_x_candidates(message,events):
 message=intro_message(message)
 if message is None:return
 embeds=message.get('embeds',[])
 if any(e.get('video') for e in embeds):return
 parts=[message.get('content','')]+[str(e.get(k) or '') for e in embeds for k in ('title','description','url')]
 posts=set(INTRO_POST.findall('\n'.join(parts)))
 names={intro_key(m[1]) for part in parts for m in EVENT_X_TITLE.finditer(part)}
 if len(posts)!=1 or len(names)!=1:return
 post=next(iter(posts))
 try:day=dt.datetime.fromtimestamp(((int(post)>>22)+1288834974657)/1000,KST).date()
 except (ValueError,OverflowError,OSError):return
 rows=[]
 for row in events:
  if row.get('type')!='event' or intro_key(row.get('title','')) not in names:continue
  try:
   start=dt.date.fromisoformat(row['start'][:10])
   end=dt.date.fromisoformat(row['end'][:10]) if row.get('end') else start+dt.timedelta(days=42)
  except (ValueError,KeyError,TypeError):continue
  if start-dt.timedelta(days=30)<=day<=end:rows.append(row)
 if len(rows)!=1:return
 images={}
 for a in message.get('attachments',[])+[e.get('image',{}) for e in embeds]:
  url=a.get('url','');u=urllib.parse.urlsplit(url)
  if u.scheme!='https' or u.hostname not in INTRO_MEDIA or not u.path.startswith(('/media/','/attachments/')):continue
  w,h=a.get('width') or 0,a.get('height') or 0
  if w and h and (w<500 or not 1.70<=w/h<=1.85):continue
  if a.get('size',0)>INTRO_LIMIT:continue
  # X's default CDN rendition can be smaller than the uploaded original.
  if u.hostname=='pbs.twimg.com':
   query=dict(urllib.parse.parse_qsl(u.query));query['name']='orig'
   url=urllib.parse.urlunsplit(u._replace(query=urllib.parse.urlencode(query)))
  images[(u.hostname,u.path)]=url
 if 0<len(images)<=4:yield rows[0],post,list(images.values())

def event_x_valid(item):
 return bool(re.fullmatch(r'event-x-[a-f0-9]{24}\.webp',item.get('file','')) and
             INTRO_POST.fullmatch(item.get('source','')) and (BANNER_DIR/item['file']).is_file())

def read_discord_art(url,deadline):
 if time.monotonic()>=deadline:raise TimeoutError('image budget exhausted')
 req=urllib.request.Request(url,headers={'User-Agent':'Mozilla/5.0'})
 with urllib.request.urlopen(req,timeout=min(5,max(1,deadline-time.monotonic()))) as response:
  if urllib.parse.urlsplit(response.geturl()).hostname not in INTRO_MEDIA:raise ValueError('unexpected media host')
  data=response.read(INTRO_LIMIT+1)
 if len(data)>INTRO_LIMIT:raise ValueError('oversize Discord art')
 return intro_art(data)

def collect_event_x(message,events,deadline):
 for row,post,urls in event_x_candidates(message,events):
  prior=row.get('eventXArt',{})
  if event_x_valid(prior) and int(INTRO_POST.fullmatch(prior['source'])[1])>=int(post):continue
  found={}
  try:
   for url in urls:
    art=read_discord_art(url,deadline)
    if art:found[hashlib.sha256(art[0]).hexdigest()]=art
   if len(found)!=1:continue
   raw,w,h=next(iter(found.values()))
   filename='event-x-'+hashlib.sha256(raw).hexdigest()[:24]+'.webp'
   BANNER_DIR.mkdir(parents=True,exist_ok=True)
   dest=BANNER_DIR/filename
   if not dest.exists():
    tmp=dest.with_suffix('.tmp');tmp.write_bytes(raw);tmp.replace(dest)
   item={'file':filename,'source':'https://x.com/SilverPalace_KO/status/'+post,'width':w,'height':h}
   if prior.get('website'):item['website']=prior['website']
   row['eventXArt']=item
   print('Silver X event image:',row['title'],w,h,flush=True)
  except Exception as exc:print('Silver X event image unavailable:',row['title'],type(exc).__name__,flush=True)

def apply_event_x(events):
 for row in events:
  if row.get('type')!='event':continue
  item=row.get('eventXArt',{})
  if not item:continue
  keys=('image','imageKind','imageSource')
  # Save the fresh homepage banner so it remains the fallback.
  if row.get('image') and not row['image'].startswith(PUBLIC_BANNERS+'event-x-'):
   item['website']={k:row[k] for k in keys if k in row}
  if event_x_valid(item):
   row.update(image=PUBLIC_BANNERS+item['file'],imageSource=item['source'],imageKind='official-card')
  elif row.get('image','').startswith(PUBLIC_BANNERS+'event-x-'):
   for k in keys:row.pop(k,None)
   row.update(item.get('website',{}))

def collect_intros(index,events=()):
 token=os.getenv('DISCORD_BOT_TOKEN','').strip()
 if not token:return
 deadline=time.monotonic()+25
 request=urllib.request.Request('https://discord.com/api/v10/channels/'+INTRO_CHANNEL+'/messages?limit=100',
  headers={'Authorization':'Bot '+token,'User-Agent':'DiscordBot (https://github.com/klurang/Gametracker, 1.0)'})
 with urllib.request.urlopen(request,timeout=6) as response:messages=json.load(response)
 if not isinstance(messages,list):raise ValueError('invalid Discord messages')
 added=0
 for message in messages:
  if time.monotonic()>=deadline:break
  collect_event_x(message,events,deadline)
  for name,post,urls in intro_candidates(message):
   prior=index['entries'].get(intro_key(name),{})
   if intro_valid(prior) and int(INTRO_POST.fullmatch(prior['source'])[1])>=int(post):continue
   found={}
   try:
    for url in urls:
     art=read_discord_art(url,deadline)
     if art:found[hashlib.sha256(art[0]).hexdigest()]=art
    if len(found)==1:
     store_intro(index,name,post,next(iter(found.values())));added+=1
    elif len(found)>1:print('Silver introduction ambiguous:',name,flush=True)
   except Exception as exc:print('Silver introduction image unavailable:',name,type(exc).__name__,flush=True)
 if added:save_intros(index)
 print('Silver character introductions added:',added,flush=True)

def apply_intro_images(events,index):
 for row in events:
  if row.get('type')!='pickup':continue
  # A confirmed formal notice always supersedes an introduction.
  legacy=str(row.get('image','')).startswith(PUBLIC_BANNERS+'v10-pickup-') or row.get('imageSource')==CHART_URL
  if not row.get('preview') and row.get('image') and row.get('imageKind')!=INTRO_KIND and not legacy:continue
  for key in ('image','imageSource','imageKind'):row.pop(key,None)
  item=index['entries'].get(intro_key(row.get('title','')),{})
  if intro_valid(item):
   row.update(image=PUBLIC_BANNERS+item['file'],imageSource=item['source'],imageKind=INTRO_KIND)

def crop_banner(url,box,base_size,name):
 from PIL import Image
 import io
 dest=BANNER_DIR/(name+'.jpg')
 if not dest.exists():
  with urllib.request.urlopen(urllib.request.Request(url,headers={'User-Agent':'Mozilla/5.0'}),timeout=8) as r: data=r.read(12_000_001)
  if len(data)>12_000_000:raise ValueError('image too large')
  with Image.open(io.BytesIO(data)) as im:
   if im.size != ((1920,1200) if url==CHART_URL else (1920,1296)):raise ValueError('unexpected chart dimensions')
   x,y=im.width/base_size[0],im.height/base_size[1]
   rect=tuple(round(v*(x if i%2==0 else y)) for i,v in enumerate(box))
   BANNER_DIR.mkdir(parents=True,exist_ok=True)
   tmp=dest.with_suffix('.tmp');im.crop(rect).convert('RGB').save(tmp,format='JPEG',quality=94);tmp.replace(dest)
 return PUBLIC_BANNERS+dest.name

def reviewed_chart(events):
 # The official image explicitly marks the start of each phase; last end unknown.
 for i,(name,start,end,box) in enumerate(CHART_ROWS):
  row=entry('pickup',name,start,end,CHART_NOTICE,preview=True,note='공식 버전 일정표 · 정확한 시간은 정식 공지 기준')
  prior=tags.previous_round_item(events.values(),row) or {}
  row['pickupKind']='new'
  if prior:row['id']=prior['id']
  result=merge(prior,row)
  if result.get('preview'):result.update(url=CHART_NOTICE,note=row['note'])
  events[row['id']]=result
 for e in events.values():
  if e.get('type')=='event' and e.get('title')=='별을 줍는 밤' and e.get('start','')[:10]=='2026-12-14' and not e.get('image'):
   try:e.update(image=crop_banner(EVENT_CHART,(400,381,776,425),(1000,675),'v10-event-stars'),imageSource=EVENT_CHART)
   except Exception as exc:print('Silver chart crop unavailable: stars',str(exc)[:120],flush=True)
  if e.get('type')=='broadcast' and e.get('start','')[:10]=='2026-12-05' and '프리뷰' in e.get('title',''):
   e['url']='https://www.youtube.com/watch?v=vKlkViUQeXc'
 print('Silver reviewed 1.0 chart: 3 pickup phases; official broadcast link verified',flush=True)

def chart_text_rows(text,url):
 # Accept explicit, self-contained labelled ranges only; never infer from adjacent columns.
 out=[]
 for line in text.splitlines():
  line=re.sub(r'\s+',' ',line).strip()
  m=re.search(r'(한정\s*5성\s*캐릭터|픽업\s*캐릭터|이벤트)\s*[:：]?\s*[「『]([^」』]+)[」』]\s*(신규|복각|재등장|콜라보|컬래버레이션)?\s*[:：]?\s*'+DATE+r'\s*[~～–]\s*'+DATE,line)
  if not m:continue
  try:a=dt.date(*map(int,m.groups()[3:6]));b=dt.date(*map(int,m.groups()[6:9]))
  except ValueError:continue
  if not 0<(b-a).days<=120:continue
  kind='event' if m[1]=='이벤트' else 'pickup'
  extra={'preview':True,'note':'공식 일정표 OCR · 날짜만 등록 (시간 미확인)'}
  out.append(mark_attendance(tags.notice(entry(kind,m[2].strip(),a.isoformat(),b.isoformat(),url,**extra),line),line))
 return out

def image_schedule_rows(images,url,cache=None):
 import subprocess,tempfile
 out=[]
 cache=cache if cache is not None else load_cache()
 for im in images[:6]:
  src=im.get('src',''); host=urllib.parse.urlparse(src).hostname
  if src==CHART_URL or host!='s.elementagames.com' or not src.startswith('https://'):continue
  if 0<im.get('w',0)<700 or 0<im.get('h',0)<400:continue
  try:
   with urllib.request.urlopen(src,timeout=6) as r: data=r.read(12_000_001)
   if len(data)>12_000_000:continue
   key=hashlib.sha256(data+b'\0'+url.encode()+b'\0'+src.encode()).hexdigest()
   record=cache['ocr'].get(key,{})
   if isinstance(record.get('rows'),list) and ((record['rows'] and not record.get('review')) or fresh(record)):
    if record.get('review'):print('::warning::Silver image OCR review required',record['review'],url)
    rows=record['rows'];out.extend(rows)
    print('Silver image OCR cache hit:',len(rows),'source=',src,flush=True)
    if not rows:print('Silver image OCR review required: ambiguous layout or missing explicit dates',flush=True)
    continue
   result=sc.extract(data,src,url,entry)
   if result is not None:
    rows,review=result
    out.extend(rows)
    cache['ocr'][key]={'checked':time.time(),'rows':rows,'review':review}
    continue
   with tempfile.TemporaryDirectory() as td:
    f=Path(td)/'chart';f.write_bytes(data)
    # Require matching independently segmented OCR results before registering.
    readings=[]
    for mode in ('6','11'):
     result=subprocess.run(['tesseract',str(f),'stdout','-l','kor+eng','--psm',mode],capture_output=True,text=True,timeout=12)
     if result.returncode:raise ValueError('OCR failed')
     readings.append(chart_text_rows(result.stdout,url))
    agreed={r['id']:r for r in readings[1]}
    rows=[r for r in readings[0] if r['id'] in agreed and r==agreed[r['id']]]
    for r in rows:r['imageSource']=src
    out.extend(rows)
    cache['ocr'][key]={'checked':time.time(),'rows':rows}
    print('Silver image OCR auto accepted:',len(rows),'source=',src,flush=True)
    if not rows:print('Silver image OCR review required: ambiguous layout or missing explicit dates',flush=True)
  except Exception as exc:print('::warning::Silver image OCR unavailable:',src,str(exc)[:120],flush=True)
 return out

def official_broadcast_rows(text,url,raw=''):
 # Official article title and explicit date/time; publication date alone is never used.
 lines=[x.strip() for x in text.splitlines() if x.strip()]
 title=next((x for x in lines if re.search(BROADCAST+r'|특별\s*생방송|프리뷰\s*생방송',x) and len(x)<110),'')
 if not title:return []
 out=[]
 for line in lines:
  if not re.search(r'방송|생방송|일시|시청|진행',line):continue
  m=re.search(r'(\d{4})\s*[년./-]\s*(\d{1,2})\s*[월./-]\s*(\d{1,2})\s*일?\s*(?:\([^)]{1,3}\))?\s*(오전|오후)?\s*(\d{1,2})\s*[:시]\s*(\d{1,2})?\s*분?\s*\(?(KST|한국시간|한국 시간|UTC\s*\+\s*[89])\)?',line)
  if not m:continue
  y,mo,d,amp,h,mi,tz=m.groups();h=int(h)
  if amp:
   if not 1<=h<=12:continue
   h=h%12+(12 if amp=='오후' else 0)
  try:start=dt.datetime(int(y),int(mo),int(d),h,int(mi or 0),tzinfo=dt.timezone(dt.timedelta(hours=8 if re.sub(r'\s','',tz)=='UTC+8' else 9))).astimezone(KST).replace(tzinfo=None).isoformat(timespec='minutes')
  except ValueError:continue
  v=re.search(r'(\d+\.\d+)\s*버전',title+' '+line)
  name=v[1]+' 버전 특별 방송' if v else title
  # Keep the official notice as the source unless it contains exactly one video link.
  links=set(re.findall(r'https://(?:www\.)?youtube\.com/watch\?v=([A-Za-z0-9_-]{11})|https://youtu\.be/([A-Za-z0-9_-]{11})',raw))
  target='https://www.youtube.com/watch?v='+next(iter(links))[0] if len(links)==1 and next(iter(links))[0] else 'https://www.youtube.com/watch?v='+next(iter(links))[1] if len(links)==1 else url
  out.append(entry('broadcast',name,start,'',target,noticeUrl=url));break
 return out

def unresolved_server_clock(row):
 return '시간대 확인 필요' in row.get('note','') and bool(re.search(r'서버\s*(?:시간|시각)|server\s*time',row.get('note',''),re.I))

def main():
 started=time.monotonic()
 old=json.loads(DATA.read_text()); events={e['id']:dict(e) for e in old['events']}; ids={'258','306','282','244','230','210'}; discovered=set(); thumbnails={}; errors=0; parsed=0
 ids.update(i for row in events.values() if unresolved_server_clock(row) and row.get('source')=='silver-official' for i in discover(row.get('url','')))
 cache=load_cache(); reviewed_chart(events); hints=[]
 def stage(label):
  print(f'Silver timing {label}: {time.monotonic()-started:.1f}s elapsed',flush=True)
 def apply_rows(rows):
  nonlocal parsed
  for row in rows:
   row=dict(row)
   if row['type']=='pickup':
    prior=tags.previous_round_item(events.values(),row) or {}
   elif row['type']=='event':prior=sc.match(events.values(),row)
   else:prior=next((e for e in events.values() if e.get('type')==row['type'] and e.get('title')==row['title'] and e.get('start','')[:10]==row['start'][:10]),{})
   if prior:row['id']=prior['id']
   events[row['id']]=merge(prior,row);parsed+=1
 try:
  new_ids, thumbnails=silver_discovery(started+150,cache); discovered.update(new_ids)
 except Exception as exc:
  print('Silver discovery unavailable:',str(exc).splitlines()[0][:200]);errors+=1
 stage('listing')
 try:
  # New and changed posts first, then expired/hardcoded historical posts.
  ordered=sorted(discovered,key=int,reverse=True)+['210']+sorted(ids-discovered-{'210'},key=int,reverse=True)
  ordered=list(dict.fromkeys(ordered))[:25]; pending=[]
  for i in ordered:
   record=cache['details'].get(i,{})
   if record.get('releaseChecked') and fresh(record) and isinstance(record.get('rows'),list) and not any(unresolved_server_clock(r) for r in record['rows']) and (record.get('rows') or record.get('parserVersion')==2) and (record.get('scopedTags') or not any(r.get('type')=='pickup' and r.get('preview') for r in record['rows'])):
    hints.extend(record.get('hints',[]));apply_rows(record['rows']);print('Silver detail cache hit:',i,'rows=',len(record['rows']),flush=True)
   else:pending.append(BASE+'newsDetail?id='+i)
  metadata={}
  for url,text,raw,images in detail_pages(pending,thumbnails,metadata) if pending else ():
   if time.monotonic()-started>245:
    print('Silver detail budget reached; retaining prior records');break
   rows=parse(text,url,raw,images)
   detail_id=next(iter(discover(url)), '')
   titles=[v.get('title','') for v in cache['cards'].values() if v.get('id')==detail_id]
   meta=metadata.get(detail_id,{})
   if meta.get('title') and meta['title'] not in titles:titles.insert(0,meta['title'])
   title=next((s for s in titles if vc.kind(s)),None) or vc.heading(text)
   vc.offer('silver',title,text,url,[i.get('src','') for i in images])
   update=bool(re.search(r'업데이트|패치\s*노트|점검', ' '.join(titles) or title or '')) and not any('이벤트 안내' in t for t in titles)
   day=meta.get('date') or next((v['date'] for v in cache['cards'].values() if v.get('id')==detail_id and v.get('date')),None) or next((m[0] for m in re.finditer(r'20\d\d-\d\d-\d\d',text[:500])),None)
   sections,extra_hints=notice_events(text,url,images,thumbnails.get(detail_id),update,day)
   hints.extend(extra_hints)
   if update or len({sc.norm(r['title']) for r in sections})>1:
    rows=[r for r in rows if r['type']!='event']+sections
   else:
    rows.extend(r for r in sections if not any(x['id']==r['id'] for x in rows))
   rows=[r for r in rows if r['type']!='event' or not re.search('스토리|중대사건|개인의뢰|퀘스트',sc.norm(r['title']))]
   schedule_rows=[r for r in rows if r['type'] in ('pickup','event') and not r.get('preview')]
   if not update and len(schedule_rows)==1 and thumbnails.get(detail_id) and len({sc.norm(r['title']) for r in sections})<=1:
    original=schedule_rows[0]; rows=[card_banner(r,thumbnails[detail_id],url) if r is original else r for r in rows]
   extra=official_broadcast_rows(text,url,raw)
   rows.extend(r for r in extra if not any(x["id"]==r["id"] for x in rows))
   # If OCR is necessary, run it even if the discovery consumed time; don't cache
   # a chart whose OCR was skipped or failed. Time limits still apply.
   chart=url==CHART_NOTICE or bool(re.search(r'버전\s*일정표',text+' '+' '.join(titles)))
   if url==CHART_NOTICE and not any(im.get('src')==EVENT_CHART for im in images):
    images=[{'src':EVENT_CHART}]+list(images)
   if chart and time.monotonic()-started<210:
    rows.extend(image_schedule_rows(images,url,cache))
    if not any(r.get('chartPending') for r in rows):print('::warning::Silver image OCR review required: no limited events',url)
   if images and (rows or re.search('버전 일정표|특별 방송',text)):
    print('Silver article image candidates:',url, json.dumps(images,ensure_ascii=False)[:1800],flush=True)
   print('Silver detail:',url,'parsed=',len(rows),flush=True)
   apply_rows(rows)
   # Empty results may be cached only when the article title was verified
   # from its own list card and appears as a full line in the loaded article.
   known_titles={v.get('title') for v in cache['cards'].values() if v.get('id')==detail_id and fresh(v)}
   verified_title=bool(meta) or (bool(known_titles & {line.strip() for line in text.splitlines() if line.strip()}) and len(text)>500)
   known_chart=chart and any(r.get('chartPending') for r in rows) and not any(v.get('review') and any(r in rows for r in v['rows']) for v in cache['ocr'].values())
   expected_period=bool(re.search(r'기간 한정 공연|이벤트 안내', ' '.join(titles)) and re.search(r'\[(?:오픈|이벤트)\s*기간\]',text) and '~' in st.normal(text))
   if detail_id and ((rows or extra_hints or (verified_title and not expected_period)) and not chart or known_chart):
    cache['details'][detail_id]={'checked':time.time(),'rows':rows,'hints':extra_hints,'scopedTags':True,'releaseChecked':True,'parserVersion':2}
 except Exception as exc:
  print('Silver detail collection unavailable:',str(exc).splitlines()[0][:200]);errors+=1
 sc.enrich(events.values(),hints)
 print('Silver pending chart events:',[(e['title'],e['start']) for e in events.values() if e.get('chartPending')])
 stage('details')
 try:save_cache(cache)
 except OSError as exc:print('Silver cache write unavailable:',str(exc)[:120],flush=True)
 # Confirmed historical broadcast link; not counted as a live RSS discovery.
 for e in events.values():
  if e.get('type')=='broadcast' and e.get('title')=='정식 출시 프리뷰 특별 방송' and e.get('start','')[:10]=='2026-12-05':
   if not e.get('url'):e['url']=BASE+'newsDetail?id=230'
 print('Silver v1.21 official notice broadcast fallback enabled; OCR requires explicit matching rows',flush=True)
 print('Silver card thumbnails:',len(thumbnails),flush=True)
 print('Silver stored official card banners:',sum(e.get('imageKind')=='official-card' for e in events.values()),flush=True)
 for e in events.values():
  if e.get('imageKind')=='official-card':print('Silver official banner:',e.get('title'),e.get('imageSource'),flush=True)
 print('Silver stored broadcasts:',sum(e.get('type')=='broadcast' for e in events.values()))
 print('Silver stored preview pickups:',sum(e.get('type')=='pickup' and e.get('preview') for e in events.values()))
 print('Silver stored banner images:',sum(bool(e.get('image')) for e in events.values()))
 print(f'Silver official discovery={len(discovered)} parsed={parsed} errors={errors}; stored={len(events)}')
 if parsed==0: print('No new readable official schedule extracted; preserving prior records and reviewed chart.')
 tags.classify(events.values(),old['events'])
 intros=intro_index()
 try:collect_intros(intros,events.values())
 except Exception as exc:print('Silver Discord introductions unavailable:',type(exc).__name__,flush=True)
 apply_intro_images(events.values(),intros)
 apply_event_x(events.values())
 payload={**old,'mode':'automatic-partial','verified':dt.datetime.now(KST).isoformat(),'events':list(events.values())}
 if payload['events']!=old['events']:
  tmp=DATA.with_suffix('.tmp');tmp.write_text(json.dumps(payload,ensure_ascii=False,indent=2)+'\n');tmp.replace(DATA)
def test():
 pair='한정 5성 캐릭터 「가」 신규 전반 예정\n2027/1/4 ~ 2027/1/25\n복각 한정 5성 캐릭터 「나」 후반 예정\n2027/1/25 ~ 2027/2/15'
 assert [r['pickupKind'] for r in preview_rows(pair,BASE)]==['new','rerun']
 assert [r['title'] for r in preview_rows(pair.replace('2027/1/4 ~ 2027/1/25',''),BASE)]==['나']
 st.self_test()
 t='「개미의 복수」 기간 한정 공연 오프닝\n한정 5성 캐릭터 「신데렐라」\n◇ [오픈 기간]\n◆ 2026/12/14 12:00 ~ 2027/1/4 11:59:59 (KST)'
 assert parse(t.replace('KST','GMT +08:00'),BASE)[0]['end']=='2027-01-04T12:59'
 assert parse(t.replace('KST','서버시간'),BASE)[0]['end']=='2027-01-04T12:59'
 assert parse(t,BASE)[0]['title']=='신데렐라'
 assert parse(t.replace('KST','서버 시간'),BASE)[0]['end']=='2027-01-04T12:59'
 assert parse('「탐정의 지령」 안내\n◇ [오픈 기간]\n◆ 1.0 버전 업데이트 이후 ~ 2027/2/17 03:59:59 (서버 시간)',BASE)[0]['end']=='2027-02-17T04:59'
 assert parse('Silver Palace Global Launch FAQs\nThe game will officially launch on 2026/12/14 at 11:00 (UTC+8).',BASE)[0]['start']==LAUNCH
 assert parse('「별을 줍는 밤」 이벤트 안내\n◇ [이벤트 기간]\n◆ 1.0 버전 업데이트 이후 ~ 2027/1/25 06:59:59 (KST)',BASE)[0]['end']=='2027-01-25T06:59'
 assert list_titles('소식\n2026-12-15\n공지사항\n규정 위반 계정 제재 내역 공지\n2026-12-14\n뉴스\n탐정님께 드리는 환영 선물')==['규정 위반 계정 제재 내역 공지','탐정님께 드리는 환영 선물']
 assert broadcast('정식 출시 프리뷰','정식 출시 프리뷰 특별 방송이 2026/12/5 20:00 (KST)에 진행됩니다.',BASE)[0]['start']=='2026-12-05T20:00'
 assert not broadcast('특별 영상','특별 영상 2026/12/5 20:00 (KST)',BASE)
 r=preview_rows('버전 일정표\n한정 5성 캐릭터 「테스트」 신규 전반 예정\n2027/1/4 ~ 2027/1/25',BASE)[0]
 assert r['preview'] and r['pickupKind']=='new' and r['start']=='2027-01-04'
 assert not preview_rows('버전 일정표\n한정 5성 캐릭터 「테스트」',BASE)
 assert attach_image(r,'<img src="/banner.jpg" alt="테스트 픽업">',BASE)['image'].endswith('banner.jpg')
 assert 'image' not in attach_image(r,'<img src="/banner.jpg" alt="다른 캐릭터">',BASE)
 assert merge({**r,'preview':False},r)['preview']==False
 assert attach_image(r,'',BASE,[{'src':'/wide.jpg','w':1200,'h':600}]).get('image') is None
 formal={**r,'preview':False}
 assert attach_image(formal,'',BASE,[{'src':'/wide.jpg','w':1200,'h':600}])['image'].endswith('wide.jpg')
 assert not attach_image(formal,'',BASE,[{'src':'/a.jpg','w':1200,'h':600},{'src':'/b.jpg','w':1200,'h':600}]).get('image')
 fixture={'videoRenderer':{'videoId':'abcdefghijk','title':{'runs':[{'text':'2.0 버전 특별 방송'}]},'upcomingEventData':{'startTime':'1800000000'}}}
 assert youtube_page_rows('var ytInitialData = '+json.dumps(fixture)+';')[0]['title']=='2.0 버전 특별 방송'
 del fixture['videoRenderer']['upcomingEventData']
 assert not youtube_page_rows('var ytInitialData = '+json.dumps(fixture)+';')
 assert len(CHART_ROWS)==3 and CHART_ROWS[-1][2]==''
 assert all(0<=b[0]<b[2]<=1000 and 0<=b[1]<b[3]<=625 for _,_,_,b in CHART_ROWS)
 assert chart_text_rows('픽업 캐릭터 「테스트」 신규 2027/03/01 ~ 2027/03/21',BASE)[0]['end']=='2027-03-21'
 assert not chart_text_rows('테스트 2027/03/01 ~ 2027/03/21',BASE)
 assert not chart_text_rows('픽업 캐릭터 「테스트」 신규 2027/03/21 ~ 2027/03/01',BASE)
 assert official_broadcast_rows('1.1 버전 특별 방송 안내\n방송 일시: 2027년 2월 12일 오후 8시 30분 (KST)',BASE)[0]['start']=='2027-02-12T20:30'
 assert not official_broadcast_rows('1.1 버전 특별 방송 안내\n2027-02-12',BASE)
 assert card_banner(formal,'https://s.elementagames.com/cover.jpg',BASE)['imageKind']=='official-card'
 assert 'image' not in card_banner(r,'https://s.elementagames.com/cover.jpg',BASE)
 assert merge(card_banner(formal,'https://s.elementagames.com/cover.jpg',BASE),{**formal,'image':'https://example.com/other.jpg'})['image'].endswith('cover.jpg')
 event=entry('event','테스트','2026-12-14T12:00','',BASE)
 assert attach_image(event,'',BASE,[{'src':'/portrait.jpg','w':400,'h':1600}])['image'].endswith('portrait.jpg')
 assert parse('「테스트」 이벤트 안내\n[이벤트 기간]\n2026/12/14 12:00 ~ 별도 안내 시 (KST)',BASE)[0]['end']==''
 assert not parse('「테스트」 이벤트 안내\n[이벤트 기간]\n2026/12/14 12:00 ~ 상시',BASE)
 rows,hints=notice_events('「테스트 대회」 이벤트 안내\n[이벤트 기간]\n2027/3/1 10:00 ~ 2027/3/5 11:59 (KST)\n이벤트 「봄 축제」\n이벤트 기간: 2027/3/4 10:00 ~ 2027/3/6 11:59 (KST)',BASE,[dict(src='/spring.jpg',context='이벤트 「봄 축제」',w=900,h=500)],'ignore',True,'')
 assert len(rows)==2 and 'image' not in rows[0] and rows[1]['image'].endswith('spring.jpg')
 earlier=entry('event','봄 축제','2027-02-12','',BASE,chartPending=True)
 later=entry('event','봄 축제','2027-03-03','',BASE,chartPending=True)
 assert not sc.match([earlier],later) and sc.match([earlier,later],rows[1])==later
 updated=merge(later,dict(rows[1],id=later['id']))
 assert not updated.get('chartPending') and merge(updated,later)==updated and updated['end']=='2027-03-06T11:59'
 assert sc.date_near('0102',dt.date(2026,12,28),10)==dt.date(2027,1,2)
 assert not any(sc.allowed(mark_attendance(entry('event',n,'','',''),n)) for n in ('개막 출석','시즌 패스','중대 사건'))
 msg={'channel_id':INTRO_CHANNEL,'flags':2,'webhook_id':'1','content':'https://x.com/SilverPalace_KO/status/123\n캐릭터 소개 || 붉은 장미·댄서',
      'attachments':[{'url':'https://cdn.discordapp.com/attachments/a/portrait.jpg','width':600,'height':1200},
                     {'url':'https://cdn.discordapp.com/attachments/a/wide.jpg','width':1280,'height':720}]}
 assert list(intro_candidates(msg))==[('붉은 장미','123',['https://cdn.discordapp.com/attachments/a/wide.jpg'])]
 assert not list(intro_candidates({**msg,'content':msg['content'].replace('SilverPalace_KO','Other')}))
 assert not list(intro_candidates({**msg,'flags':0}))
 # Discord forward snapshot carries original embeds/attachments, not the outer text.
 forwarded={'channel_id':INTRO_CHANNEL,'flags':0,'type':0,
            'message_reference':{'type':1,'channel_id':INTRO_OFFICIAL_CHANNEL,'message_id':'123'},
            'message_snapshots':[{'message':{'type':0,'content':msg['content'],'attachments':msg['attachments'],'embeds':[]}}]}
 assert list(intro_candidates(forwarded))==list(intro_candidates(msg))
 assert not list(intro_candidates({**forwarded,'channel_id':'999'}))
 assert not list(intro_candidates({**forwarded,'message_reference':{**forwarded['message_reference'],'channel_id':'999'}}))
 assert not list(intro_candidates({**forwarded,'message_reference':{**forwarded['message_reference'],'type':0}}))
 assert not list(intro_candidates({**forwarded,'message_snapshots':[],'content':msg['content'],'attachments':msg['attachments']}))
 spoof={**forwarded,'content':msg['content'],'message_snapshots':[{'message':{'content':'https://x.com/Other/status/123','attachments':msg['attachments']}}]}
 assert not list(intro_candidates(spoof))

 assert intro_key('붉은 장미')==intro_key('붉은장미')
 formal={'type':'pickup','title':'분젠','preview':False,'image':'https://s.elementagames.com/banner.jpg','imageKind':'official-card'}
 preview={'type':'pickup','title':'분젠','preview':True,'image':PUBLIC_BANNERS+'v10-pickup-3.jpg','imageSource':CHART_URL}
 apply_intro_images([formal,preview],{'entries':{}})
 assert formal['imageKind']=='official-card' and not preview.get('image')
 kr='「테스트 가이드」 이벤트 안내\n「테스트 가이드」: 퀘스트 완료 시 보상 획득\n◇ [오픈 기간]\n◆ 2026년 12월 31일 04:00:00 (KST) ~ 2027년 1월 14일 03:59:59 (KST)\n◇ [참가 조건]\n◆ [어젠다] 기능 해제\n◇ [이벤트 안내]\n◆ 기간 중 퀘스트 완료 시 보상'
 assert (parse(kr,BASE)[0]['start'],parse(kr,BASE)[0]['end'])==('2026-12-31T04:00','2027-01-14T03:59')
 assert len(list(sc.sections(kr)))==1
 rr,_=notice_events(kr,BASE,[],'https://s.elementagames.com/cover.jpg',False,'2026-12-31')
 assert len(rr)==1 and rr[0]['imageKind']=='official-card'
 assert (parse(kr.replace('KST','서버 시간'),BASE)[0]['start'],parse(kr.replace('KST','서버 시간'),BASE)[0]['end'])==('2026-12-31T05:00','2027-01-14T04:59')
 assert not parse(kr.replace('KST','서버 시간'),BASE)[0]['note']
 assert unresolved_server_clock({'note':'시간대 확인 필요 · 원문 2027-01-14 03:59 (서버 시간)'})
 fixture={'code':0,'data':{'id':'123','title':'「테스트 가이드」 이벤트 안내','publish_date':'2026-12-31','content':'<p>이벤트 본문</p><p><img src="https://s.elementagames.com/a.jpg" width="640" height="360"></p>','banner_img':'https://s.elementagames.com/cover.jpg'}}
 r,meta=direct_detail(BASE+'newsDetail?id=123',lambda _:json.dumps(fixture).encode())
 assert '이벤트 본문' in r[1] and r[3][0]['w']==640 and meta['thumbnail'].endswith('cover.jpg')
 print('Silver v1.22 parser, preview, broadcast, API detail and merge fixtures OK')
if __name__=='__main__':
 if '--test' in sys.argv:test()
 else:
  print('Silver v1.21: parallel direct listing with browser fallback; 300-second safety limit',flush=True)
  signal.alarm(300)
  try:main()
  finally:signal.alarm(0)
