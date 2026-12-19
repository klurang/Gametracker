"""Collect Korean official Azur Promilia notices through the public community read API."""
import datetime as dt
import hashlib
import html
import json
import re
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from zoneinfo import ZoneInfo

BASE = 'https://azurpromilia.nexon.com'
KST = ZoneInfo('Asia/Seoul')
DATA = Path('data')
BOARDS = {'6811':'event','6808':'notice','8058':'update'}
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

def period(body,year,update_times):
    # Only a date pair explicitly within the period section, not reward expiry or reset times.
    m=re.search(r'이벤트\s*(?:주요\s*정보\s*구분\s*내용\s*이벤트\s*)?기간\s*[:：]?\s*-?\s*('+DATE+r')(.{0,95}?)\s*[~～]\s*('+DATE+r')(.{0,65})',body)
    if not m:return None
    left=re.match(DATE,m[1]);right=re.match(DATE,m[6]);a=date_match(left,year);b=date_match(right,a.year)
    if not right[1] and b<a:b=b.replace(year=b.year+1)
    if b<a:return None
    start_tail=m[5];end_tail=m[10]
    end_match=re.match(r'\s*(?:오전|오후)?\s*\d{1,2}\s*시(?:\s*\d{1,2}\s*분)?',end_tail)
    end_clock=clock(end_match[0]) if end_match else None
    if not end_clock:return None
    start_clock=clock(start_tail)
    label=''
    if not start_clock:
        if '업데이트 후' in start_tail:
            start_clock=update_times.get(a.isoformat());label='버전 업데이트 후' if not start_clock else ''
        elif '정식 출시' in start_tail:label='정식 출시 후'
        else:return None
    return a.isoformat()+('T'+start_clock if start_clock else ''),b.isoformat()+'T'+end_clock,label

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

def detail(d,update_times):
    if not official(d):return None
    title=d['title'];body=clean(d['content'])
    if str(d['boardId'])!='6811':
        if result:=maintenance(d):
            day,t=result
            return row('update','업데이트',day+'T'+t,'',d)
        return None
    if '인연 관측' in title or '당첨' in title or '도약 관측' in title:return None
    pickup='운명 관측' in title
    if not pickup and not ('[인게임]' in title or '드롭스 이벤트' in title):return None
    if not (p:=period(body,dt.datetime.fromtimestamp(d['createDate'],KST).year,update_times)):return None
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
    # Prefer the actual 16:9 art in the body, never repeated header/footer images.
    img=''
    for tag in re.findall(r'<img\b[^>]+>',d['content'],re.I):
        u=re.search(r'\bsrc="(https://dszw1qtcnsa5e\.cloudfront\.net/[^"]+)"',tag)
        w=re.search(r'width:\s*(\d+)px',tag); h=re.search(r'height:\s*(\d+)px',tag)
        if u and w and h and 1.65<=int(w[1])/int(h[1])<=1.92 and int(w[1])>=600:
            img=html.unescape(u[1]);break
    extra={'startLabel':label} if label else {}
    if img:extra['image']=img
    if pickup:
        if re.search(r'복각|재등장',title):extra['pickupKind']='rerun'
        elif '첫 번째 운명 관측' in body:extra['pickupKind']='new'
        # Announcement banners are temporary, not date-free reusable official art.
        extra['imageKind']='preview'
    return row('pickup' if pickup else 'event',name,start,end,d,**extra)

def eligible(x,board):
    title=x.get('title','')
    if board=='6811':
        return '당첨' not in title and '인연 관측' not in title and '도약 관측' not in title and ('운명 관측' in title or '[인게임]' in title or '드롭스 이벤트' in title) and '별도 안내' not in title
    return '업데이트 서버 점검' in title

def main():
    old=read(DATA/'azur.json',{})
    items={}
    for board in BOARDS:
        for page in range(1,3):
            doc=get(f'board/{board}/threads?isGroup=false&paginationType=PAGING&pageSize=50&pageNo={page}&blockSize=20&reqStr=npsnUser')
            if not isinstance(doc.get('threads'),list):raise ValueError('Invalid board')
            for x in doc['threads']:
                if eligible(x,board):items[str(x['threadId'])]=x
            if page>=doc.get('totalPages',0):break
    def fetch(i):
        return get('thread/'+i)
    with ThreadPoolExecutor(max_workers=4) as pool:
        docs=list(pool.map(fetch,items))
    updates=dict(v for d in docs if official(d) and (v:=maintenance(d)))
    rows={e['id']:e for e in old.get('events',[])}
    for d in docs:
        if e:=detail(d,updates):
            # Preserve a temporary crop for the same pickup when its notice is refreshed.
            previous=rows.get(e['id'],{})
            if not e.get('image') and previous.get('previewImage'):
                e['previewImage']=previous['previewImage']
            rows[e['id']]=e
    if not rows:raise ValueError('No verified Azur schedule rows')
    result={'schema':1,'game':'azur','mode':'automatic','events':sorted(rows.values(),key=lambda e:(e['start'],e['id']))}
    write(DATA/'azur.json',result)
    print('Azur official posts:',len(docs),'verified rows:',len(rows))

def test():
    sample='이벤트 기간: 2026년 12월 17일(목) 업데이트 후 ~ 2027년 1월 5일(화) 오전 4시 59분 ✨이벤트 내용'
    assert period(sample,2026,{'2026-12-17':'11:40'})==('2026-12-17T11:40','2027-01-05T04:59','')
    assert period('이벤트 기간 - 11 월 26 일 ( 목 ) 정식 출시 이후 ~ 12 월 17 일 ( 목 ) 오전 4 시 59 분까지',2026,{})==('2026-11-26','2026-12-17T04:59','정식 출시 후')
    assert period('이벤트 기간 2026년 12월 17일 업데이트 후 ~ 별도 안내 시',2026,{}) is None
    print('Azur parser tests passed')

if __name__=='__main__':
    if '--test' in sys.argv:test()
    else:main()
