"""One shared response per batch. No network calls in official collectors."""
import datetime as dt
import hashlib

import json
import os
import re
import subprocess

from pathlib import Path
from zoneinfo import ZoneInfo

import pickup_kind as tags

KST = ZoneInfo('Asia/Seoul')
GAMES = {'nikke':'nikke','cza':'czn','zzz':'zzz','endfield':'endfield','ww':'wuwa','nte':'nte','silver':'silverpalace','azur':'azurpromilia'}
STATE = Path('data/pickup-schedule-state.json')
TICK = '33 15-21 * * *'
KINDS = {'new':'new','신규':'new','픽업':'new','rerun':'rerun','복각':'rerun'}

def save(path, data):
    tmp=path.with_suffix('.tmp')
    tmp.write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    tmp.replace(path)

def reserve(state):
    # Push before opening the connection. A crash, timeout or rejected push
    # cannot cause an uncounted fetch on the next workflow.
    save(STATE,state)
    def git(*args):
        subprocess.run(['git',*args],check=True)
    git('add',str(STATE))
    git('-c','user.name=github-actions[bot]','-c','user.email=41898282+github-actions[bot]@users.noreply.github.com',
        'commit','--only','-m','Reserve pickup schedule batch','--',str(STATE))
    git('push','origin','HEAD:main')

import pickup_page

def apply_cards(cards,docs,targets,today):
    parsed=pickup_page.parse(cards,{g:GAMES[g] for g in targets},today)
    valid=set()
    periods=pickup_page.observed_periods(cards,{g:GAMES[g] for g in targets},today)
    for g,items in parsed.items():
        events=docs[g]['events']
        for name,start,rerun,running in sorted(items,key=lambda r:r[3]):
            key=dict(game=g,title=name,type='pickup')
            observed,estimated=periods.get((g,name,running,start),({},False))
            observed=dict(observed,**{'end' if running else 'start':start})
            if g=='cza':
                names={tags.identity(dict(game=g,title=n)) for n in docs[g].get('combatants',[])}
                if tags.identity(key) not in names:
                    partners={tags.identity(dict(game=g,title=n)) for n in docs[g].get('partners',[])}
                    if tags.identity(key) not in partners:
                        # Keep the authorized observation without displaying an
                        # unverified character, for the next official patch.
                        pending=docs[g].setdefault('pendingPickupGG',[])
                        item=dict(name=name,start=start,rerun=rerun,running=running,observed=today.isoformat(),ggPeriod=observed)
                        if item not in pending:pending.append(item)
                    print('::warning::CZA pickup deferred (not verified combatant):',name);continue
            if running:
                matches=[e for e in events if e.get('type')=='pickup' and tags.identity(e)==tags.identity(key)
                         and e.get('start') and e['start'][:10]<=today.isoformat()
                         and (not e.get('end') or e['end'][:10]>=today.isoformat() or abs((dt.date.fromisoformat(e['end'][:10])-dt.date.fromisoformat(start[:10])).days)<=3)]
                if len(matches)==1:
                    e=matches[0]
                    prefer_observed(e,observed,estimated if (g,name,running,start) in periods else None)
                    if g!='endfield' or not isinstance(targets,dict) or not targets[g].startswith(g+'|'):valid.add(g)
                continue
            if isinstance(targets,dict) and targets[g].startswith('repair|'):continue
            row=dict(key,start=start,end=observed.get('end',''),ggPeriod=observed,preview=True,source='pickupgg',code='',note='',done=False,
                url='https://pickupgg.com/game/'+GAMES[g],pickupKind='rerun' if rerun else 'new',pickupKindSource='pickupgg')
            row['id']=g+'-'+hashlib.sha256('|'.join((*tags.identity(row),start[:10])).encode()).hexdigest()[:20]
            if estimated:row['ggEndEstimated']=True
            merge(events,row)
            if tags.previous_round_item(events,row):valid.add(g)
        print('Pickup calendar',g,len(items),'observations')
    return valid

