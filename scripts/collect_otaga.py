"""Experimental parser; live requests intentionally disabled pending reuse permission.
Run --test for offline fixture. No scraping scheduled by default.
"""
import sys,re
from html.parser import HTMLParser
from urllib.parse import urljoin,urlparse
BASE='https://otakugame.vercel.app/'
class Detail(HTMLParser):
 def __init__(self): super().__init__();self.image=None;self.links=[]
 def handle_starttag(self,tag,attrs):
  a=dict(attrs)
  if tag=='a' and a.get('href','').startswith('/game/'):
   u=urljoin(BASE,a['href']);
   if u not in self.links:self.links.append(u)
  if tag=='img' and '대표 이미지' in a.get('alt',''):
   u=urljoin(BASE,a.get('src',''))
   if urlparse(u).scheme=='https' and urlparse(u).hostname:self.image=u
if __name__=='__main__':
 if '--test' not in sys.argv:sys.exit('Live collection disabled: confirm permission and actual HTML structure first.')
 p=Detail();p.feed('<a href="/game/test">게임</a><img alt="게임 대표 이미지" src="https://i.ytimg.com/vi/test/hqdefault.jpg">');assert p.links==[BASE+'game/test'] and p.image.endswith('hqdefault.jpg');print('OTAGA offline parser fixture OK')
