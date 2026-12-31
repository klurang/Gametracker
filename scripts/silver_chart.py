"""Silver Palace Korean schedule. Only the three time-limited lanes are read."""
import datetime as dt
import io, os, re, subprocess
from collections import Counter
from event_rules import mark_attendance

def norm(s):
    return re.sub('[^가-힣a-z0-9]','',s.lower())

def allowed(row):
    return not (row.get('attendance') or row.get('seasonPass') or
                re.search('출석|로그인|스토리|중대사건|개인의뢰|상시|영구|퀘스트',norm(row['title'])))

def segments(im):
    import numpy as np
    a=np.asarray(im.resize((749,505)),dtype=int)
    def runs(m):
        return np.flatnonzero(np.diff(np.r_[False,m,False].astype(int))).reshape(-1,2).tolist()
    hdr=a[118:127,299:725]
    anchors=[299+x for x,y in runs(((hdr[:,:,2]-hdr[:,:,0]>42).mean(0)>.45)) if 30<=y-x<=46]
    if len(anchors)!=2 or not(430<=anchors[0]<=452 and 572<=anchors[1]<=593):
        return [],[]
    bars=[]
    for lane,(top,bottom) in enumerate([(250,278),(289,316),(327,340)]):
        r=a[top:bottom,299:726]
        white=((r.min(2)>152)&(r[:,:,2]-r[:,:,0]<45)).mean(0)>.72
        cuts=[(0,0)]+[(x,y) for x,y in runs(white) if (y-x>=2 and x>48) or lane==2]+[(427,427)]
        for (_,x),(y,_) in zip(cuts,cuts[1:]):
            if y-x<37:continue
            b=r[:,x:y]
            if (b[:,:,2]-b[:,:,0]>35).mean()>.45:
                bars.append((lane,x+299,y+299))
    return [299]+anchors,bars

def read(im,box,digits=False):
    from PIL import Image,ImageOps
    values=[]
    variants=[(1,120,60,0),(3,120,60,0),(0,120,60,0),(3,150,60,0),(3,140,60,0),(1,150,60,0),(1,180,60,0)]
    if digits:
        variants=[(3,160,84,1),(0,200,42,1),(1,140,60,0),(3,120,60,0),(0,120,60,0),(1,120,60,0),(3,180,60,0)]
    elif box[1]==436 and box[2]-box[0]>80:
        variants=[(1,100,72,0),(1,120,60,0),(0,120,60,0)]+variants[3:]
    for channel,threshold,height,pad in variants:
        crop=im.crop(tuple(round((n+(pad if i<2 else -pad))*im.width/1000) for i,n in enumerate(box)))
        band=crop.convert('L') if channel==3 else crop.getchannel(channel)
        band=band.resize((round(height*band.width/band.height),height),Image.Resampling.LANCZOS)
        pic=ImageOps.expand(band.point(lambda v:max(0,min(255,255-(v-threshold)*4))),12,255)
        data=io.BytesIO();pic.save(data,'PNG')
        args=['tesseract','stdin','stdout','-l','eng' if digits else 'kor','--psm','7']
        if digits:args+=['-c','tessedit_char_whitelist=0123456789/']
        p=subprocess.run(args,input=data.getvalue(),capture_output=True,timeout=5,check=True,
                         env={**os.environ,'OMP_THREAD_LIMIT':'1'})
        s=' '.join(p.stdout.decode().split()).strip('., ')
        if digits:
            s=s.replace('/','')
            if not re.fullmatch('[0-9]{4}',s):continue
        elif not re.fullmatch('[가-힣0-9 ·]{3,35}',s) or len(re.findall('[가-힣]',s))<3:continue
        if not digits and len(values)>=1 and box[1]==436 and box[2]-box[0]>80:
            a,b=norm(values[0]),norm(s)
            if len(a)==len(b)>=7 and sum(x!=y for x,y in zip(a,b))<=1:return values[0]
        values.append(s)
        if Counter(map(norm,values))[norm(s)]>=2:return max((v for v in values if norm(v)==norm(s)),key=len)
    return ''

def date_near(s,ref,delta):
    dates=[]
    for year in range(ref.year-1,ref.year+2):
        try:d=dt.date(year,int(s[:2]),int(s[2:]))
        except ValueError:continue
        if abs((d-ref).days)<=delta:dates.append(d)
    return dates[0] if len(dates)==1 else None

