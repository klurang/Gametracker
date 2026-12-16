"""Silver Palace official notices: bounded discovery, explicit dates, retain snapshot."""
import datetime as dt, hashlib, json, re, sys, urllib.request, urllib.parse
from html.parser import HTMLParser
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]; DATA=ROOT/'data/silver.json'
BASE='https://silverpalace.elementagames.com/ko-kr/'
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
D=r'(\d{4})[./-](\d{1,2})[./-](\d{1,2})\s+(\d{1,2}):(\d{2})(?::\d{2})?'
def stamp(m): return dt.datetime(*map(int,m.groups())).isoformat(timespec='minutes')
def parse(text,url):
 text=text.replace('\\~','~').replace('～','~'); lines=[re.sub(r'\s+',' ',x).strip() for x in text.splitlines() if x.strip()]; out=[]
 heading=next((x for x in lines if re.search(r'「[^」]+」\s*(?:기간 한정 공연|이벤트 안내|안내)',x) and len(x)<100),None)
 if not heading:
  if 'Global Launch FAQs' in text:
   m=re.search(r'officially launch on (\d{4})/(\d{1,2})/(\d{1,2}) at (\d{1,2}):(\d{2}) \(UTC\+8\)',text)
   if m:
    a=dt.datetime(*map(int,m.groups()),tzinfo=dt.timezone(dt.timedelta(hours=8))).astimezone(KST).replace(tzinfo=None).isoformat(timespec='minutes')
    return [entry('update','1.0 버전 정식 출시',a,'',url)]
  return out
 name=re.search(r'「([^」]+)」',heading)[1]; kind='pickup' if '기간 한정 공연' in heading else 'event'
 if kind=='pickup':
  m=re.search(r'한정\s*5성\s*캐릭터\s*「([^」]+)」',text)
  if not m:return out
  name=m[1]
 for i,line in enumerate(lines):
  if not re.search(r'\[(?:오픈|이벤트) 기간\]',line):continue
  s=' '.join(lines[i+1:i+3]); m=re.search(D+r'\s*~\s*'+D+r'\s*\((KST|서버 시간)\)',s)
  try:
   if m:
    a=dt.datetime(*map(int,m.groups()[:5])).isoformat(timespec='minutes'); b=dt.datetime(*map(int,m.groups()[5:10])).isoformat(timespec='minutes')
   else:
    m=re.search(r'(?:서버 오픈 후|1\.0 버전 업데이트 이후)\s*~\s*'+D+r'\s*\((KST|서버 시간)\)',s)
    if not m:continue
    a=LAUNCH;b=dt.datetime(*map(int,m.groups()[:5])).isoformat(timespec='minutes')
   if b>a:
    server=m.groups()[-1]=='서버 시간'
    note=('공식 공지 종료: '+b.replace('T',' ')+' (서버 시간). 한국 서버의 정확한 시각은 게임 내 표시 기준.') if server else ''
    out.append(entry(kind,name,a[:10] if server else a,b[:10] if server else b,url,note=note));break
  except ValueError:continue
 return out

def merge(prior,row):
 result={**prior,**row}
 if '서버 시간' in row.get('note',''):
  for k in ('start','end'):
   if len(row.get(k,''))==10 and prior.get(k,'')[:10]==row[k]: result[k]=prior[k]
 return result

def rendered_pages(urls):
 from playwright.sync_api import sync_playwright
 with sync_playwright() as pw:
  browser=pw.chromium.launch(headless=True)
  page=browser.new_page(locale='ko-KR')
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
    page.goto(url,wait_until='domcontentloaded',timeout=20000)
    try: page.wait_for_function("document.body && document.body.innerText.length > 500",timeout=7000)
    except Exception: pass
    page.wait_for_timeout(1200)
    raw=page.content()+' '+ ' '.join('newsDetail?id='+i for i in observed)
    if '/news?' in url or url.endswith('/news'):
     print('Silver list text:',repr(page.locator('body').inner_text(timeout=5000)[:1500]))
     print('Silver list controls:',repr(page.locator('a,button,[role=button],[onclick]').evaluate_all('(els) => els.slice(0,40).map(e => ({text:e.innerText, href:e.getAttribute("href"), onclick:e.getAttribute("onclick")}))'))[:2500])
    yield url,page.locator('body').inner_text(timeout=5000),raw
   except Exception as exc: print('Silver browser error:',url,str(exc)[:300])
  browser.close()