def endfield_due(rows,now,state):
    if now.hour>=7:return
    day=now.date()-dt.timedelta(days=1)
    key='endfield|preview|'+day.isoformat()
    item=state['attempts'].get(key,{})
    if item.get('ok') or item.get('count',0)>=2:return
    if item and now-dt.datetime.fromisoformat(item['at'])<dt.timedelta(hours=2):return
    signals=[]
    for e in rows:
        if e.get('game')!='endfield' or e.get('type')!='broadcast' or e.get('source') not in ('endfield-official','official-youtube'):continue
        if not e.get('confirmedPreview') and not re.search(r'미리\s*보기|프리뷰|버전.{0,35}(특별|공개|공식)\s*방송',e.get('title','')):continue
        if not e.get('confirmedPreview') and not e.get('airedAt'):continue
        try:
            when=dt.datetime.fromisoformat(e.get('airedAt') or e['start'])
            when=when.astimezone(KST) if when.tzinfo else when.replace(tzinfo=KST)
        except (ValueError,KeyError,TypeError):continue
        if (when-dt.timedelta(hours=7)).date()==day:signals.append(when)
    if signals and now-max(signals)>=dt.timedelta(hours=3):return key

def nikke_due(doc, rows, now, state, entry):
    if 'nikke' not in state['ready']:return None
    since=dt.datetime.fromisoformat(state['ready']['nikke'])
    broadcasts=[]
    for r in rows:
        if r.get('type')!='broadcast' or not r.get('confirmedPreview'):continue
        try:
            start=dt.datetime.fromisoformat(r.get('airedAt') or r['start'])
            start=start.astimezone(KST) if start.tzinfo else start.replace(tzinfo=KST)
        except (ValueError,KeyError,TypeError):continue
        if start<=now:broadcasts.append(start)
    def available(key):
        item=state['attempts'].get(key,{})
        return not item.get('ok') and item.get('count',0)<2 and (not item or now-dt.datetime.fromisoformat(item['at'])>=dt.timedelta(hours=2))
    if now.hour<7:
        for start in sorted(broadcasts,reverse=True):
            key='nikke|broadcast|'+start.date().isoformat()
            if start>since and (now.date()-start.date()).days==1 and now-start>=dt.timedelta(hours=3) and available(key):return key
    # New advance notice with actual pickup sections, only on the existing
    # hourly/full collector, never a new schedule or a per-hour external poll.
    if entry not in ('cloudflare-due-backup','nikke-notice-schedule'):return None
    for item in sorted(doc.get('updateNotices',[]),key=lambda x:x['posted'],reverse=True):
        posted=dt.datetime.fromisoformat(item['posted'])
        if posted.tzinfo is None:posted=posted.replace(tzinfo=KST)
        update=dt.datetime.fromisoformat(item['update']).replace(tzinfo=KST)
        if not (since<posted<=now and now<=update+dt.timedelta(days=1)):continue
        # If a broadcast already introduced this update, the ordinary
        # midnight round owns the query instead of consuming a second budget.
        if any(posted-dt.timedelta(days=7)<=b<=update for b in broadcasts):continue
        key='nikke|notice|'+item['id']
        if available(key):return key
    return None

