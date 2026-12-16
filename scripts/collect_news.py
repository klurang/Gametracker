"""Discover upcoming KR/global games from public OTAGA pages; retain snapshot on failure."""
import concurrent.futures as cf
import datetime as dt
import json, random, re, sys, urllib.request, calendar, unicodedata
from pathlib import Path
from urllib.parse import urljoin, urlparse, unquote, quote
from bs4 import BeautifulSoup

BASE='https://otakugame.vercel.app/'
FILE=Path('data/news.json')
TZ=dt.timezone(dt.timedelta(hours=9))
STATUS={'출시 확정':0,'사전예약':2,'CBT 진행':3,'CBT 모집':4,'정보 공개':5}
REGION=re.compile(r"(한국|글로벌|KR|Global|일본|중국|대만|JP|CN|TW)\s*(?:서버\s*)?기준\s*(?:현재\s*)?['‘’\"]?(출시 확정|사전예약|CBT 진행|CBT 모집|정보 공개|출시됨)")

def fetch(url):
    req=urllib.request.Request(url,headers={'User-Agent':'Gametracker/1.0 (public release calendar reader)','Accept':'text/html'})
    with urllib.request.urlopen(req,timeout=12) as r:
        return BeautifulSoup(r.read(5_000_000),'html.parser')

def norm(s): return re.sub(r'[^\w]','',unicodedata.normalize('NFKC',s).lower()).replace('_','')

def links(soup):
    out={}
    for a in soup.select('a[href]'):
        u=urljoin(BASE,a['href']); p=urlparse(u)
        if p.netloc==urlparse(BASE).netloc and p.path.startswith('/game/'):
            u=BASE.rstrip('/')+quote(unquote(p.path),safe='/'); label=a.get_text(' ',strip=True)
            score=0 if '출시 확정' in label else 1 if '사전예약' in label else 2 if 'CBT' in label else 5 if '정식 출시' in label else 3
            out[u]=min(score,out.get(u,9))
    return out

REG=r'한국|글로벌|KR|Global|일본|중국|대만|북미|유럽|동남아|JP|CN|TW|NA|EU|SEA'
ST=r'출시 확정|사전예약|CBT 진행|CBT 모집|정보 공개|출시됨|서비스 중|서비스 종료|정식 출시'
TARGET={'한국','글로벌','kr','global'}
# Narrow genre policy: known anime-style projects or explicit character-oriented metadata.
KNOWN={norm(x) for x in ('무한대','ANANTA','프로젝트 RX','Project RX','리밋 제로 브레이커스','소녀전선: 블루 코버넌트','아주르 프로밀리아','펄인블루','펄 인 블루','체이싱: 칼레이도라이더','프로젝트 위치스','프로젝트 C','미래시: 보이지 않는 시간','미래시: 보이지 않는 세계','아니마시','쁘띠 플래닛','이환','실버 팰리스','명일방주: 엔드필드','일곱 개의 대죄 오리진','도원암귀 Crimson Inferno','도원암귀 크림슨 인페르노')}
DENY=re.compile(r'방치형|키우기|MMORPG|매치\s*3|퍼즐|생산성 앱|채팅 앱|카지노|콘솔 전용|PC\s*패키지|리메이크',re.I)
POS=re.compile(r'수집형|미소녀|서브컬[처쳐]|캐릭터 수집|캐릭터 육성|가챠|애니메이션풍|애니풍|아이돌 육성|anime|gacha',re.I)

def field(soup,label):
    for node in soup.find_all(string=lambda x: x and x.strip()==label):
        el=node.parent
        if not el: continue
        for candidate in (el.find_next_sibling(),el.parent.find_next_sibling() if el.parent else None):
            if candidate:
                v=candidate.get_text(' ',strip=True)
                if v and len(v)<100: return v
    text=' '.join(soup.stripped_strings)
    m=re.search(re.escape(label)+r'\s+(.{1,100}?)(?=\s(?:플랫폼|장르|개발사|퍼블리셔|리전별 상태|일정|자주 묻는 질문)|$)',text)
    return m.group(1) if m else ''

def date_parts(text):
    m=re.search(r'(20\d{2})\s*[./년-]\s*(\d{1,2})\s*[./월-]\s*(\d{1,2})\s*일?',text)
    if m:
        try: return dt.date(*map(int,m.groups())).isoformat(),'day'
        except ValueError: return '',''
    m=re.search(r'(20\d{2})\s*(?:년\s*|-)\s*(\d{1,2})(?:월|\b)',text)
    if m and 1<=int(m[2])<=12: return f'{m[1]}-{int(m[2]):02d}','month'
    m=re.search(r'(20\d{2})\s*(?:년\s*([1-4])분기|-Q([1-4]))',text)
    if m: return f'{m[1]}-Q{m[2] or m[3]}','quarter'
    m=re.search(r'(20\d{2})\s*년',text)
    if m: return m[1],'year'
    return '',''

