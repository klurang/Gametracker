"""CZA only: public Korean STOVE API, section-scoped event art, season dates."""
import concurrent.futures as cf
import datetime as dt
import hashlib
import html
import json
import re
import sys
import urllib.parse as up
import urllib.request as ur
from html.parser import HTMLParser
from pathlib import Path
from zoneinfo import ZoneInfo
import pickup_kind as tags
import event_rules

KST=ZoneInfo('Asia/Seoul')
GAME='cza'
DATA=Path('data/cza.json')
CACHE=Path('data/cza-collector-cache.json')
BASE='https://api.onstove.com/'
HOME='https://page.onstove.com/chaoszeronightmare/kr/'
HEAD={'caller-id':'storee-cp','X-Lang':'KO','X-Client-Lang':'ko','X-Device-Type':'P01','X-Nation':'KR','X-Channel-Seq':'11033','Origin':'https://page.onstove.com','Referer':'https://page.onstove.com/','User-Agent':'Mozilla/5.0'}
BOARDS={'patch':142486,'notice':139250,'event':139252,'dev':142395,'gm':139251}
DATE=r'(20\d\d)[/.-](\d{1,2})[/.-](\d{1,2})'
PREVIEW=re.compile(r'시즌\s*(\d+)\s*(?:미리\s*보기|브리핑)|은하망\s*뉴스\s*라이브.*?시즌\s*(\d+)',re.I)
EXCLUDE=re.compile(r'가상\s*전술\s*시뮬레이션|캐릭터\s*체험|전투원\s*체험|시즌\s*패스|배틀\s*패스|유료\s*패스|패키지\s*(?:판매|구매)|카드팩\s*(?:출시|판매)|복귀\s*(?:이벤트|지원|보상)|출석\s*(?:이벤트|보상|체크)|누적\s*충전|충전\s*이벤트|메뉴 이름을 지어|커뮤니티\s*이벤트')
def read(p,d):
    try:return json.loads(p.read_text())
    except (OSError,ValueError):return d
def save(p,d):
    tmp=p.with_suffix('.tmp');tmp.write_text(json.dumps(d,ensure_ascii=False,indent=2)+'\n');tmp.replace(p)
def fetch(url,headers=None):
    with ur.urlopen(ur.Request(url,headers=headers or {'User-Agent':'Mozilla/5.0'}),timeout=15) as r:
        raw=r.read(5_000_001)
        if len(raw)>5_000_000:raise ValueError('response too large')
        return raw
def api(path):
    d=json.loads(fetch(BASE+path,HEAD))
    if d.get('code')!=0 or not isinstance(d.get('value'),dict):raise ValueError('STOVE API error')
    return d['value']
class Blocks(HTMLParser):
    def __init__(self):super().__init__(convert_charrefs=True);self.rows=[];self.buf=[]
    def flush(self):
        t=' '.join(''.join(self.buf).split());self.buf=[]
        if t:self.rows.append(('text',t))
    def handle_starttag(self,t,a):
        if t in ('p','div','br','tr','li','h1','h2','h3'):self.flush()
        if t=='img':
            self.flush();u=dict(a).get('src','')
            if u.startswith('//'):u='https:'+u
            if up.urlsplit(u).hostname in ('static-pubcomm.onstove.com','d2x8kymwjom7h7.cloudfront.net','image.onstove.com'):self.rows.append(('image',u))
    def handle_endtag(self,t):
        if t in ('p','div','tr','li','h1','h2','h3'):self.flush()
    def handle_data(self,d):self.buf.append(d)
def blocks(s):
    p=Blocks();p.feed(s);p.flush();return p.rows
def sections(rows):
    result=[];cur=None
    for k,t in rows:
        if k=='text' and t.startswith('■'):
            cur=[t,[]];result.append(cur)
        elif cur:cur[1].append((k,t))
    return result
