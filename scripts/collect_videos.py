"""Official YouTube Data API. Derived display rows are cached temporarily, never committed."""
import datetime as dt
import hashlib
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from urllib.error import HTTPError, URLError
from pathlib import Path

CHANNEL_IDS = {'nte':'UC0042GfGERAl0AzXR0j8TPA','silver':'UC2_90rY9bL2-aAK1Ttox6Pw'}
API='https://www.googleapis.com/youtube/v3/'
CACHE=Path('.youtube-cache/channels.json')
LEGACY=Path('data/videos.json')
KST=dt.timezone(dt.timedelta(hours=9))
VID=re.compile(r'[A-Za-z0-9_-]{11}')
BROADCAST=re.compile(r'특별\s*방송|프리뷰\s*(?:특별\s*)?방송|생방송|라이브\s*방송|special\s*program|livestream|live\s*stream',re.I)
TRAILER=re.compile(r'\bPV\b|트레일러|Trailer|티저|Teaser|캐릭터\s*(?:소개|애니메이션)|실제\s*플레이|특별\s*영상|\bOST\b|뮤직\s*비디오|숨겨진\s*책장|IMPRESSIONS',re.I)
# Retain display data <=21 days since verification; artifacts expire after 7 days.
MAX_AGE=21*86400
REFRESH_AGE=14*86400
PAGE_LIMIT=10
REFRESH_BATCH_LIMIT=20
REQUEST_LIMIT=180
REQUEST_COUNT=0

def read(path, default):
    try:return json.loads(path.read_text(encoding='utf-8'))
    except (OSError,ValueError):return default

def write(path,doc):
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_suffix('.tmp');tmp.write_text(json.dumps(doc,ensure_ascii=False,indent=2)+'\n',encoding='utf-8');tmp.replace(path)

def cache_read():
    doc=read(CACHE,{})
    return doc.get('channels',{}) if isinstance(doc,dict) and doc.get('schema') in (1,2) and isinstance(doc.get('channels'),dict) else {}

def valid(record):
    try:return 0<=time.time()-record['checked']<MAX_AGE
    except (KeyError,TypeError):return False

def request(resource,*,page=False,**params):
    global REQUEST_COUNT
    if REQUEST_COUNT>=REQUEST_LIMIT:raise RuntimeError('YouTube API run budget reached; resume next run')
    REQUEST_COUNT+=1
    key=os.environ.get('YOUTUBE_API_KEY','').strip()
    if not key:raise RuntimeError('YOUTUBE_API_KEY secret missing')
    url=API+resource+'?'+urllib.parse.urlencode(params)
    req=urllib.request.Request(url,headers={'x-goog-api-key':key,'Accept':'application/json'})
    try:
        with urllib.request.urlopen(req,timeout=12) as r:raw=r.read(5_000_001)
        if len(raw)>5_000_000:raise ValueError('API response too large')
        doc=json.loads(raw)
        if not isinstance(doc.get('items'),list):raise ValueError('API returned no items field')
        return doc if page else doc['items']
    except HTTPError as exc:
        # Do not log URLs, request headers or raw responses containing credentials.
        reason='unknown'
        try:
            x=json.loads(exc.read(100000)); reason=x.get('error',{}).get('errors',[{}])[0].get('reason','unknown')
        except Exception:pass
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,80}',str(reason)):reason='unknown'
        raise RuntimeError(f'YouTube API HTTP {exc.code}: {reason}') from None
    except (URLError,TimeoutError,ConnectionError) as exc:raise RuntimeError('YouTube API connection failed: '+type(exc).__name__) from None

def id_from_url(url):
    m=re.search(r'(?:[?&]v=|youtu\.be/|/live/)([A-Za-z0-9_-]{11})(?:$|[?&#/])',url or '')
    return m[1] if m else ''

def published(sn):
    try:
        stamp=dt.datetime.fromisoformat(sn['publishedAt'].replace('Z','+00:00'))
        if stamp.tzinfo is None:return None
        return stamp.astimezone(KST)
    except (ValueError,KeyError,TypeError,AttributeError):return None

def duration_seconds(value):
    m=re.fullmatch(r'P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?',value or '')
    return sum(int(v or 0)*unit for v,unit in zip(m.groups(),(86400,3600,60,1))) if m else None

