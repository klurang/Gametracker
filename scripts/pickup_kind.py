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
        # A revised start date supersedes the previous record with the same ID.
        ids = {e['id'] for e in current if e.get('id')}
        history = current + [e for e in old if not e.get('id') or e['id'] not in ids]
        for e in current:
            day = e['start'][:10]
            same = [p for p in current + old if p['start'][:10] == day
                    or (e.get('id') and p.get('id') == e['id'])]
            hints = [p for p in same if explicit(p)]
            if hints:
                best = max(hints, key=lambda p: (not p.get('preview'), p.get('pickupKindSource') == 'notice',
                                                 p.get('pickupKind') == 'collab', p is e))
                e['pickupKind'] = explicit(best)
                if best.get('pickupKindSource') == 'notice':
                    e['pickupKindSource'] = 'notice'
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
