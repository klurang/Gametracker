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
import version_calendar as vc

CHANNEL_IDS = {'cza':'UCniAsoSWiHsfeCJNJPZ0Jzg','zzz':'UCmry1hfaRHI_iTfxUMhC8mA','endfield':'UCIf9gYpmmIJV7flBhUhuqYQ','ww':'UCKuq0c-RXYaulECSuu5hFug','nte':'UC0042GfGERAl0AzXR0j8TPA','silver':'UC2_90rY9bL2-aAK1Ttox6Pw','azur':'UC-oeDuoqDPpQ_OmgVP2Rh2Q','nikke':'UCzoVPjV8FF2om0Zj3XRPwVw'}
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
KIND_PAGE_LIMIT=10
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
    if game=='cza' and live:
        import collect_cza as c
        if c.PREVIEW.search(title):return None,'broadcast/private'
    # Completed premieres may also have liveStreamingDetails. Preserve known
    # normal videos and trailer-type premieres; reject other live archives.
    if live and not (live.get('actualEndTime') and (vid in known or TRAILER.search(title))):return None,'broadcast/private'
    # Accept all positive-length public uploads, including Shorts.
    if dur is None or dur==0:return None,'unknown duration'
    row=dict(id='video-'+hashlib.sha1((game+':'+vid).encode()).hexdigest()[:20],game=game,type='video',title=title,start=stamp.strftime('%Y-%m-%dT%H:%M'),end='',url='https://www.youtube.com/watch?v='+vid,source='official-youtube',done=False)
    if game=='cza':
        t=sn.get('thumbnails',{}).get('maxres',{})
        if t.get('width',0)>=1280 and t.get('height',0)*16==t.get('width',0)*9 and t.get('url','').startswith('https://i.ytimg.com/'):
            row['thumbnail16x9']=t['url']
    return row,'ok'

def schedules(game,item):
    if game=='nte':import collect_nte as nte
    if game=='silver':import collect_silver as silver
    sn=item.get('snippet',{});vid=item.get('id','');title=sn.get('title','');desc=sn.get('description','')
    if not VID.fullmatch(vid) or sn.get('channelId')!=CHANNEL_IDS[game] or item.get('status',{}).get('privacyStatus')!='public':return []
    url='https://www.youtube.com/watch?v='+vid;stamp=published(sn)
    if game=='nikke':
        from collect_nikke import PREVIEW, SKIP_BROADCAST
        if not PREVIEW.search(title) or SKIP_BROADCAST.search(title):return []
        live=item.get('liveStreamingDetails') or {}
        start=live.get('scheduledStartTime') or live.get('actualStartTime')
        if not start:return []
        when=dt.datetime.fromisoformat(start.replace('Z','+00:00')).astimezone(KST).strftime('%Y-%m-%dT%H:%M')
        return [dict(id='nikke-'+hashlib.sha1(('broadcast:'+vid).encode()).hexdigest()[:20],game='nikke',type='broadcast',title=title,start=when,end='',url=url,source='official-youtube',confirmedPreview=True,done=False,preview=False,**({'airedAt':live['actualStartTime']} if live.get('actualStartTime') else {}))]
    if game=='cza':
        import collect_cza as c
        live=item.get('liveStreamingDetails') or {}
        match=c.PREVIEW.search(title)
        if match:
            start=live.get('scheduledStartTime') or live.get('actualStartTime')
            if start:
                when=dt.datetime.fromisoformat(start.replace('Z','+00:00')).astimezone(KST).strftime('%Y-%m-%dT%H:%M')
                n=next(x for x in match.groups() if x)
                r=c.row('broadcast',f'시즌 {n} 프리뷰 방송',when,'',url,confirmedPreview=True,czaLiveLink=True,**({'airedAt':live['actualStartTime']} if live.get('actualStartTime') else {}));r['source']='official-youtube';return [r]
        if stamp and c.PREVIEW.search(desc):
            r=c.preview_row(title,desc,url,stamp.date())
            if r:
                r.pop('noticeUrl',None);r.pop('noticeSource',None);r['source']='official-youtube';return [r]
        return []
    if game=='nte':
        rows=nte.video_entries(title,desc,url,stamp.year) if stamp else []
    elif game=='silver':
        rows=silver.broadcast(title,desc,url)+silver.preview_rows(title+'\n'+desc,url)
    else:rows=[]
    if BROADCAST.search(title) or (game=='endfield' and re.search(r'미리\s*보기|프리뷰',title)) or (game=='ww' and re.search(r'프리뷰|버전.*예고 방송',title)):
        live=item.get('liveStreamingDetails') or {}
        start=live.get('scheduledStartTime') or live.get('actualStartTime')
        try:
            when=dt.datetime.fromisoformat(start.replace('Z','+00:00')).astimezone(KST).strftime('%Y-%m-%dT%H:%M')
        except (AttributeError,ValueError,TypeError):when=None
        if when:
            version=re.search(r'(\d+\.\d+)\s*버전',title)
            label=version[1]+' 버전 특별 방송' if version else ('정식 출시 프리뷰 특별 방송' if '정식 출시' in title else title)
            if game in ('azur','ww','endfield','zzz'):
                rows=[dict(id=game+'-'+hashlib.sha1(('broadcast:'+vid).encode()).hexdigest()[:20],game=game,type='broadcast',title=label,start=when,end='',url=url,source=game+'-official',done=False,preview=False)]
            elif game in ('nte','silver'):
                rows=[r for r in rows if r['type']!='broadcast']+[(nte.entry if game=='nte' else silver.entry)('broadcast',label,when,'',url)]
    rows=[r for r in rows if r['type']!='update']
    if game in ('endfield','zzz'):
        for row in rows:
            if game=='endfield':row['title']=title
            if live.get('actualStartTime'):row['airedAt']=live['actualStartTime']
        return rows
    release=vc.video(game,title,desc,url,stamp)
    if release:rows.append(release)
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
            kind=r.get('videoKind')
            checked=r.get('kindChecked',0)
            row['videoKind']=kind if kind in ('video','short') and isinstance(checked,(int,float)) and 0<=time.time()-checked<MAX_AGE else 'unknown'
            if include_expiry:row['apiExpiresAt']=int(r['checked']+MAX_AGE)
            videos.append(row)
        schedule.extend(r.get('schedules',[]))
    # The same schedule may be referenced by different videos.
    return videos,list({r['id']:r for r in schedule}.values())

