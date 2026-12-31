"""Read only visible pickup names, game links, tags and dates from one calendar."""
import datetime as dt
import re
import json
from pathlib import Path

READ = """() => Array.from(document.querySelectorAll('.ns-group')).flatMap(group=>{
 const first=group.querySelector('.ns-when');
 return Array.from(group.querySelectorAll('.ns-row')).map(row=>{
 const info=row.querySelector('.ns-name');
 const cell=row.querySelector('.ns-when');
 const when=cell?.innerText?.trim()?cell:first;
 const date=when?.innerText?.trim()||'';
 const hints=[when?.title,when?.getAttribute('aria-label'),
   ...Array.from(row.querySelectorAll('time,.ns-when [title],.ns-when [aria-label]')).flatMap(x=>[x.innerText,x.title,x.getAttribute('aria-label')])].filter(Boolean);
 return [row.querySelector('a[href^="/game/"]')?.getAttribute('href'),
 info?.querySelector('b')?.innerText, date,
 (row.innerText||'').split(/\\s+/).includes('복각'), row.classList.contains('is-running'),
 row.classList.contains('is-forecast')||/해외 기준|미정|전반 예상|후반 예상/.test(info?.innerText||''),
 Array.from(row.querySelectorAll('*')).some(el=>[el.innerText,el.title,el.getAttribute('aria-label')].some(v=>v?.trim()==='무료'))
   || (row.innerText||'').split(/\\s+/).includes('무료'),
 row.querySelector('a[href^="/game/"] img')?.alt||row.querySelector('a[href^="/game/"]')?.title||'',hints];
 });
})"""

def extract(page):
    from playwright.sync_api import TimeoutError as BrowserTimeout
    # The first-run chooser can mount after the calendar becomes interactive.
    skip=page.get_by_role('button',name=re.compile(r'^건너\s*뛰기$')).first
    backdrop=page.locator('.ns-onb-backdrop').first
    def dismiss():
        skip.click(timeout=2200)
        backdrop.wait_for(state='hidden',timeout=2200)
    page.add_locator_handler(skip,dismiss)
    def settle():
        if skip.is_visible():page.locator(".ns-row .ns-name b").first.click(trial=True,timeout=5500)
    page.locator('.ns-row .ns-name b').first.wait_for(timeout=30000)
    settle()
    def control(label):
        box=page.get_by_role('checkbox',name=label,exact=True)
        return box if box.count() else page.get_by_role('button',name=label,exact=True)
    def toggle(label,yes):
        for attempt in range(2):
            settle()
            box=control(label)
            pressed=box.get_attribute('aria-pressed',timeout=3500)
            if pressed is None:
                if box.is_checked(timeout=2000)==yes:return
            elif pressed==str(yes).lower():return
            if attempt:raise ValueError('Unexpected filter state: '+label)
            box.click(timeout=6500)
            page.wait_for_timeout(150)
    def planned_view():
        toggle('진행 중',False)
        toggle('신규',True)
        toggle('복각',True)
        page.wait_for_timeout(650)
        if skip.is_visible():
            settle()
            toggle('진행 중',False)
            toggle('신규',True)
            toggle('복각',True)
            page.wait_for_timeout(650)
        return page.evaluate(READ)
    planned=planned_view()
    if not planned or any(r[4] for r in planned):raise ValueError('schedule view')
    Path('pickup-view.json').write_text(json.dumps(planned,ensure_ascii=False))
    try:
        toggle('진행 중',True)
        page.wait_for_selector('.ns-row.is-running',timeout=10000)
        running=[r for r in page.evaluate(READ) if r[4]]
        if not running:raise ValueError('no running rows')
    except (BrowserTimeout,ValueError) as exc:
        print('::warning::Pickup running view unavailable; retaining planned rows:',len(planned),type(exc).__name__)
        return planned
    print('Pickup calendar planned',len(planned),'running',len(running))
    return planned+running

def schedule_response(response):
    from urllib.parse import urlsplit
    u=urlsplit(response.url)
    return (u.scheme=='https' and u.path.endswith('/rest/v1/events') and response.ok
            and response.request.resource_type in ('fetch','xhr'))