def due(game,rows,now,state):
    if game=='endfield':return endfield_due(rows,now,state)
    if game=='cza':
        if game not in state['ready'] or now.hour>=7:return None
        since=dt.datetime.fromisoformat(state['ready'][game]); candidates={}
        for e in rows:
            if e.get('game')!=game or e.get('type')!='broadcast' or not e.get('confirmedPreview') or e.get('source') not in ('cza-official','official-youtube'):continue
            m=re.fullmatch(r'시즌 (\d+) 프리뷰 방송',e.get('title',''))
            if not m:continue
            try:start=dt.datetime.fromisoformat(e['start']).replace(tzinfo=KST)
            except (KeyError,ValueError):continue
            key='cza|season|'+m[1];candidates[key]=max(start,candidates.get(key,start))
        for key,start in candidates.items():
            if start<=since or (now.date()-start.date()).days!=1 or now-start<dt.timedelta(hours=3):continue
            item=state['attempts'].get(key,{})
            if item.get('ok') or item.get('count',0)>=2:continue
            if item and now-dt.datetime.fromisoformat(item['at'])<dt.timedelta(hours=2):continue
            return key
        return None
    if game not in state['ready']:return None
    since=dt.datetime.fromisoformat(state['ready'][game])
    candidates={}
    for e in rows:
        if e.get('game')!=game or e.get('type')!='broadcast' or e.get('source') not in (game+'-official','official-youtube'):continue
        title=e.get('title','')
        v=re.search(r'(\d+\.\d+)\s*버전',title)
        if not v or not re.search(r'(특별|프리뷰|공식)\s*(?:생)?방송',title):continue
        try:
            if 'T' not in e['start']:continue
            start=dt.datetime.fromisoformat(e['start'])
            start=start.astimezone(KST) if start.tzinfo else start.replace(tzinfo=KST)
        except (KeyError,ValueError,TypeError):continue
        key=game+'|'+v[1]
        candidates[key]=max(start,candidates.get(key,start))
    for key,start in candidates.items():
        if start<=since or (now.date()-start.date()).days!=1 or now.hour>=7:continue
        if now-start<dt.timedelta(hours=3):continue
        item=state['attempts'].get(key,{})
        if item.get('ok') or item.get('count',0)>=2:continue
        if item and now-dt.datetime.fromisoformat(item['at'])<dt.timedelta(hours=2):continue
        return key

def safe_run(env):
    return env.get('GITHUB_REF')=='refs/heads/main' and env.get('GITHUB_RUN_ATTEMPT')=='1'


def automatic_entry(env):
    # Native GitHub cron can be delayed or dropped. Existing Cloudflare hourly
    # dispatches are a backup clock only, not a new pickup polling cadence.
    if env.get('GITHUB_EVENT_NAME')=='schedule' and env.get('GT_CRON')==TICK:return 'github-schedule'
    if env.get('GITHUB_EVENT_NAME')=='schedule' and env.get('GT_CRON') in ('23 0,6,12,18 * * *','23 1-5,7-11,13-17,19-23 * * *'):return 'nikke-notice-schedule'
    if env.get('GITHUB_EVENT_NAME')=='workflow_dispatch':
        if env.get('GT_TASK')=='pickup_tick':return 'eligible-manual-tick'
        if env.get('GT_TASK') in ('cf_hour','cf_full'):return 'cloudflare-due-backup'
    return ''


def eligible_targets(docs,state,now,env):
    if not (safe_run(env) and automatic_entry(env) and env.get('GT_AUTO')=='true' and env.get('GT_PAGE_ALLOWED')=='true'):return {}
    import collect_videos as videos
    cache=videos.cache_read()
    targets={}
    for g,doc in docs.items():
        extra=videos.fresh_rows(cache[g])[1] if g in cache else []
        if g=='endfield':
            p=Path('data/endfield-preview.json')
            post=json.loads(p.read_text()).get('post') if p.exists() else None
            if post:extra.append(dict(type='broadcast',game=g,source='endfield-official',confirmedPreview=True,start=post['at']))
        if g=='nikke':key=nikke_due(doc,doc['events']+extra,now,state,automatic_entry(env))
        elif now.hour<7 and automatic_entry(env)!='nikke-notice-schedule':key=due(g,doc['events']+extra,now,state)
        else:continue
        print('Pickup check',g,now.isoformat(),key or 'not due')
        if key:targets[g]=key
    return targets


def dependency_check():
    # Read-only preflight. Do not reserve attempts, load the page, or request
    # any network resource here. Main repeats the guard after dependencies.
    env=os.environ;now=dt.datetime.now(KST)
    docs={g:json.loads(p.read_text()) for g in GAMES if (p:=Path('data/'+g+'.json')).exists()}
    state=json.loads(STATE.read_text()) if STATE.exists() else dict(attempts={},ready={},collab={})
    init=safe_run(env) and env.get('GITHUB_EVENT_NAME')=='workflow_dispatch' and env.get('GT_TASK')=='pickup_init' and env.get('GT_PAGE_ALLOWED')=='true'
    targets=eligible_targets(docs,state,now,env)
    raw=env.get('GT_INIT','').strip().lower()
    print('Pickup auto entry:',automatic_entry(env) or 'none','eligible:',','.join(targets) or 'none')
    if env.get('GITHUB_OUTPUT'):
        with open(env['GITHUB_OUTPUT'],'a') as f:
            print('required='+str(bool(init or targets)).lower(),file=f)
            print('endfield='+str('endfield' in targets or bool(init and ('endfield' in re.split(r'[,，\s]+',raw) or raw=='all'))).lower(),file=f)