def prune(record):
    record=normalize(record)
    record['entries']={vid:r for vid,r in record['entries'].items() if valid(r)}
    if not valid(record):
        record.update(head=[],scan_active=False,scan_token='',full_scan_at=0,kindScan={})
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
                entries[vid]={'checked':checked,'video':row,'schedules':rows,**{k:old[k] for k in ('videoKind','kindChecked') if k in old}}
                if row:known.add(vid)
                if old:counts['revalidated']+=1
                else:counts['new']+=1
                if old.get('video') and not row:counts['removed']+=1
            counts['metadata']+=len(batch)
    def due(vid):
        rec=entries.get(vid,{})
        if game in ('endfield','cza') and any(e.get('type')=='broadcast' and not e.get('airedAt') and
                -6*3600<=now-dt.datetime.fromisoformat(e['start']).replace(tzinfo=KST).timestamp()<12*3600
                for e in rec.get('schedules',[])):return True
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

def classify_playlists(game,channel,state):
    """Use positive membership in generated YouTube playlists, not duration.
    Recheck the head each run and traverse all pages initially/every 14 days.
    On failures retain previous classifications; the normal collector still succeeds.
    """
    now=time.time()
    previous=state.get('kindScan') or {}
    pending=previous.get('pending')
    last_full=previous.get('fullAt',0)
    if not isinstance(pending,dict) or now-pending.get('started',0)>=REFRESH_AGE:
        pending=None
    if pending is None and now-last_full>=REFRESH_AGE:
        pending={'started':now,'groups':{}}
    # Work on a copy so a failure cannot corrupt a previous checkpoint.
    pending=json.loads(json.dumps(pending)) if pending else None
    heads={}
    pages=0
    def listing(prefix,token=''):
        nonlocal pages
        params=dict(part='snippet,contentDetails',playlistId=prefix+channel[2:],maxResults=50)
        if token:params['pageToken']=token
        doc=request('playlistItems',page=True,**params);pages+=1
        ids=set()
        for item in doc['items']:
            vid=item.get('contentDetails',{}).get('videoId','')
            owner=item.get('snippet',{}).get('videoOwnerChannelId')
            if owner and owner!=channel:raise ValueError('Unexpected playlist video owner')
            if not VID.fullmatch(vid):raise ValueError('Unexpected playlist video ID')
            ids.add(vid)
        return ids,doc.get('nextPageToken','')
    try:
        if not channel.startswith('UC'):raise ValueError('Unexpected channel ID')
        for kind,prefix in [('video','UULF'),('short','UUSH')]:
            head,token=listing(prefix);heads[kind]=head;head_token=token
            if pending is None:continue
            group=pending['groups'].get(kind)
            if group is None:
                group={'ids':sorted(head),'token':token,'done':not token}
            else:
                group['ids']=sorted(set(group['ids'])|head)
            ids=set(group['ids']);seen=set()
            # A resumable checkpoint bounds API usage even for large channels.
            for _ in range(KIND_PAGE_LIMIT-1):
                token=group['token']
                if not token:break
                if token in seen:raise ValueError('Repeated playlist cursor')
                seen.add(token)
                try:page_ids,next_token=listing(prefix,token)
                except RuntimeError as exc:
                    if 'HTTP 400' not in str(exc):raise
                    # Playlist changed: restart this group from its current head.
                    group={'ids':sorted(head),'token':head_token,'done':not head_token}
                    ids=set(head);break
                ids.update(page_ids);group['token']=next_token
            group['ids']=sorted(ids);group['done']=not group['token']
            pending['groups'][kind]=group
    except Exception as exc:
        print(f'YouTube format {game}: unavailable, keeping prior classification ({str(exc)[:150]})',flush=True)
        return
    complete=pending is not None and all(pending['groups'][kind]['done'] for kind in ('video','short'))
    groups={kind:set(pending['groups'][kind]['ids']) if pending else heads[kind] for kind in ('video','short')}
    # During a partial full scan, accumulated positive evidence is usable.
    overlap=groups['video'] & groups['short']
    checked=time.time()
    for vid,r in state['entries'].items():
        if not r.get('video'):continue
        if vid in overlap:
            r.update(videoKind='unknown',kindChecked=checked)
        elif vid in groups['video']:
            r.update(videoKind='video',kindChecked=checked)
        elif vid in groups['short']:
            r.update(videoKind='short',kindChecked=checked)
        elif complete:
            r.update(videoKind='unknown',kindChecked=checked)
    state['kindScan']={'fullAt':checked if complete else last_full,'pending':None if complete else pending}
    rows=fresh_rows(state)[0]
    counts={k:sum(r.get('videoKind')==k for r in rows) for k in ('video','short','unknown')}
    print(f'YouTube format {game}: videos={counts["video"]} shorts={counts["short"]} unknown={counts["unknown"]} overlap={len(overlap)} pages={pages} backfill pending={bool(state["kindScan"]["pending"])}',flush=True)