def ordinary(game,item,known,excluded):
    vid=item.get('id','');sn=item.get('snippet',{});title=sn.get('title','').strip()
    stamp=published(sn);dur=duration_seconds(item.get('contentDetails',{}).get('duration'))
    if not VID.fullmatch(vid) or sn.get('channelId')!=CHANNEL_IDS[game] or not title or not stamp or stamp>dt.datetime.now(KST) or vid in excluded:return None,'invalid'
    if item.get('status',{}).get('privacyStatus')!='public' or BROADCAST.search(title) or sn.get('liveBroadcastContent') in ('live','upcoming'):return None,'broadcast/private'
    live=item.get('liveStreamingDetails') or {}
    # Completed premieres may also have liveStreamingDetails. Preserve known
    # normal videos and trailer-type premieres; reject other live archives.
    if live and not (live.get('actualEndTime') and (vid in known or TRAILER.search(title))):return None,'broadcast/private'
    # Accept all positive-length public uploads, including Shorts.
    if dur is None or dur==0:return None,'unknown duration'
    row=dict(id='video-'+hashlib.sha1((game+':'+vid).encode()).hexdigest()[:20],game=game,type='video',title=title,start=stamp.strftime('%Y-%m-%dT%H:%M'),end='',url='https://www.youtube.com/watch?v='+vid,source='official-youtube',done=False)
    return row,'ok'

def schedules(game,item):
    import collect_nte as nte
    import collect_silver as silver
    sn=item.get('snippet',{});vid=item.get('id','');title=sn.get('title','');desc=sn.get('description','')
    if not VID.fullmatch(vid) or sn.get('channelId')!=CHANNEL_IDS[game] or item.get('status',{}).get('privacyStatus')!='public':return []
    url='https://www.youtube.com/watch?v='+vid;stamp=published(sn)
    if game=='nte':
        rows=nte.video_entries(title,desc,url,stamp.year) if stamp else []
    elif game=='silver':
        rows=silver.broadcast(title,desc,url)+silver.preview_rows(title+'\n'+desc,url)
    else:rows=[]
    if BROADCAST.search(title):
        live=item.get('liveStreamingDetails') or {}
        start=live.get('scheduledStartTime')
        try:
            when=dt.datetime.fromisoformat(start.replace('Z','+00:00')).astimezone(KST).strftime('%Y-%m-%dT%H:%M')
        except (AttributeError,ValueError,TypeError):when=None
        if when:
            version=re.search(r'(\d+\.\d+)\s*버전',title)
            label=version[1]+' 버전 특별 방송' if version else ('정식 출시 프리뷰 특별 방송' if '정식 출시' in title else title)
            if game in ('nte','silver'):
                rows=[r for r in rows if r['type']!='broadcast']+[(nte.entry if game=='nte' else silver.entry)('broadcast',label,when,'',url)]
    return rows

def normalize(record):
    """Migrate v1 channel snapshots to independently dated video records."""
    if isinstance(record.get('entries'),dict):
        return {**record,'entries':{i:dict(r) for i,r in record['entries'].items() if VID.fullmatch(i) and isinstance(r,dict)}}
    entries={}
    if valid(record):
        for field in ('videos','schedules'):
            for row in record.get(field,[]):
                vid=id_from_url(row.get('url',''))
                if not VID.fullmatch(vid):continue
                rec=entries.setdefault(vid,{'checked':record['checked'],'video':None,'schedules':[]})
                if field=='videos':rec['video']=row
                else:rec['schedules'].append(row)
    return {'checked':record.get('checked',0),'entries':entries,'head':[],'scan_token':'','scan_active':False,'full_scan_at':0}

def fresh_rows(record,include_expiry=False):
    """Produce display rows only from individually valid records."""
    record=normalize(record)
    videos=[]; schedule=[]
    for r in record['entries'].values():
        if not valid(r):continue
        if isinstance(r.get('video'),dict):
            row=dict(r['video'])
            if include_expiry:row['apiExpiresAt']=int(r['checked']+MAX_AGE)
            videos.append(row)
        schedule.extend(r.get('schedules',[]))
    # The same schedule may be referenced by different videos.
    return videos,list({r['id']:r for r in schedule}.values())

def prune(record):
    record=normalize(record)
    record['entries']={vid:r for vid,r in record['entries'].items() if valid(r)}
    if not valid(record):
        record.update(head=[],scan_active=False,scan_token='',full_scan_at=0)
    return record

