"""Collect Korean official Azur Promilia notices through the public community read API."""
import datetime as dt
import hashlib
import html
import json
import re
import sys
import urllib.request
import urllib.parse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import version_calendar as vc
from event_rules import mark_attendance
import schedule_time as st
import pickup_kind as tags
from zoneinfo import ZoneInfo

BASE = 'https://azurpromilia.nexon.com'
KST = ZoneInfo('Asia/Seoul')
DATA = Path('data')
BOARDS = {'6811':'event','6808':'notice','8058':'update','6809':'chronicle'}
DATE = r'(?:(\d{4})\s*년\s*)?(\d{1,2})\s*월\s*(\d{1,2})\s*일(?:\s*\([^)]*\))?'

def read(path, default):
    try: return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError): return default

def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    tmp.replace(path)

def get(route):
    req=urllib.request.Request(BASE+'/api/community/'+route,headers={'User-Agent':'Mozilla/5.0','Accept':'application/json'})
    with urllib.request.urlopen(req,timeout=12) as r:
        return json.load(r)

def clean(s):
    return re.sub(r'\s+',' ',html.unescape(re.sub(r'<[^>]+>',' ',s or ''))).strip()

def date_match(m, year):
    return dt.date(int(m[1] or year),int(m[2]),int(m[3]))

def clock(s):
    m=re.search(r'(오전|오후)?\s*(\d{1,2})\s*시(?:\s*(\d{1,2})\s*분)?',s)
    if not m: return None
    h=int(m[2]); n=int(m[3] or 0)
    if m[1]: h=h%12+(12 if m[1]=='오후' else 0)
    if h>23 or n>59:return None
    return f'{h:02}:{n:02}'

OPEN_END = r'(?:별도\s*(?:안내|공지)(?:\s*시|\s*전|\s*까지)?|추후\s*(?:안내|공지|공개)|종료\s*(?:일|일시|시간)?\s*미정|미정|공지\s*시까지)'
PERMANENT = r'상시(?:\s*(?:진행|이벤트|개방|콘텐츠))?|영구(?:\s*개방)?|항상\s*(?:진행|개방)'

def revised_end(prefix, end_text):
    # Nexon keeps the old grey wording next to the corrected date.
    # Only inspect adjacent text or an explicitly labelled end-date correction.
    header = re.search(
        r'이벤트\s*종료\s*(?:일시|일|시간)(?:이|가|을|를)?\s*'
        r'(?:(?:변경|연장|확정)[^:：]{0,40}?(?:기존\s*[:：][^:：]{1,85}?)?)?'
        r'(?:변경(?:\s*후)?|연장(?:\s*후)?|확정)\s*[:：]\s*(?='+DATE+r')',
        prefix)
    if header:
        return prefix[header.end():]
    old = re.match(OPEN_END+r'(?:\s*까지)?\s*(?:(?:→|->|⇒)\s*)?(?:변경\s*[:：]\s*)?(?='+DATE+r')',end_text)
    return end_text[old.end():] if old else end_text

def period(body,year,update_times,allow_open=True,notes=None,context=''):
    try:
        return _period(st.normal(body),year,update_times,allow_open,notes,context)
    except (ValueError,OverflowError):
        return None

