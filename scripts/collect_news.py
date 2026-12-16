"""Experimental Inven-only calendar collector. No third-party fallback."""
import datetime as dt
import json, re, sys, random, urllib.request, unicodedata
from pathlib import Path
from urllib.parse import urljoin, urlparse
from bs4 import BeautifulSoup
BASE='https://www.inven.co.kr/webzine/calendar/'
FILE=Path('data/news.json')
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
    for x in card.find_all(string=lambda s:s and s.strip().rstrip(':')==name):
        for el in (x.parent.find_next_sibling(),x.parent.parent.find_next_sibling() if x.parent.parent else None):
            if el:
                v=el.get_text(' ',strip=True)
                if v and len(v)<=100: return v
    for x in card.select('[class],[data-platform]'):
        cls=' '.join(x.get('class',[])).lower()
        if name=='플랫폼' and ('platform' in cls or x.has_attr('data-platform')):
            v=x.get('data-platform') or x.get_text(' ',strip=True) or ' '.join(i.get('alt','') for i in x.select('img'))
            if v and len(v)<=100: return v
        if name=='장르' and 'genre' in cls:
            v=x.get_text(' ',strip=True)
            if v and len(v)<=100: return v
    return ''

def parse(soup,year,month,today):
    rows=[]; recognized=0; seen=set()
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
            if card is not None and field(card,'플랫폼'): break
        if card is None: continue
        if id(card) in seen: continue
        seen.add(id(card)); recognized+=1
        parts=list(card.stripped_strings); idx=parts.index(kind)
        platform=field(card,'플랫폼'); genre=field(card,'장르')
        title=next((x for x in parts[idx+1:] if x not in ('KR','Global','글로벌','한국','새창','PC','모바일','콘솔','플랫폼','장르') and not DATE.fullmatch(x)), '')
        # Prefer explicit heading when present, otherwise calendar label after event type.
        h=card.select_one('h2,h3,h4,[class*="title"]')
        if h and 1<=len(h.get_text(' ',strip=True))<=100: title=h.get_text(' ',strip=True)
        print('INVEN candidate',repr(title),'kind=',kind,'date=',date,'platform=',repr(platform),'genre=',repr(genre))
        if not title or len(title)>100 or not PC.search(platform) or IDLE.search(title+' '+genre): continue
        if re.search(r'PC\s*(?:미지원|미정|미확정)',platform): continue
        if re.search(r'업데이트|DLC|확장팩|에디션|시즌\s*\d',title,re.I): continue
        if any(x in ('JP','CN','TW','일본','중국','대만') for x in parts) and not any(x in ('KR','Global','글로벌','한국') for x in parts): continue
        if precision=='day' and date<today: continue
        if precision=='month' and (date.year,date.month)<(today.year,today.month): continue
        # Only release events are safe to publish in this initial trial: tests may be for already released games.
        if kind!='출시': continue
        url=BASE+f'{year}/{month:02d}'
        for a in card.select('a[href]'):
            u=urljoin(BASE,a['href'])
            if urlparse(u).hostname in ('www.inven.co.kr','inven.co.kr') and not u.endswith('#') and title in a.get_text(' ',strip=True): url=u; break
        rows.append(dict(title=title,url=url,source='INVEN',category='출시 확정',image='',release=date.isoformat() if precision=='day' else date.strftime('%Y-%m'),precision=precision,region='KR/Global',genre=genre,platform=platform,subculture=bool(SUB.search(genre+' '+card.get_text(' ',strip=True))),verified=True))
    print('INVEN parsed cards=',recognized,'eligible=',len(rows))
    if not recognized:
        print('INVEN diagnostic text:', ' '.join(soup.stripped_strings)[:3500])
    return rows,recognized

def main():
    now=dt.datetime.now(TZ); today=now.date(); rows=[]; count=0; failures=0
    for offset in range(6):
        y,m=divmod(today.year*12+today.month-1+offset,12); m+=1
        url=BASE+f'{y}/{m:02d}'
        try:
            r,n=parse(fetch(url),y,m,today); rows+=r; count+=n
        except Exception as e: failures+=1; print('INVEN request/parse failed',url,repr(e))
    print('INVEN summary recognized=',count,'eligible=',len(rows),'failed months=',failures)
    if not count or not rows: raise RuntimeError('Inven trial produced no verified PC release rows; news.json unchanged')
    if failures: raise RuntimeError('Partial calendar access; news.json unchanged during trial')
    random.Random(now.isoformat()).shuffle(rows)
    rows.sort(key=lambda e:(not (e['precision']=='day' and (dt.date.fromisoformat(e['release'])-today).days<=30),not e['subculture'],e['release'][:7]))
    seen=set(); result=[]
    for e in rows:
        k=norm(e['title'])
        if k in seen: continue
        seen.add(k); result.append(e)
    result=result[:15]
    for e in result: print('NEWS',e['title'],e['release'],e['platform'],'subculture=',e['subculture'])
    # Trial deliberately does not publish until real HTML is verified.
    print('INVEN TRIAL ONLY: news.json unchanged; proposed items=',len(result))

def test():
    def fixture(date,platform,genre='RPG',kind='출시'):
        return BeautifulSoup(f'<ul><li><span>{date}</span><span>{kind}</span><h3>테스트 게임</h3><div><span>플랫폼</span><span>{platform}</span></div><div><span>장르</span><span>{genre}</span></div></li></ul>','html.parser')
    t=dt.date(2026,12,16)
    assert len(parse(fixture('12/20(일)','PC, 모바일','서브컬처 RPG'),2026,12,t)[0])==1
    assert not parse(fixture('12/15(화)','PC'),2026,12,t)[0]
    assert not parse(fixture('12/20(일)','모바일'),2026,12,t)[0]
    assert not parse(fixture('12/20(일)','PC','방치형'),2026,12,t)[0]
    assert not parse(fixture('12/20(일)','PC',kind='테스트'),2026,12,t)[0]
    print('Inven v1.61 trial fixture tests OK')
if __name__=='__main__':
    test() if '--test' in sys.argv else main()
