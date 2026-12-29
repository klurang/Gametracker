"""Experimental Inven-only calendar collector. No third-party fallback."""
import datetime as dt
import json, re, sys, random, urllib.request, unicodedata
from pathlib import Path
from urllib.parse import urljoin, urlparse
from bs4 import BeautifulSoup
BASE='https://www.inven.co.kr/webzine/calendar/'
FILE=Path('data/news.json')
NEWS_RESERVE=20  # Collect a buffer; dashboard shows only the next 15.
TZ=dt.timezone(dt.timedelta(hours=9))
PC=re.compile(r'(?<![A-Za-z0-9])(?:PC|Steam|Windows)(?![A-Za-z0-9])|스팀|윈도우',re.I)
IDLE=re.compile(r'방치형|키우기|\bidle\b',re.I)
SUB=re.compile(r'서브컬[처쳐]|미소녀|수집형|가챠|애니메이션풍|애니풍|캐릭터 수집|\bgacha\b|\banime\b',re.I)
DATE=re.compile(r'^(?:(20\d{2})년\s*)?(\d{1,2})[월/](?:\s*(\d{1,2})(?:일|\([^)]*\))?)?\s*(?:예정)?\s*$')
KINDS={'출시':'출시 확정','사전예약':'사전예약','테스트':'CBT 진행','CBT':'CBT 진행','CBT 모집':'CBT 모집'}

def norm(s): return re.sub(r'[^\w]','',unicodedata.normalize('NFKC',s).casefold())
def fetch(url):
    req=urllib.request.Request(url,headers={'User-Agent':'Gametracker/1.61 (public calendar reader)','Accept':'text/html'})
    with urllib.request.urlopen(req,timeout=25) as r:
        raw=r.read(6000000); print('INVEN HTTP',r.status,r.geturl(),len(raw),'bytes')
        if urlparse(r.geturl()).hostname not in ('www.inven.co.kr','inven.co.kr'): raise ValueError('unexpected host')
        return BeautifulSoup(raw,'html.parser')

def field(card, name):
    values=[]
    for x in card.find_all(string=lambda s:s and s.strip().rstrip(':')==name):
        el=x.parent.find_next_sibling()
        if el: values.append(el.get_text(' ',strip=True))
    for x in card.find_all(True):
        cls=' '.join(x.get('class',[])).lower()
        if name=='플랫폼':
            for key in ('data-platform','alt','title','aria-label'):
                val=x.get(key,'')
                if isinstance(val,str) and re.fullmatch(r'(?:PC|Steam|Windows|MOBILE|Android|iOS|PS[45]?|XBOX|SWITCH|모바일|스팀|윈도우|콘솔)(?:[ ,/|+]+(?:PC|Steam|Windows|MOBILE|Android|iOS|PS[45]?|XBOX|SWITCH|모바일|스팀|윈도우|콘솔))*',val.strip(),re.I): values.append(val)
            if 'platform' in cls:
                val=x.get_text(' ',strip=True)
                if val and len(val)<=60 and val not in KINDS: values.append(val)
        elif name=='장르' and ('genre' in cls or x.has_attr('data-genre')):
            values.append(x.get('data-genre') or x.get_text(' ',strip=True))
    return ', '.join(dict.fromkeys(v for v in values if v and v not in KINDS and len(v)<=100))


def game_detail_url(card):
    # Accept only an explicit Inven game detail URL within this game's row.
    found=set()
    for el in [card, *card.find_all(True)]:
        for attr in ('href','data-href','data-url','data-link','onclick'):
            val=el.get(attr,'')
            if not isinstance(val,str): continue
            if attr=='onclick':
                candidates=re.findall(r"[\"']([^\"']*/webzine/calendar/game/\d+/?)[\"']",val)
            else:
                candidates=[val]
            for candidate in candidates:
                u=urlparse(urljoin(BASE,candidate.strip()))
                if u.scheme=='https' and u.netloc in ('www.inven.co.kr','inven.co.kr') and re.fullmatch(r'/webzine/calendar/game/\d+/?',u.path):
                    found.add('https://www.inven.co.kr'+u.path.rstrip('/'))
    return next(iter(found)) if len(found)==1 else ''