def _period(body,year,update_times,allow_open,notes,context):
    # Only a range explicitly following the event-period label.
    m=re.search(r'이벤트\s*(?:주요\s*정보\s*구분\s*내용\s*이벤트\s*)?기간\s*[:：]?\s*-?\s*('+DATE+r')(.{0,95}?)\s*[~～]\s*',body)
    if not m:return None
    left=re.match(DATE,m[1]);a=date_match(left,year)
    start_tail=m[5];end_text=body[m.end():].strip()
    if re.search(PERMANENT,start_tail) or re.match(PERMANENT,end_text):return None
    if allow_open:
        end_text=revised_end(body[:m.start()],end_text)
    end_tail=''
    bmatch=re.match(DATE,end_text)
    if bmatch:
        b=date_match(bmatch,a.year)
        if not bmatch[1] and b<a:b=b.replace(year=b.year+1)
        if b<a:return None
        end_tail=end_text[bmatch.end():]
        end_clock=st.clock(end_tail)
        if not end_clock and not allow_open:return None
        end=b.isoformat()+('T'+end_clock if end_clock else '')
    elif allow_open and re.match(OPEN_END,end_text):
        end=''
    else:return None
    start_clock=st.clock(start_tail)
    fixed=not start_clock
    label=''
    if not start_clock:
        if re.search(r'업데이트\s*(?:이후|후)',start_tail):
            start_clock=update_times.get(a.isoformat());label='버전 업데이트 후' if not start_clock else ''
        elif '정식 출시' in start_tail:label='정식 출시 후'
        elif not allow_open:return None
    start=a.isoformat()+('T'+start_clock if start_clock else '')
    start,end,note=st.korean_range('azur',start,end,st.label(start_tail) if not fixed else '',st.label(end_tail),fixed_start=fixed,context=context)
    if notes is not None and note:notes.append(note)
    return start,end,label

def row(kind,name,start,end,thread,**kw):
    tid=str(thread['threadId'])
    return dict(id='azur-'+hashlib.sha1((tid+':'+kind+':'+name).encode()).hexdigest()[:20],game='azur',type=kind,title=name,start=start,end=end,url=BASE+'/news/'+BOARDS[str(thread['boardId'])]+'/'+tid,source='azur-official',done=False,preview=False,**kw)

def official(d):
    return str(d.get('communityId'))=='621' and str(d.get('boardId')) in BOARDS and d.get('user',{}).get('isAdmin') is True and not d.get('isDelete') and not d.get('isWebHide')

def maintenance(d):
    title=d['title'];body=clean(d['content'])
    if '업데이트 서버 점검' not in title:return None
    m=re.search(DATE+r'\s*(오전|오후)?\s*\d{1,2}\s*시(?:\s*\d{1,2}\s*분)?\s*업데이트 서버 점검이 (?:조기 |정상 )?완료',body)
    if not m:return None
    year=dt.datetime.fromtimestamp(d['createDate'],KST).year
    day=date_match(m,year).isoformat();t=clock(m[0])
    return (day,t) if t else None

def version_title(d):
    title=d['title']
    # Mid-version maintenance / urgent fixes are not version releases.
    if re.search(r'임시\s*점검|긴급\s*점검|추가\s*점검|버그\s*수정|핫픽스|오류\s*수정',title):return ''
    m=re.search(r'(?:v\s*)?(\d+\.\d+(?:\.\d+)?)\s*버전.*업데이트',title,re.I)
    return m[1]+' 버전 업데이트' if m else ''

def notice_images(content):
    for tag in re.findall(r'<img\b[^>]+>',content,re.I):
        u=re.search(r'\b(?:src|data-src)=[\'"] (https://dszw1qtcnsa5e\.cloudfront\.net/[^\'"]+)[\'"]',tag,re.I|re.X)
        if not u:continue
        src=html.unescape(u[1])
        label=urllib.parse.unquote(src.rsplit('/',1)[-1])+' '+ ' '.join(re.findall(r'(?:alt|title)=["\']([^"\']+)',tag,re.I))
        if re.search(r'logo|footer|header|icon|avatar|qrcode|로고|푸터|헤더|아이콘|구분선|공통|주의사항|유의사항',label,re.I):continue
        w=re.search(r'width\s*:\s*(\d+)px|\bwidth=["\'](\d+)',tag,re.I)
        h=re.search(r'height\s*:\s*(\d+)px|\bheight=["\'](\d+)',tag,re.I)
        yield src,label,int(next(x for x in w.groups() if x)) if w else 0,int(next(x for x in h.groups() if x)) if h else 0