def prefer_observed(e,incoming,estimated=None):
    dates=tags.gg_dates(e)
    for field,value in incoming.items():
        old=dates.get(field,'')
        if value and not (len(value)==10 and old[:10]==value and len(old)>10):
            dates[field]=value
    tags.prefer(e,dates)
    if incoming.get('end'):
        e.pop('versionEndKind',None)
        if estimated is not None:
            if estimated:e['ggEndEstimated']=True
            else:e.pop('ggEndEstimated',None)
    return e

def merge(events,row):
    prior=tags.previous_round_item(events,row)
    if prior:
        prefer_observed(prior,tags.gg_dates(row),bool(row.get('ggEndEstimated')) if row.get('end') else None)
        if not prior.get('preview') or prior.get('pickupKindSource')=='notice':
            if not tags.explicit(prior):
                prior.update(pickupKind=row['pickupKind'],pickupKindSource='pickupgg')
            return
        if tags.explicit(prior)!='collab':
            prior.update(pickupKind=row['pickupKind'],pickupKindSource='pickupgg')
        return
    for e in events:
        if e.get('type')=='pickup' and tags.identity(e)==tags.identity(row) and e['start'][:10]<=(row['end'] or row['start'])[:10] and (e.get('end') or e['start'])[:10]>=row['start']:
            print('::warning::Ambiguous pickup round',row['game'],row['title'])
            return
    events.append(prefer_observed(dict(row),tags.gg_dates(row)))

def remember(state,docs):
    saved=state['collab']
    for game,doc in docs.items():
        rows=[e for e in doc['events'] if e.get('type')=='pickup' and e.get('game')==game]
        for e in rows:
            if tags.explicit(e)=='collab':
                name=tags.identity(e)[1]
                if name not in saved.setdefault(game,[]):saved[game].append(name)
        for e in rows:
            if tags.identity(e)[1] in saved.get(game,[]) and e.get('pickupKind')!='collab':
                e.update(pickupKind='collab',pickupKindSource='collab-memory')

def active(rows,today):
    day=today.isoformat()
    for e in rows:
        if e.get('type')!='pickup' or not e.get('start') or e['start'][:10]>day:continue
        if e.get('end') and e['end'][:10]<day:continue
        yield e

def pending_ends(doc,today):
    for e in active(doc['events'],today):
        if not e.get('id') or len(e.get('end') or '')>10:continue
        if (today-dt.date.fromisoformat(e['start'][:10])).days<=60:
            yield e['game']+'|'+e['id']+'|'+e['start'][:10]

