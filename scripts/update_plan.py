"""Select regular + due work. Store retries in collection-status, never in Pages state."""
import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

STATUS = Path('data/collection-status.json')
DELAYS = (15, 15, 30, 60, 120)
FEEDS = ('nte', 'silver', 'azur', 'ww', 'endfield', 'zzz', 'cza', 'nikke', 'codes', 'news')
AUX = {'uploads':'import_pickup_uploads', 'pickup':'collect_pickup_banners',
       'preview':'collect_azur_preview', 'banners':'collect_nte_banners',
       'x':'collect_nte_official_x'}
HOURLY = {'nte','silver','azur','ww','endfield','zzz','cza','nikke','videos',*AUX}
FULL = HOURLY | {'codes','news'}
UTC = dt.timezone.utc

def load():
    if not STATUS.exists():
        return {'schema':1,'collectors':{}}
    doc=json.loads(STATUS.read_text(encoding='utf-8'))
    if doc.get('schema')!=1 or not isinstance(doc.get('collectors'),dict):
        raise ValueError('Invalid collection status')
    return doc

def output(key,value):
    if isinstance(value,bool):
        value=str(value).lower()
    with open(os.environ['GITHUB_OUTPUT'],'a',encoding='utf-8') as stream:
        print(f'{key}={value}',file=stream)

def record(doc,key,status,stamp,quota=False):
    retries=doc.setdefault('retry',{})
    if status=='ok':
        retries.pop(key,None)
        return
    n=int(retries.get(key,{}).get('failures',0))+1
    minutes=DELAYS[min(n,len(DELAYS))-1]
    # Anchor on the trigger slot, not completion time (a run can last several minutes).
    start=dt.datetime.fromtimestamp(int(os.environ['GT_SLOT']),UTC) if os.getenv('GT_SLOT') else stamp
    due=start+dt.timedelta(minutes=minutes)
    if quota:
        pacific=ZoneInfo('America/Los_Angeles')
        tomorrow=stamp.astimezone(pacific).date()+dt.timedelta(days=1)
        due=max(due,dt.datetime.combine(tomorrow,dt.time(),tzinfo=pacific).astimezone(UTC))
    retries[key]={'failures':n,'next':due.isoformat()}
    print(f'::warning::Retry {key} after {due.isoformat()} (failure {n})')

def plan(task,doc,now):
    automatic=task.startswith('cf_')
    regular={'cf_codes':{'codes'},'cf_hour':HOURLY|{'codes'},'cf_full':FULL,
             'all':FULL,'news':{'news'},'videos':{'videos'},'uploads':{'uploads'},
             'pickup_init':set(),'pickup_tick':set(),'push':{'uploads'},'deploy':set()}[task]
    selected=set(regular)
    if automatic:
        for key,item in doc.get('retry',{}).items():
            if key not in FULL:continue
            if dt.datetime.fromisoformat(item['next'])<=now:
                selected.add(key)
            else:
                selected.discard(key)
    return selected

def prepare():
    event=os.environ['GITHUB_EVENT_NAME']
    cron=os.getenv('GT_CRON','')
    if event=='schedule':
        task={'33 15-21 * * *':'pickup_tick','8,38,53 * * * *':'cf_codes','23 0,6,12,18 * * *':'cf_full',
              '23 1-5,7-11,13-17,19-23 * * *':'cf_hour'}[cron]
    else:
        task='push' if event=='push' else os.environ['GT_TASK']
    now=dt.datetime.now(UTC)
    slot=now.replace(second=0,microsecond=0)
    if task.startswith('cf_'):
        slot-=dt.timedelta(minutes=(slot.minute-8)%15)
    doc=load()
    jobs=plan(task,doc,now)
    print('Selected:',task,sorted(jobs))
    for key in FULL:output(key,key in jobs)
    output('feeds',' '.join(k for k in FEEDS if k in jobs))
    output('browser',bool(jobs & {'news','silver','azur','ww','zzz'}))
    output('images',bool(jobs & {'nte','nikke',*AUX}))
    output('ocr',bool(jobs & {'zzz','endfield','silver','preview','banners','x','ww','azur','nte'}))
    output('cleanup',bool(jobs & set(AUX)))
    output('force',task=='deploy')
    with open(os.environ['GITHUB_ENV'],'a') as env:
        print('GT_SLOT='+str(int(slot.timestamp())),file=env)
        if task=='cf_codes' and 'videos' in jobs:
            keys=doc['collectors'].get('videos',{}).get('failedChannels',[])
            if keys and all(isinstance(k,str) and re.fullmatch('[a-z0-9_-]+',k) for k in keys):
                print('GT_VIDEO_ONLY='+','.join(keys),file=env)

