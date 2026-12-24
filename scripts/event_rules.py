"""Classify an individual event, never an entire multi-event notice."""
import re

LABEL = re.compile(r'출석(?:체크|일수|이벤트|보상|선물|부)|누적출석|(?:로그인|접속)(?:시)?(?:보상|선물|이벤트)|(?:누적)?\d+일(?:간)?(?:로그인|접속)|check[- ]?in(?:event|reward)|dailylogin', re.I)
REWARD = re.compile(r'누적\d+일(?:간)?(?:로그인|접속|출석)|(?:로그인|접속|출석)누적\d+일|(?:매일|일일)(?:게임에?)?(?:로그인|접속|출석)(?:하면|시|하여|해|만으로).{0,24}(?:선물|보상|지급|수령|획득)|(?:로그인|접속)하면매일.{0,12}(?:선물|보상)|출석체크이벤트')

def mark_attendance(row, heading, body=''):
    if row.get('type') != 'event':
        return row
    label = re.sub(r'\s+', '', heading)
    if not re.search(r'드롭스|drops', label, re.I) and (
        LABEL.search(label) or REWARD.search(re.sub(r'\s+', '', body[:4000]))
    ):
        row['attendance'] = True
    return row
