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
SHORT=re.compile(r'(?<![\w])(?:#shorts?|shorts?|쇼츠)(?![\w])',re.I)
TRAILER=re.compile(r'\bPV\b|트레일러|Trailer|티저|Teaser|캐릭터\s*(?:소개|애니메이션)|실제\s*플레이|특별\s*영상|\bOST\b|뮤직\s*비디오|숨겨진\s*책장|IMPRESSIONS',re.I)
MAX_AGE=21*86400

def read(path, default):
    try:return json.loads(path.read_text(encoding='utf-8'))
    except (OSError,ValueError):return default

def write(path,doc):
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_suffix('.tmp');tmp.write_text(json.dumps(doc,ensure_ascii=False,indent=2)+'\n',encoding='utf-8');tmp.replace(path)

def cache_read():
    doc=read(CACHE,{})
    return doc.get('channels',{}) if isinstance(doc,dict) and doc.get('schema')==1 and isinstance(doc.get('channels'),dict) else {}

def valid(record):
    try:return 0<=time.time()-record['checked']<MAX_AGE
    except (KeyError,TypeError):return False

def request(resource,**params):
    key=os.environ.get('YOUTUBE_API_KEY','').strip()
    if not key:raise RuntimeError('YOUTUBE_API_KEY secret missing')
    url=API+resource+'?'+urllib.parse.urlencode(params)
    req=urllib.request.Request(url,headers={'x-goog-api-key':key,'Accept':'application/json'})
    try:
        with urllib.request.urlopen(req,timeout=12) as r:raw=r.read(5_000_001)
        if len(raw)>5_000_000:raise ValueError('API response too large')
        doc=json.loads(raw)
        if not isinstance(doc.get('items'),list):raise ValueError('API returned no items field')
        return doc['items']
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
    if SHORT.search(title) or any(SHORT.fullmatch(str(tag)) for tag in sn.get('tags',[])):return None,'short'
    if dur is None or dur==0:return None,'unknown duration'
    # API has no public isShorts flag. Protect already verified normal videos
    # and recognizable PV/trailer titles; ambiguous <=3-minute videos withheld.
    if dur<=180 and vid not in known and not TRAILER.search(title):return None,'short ambiguous'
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

def collect(game,playlist,previous,legacy):
    items=request('playlistItems',part='contentDetails',playlistId=playlist,maxResults=50)
    recent=[x.get('contentDetails',{}).get('videoId','') for x in items]
    old=previous.get('videos',[]) if valid(previous) else []
    # Previously classified normal videos stay classified and are revalidated,
    # including those from the old RSS dataset. API metadata is not written to Git.
    known={id_from_url(x.get('url','')) for x in old+legacy if x.get('game')==game}
    base=read(Path('data')/(game+'.json'),{}).get('events',[])
    excluded={id_from_url(x.get('url','')) for x in base if x.get('type')=='broadcast'}
    known_schedules={id_from_url(x.get('url','')) for x in base+(previous.get('schedules',[]) if valid(previous) else []) if x.get('type') in ('broadcast','update')}
    ids=list(dict.fromkeys(x for x in recent+sorted(known|known_schedules) if VID.fullmatch(x)))[:150]
    result=[]
    for i in range(0,len(ids),50):result.extend(request('videos',part='snippet,contentDetails,liveStreamingDetails,status',id=','.join(ids[i:i+50])))
    if recent and not result:raise RuntimeError('No video metadata returned for nonempty upload list')
    rows=[]; schedule=[];ambiguous=0
    for item in result:
        if item.get('id') not in ids:continue
        schedule.extend(schedules(game,item))
        row,reason=ordinary(game,item,known,excluded)
        if row:rows.append(row)
        elif reason=='short ambiguous':ambiguous+=1
    rows=sorted(rows,key=lambda x:x['start'],reverse=True)[:50]
    print(f'YouTube API {game}: uploads={len(recent)}, metadata={len(result)}, ambiguous short videos={ambiguous}, schedules={len(schedule)}',flush=True)
    return {'checked':time.time(),'videos':rows,'schedules':list({r['id']:r for r in schedule}.values())}

def main():
    previous=cache_read(); legacy=read(LEGACY,{}).get('events',[])
    success=0; result=dict(previous)
    try:
        channels=request('channels',part='contentDetails',id=','.join(CHANNEL_IDS.values()))
        playlists={x['id']:x.get('contentDetails',{}).get('relatedPlaylists',{}).get('uploads') for x in channels}
    except Exception as exc:
        print('YouTube API unavailable:',str(exc)[:150],flush=True);print(f'Official videos success=0/{len(CHANNEL_IDS)}');return 1
    for game,channel in CHANNEL_IDS.items():
        try:
            playlist=playlists.get(channel)
            if not playlist:raise ValueError('Official channel uploads playlist unavailable')
            result[game]=collect(game,playlist,previous.get(game,{}),legacy)
            success+=1;print(f'Official videos {game} OK: {len(result[game]["videos"])} recent entries',flush=True)
        except Exception as exc:print(f'Official videos {game} unavailable: {str(exc)[:150]}',flush=True)
    # Retain a marker for expired entries, not their old API metadata.
    result={game:(record if valid(record) else {'checked':0,'videos':[],'schedules':[]}) for game,record in result.items() if game in CHANNEL_IDS}
    if success:write(CACHE,{'schema':1,'channels':result})
    print(f'Official videos success={success}/{len(CHANNEL_IDS)}')
    return 0 if success==len(CHANNEL_IDS) else 1

def publish(dest):
    import collect_nte as nte
    import collect_silver as silver
    previous=cache_read();legacy=read(LEGACY,{}).get('events',[]); dest=Path(dest)
    videos=[e for e in legacy if e.get('game') not in previous]
    for game,record in previous.items():
        if not valid(record):continue
        videos.extend(record.get('videos',[]))
        if game not in ('nte','silver'):continue
        path=dest/(game+'.json');payload=read(path,{})
        if not isinstance(payload.get('events'),list):continue
        events={r['id']:r for r in payload['events']}
        for row in record.get('schedules',[]):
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