def collect(game,playlist,previous,legacy):
    state=normalize(previous)
    entries=state['entries']
    now=time.time()
    known={vid for vid,r in entries.items() if r.get('video')}|{id_from_url(x.get('url','')) for x in legacy if x.get('game')==game}
    base=read(Path('data')/(game+'.json'),{}).get('events',[])
    excluded={id_from_url(x.get('url','')) for x in base if x.get('type')=='broadcast'}
    known_schedules={id_from_url(x.get('url','')) for x in base if x.get('type') in ('broadcast','update')}
    counts={'pages':0,'metadata':0,'new':0,'revalidated':0,'removed':0}
    def inspect(ids):
        ids=list(dict.fromkeys(i for i in ids if VID.fullmatch(i)))
        for j in range(0,len(ids),50):
            batch=ids[j:j+50]
            result=request('videos',part='snippet,contentDetails,liveStreamingDetails,status',id=','.join(batch))
            received={x.get('id'):x for x in result if x.get('id') in batch}
            checked=time.time()
            for vid in batch:
                old=entries.get(vid,{})
                item=received.get(vid)
                row=None; rows=[]
                if item:
                    rows=schedules(game,item)
                    row,_=ordinary(game,item,known,excluded)
                # A successful authoritative lookup omitting an ID means
                # unavailable/private/deleted. A failed HTTP request never enters here.
                entries[vid]={'checked':checked,'video':row,'schedules':rows}
                if row:known.add(vid)
                if old:counts['revalidated']+=1
                else:counts['new']+=1
                if old.get('video') and not row:counts['removed']+=1
            counts['metadata']+=len(batch)
    def due(vid):
        rec=entries.get(vid,{})
        return not rec or not valid(rec) or now-rec['checked']>=REFRESH_AGE
    def listing(token=''):
        params=dict(part='contentDetails',playlistId=playlist,maxResults=50)
        if token:params['pageToken']=token
        doc=request('playlistItems',page=True,**params)
        counts['pages']+=1
        ids=[x.get('contentDetails',{}).get('videoId','') for x in doc['items']]
        ids=[x for x in ids if VID.fullmatch(x)]
        inspect([i for i in ids if due(i)])
        return ids,doc.get('nextPageToken','')
    # Always scan the head; only lookup new or due IDs.
    head,next_token=listing()
    old_head=set(state.get('head',[]))
    state['head']=head
    # First run/recovery or a missed head overlap: walk the complete uploads
    # playlist. Also rescan every two weeks to find older newly public videos.
    restart=not state.get('full_scan_at') or now-state.get('full_scan_at',0)>=REFRESH_AGE
    if state.get('scan_active') and old_head & set(head):
        token=state.get('scan_token','')
        if not token:token=next_token
    elif restart or (head and not old_head.intersection(head)):
        token=next_token
        state['scan_active']=True
    else:token=''
    if state.get('scan_active'):
        seen=set()
        while token and counts['pages']<PAGE_LIMIT:
            if token in seen:raise RuntimeError('Repeated uploads page token')
            seen.add(token)
            try:_,token=listing(token)
            except RuntimeError as exc:
                if 'HTTP 400' not in str(exc):raise
                # A changed playlist may invalidate a saved cursor. Retry
                # from the head on the next run, retaining what was collected.
                print(f'YouTube API {game}: playlist cursor reset',flush=True)
                token=next_token;break
        state['scan_token']=token
        state['scan_active']=bool(token)
        if not token:state['full_scan_at']=time.time()
    # Refresh previously known IDs outside the current uploads window in
    # batches, oldest verification first. No archive-size cap.
    pending=sorted((i for i in set(entries)|known|known_schedules if VID.fullmatch(i) and due(i)),key=lambda i:(entries.get(i,{}).get('checked',0),i))
    inspect(pending[:REFRESH_BATCH_LIMIT*50])
    state['checked']=time.time()
    state=prune(state)
    videos,schedule=fresh_rows(state)
    print(f'YouTube API {game}: pages={counts["pages"]}, metadata={counts["metadata"]}, new IDs={counts["new"]}, revalidated IDs={counts["revalidated"]}, unavailable/filtered={counts["removed"]}, archive={len(videos)}, schedules={len(schedule)}, backfill pending={state["scan_active"]}, refresh deferred={max(0,len(pending)-REFRESH_BATCH_LIMIT*50)}',flush=True)
    return state

def playlist_probe_enabled():
    # Only probe on a manual videos run, never on scheduled updates or publish.
    if os.environ.get('GITHUB_EVENT_NAME') != 'workflow_dispatch':
        return False
    event_file=os.environ.get('GITHUB_EVENT_PATH')
    if not event_file:return False
    event=read(Path(event_file),{})
    return isinstance(event,dict) and (event.get('inputs') or {}).get('task')=='videos'