def period_stamp(date, time=''):
    try:
        if not isinstance(date,str) or dt.date.fromisoformat(date).isoformat()!=date:return ''
    except ValueError:
        return ''
    if isinstance(time,str) and re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d(?::[0-5]\d)?',time):
        return date+'T'+time[:5]
    return date

def add_end_times(cards,responses,today):
    """Match both boundaries from the existing calendar response to visible rows."""
    import unicodedata
    def norm(s):
        return re.sub(r'[\s·・\u200b\ufeff]','',unicodedata.normalize('NFKC',s).casefold())
    def path_key(path):
        slug=path.removeprefix('/game/') if isinstance(path,str) else ''
        if slug in ('arknightsendfield','arknights-endfield'):slug='endfield'
        if slug in ('cza','chaos-zero-nightmare','chaoszeronightmare'):slug='czn'
        if slug in ('goddessofvictorynikke','goddess-of-victory-nikke'):slug='nikke'
        return slug
    periods={}
    current=today.isoformat()
    for response in responses:
        try:
            events=response.json()
        except Exception:
            continue
        if not isinstance(events,list):continue
        for e in events:
            if not isinstance(e,dict) or e.get('type') not in ('pickup','rerun'):continue
            if e.get('category')!='pickup' or e.get('subtype')=='free' or e.get('is_forecast') or e.get('status')!='confirmed':continue
            start=period_stamp(e.get('start_date'),e.get('start_time'))
            end=period_stamp(e.get('end_date'),e.get('end_time'))
            if not start or end and end[:10]<start[:10]:continue
            if not isinstance(e.get('characters'),list):continue
            estimated='예상 종료' in (e.get('note') or '')
            for name in e['characters']:
                if not isinstance(name,str):continue
                for running,anchor in ((False,start),(True,end)):
                    if running and (not end or not start[:10]<=current<=end[:10]):continue
                    if not running and start[:10]<current:continue
                    key=(path_key(e.get('game_id')),norm(name),running,anchor[:10])
                    periods.setdefault(key,set()).add((start,end,estimated))
    hits=0
    for row in cards:
        if len(row)!=9 or row[5] or row[6] or not row[1]:continue
        d=day(row[2],today)
        if not d:continue
        options=periods.get((path_key(row[0]),norm(row[1]),bool(row[4]),d.isoformat()),set())
        if len(options)!=1:continue
        start,end,estimated=next(iter(options))
        row.append(dict(start=start,end=end,estimated=estimated or bool(row[4] and '예상' in row[2])))
        hits+=1
    print('Pickup calendar matched full periods:',hits)
    return cards

def capture():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        browser=pw.chromium.launch(headless=True)
        try:
            page=browser.new_page(timezone_id='Asia/Seoul',locale='ko-KR',service_workers='block')
            def route(r):
                q=r.request
                if q.resource_type in ('image','media','font') or any(x in q.url for x in ('googletagmanager.com','googlesyndication.com','google-analytics.com','doubleclick.net')):
                    return r.abort()
                return r.continue_()
            page.route('**/*',route)
            responses=[]
            page.on('response',lambda r:responses.append(r) if schedule_response(r) else None)
            res=page.goto('https://pickupgg.com/',wait_until='domcontentloaded',timeout=35000)
            if not res or res.status!=200:raise ValueError('calendar unavailable')
            try:
                cards=extract(page)
                from zoneinfo import ZoneInfo
                return add_end_times(cards,responses,dt.datetime.now(ZoneInfo('Asia/Seoul')).date())
            finally:
                if not Path('pickup-view.json').exists() and page.locator('.ns-row').count():
                    Path('pickup-view.json').write_text(json.dumps(page.evaluate(READ),ensure_ascii=False))
        finally:browser.close()

def day(text,today):
    if '오늘' in text:return today
    if '내일' in text:return today+dt.timedelta(days=1)
    m=re.search(r'(?<!\d)(\d{1,2})\s*(?:/|월)\s*(\d{1,2})(?!\d)',text)
    if not m:return
    for year in (today.year,today.year+1):
        try:d=dt.date(year,int(m[1]),int(m[2]))
        except ValueError:continue
        if 0<=(d-today).days<=120:return d

