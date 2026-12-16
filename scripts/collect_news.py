"""Discover upcoming KR/global games from public OTAGA pages; retain snapshot on failure."""
import concurrent.futures as cf
import datetime as dt
import json, random, re, sys, urllib.request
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

def norm(s): return re.sub(r'[^\w]','',s).lower()
def links(soup):
    out={}
    for a in soup.select('a[href]'):
        u=urljoin(BASE,a['href']); p=urlparse(u)
        if p.netloc==urlparse(BASE).netloc and p.path.startswith('/game/'):
            u=BASE.rstrip('/')+quote(unquote(p.path),safe='/'); label=a.get_text(' ',strip=True)
            score=0 if '정식 출시' in label else 1 if '출시 확정' in label else 2 if '사전예약' in label else 3 if 'CBT' in label else 4
            out[u]=min(score,out.get(u,9))
    return out

def parse(soup,url,old,today):
    text=' '.join(soup.stripped_strings); h=soup.find('h1')
    if not h: return None
    title=h.get_text(' ',strip=True)
    matches=REGION.findall(text)
    relevant=[(r,s) for r,s in matches if r in ('한국','글로벌','KR','Global')]
    # Regional section may contain separate KR/global rows, including released status.
    section=text.split('리전별 상태 · 일정',1)[-1].split('자주 묻는 질문',1)[0] if '리전별 상태 · 일정' in text else ''
    rows=re.findall(r'(한국|글로벌|KR|Global)\s+(출시 확정|사전예약|CBT 진행|CBT 모집|정보 공개|출시됨)(.*?)(?=\s(?:한국|글로벌|일본|중국|대만|북미|유럽|KR|Global|JP|CN|TW)\s+(?:출시 확정|사전예약|CBT 진행|CBT 모집|정보 공개|출시됨)|$)',section)
    relevant += [(r,s) for r,s,_ in rows]
    if any(s=='출시됨' for _,s in relevant): return {'released':True,'title':title,'url':url}
    if not relevant: return None
    status=min((s for _,s in relevant if s in STATUS),key=STATUS.get,default=None)
    if not status: return None
    release=''; precision=''; date_text=''
    if status=='출시 확정':
        date_text=' '.join(t for _,s,t in rows if s==status)
        if not date_text: date_text=' '.join(re.findall(r'출시 확정.{0,100}',text))
        m=re.search(r'(20\d{2})[./년-]\s*(\d{1,2})[./월-]\s*(\d{1,2})\s*일?',date_text)
        if m:
            try: release=dt.date(*map(int,m.groups())).isoformat(); precision='day'
            except ValueError: pass
        if not release:
            m=re.search(r'(20\d{2})년\s*(\d{1,2})월',date_text)
            if m and 1<=int(m[2])<=12: release=f'{m[1]}-{int(m[2]):02d}'; precision='month'
            else:
                m=re.search(r'(20\d{2})년\s*([1-4])분기',date_text)
                if m: release=f'{m[1]}-Q{m[2]}'; precision='quarter'
    image=''
    for img in soup.select('img'):
        alt=img.get('alt',''); src=img.get('data-src') or img.get('src','')
        if '대표 이미지' in alt or (norm(title) and norm(title) in norm(alt)):
            image=urljoin(url,src); break
    if not image.startswith('https://') or '/_next/image' in image:
        image=old.get('image','')
    if not image.startswith('https://'): image=''
    return dict(title=title,url=url,source='OTAGA',category=status,image=image,release=release,precision=precision,region='KR/Global')

def priority(e,today):
    s=e['category']; r=e.get('release',''); p=e.get('precision','')
    if s=='출시 확정' and p=='day':
        days=(dt.date.fromisoformat(r)-today).days
        return (0 if days>=0 else 1, max(0,days)//14 if days>=0 else 99)
    if s=='출시 확정': return (1,0 if p else 1)
    return (STATUS[s],0)

def select(items,today,seed):
    rng=random.Random(seed); rng.shuffle(items); items.sort(key=lambda e:priority(e,today)); result=[]; seen=set()
    for e in items:
        k=norm(e['title'])
        if k in seen: continue
        seen.add(k); result.append(e)
    return result[:15]

def main():
    now=dt.datetime.now(TZ); today=now.date(); old=json.loads(FILE.read_text()) if FILE.exists() else {'items':[]}; prior={e['url']:e for e in old.get('items',[])}
    discovered={u:5 for u in prior}; successful=0
    for path in ('','games/'+quote('개발중')):
        try:
            found=links(fetch(urljoin(BASE,path))); successful+=bool(found)
            for u,p in found.items(): discovered[u]=min(p,discovered.get(u,9))
        except Exception as e: print('News discovery warning:',path,e)
    if not successful: raise RuntimeError('No discovery pages available; snapshot retained')
    # Recheck every displayed game and high-priority candidates; rotate the rest.
    rng=random.Random(now.strftime('%Y%m%d%H')); urls=list(discovered); rng.shuffle(urls); urls.sort(key=lambda u: (0 if u in prior else 1,discovered[u])); urls=urls[:80]
    def work(u):
        try: return u,parse(fetch(u),u,prior.get(u,{}),today),None
        except Exception as e: return u,None,str(e)
    results=[]; errors=0; released=0
    with cf.ThreadPoolExecutor(max_workers=8) as pool:
        for u,row,err in pool.map(work,urls):
            if err:
                errors+=1; print('News detail warning:',u,err)
                if u in prior: results.append(prior[u])
            elif row and row.get('released'):
                released+=1; print('News released excluded:',row['title'])
            elif row: results.append(row)
    # Never overwrite with an empty result or a wholesale parse failure.
    if not results or errors==len(urls): raise RuntimeError('No usable results; snapshot retained')
    items=select([e for e in results if e.get('category') in STATUS],today,now.isoformat())
    if not items: raise RuntimeError('No eligible candidates; snapshot retained')
    payload={'schema':1,'updated':now.isoformat(timespec='seconds'),'items':items}
    tmp=FILE.with_suffix('.tmp'); tmp.write_text(json.dumps(payload,ensure_ascii=False,indent=2)+'\n'); tmp.replace(FILE)
    print(f'News discovery={len(discovered)} checked={len(urls)} errors={errors} released={released} stored={len(items)}')
    for e in items: print('NEWS',e['title'],e['category'],e.get('release',''),bool(e['image']))

def test():
    soup=BeautifulSoup('<h1>테스트 게임</h1><img alt="테스트 게임 대표 이미지" src="https://example.com/a.jpg"><p>한국 서버 기준 현재 \'출시 확정\' 상태입니다.</p><h2>리전별 상태 · 일정</h2><p>한국 출시 확정 2027/01/15</p><h2>자주 묻는 질문</h2>','html.parser')
    t=dt.date(2026,12,16); row=parse(soup,BASE+'game/test',{},t); assert row['release']=='2027-01-15' and row['image']
    assert parse(BeautifulSoup("<h1>테스트</h1>한국 서버 기준 현재 '출시됨' 상태입니다.",'html.parser'),BASE,{},t)['released']
    assert parse(BeautifulSoup("<h1>테스트</h1>일본 서버 기준 현재 '출시 확정' 상태입니다.",'html.parser'),BASE,{},t) is None
    assert len(select([dict(row,title=str(i)) for i in range(20)],t,'test'))==15
    assert links(BeautifulSoup('<a href="/game/test">정식 출시</a>','html.parser'))[BASE+'game/test']==0
    print('News tests OK')
if __name__=='__main__':
    if '--test' in sys.argv: test()
    else: main()