def main():
    previous=cache_read(); legacy=read(LEGACY,{}).get('events',[])
    success=0; result={g:prune(r) for g,r in previous.items() if g in CHANNEL_IDS}
    only=set(filter(None,os.getenv('GT_VIDEO_ONLY','').split(',')))
    selected={g:v for g,v in CHANNEL_IDS.items() if not only or g in only}
    if not selected or not previous:selected=CHANNEL_IDS
    print('YouTube target channels:', sorted(selected))
    try:
        channels=request('channels',part='contentDetails',id=','.join(selected.values()))
        playlists={x['id']:x.get('contentDetails',{}).get('relatedPlaylists',{}).get('uploads') for x in channels}
    except Exception as exc:
        print('YouTube API unavailable:',str(exc)[:150],flush=True);print(f'Official videos success=0/{len(selected)}');return 1
    for game,channel in selected.items():
        try:
            playlist=playlists.get(channel)
            if not playlist:raise ValueError('Official channel uploads playlist unavailable')
            result[game]=collect(game,playlist,result.get(game,{}),legacy)
            classify_playlists(game,channel,result[game])
            success+=1;print(f'Official videos {game} OK: {len(fresh_rows(result[game])[0])} archived entries',flush=True)
            # Checkpoint after each successful channel, so later failures do not
            # discard valid collected data. No API data is committed to Git.
            write(CACHE,{'schema':2,'channels':result})
        except Exception as exc:print(f'Official videos {game} unavailable: {str(exc)[:150]}',flush=True)
    print(f'YouTube API requests: {REQUEST_COUNT} (excludes transport retries)',flush=True)
    print(f'Official videos success={success}/{len(selected)}')
    return 0 if success==len(selected) else 1