def choose_image(content,name,pickup,repeated=()):
    items=[]
    for src,label,w,h in notice_images(content):
        if pickup:
            if w>=600 and h and 1.65<=w/h<=1.92:return src
            continue
        if src in repeated:continue
        named=('배너' in label or 'banner' in label.lower() or re.sub(r'\s+','',name) in re.sub(r'\s+','',label))
        # No aspect-ratio restriction. Avoid small UI decorations, not tall art.
        if (w>=160 and h>=160 and w*h>=100000) or (named and not (w and h and min(w,h)<100)):
            items.append((not named,src))
    if not items:return ''
    named=list(dict.fromkeys(src for other,src in items if not other))
    if named:return named[0]
    unique=list(dict.fromkeys(src for _,src in items))
    return unique[0] if len(unique)==1 else ''

def broadcast_version(title):
    if not re.search(r'생\s*방송|특별\s*방송|프리뷰\s*방송|공식\s*방송',title,re.I):return ''
    if re.search(r'요약|총정리|다시\s*보기|방송\s*종료|당첨|하이라이트',title):return ''
    versions=set(re.findall(r'(\d+\.\d+(?:\.\d+)?)\s*버전',title))
    return next(iter(versions)) if len(versions)==1 else ''

def broadcast_id(version):
    return 'azur-'+hashlib.sha1(('version-broadcast:'+version).encode()).hexdigest()[:20]

def broadcast_notice(d):
    if not official(d):return None
    title=d['title']
    v=broadcast_version(title)
    if not v or not re.search(r'예고|안내',title) or str(d['boardId']) not in ('6808','6809','8058'):return None
    body=clean(d['content'])
    anchor=dt.datetime.fromtimestamp(d['createDate'],KST).date()
    times=set()
    for m in re.finditer(r'(?:방송\s*)?일시\s*[:：]\s*('+DATE+r')\s*',body):
        dm=re.match(DATE,m[1])
        try:
            day=date_match(dm,anchor.year)
            if not dm[1] and anchor.month==12 and day.month==1:day=day.replace(year=anchor.year+1)
            tail=body[m.end():]
            t=st.clock(tail)
            if not t or not -7<=(day-anchor).days<=60:continue
            start,_,note=st.korean_range('azur',day.isoformat()+'T'+t,'',st.label(tail))
            if not note and 'T' in start:times.add(start)
        except (ValueError,TypeError):continue
    if len(times)!=1:return None
    e=row('broadcast',v+' 버전 특별 방송',next(iter(times)),'',d)
    e.update(id=broadcast_id(v),noticeUrl=e['url'],noticePublishedAt=d['createDate'])
    return e

def detail(d,update_times,repeated=()):
    if not official(d):return None
    title=d['title'];body=clean(d['content'])
    if str(d['boardId'])!='6811':
        if (broadcast:=broadcast_notice(d)):return broadcast
        if (result:=maintenance(d)) and (v:=version_title(d)):
            day,t=result
            return row('update',v,day+'T'+t,'',d)
        return None
    if '인연 관측' in title or '당첨' in title or '도약 관측' in title:return None
    pickup='운명 관측' in title
    if not pickup and (re.search(r'상시\s*(?:이벤트|콘텐츠)|영구\s*(?:개방|이벤트)',title) or not ('[인게임]' in title or '드롭스 이벤트' in title)):return None
    notes=[]
    if not (p:=period(body,dt.datetime.fromtimestamp(d['createDate'],KST).year,update_times,allow_open=not pickup,notes=notes,context=title)):
        if '이벤트 기간' in body and not re.search(PERMANENT,body):
            st.review('azur',title,body.split('이벤트 기간',1)[1])
        return None
    start,end,label=p
    name_match=re.search(r'특별\s*5\s*성\s*캐릭터\s*「([^」]+)」',body) or re.search(r'5\s*성\s*캐릭터\s*「([^」]+)」',body)
    if pickup:
        if not name_match:return None
        name=name_match[1].strip()
    else:
        name=re.search(r'「([^」]+)」',title)
        name=name[1] if name else re.sub(r'\s*이벤트\s*안내.*$','',re.sub(r'^.*?\]\s*','',title)).strip()
        if '드롭스' in title:name='드롭스 이벤트'
        if not name:return None
    img=choose_image(d['content'],name,pickup,repeated)
    extra={'startLabel':label} if label else {}
    extra['note']=notes[0] if notes else ''
    if img:extra['image']=img
    event=row('pickup' if pickup else 'event',name,start,end,d,**extra)
    mark_attendance(event,title,body)
    if pickup:
        # Limit notice evidence to the heading and featured character wording.
        fragment=body[max(0,name_match.start()-24):name_match.end()+24]
        tags.notice(event,title+' '+fragment)
        if 'pickupKind' not in event and '첫 번째 운명 관측' in body:
            tags.notice(event,'첫 번째 운명 관측')
    # Only the image extracted from this official 운명 관측 notice qualifies.
    # A retained image or broadcast preview must never inherit its provenance.
    if pickup and img:
        event.update(imageKind='official-card',imageSource=event['url'])
    return event