def list_titles(text):
 lines=[x.strip() for x in text.splitlines() if x.strip()]
 return list(dict.fromkeys(lines[i+2] for i in range(len(lines)-2)
  if re.fullmatch(r'\d{4}-\d{2}-\d{2}',lines[i]) and lines[i+1] in ('뉴스','공지사항','이벤트')))

def click_discovery():
 from playwright.sync_api import sync_playwright
 found=set()
 with sync_playwright() as pw:
  browser=pw.chromium.launch(headless=True)
  context=browser.new_context(locale='ko-KR')
  page=context.new_page()
  def activate(locator, label):
   # The real site exposes Vue click targets rather than hyperlinks.
   # Try ordinary interaction first, then dispatch the same DOM click if
   # a loading/cookie overlay prevents pointer interaction.
   try:
    locator.click(timeout=2500)
   except Exception as exc:
    print('Silver pointer blocked:',label,str(exc)[:800])
    locator.evaluate('(el) => el.click()',timeout=4000)
    print('Silver DOM click:',label)
  def load(n):
   page.goto(BASE+'news',wait_until='domcontentloaded',timeout=20000)
   page.get_by_text('공지사항',exact=True).first.wait_for(timeout=12000)
   try:
    ok=page.get_by_role('button',name='OK',exact=True).first
    if not ok.count(): ok=page.get_by_text('OK',exact=True).first
    if ok.is_visible():activate(ok,'cookie OK')
   except Exception as exc:print('Silver cookie notice:',str(exc)[:300])
   try:page.wait_for_load_state('networkidle',timeout=5000)
   except Exception:pass
   if n>1:
    before=list_titles(page.locator('body').inner_text())
    button=page.get_by_role('button',name=str(n),exact=True).last
    if not button.count():button=page.get_by_text(str(n),exact=True).last
    activate(button,'page '+str(n))
    for _ in range(24):
     current=list_titles(page.locator('body').inner_text())
     if current and current!=before:break
     page.wait_for_timeout(250)
    else:raise RuntimeError('pagination did not change article titles')
   page.wait_for_timeout(500)
  # Recent three pages only; do not crawl the entire archive every hour.
  for n in range(1,4):
   try:
    load(n); titles=list_titles(page.locator('body').inner_text())
    print('Silver v1.10 click page:',n,'titles=',len(titles))
    for title in titles[:6]:
     try:
      load(n)
      previous=set(context.pages)
      heading=page.locator('h3').filter(has_text=re.compile('^'+re.escape(title)+'$')).last
      if not heading.count():heading=page.get_by_text(title,exact=True).last
      activate(heading,title)
      target=page
      for _ in range(24):
       new=[p for p in context.pages if p not in previous]
       if new:target=new[-1]
       hit=discover(target.url)
       if hit:break
       target.wait_for_timeout(250)
      if hit and urllib.parse.urlparse(target.url).hostname=='silverpalace.elementagames.com':
       found.update(hit);print('Silver click found:',title,sorted(hit))
      else:print('Silver click no detail:',title,target.url)
      if target is not page:target.close()
     except Exception as exc:print('Silver click failed:',title,str(exc)[:800])
   except Exception as exc:print('Silver pagination failed:',n,str(exc)[:800])
  browser.close()
 return found

def discover(raw):
 return set(re.findall(r'newsDetail(?:/)?\?id=(\d+)',raw))

