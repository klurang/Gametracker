"""Shared event/pickup times. Adapters own notice discovery and period boundaries."""
import datetime as dt
import re
import sys
import unicodedata

# Minutes east of UTC. Silver KR: official Cinderella end 11:59 server = verified pickup.gg 12:59 KST.
SERVER_MINUTES = {'nte': 480, 'silver': 480, 'azur': None}
DEFAULT_MINUTES = {'azur': 540}  # Nexon KR notices without an explicit label
KST = dt.timezone(dt.timedelta(hours=9))
ZONE = re.compile(
    r'(?:(?:서버\s*(?:시간|시각)|server\s*time|한국\s*(?:표준\s*)?시간?|KST|JST)\s*[/,·(]?\s*)?'
    r'(?:UTC|GMT)\s*(?:[+-]\s*\d{1,4}(?::\d\d)?)?'
    r'|서버\s*(?:시간|시각)|server\s*time|한국\s*(?:표준\s*)?시(?:간|각)?|KST|JST|[A-Z]{2,5}\b',
    re.I | re.ASCII)
CLOCK = re.compile(r'(?:(오전|오후|am|pm)\s*)?(\d{1,2})\s*(?::\s*(\d{1,2})(?::(\d{2}))?|시(?:\s*(\d{1,2})\s*분)?)',re.I)

def normal(text):
    return unicodedata.normalize('NFKC', text).replace('−','-')

def clock(text):
    m = CLOCK.match(normal(text).strip())
    if not m:
        return None
    ampm, hour, minute, second, korean = m.groups()
    h, n = int(hour), int(minute or korean or 0)
    if ampm:
        if not 1 <= h <= 12:
            raise ValueError('invalid AM/PM time')
        h = h % 12 + (12 if ampm.lower() in ('오후','pm') else 0)
    dt.time(h,n,int(second or 0))
    return f'{h:02}:{n:02}'

def label(tail):
    tail = normal(tail).strip()
    match = CLOCK.match(tail)
    if match:
        tail = tail[match.end():]
    tail = re.sub(r'^\s*(?:부터|까지)?\s*[(\[]?\s*','',tail)
    m = ZONE.match(tail)
    return m[0].strip() if m else ''

def offset(game, zone):
    z = re.sub(r'\s+','',zone.upper())
    if not z:
        return DEFAULT_MINUTES.get(game)
    m = re.search(r'(?:GMT|UTC)(?:([+-])(\d{1,2})(?::?(\d\d))?)?$',z)
    if m:
        h,n = int(m[2] or 0),int(m[3] or 0)
        if n >= 60 or h*60+n > 840:
            return None
        return (-1 if m[1]=='-' else 1)*(h*60+n)
    if z in ('KST','JST','한국시각','한국시간','한국표준시','한국표준시간'):
        return 540
    if z in ('서버시간','서버시각','SERVERTIME'):
        return SERVER_MINUTES.get(game)
    return None

def korean_range(game, start, end, left='', right='', *, fixed_start=False, context=''):
    """Use a trailing zone for both clocks. A known launch/maintenance is KST."""
    notes = []
    def convert(value, zone):
        if not value or len(value)==10:
            return value
        source = dt.datetime.fromisoformat(value)
        minutes = offset(game,zone)
        if minutes is None:
            notes.append(value.replace('T',' ')+' ('+(zone or '시간대 미표기')+')')
            return value[:10]
        local = source.replace(tzinfo=dt.timezone(dt.timedelta(minutes=minutes)))
        return local.astimezone(KST).replace(tzinfo=None).isoformat(timespec='minutes')
    a = convert(start, 'KST' if fixed_start else left or right)
    b = convert(end, right or left)
    if b and (b[:10]<a[:10] or (len(a)==len(b)==16 and b<a)):
        raise ValueError('end before start')
    note = ''
    if notes:
        note = '시간대 확인 필요 · 원문 '+ ' ~ '.join(notes)
        if '--test' not in sys.argv:print('TIME REVIEW',game,context,note)
    return a,b,note

def review(game, context, value):
    if '--test' not in sys.argv:print('PERIOD REVIEW', game, context, ' '.join(value.split())[:160])

def self_test():
    for game in SERVER_MINUTES:
        for zone in (' (UTC+8)','（ＧＭＴ ＋０８：００）','[UTC+0800]','(서버 시간 UTC+8)'):
            assert korean_range(game,'2026-12-31T23:00','2027-01-01T04:59','',label(zone))==('2027-01-01T00:00','2027-01-01T05:59','')
        assert korean_range(game,'2026-12-31T12:00','2027-01-01T04:59','KST','UTC+8')[:2]==('2026-12-31T12:00','2027-01-01T05:59')
        assert offset(game,label('오전 4시 59분 (한국 표준시)'))==540
    assert clock('오후 12시 35분')=='12:35' and clock('오전 12:00')=='00:00'
    assert offset('nte',label(' (서버시간)'))==480
    assert offset('silver',label('(서버 시간)')) == 480
    assert offset('azur','GMT-03:30')==-210
    assert offset('azur','UTC+15') is None
    assert offset('unknown','서버시간') is None

if __name__=='__main__':
    self_test()