def date_end(r,p):
    try:
        if p=='year': return dt.date(int(r),12,31)
        if p=='day': return dt.date.fromisoformat(r)
        if p=='month':
            y,m=map(int,r.split('-')); return dt.date(y,m,calendar.monthrange(y,m)[1])
        if p=='quarter':
            y,q=map(int,r.split('-Q')); m=q*3; return dt.date(y,m,calendar.monthrange(y,m)[1])
    except (ValueError,TypeError): pass
    return None

def expired(e,today):
    end=date_end(e.get('release',''),e.get('precision',''))
    return end is not None and end<today

def parse(soup,url,old,today):
    text=' '.join(soup.stripped_strings); h=soup.find('h1')
    if not h: return None
    title=h.get_text(' ',strip=True)
    # Never read release dates from CBT, source timestamps, or another region's row.
    section=text.split('리전별 상태 · 일정',1)[1] if '리전별 상태 · 일정' in text else ''
    section=re.split(r'\s(?:자주 묻는 질문|정보 출처|일정)(?=\s|$)',section,maxsplit=1)[0]
    rows=re.findall(rf'({REG})\s+({ST})(.*?)(?=\s(?:{REG})\s+(?:{ST})|$)',section,re.I)
    summaries=re.findall(rf"""({REG})\s*(?:서버\s*)?기준\s*(?:현재\s*)?['‘’"]?({ST})['‘’"]?([^!?]{{0,100}})""",text.split('리전별 상태 · 일정')[0],re.I)
    regional=[(r,s,t) for r,s,t in rows if r.lower() in TARGET]
    # Summary fallback only for a region missing from actual regional rows.
    have={r.lower() for r,_,_ in regional}
    regional.extend((r,s,t) for r,s,t in summaries if r.lower() in TARGET and r.lower() not in have)
    if not regional: return None
    base=dict(title=title,url=url)
    if any(s in ('출시됨','서비스 중','서비스 종료','정식 출시') for _,s,_ in regional): return dict(base,released=True,reason='regional status')
    dates=[]
    for r,s,t in regional:
        if s=='출시 확정' or re.search(r'정식\s*출시|출시\s*예정',t):
            d,p=date_parts(t)
            if d: dates.append((d,p))
    if any(date_end(d,p) and date_end(d,p)<today for d,p in dates): return dict(base,released=True,reason='past release date')
    genre=field(soup,'장르'); platform=field(soup,'플랫폼')
    known=norm(title) in KNOWN
    if DENY.search(title+' '+genre+' '+platform) or not (known or POS.search(genre)):
        return dict(base,excluded=True,reason='genre',genre=genre)
    if re.search(r'PS[45]|Switch|Xbox|PlayStation|닌텐도',platform,re.I) and not re.search(r'PC|Steam|모바일|Android|iOS|Windows',platform,re.I): return dict(base,excluded=True,reason='platform')
    status=min((s for _,s,_ in regional if s in STATUS),key=STATUS.get,default=None)
    if not status: return None
    release,precision=min(dates,key=lambda x:date_end(*x) or dt.date.max) if dates else ('','')
    if status=='출시 확정' and not release: status='정보 공개'
    image=''
    for img in soup.select('img'):
        alt=img.get('alt',''); src=img.get('data-src') or img.get('src','')
        if src and ('대표 이미지' in alt or norm(title) in norm(alt)):
            image=urljoin(url,src); break
    if not image.startswith('https://') or '/_next/image' in image: image=old.get('image','')
    if not image.startswith('https://'): image=''
    return dict(base,source='OTAGA',category=status,image=image,release=release,precision=precision,region='KR/Global',genre=genre,verified=True)

