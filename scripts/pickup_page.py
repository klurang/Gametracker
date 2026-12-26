"""Read only visible pickup names, game links, tags and dates from one calendar."""
import datetime as dt
import re
import json
from pathlib import Path

READ = """() => Array.from(document.querySelectorAll('.ns-group')).flatMap(group=>{
 const first=group.querySelector('.ns-when')?.innerText||'';
 return Array.from(group.querySelectorAll('.ns-row')).map(row=>{
 const info=row.querySelector('.ns-name');
 return [row.querySelector('a[href^="/game/"]')?.getAttribute('href'),
 info?.querySelector('b')?.innerText, (row.querySelector('.ns-when')?.innerText||'').trim()||first,
 (row.innerText||'').split(/\\s+/).includes('복각'), row.classList.contains('is-running'),
 row.classList.contains('is-forecast')||/해외 기준|미정|전반 예상|후반 예상/.test(info?.innerText||''),
 Array.from(row.querySelectorAll('*')).some(el=>[el.innerText,el.title,el.getAttribute('aria-label')].some(v=>v?.trim()==='무료'))
   || (row.innerText||'').split(/\\s+/).includes('무료'),
 row.querySelector('a[href^="/game/"] img')?.alt||row.querySelector('a[href^="/game/"]')?.title||''];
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
            res=page.goto('https://pickupgg.com/',wait_until='domcontentloaded',timeout=35000)
            if not res or res.status!=200:raise ValueError('calendar unavailable')
            try:return extract(page)
            finally:
                if not Path('pickup-view.json').exists() and page.locator('.ns-row').count():
                    Path('pickup-view.json').write_text(json.dumps(page.evaluate(READ),ensure_ascii=False))
        finally:browser.close()

def day(text,today):
    if '오늘' in text:return today
    m=re.search(r'(\d{1,2})/(\d{1,2})',text)
    if not m:return
    for year in (today.year,today.year+1):
        try:d=dt.date(year,int(m[1]),int(m[2]))
        except ValueError:continue
        if 0<=(d-today).days<=120:return d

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
        if not g or not name or guess:continue
        d=day(text,today)
        if not d:continue
        stamp=d.isoformat()
        if not running and '점검' not in text and '예상' not in text and '예정' not in text:
            m=re.search(r'\b([01]?\d|2[0-3]):([0-5]\d)\b',text)
            if m:stamp+='T'+m[1].zfill(2)+':'+m[2]
        key=(g,name,running,stamp)
        if key in seen:
            if seen[key]!=rerun:raise ValueError('conflicting tags')
            continue
        seen[key]=rerun
        out[g].append((name,stamp,rerun,running))
    return out
