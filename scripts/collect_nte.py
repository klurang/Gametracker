"""Conservative NTE official notice collector. Only explicit KST ranges; preserve last data on failure."""
import json,re,hashlib,urllib.request,urllib.parse,datetime,time,sys,xml.etree.ElementTree as ET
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
    self.images.append((src,' '.join(filter(None,(a.get('alt'),a.get('title'),a.get('aria-label')))))); self.text.append('\n[IMG:'+str(len(self.images)-1)+']\n')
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
  out.append(dict(id=ident,game='nte',type=typ,title=title,start=start,end=end,url=link,code='',note='',source='nte-official',done=False,preview=False))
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
 for block in re.split(r'(?:●|◆|■)',text)[1:]:
  head=block.split('\n',1)[0].strip(); name=re.search(r'「([^」]+)」|『([^』]+)』',head)
  if not name:continue
  if re.search(r'S급\s*캐릭터',head):typ='pickup';label=r'(?:오픈|모집|픽업)\s*기간'
  elif '이벤트' in head and ('기간 한정' in head or '출석' in head):typ='event';label='이벤트 기간'
  else:continue
  match=re.search(label+r'\s*[:：]\s*([^\n]+)',block)
  if not match:continue
  pending=False
  m=R.search(match[1]);
  if not m:
   a=re.search(r'(?:(\d{4})년\s*)?(\d{1,2})월\s*(\d{1,2})일\s*(?:점검 완료 후|버전 업데이트 후|업데이트 완료 후)\s*~\s*'+D+r'\s*\(KST\)',match[1])
   if not a:continue
   y,mo,d,y2,mo2,d2,h2,mi2=a.groups(); clock=maintenance.get((int(mo),int(d)))
   if not clock:
    if typ!='pickup':continue
    h,mi=0,0; pending=True
   else:h,mi=clock
  else:y,mo,d,h,mi,y2,mo2,d2,h2,mi2=m.groups();
  y=int(y or year); y2=int(y2 or y+(int(mo2)<int(mo)))
  try:s=datetime.datetime(y,int(mo),int(d),int(h),int(mi)).isoformat(timespec='minutes');e=datetime.datetime(y2,int(mo2),int(d2),int(h2),int(mi2)).isoformat(timespec='minutes')
  except ValueError:continue
  if pending:s=s[:10]
  if e<s:continue
  n=name[1] or name[2]; ident='nte-'+hashlib.sha256((typ+'|'+n+'|'+s[:10]).encode()).hexdigest()[:20]
  entry=dict(id=ident,game='nte',type=typ,title=n,start=s,end=e,url=url,code='',note='',source='nte-official',done=False)
  if typ=='pickup':
   entry['preview']=pending
   if pending:entry['note']='점검 완료 후 시작 · 정확한 시작 시각 미확정'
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
# Supplement official web notices with the publisher's Korean YouTube Atom feed.
CHANNEL='UC0042GfGERAl0AzXR0j8TPA'
ATOM={'a':'http://www.w3.org/2005/Atom','m':'http://search.yahoo.com/mrss/','yt':'http://www.youtube.com/xml/schemas/2015'}
def entry(typ,title,start,end,url,**extra):
 ident='nte-'+hashlib.sha256((typ+'|'+title+'|'+start[:10]).encode()).hexdigest()[:20]
 return dict(id=ident,game='nte',type=typ,title=title,start=start,end=end,url=url,code='',note='',source='nte-official',done=False,**extra)
def video_entries(title,desc,url,year):
 out=[]; v=re.search(r'(\d+\.\d+)\s*버전',title)
 if not v:return out
 version=v[1]; name=re.search(r'「([^」]+)」',title[ v.end():]) or re.search(re.escape(version)+r'\s*버전[^\n]*?「([^」]+)」',desc)
 label=version+' 버전'+(' 「'+name[1]+'」' if name else '')
 if re.search(r'특별\s*방송|프리뷰\s*방송',title):
  for line in desc.splitlines():
   if not re.search(r'방송|라이브|생중계',line):continue
   m=re.search(D+r'\s*\(KST\)',line)
   if m:
    try:
     y,mo,d,h,mi=m.groups(); start=datetime.datetime(int(y or year),int(mo),int(d),int(h),int(mi)).isoformat(timespec='minutes')
     out.append(entry('broadcast',version+' 버전 특별 방송',start,'',url));break
    except ValueError:pass
 # A release date is not a confirmed maintenance time. Store date only.
 for line in desc.splitlines():
  m=re.search(re.escape(version)+r'\s*버전[^\n]{0,70}?(?:(\d{4})년\s*)?(\d{1,2})월\s*(\d{1,2})일\s*(?:정식\s*)?(?:출시|업데이트|오픈)',line)
  if m:
   try:
    y,mo,d=m.groups(); day=datetime.date(int(y or year),int(mo),int(d)).isoformat()
    e=entry('update',label,day,'',url,preview=True);e['note']='출시 예정일 · 점검 시간 미확정';out.append(e);break
   except ValueError:pass
 return out
