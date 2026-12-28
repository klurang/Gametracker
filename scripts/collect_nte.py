"""Conservative NTE official notice collector. Convert Asia server ranges to KST; preserve last data on failure."""
import json,re,hashlib,urllib.request,urllib.parse,datetime,time,sys,xml.etree.ElementTree as ET
from html.parser import HTMLParser
from pathlib import Path
import version_calendar as vc
from event_rules import mark_attendance
import schedule_time as st
import pickup_kind as tags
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
  out.append(dict(id=ident,game='nte',type=typ,title=title,start=start,end=end,url=link,code='',note='',source='nte-official',done=False,preview=False,**({'noticeUrl':url} if typ=='broadcast' else {})))
 def stamp(y,m,d,h,mi):
  return datetime.datetime(int(y or year),int(m),int(d),int(h),int(mi)).isoformat(timespec='minutes')
 # Require a version-update heading, not an ordinary mid-version maintenance notice.
 heading=next((x for x in lines[:35] if re.search(r'\d+\.\d+\s*버전.*업데이트 공지',x) and len(x)<160 and not re.search(r'임시 점검|긴급 점검|핫픽스|버그 수정|오류 수정',x)),None)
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

def top_up(head):
 # Inspect the category outside the quoted title, e.g. 「활력제 충전」 기간 한정 이벤트.
 category=re.sub(r'「[^」]+」|『[^』]+』','',head)
 return bool(re.search(r'(?:충전|결제)\s*(?:(?:센터|누적|보상|혜택|한정|페이백)\s*)*이벤트',category))

def extract(text,url,images=(),year=None):
 year=year or int(re.search(r'/(\d{4})\d{4}/',url)[1]); result=[]
 maintenance={}
 for mo,day,hh,mm in re.findall(r'(\d{1,2})월\s*(\d{1,2})일\s*\d{1,2}:\d{2}\s*~\s*(\d{1,2}):(\d{2})\s*\(KST\)',text):
  maintenance[(int(mo),int(day))]=(int(hh),int(mm))
 for block in re.split(r'(?:●|◆|■)',text)[1:]:
  head=block.split('\n',1)[0].strip(); name=re.search(r'「([^」]+)」|『([^』]+)』',head)
  if not name:continue
  if re.search(r'S급\s*캐릭터',head):typ='pickup';label=r'(?:오픈|모집|픽업)\s*기간'
  elif '이벤트' in head and not re.search(r'상시|영구',head):typ='event';label='이벤트 기간'
  else:continue
  match=re.search(label+r'\s*[:：]\s*([^\n]+)',block)
  if not match:
   if typ=='pickup' or '이벤트' in head[:name.start()] or '출석 이벤트' in head:st.review('nte',name[0],block)
   continue
  value=st.normal(match[1].strip())
  if re.search(r'상시|영구',value):continue
  split=re.split(r'\s*[~～]\s*',value,maxsplit=1)
  if len(split)!=2:st.review('nte',name[0],value);continue
  first,last=split
  pending=False
  end_match=re.search(D,last)
  end_zone=st.label(last[end_match.end():]) if end_match else ''
  fixed=False
  start_match=re.search(D,first)
  if start_match:
   y,mo,d,h,mi=start_match.groups()
   tail=first[start_match.end():].strip()
   start_zone=st.label(tail)
  else:
   start_match=re.search(r'(?:(\d{4})년\s*)?(\d{1,2})월\s*(\d{1,2})일\s*(?:점검 완료 후|버전 업데이트 후|업데이트 완료 후)',first)
   if not start_match:st.review('nte',name[0],value);continue
   y,mo,d=start_match.groups();clock=maintenance.get((int(mo),int(d)))
   h,mi=clock or (0,0);pending=not clock
   fixed=True;start_zone='KST'
  y=int(y or year)
  try:
   s=datetime.datetime(y,int(mo),int(d),int(h),int(mi)).isoformat(timespec='minutes')
   if pending:s=s[:10]
   if end_match:
    y2,mo2,d2,h2,mi2=end_match.groups();y2=int(y2 or y+(int(mo2)<int(mo)))
    e=datetime.datetime(y2,int(mo2),int(d2),int(h2),int(mi2)).isoformat(timespec='minutes')
   elif typ=='event' and re.match(r'(?:별도\s*(?:안내|공지)|추후\s*(?:안내|공지)|종료\s*(?:일|일시|시간)?\s*미정|미정)',last):
    e=''
    if not start_zone:start_zone='KST'
   else:st.review('nte',name[0],value);continue
   s,e,note=st.korean_range('nte',s,e,start_zone,end_zone,fixed_start=fixed,context=name[0])
  except (ValueError,OverflowError):
   st.review('nte',name[0],value);continue
  n=name[1] or name[2]; ident='nte-'+hashlib.sha256((typ+'|'+n+'|'+s[:10]).encode()).hexdigest()[:20]
  entry=dict(id=ident,game='nte',type=typ,title=n,start=s,end=e,url=url,code='',note=note,source='nte-official',done=False)
  mark_attendance(entry,head,block)
  if typ=='event' and top_up(head):entry['topUpEvent']=True
  if pending and typ=='event':entry['startLabel']='버전 업데이트 후'
  if typ=='pickup':
   entry['preview']=pending
   if pending:entry['note']=(note+' · ' if note else '')+'점검 완료 후 시작 · 정확한 시작 시각 미확정'
   tags.notice(entry,head)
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
def merge(merged,e):
 k=e['id']; typ=e['type']
 match=tags.previous_round_item(merged.values(),e)
 for oldkey,prior in list(merged.items()):
  if prior['type']!=typ:continue
  same=prior['title']==e['title'] and prior['start'][:10]==e['start'][:10]
  if typ in ('update','broadcast'):
   a=re.match(r'(\d+\.\d+) 버전',prior['title']); b=re.match(r'(\d+\.\d+) 버전',e['title']);same=bool(a and b and a[1]==b[1])
  if same or oldkey==k or prior is match:
   if e.get('preview') and not prior.get('preview'):
    if e.get('image') and not prior.get('image'):prior.update(image=e['image'],imageSource=e.get('imageSource',e['url']))
    return
   k=oldkey;break
 if '시간대 확인 필요' in e.get('note',''):
  e=dict(e)
  for field in ('start','end'):
   prior=merged.get(k,{}).get(field,'')
   if len(e[field])==10 and prior[:10]==e[field]:e[field]=prior
 e=tags.reconcile(merged.get(k),e)
 e=dict(e,id=k); merged[k]={**merged.get(k,{}),**e}