def range_of(rows):
    # Only the labelled period, not dates in mission or reward tables.
    text=[t for k,t in rows if k=='text']
    for i,t in enumerate(text):
        if not re.match(r'^[◆▸→\s]*(?:이벤트\s*|확률업\s*|구출\s*)?기간\s*[:：]?(?:\s|$)',t):continue
        value=t
        for nxt in text[i+1:i+3]:
            if len(re.findall(DATE,value))>=2:break
            value+=' '+nxt
        m=re.search(DATE+r'([^~～–−]*?)[~～–−]\s*'+DATE+r'([^\n]*)',value)
        if not m:continue
        a=dt.date(*map(int,m.groups()[:3])).isoformat();b=dt.date(*map(int,m.groups()[4:7])).isoformat()
        def clock(part,default):
            c=re.search(r'(?<!\d)([0-2]\d):([0-5]\d)',part)
            if c and int(c[1])<24:return c[0]
            return default
        left,right=m[4],m[8]
        # Dates without an explicit clock or maintenance boundary stay date-only.
        st=clock(left,'14:00' if '점검' in left and '종료' in left else '')
        en=clock(right,'09:00' if '점검' in right and ('시작' in right or '전' in right) else '')
        if a>b:continue
        return a,b,st,en,'점검' in left,'점검' in right
    return None
def event_id(kind,title,day):
    return GAME+'-'+hashlib.sha256((kind+'|'+title+'|'+day).encode()).hexdigest()[:20]
def row(kind,title,start,end,url,**extra):
    return dict(id=event_id(kind,title,start[:10]),game=GAME,type=kind,title=title,start=start,end=end,url=url,source='cza-official',done=False,preview=False,**extra)
def period_row(kind,title,period,url,**extra):
    a,b,st,en,sm,em=period
    return row(kind,title,a+('T'+st if st else ''),b+('T'+en if en else ''),url,
               **({'czaStartMaintenance':a} if sm else {}),**({'czaEndMaintenance':b} if em else {}),**extra)
def title_of(s):
    s=re.sub(r'^■\s*이벤트\s*[-–—:]?\s*','',s)
    s=re.sub(r'\s*(?:진행|개최|오픈)\s*$','',s).strip()
    return s.strip('[]「」『』 ')
def patch_doc(v):
    url=HOME+'view/'+str(v['article_id']);bs=blocks(v['content']);result=[];combatants=[];partners=[];season=[]
    created=dt.datetime.fromtimestamp(v['create_datetime']/1000,KST)
    date=re.search(r'(\d{1,2})/(\d{1,2})',v['title'])
    if not date:raise ValueError('patch date missing')
    day=dt.date(created.year,int(date[1]),int(date[2]))
    if abs((day-created.date()).days)>180:day=day.replace(year=created.year+(1 if day<created.date() else -1))
    for heading,rs in sections(bs):
        s=re.search(r'은하계\s*재해\s*시즌\s*(\d+)\s*[:：]?\s*\[([^\]]+)\]\s*1장\s*오픈',heading)
        if s:season.append(dict(number=int(s[1]),name=s[2],day=day.isoformat(),url=url,rank=3))
        p=re.search(r'(신규|복각|기존|재등장)?\s*(전투원|파트너)\s*\[([^\]]+)\].*?확률업\s*구출',heading)
        if p:
            name=p[3].strip()
            (combatants if p[2]=='전투원' else partners).append(name)
            if p[2]=='파트너':continue
            span=range_of(rs)
            if not span:print('::warning::CZA pickup period unavailable',heading);continue
            r=period_row('pickup',name,span,url)
            tags.notice(r,heading)
            result.append(r);continue
        if not re.match(r'^■\s*이벤트\s*[-–—:]',heading) or EXCLUDE.search(heading):continue
        title=title_of(heading);span=range_of(rs)
        if not span:print('::warning::CZA event period unavailable',heading);continue
        r=period_row('event',title,span,url)
        body='\n'.join(t for k,t in rs if k=='text')
        event_rules.mark_attendance(r,heading,body)
        if r.get('attendance') or r.get('returnEvent') or r.get('topUpEvent') or r.get('seasonPass'):continue
        # Same section, only a unique banner at its beginning. Never use other
        # sections' image or a screenshot embedded in the reward table.
        images=[t for k,t in rs if k=='image']
        if len(images)==1 and rs and rs[0][0]=='image':
            r.update(image=images[0],imageKind='official-card',imageSource=url)
        elif images:print('::warning::CZA ambiguous event image',title)
        if re.search(r'전투원.{0,30}(?:무료\s*(?:지급|배포|증정)|무료로\s*획득)',body):r['freeCharacter']=True
        result.append(r)
    return dict(rows=result,combatants=combatants,partners=partners,seasons=season)