def youtube():
 url='https://www.youtube.com/feeds/videos.xml?channel_id='+CHANNEL
 with urllib.request.urlopen(urllib.request.Request(url,headers={'User-Agent':'GAMETRACKER personal schedule reader/0.98'}),timeout=25) as r: root=ET.fromstring(r.read())
 result=[]
 for e in root.findall('a:entry',ATOM):
  if e.findtext('yt:channelId',namespaces=ATOM)!=CHANNEL:continue
  vid=e.findtext('yt:videoId',namespaces=ATOM) or ''
  if not re.fullmatch(r'[A-Za-z0-9_-]{11}',vid):continue
  published=e.findtext('a:published',namespaces=ATOM) or ''
  if not re.match(r'\d{4}-',published):continue
  result+=video_entries(e.findtext('a:title',default='',namespaces=ATOM),e.findtext('m:group/m:description',default='',namespaces=ATOM),'https://www.youtube.com/watch?v='+vid,int(published[:4]))
 return result

def youtube_fallback():
 # Limited public metadata fallback, retaining explicit schedule date rules.
 from collect_videos import full_metadata
 from concurrent.futures import ThreadPoolExecutor
 import subprocess
 candidates=[]; complete=True
 def listing(tab):
  result=subprocess.run([sys.executable,'-m','yt_dlp','--flat-playlist','--playlist-end','10','--dump-single-json','--retries','0','--extractor-retries','0','--socket-timeout','8','https://www.youtube.com/@NTE_KO/'+tab],capture_output=True,text=True,timeout=20)
  if result.returncode:raise RuntimeError(result.stderr[-250:])
  doc=json.loads(result.stdout)
  if doc.get('channel_id')!=CHANNEL:raise ValueError('Unexpected channel')
  return [x['id'] for x in doc.get('entries',[]) if x and re.fullmatch(r'[A-Za-z0-9_-]{11}',x.get('id') or '') and re.search(r'\d+\.\d+\s*버전',x.get('title') or '')][:2]
 def inspect(vid):
  m=full_metadata(vid)
  if m.get('channel_id')!=CHANNEL:raise ValueError('Unexpected video channel')
  date=m.get('upload_date') or ''
  if not re.fullmatch(r'\d{8}',date):raise ValueError('Missing verified publication date')
  return video_entries(m.get('title') or '',m.get('description') or '', 'https://www.youtube.com/watch?v='+vid,int(date[:4]))
 with ThreadPoolExecutor(max_workers=2) as pool:
  jobs=[pool.submit(listing,tab) for tab in ('videos','streams')]
  for job in jobs:
   try:candidates.extend(job.result())
   except Exception as exc:complete=False;print('NTE YouTube fallback listing:',str(exc)[:140],flush=True)
 rows=[]
 with ThreadPoolExecutor(max_workers=3) as pool:
  for job in [pool.submit(inspect,vid) for vid in dict.fromkeys(candidates)]:
   try:rows.extend(job.result())
   except Exception as exc:complete=False;print('NTE YouTube fallback detail:',str(exc)[:140],flush=True)
 if not candidates or not complete:print('YouTube unavailable: partial metadata fallback',flush=True)
 print('NTE YouTube fallback verified:',len(rows),'schedule entries',flush=True)
 return rows
