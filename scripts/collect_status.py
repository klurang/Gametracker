"""Run an existing collector, retaining independent attempt and content-change history."""
from concurrent.futures import ThreadPoolExecutor
from threading import Lock
import datetime as dt
from update_plan import record, visible_rows
import json
import re
import subprocess
import sys
import time
from pathlib import Path
from collections import Counter
from zoneinfo import ZoneInfo

STATUS = Path('data/collection-status.json')
STATUS_LOCK = Lock()
TARGETS = {'nikke': ('collect_nikke.py', 100), 'cza': ('collect_cza.py', 220), 'zzz': ('collect_zzz.py', 240), 'endfield': ('collect_endfield.py', 180), 'ww': ('collect_ww.py', 340), 'nte': ('collect_nte.py', 720), 'silver': ('collect_silver.py', 330), 'azur': ('collect_azur.py', 180), 'codes': ('collect_codes.py', 240), 'news': ('collect_news.py', 720), 'videos': ('collect_videos.py', 540)}

def now():
    return dt.datetime.now(dt.timezone.utc).isoformat()

def read(path):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None

def snapshot(key):
    if key=='videos':
        cache=read(Path('.youtube-cache/channels.json'))
        if isinstance(cache,dict) and isinstance(cache.get('channels'),dict):
            from collect_videos import fresh_rows
            rows=[e for record in cache['channels'].values() if isinstance(record,dict) for e in fresh_rows(record)[0]]
            return sorted(json.dumps(e,sort_keys=True,ensure_ascii=False) for e in rows)
    obj = read(Path('data') / (key + '.json'))
    field = 'items' if key == 'news' else 'events'
    if not isinstance(obj, dict) or obj.get('schema') != 1 or not isinstance(obj.get(field), list):
        return None
    return sorted(json.dumps(e, sort_keys=True, ensure_ascii=False) for e in visible_rows(key,obj[field]))

def classify(key, rc, output, valid):
    if key == 'videos':
        m = re.search(r'Official videos success=(\d+)/(\d+)', output)
        if not valid or not m or not int(m[1]): return 'error'
        return 'ok' if rc == 0 and m[1] == m[2] else 'partial'
    if rc != 0 or not valid:
        return 'error'
    if key == 'nte':
        if not re.search(r'^Parsed [1-9]\d* entries', output, re.M): return 'error'
        if re.search(r"YouTube unavailable:|NTE (?:index|article|official feed) unavailable|NEVERLESS unavailable|'failed': [1-9]",output):return 'partial'
    elif key=='nikke':
        if not re.search(r'NIKKE notices [1-9]',output):return 'error'
    elif key=='cza':
        if not re.search(r'CZA notices [1-9]',output):return 'error'
        if 'CZA Inven unavailable' in output:return 'partial'
    elif key=='zzz':
        if not re.search(r'ZZZ notices [1-9]',output):return 'error'
        if 'ZZZ preview image deferred' in output:return 'partial'
    elif key=='endfield':
        if not re.search(r'Endfield notices [1-9]',output):return 'error'
        if re.search(r'Endfield notices .*errors [1-9]',output):return 'partial'
    elif key=='ww':
        if not re.search(r'WW Lounge notices [1-9]',output):return 'error'
        if re.search(r'WW Lounge notices .*errors [1-9]',output):return 'partial'
    elif key=='azur':
        if 'Azur thumbnail listing unavailable:' in output or 'Azur unresolved notice unavailable:' in output:return 'partial'
    elif key == 'silver':
        # A readable chart with ambiguous OCR needs review, not backoff of the official notice feed.
        m = re.search(r'Silver official discovery=(\d+) parsed=(\d+) errors=(\d+);', output)
        if not m or not int(m[2]): return 'error'
        if not int(m[1]) or int(m[3]) or re.search(r'Silver (?:category unavailable|card failed|card no detail|browser error|discovery unavailable|browser detail unavailable|detail budget reached|YouTube unavailable|chart crop unavailable|image OCR unavailable):?', output): return 'partial'
    elif key == 'codes':
        m = re.search(r'RSS OK: (\d+) records; Supported games matched=(\d+); parsed=(\d+); unsupported=(\d+)', output)
        if not m: return 'error'
        if not int(m[2]) or int(m[4]): return 'partial'
    elif key == 'news':
        m = news_summary(output)
        if not m or not m['recognized'] or not m['stored']: return 'error'
        if m['failedMonths'] or re.search(r'INVEN (?:ACCESS RESTRICTED|unexpected redirect|possible access restriction)', output): return 'partial'
        if re.search(r'^NEWS .* https://www\.inven\.co\.kr/webzine/calendar/20\d{2}/\d{2}\s*$', output, re.M): return 'partial'
    return 'ok'

def news_summary(output):
    m = re.search(r'INVEN v[\d.]+ saved (\d+) recognized=\s*(\d+) failed months=\s*(\d+)', output)
    if not m: return None
    return dict(zip(('stored', 'recognized', 'failedMonths'), map(int, m.groups())))

