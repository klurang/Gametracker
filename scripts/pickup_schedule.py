"""One shared response per batch. No network calls in official collectors."""
import datetime as dt
import hashlib
import http.client
import json
import os
import re
import subprocess
from html.parser import HTMLParser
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

def fetch():
    conn=http.client.HTTPSConnection('pickupgg.com',timeout=20)
    try:
        conn.request('GET','/',headers={'User-Agent':'Gametracker/1.0 (+https://github.com/klurang/Gametracker)'})
        response=conn.getresponse()
        if response.status!=200:raise ValueError('HTTP '+str(response.status))
        raw=response.read(8_000_001)
        if len(raw)>8_000_000:raise ValueError('oversize')
        return raw.decode('utf8')
    finally:
        conn.close()

class Embedded(HTMLParser):
    def __init__(self):
        super().__init__()
        self.documents=[]
        self.scripts=0
    def handle_starttag(self,tag,attrs):
        if tag=='script':self.scripts+=1
    def handle_data(self,text):
        if self.lasttag!='script':return
        text=text.strip()
        if text.startswith(('self.__next_f.push(', 'window.__next_f.push(')):
            text=text.split('(',1)[1].rstrip(';)')
        if text.startswith(('{','[')):
            try:self.documents.append(json.loads(text))
            except ValueError:pass

def objects(value):
    if isinstance(value,dict):
        yield value
        for child in value.values():yield from objects(child)
    elif isinstance(value,list):
        for child in value:yield from objects(child)

def records(raw):
    parser=Embedded()
    if raw.lstrip().startswith(('[','{')):parser.documents.append(json.loads(raw))
    else:parser.feed(raw)
    chunks=''.join(d[1] for d in parser.documents if isinstance(d,list) and len(d)==2 and d[0]==1 and isinstance(d[1],str))
    for line in chunks.splitlines():
        try:parser.documents.append(json.loads(line.partition(':')[2]))
        except ValueError:pass
    shapes=set()
    for obj in objects(parser.documents):
        keys=sorted(k for k in obj if re.fullmatch('[a-zA-Z_]{1,40}',k))
        if any(re.search('start|end|pickup|banner|game|character',k,re.I) for k in keys):
            shapes.add(','.join(keys[:24]))
        yield obj
    print('Schedule structure: scripts',parser.scripts,'documents',len(parser.documents),'field sets',sorted(shapes)[:15])

def field(obj,*keys):
    for key in keys:
        if obj.get(key) is not None:return obj[key]
    return ''

def day(value):
    if not isinstance(value,str):raise ValueError
    if len(value)==10:return dt.date.fromisoformat(value)
    stamp=dt.datetime.fromisoformat(value.replace('Z','+00:00'))
    if not stamp.tzinfo:raise ValueError
    return stamp.astimezone(KST).date()

def parse(raw,targets,today):
    result={g:{} for g in targets}
    bad=set()
    games={GAMES[g]:g for g in targets}
    for obj in records(raw):
        slug=field(obj,'gameSlug','game_slug','game')
        if isinstance(slug,dict):slug=slug.get('slug')
        if not isinstance(slug,str) or slug not in games:continue
        g=games[slug]
        role=field(obj,'category','bannerType','banner_type','targetType')
        if role and role not in ('character','캐릭터','CHARACTER'):continue
        name=field(obj,'characterName','character_name','character')
        if isinstance(name,dict):name=name.get('name')
        if not name and role:name=obj.get('name')
        if not name:continue
        try:
            end=day(field(obj,'endDate','end_date','endAt','end_at','end'))
            if end<today:continue
            start=day(field(obj,'startDate','start_date','startAt','start_at','start'))
            kind=field(obj,'pickupKind','pickupType','pickup_type','tag','type')
            rerun=field(obj,'isRerun','is_rerun')
            if isinstance(rerun,bool):kind='rerun' if rerun else 'new'
            kind=KINDS.get(str(kind).lower())
            if not kind or start>end or not isinstance(name,str) or not name.strip() or len(name)>80:raise ValueError
            row=dict(game=g,title=name.strip(),start=start.isoformat(),end=end.isoformat(),
                     type='pickup',pickupKind=kind,pickupKindSource='pickupgg',preview=True,
                     source='pickupgg',url='https://pickupgg.com/game/'+slug,code='',note='',done=False)
            key=(*tags.identity(row),row['start'])
            row['id']=g+'-'+hashlib.sha256('|'.join(key).encode()).hexdigest()[:20]
            if key in result[g] and row!=result[g][key]:raise ValueError
            result[g][key]=row
        except (TypeError,ValueError):bad.add(g)
    return {g:list(rows.values()) for g,rows in result.items() if g not in bad and rows}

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
            prior.update(start=row['start'],end=row['end'])
        if tags.explicit(prior)!='collab':
            prior.update(pickupKind=row['pickupKind'],pickupKindSource='pickupgg')
        return
    for e in events:
        if e.get('type')=='pickup' and tags.identity(e)==tags.identity(row) and e['start'][:10]<=row['end'] and (e.get('end') or e['start'])[:10]>=row['start']:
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
    try:parsed=parse(request(),targets,now.date())
    except Exception as exc:
        print('::warning::Schedule request failed; slot consumed',type(exc).__name__)
        return
    for game,key in targets.items():
        rows=parsed.get(game,[])
        init=key.startswith('init|')
        if not init:rows=[r for r in rows if r['start']>now.date().isoformat()]
        if not rows:
            print('::warning::No verified schedule for',game)
            continue
        events=docs[game]['events']
        known=[e for e in events if e.get('type')=='pickup' and e.get('preview')
               and e.get('start','')[:10]>now.date().isoformat()]
        incomplete=any(not tags.previous_round_item(rows,e) for e in known)
        for row in rows:merge(events,row)
        if incomplete and not init:
            print('::warning::Known preview missing in schedule',game)
            continue
        state['attempts'][key]['ok']=True
        if init:state['ready'][game]=now.isoformat()
        print('Schedule rows',game,len(rows))

def main():
    now=dt.datetime.now(KST)
    def read(p):return json.loads(p.read_text(encoding='utf8'))
    paths={g:Path('data/'+g+'.json') for g in GAMES}
    docs={g:read(path) for g,path in paths.items() if path.exists()}
    state=read(STATE) if STATE.exists() else dict(attempts={},ready={},collab={})
    remember(state,docs)
    env=os.environ
    targets={}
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
    elif safe and env.get('GITHUB_EVENT_NAME')=='schedule' and env.get('GT_CRON')==TICK and env.get('GT_AUTO')=='true':
        import collect_videos as videos
        cache=videos.cache_read()
        for g,doc in docs.items():
            extra=videos.fresh_rows(cache[g])[1] if g in cache else []
            key=due(g,doc['events']+extra,now,state)
            if key:targets[g]=key
    if targets:batch(state,docs,targets,now,reserve,fetch)
    else:print('Pickup schedule: no external request')
    remember(state,docs)
    if not STATE.exists() or state!=read(STATE):save(STATE,state)
    for g,doc in docs.items():
        if doc!=read(paths[g]):save(paths[g],doc)

if __name__=='__main__':main()