# Korean in-game notices. Retain official click URLs and independent admin overrides.
import subprocess
from concurrent.futures import ThreadPoolExecutor
NV='https://neverless.moe'
NV_LIST=NV+'/notices?lng=ko&type=event'
EVENT_INDEX=BASE+'/kr/article/news/gameevent/index.html'

def nv_fetch(url):
    # Only fixed list, numeric notice IDs and validated image paths are requested.
    result=subprocess.run(['curl','--silent','--show-error','--fail','--proto','=https',
        '--retry','1','--connect-timeout','12','--max-time','20','--max-filesize','8388608',url],
        capture_output=True,timeout=43)
    if result.returncode:
        raise OSError(result.stderr.decode(errors='replace')[:140])
    return result.stdout

def nv_name(title):
    m=re.search(r'[「『]([^」』]+)[」』]',title)
    if m and '이벤트' in title and not re.search(r'상시|영구|특가 패키지|한정 보드|아크 연구 모집',title):
        return m[1].strip()

class NoticeLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.items={}
        self.key=None
    def handle_starttag(self,tag,attrs):
        if tag=='a':
            m=re.fullmatch(r'/notices/(\d+)(?:\?.*)?',dict(attrs).get('href') or '')
            self.key=m[1] if m else None
            self.parts=[]
    def handle_data(self,text):
        if self.key:self.parts.append(text)
    def handle_endtag(self,tag):
        if tag=='a' and self.key:
            title=nv_name(''.join(self.parts))
            if title:self.items[self.key]=title
            self.key=None