def notice_doc(v):
    title=v['title'];url=HOME+'view/'+str(v['article_id']);bs=blocks(v['content']);body='\n'.join(t for k,t in bs if k=='text')
    created=dt.datetime.fromtimestamp(v['create_datetime']/1000,KST);out={}
    if re.search(r'업데이트\s*점검\s*안내',title) and not re.search(r'무점검|긴급|임시',title):
        m=re.search(r'(\d{1,2})(?:월\s*|[/.])(\d{1,2})(?:일)?',title)
        if m:
            d=dt.date(created.year,int(m[1]),int(m[2]));d=d.replace(year=d.year+1) if (created.date()-d).days>180 else d
            clocks=re.search(r'([0-2]\d:[0-5]\d)\s*(?:\(KST\)\s*)?(?:~|～|–|-)\s*([0-2]\d:[0-5]\d)',body)
            done=re.search(r'([0-2]\d:[0-5]\d)\s*\(KST\)\s*업데이트 점검이 완료',body)
            if clocks or done:out['maintenance']={d.isoformat():{'start':clocks[1] if clocks else '09:00','end':done[1] if done else clocks[2]}}
    if PREVIEW.search(title) and not re.search(r'다시보기|요약|총정리|쿠폰|종료|당첨',title):
        r=preview_row(title,body,url,created.date())
        if r:out['rows']=[r]
    # Developers announce combatant identity before PV/pickup posts.
    names=re.findall(r'신규\s*전투원\s*[\[『「]([^\]』」]+)[\]』」]',body)
    if names:out['combatants']=list(set(names))
    if re.search(r'^\[이벤트\]|^이벤트',title) and not EXCLUDE.search(title) and not re.search(r'당첨|댓글|인증|SNS|공유|리포스트|경품|커뮤니티',title+' '+body[:500],re.I):
        span=range_of(bs)
        if span:
            label=re.sub(r'^\[이벤트\]\s*','',title)
            r=period_row('event',label,span,url);event_rules.mark_attendance(r,title,body)
            if not any(r.get(k) for k in ('attendance','returnEvent','topUpEvent','seasonPass')):
                images=[t for k,t in bs if k=='image']
                if len(images)==1:r.update(image=images[0],imageKind='official-card',imageSource=url)
                out.setdefault('rows',[]).append(r)
    return out
def preview_row(title,body,url,anchor):
    match=PREVIEW.search(title+'\n'+body)
    if not match:return None
    m=re.search(r'일시\s*[:：]\s*(\d{1,2})월\s*(\d{1,2})일\s*(?:\([월화수목금토일]\))?\s*([0-2]\d:[0-5]\d)',body)
    if not m:return None
    d=dt.date(anchor.year,int(m[1]),int(m[2]))
    if (anchor-d).days>180:d=d.replace(year=d.year+1)
    if abs((d-anchor).days)>60:return None
    n=next(x for x in match.groups() if x)
    return row('broadcast',f'시즌 {n} 프리뷰 방송',d.isoformat()+'T'+m[3],'',url,noticeUrl=url,noticeSource='official-site',confirmedPreview=True)