def merge(merged,e):
 k=e['id']; typ=e['type']
 for oldkey,prior in list(merged.items()):
  if prior['type']!=typ:continue
  same=prior['title']==e['title'] and prior['start'][:10]==e['start'][:10]
  if typ in ('update','broadcast'):
   a=re.match(r'(\d+\.\d+) 버전',prior['title']); b=re.match(r'(\d+\.\d+) 버전',e['title']);same=bool(a and b and a[1]==b[1])
  if same or oldkey==k:
   if e.get('preview') and not prior.get('preview'):
    if e.get('image') and not prior.get('image'):prior.update(image=e['image'],imageSource=e.get('imageSource',e['url']))
    return
   k=oldkey;break
 e=dict(e,id=k); merged[k]={**merged.get(k,{}),**e}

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
 v=video_entries('이환 | 1.6 버전 PV 「인형의 아름다운 소원」','이환 1.6 버전 「인형의 아름다운 소원」 12월 23일 출시!', 'https://www.youtube.com/watch?v=example',2026);assert len(v)==1 and v[0]['start']=='2026-12-23' and v[0]['preview']
 v=video_entries('「이환」1.6 버전 프리뷰 특별 방송','「이환」1.6 버전 프리뷰 특별 방송 「인형의 아름다운 소원」이 2026년 12월 9일 20:30(KST)에 시작됩니다!', 'https://www.youtube.com/watch?v=NVOMzgo9Bl4',2026);assert len(v)==1 and v[0]['start']=='2026-12-09T20:30'
 merged={};merge(merged,v[0]);merge(merged,v[0]);assert len(merged)==1
 p=extract('◆ 신규 S급 캐릭터 『테스트』\n모집 기간：12월 23일 버전 업데이트 후 ~ 1월 13일 06:59(KST)',u);assert len(p)==1 and p[0]['start']=='2026-12-23' and p[0]['preview'] and p[0]['pickupKind']=='new'
 merged={};merge(merged,p[0]);confirmed=dict(p[0],start='2026-12-23T12:00',preview=False,note='');merge(merged,confirmed);merge(merged,p[0]);assert len(merged)==1 and next(iter(merged.values()))['start']=='2026-12-23T12:00'
 h=HTML();h.feed('<p>◆ 복각 S급 캐릭터 「테스트」</p><p>픽업 기간: 12월 23일 12:00 ~ 1월 13일 06:59(KST)</p><img data-src="https://nte.perfectworld.com/banner.png" title="테스트 배너">');p=extract(''.join(h.text),u,h.images);assert p[0]['image'].endswith('banner.png') and p[0]['pickupKind']=='rerun'
 print('official notice, date, image, YouTube, preview and merge fixtures passed');sys.exit(0)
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
 for e in extract(''.join(h.text),u,h.images)+extract_announcements(''.join(h.text),u,h.links):merge(found,e)
 time.sleep(2)
if not found:raise SystemExit('No supported date ranges found; existing data retained')
# Supplemental source failure never discards official results.
try:
 videos=youtube();print('YouTube OK:',len(videos),'supported entries')
 for e in videos:found.setdefault(e['id'],e)
except Exception as exc:
 print('NTE YouTube RSS unavailable:',type(exc).__name__,str(exc)[:200],flush=True)
 try:
  for e in youtube_fallback():found.setdefault(e['id'],e)
 except Exception as fallback:print('YouTube unavailable:',type(fallback).__name__,str(fallback)[:200],flush=True)
# Verified past broadcast, retained even if the rolling feed no longer contains it.
seed=entry('broadcast','1.6 버전 특별 방송','2026-12-09T20:30','','https://www.youtube.com/watch?v=NVOMzgo9Bl4')
found.setdefault(seed['id'],seed)
seed=entry('update','1.6 버전 「인형의 아름다운 소원」','2026-12-23','','https://www.youtube.com/channel/'+CHANNEL,preview=True);seed['note']='공식 PV 출시 예정일 · 점검 시간 미확정';found.setdefault(seed['id'],seed)
merged={e['id']:e for e in old['events']}
for e in sorted(found.values(),key=lambda e: not e.get('preview',False)):merge(merged,e)
old.update(mode='automatic',verified=datetime.datetime.now(datetime.timezone.utc).isoformat(),events=list(merged.values()))
tmp=DATA.with_suffix('.tmp');tmp.write_text(json.dumps(old,ensure_ascii=False,indent=2)+'\n');tmp.replace(DATA)
print('Parsed',len(found),'entries');print('Updates:',sum(e['type']=='update' for e in found.values()),'Broadcasts:',sum(e['type']=='broadcast' for e in found.values()))
print('Pickup preview entries:',sum(e['type']=='pickup' and bool(e.get('preview')) for e in found.values()));print('Pickup images:',sum(e['type']=='pickup' and bool(e.get('image')) for e in merged.values()))
for e in sorted(merged.values(),key=lambda e:e['start']):print('SCHEDULE',e['type'],e['title'],e['start'],'~',e['end'],'kind=',e.get('pickupKind','-'),'preview=',e.get('preview',False),'image=',bool(e.get('image')))