def eligible(x,board):
    title=x.get('title','')
    if board=='6811':
        return '당첨' not in title and '인연 관측' not in title and '도약 관측' not in title and ('운명 관측' in title or '[인게임]' in title or '드롭스 이벤트' in title)
    if board in ('6808','6809','8058') and broadcast_version(title) and re.search(r'예고|안내',title):return True
    if board=='6809':return vc.kind(title)=='preview'
    return '업데이트 서버 점검' in title or bool(vc.kind(title))

def thumbnail_url(value):
    if not isinstance(value,str):return ''
    if not re.fullmatch(r'https://dszw1qtcnsa5e\.cloudfront\.net/community/[^?#\s]+\.(?:png|jpe?g|webp)(?:\?[^#\s]*)?',value,re.I):return ''
    return value


def board_thumbnails(wanted):
    """Use the event list's own cover, never the author portrait or a decorative img."""
    if not wanted:return {}
    import time
    found={}
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            browser=pw.chromium.launch(headless=True,timeout=10000)
            try:
                page=browser.new_page(locale='ko-KR')
                # The src is present on lazy images before they load.
                page.route('**/*',lambda route: route.abort() if route.request.resource_type in
                           ('media','font') else route.fallback())
                page.goto(BASE+'/news/event',wait_until='domcontentloaded',timeout=15000)
                link='a.board_item__link[href*="/news/event/"]'
                page.wait_for_selector(link,state='attached',timeout=10000)
                deadline=time.monotonic()+25
                for number in range(1,11):
                    cards=page.locator(link).evaluate_all("""els=>els.map(a=>[
                        a.pathname,a.querySelector('.board_item__thumb img')?.src||''
                    ])""")
                    for path,src in cards:
                        tid=path.rstrip('/').split('/')[-1]
                        if tid in wanted and thumbnail_url(src):found[tid]=src
                    if number==10 or wanted.issubset(found) or time.monotonic()>=deadline:break
                    button=page.locator('button.board_paging__page').filter(has_text=re.compile(r'^\s*'+str(number+1)+r'\s*$'))
                    if not button.count():break
                    button.first.click(timeout=3000)
                    # Pinned notices can persist on every page. Wait for a new link.
                    page.wait_for_function("""([sel,old])=>Array.from(document.querySelectorAll(sel))
                        .some(a=>!old.includes(a.pathname))""",arg=[link,[p for p,_ in cards]],timeout=5000)
            finally:
                browser.close()
    except Exception as exc:
        print('Azur thumbnail listing unavailable:',type(exc).__name__,str(exc).splitlines()[:1])
    return found


def apply_thumbnails(rows,items):
    today=dt.datetime.now(KST).date().isoformat()
    pending={}
    for e in rows.values():
        if e.get('type')!='event' or e.get('source')!='azur-official':continue
        if e.get('end') and e['end'][:10]<today:continue
        tid=e.get('url','').rsplit('/',1)[-1]
        if not tid.isdecimal() or e['url']!=BASE+'/news/event/'+tid:continue
        item=items.get(tid,{})
        # Re-check a changed listing, reuse the confirmed cover between updates.
        stamp=str(item.get('modifyDate') or item.get('updateDate') or item.get('lastModifyDate') or '')
        if e.get('imageKind')=='board-thumbnail' and thumbnail_url(e.get('image')) and e.get('thumbnailStamp','')==stamp:continue
        pending[tid]=(e,stamp)
    if not pending:return
    found=board_thumbnails(set(pending))
    for tid,(e,stamp) in pending.items():
        src=found.get(tid)
        if src:
            e.update(image=src,imageKind='board-thumbnail',thumbnailStamp=stamp)
    print('Azur event thumbnails:',len(found),'/',len(pending),'matched by notice ID')