def update_youtube_usage(prior, output, finished):
    """Persist only our own transport-attempt totals, not credentials/API data."""
    prior=prior if isinstance(prior,dict) else {}
    today=dt.datetime.fromisoformat(finished).astimezone(ZoneInfo('America/Los_Angeles')).date()
    cutoff=today-dt.timedelta(days=13)
    days={}
    for date,total in (prior.get('days') or {}).items():
        try:
            if cutoff<=dt.date.fromisoformat(date)<=today and type(total) is int and total>=0:
                days[date]=total
        except (TypeError,ValueError):pass
    counts=Counter(re.findall(r'^YouTube quota attempt: (\d{4}-\d{2}-\d{2})\s*$',output,re.M))
    for date,total in counts.items():
        try:
            if cutoff<=dt.date.fromisoformat(date)<=today:days[date]=days.get(date,0)+total
        except ValueError:pass
    return {'schema':1,'since':prior.get('since') or finished,'days':days,
            'lastRunUnits':sum(counts.values()),'lastRunAt':finished,'limit':10000}

def main(key):
    script, timeout = TARGETS[key]
    target=Path('.youtube-cache/channels.json') if key=='videos' else Path('data')/(key+'.json')
    original=target.read_bytes() if target.exists() else None
    before = snapshot(key)
    started = now()
    clock = time.monotonic()
    try:
        commands = [[sys.executable, '-u', 'scripts/collector_retry.py', script]]
        if key == 'news':
            commands = [[sys.executable, '-m', 'pip', 'install', 'beautifulsoup4'], [sys.executable, '-u', 'scripts/' + script, '--test']] + commands
        output, rc = '', 0
        for command in commands:
            result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding='utf-8', errors='replace', timeout=timeout)
            output += result.stdout + '\n'
            rc = result.returncode
            if rc: break
    except subprocess.TimeoutExpired as exc:
        output = exc.stdout or b''
        if isinstance(output, bytes): output = output.decode('utf-8', 'replace')
        output += '\nCollector timed out\n'; rc = 124
    except OSError as exc:
        output, rc = str(exc), 1
    print(output, end='\n', flush=True)
    finished = now()
    after = snapshot(key)
    status = classify(key, rc, output, after is not None)
    # A broken feed must not replace good data. Preserve a complete prior news list on partial month failure.
    if status=='error' or (status=='partial' and key=='news' and before):
        if original is not None:target.write_bytes(original)
        elif status=='error':target.unlink(missing_ok=True)
        after=before
    if key=='videos' and status=='ok' and re.search(r'^YouTube format [^:]+: unavailable',output,re.M):
        status='partial'
    with STATUS_LOCK:
        doc = read(STATUS)
        if not isinstance(doc, dict) or doc.get('schema') != 1 or not isinstance(doc.get('collectors'), dict):
            doc = {'schema': 1, 'collectors': {}}
        prior = doc['collectors'].get(key, {})
        changed = after is not None and before != after
        row = {**prior, 'lastStarted': started, 'lastAttempt': finished, 'status': status, 'exitCode': rc, 'changed': changed}
        if key == 'news':
            row['summary'] = news_summary(output) if status != 'error' else None
        if key == 'videos':
            doc['youtubeUsage'] = update_youtube_usage(doc.get('youtubeUsage'), output, finished)
            row['summary'] = {'message': '; '.join(x for x in output.splitlines() if x.startswith('Official videos ') and (' OK:' in x or ' unavailable:' in x))[:500]}
            failed=set(re.findall(r'^Official videos ([a-z0-9_-]+) unavailable:',output,re.M))
            failed.update(re.findall(r'^YouTube format ([a-z0-9_-]+): unavailable',output,re.M))
            if not failed and status=='error':
                import os
                failed=set(filter(None,os.getenv('GT_VIDEO_ONLY','').split(',')))
            row['failedChannels']=sorted(failed)
        record(doc,key,status,dt.datetime.fromisoformat(finished),
               key=='videos' and bool(re.search('quotaExceeded|dailyLimitExceeded',output,re.I)))
        if changed: row['lastChanged'] = finished
        if status == 'ok': row['lastSuccess'] = finished
        doc['collectors'][key] = row
        STATUS.parent.mkdir(parents=True, exist_ok=True)
        tmp = STATUS.with_suffix('.tmp')
        tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        tmp.replace(STATUS)
    print(f'Collection status: {key} {status}; changed={changed}; elapsed={time.monotonic()-clock:.1f}s', flush=True)
    return 0 if key == 'videos' and status == 'partial' else (rc if rc > 0 else (1 if status == 'error' else 0))

if __name__ == '__main__':
    args=sys.argv[1:]
    if args and args[0]=='--parallel':
        keys=list(dict.fromkeys(args[1:]))
        unknown=[key for key in keys if key not in TARGETS]
        if not keys:sys.exit('No parallel collection targets')
        if unknown:
            print('::error::Unregistered collectors: '+', '.join(unknown)+'; check collect_status.py and update_plan.py')
            keys=[key for key in keys if key in TARGETS]
        print('Parallel collectors:', ', '.join(keys),flush=True)
        with ThreadPoolExecutor(max_workers=min(4,len(keys))) as pool:
            results=list(pool.map(main,keys))
        sys.exit(int(bool(unknown) or any(results)))
    sys.exit(main(args[0]))