def batch(state,docs,targets,now,commit,request):
    if not targets:return
    for key in targets.values():
        entry=state['attempts'].setdefault(key,{'count':0})
        entry.update(count=entry['count']+1,at=now.isoformat())
        entry.pop('ok',None)
        entry.pop('partial',None)
    # Reserve once per active round, even on a timeout. A manual refresh
    # remains possible. Do not create any additional Actions runs.
    checks=state.setdefault('endChecks',{})
    for game in targets:
        for token in pending_ends(docs[game],now.date()):checks[token]=now.date().isoformat()
    state['endChecks']={k:v for k,v in checks.items() if v>=(now.date()-dt.timedelta(days=90)).isoformat()}
    commit(state)
    cards=request()
    Path('pickup-view.json').write_text(json.dumps(cards,ensure_ascii=False))
    valid=apply_cards(cards,docs,targets,now.date())
    for game,key in targets.items():
        # A planned row alone cannot verify a pending, maintenance-bound end.
        missing=[e for e in docs[game]['events'] if e.get('type')=='pickup'
                 and (e.get('untilUpdate') or len(e.get('end') or '')<=10) and e.get('start') and e['start'][:10]<=now.date().isoformat()
                 and (not e.get('end') or e['end'][:10]>=now.date().isoformat())
                 and not tags.gg_dates(e).get('end')]
        incomplete_planned=[e for e in docs[game]['events'] if e.get('type')=='pickup' and e.get('preview') and e.get('start','')[:10]>now.date().isoformat() and tags.gg_dates(e).get('start') and not tags.gg_dates(e).get('end')]
        if game=='nikke' and key.startswith('nikke|notice|'):
            signal=next((n for n in docs[game].get('updateNotices',[]) if key=='nikke|notice|'+n['id']),{})
            expected={tags.identity(dict(game=game,title=n)) for n in signal.get('pickups',[])}
            observed={tags.identity(e) for e in docs[game]['events'] if e.get('type')=='pickup' and e.get('end','')[:10]>=now.date().isoformat() and tags.gg_dates(e).get('start') and tags.gg_dates(e).get('end')}
            if expected-observed:
                state['attempts'][key]['partial']=True
                print('::warning::NIKKE advance notice pickup period not fully confirmed',len(expected-observed))
                continue
        if game=='nikke' and key.startswith('nikke|broadcast|') and not any(e.get('type')=='pickup' and e.get('start','')[:10]>now.date().isoformat() and tags.gg_dates(e).get('start') and tags.gg_dates(e).get('end') for e in docs[game]['events']):
            state['attempts'][key]['partial']=True
            print('::warning::NIKKE post-broadcast planned pickups not yet confirmed')
            continue
        if (missing or incomplete_planned) and game in valid:
            state['attempts'][key]['partial']=True
            print('::warning::Pickup schedule incomplete',game,'missing running ends',len(missing),'missing planned ends',len(incomplete_planned))
            continue
        if game in valid:
            state['attempts'][key].pop('partial',None)
            state['attempts'][key]['ok']=True
            state['ready'].setdefault(game,now.isoformat())
        else:print('::warning::No verified schedule for',game)
    if not valid:
        if any(key.startswith('init|') for key in targets.values()):
            raise RuntimeError('No verified pickups. See pickup observations artifact.')
        print('::warning::No verified planned pickups. Retry only inside remaining budget.')
    if 'endfield' in valid:
        p=Path('data/endfield-preview.json')
        if p.exists():
            import endfield_preview as preview
            saved=json.loads(p.read_text())
            if saved.get('guide'):preview.decorate(docs['endfield'],saved['guide'])
            if saved.get('post'):
                try:preview.complete_gg_pickups(docs['endfield'],saved['post'])
                except Exception as ex:print('::warning::Endfield pickup preview art',type(ex).__name__,str(ex)[:100])
                preview.write(p,saved)
    if 'zzz' in valid:
        p=Path('data/zzz-preview.json')
        if p.exists():
            import zzz_preview
            zzz_preview.decorate({e['id']:e for e in docs['zzz']['events']},json.loads(p.read_text()).get('images',{}))
    return valid

def restore_observed(snapshot,docs):
    # The old collector dropped observations when an official row already existed.
    # Restore only an unambiguous matching boundary. Never create historical pickups.
    day=dt.date(2026,12,22)
    parsed=pickup_page.parse(snapshot,{g:GAMES[g] for g in docs},day)
    for g,items in parsed.items():
        for name,value,_,running in items:
            field='end' if running else 'start'
            key=tags.identity(dict(game=g,title=name))
            matches=[e for e in docs[g]['events'] if e.get('type')=='pickup'
                     and tags.identity(e)==key and e.get(field)
                     and e[field][:10]==value[:10]]
            if len(matches)!=1:continue
            e=matches[0]
            dates=tags.gg_dates(e)
            if field not in dates:
                dates[field]=value
                tags.prefer(e,dates)