def main():
 old=json.loads(DATA.read_text()); events={e['id']:e for e in old['events']}; ids={'258','306','282','244','230'}; discovered=set(); errors=0; parsed=0
 for suffix in ('news','news?id=196',''):
  try:
   p,raw=get(BASE+suffix)
   for href in p.links:
    u=urllib.parse.urljoin(BASE,href); parts=urllib.parse.urlparse(u)
    if parts.hostname=='silverpalace.elementagames.com' and parts.path.endswith('/newsDetail'):
     ident=urllib.parse.parse_qs(parts.query).get('id',[''])[0]
     if ident.isdigit():discovered.add(ident)
   discovered.update(discover(raw))
  except Exception as e:print('Silver list unavailable:',e);errors+=1
 for ident in sorted(ids|discovered,key=int,reverse=True)[:25]:
  url=BASE+'newsDetail?id='+ident
  try:
   p,_=get(url)
   for row in parse('\n'.join(p.parts),url):
    prev=next((e for e in events.values() if e.get('type')==row['type'] and e.get('title')==row['title'] and e.get('start','')[:10]==row['start'][:10]),{}); row['id']=prev.get('id',row['id']); events[row['id']]=merge(prev,row);parsed+=1
  except Exception as e:print('Silver detail unavailable:',ident,e);errors+=1
 if not discovered or parsed==0:
  try:
   for url,text,raw in rendered_pages([BASE+'news',BASE+'news?id=196']):
    found=discover(raw);discovered.update(found)
    print('Silver browser list:',url,'text=',len(text),'links=',len(found))
   try: discovered.update(click_discovery())
   except Exception as exc: print('Silver click discovery unavailable:',str(exc)[:300]);errors+=1
   for url,text,raw in rendered_pages([BASE+'newsDetail?id='+i for i in sorted(ids|discovered,key=int,reverse=True)[:25]]):
    rows=parse(text,url)
    print('Silver browser detail:',url,'text=',len(text),'parsed=',len(rows))
    if not rows: print('Silver detail sample:',repr(text[:500]))
    for row in rows:
     prior=next((e for e in events.values() if e.get('type')==row['type'] and e.get('title')==row['title'] and e.get('start','')[:10]==row['start'][:10]),{})
     if prior: row['id']=prior['id']
     events[row['id']]=merge(prior,row);parsed+=1
  except Exception as exc: print('Silver browser fallback unavailable:',str(exc)[:400]);errors+=1
 print(f'Silver official discovery={len(discovered)} parsed={parsed} errors={errors}; stored={len(events)}')
 if parsed==0: print('No readable official schedule extracted; snapshot retained. JS-rendered site may require a separate adapter.');return
 payload={**old,'mode':'automatic-partial','verified':dt.datetime.now(KST).isoformat(),'events':list(events.values())}
 if payload['events']!=old['events']:
  tmp=DATA.with_suffix('.tmp');tmp.write_text(json.dumps(payload,ensure_ascii=False,indent=2)+'\n');tmp.replace(DATA)
def test():
 t='「개미의 복수」 기간 한정 공연 오프닝\n한정 5성 캐릭터 「신데렐라」\n◇ [오픈 기간]\n◆ 2026/12/14 12:00 ~ 2027/1/4 11:59:59 (KST)'
 assert parse(t,BASE)[0]['title']=='신데렐라'
 assert parse(t.replace('KST','서버 시간'),BASE)[0]['end']=='2027-01-04'
 assert parse('「탐정의 지령」 안내\n◇ [오픈 기간]\n◆ 1.0 버전 업데이트 이후 ~ 2027/2/17 03:59:59 (서버 시간)',BASE)[0]['end']=='2027-02-17'
 assert parse('Silver Palace Global Launch FAQs\nThe game will officially launch on 2026/12/14 at 11:00 (UTC+8).',BASE)[0]['start']==LAUNCH
 assert parse('「별을 줍는 밤」 이벤트 안내\n◇ [이벤트 기간]\n◆ 1.0 버전 업데이트 이후 ~ 2027/1/25 06:59:59 (KST)',BASE)[0]['end']=='2027-01-25T06:59'
 assert list_titles('소식\n2026-12-15\n공지사항\n규정 위반 계정 제재 내역 공지\n2026-12-14\n뉴스\n탐정님께 드리는 환영 선물')==['규정 위반 계정 제재 내역 공지','탐정님께 드리는 환영 선물']
 print('Silver explicit KST, ambiguous timezone and list title tests OK')
if __name__=='__main__':
 if '--test' in sys.argv:test()
 else:main()