def extract(data,src,url,entry,reader=read):
    from PIL import Image
    im=Image.open(io.BytesIO(data))
    if abs(im.width/im.height-749/505)>.025:return None
    im=im.convert('RGB')
    anchors,bars=segments(im)
    if not bars:return None
    m=re.search(r'/(20\d{6})/',src)
    if not m:raise ValueError('missing publication date in chart URL')
    ref=dt.datetime.strptime(m[1],'%Y%m%d').date()
    dates=[]
    for x in anchors:
        left=round(x*1000/749)+14
        s=reader(im,(left,156,left+36,171),True)
        d=date_near(s,ref,35)
        if dates and d and not 7<=(d-dates[-1]).days<=35:d=None
        if not d:raise ValueError('unverified header date at '+str(x))
        dates.append(d);ref=d
    out=[];review=[]
    for lane,x,y in bars:
        idx=max(i for i,v in enumerate(anchors) if v<=x+3)
        start=dates[idx]
        left=round(x*1000/749)
        right=round(y*1000/749)
        if abs(x-anchors[idx])>3:
            if lane==2:
                # Find the magenta badge edge independently of the rounded bar.
                strip=im.resize((1000,675))
                edge=left+3
                for k in range(left,left+9):
                    r,g,b=strip.getpixel((k,428))
                    if r-g>32 and b-g>24:edge=k;break
                box=(edge+8,425,edge+30,435)
            else:
                top=[325,376][lane];box=(left+17,top,left+39,top+10)
            badge=reader(im,box,True)
            scale=(dates[-1]-dates[-2]).days/(anchors[-1]-anchors[-2])
            start=date_near(badge,start+dt.timedelta(days=round((x-anchors[idx])*scale)),5)
            if not start:
                for shift in (1,-1):
                    badge=reader(im,(box[0]+shift,box[1],box[2]+shift,box[3]),True)
                    start=date_near(badge,dates[idx]+dt.timedelta(days=round((x-anchors[idx])*scale)),5)
                    if start:break
            if not start:review.append((lane,x,'date'));continue
        if lane==2:box=(left+8,436,min(right-5,left+100),455 if right-left>110 else 454)
        elif x<=302:
            top=(339,389)[lane];box=(left+70,top,min(right,left+(144 if lane==0 else 166)),top+29)
        else:
            top=(333,386)[lane];box=(left+(71 if lane==0 else 66),top,right-1,top+19)
        if lane==0 and x>302:
            # Trim blank space after short captions, ignoring the right rim.
            band=im.resize((1000,675)).getchannel(1).crop((box[0],box[1]+2,box[2]-6,box[3]-1))
            ink=band.point(lambda v:255 if v>165 else 0).getbbox()
            if ink and ink[2]+8<band.width:box=(box[0],box[1],box[0]+ink[2]+8,box[3])
        name=reader(im,box)
        if not name:review.append((lane,x,'title'));continue
        row=mark_attendance(entry('event',name,start.isoformat(),'',url,chartPending=True,
                            chartSource=src,note='공식 버전 일정표 · 시작일 기준'),name)
        if allowed(row):out.append(row)
    print('Silver limited lanes:',len(bars),'read:',[(r['title'],r['start']) for r in out],flush=True)
    if review:print('::warning::Silver image OCR review required '+str(review)+' '+url,flush=True)
    return out,review

def match(events,row):
    matches=[]
    for e in events:
        if e.get('type')!='event' or norm(e['title'])!=norm(row['title']):continue
        if e['start'][:10]==row['start'][:10]:return e
        if bool(row.get('chartPending'))==bool(e.get('chartPending')):continue
        try:gap=abs((dt.date.fromisoformat(e['start'][:10])-dt.date.fromisoformat(row['start'][:10])).days)
        except ValueError:continue
        if gap<=3:matches.append(e)
    return matches[0] if len(matches)==1 else {}

heading=re.compile(r'^(?:[◆◇✦●※\d.\s-]*)(?:기간\s*한정\s*)?(?:이벤트\s*[:：]?\s*)?[「【\[]([^」】\]]{2,45})[」】\]]([^\n]{0,45})$')

def sections(text):
    section=None
    for line in text.splitlines():
        line=line.strip()
        m=heading.match(line)
        # These are subsections inside an event, not separate named events.
        generic=('이벤트기간','오픈기간','참여방법','참가방법','이벤트내용','이벤트보상','주의사항','이벤트규칙','이벤트안내','참가조건','참여조건','보상안내','보상','상세내용')
        tail=m[2].strip() if m else ''
        candidate=bool(m and norm(m[1]) not in generic and
                       (not tail or '이벤트' in tail or re.match(r'^[◆◇✦●※\d.\s-]*이벤트',line)))
        # A repeated title in the intro (e.g. "「이름」: 퀘스트 완료") is body text.
        if candidate and not (section and norm(section[0])==norm(m[1])):
            if section and ('이벤트' in section[1] or any('이벤트기간' in norm(t) for t in section[2:])):yield section
            section=None
            if '이벤트 기간' not in line and '공연' not in line:
                section=[m[1],line]
        elif section:section.append(line)
    if section and ('이벤트' in section[1] or any('이벤트기간' in norm(t) for t in section[2:])):yield section

def enrich(events,hints):
    for hint in hints:
        candidates=[e for e in events if e.get('type')=='event' and norm(e['title'])==norm(hint['name'])]
        if hint.get('day'):
            candidates=[e for e in candidates if -10<=(dt.date.fromisoformat(e['start'][:10])-dt.date.fromisoformat(hint['day'])).days<=80]
        if len(candidates)!=1:continue
        e=candidates[0]
        if e.get('image') and (e.get('imageKind')=='official-card' or hint['kind']!='official-card'):continue
        e.update(image=hint['image'],imageSource=hint['url'],imageKind=hint['kind'])