def roadmap_pairs(text, anchor):
    """Parse explicit dated combatant · partner pairs; never infer a name from art."""
    text=' '.join(text.split())
    # The article must explicitly identify the list's two roles in this order.
    head=r'(?:신규\s*)?전투원\s*(?:과|및|·|와)\s*파트너(?:의)?\s*(?:확률\s*업\s*)?(?:구출|픽업)(?:\s*(?:일정|은|는|이|가))*\s*[:：]?'
    quote=r"[‘'“\"「『]([^’'”\"」』]{1,30})[’'”\"」』]"
    pair=re.compile(r'(?:((?:20\d\d))년\s*)?(\d{1,2})월\s*(\d{1,2})일\s*'+quote+r'\s*[·ㆍ・/및와과]\s*'+quote)
    found=[]
    for m in re.finditer(head,text):
        section=text[m.end():m.end()+1200]
        # End at the first sentence boundary; only accept lists, not prose
        # about unrelated characters in the rest of the article.
        section=re.split(r'[.!?]',section,1)[0]
        hits=list(pair.finditer(section))
        if not hits:continue
        previous=None;rows=[];identities=set()
        for hit in hits:
            y,mo,day,name,partner=hit.groups()
            name=name.strip();partner=partner.strip()
            if not name or not partner or name==partner:
                rows=[];break
            if any(x in identities for x in (name,partner)):
                rows=[];break
            identities.update((name,partner))
            try:
                if y:date=dt.date(int(y),int(mo),int(day))
                else:
                    year=(previous or anchor).year
                    date=dt.date(year,int(mo),int(day))
                    if previous and date<=previous:date=date.replace(year=year+1)
                    elif not previous and (anchor-date).days>31:date=date.replace(year=year+1)
            except ValueError:
                rows=[];break
            if not -31<=(date-anchor).days<=240 or previous and not 0<(date-previous).days<=90:
                rows=[];break
            rows.append(dict(name=name,partner=partner,start=date.isoformat(),end=''));previous=date
        if rows:
            for a,b in zip(rows,rows[1:]):a['end']=b['start']
            found.append(rows)
    # Multiple conflicting lists in one article are not unambiguous.
    return found[0] if found and all(x==found[0] for x in found) else []

def article_anchor(raw,text,now):
    # Prefer the publication timestamp rather than assigning January to a stale
    # article. The discovery page only yields recent articles for new IDs.
    dates=re.findall(r'(?:article:published_time|datePublished)["\'\s:=>]*(?:content\s*=\s*["\'])?(20\d\d)[-./](\d{1,2})[-./](\d{1,2})',raw,re.I)
    if not dates:dates=re.findall(r'(20\d\d)[-./](\d{1,2})[-./](\d{1,2})\s+\d{1,2}:\d{2}',text[:4000])
    for parts in dates:
        try:return dt.date(*map(int,parts))
        except ValueError:continue
    return None

