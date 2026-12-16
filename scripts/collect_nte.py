"""Conservative NTE official notice collector. Only explicit KST ranges; preserve last data on failure."""
import json,re,hashlib,urllib.request,urllib.parse,datetime,time,sys
from html.parser import HTMLParser
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]; BASE='https://nte.perfectworld.com'; DATA=ROOT/'data/nte.json'
class HTML(HTMLParser):
 def __init__(self): super().__init__(convert_charrefs=True); self.links=[]; self.text=[]; self.skip=0; self.images=[]
 def handle_starttag(self,tag,attrs):
  if tag in ('script','style'): self.skip+=1
  if tag=='img' and not self.skip:
   a=dict(attrs); src=a.get('data-src') or a.get('data-original') or a.get('src')
   if src:
    self.images.append((src,a.get('alt',''))); self.text.append('\n[IMG:'+str(len(self.images)-1)+']\n')
  if tag=='a': self.links.extend(v for k,v in attrs if k=='href' and v)
  if tag in ('p','br','div','li','h1','h2','h3'): self.text.append('\n')
 def handle_endtag(self,tag):
  if tag in ('script','style'): self.skip=max(0,self.skip-1)
  if tag in ('p','div','li','h1','h2','h3'): self.text.append('\n')
 def handle_data(self,d):
  if not self.skip:self.text.append(d)
def get(url):
 with urllib.request.urlopen(urllib.request.Request(url,headers={'User-Agent':'GAMETRACKER personal schedule reader/0.1'}),timeout=25) as r:
  h=HTML();h.feed(r.read().decode('utf-8',errors='replace'));return h
D=r'(?:(\d{4})년\s*)?(\d{1,2})월\s*(\d{1,2})일\s*(\d{1,2}):(\d{2})'
R=re.compile(D+r'\s*~\s*'+D+r'\s*\(KST\)',re.I)
def extract_announcements(text,url,links=()):
 year=int(re.search(r'/(\d{4})\d{4}/',url)[1]); out=[]
 lines=[x.strip() for x in text.splitlines() if x.strip() and not x.startswith('[IMG:')]
 def emit(typ,title,start,end='',link=url):
  ident='nte-'+hashlib.sha256((typ+'|'+title+'|'+start[:10]).encode()).hexdigest()[:20]
  out.append(dict(id=ident,game='nte',type=typ,title=title,start=start,end=end,url=link,code='',note='',source='nte-official',done=False))
 def stamp(y,m,d,h,mi):
  return datetime.datetime(int(y or year),int(m),int(d),int(h),int(mi)).isoformat(timespec='minutes')
 # Require a version-update heading, not an ordinary mid-version maintenance notice.
 heading=next((x for x in lines[:35] if re.search(r'\d+\.\d+\s*버전.*업데이트 공지',x) and len(x)<160),None)
 if heading:
  v=re.search(r'(\d+\.\d+)\s*버전(?:\s*「([^」]+)」)?',heading)
  title=v[1]+' 버전'+(' 「'+v[2]+'」' if v[2] else '')
  for line in lines:
   if '점검' not in line:continue
   m=re.search(D+r'\s*~\s*(\d{1,2}):(\d{2})\s*\(KST\)',line,re.I)
   if m:
    y,mo,d,h,mi,h2,mi2=m.groups()
    try:
     start=stamp(y,mo,d,h,mi);end=stamp(y,mo,d,h2,mi2)
     if end>start:emit('update',title,start,end);break
    except ValueError:continue
 # A broadcast requires an explicit broadcast heading and a labelled KST time.
 heading=next((x for x in lines[:35] if re.search(r'\d+\.\d+\s*버전.*(?:특별\s*방송|특별\s*프로그램|프리뷰\s*방송)',x) and len(x)<160),None)
 if heading:
  v=re.search(r'(\d+\.\d+)\s*버전',heading)
  for line in lines:
   if not re.search(r'방송|라이브|생중계',line):continue
   m=re.search(D+r'\s*\(KST\)',line,re.I)
   if not m:continue
   try:start=stamp(*m.groups())
   except ValueError:continue
   videos={urllib.parse.urljoin(url,l) for l in links if re.match(r'https://(?:www\.)?(?:youtube\.com/(?:watch\?|live/)|youtu\.be/)',l)}
   emit('broadcast',v[1]+' 버전 특별 방송',start,link=next(iter(videos)) if len(videos)==1 else url);break
 return out