def parse(soup,year,month,today):
    rows=[]; recognized=0; seen=set(); samples=0
    for node in soup.find_all(string=lambda s:s and s.strip() in KINDS):
        kind=node.strip()
        card=None; date=None; precision=None
        for p in list(node.parents)[:7]:
            if p.name in ('html','body','main'): break
            parts=list(p.stripped_strings)
            if len(parts)>65: break
            if sum(x in KINDS for x in parts)!=1: continue
            for x in parts:
                m=DATE.fullmatch(x)
                if not m: continue
                y=int(m[1] or year); mo=int(m[2]); d=m[3]
                if (y,mo)!=(year,month): continue
                try:
                    date=dt.date(y,mo,int(d)) if d else dt.date(y,mo,1)
                except ValueError: continue
                precision='day' if d else 'month'; card=p; break
            # Continue to enclosing row if it still contains exactly one event.
        if card is None: continue
        if id(card) in seen: continue
        seen.add(id(card)); recognized+=1
        parts=list(card.stripped_strings); idx=parts.index(kind)
        platform=field(card,'플랫폼'); genre=field(card,'장르')
        title=next((x for x in parts[idx+1:] if x not in ('KR','Global','글로벌','한국','새창','PC','모바일','콘솔','플랫폼','장르') and not DATE.fullmatch(x)), '')
        # Prefer explicit heading when present, otherwise calendar label after event type.
        h=card.select_one('h2,h3,h4,[class*="title"]')
        if h and 1<=len(h.get_text(' ',strip=True))<=100: title=h.get_text(' ',strip=True)
        if False and date>=today and samples<8:
            samples+=1
            print('INVEN CARD HTML',repr(title),str(card)[:16000],flush=True)
            print('INVEN CARD PARENT HTML',str(card.parent)[:18000] if card.parent and len(str(card.parent))<18000 else '(parent too large)',flush=True)
        print('INVEN candidate',repr(title),'kind=',kind,'date=',date,'platform=',repr(platform),'genre=',repr(genre))
        if not title or len(title)>100 or IDLE.search(title+' '+genre): continue
        if re.search(r'업데이트|DLC|확장팩|에디션|Edition|시즌\s*\d|언리얼 엔진|Unreal Engine',title,re.I): continue
        if any(x in ('JP','CN','TW','일본','중국','대만') for x in parts) and not any(x in ('KR','Global','글로벌','한국') for x in parts): continue
        if precision!='day' or date<=today: continue
        # Only release events are safe to publish in this initial trial: tests may be for already released games.
        if kind!='출시': continue
        detail=game_detail_url(card)
        url=detail or BASE+f'{year}/{month:02d}'
        if not detail: print('INVEN DETAIL MISSING',repr(title), 'links=', [(a.get('href'),a.get('onclick')) for a in card.select('a')][:8],flush=True)
        image=''
        for img in card.select('img'):
            alt=img.get('alt','')
            src=img.get('data-src') or img.get('src','')
            if src and alt and norm(title) in norm(alt):
                candidate=urljoin(BASE,src)
                if candidate.startswith('https://'): image=candidate; break
        rows.append(dict(title=title,url=url,source='INVEN',category='출시 확정',image=image,release=date.isoformat() if precision=='day' else date.strftime('%Y-%m'),precision=precision,region='',genre=genre,platform=platform,subculture=bool(SUB.search(genre+' '+card.get_text(' ',strip=True))),verified=True))
    print('INVEN parsed cards=',recognized,'eligible=',len(rows))
    if not recognized:
        print('INVEN diagnostic text:', ' '.join(soup.stripped_strings)[:3500])
    return rows,recognized

def select(rows,today):
    result=[]; seen=set()
    for row in sorted(rows,key=lambda x:(x['release'],norm(x['title']))):
        key=norm(re.sub(r'\s*\((?:Steam|PC|PS5?|Xbox|Switch)\)\s*$','',row['title'],flags=re.I))
        if key in seen or row['release']<=today.isoformat(): continue
        seen.add(key); result.append(row)
    return result[:NEWS_RESERVE]

