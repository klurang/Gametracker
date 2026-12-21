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
GAMES = {'ww':'wuwa','nte':'nte','silver':'silverpalace','azur':'azurpromilia'}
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
    for g,items in parsed.items():
        events=docs[g]['events']
        for name,start,rerun,running in sorted(items,key=lambda r:r[3]):
            key=dict(game=g,title=name,type='pickup')
            if running:
                matches=[e for e in events if e.get('type')=='pickup' and tags.identity(e)==tags.identity(key)
                         and e.get('start') and e['start'][:10]<=today.isoformat()
                         and (not e.get('end') or e['end'][:10]>=today.isoformat())]
                if len(matches)==1:
                    e=matches[0]
                    if e.get('source')=='pickupgg' and e.get('preview') and not e.get('end'):e['end']=start
                    valid.add(g)
                continue
            row=dict(key,start=start,end='',preview=True,source='pickupgg',code='',note='',done=False,
                url='https://pickupgg.com/game/'+GAMES[g],pickupKind='rerun' if rerun else 'new',pickupKindSource='pickupgg')
            row['id']=g+'-'+hashlib.sha256('|'.join((*tags.identity(row),start[:10])).encode()).hexdigest()[:20]
            merge(events,row)
            if tags.previous_round_item(events,row):valid.add(g)
        print('Pickup calendar',g,len(items),'observations')
    return valid

def due(game,rows,now,state):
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

def merge(events,row):
    prior=tags.previous_round_item(events,row)
    if prior:
        if not prior.get('preview') or prior.get('pickupKindSource')=='notice':
            if not tags.explicit(prior):
                prior.update(pickupKind=row['pickupKind'],pickupKindSource='pickupgg')
            return
        if prior.get('source')=='pickupgg':
            if len(row['start'])>=len(prior['start']):prior['start']=row['start']
        if tags.explicit(prior)!='collab':
            prior.update(pickupKind=row['pickupKind'],pickupKindSource='pickupgg')
        return
    for e in events:
        if e.get('type')=='pickup' and tags.identity(e)==tags.identity(row) and e['start'][:10]<=(row['end'] or row['start'])[:10] and (e.get('end') or e['start'])[:10]>=row['start']:
            print('::warning::Ambiguous pickup round',row['game'],row['title'])
            return
    events.append(dict(row))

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

def batch(state,docs,targets,now,commit,request):
    if not targets:return
    for key in targets.values():
        entry=state['attempts'].setdefault(key,{'count':0})
        entry.update(count=entry['count']+1,at=now.isoformat())
    commit(state)
    cards=request()
    Path('pickup-view.json').write_text(json.dumps(cards,ensure_ascii=False))
    valid=apply_cards(cards,docs,targets,now.date())
    for game,key in targets.items():
        if game in valid:
            state['attempts'][key]['ok']=True
            state['ready'].setdefault(game,now.isoformat())
        else:print('::warning::No verified schedule for',game)
    if not valid:raise RuntimeError('No verified pickups. See pickup observations artifact.')
    return valid

def main():
    now=dt.datetime.now(KST)
    def read(p):return json.loads(p.read_text(encoding='utf8'))
    paths={g:Path('data/'+g+'.json') for g in GAMES}
    docs={g:read(path) for g,path in paths.items() if path.exists()}
    state=read(STATE) if STATE.exists() else dict(attempts={},ready={},collab={})
    remember(state,docs)
    env=os.environ
    targets={}
    # Recover the original failed batch once from previously observed public cards.
    snapshot=Path(__file__).with_name('pickup-observed.json')
    if snapshot.exists() and 'observed20261222' not in state and now.date()<=dt.date(2027,1,14):
        targets0={g for g in docs if 'init|'+g in state['attempts'] and g not in state['ready']}
        if targets0:
            valid=apply_cards(read(snapshot),docs,targets0,dt.date(2026,12,22))
            for g in valid:state['ready'][g]=now.isoformat()
            state['observed20261222']=sorted(valid)
    safe=env.get('GITHUB_REF')=='refs/heads/main' and env.get('GITHUB_RUN_ATTEMPT')=='1'
    if safe and env.get('GITHUB_EVENT_NAME')=='workflow_dispatch' and env.get('GT_TASK')=='pickup_init':
        raw=env.get('GT_INIT','').strip().lower()
        wanted=set(GAMES) if raw=='all' else set(filter(None,re.split(r'[,，、\s]+',raw)))
        if not wanted:raise ValueError('init_games is empty. Enter all or game IDs: '+','.join(sorted(GAMES)))
        unknown=wanted-GAMES.keys()
        if unknown:raise ValueError('Unknown game IDs: '+repr(sorted(unknown))+'; supported: '+','.join(sorted(GAMES)))
        missing=wanted-docs.keys()
        if missing:raise ValueError('Missing schedule files: '+', '.join(str(paths[g]) for g in sorted(missing)))
        print('Pickup init verified:',','.join(sorted(wanted)))
        targets={g:'init|'+g for g in sorted(wanted) if 'init|'+g not in state['attempts']}
    elif safe and env.get('GITHUB_EVENT_NAME')=='schedule' and env.get('GT_CRON')==TICK and env.get('GT_AUTO')=='true' and env.get('GT_PAGE_ALLOWED')=='true':
        import collect_videos as videos
        cache=videos.cache_read()
        for g,doc in docs.items():
            extra=videos.fresh_rows(cache[g])[1] if g in cache else []
            key=due(g,doc['events']+extra,now,state)
            if key:targets[g]=key
    if targets:
        if env.get('GT_PAGE_ALLOWED')!='true':raise RuntimeError('Browser collection disabled: verify page visit permission first')
        batch(state,docs,targets,now,reserve,pickup_page.capture)
    else:print('Pickup schedule: no external request')
    remember(state,docs)
    if not STATE.exists() or state!=read(STATE):save(STATE,state)
    for g,doc in docs.items():
        if doc!=read(paths[g]):save(paths[g],doc)

if __name__=='__main__':main()