def extract(text,url,images=()):
 year=int(re.search(r'/(\d{4})\d{4}/',url)[1]); result=[]
 maintenance={}
 for mo,day,hh,mm in re.findall(r'(\d{1,2})월\s*(\d{1,2})일\s*\d{1,2}:\d{2}\s*~\s*(\d{1,2}):(\d{2})\s*\(KST\)',text):
  maintenance[(int(mo),int(day))]=(int(hh),int(mm))
 for block in re.split(r'●',text)[1:]:
  head=block.split('\n',1)[0].strip(); name=re.search(r'「([^」]+)」',head)
  if not name:continue
  if 'S급 캐릭터' in head:typ='pickup';label='오픈 기간'
  elif '이벤트' in head and ('기간 한정' in head or '출석' in head):typ='event';label='이벤트 기간'
  else:continue
  match=re.search(label+r'\s*:\s*([^\n]+)',block)
  if not match:continue
  m=R.search(match[1]);
  if not m:
   a=re.search(r'(?:(\d{4})년\s*)?(\d{1,2})월\s*(\d{1,2})일\s*(?:점검 완료 후|버전 업데이트 후)\s*~\s*'+D+r'\s*\(KST\)',match[1])
   if not a:continue
   y,mo,d,y2,mo2,d2,h2,mi2=a.groups(); clock=maintenance.get((int(mo),int(d)))
   if not clock:continue
   h,mi=clock
  else:y,mo,d,h,mi,y2,mo2,d2,h2,mi2=m.groups();
  y=int(y or year); y2=int(y2 or y+(int(mo2)<int(mo)))
  try:s=datetime.datetime(y,int(mo),int(d),int(h),int(mi)).isoformat(timespec='minutes');e=datetime.datetime(y2,int(mo2),int(d2),int(h2),int(mi2)).isoformat(timespec='minutes')
  except ValueError:continue
  if e<s:continue
  n=name[1]; ident='nte-'+hashlib.sha256((typ+'|'+n+'|'+s[:10]).encode()).hexdigest()[:20]
  entry=dict(id=ident,game='nte',type=typ,title=n,start=s,end=e,url=url,code='',note='',source='nte-official',done=False)
  if typ=='pickup':
   entry['preview']=False
   if '복각' in head:entry['pickupKind']='rerun'
   elif '신규' in head:entry['pickupKind']='new'
  # Only a title-labelled image inside the same notice section is accepted.
  candidates=set()
  for idx in re.findall(r'\[IMG:(\d+)\]',block):
   src,alt=images[int(idx)]; absolute=urllib.parse.urljoin(url,src); host=urllib.parse.urlparse(absolute).hostname or ''
   if absolute.startswith('https://') and (host=='perfectworld.com' or host.endswith('.perfectworld.com')) and n in alt and re.search(r'\.(?:jpg|jpeg|png|webp)(?:\?|$)',absolute,re.I): candidates.add(absolute)
  if len(candidates)==1: entry.update(image=candidates.pop(),imageSource=url)
  result.append(entry)
 return result
if '--test' in sys.argv:
 u=BASE+'/kr/article/news/gamebroad/20261130/265302.html'
 x=extract('● 기간 한정 이벤트 「기상천외 카드 뒤집기」\n이벤트 기간: 12월 10일 06:00 ~ 12월 23일 06:59(KST)\n● 기간 한정 이벤트 「불명」\n이벤트 기간: 12월 2일 점검 완료 후 ~ 12월 23일 06:59(KST)',u)
 assert len(x)==1 and x[0]['start']=='2026-12-10T06:00'
 h=HTML();h.feed('<p>● 기간 한정 이벤트 「테스트」</p><p>이벤트 기간: 12월 10일 06:00 ~ 12월 23일 06:59(KST)</p><img src="https://nte.perfectworld.com/banner.jpg" alt="테스트 배너"><img src="https://nte.perfectworld.com/logo.png" alt="로고">')
 x=extract(''.join(h.text),u,h.images);assert len(x)==1 and x[0]['image'].endswith('banner.jpg')
 h.images[0]=('https://nte.perfectworld.com/banner.jpg','다른 이벤트');assert 'image' not in extract(''.join(h.text),u,h.images)[0]
 x=extract('● 점검 기간: 2026년 12월 23일 07:00 ~ 12:00(KST)\n● 신규 한정 S급 캐릭터 「니샤」\n오픈 기간: 12월 23일 점검 완료 후 ~ 1월 13일 06:59(KST)',u);assert len(x)==1 and x[0]['start']=='2026-12-23T12:00' and x[0]['end']=='2027-01-13T06:59' and x[0]['pickupKind']=='new' and not x[0]['preview']
 a=extract_announcements('1.6 버전 「테스트」 업데이트 공지\n12월 23일 07:00 ~ 12:00(KST)에 업데이트 점검이 진행됩니다.',u);assert len(a)==1 and a[0]['type']=='update' and a[0]['end']=='2026-12-23T12:00'
 a=extract_announcements('1.6 버전 특별 방송 예고\n방송 시간: 12월 9일 20:00(KST)',u,['https://www.youtube.com/watch?v=test']);assert len(a)==1 and a[0]['type']=='broadcast' and 'youtube' in a[0]['url']
 assert not extract_announcements('서버 점검 공지\n12월 23일 07:00 ~ 12:00(KST) 점검',u)
 print('date, maintenance, pickup kind, image, update and broadcast fixtures passed');sys.exit(0)
old=json.loads(DATA.read_text()); urls=set()
for category in ('gamenews','gamebroad','gameevent'):
 h=get(BASE+'/kr/article/news/'+category+'/index.html')
 for link in h.links:
  u=urllib.parse.urljoin(BASE+'/kr/article/news/'+category+'/index.html',link)
  if re.fullmatch(re.escape(BASE)+r'/kr/article/news/\w+/\d{8}/\d+\.html',u):urls.add(u)
 time.sleep(2)
if not urls:raise SystemExit('No official article links found; existing data retained')
found={}
for u in sorted(urls,reverse=True)[:30]:
 h=get(u)
 for e in extract(''.join(h.text),u,h.images)+extract_announcements(''.join(h.text),u,h.links):found[e['id']]=e
 time.sleep(2)
if not found:raise SystemExit('No supported date ranges found; existing data retained')
merged={e['id']:e for e in old['events']};
for k,e in found.items():
 if e['type'] in ('update','broadcast'):
  for oldkey, prior in list(merged.items()):
   if prior['type']==e['type'] and prior['title']==e['title'] and oldkey!=k:
    e['id']=oldkey;k=oldkey;break
 merged[k]={**merged.get(k,{}),**e}
old.update(mode='automatic',verified=datetime.datetime.now(datetime.timezone.utc).isoformat(),events=list(merged.values()))
DATA.write_text(json.dumps(old,ensure_ascii=False,indent=2)+'\n');print('Parsed',len(found),'entries');print('Updates:',sum(e['type']=='update' for e in found.values()),'Broadcasts:',sum(e['type']=='broadcast' for e in found.values()))