def inven_dates(cache,now):
    # Preserve the existing weekly Inven interval. No PickupGG requests here.
    last=cache.get('invenChecked','')
    pickup_known=cache.setdefault('invenPickupArticles',{})
    migrated=cache.get('invenPickupSchema')==1
    if migrated and last and (now-dt.date.fromisoformat(last)).days<7:return
    query=up.quote('카오스 제로 나이트메어')
    s=html.unescape(fetch('https://www.inven.co.kr/search/webzine/top/'+query).decode('utf-8','replace'))
    candidates=list(dict.fromkeys(re.findall(r'(?:/webzine/news/\?[^"<>\s]*?\bnews=|/webzine/wznews\.php\?[^"<>\s]*?\bidx=)(\d+)',s)))[:8]
    # First migration: revisit already-cached Inven articles, including the
    # verified original showcase article; later weeks discover new article IDs.
    known=cache.setdefault('invenArticles',{})
    if not migrated:candidates=list(dict.fromkeys(['324784',*candidates,*list(known)[-8:]]))
    for id in candidates:
        if id in known and id in pickup_known:continue
        url='https://www.inven.co.kr/webzine/news/?news='+id
        try:raw=fetch(url).decode('utf-8','replace')
        except (OSError,ValueError) as exc:
            print('::warning::CZA Inven article unavailable',id,type(exc).__name__);continue
        title=re.search(r'<title>(.*?)</title>',raw,re.S)
        if not title:continue
        if not re.search(r'카오스 제로 나이트메어|카제나',title[1]) or not re.search(r'로드맵|시즌|쇼케이스|브리핑',title[1]):
            known.setdefault(id,[]);pickup_known[id]=[];continue
        text=' '.join(t for k,t in blocks(raw) if k=='text')
        rows=[]
        for m in re.finditer(r'(20\d\d)년\s*[‘\'「]?은하계\s*재해[’\'」]?\s*일정은\s*([^.!?]{1,220})',text):
            for n,mo,day in re.findall(r'시즌\s*(\d+)\s*(?:이|가|은|는)?\s*(\d{1,2})월\s*(\d{1,2})일',m[2]):
                try:rows.append(dict(number=int(n),day=dt.date(int(m[1]),int(mo),int(day)).isoformat(),name='',url=url,rank=1))
                except ValueError:continue
        if rows or id not in known:known[id]=rows
        anchor=article_anchor(raw,text,now)
        if anchor:
            pairs=roadmap_pairs(text,anchor)
            pickup_known[id]=[dict(x,url=url,published=anchor.isoformat()) for x in pairs]
            if pairs:print('CZA Inven roadmap pickup pairs',id,len(pairs))
        elif re.search(r'전투원\s*(?:과|및|·|와)\s*파트너(?:의)?\s*(?:확률\s*업\s*)?(?:구출|픽업)',text):
            print('::warning::CZA roadmap article publication date unavailable',id)
        else:pickup_known[id]=[]
    cache['invenChecked']=now.isoformat()
    cache['invenPickupSchema']=1

def roadmap_records(cache,now):
    # One verified initial snapshot; never substitutes for future collection.
    seed=read(Path(__file__).with_name('cza-roadmap-seed.json'),{})
    base=[dict(x,url=seed['source'],published=seed['published'],periodSource=seed.get('periodSource','')) for x in seed.get('pickups',[])]
    # Reuse the latest dated observation per combatant round, not by position.
    merged={}
    for x in base+[r for a in cache.get('invenPickupArticles',{}).values() for r in a]:
        try:
            start=dt.date.fromisoformat(x['start'])
            end=dt.date.fromisoformat(x['end']) if x.get('end') else None
        except (KeyError,ValueError):continue
        if end and end<now or (now-start).days>120:continue
        key=(x['name'],x['start'])
        if key not in merged or x.get('published','')>=merged[key].get('published',''):
            prior=merged.get(key,{})
            # Preserve separately verified closing date if article omits it.
            merged[key]=dict(x,end=x.get('end') or prior.get('end',''))
    return sorted(merged.values(),key=lambda r:r['start'])

def list_board(pair):
    key,id=pair;size=4 if key=='patch' else 15
    v=api(f'cwms/v3.0/article_group/BOARD/{id}/article/list?page=1&size={size}&summary_yn=Y&sort_type_code=LATEST')
    if not isinstance(v.get('list'),list):raise ValueError('invalid board')
    return key,v['list']
def details(pair):
    kind,x=pair;v=api('cwms/v3.0/article?article_id='+str(x['article_id']))
    if v.get('channel_key')!='kr' or v.get('community_key')!='chaoszeronightmare':raise ValueError('wrong channel')
    return str(x['article_id']),dict(stamp=x['update_datetime'],parsed=patch_doc(v) if kind=='patch' else notice_doc(v))