def review(state,docs,summary,today):
    from urllib.parse import urlsplit
    import html
    def safe(s):return html.escape(str(s)).replace('|','&#124;').replace('\n',' ').replace('\r',' ')
    def period(d):return ' ~ '.join((d.get(k) or '—').replace('T',' ') for k in ('start','end'))
    names={'nikke':'승리의 여신: 니케','cza':'카오스 제로 나이트메어','zzz':'젠레스 존 제로','ww':'명조','nte':'이환','silver':'실버 팰리스','azur':'아주르 프로밀리아','endfield':'엔드필드'}
    before=state.get('periodConflicts',{})
    pending={}
    rows=[]
    for game,doc in docs.items():
        for e in doc['events']:
            if e.get('type')!='pickup' or e.get('game')!=game:continue
            gg=tags.gg_dates(e)
            if not gg:continue
            tags.prefer(e,gg)
            notice=e.get('noticePeriod') or {}
            if not tags.official(e):continue
            last=max((d.get('end') or '')[:10] for d in (gg,notice))
            if last and last<today.isoformat():continue
            diff=[]
            for k,label in [('start','시작'),('end','종료')]:
                a,b=gg.get(k),notice.get(k)
                if not a or not b:continue
                n=min(len(a),len(b),16)
                if a[:n]!=b[:n]:diff.append(label)
            if not diff:continue
            key=game+'|'+str(e['id'])
            url=e.get('url') or ''
            item=dict(game=game,title=e['title'],pickupgg=gg,official=notice,noticeUrl=url,differences=diff)
            pending[key]=item
            title=names.get(game,game)+' · '+e['title']
            if before.get(key)!=item:
                msg=f"{title} {'/'.join(diff)} 불일치 — 픽업지지 {period(gg)}, 공식 {period(notice)}"
                print('::warning title=픽업 기간 확인::'+msg.replace('%','%25').replace('\r','%0D').replace('\n','%0A'))
            link='—'
            if re.fullmatch(r'https://[A-Za-z0-9.-]+/[^\s<>()|]*',url) and urlsplit(url).hostname!='pickupgg.com':
                link='[공지 보기]('+url+')'
            rows.append(f"| {safe(title)} | {'/'.join(diff)} | {safe(period(gg))} | {safe(period(notice))} | {safe(period(e))} | {link} |")
    if pending or before:state['periodConflicts']=pending
    if rows and summary:
        with open(summary,'a',encoding='utf8') as f:
            print('\n### ⚠ 픽업 기간 확인 · 한국 시간\n',file=f)
            print('| 게임 · 캐릭터 | 차이 | 픽업지지 | 공식 공지 | 적용 기간 | 원문 |\n|---|---|---|---|---|---|',file=f)
            print(*rows,sep='\n',file=f)
            print('\n— 표시는 해당 출처에서 확인되지 않은 값입니다.\n',file=f)