# Shared announcement priority. The existing YouTube cache and pickup trigger
# consume the original rows, not these display-only merged rows.
NOTICE_HOSTS={'nte':'nte.perfectworld.com','silver':'silverpalace.elementagames.com',
              'azur':'azurpromilia.nexon.com','ww':'game.naver.com',
              'endfield':'endfield.gryphline.com','zzz':'zenless.hoyoverse.com','cza':'page.onstove.com','nikke':'game.naver.com'}
PREVIEW_NAME=re.compile(r'특별\s*(?:생)?방송|프리뷰|미리\s*보기|예고\s*방송|생\s*방송')
NOT_PREVIEW=re.compile(r'드롭스|총\s*정리|요약|종료|다시\s*보기|하이라이트|당첨|방송\s*정보|응원\s*이벤트')

def preview_title(title):
    return bool(vc.version(title) and PREVIEW_NAME.search(title) and not NOT_PREVIEW.search(title))

def preview_notice(game,title,body,url,anchor=None,source='official-site'):
    """Accept only a version broadcast notice with an explicit start clock."""
    import schedule_time as st
    if not preview_title(title):return None
    anchor=anchor or dt.datetime.now(KST).date()
    body=vc.clean(body)
    date=r'(?:(20\d\d)\s*[년./-]\s*)?(\d{1,2})\s*(?:월\s*(\d{1,2})\s*일|[./-]\s*(\d{1,2}))'
    pattern=re.compile(r'(?:특별\s*(?:생)?방송|프리뷰\s*(?:특별\s*)?방송|방송\s*(?:일시|시간|예정일)|생\s*방송|방송)\s*(?:이|은|을|는|일시|시간|예정일|:|：|\s)*'+date+r'\s*(?:\([월화수목금토일]\))?\s*(?:저녁|아침)?\s*('+st.CLOCK.pattern+r')',re.I)
    times=set()
    for m in pattern.finditer(body):
        year,mo,d1,d2,clock=m.groups()[:5]
        try:
            day=dt.date(int(year or anchor.year),int(mo),int(d1 or d2))
            if not year:
                if anchor.month==12 and day.month==1:day=day.replace(year=anchor.year+1)
                elif anchor.month==1 and day.month==12:day=day.replace(year=anchor.year-1)
                if not -7<=(day-anchor).days<=60:continue
            t=st.clock(clock)
            tail=body[m.end():].lstrip()
            if re.match(r'\s*(?:~|～|∼|부터\s*[^\n]*까지)',tail):continue
            zone=st.label(tail)
            if not zone and game=='ww':zone='KST' # Korean official Lounge notice
            if not zone:continue
            start,_,note=st.korean_range(game,day.isoformat()+'T'+t,'',zone)
            if not note and 'T' in start:times.add(start)
        except (ValueError,TypeError):continue
    if len(times)!=1:return None
    v=vc.version(title);start=next(iter(times))
    ident=game+'-'+hashlib.sha1(('notice-broadcast:'+v+':'+start[:10]).encode()).hexdigest()[:20]
    return dict(id=ident,game=game,type='broadcast',title=v+' 버전 특별 방송',start=start,end='',url=url,
                noticeUrl=url,noticeSource=source,source=game+'-official',done=False,preview=False)

def notice_rank(row):
    if row.get('noticeSource') in ('official-lounge','discord-x'):return 1
    url=row.get('noticeUrl') or row.get('url','')
    host=urllib.parse.urlsplit(url).hostname
    if row.get('noticeUrl') or host==NOTICE_HOSTS.get(row.get('game')):return 2
    return 0