def nv_detail(page,title,today):
    head=re.search(r'<h2\b[^>]*\bid="notice-title"[^>]*>(.*?)</h2>',page,re.S)
    if not head or 'lang="ko"' not in head[0] or nv_name(head[1])!=title:
        raise ValueError('Korean title mismatch')
    h=HTML()
    h.feed(page[head.end():].split('</article>',1)[0])
    text=st.normal(''.join(h.text))
    match=re.search(r'이벤트\s*(?:일정|기간)\s*[:：]?\s*([^\n●]+)',text)
    if not match:raise ValueError('missing event dates')
    period=match[1].strip().replace('점검 종료 후','점검 완료 후')
    md=re.match(r'(?:(\d{4})년\s*)?(\d{1,2})월\s*(\d{1,2})일',period)
    if not md:raise ValueError('unsupported date')
    if not md[1]:
        days=[]
        for y in range(today.year-1,today.year+2):
            try:days.append(datetime.date(y,int(md[2]),int(md[3])))
            except ValueError:pass
        date=min(days,key=lambda d:abs(d-today))
        if abs((date-today).days)>120:raise ValueError('ambiguous year')
        period=f'{date.year}년 '+period
    rows=extract(f'● 기간 한정 이벤트 「{title}」\n이벤트 기간: {period}',EVENT_INDEX,year=int(period[:4]))
    if len(rows)!=1 or not rows[0]['end'] or '시간대 확인 필요' in rows[0]['note']:
        raise ValueError('uncertain period')
    mark_attendance(rows[0],head[1],text)
    if top_up(head[1]):rows[0]['topUpEvent']=True
    urls={urllib.parse.urljoin(NV,src) for src,_ in h.images}
    urls={url for url in urls if re.fullmatch(r'https://neverless\.moe/img/\d+/[\w.-]+\.perfectworld\.com/(?:[\w-]+/)+[\w.-]+ko\.(?:jpe?g|webp|png)',url,re.I)}
    return rows[0],next(iter(urls)) if len(urls)==1 else ''

def nv_image(data):
    from PIL import Image
    from io import BytesIO
    with Image.open(BytesIO(data)) as im:
        if im.format not in ('JPEG','WEBP','PNG') or not 200<=im.width<=8192 or not 100<=im.height<=8192:
            raise ValueError('unexpected image')
        im.load()

def neverless(merged,cache,fetch=nv_fetch,today=None):
    today=today or datetime.datetime.now(st.KST).date()
    listing=NoticeLinks()
    listing.feed(fetch(NV_LIST).decode())
    if not listing.items:raise ValueError('no Korean event links')
    stats=dict(listed=len(listing.items),cached=0,added=0,images=0,downloads=0,failed=0)
    def read(pair):
        key,title=pair
        url=NV+'/notices/'+key
        prev=cache.get(key,{})
        try:
            if prev.get('checked')==today.isoformat() and prev.get('title')==title and prev.get('image'):
                return key,prev['row'],prev['image'],True,False,None
            row,image=nv_detail(fetch(url).decode(),title,today)
            downloaded=False
            if image and prev.get('image')!=image:
                try:
                    nv_image(fetch(image))
                    downloaded=True
                except Exception as exc:
                    return key,row,'',False,False,str(exc)
            return key,row,image,False,downloaded,None if image else 'no unique Korean banner'
        except Exception as exc:
            return key,None,'',False,False,str(exc)
    current={}
    with ThreadPoolExecutor(max_workers=3) as pool:
        for key,row,image,cached,downloaded,error in pool.map(read,listing.items.items()):
            title=listing.items[key]
            if error:
                stats['failed']+=1
                print('NEVERLESS REVIEW',key,title,error)
                if key in cache:current[key]=cache[key]
            if not row:continue
            stats['cached']+=cached
            stats['downloads']+=downloaded
            if image:current[key]=dict(row=row,title=title,image=image,checked=today.isoformat())
            matches=[e for e in merged.values() if e['type']=='event' and
                     re.sub(r'\s+','',e['title'])==re.sub(r'\s+','',title) and
                     (e['start'][:10]==row['start'][:10] or e.get('neverlessId')==key or
                      (e['start'][:10]<=row['end'][:10] and (e.get('end') or e['start'])[:10]>=row['start'][:10]))]
            if len(matches)>1:
                print('NEVERLESS REVIEW ambiguous',title)
                continue
            if matches:
                e=matches[0]
                if e.get('source')!='nte-official':continue
                if row.get('attendance'):e['attendance']=True
                if row.get('topUpEvent'):e['topUpEvent']=True
                if e['url']==EVENT_INDEX and e.get('neverlessId')==key:
                    e.update(start=row['start'],end=row['end'])
                elif e['start'][:10]!=row['start'][:10]:
                    print('NEVERLESS REVIEW start mismatch',title)
                    continue
                elif (e.get('end') and e['end']!=row['end']) or (len(row['start'])==16 and row['start']!=e['start']):
                    print('NEVERLESS official dates retained',title,e['start'],e['end'])
                elif not e.get('end'):e['end']=row['end']
            else:
                e=dict(row)
                merged[e['id']]=e
                stats['added']+=1
            e['neverlessId']=key
            if image:
                e.update(image=image,imageSource=NV+'/notices/'+key)
                stats['images']+=1
                if not cached:print('NEVERLESS BANNER',title,image)
    cache.clear()
    cache.update(current)
    print('NTE NEVERLESS',stats)
    return stats

