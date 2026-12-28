"""Classify an individual event, never an entire multi-event notice."""
import re

LABEL = re.compile(r'출석(?:체크|일수|이벤트|보상|선물|부)|누적출석|(?:로그인|접속)(?:시)?(?:보상|선물|이벤트)|(?:누적)?\d+일(?:간)?(?:로그인|접속)|check[- ]?in(?:event|reward)|dailylogin', re.I)
REWARD = re.compile(r'누적\d+일(?:간)?(?:로그인|접속|출석)|(?:로그인|접속|출석)누적\d+일|(?:매일|일일)(?:게임에?)?(?:로그인|접속|출석)(?:하면|시|하여|해|만으로).{0,24}(?:선물|보상|지급|수령|획득)|(?:로그인|접속)하면매일.{0,12}(?:선물|보상)|출석체크이벤트')

def mark_attendance(row, heading, body=''):
    if row.get('type') != 'event':
        return row
    label = re.sub(r'\s+', '', heading)
    fragment=re.sub(r'\s+','',heading+' '+(body or '')[:1800])
    if re.search(r'(?:캐릭터|오퍼레이터|공명자|에이전트|동료|영웅)(?:를|을)?(?:무료배포|무료지급|무료증정|무료획득)|(?:무료배포|무료증정|무료지급)(?:캐릭터|오퍼레이터|공명자|에이전트)|(?:배포|증정)이벤트.{0,120}(?:성|등급)(?:오퍼레이터|공명자|캐릭터|에이전트)[\[「]|(?:캐릭터|오퍼레이터|공명자|에이전트)[\[「『][^」』\]]{1,32}[\]」』](?:을|를)?(?:무료로?)(?:획득|지급|수령)',fragment):
        row['freeCharacter']=True
    if re.search(r'시즌패스|배틀패스|프로토콜통행증|탐정의지령|프로밀리아패스|선약방송국',label):
        row['seasonPass']=True
    if not re.search(r'드롭스|drops', label, re.I) and (
        LABEL.search(label) or REWARD.search(re.sub(r'\s+', '', body[:4000]))
    ):
        row['attendance'] = True
    # Return campaigns and real-money recharge rewards are excluded from the
    # calendar as well as the checklist. Only inspect the individual notice.
    start = re.sub(r'\s+', '', (body or '')[:1400])
    if re.search(r'복귀(?:유저|이용자|방랑자|로프꾼|초대|이벤트|지원|혜택|보상|자전용)', label) or re.search(r'복귀(?:또는신규)?(?:로프꾼|유저|이용자|방랑자)(?:를|을)?초대|복귀(?:로프꾼|유저|이용자)(?:전용|혜택|보상)',start):
        row['returnEvent']=True
    if re.search(r'누적충전|첫충전|충전(?:금액|이벤트|보상)',label) or re.search(r'누적(?:충전|결제)|(?:모노크롬|캐시\[?패키지|유료재화).{0,100}구매하면.{0,60}(?:획득|보상)|충전(?:금액|누적액).{0,40}(?:달성|보상)',start):
        row['topUpEvent']=True
    return classify_task(row, heading, body)

# Only affects checklist eligibility. Keep official calendar events intact.
TASK_EXCLUDE = re.compile(
    r'드롭스|drops|웹이벤트|웹페이지에서참여|이벤트페이지에서.{0,18}(?:참여|로그인|응모)|'
    r'(?:sns|커뮤니티|공식카페|디스코드|리트윗|공유|댓글|인증샷)이벤트|'
    r'복귀(?:유저|이용자|방랑자|초대|이벤트|지원|혜택|보상|자전용)|사전(?:예약|뽑기)보상|'
    r'(?:시즌|배틀|프리미엄|유료)패스|패스(?:구매|해제)|누적(?:충전|결제)|첫충전|'
    r'충전(?:금액|이벤트|보상)|(?:패키지|유료상품|유료재화|코스튬|스킨)(?:구매|판매|할인)|'
    r'결제(?:금액|이벤트|보상)|(?:상품별|경품별)획득확률|(?:상품|경품)의가중치|'
    r'첫(?:회|1회)는?무료.{0,110}(?:소모|필요).{0,80}(?:늘어|증가)|'
    r'상시(?:콘텐츠|이벤트)|영구오픈', re.I)
TASK_NAMES = {'nte': ('시즌패스','스페셜아트토이','시즌선물'),
              'silver': ('탐정의지령','별을줍는밤'),
              'azur': ('프로밀리아패스','변화의고리'), 'ww': ('선약방송국',)}
# Per-game, per-notice override. True includes and False excludes.
TASK_OVERRIDES = {}

def classify_task(row, heading, body):
    label = re.sub(r'\s+', '', row.get('title','')+' '+heading)
    text = re.sub(r'\s+', '', body or '')
    override = TASK_OVERRIDES.get((row.get('game'), row.get('id')))
    if override is not None:
        row['taskEligible'] = override
    elif (row.get('attendance') or row.get('returnEvent') or row.get('topUpEvent')
          or any(n in label for n in TASK_NAMES.get(row.get('game'), ()))
          or TASK_EXCLUDE.search(label) or TASK_EXCLUDE.search(text)
          or re.search(r'(?:웹|공식홈페이지|외부사이트)(?:이벤트)?페이지.{0,30}(?:참여|보상수령|로그인)',text)):
        row['taskEligible'] = False
    return row