def main():
    import subprocess
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        subprocess.check_call([sys.executable, '-m', 'pip', 'install', 'playwright==1.51.0'])
        from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        try:
            browser=pw.chromium.launch(headless=True)
        except Exception as e:
            print('INVEN browser launch failed:', repr(e), flush=True)
            subprocess.check_call([sys.executable,'-m','playwright','install','--with-deps','--only-shell','chromium'])
            browser=pw.chromium.launch(headless=True)
        with browser:
            page=browser.new_page(locale='ko-KR')
            today=dt.datetime.now(TZ).date()
            collected=[]; recognized=0; failed=0; past=set(); startup_failures=0
            for offset in range(6):
                y=today.year+(today.month-1+offset)//12
                m=(today.month-1+offset)%12+1
                url=BASE if offset==0 else BASE+f'{y}/{m:02d}'
                print('INVEN BROWSER REQUEST',url,flush=True)
                try:
                    response=page.goto(url,wait_until='domcontentloaded',timeout=30000)
                except Exception as e:
                    print('INVEN NAVIGATION FAILED',repr(e),flush=True)
                    failed+=1
                    startup_failures+=1
                    if not recognized and startup_failures>=3:
                        print('INVEN repeated connection failures; stopping early and retaining prior data',flush=True)
                        break
                    continue
                status=response.status if response else None
                print('INVEN HTTP',status,'final URL',page.url,flush=True)
                if status in (401,403,429):
                    print('INVEN ACCESS RESTRICTED: stopping diagnostic',flush=True)
                    break
                if status is None or status>=400:
                    failed+=1;startup_failures+=1
                    if not recognized and startup_failures>=3:
                        print('INVEN repeated HTTP failures; stopping early and retaining prior data',flush=True)
                        break
                    continue
                startup_failures=0
                if urlparse(page.url).hostname not in ('www.inven.co.kr','inven.co.kr'):
                    print('INVEN unexpected redirect; stopping',flush=True); break
                page.wait_for_timeout(2000)
                html=page.content()
                soup=BeautifulSoup(html,'html.parser')
                text=' '.join(soup.stripped_strings)
                print('INVEN TITLE',page.title(),'HTML bytes',len(html.encode()),flush=True)
                print('INVEN PAGE SAMPLE',text[:3500],flush=True)
                if re.search(r'Access Denied|verify you are human|captcha|접근이 차단|접근이 제한',text,re.I):
                    print('INVEN possible access restriction; stopping',flush=True); break
                rows,count=parse(soup,y,m,today)
                print('INVEN BROWSER RESULT recognized=',count,'eligible=',len(rows),flush=True)
                if not count:
                    failed+=1
                    print('INVEN month unverified',y,m,flush=True)
                    continue
                recognized+=count; collected.extend(rows)
                if len(select(collected,today))>=NEWS_RESERVE: break
            items=select(collected,today)
            if not recognized or not items:
                raise RuntimeError('No verified upcoming release rows; news.json unchanged')
            # Do not mix older OTAGA rows into the Inven snapshot.
            FILE.parent.mkdir(parents=True,exist_ok=True)
            payload={'schema':1,'updated':dt.datetime.now(TZ).isoformat(timespec='seconds'),'items':items}
            tmp=FILE.with_suffix('.tmp'); tmp.write_text(json.dumps(payload,ensure_ascii=False,indent=2)+'\n',encoding='utf-8'); tmp.replace(FILE)
            print('INVEN v1.65 saved',len(items),'recognized=',recognized,'failed months=',failed,flush=True)
            for row in items: print('NEWS',row['title'],row['release'],row['url'],flush=True)

def test():
    def fixture(date,platform,genre='RPG',kind='출시'):
        return BeautifulSoup(f'<ul><li><span>{date}</span><span>{kind}</span><h3>테스트 게임</h3><div><span>플랫폼</span><span>{platform}</span></div><div><span>장르</span><span>{genre}</span></div></li></ul>','html.parser')
    t=dt.date(2026,12,16)
    assert len(parse(fixture('12/20(일)','PC, 모바일','서브컬처 RPG'),2026,12,t)[0])==1
    assert not parse(fixture('12/15(화)','PC'),2026,12,t)[0]
    assert len(parse(fixture('12/20(일)','모바일'),2026,12,t)[0])==1
    assert len(parse(fixture('12/20(일)',''),2026,12,t)[0])==1
    assert not parse(fixture('12/16(수)','PC'),2026,12,t)[0]
    assert not parse(fixture('12/20(일)','PC','방치형'),2026,12,t)[0]
    assert not parse(fixture('12/20(일)','PC',kind='테스트'),2026,12,t)[0]
    for href in ('/webzine/calendar/game/12745','https://www.inven.co.kr/webzine/calendar/game/12745','game/12745'):
        f=fixture('12/20(일)','PC'); a=f.new_tag('a',href=href); f.h3.wrap(a)
        assert parse(f,2026,12,t)[0][0]['url']==BASE+'game/12745'
    f=fixture('12/20(일)','PC'); a=f.new_tag('a',onclick="location.href='/webzine/calendar/game/12745'"); f.h3.wrap(a)
    assert parse(f,2026,12,t)[0][0]['url']==BASE+'game/12745'
    f=fixture('12/20(일)','PC'); a=f.new_tag('a',href='https://example.com/webzine/calendar/game/12745'); f.h3.wrap(a)
    assert parse(f,2026,12,t)[0][0]['url']==BASE+'2026/12'
    ranked=[dict(title=f'게임 {i:02d}',release=(t+dt.timedelta(days=i)).isoformat()) for i in range(36)]
    reserve=select(ranked+ranked,t)
    assert len(reserve)==NEWS_RESERVE and reserve[0]['release']==(t+dt.timedelta(days=1)).isoformat()
    assert reserve[-1]['release']==(t+dt.timedelta(days=NEWS_RESERVE)).isoformat()
    print('Inven v1.65 fixture tests OK')
if __name__=='__main__':
    test() if '--test' in sys.argv else main()