def test():
 preview=entry('pickup','테스트','2027-01-01','2027-01-20','preview',preview=True)
 formal=entry('pickup','테스트','2027-01-02T10:00','2027-01-20T06:59','formal',preview=False)
 rounds={}
 for event in (preview,formal,preview,formal):merge(rounds,event)
 assert len(rounds)==1 and rounds[preview['id']]['start']==formal['start'] and not rounds[preview['id']]['preview']
 merge(rounds,entry('pickup','테스트','2027-05-01','2027-05-20','rerun',preview=False))
 assert len(rounds)==2
 st.self_test()
 links=NoticeLinks()
 links.feed('<a href="/notices/12">한정 보드 「캐릭터」</a><a href="/notices/14">「테스트」 기간 한정 이벤트</a>')
 assert links.items=={'14':'테스트'}
 page='<article><h2 id="notice-title" lang="ko">「테스트」 기간 한정 이벤트</h2><img src="/img/1536/plist2-yhglo.perfectworld.com/notice_test5/117ko.jpg"><p>●이벤트 일정<br>12월 31일 05:00 ~ 1월 3일 05:59(서버 시간)</p></article>'
 row,img=nv_detail(page,'테스트',datetime.date(2027,1,1))
 assert row['start']=='2026-12-31T06:00' and row['end']=='2027-01-03T06:59' and img.endswith('/117ko.jpg')
 u=BASE+'/kr/article/news/gamebroad/20261130/265302.html'
 x=extract('● 기간 한정 이벤트 「기상천외 카드 뒤집기」\n이벤트 기간: 12월 10일 06:00 ~ 12월 23일 06:59(KST)\n● 기간 한정 이벤트 「불명」\n이벤트 기간: 12월 2일 점검 완료 후 ~ 12월 23일 06:59(KST)',u)
 assert len(x)==2 and x[0]['start']=='2026-12-10T06:00' and x[1]['start']=='2026-12-02'
 assert extract('● 기간 한정 이벤트 「테스트」\n이벤트 기간: 12월 10일 06:00 ~ 별도 안내 시',u)[0]['end']==''
 assert not extract('● 이벤트 「테스트」\n이벤트 기간: 12월 10일 06:00 ~ 상시',u)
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
 for name,start,end,a,b in [
  ('어획 대작전','11월 23일 05:00','12월 23일 05:59','2026-11-23T06:00','2026-12-23T06:59'),
  ('픽셀 대방출','11월 16일 05:00','11월 23일 04:59','2026-11-16T06:00','2026-11-23T05:59'),
  ('골드러시 대작전','11월 23일 05:00','12월 7일 04:59','2026-11-23T06:00','2026-12-07T05:59')]:
  row=extract(f'● 기간 한정 이벤트 「{name}」\n이벤트 기간: {start} ~ {end} (서버 시간)',u)[0]
  assert (row['start'],row['end'])==(a,b)
  merged={};merge(merged,row);merge(merged,row);assert len(merged)==1
 prefix='◆ 복각 S급 캐릭터 「테스트」\n픽업 기간: '
 for zone in ['(서버시간)','（서버 시간）','(UTC+8)','(Server Time)']:
  row=extract(prefix+'12월 31일 23:00 ~ 1월 2일 23:59 '+zone,u)[0]
  assert (row['start'],row['end'])==('2027-01-01T00:00','2027-01-03T00:59')
 row=extract(prefix+'12월 2일 12:00(KST) ~ 12월 23일 05:59 (서버 시간)',u)[0]
 assert (row['start'],row['end'])==('2026-12-02T12:00','2026-12-23T06:59')
 assert extract(prefix+'12월 2일 12:00 ~ 12월 23일 05:59 (PST)',u)[0]['end']=='2026-12-23'
 print('official notice, date, image, YouTube, preview and merge fixtures passed')