def main():
    old=read(DATA/'azur.json',{})
    items={}
    for board in BOARDS:
        for page in range(1,3):
            try:doc=get(f'board/{board}/threads?isGroup=false&paginationType=PAGING&pageSize=50&pageNo={page}&blockSize=20&reqStr=npsnUser')
            except (OSError,ValueError):
                if board!='6809':raise
                print('Azur chronicle temporarily unavailable')
                break
            if not isinstance(doc.get('threads'),list):raise ValueError('Invalid board')
            for x in doc['threads']:
                if eligible(x,board):items[str(x['threadId'])]=x
            if page>=doc.get('totalPages',0):break
    # Revisit unresolved official events even after they leave the listing.
    pending=set()
    for e in old.get('events',[]):
        if e.get('type')!='event' or e.get('source')!='azur-official' or e.get('end'):continue
        url=e.get('url') or ''
        tid=url.rsplit('/',1)[-1]
        if tid.isdecimal() and url==BASE+'/news/event/'+tid and tid not in items:
            pending.add(tid)
    def fetch(i):
        return get('thread/'+i)
    with ThreadPoolExecutor(max_workers=4) as pool:
        docs=list(pool.map(fetch,items))
        def revisit(i):
            try:
                d=fetch(i)
                if isinstance(d,dict) and str(d.get('threadId'))==i and official(d):
                    return d
            except (OSError,ValueError) as exc:
                print('Azur unresolved notice unavailable:',i,type(exc).__name__)
            return None
        docs.extend(filter(None,pool.map(revisit,sorted(pending))))
    updates=dict(v for d in docs if official(d) and (v:=maintenance(d)))
    rows={e['id']:e for e in old.get('events',[]) if not (e['type']=='update' and e.get('source')=='azur-official' and not re.search(r'\d+\.\d+\s*버전',e['title']))}
    counts=Counter(src for d in docs for src in {im[0] for im in notice_images(d.get('content',''))})
    repeated={src for src,n in counts.items() if n>=3}
    for d in docs:
        if official(d) and vc.kind(d['title']):
            board=str(d['boardId'])
            path=BASE+'/news/'+BOARDS[board]+'/'+str(d['threadId'])
            body='\n'.join(clean(s) for s in re.split(r'</?p\b[^>]*>|<br\s*/?>',d['content'],flags=re.I))
            vc.offer('azur',d['title'],body,path,[i[0] for i in notice_images(d['content'])],dt.datetime.fromtimestamp(d['createDate'],KST).date())
        if e:=detail(d,updates,repeated):
            # Preserve a temporary crop for the same pickup when its notice is refreshed.
            previous=rows.get(e['id'],{})
            if e['type']=='broadcast' and previous.get('noticePublishedAt',0)>e.get('noticePublishedAt',0):continue
            if e['type']=='pickup':
                previous=previous or tags.previous_round_item(rows.values(),e) or {}
                if previous:
                    e=tags.reconcile(previous,e)
                    e['id']=previous['id']
            if '시간대 확인 필요' in e.get('note',''):
                for field in ('start','end'):
                    prior=previous.get(field,'')
                    if len(e[field])==10 and prior[:10]==e[field]:e[field]=prior
            if e['type']=='event' and previous:
                if previous.get('imageKind')=='board-thumbnail' and thumbnail_url(previous.get('image')):
                    e.update(image=previous['image'],imageKind='board-thumbnail',thumbnailStamp=previous.get('thumbnailStamp',''))
                if not e['end'] and previous.get('end'):
                    e['end']=previous['end']
                if e['end'] and previous.get('end')!=e['end']:
                    print('Azur event end updated:',e['title'],e['end'],'KST')
            if not e.get('image') and previous.get('image'):e['image']=previous['image']
            if previous.get('previewImage'):
                e['previewImage']=previous['previewImage']
            rows[e['id']]=e
    if not rows:raise ValueError('No verified Azur schedule rows')
    apply_thumbnails(rows,items)
    tags.classify(rows.values(),old.get('events',[]))
    result={'schema':1,'game':'azur','mode':'automatic','events':sorted(rows.values(),key=lambda e:(e['start'],e['id']))}
    write(DATA/'azur.json',result)
    print('Azur official posts:',len(docs),'verified rows:',len(rows))