def probe_playlist_types(game,channel,state):
    # These generated playlist prefixes are undocumented. A successful API
    # response is a test result, not an authoritative classification yet.
    print(f'YouTube playlist probe {game}: BEGIN (first page only)',flush=True)
    groups={}
    head=set(state.get('head',[]))
    ordinary_ids={vid for vid,r in normalize(state)['entries'].items() if r.get('video')}
    for label,prefix in [('videos','UULF'),('shorts','UUSH')]:
        try:
            if not channel.startswith('UC'):raise ValueError('Unexpected channel ID')
            doc=request('playlistItems',page=True,part='snippet,contentDetails',playlistId=prefix+channel[2:],maxResults=50)
            ids=set()
            wrong_owner=0
            invalid=0
            for item in doc['items']:
                vid=item.get('contentDetails',{}).get('videoId','')
                owner=item.get('snippet',{}).get('videoOwnerChannelId')
                if owner and owner!=channel:
                    wrong_owner+=1
                    continue
                if not VID.fullmatch(vid):
                    invalid+=1
                    continue
                ids.add(vid)
            groups[label]=ids
            print(f'YouTube playlist probe {game} {label} ({prefix}): OK items={len(doc["items"])} unique_ids={len(ids)} more={bool(doc.get("nextPageToken"))} wrong_owner={wrong_owner} invalid={invalid} uploads_head_match={len(ids & head)} archive_match={len(ids & ordinary_ids)}',flush=True)
        except Exception as exc:
            print(f'YouTube playlist probe {game} {label} ({prefix}): FAILED {str(exc)[:150]}',flush=True)
    if len(groups)==2:
        overlap=groups['videos'] & groups['shorts']
        covered=groups['videos'] | groups['shorts']
        print(f'YouTube playlist probe {game}: overlap={len(overlap)} uploads_head={len(head)} uploads_head_classified={len(head & covered)} uploads_head_unmatched={len(head-covered)}',flush=True)
    else:
        print(f'YouTube playlist probe {game}: comparison unavailable',flush=True)
    print(f'YouTube playlist probe {game}: END (no classification changes)',flush=True)

def main():
    previous=cache_read(); legacy=read(LEGACY,{}).get('events',[])
    success=0; result={g:prune(r) for g,r in previous.items() if g in CHANNEL_IDS}
    try:
        channels=request('channels',part='contentDetails',id=','.join(CHANNEL_IDS.values()))
        playlists={x['id']:x.get('contentDetails',{}).get('relatedPlaylists',{}).get('uploads') for x in channels}
    except Exception as exc:
        print('YouTube API unavailable:',str(exc)[:150],flush=True);print(f'Official videos success=0/{len(CHANNEL_IDS)}');return 1
    for game,channel in CHANNEL_IDS.items():
        try:
            playlist=playlists.get(channel)
            if not playlist:raise ValueError('Official channel uploads playlist unavailable')
            result[game]=collect(game,playlist,result.get(game,{}),legacy)
            success+=1;print(f'Official videos {game} OK: {len(fresh_rows(result[game])[0])} archived entries',flush=True)
            # Checkpoint after each successful channel, so later failures do not
            # discard valid collected data. No API data is committed to Git.
            write(CACHE,{'schema':2,'channels':result})
        except Exception as exc:print(f'Official videos {game} unavailable: {str(exc)[:150]}',flush=True)
        if playlist_probe_enabled():
            try:probe_playlist_types(game,channel,result.get(game,{}))
            except Exception as exc:print(f'YouTube playlist probe {game}: unavailable {str(exc)[:150]}',flush=True)
    print(f'YouTube API requests: {REQUEST_COUNT} (excludes transport retries)',flush=True)
    print(f'Official videos success={success}/{len(CHANNEL_IDS)}')
    return 0 if success==len(CHANNEL_IDS) else 1

def publish(dest):
    import collect_nte as nte
    import collect_silver as silver
    previous=cache_read();legacy=read(LEGACY,{}).get('events',[]); dest=Path(dest)
    videos=[e for e in legacy if e.get('game') not in previous]
    for game,record in previous.items():
        archive,schedule=fresh_rows(record,include_expiry=True)
        videos.extend(archive)
        if game not in ('nte','silver'):continue
        path=dest/(game+'.json');payload=read(path,{})
        if not isinstance(payload.get('events'),list):continue
        events={r['id']:r for r in payload['events']}
        for row in schedule:
            if game=='nte':
                # Allow API to supplement, never to replace a confirmed website update.
                if row.get('type')=='update' and any(r.get('type')=='update' and not r.get('preview') and r.get('title','').split(' 버전')[0]==row.get('title','').split(' 버전')[0] for r in events.values()):continue
                nte.merge(events,row)
            else:
                prior=next((r for r in events.values() if r.get('type')==row.get('type') and r.get('title')==row.get('title') and r.get('start','')[:10]==row.get('start','')[:10]),{})
                row=dict(row,id=prior.get('id',row['id']));events[row['id']]=silver.merge(prior,row)
        payload['events']=list(events.values());write(path,payload)
    write(dest/'videos.json',{'schema':1,'events':sorted({x['id']:x for x in videos}.values(),key=lambda x:(x['start'],x['id']))})
    print('YouTube API display data published:',len(videos),'videos',flush=True)

if __name__=='__main__':
    if len(sys.argv)==3 and sys.argv[1]=='--publish':publish(sys.argv[2])
    else:sys.exit(main())