def main():
 old=json.loads(DATA.read_text()); urls=set()
 for category in ('gamenews','gamebroad','gameevent'):
  try:h=get(BASE+'/kr/article/news/'+category+'/index.html')
  except OSError as exc:
   print('NTE index unavailable',category,exc)
   continue
  for link in h.links:
   u=urllib.parse.urljoin(BASE+'/kr/article/news/'+category+'/index.html',link)
   if re.fullmatch(re.escape(BASE)+r'/kr/article/news/\w+/\d{8}/\d+\.html',u):urls.add(u)
  time.sleep(2)

 found={}
 articles=sorted(urls,key=lambda u:u.rsplit('/',2)[-2:],reverse=True)[:30]
 # Backfill the affected official notice even if it rolled off the index.
 past=BASE+'/kr/article/news/gamenews/20261109/264952.html'
 saved={(e['title'],e['start'][:10]) for e in old['events'] if e['type']=='event'}
 needed={('어획 대작전','2026-11-23'),('픽셀 대방출','2026-11-16'),('골드러시 대작전','2026-11-23')}
 if not needed.issubset(saved) and past not in articles:
  try:
   h=get(past)
   for e in extract(''.join(h.text),past,h.images):
    if e['type']=='event' and (e['title'],e['start'][:10]) in needed:merge(found,e)
  except OSError as exc:print('NTE backfill deferred:',exc)
 for u in articles:
  try:h=get(u)
  except OSError as exc:
   print('NTE article unavailable',u,exc)
   continue
  text=''.join(h.text)
  vc.offer('nte',vc.heading(text),text,u,[urllib.parse.urljoin(u,img[0]) for img in h.images],datetime.datetime.strptime(u.split('/')[-2],'%Y%m%d').date())
  for e in extract(text,u,h.images)+extract_announcements(''.join(h.text),u,h.links):merge(found,e)
  time.sleep(2)
 official_count=len(found)
 # Verified past broadcast, retained even if the rolling feed no longer contains it.
 seed=entry('broadcast','1.6 버전 특별 방송','2026-12-09T20:30','','https://www.youtube.com/watch?v=NVOMzgo9Bl4')
 if not any(e['type']=='broadcast' and e['title']==seed['title'] for e in found.values()):found.setdefault(seed['id'],seed)
 seed=entry('update','1.6 버전 「인형의 아름다운 소원」','2026-12-23','','https://www.youtube.com/channel/'+CHANNEL,preview=True);seed['note']='공식 PV 출시 예정일 · 점검 시간 미확정';found.setdefault(seed['id'],seed)
 merged={e['id']:e for e in old['events']}
 for e in sorted(found.values(),key=lambda e: not e.get('preview',False)):merge(merged,e)
 stats={}
 try:
  stats=neverless(merged,old.setdefault('neverlessCache',{}))
 except Exception as exc:
  print('NEVERLESS unavailable, keeping official data:',exc)
 if not official_count:
  if not (stats.get('images') or stats.get('added')):
   raise SystemExit('No usable NTE sources; existing data retained')
  print('NTE official feed unavailable; using Neverless events and retained schedules')
 tags.classify(merged.values(),old['events'])
 old.update(mode='automatic',verified=datetime.datetime.now(datetime.timezone.utc).isoformat(),events=list(merged.values()))
 tmp=DATA.with_suffix('.tmp');tmp.write_text(json.dumps(old,ensure_ascii=False,indent=2)+'\n');tmp.replace(DATA)
 print('Parsed',len(found),'entries');print('Updates:',sum(e['type']=='update' for e in found.values()),'Broadcasts:',sum(e['type']=='broadcast' for e in found.values()))
 print('Pickup preview entries:',sum(e['type']=='pickup' and bool(e.get('preview')) for e in found.values()));print('Pickup images:',sum(e['type']=='pickup' and bool(e.get('image')) for e in merged.values()))
 for e in sorted(merged.values(),key=lambda e:e['start']):print('SCHEDULE',e['type'],e['title'],e['start'],'~',e['end'],'kind=',e.get('pickupKind','-'),'preview=',e.get('preview',False),'image=',bool(e.get('image')))

if __name__=='__main__':
 if '--test' in sys.argv:test()
 elif '--neverless-test' in sys.argv:
  old=json.loads(DATA.read_text())
  merged={e['id']:e for e in old['events']}
  stats=neverless(merged,{})
  if not stats['images'] or stats['failed']:raise SystemExit(1)
 else:main()