def priority(e,today):
    s=e['category']; r=e.get('release',''); p=e.get('precision','')
    end=date_end(r,p)
    if end: return (0 if p=='day' else 1,max(0,(end-today).days)//14)
    return (STATUS[s],0)

def select(items,today,seed,blocked=()):
    rng=random.Random(seed); items=list(items); rng.shuffle(items); items.sort(key=lambda e:priority(e,today)); result=[]; seen=set(blocked)
    for e in items:
        k=norm(e['title'])
        if k in seen or expired(e,today) or not e.get('verified'): continue
        seen.add(k); result.append(e)
    return result[:15]

def write_snapshot(items,updated):
    payload={'schema':1,'updated':updated,'items':items}
    FILE.parent.mkdir(parents=True,exist_ok=True)
    tmp=FILE.with_suffix('.tmp'); tmp.write_text(json.dumps(payload,ensure_ascii=False,indent=2)+'\n',encoding='utf-8'); tmp.replace(FILE)

def main():
    now=dt.datetime.now(TZ); today=now.date(); old=json.loads(FILE.read_text()) if FILE.exists() else {'items':[]}; prior={e['url']:e for e in old.get('items',[])}
    discovered={u:5 for u in prior}; successful=0
    for path in ('', *('games/'+quote(x) for x in ('출시예정','사전예약','CBT모집','개발중'))):
        try:
            found=links(fetch(urljoin(BASE,path))); successful+=bool(found)
            for u,p in found.items(): discovered[u]=min(p,discovered.get(u,9))
        except Exception as e: print('News discovery warning:',path,e)
    if not successful:
        write_snapshot(select([e for e in prior.values() if e.get('category') in STATUS],today,now.isoformat()),old.get('updated'))
        raise RuntimeError('No discovery pages available; expired entries removed from snapshot')
    # Recheck every displayed game and high-priority candidates; rotate the rest.
    rng=random.Random(now.strftime('%Y%m%d%H')); urls=list(discovered); rng.shuffle(urls); urls.sort(key=lambda u: (0 if u in prior else 1,discovered[u])); urls=urls[:180]
    def work(u):
        try: return u,parse(fetch(u),u,prior.get(u,{}),today),None
        except Exception as e: return u,None,str(e)
    results=[]; errors=0; released=0; blocked=set(); excluded=0
    with cf.ThreadPoolExecutor(max_workers=8) as pool:
        for u,row,err in pool.map(work,urls):
            if err:
                errors+=1; print('News detail warning:',u,err)
                if u in prior: results.append(prior[u])
            elif row and row.get('released'):
                released+=1; blocked.add(norm(row['title'])); print('News released excluded:',row['title'],row.get('reason',''))
            elif row and row.get('excluded'):
                excluded+=1; print('News genre/platform excluded:',row['title'],row.get('genre',''))
            elif row: results.append(row)
    # Never overwrite with an empty result or a wholesale parse failure.
    if urls and errors==len(urls):
        write_snapshot(select([e for e in prior.values() if e.get('category') in STATUS],today,now.isoformat()),old.get('updated'))
        raise RuntimeError('All detail requests failed; expired entries removed from snapshot')
    items=select([e for e in results if e.get('category') in STATUS],today,now.isoformat(),blocked)
    write_snapshot(items,now.isoformat(timespec='seconds'))
    print(f'News discovery={len(discovered)} checked={len(urls)} errors={errors} released={released} genre_excluded={excluded} stored={len(items)}')
    for e in items: print('NEWS',e['title'],e['category'],e.get('release',''),bool(e['image']))

def test():
    t=dt.date(2026,12,16)
    def sample(rows,genre='수집형 RPG',title='테스트 게임'):
        return parse(BeautifulSoup(f'<h1>{title}</h1><img alt="{title} 대표 이미지" src="https://example.com/a.jpg"><div><span>장르</span><span>{genre}</span></div><h2>리전별 상태 · 일정</h2><p>{rows}</p><h2>일정</h2><p>2025/01/01 CBT</p><h2>자주 묻는 질문</h2>','html.parser'),BASE+'game/test',{},t)
    row=sample('한국 출시 확정 2027/01/15 일본 출시됨 2025/01/01'); assert row['release']=='2027-01-15' and row['image']
    assert sample('한국 출시 확정 2026/12/15')['released']
    assert sample('한국 출시 확정 2026/12/16')['release']=='2026-12-16'
    assert sample('글로벌 출시됨 한국 출시 확정 2027/01/15')['released']
    assert sample('일본 출시 확정 2027/01/15') is None
    assert sample('한국 출시 확정')['category']=='정보 공개'
    assert sample('한국 출시 확정 2026년 11월')['released']
    assert sample('한국 사전예약 2025/01/01')['release']==''
    assert sample('한국 출시 확정 2027/01/15','MMORPG')['excluded']
    assert sample('글로벌 정보 공개','-','소녀전선: 블루 코버넌트')['verified']
    assert len(select([dict(row,title=str(i)) for i in range(20)],t,'test'))==15
    assert not select([dict(row,release='2026-10-08')],t,'test')
    assert not select([row],t,'test',{norm(row['title'])})
    assert sample('한국 출시 확정 2025년')['released']
    assert sample('한국 출시 확정 2027년')['release']=='2027'
    print('News v1.59 tests OK')
if __name__=='__main__':
    if '--test' in sys.argv: test()
    else: main()
