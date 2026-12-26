"""Offline regression checks. No remote requests or git calls."""
import json,os,tempfile,datetime as dt
from pathlib import Path
from unittest.mock import patch
import pickup_schedule as p,collect_videos as videos
import endfield_preview as ef
from event_rules import mark_attendance

def test():
    g='endfield'
    item=dict(id='123456789ab',snippet=dict(title='「신규 버전 & 2.0 공개 미리보기」 특별 방송',channelId=videos.CHANNEL_IDS[g]),
              status={'privacyStatus':'public'},liveStreamingDetails=dict(scheduledStartTime='2026-12-27T12:00:00Z'))
    t=dt.datetime(2026,12,28,0,33,tzinfo=p.KST)
    state=dict(ready={},attempts={},collab={})
    assert not p.due(g,videos.schedules(g,item),t,state)
    item['liveStreamingDetails']['actualStartTime']='2026-12-27T12:00:00Z'
    rows=videos.schedules(g,item)
    key=p.due(g,rows,t,state)
    assert key=='endfield|preview|2026-12-27'
    sig=dict(game=g,type='broadcast',source='endfield-official',confirmedPreview=True,start='2026-12-27T22:00:00+09:00')
    assert not p.due(g,rows+[sig],t,state)
    t+=dt.timedelta(hours=1)
    assert p.due(g,[sig],t,state)==key
    assert not p.due(g,rows,t.replace(hour=7),state)
    assert not p.due(g,rows,t+dt.timedelta(days=1),state)
    assert not p.due(g,[dict(rows[0],title='일반 생방송')],t,state)
    docs={g:{'events':[]}}
    calls=[]
    free=['/game/endfield','로빈','1/7',False,False,False,True]
    paid=free[:6]+[False]
    assert not p.batch(state,docs,{g:key},t,lambda _:None,lambda:calls.append(1) or [free])
    assert not docs[g]['events']
    assert not p.due(g,rows,t+dt.timedelta(hours=1),state)
    t+=dt.timedelta(hours=2)
    assert p.due(g,rows,t,state)==key
    assert p.batch(state,docs,{g:key},t,lambda _:None,lambda:calls.append(2) or [free,paid])=={g}
    assert len(docs[g]['events'])==1
    state['collab'][g]=[p.tags.identity(docs[g]['events'][0])[1]]
    p.remember(state,docs)
    assert docs[g]['events'][0]['pickupKind']=='collab'
    assert not p.due(g,rows,t+dt.timedelta(hours=2),state)
    state['attempts'][key]['ok']=False
    assert not p.due(g,rows,t+dt.timedelta(hours=2),state) and len(calls)==2
    for game in p.GAMES:
        event=dict(type='event',game=game,title='신규 동료')
        assert mark_attendance(dict(event),'캐릭터 무료 배포')['freeCharacter']
        assert 'freeCharacter' not in mark_attendance(dict(event),'무료 10회 뽑기')
        assert mark_attendance(dict(event),'시즌 패스')['seasonPass']
    # Exercise the real scheduled entry point with a synthetic post and local cards.
    Path('data').mkdir(exist_ok=True)
    ef.write(ef.FEED,dict(game=g,schema=1,events=[]))
    ef.write(ef.STATE,dict(post={'at':sig['start']}))
    class Clock(dt.datetime):
        @classmethod
        def now(cls,tz=None):return t
    env=dict(GITHUB_EVENT_NAME='schedule',GITHUB_REF='refs/heads/main',GITHUB_RUN_ATTEMPT='1',GT_AUTO='true',GT_PAGE_ALLOWED='true',GT_CRON=p.TICK)
    env['GITHUB_STEP_SUMMARY']='summary.md'
    with patch.dict(os.environ,env),patch.object(dt,'datetime',Clock),patch.object(p,'reserve',lambda s:p.save(p.STATE,s)),patch.object(p.pickup_page,'capture',return_value=[free,paid]) as mock:
        for k,v in [('GT_AUTO','false'),('GT_PAGE_ALLOWED','false'),('GITHUB_RUN_ATTEMPT','2'),('GITHUB_EVENT_NAME','push')]:
            with patch.dict(os.environ,{k:v}):p.main()
        mock.assert_not_called()
        p.main();p.main()
        assert mock.call_count==1 and len(json.loads(ef.FEED.read_text())['events'])==1
    print('Endfield offline regression OK')

if __name__=='__main__':
    cwd=os.getcwd()
    with tempfile.TemporaryDirectory() as folder:
        try:os.chdir(folder);test()
        finally:os.chdir(cwd)