def test():
    st.self_test()
    sample='이벤트 기간: 2026년 12월 17일(목) 업데이트 후 ~ 2027년 1월 5일(화) 오전 4시 59분 ✨이벤트 내용'
    assert period(sample,2026,{'2026-12-17':'11:40'})==('2026-12-17T11:40','2027-01-05T04:59','')
    assert period('이벤트 기간 - 11 월 26 일 ( 목 ) 정식 출시 이후 ~ 12 월 17 일 ( 목 ) 오전 4 시 59 분까지',2026,{})==('2026-11-26','2026-12-17T04:59','정식 출시 후')
    assert period('이벤트 기간 2026년 12월 17일 업데이트 후 ~ 별도 안내 시',2026,{})==('2026-12-17','','버전 업데이트 후')
    assert period('이벤트 기간 2026년 12월 17일 업데이트 후 ~ 상시',2026,{}) is None
    assert period('이벤트 기간 2026년 12월 17일 업데이트 후 ~ 종료일 미정',2026,{},False) is None
    assert not version_title({'title':'12월 17일 업데이트 서버 점검 안내'})
    assert version_title({'title':'1.2 버전 업데이트 서버 점검 안내'})=='1.2 버전 업데이트'
    assert not version_title({'title':'1.2 버전 업데이트 버그 수정'})
    assert choose_image('<img src="https://dszw1qtcnsa5e.cloudfront.net/banner.png" style="width:600px;height:1800px">','테스트',False).endswith('banner.png')
    base='이벤트 기간 - 11월 26일(목) 아주르 프로밀리아 정식 출시 후 ~ '
    grey='<span style="color:#bdc3c7">별도 안내 시까지</span>&nbsp;'
    new='<strong><span style="color:#2980b9">12월 17일(목) 오전 4시 59분</span></strong>'
    header='(26/12/16 추가) 이벤트 종료일이 변경되었습니다. - 기존: 별도 안내 시 - 변경: '+new+' '
    expected=('2026-11-26','2026-12-17T04:59','정식 출시 후')
    for text in (base+grey+new,header+base+grey,header+base+grey+new,header+base+'12월 16일 오전 5시','이벤트 종료일 변경: '+new+' '+base+grey):
        assert period(clean(text),2026,{})==expected
    assert period(clean(base+grey+'보상 지급일 12월 20일'),2026,{})[1]==''
    assert period(clean(base+grey+new),2026,{},False) is None
    assert period(base+'미정 → 1월 3일 오후 2시',2026,{})[1]=='2027-01-03T14:00'
    assert thumbnail_url('https://dszw1qtcnsa5e.cloudfront.net/community/20261217/a/thumb.png')
    assert not thumbnail_url('https://example.com/community/thumb.png')
    assert not thumbnail_url('https://azurpromilia-web.dn.nexoncdn.co.kr/board/deco_wumi.png')
    assert period('이벤트 기간 12월 31일 23:00 ~ 1월 1일 오전 4시 59분 (UTC+8)',2026,{})[:2]==('2027-01-01T00:00','2027-01-01T05:59')
    assert period('이벤트 기간 12월 31일 23:00 ~ 1월 1일 오전 4시 59분 (서버시간)',2026,{})[:2]==('2026-12-31','2027-01-01')
    print('Azur parser tests passed')

if __name__=='__main__':
    if '--test' in sys.argv:test()
    else:main()