def auxiliary(key):
    # Shared indexes require serial writers.
    cmd=[sys.executable,'-u','scripts/'+AUX[key]+'.py']
    failed=False
    try:
        if key=='x':subprocess.run(cmd+['--test'],check=True,timeout=30)
        proc=subprocess.run(cmd,capture_output=True,text=True,timeout=165 if key=='preview' else 420)
        print(proc.stdout,end='')
        print(proc.stderr,end='',file=sys.stderr)
        failed=proc.returncode!=0
        if key=='x':
            failed |= ('NTE X queued for next run:' in proc.stdout or
                       ('NTE X unavailable:' in proc.stdout and 'NTE X retaining existing banners:' in proc.stdout))
        if key=='pickup':
            failed |= 'Official card unavailable;' in proc.stdout
    except (subprocess.SubprocessError,OSError) as exc:
        print('Collector failed:',key,type(exc).__name__)
        failed=True
    doc=load()
    record(doc,key,'error' if failed else 'ok',dt.datetime.now(UTC))
    tmp=STATUS.with_suffix('.tmp')
    tmp.write_text(json.dumps(doc,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    tmp.replace(STATUS)
    return int(failed)

def visible_rows(key, rows):
    """Board timestamps are cache hints. Keep actual thumbnail URLs in the comparison."""
    if key != 'azur':
        return rows
    return [{k:v for k,v in row.items() if k!='thumbnailStamp'}
            if isinstance(row,dict) else row for row in rows]

def digest(site):
    # Hash the assembled site including API display rows, expiry dates and all assets.
    # Status is fetched separately by adminRefresh. Ignore only transport metadata.
    ignored={'data/endfield.json':('checked',),'data/nte.json':('verified','neverlessCache'),'data/silver.json':('verified',),
             'data/news.json':('updated',),'data/codes.json':('checked',)}
    files={}
    for p in sorted(site.rglob('*')):
        name=p.relative_to(site).as_posix()
        if not p.is_file() or name=='data/collection-status.json':continue
        raw=p.read_bytes()
        if p.suffix=='.json':
            obj=json.loads(raw)
            for key in ignored.get(name,()):obj.pop(key,None)
            if name=='data/azur.json':
                obj['events']=visible_rows('azur',obj['events'])
            raw=json.dumps(obj,sort_keys=True,separators=(',',':')).encode()
        files[name]=hashlib.sha256(raw).hexdigest()
    if not {'index.html','data/videos.json','data/nte.json'}<=files.keys():
        raise ValueError('Incomplete site')
    return hashlib.sha256(json.dumps(files,sort_keys=True).encode()).hexdigest()

def video_guard():
    # Do not publish a small legacy snapshot if the artifact expired or was deleted.
    from collect_videos import cache_read,CHANNEL_IDS
    doc=load()
    archive=cache_read()
    prior=doc['collectors'].get('videos',{}).get('lastSuccess')
    if prior and not (set(CHANNEL_IDS)-({'endfield'} if not Path('data/endfield-youtube-ready').exists() else set())-({'ww'} if not Path('data/ww-youtube-ready').exists() else set())-({'zzz'} if not Path('data/zzz-youtube-ready').exists() else set())-({'cza'} if not Path('data/cza-youtube-ready').exists() else set())-({'nikke'} if not Path('data/nikke-youtube-ready').exists() else set())).issubset(archive):
        raise SystemExit('::error::Incomplete YouTube cache. Keeping live site until videos recover.')

def compare():
    current=digest(Path('_site'))
    previous=Path('.last-deploy/digest.txt')
    changed=os.getenv('GT_FORCE')=='true' or not previous.exists() or previous.read_text().strip()!=current
    print('Pages:', 'deploy' if changed else 'unchanged, skipping upload and deploy',current)
    output('publish',changed)
    output('digest',current)

if __name__=='__main__':
    command=sys.argv[1]
    if command=='plan':prepare()
    elif command=='video-guard':video_guard()
    elif command=='compare':compare()
    elif command in AUX:sys.exit(auxiliary(command))
    else:sys.exit('Invalid command')