def eligible(k,title):
    if k=='patch':return True
    if k=='notice':return bool(re.search(r'업데이트\s*점검\s*안내',title) or PREVIEW.search(title))
    if k=='dev':return '개발자' in title
    if k=='gm':return bool(PREVIEW.search(title))
    # Standalone pickup announcement not a gameplay event. Separate events with
    # explicit period and image use the same section-scoped extraction below.
    return bool(PREVIEW.search(title) or (title.startswith('[이벤트]') and not EXCLUDE.search(title)))
def merge_data(cache,old):
    now=dt.datetime.now(KST);events={e['id']:e for e in old.get('events',[]) if e.get('type')!='update' and not (e.get('type')=='event' and EXCLUDE.search(e.get('title','')))}
    maint={};seasons={};combatants=set(old.get('combatants',[]));partners=set(old.get('partners',[]))
    def offer(s):
        n=s['number'];prior=seasons.get(n)
        if not prior or s['rank']>=prior['rank']:seasons[n]=s
    for a in cache.get('invenArticles',{}).values():
        for s in a:offer(s)
    for entry in cache['articles'].values():
        p=entry['parsed'];maint.update(p.get('maintenance',{}));combatants.update(p.get('combatants',[]));partners.update(p.get('partners',[]))
        for s in p.get('seasons',[]):offer(s)
        for r0 in p.get('rows',[]):
            r=dict(r0);prior=tags.previous_round_item(events.values(),r) if r['type']=='pickup' else events.get(r['id'])
            for field,boundary in [('start','czaStartMaintenance'),('end','czaEndMaintenance')]:
                if r.get(boundary) in maint:r[field]=r[boundary]+'T'+maint[r[boundary]]['end' if field=='start' else 'start']
            if prior:
                r['id']=prior['id']
                if r['type']=='pickup':
                    r=tags.reconcile(prior,r)
                    for field in ('image','imageKind','imageSource'):
                        if prior.get(field):r[field]=prior[field]
            events[r['id']]=r
    # Apply later maintenance correction to all older rows, without overriding GG.
    for r in events.values():
        for field,boundary in [('start','czaStartMaintenance'),('end','czaEndMaintenance')]:
            if r.get(boundary) in maint:
                value=r[boundary]+'T'+maint[r[boundary]]['end' if field=='start' else 'start']
                if tags.gg_dates(r).get(field):
                    r.setdefault('noticePeriod',{})[field]=value;tags.prefer(r,tags.gg_dates(r),r['noticePeriod'])
                else:r[field]=value
    for s in seasons.values():
        r=row('update',f"시즌 {s['number']}"+(f" 「{s['name']}」" if s['name'] else ' 업데이트'),s['day'],'',s['url'],seasonNumber=s['number'])
        r['id']=event_id('season',str(s['number']),'')
        r['source']='cza-official' if s['rank']>=3 else 'cza-inven'
        r['preview']=s['rank']<3
        events[r['id']]=r
    for x in roadmap_records(cache,now.date()):
        combatants.add(x['name']);partners.add(x['partner'])
        if x['name'] in partners:continue
        r=row('pickup',x['name'],x['start'],x.get('end',''),x['url'],
              roadmapPublished=x['published'],roadmapPeriodSource=x.get('periodSource') or x['url'],
              pickupKind='new',pickupKindSource='roadmap')
        r.update(source='cza-inven',preview=True)
        prior=tags.previous_round_item(events.values(),r)
        if prior:
            if not prior.get('preview'):continue
            if prior.get('source')=='pickupgg' or tags.gg_dates(prior):
                # Keep GG's actual observations separate from the roadmap's
                # provisional closing date. Never turn the latter into GG data.
                dates=tags.gg_dates(prior)
                prior['ggPeriod']=dates
                if not prior.get('end') and r.get('end'):prior['end']=r['end']
                continue
            if prior.get('roadmapPublished','')>r['roadmapPublished']:continue
            r['id']=prior['id']
            for field in ('image','imageKind','imageSource'):
                if prior.get(field):r[field]=prior[field]
        elif any(e.get('type')=='pickup' and tags.identity(e)==tags.identity(r) and
                 abs((dt.date.fromisoformat(e['start'][:10])-dt.date.fromisoformat(r['start'])).days)<=3
                 for e in events.values()):
            continue
        events[r['id']]=r
    # Reject only explicitly classified partners; leave unrelated schedules alone.
    blocked={tags.identity(dict(game=GAME,title=n)) for n in partners}
    events={k:v for k,v in events.items() if not (v.get('type')=='pickup' and tags.identity(v) in blocked)}
    # A new combatant may first appear in PickupGG before the official notice.
    # Reuse only observations from an already authorized query; never query here.
    from pickup_schedule import merge, prefer_observed
    pending=[];known={tags.identity(dict(game=GAME,title=n)) for n in combatants-partners}
    blocked={tags.identity(dict(game=GAME,title=n)) for n in partners}
    for item in old.get('pendingPickupGG',[]):
        if (now.date()-dt.date.fromisoformat(item['observed'])).days>120:continue
        key=dict(game=GAME,title=item['name'],type='pickup')
        identity=tags.identity(key)
        if identity in blocked:continue
        if identity not in known:pending.append(item);continue
        if item['running']:
            matches=[r for r in events.values() if r['type']=='pickup' and tags.identity(r)==identity
                     and r['start'][:10]<=item['observed'] and (not r.get('end') or r['end'][:10]>=item['observed'])]
            if len(matches)!=1:pending.append(item);continue
            r=matches[0];prefer_observed(r,item.get('ggPeriod') or {'end':item['start']})
        else:
            r=dict(key,start=item['start'],end=(item.get('ggPeriod') or {}).get('end',''),preview=True,source='pickupgg',done=False,
                   url='https://pickupgg.com/game/czn',pickupKind='rerun' if item['rerun'] else 'new',pickupKindSource='pickupgg')
            r['id']=event_id('pickup',r['title'],r['start'][:10])
            allrows=list(events.values());merge(allrows,r);events={r['id']:r for r in allrows}
    tags.classify(events.values(),old.get('events',[]))
    doc=dict(schema=1,game=GAME,events=sorted(events.values(),key=lambda r:(r['start'],r['id'])),combatants=sorted(combatants-partners),partners=sorted(partners))
    if pending:doc['pendingPickupGG']=pending
    return doc