def matching_broadcast(game,row,events):
    """Never join different versions; Endfield may broadcast the same version twice."""
    options=[]
    v=vc.version(row.get('title',''))
    vid=id_from_url(row.get('url',''))
    day=dt.date.fromisoformat(row['start'][:10])
    for k,r in events.items():
        if r.get('type')!='broadcast':continue
        if k==row['id'] or (vid and vid==id_from_url(r.get('url',''))):return [k]
        rv=vc.version(r.get('title',''))
        if v and rv and v!=rv:continue
        try:distance=abs((day-dt.date.fromisoformat(r['start'][:10])).days)
        except (ValueError,KeyError):continue
        if v and v==rv and distance<=(1 if game=='endfield' else 7):options.append(k)
        elif not (v and rv) and distance==0 and (row.get('start')==r.get('start') or row.get('title')==r.get('title')):options.append(k)
    return options

def merge_broadcast(events,row,*,youtube=False):
    game=row['game']
    options=matching_broadcast(game,row,events)
    if len(options)>1:
        # Multiple candidate broadcasts: do not attach to the wrong one.
        print('Broadcast match ambiguous:',game,row['title'],row['start']);return
    old=events.get(options[0],{}) if options else {}
    if youtube:
        if game=='cza' and old.get('czaLiveLink') and not row.get('czaLiveLink'):return
        if old and notice_rank(old):
            if old['start']!=row['start']:print('Broadcast time discrepancy:',game,old['start'],row['start'],'retained notice time')
            result=dict(old,url=row['url'],noticeUrl=old.get('noticeUrl') or old['url'])
            if game=='cza':
                if row.get('airedAt'):result['airedAt']=row['airedAt']
                if row.get('czaLiveLink'):result['czaLiveLink']=True
        else:result=dict(row,id=old.get('id',row['id']))
    elif old and notice_rank(old)>notice_rank(row):
        return
    else:result=dict(row,id=old.get('id',row['id']))
    v=vc.version(result['title'])
    if v:result['title']=v+' 버전 특별 방송'
    events[result['id']]=result

def publish(dest):
    import pickup_kind as tags
    import collect_nte as nte
    import collect_silver as silver
    previous=cache_read();legacy=read(LEGACY,{}).get('events',[]); dest=Path(dest)
    videos=[e for e in legacy if e.get('game') not in previous]
    for game,record in previous.items():
        archive,schedule=fresh_rows(record,include_expiry=True)
        videos.extend(archive)
        if game not in ('nte','silver','azur','ww','endfield','zzz','cza','nikke'):continue
        path=dest/(game+'.json');payload=read(path,{})
        if not isinstance(payload.get('events'),list):continue
        events={r['id']:r for r in payload['events']}
        for e in events.values():
            if e.get('type')=='broadcast' and e.get('noticeUrl') and not id_from_url(e.get('url','')):
                e['url']=e['noticeUrl']
        for row in schedule:
            if row.get('type')=='update' and (Path('data/version-calendar.json').exists() or os.getenv('GT_VERSIONS')=='1'):
                continue  # Shared version calendar owns these rows after migration.
            if row.get('type')=='broadcast':
                merge_broadcast(events,row,youtube=True)
                continue
            if game=='nte':
                # Allow API to supplement, never to replace a confirmed website update.
                if row.get('type')=='update' and any(r.get('type')=='update' and not r.get('preview') and r.get('title','').split(' 버전')[0]==row.get('title','').split(' 버전')[0] for r in events.values()):continue
                nte.merge(events,row)
            elif game in ('azur','ww','endfield','zzz'):
                events[row['id']]=row
            else:
                if row.get('type')=='pickup':
                    prior=tags.previous_round_item(events.values(),row) or {}
                else:prior=next((r for r in events.values() if r.get('type')==row.get('type') and r.get('title')==row.get('title') and r.get('start','')[:10]==row.get('start','')[:10]),{})
                row=dict(row,id=prior.get('id',row['id']));events[row['id']]=silver.merge(prior,row)
        if any(r.get('type')=='pickup' for r in schedule):
            tags.classify(events.values(),payload['events'])
        payload['events']=list(events.values());write(path,payload)
    write(dest/'videos.json',{'schema':1,'events':sorted({x['id']:x for x in videos}.values(),key=lambda x:(x['start'],x['id']))})
    print('YouTube API display data published:',len(videos),'videos',flush=True)

if __name__=='__main__':
    if len(sys.argv)==3 and sys.argv[1]=='--publish':publish(sys.argv[2])
    else:sys.exit(main())