def clock(text):
    if re.search(r'예상|미정|남음|카운트다운|\d+:\d+:\d+',text):return ''
    times=set()
    for m in re.finditer(r'(?<!\d)(오전|오후)?\s*([01]?\d|2[0-3])(?:\s*:\s*([0-5]\d)(?!\d)|시(?:\s*([0-5]?\d)분)?)',text):
        mode,h,mm,minute=m.groups()
        h=int(h)
        if mode:
            if not 1<=h<=12:continue
            h=h%12+12*(mode=='오후')
        times.add(f'{h:02d}:{int(mm or minute or 0):02d}')
    return times.pop() if len(times)==1 else ''

def parse(rows,games,today):
    out={g:[] for g in games}
    bypath={'/game/'+slug:g for g,slug in games.items()}
    seen={}
    for path,name,text,rerun,running,guess,*attrs in rows:
        if attrs and attrs[0]:continue
        g=bypath.get(path)
        if not g and 'endfield' in games and (path in ('/game/arknightsendfield','/game/arknights-endfield') or
             len(attrs)>1 and re.sub(r'[: ]','',str(attrs[1])) in ('명일방주엔드필드','엔드필드','ArknightsEndfield')):
            g='endfield'
        if not g and 'cza' in games and (path in ('/game/cza','/game/czn','/game/chaos-zero-nightmare','/game/chaoszeronightmare') or len(attrs)>1 and re.sub(r'[:\s-]','',str(attrs[1])).casefold() in ('카오스제로나이트메어','카제나','chaoszeronightmare','czn')):g='cza'
        if not g and 'nikke' in games and (path in ('/game/goddessofvictorynikke','/game/goddess-of-victory-nikke') or len(attrs)>1 and re.sub(r'[:\s-]','',str(attrs[1])).casefold() in ('승리의여신니케','니케','nikke','goddessofvictorynikke')):g='nikke'
        if not g or not name or guess:continue
        d=day(text,today)
        if not d:continue
        stamp=d.isoformat()
        if not re.search('예상|미정|예정',text):
            t=clock(text)
            if not t and len(attrs)>2 and isinstance(attrs[2],list):
                options={clock(h) for h in attrs[2] if isinstance(h,str) and day(h,today)==d}
                options.discard('')
                if len(options)==1:t=options.pop()
            if t:stamp+='T'+t
        if len(attrs)>3 and isinstance(attrs[3],dict):
            anchor=attrs[3].get('end' if running else 'start','')
            if re.fullmatch(stamp[:10]+r'T(?:[01]\d|2[0-3]):[0-5]\d',anchor):stamp=anchor
        key=(g,name,running,stamp)
        if key in seen:
            if seen[key]!=rerun:raise ValueError('conflicting tags')
            continue
        seen[key]=rerun
        out[g].append((name,stamp,rerun,running))
    return out


def observed_periods(rows,games,today):
    """Keep the existing parse contract; expose full periods by parsed row key."""
    result={}
    conflicts=set()
    for row in rows:
        if len(row)<10 or not isinstance(row[9],dict):continue
        for g,items in parse([row],games,today).items():
            for name,stamp,rerun,running in items:
                key=(g,name,running,stamp)
                meta=row[9]
                dates={}
                for field in ('start','end'):
                    value=meta.get(field,'')
                    if isinstance(value,str) and period_stamp(value[:10],value[11:] if len(value)>10 else '')==value and value:
                        dates[field]=value
                anchor='end' if running else 'start'
                if dates.get(anchor,'')[:10]!=stamp[:10]:continue
                dates[anchor]=stamp
                if dates.get('start') and dates.get('end') and dates['end'][:10]<dates['start'][:10]:continue
                item=(dates,bool(meta.get('estimated')))
                if key in result and result[key]!=item:conflicts.add(key)
                result[key]=item
    return {k:v for k,v in result.items() if k not in conflicts}