def decorate(doc,archive):
    # Exact official PV title, one character only; never choose a partner or
    # a seasonal PV. Existing art survives archive expiry / reruns.
    candidates={}
    for v in archive:
        m=re.fullmatch(r'(?:\[카오스 제로 나이트메어\]\s*)?(.+?)\s+캐릭터\s*PV(?:\s*[|｜]\s*카오스 제로 나이트메어)?',v.get('title',''),re.I)
        if m and v.get('thumbnail16x9') and v.get('game')==GAME:
            name=m[1].strip('「」『』[] ')
            if name not in candidates or v['start']>candidates[name]['start']:candidates[name]=v
    existing={}
    for e in doc['events']:
        if e['type']=='pickup' and e.get('imageKind')=='official-card' and re.fullmatch(r'https://i.ytimg.com/vi/[\w-]{11}/maxresdefault.jpg',e.get('image','')) and e.get('imageSource','').startswith('https://www.youtube.com/watch?v='):
            existing[e['title']]=dict(image=e['image'],imageKind=e['imageKind'],imageSource=e['imageSource'])
    for e in doc['events']:
        if e['type']!='pickup':continue
        v=candidates.get(e['title'])
        if v:e.update(image=v['thumbnail16x9'],imageKind='official-card',imageSource=v['url'])
        elif e['title'] in existing and not e.get('image'):e.update(existing[e['title']])
    return doc
def finish():
    import collect_videos as v
    doc=read(DATA,{})
    if not doc:return
    archive=v.fresh_rows(v.cache_read().get(GAME,{}))[0]
    decorate(doc,archive)
    if doc!=read(DATA,{}):save(DATA,doc)
