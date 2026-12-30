"""Shared pickup tags. Source adapters supply only the relevant notice fragment."""
import re
import unicodedata
from collections import defaultdict

KINDS = {'new', 'rerun', 'collab'}

def notice(row, text):
    if row.get('type') != 'pickup':
        return row
    if re.search(r'콜라보|컬래버|콜라버|콜래버|협업\s*(?:픽업|캐릭터)|\bcollab(?:oration)?\b', text, re.I):
        kind = 'collab'
    elif re.search(r'복각|재등장|재출시|재픽업|재진행|\brerun\b', text, re.I):
        kind = 'rerun'
    elif re.search(r'신규|첫\s*등장|최초\s*등장|첫\s*번째\s*운명\s*관측', text):
        kind = 'new'
    else:
        return row
    row.update(pickupKind=kind, pickupKindSource='notice')
    return row

def identity(row):
    title = unicodedata.normalize('NFKC', row['title']).casefold()
    return row['game'], re.sub(r'[\s\u200b\ufeff·・]', '', title)

def explicit(row):
    if row.get('pickupKindSource') != 'history' and row.get('pickupKind') in KINDS:
        return row['pickupKind']

def classify(rows, previous=()):
    rows = list(rows)
    groups = defaultdict(list)
    saved = defaultdict(list)
    for collection, dest in ((previous, saved), (rows, groups)):
        for e in collection:
            if e.get('type') == 'pickup' and e.get('title') and e.get('game') and e.get('start'):
                dest[identity(e)].append(e)
    for key, current in groups.items():
        old = saved[key]
        if any(explicit(p)=='collab' for p in current+old):
            for p in current:
                if p.get('pickupKind')!='collab':
                    p.update(pickupKind='collab',pickupKindSource='collab-memory')
            continue
        # A revised start date supersedes the previous record with the same ID.
        ids = {e['id'] for e in current if e.get('id')}
        history = current + [e for e in old if not e.get('id') or e['id'] not in ids]
        for e in current:
            day = e['start'][:10]
            same = [p for p in current + old if p['start'][:10] == day
                    or (e.get('id') and p.get('id') == e['id'])]
            hints = [p for p in same if explicit(p)]
            if hints:
                best = max(hints, key=lambda p: (p.get('pickupKindSource') == 'notice',
                    not p.get('preview'), p.get('pickupKindSource')=='pickupgg', p is e))
                e['pickupKind'] = explicit(best)
                if best.get('pickupKindSource'):
                    e['pickupKindSource'] = best['pickupKindSource']
                else:
                    e.pop('pickupKindSource', None)
                continue
            # Never treat a later round, an overlapping preview, or the same ID as history.
            prior = any(p['start'][:10] < day and not (e.get('id') and p.get('id') == e['id'])
                        and ((p.get('end') and p['end'][:10] <= day)
                             or (not p.get('end') and not p.get('preview')))
                        for p in history)
            e.update(pickupKind='rerun' if prior else 'new', pickupKindSource='history')
            print('Pickup tag:', key[0], e['title'], day, e['pickupKind'], '(history)')

def previous_round_item(rows, row):
    """Keep the same schedule ID across preview and confirmation, never across reruns."""
    if row.get('type') != 'pickup' or not row.get('start') or not row.get('title'):
        return None
    candidates = [p for p in rows if p.get('type') == 'pickup' and p.get('start')
                  and p.get('title') and identity(p) == identity(row)]
    for p in candidates:
        if p.get('id') and p['id'] == row.get('id'):
            return p
    exact = [p for p in candidates if p['start'][:10] == row['start'][:10]]
    if exact:
        return exact[0] if len(exact) == 1 else None
    # A planned pickup often has only its start. Bridge a unique short shift
    # in either direction, never a different game or a distant rerun.
    from datetime import date
    def nearby(p):
        return abs((date.fromisoformat(p['start'][:10])-date.fromisoformat(row['start'][:10])).days)<=3
    def overlaps_start(p):
        planned,notice=(row,p) if row.get('source')=='pickupgg' else (p,row)
        start=gg_dates(planned).get('start','')[:10]
        return start and notice['start'][:10]<=start<(notice.get('end') or '')[:10]
    shifted=[p for p in candidates if (nearby(p) or overlaps_start(p)) and
             ((gg_dates(p) and row.get('source')!='pickupgg') or
              (row.get('source')=='pickupgg' and p.get('source')!='pickupgg'))]
    if shifted:return shifted[0] if len(shifted)==1 else None
    # Only bridge a shifted date if the preview and confirmation share a closing
    # date, both have a multi-day window, and precisely one candidate matches.
    end = (row.get('end') or '')[:10]
    matches = [p for p in candidates if bool(p.get('preview')) != bool(row.get('preview'))
               and end and (p.get('end') or '')[:10] == end
               and max(p['start'][:10], row['start'][:10]) < end]
    if matches:
        return matches[0] if len(matches)==1 else None
    # A single overlapping round with both boundaries corrected.
    if not end:return None
    from datetime import date
    def near(a,b):
        return abs((date.fromisoformat(a[:10])-date.fromisoformat(b[:10])).days)<=3
    close=[p for p in candidates if p.get('end') and
           (row.get('source')=='pickupgg' or p.get('source')=='pickupgg'
            or p.get('url') and p['url']==row.get('url')) and
           max(p['start'][:10],row['start'][:10])<min(p['end'][:10],end)
           and near(p['start'],row['start']) and near(p['end'],end)]
    return close[0] if len(close)==1 else None

def reconcile(prior, row):
    if not prior or row.get('type')!='pickup':return row
    row=dict(row)
    dates=gg_dates(prior)
    raw={k:row.get(k,'') for k in ('start','end')} if official(row) else prior.get('noticePeriod')
    if prior.get('source')=='pickupgg' and row.get('preview') and '점검 완료 후' not in row.get('note',''):
        for k in ('start','end','source','url'):
            row[k]=prior[k]
    for k in ('start','end'):
        old,new=prior.get(k),row.get(k)
        if old and (not new or len(new)==10 and old[:10]==new):
            row[k]=old
    if explicit(prior)=='collab' or (explicit(prior) and not explicit(row)):
        row.update(pickupKind=prior['pickupKind'],pickupKindSource=prior.get('pickupKindSource','saved'))
    if dates:return prefer(row,dates,raw)
    if not row.get('preview'):
        for k in ('title','start','end','pickupKind'):
            if row.get(k) and prior.get(k)!=row[k]:
                print('Official pickup correction',row['game'],row['title'],k,prior.get(k),'->',row[k])
    return row

def gg_dates(e):
    if e.get('ggPeriod'):return dict(e['ggPeriod'])
    if e.get('source')=='pickupgg':
        return {k:e[k] for k in ('start','end') if e.get(k)}
    return {}

def official(e):
    return not e.get('preview') and e.get('source')==e.get('game','')+'-official'

def prefer(e,dates,notice=None):
    if not dates:return e
    if notice is None:
        notice=e.get('noticePeriod')
        if notice is None and official(e):
            notice={k:e.get(k,'') for k in ('start','end')}
    e['ggPeriod']=dates
    if dates.get('end'):e.pop('versionEndKind',None)
    if notice is not None:e['noticePeriod']=notice
    for k,value in dates.items():
        other=(notice or {}).get(k) or e.get(k,'')
        # A day-only observation never supplies a clock on a different day.
        e[k]=other if len(value)==10 and other[:10]==value else value
    return e