def main():
    now=dt.datetime.now(KST)
    def read(p):return json.loads(p.read_text(encoding='utf8'))
    paths={g:Path('data/'+g+'.json') for g in GAMES}
    docs={g:read(path) for g,path in paths.items() if path.exists()}
    state=read(STATE) if STATE.exists() else dict(attempts={},ready={},collab={})
    remember(state,docs)
    env=os.environ
    targets={}
    auto=env.get('GT_AUTO')=='true'
    allowed=env.get('GT_PAGE_ALLOWED')=='true'
    print('Pickup setup: PICKUPGG_AUTO=%s PICKUPGG_PAGE_ALLOWED=%s'%(auto,allowed))
    # Recover the original failed batch once from previously observed public cards.
    snapshot=Path(__file__).with_name('pickup-observed.json')
    if snapshot.exists() and 'observed20261222' not in state and now.date()<=dt.date(2027,1,14):
        targets0={g for g in docs if 'init|'+g in state['attempts'] and g not in state['ready']}
        if targets0:
            valid=apply_cards(read(snapshot),docs,targets0,dt.date(2026,12,22))
            for g in valid:state['ready'][g]=now.isoformat()
            state['observed20261222']=sorted(valid)
    if snapshot.exists() and not state.get('periodMigration1'):
        restore_observed(read(snapshot),docs)
        state['periodMigration1']=True
    safe=safe_run(env)
    if safe and env.get('GITHUB_EVENT_NAME')=='workflow_dispatch' and env.get('GT_TASK')=='pickup_init':
        raw=env.get('GT_INIT','').strip().lower()
        wanted=set(GAMES) if raw=='all' else set(filter(None,re.split(r'[,，、\s]+',raw)))
        if not wanted:raise ValueError('init_games is empty. Enter all or game IDs: '+','.join(sorted(GAMES)))
        unknown=wanted-GAMES.keys()
        if unknown:raise ValueError('Unknown game IDs: '+repr(sorted(unknown))+'; supported: '+','.join(sorted(GAMES)))
        missing=wanted-docs.keys()
        if missing:raise ValueError('Missing schedule files: '+', '.join(str(paths[g]) for g in sorted(missing)))
        print('Pickup init verified:',','.join(sorted(wanted)))
        # Each fresh user dispatch is a single shared refresh. Do not reset
        # registration timestamps or consume the preview retry budget.
        targets={g:'init|'+g for g in sorted(wanted)}
    elif automatic_entry(env):
        targets=eligible_targets(docs,state,now,env)
        print('Pickup gates',automatic_entry(env),'safe',safe,'auto',auto,'allowed',allowed,'eligible',bool(targets))
    if env.get('GT_TASK')=='pickup_init' and env.get('GITHUB_EVENT_NAME')=='workflow_dispatch' and not targets:
        raise RuntimeError('Start a new pickup_init run on main. Re-runs cannot reserve a new batch.')
    if targets:
        print('Pickup reserved batch',targets)
        if env.get('GT_PAGE_ALLOWED')!='true':raise RuntimeError('Browser collection disabled: verify page visit permission first')
        if all(key.startswith('repair|') for key in targets.values()):
            # A browser failure during a background repair must not discard
            # other games' successful hourly collection.
            def repair_capture():
                try:return pickup_page.capture()
                except Exception as exc:
                    print('::warning::Pickup end repair unavailable',type(exc).__name__)
                    return []
            batch(state,docs,targets,now,reserve,repair_capture)
        else:batch(state,docs,targets,now,reserve,pickup_page.capture)
    else:print('Pickup schedule: no external request')
    details=[]
    for game in targets:
        for e in docs[game]['events']:
            if e.get('type')!='pickup' or not e.get('start'):continue
            if e['start'][:10]>now.date().isoformat() or (e.get('end') and e['end'][:10]<now.date().isoformat()):continue
            end=tags.gg_dates(e).get('end')
            label=game+' · '+str(e['title']).replace('\n',' ').replace('\r',' ')
            if end and len(end)==10:
                details.append(label+' · 픽업지지 '+end+' (시각 미확인)')
                if len(e.get('end') or '')<=10:print('::warning::Pickup clock unavailable',game,e['title'],end)
            elif end:
                details.append(label+' · 픽업지지 종료일 '+end.replace('T',' ')+(' (픽업지지 예상 종료)' if e.get('ggEndEstimated') else ''))
            else:
                details.append(label+' · 픽업지지 종료일 미확인')
                print('::warning title=픽업 종료일 미확인::'+label.replace('%','%25'))
    summary=env.get('GITHUB_STEP_SUMMARY')
    if summary:
        with open(summary,'a',encoding='utf8') as f:
            print('### 픽업지지 자동조회',file=f)
            print(f"- PICKUPGG_AUTO = {str(auto).lower()}",file=f)
            print(f"- PICKUPGG_PAGE_ALLOWED = {str(allowed).lower()}",file=f)
            if not (auto and allowed):print('- 자동조회 꺼짐. 두 변수 모두 true 필요',file=f)
            if not targets:print('- 이번 실행에서 조회 요청 없음',file=f)
            for game,key in targets.items():
                attempt=state['attempts'][key]
                print(f"- {game} · {attempt['count']}회차 · "+('일정 확인' if attempt.get('ok') else '진행 중 종료일 누락' if attempt.get('partial') else '일정 미확인'),file=f)
            for detail in details:print('- '+detail,file=f)
    remember(state,docs)
    review(state,docs,summary,now.date())
    if not STATE.exists() or state!=read(STATE):save(STATE,state)
    for g,doc in docs.items():
        if doc!=read(paths[g]):save(paths[g],doc)

if __name__=='__main__':
    import sys
    if '--needs-browser' in sys.argv:dependency_check()
    else:main()