def main():
    cache=read(CACHE,{'articles':{}});old=read(DATA,{'events':[]});now=dt.datetime.now(KST).date()
    jobs=[]
    with cf.ThreadPoolExecutor(max_workers=3) as ex:
        for k,rows in ex.map(list_board,BOARDS.items()):
            for x in rows:
                if eligible(k,x['title']) and cache['articles'].get(str(x['article_id']),{}).get('stamp')!=x['update_datetime']:jobs.append((k,x))
        for id,entry in ex.map(details,jobs):cache['articles'][id]=entry
    try:inven_dates(cache,now)
    except Exception as e:print('::warning::CZA Inven unavailable',type(e).__name__)
    doc=merge_data(cache,old)
    if not doc['events']:raise ValueError('CZA no verified schedules')
    save(CACHE,cache);save(DATA,doc);finish()
    print('CZA notices',len(cache['articles']),'events',len(doc['events']))
def test():
    r=range_of([('text','◆ 기간'),('text','→ 2026/12/23 점검 종료 후 ~ 2027/01/13 점검 시작 전')])
    assert r==('2026-12-23','2027-01-13','14:00','09:00',True,True),r
    assert EXCLUDE.search('가상 전술 시뮬레이션 [에테아]')
    doc={'events':[{'game':'cza','type':'pickup','title':'에테아'},{'game':'cza','type':'pickup','title':'다른 전투원'}]}
    pv=dict(game='cza',title='[카오스 제로 나이트메어] 에테아 캐릭터 PV',thumbnail16x9='https://i.ytimg.com/vi/tnr6FUPC_us/maxresdefault.jpg',url='https://www.youtube.com/watch?v=tnr6FUPC_us',start='2026-12-23')
    decorate(doc,[pv]);assert doc['events'][0].get('image')==pv['thumbnail16x9'] and not doc['events'][1].get('image')
    doc['events'].append({'game':'cza','type':'pickup','title':'에테아'});decorate(doc,[]);assert doc['events'][-1].get('image')==pv['thumbnail16x9']
    from pickup_schedule import due
    start=dt.datetime(2027,3,10,20,tzinfo=KST);now=start+dt.timedelta(hours=5)
    row=dict(game='cza',type='broadcast',source='cza-official',confirmedPreview=True,title='시즌 7 프리뷰 방송',start=start.strftime('%Y-%m-%dT%H:%M'))
    state={'ready':{'cza':'2026-12-29T00:00:00+09:00'},'attempts':{}}
    assert due('cza',[row],now,state)=='cza|season|7'
    assert due('cza',[row],start+dt.timedelta(hours=2),state) is None
    state['attempts']['cza|season|7']={'count':2,'at':now.isoformat()}
    assert due('cza',[row],now+dt.timedelta(hours=2),state) is None
    text="신규 전투원과 파트너의 확률업 구출은 12월 23일 '테스트갑'·'파트너갑', 1월 13일 '테스트을'·'파트너을', 2월 3일 '테스트병'·'파트너병' 순으로 진행한다."
    pairs=roadmap_pairs(text,dt.date(2026,12,19))
    assert [(r['name'],r['partner'],r['start'],r['end']) for r in pairs]==[
        ('테스트갑','파트너갑','2026-12-23','2027-01-13'),
        ('테스트을','파트너을','2027-01-13','2027-02-03'),
        ('테스트병','파트너병','2027-02-03','')],pairs
    assert not roadmap_pairs(text.replace('전투원과 파트너','파트너와 전투원'),dt.date(2026,12,19))
    assert article_anchor('<meta property="article:published_time" content="2026-12-19T20:00:00">','',dt.date(2026,12,30))==dt.date(2026,12,19)
    print('CZA parser tests passed')
if __name__=='__main__':
    if '--test' in sys.argv:test()
    elif '--finish' in sys.argv:finish()
    else:main()
