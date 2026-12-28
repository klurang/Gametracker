"""Phase one: import confirmed existing official art and reuse it for all pickup rounds.
X discovery is intentionally separate: this script does not scrape or require a paid API.
"""
import argparse
import datetime as dt
import json
import re
from urllib.parse import urlsplit
from pickup_banner_store import (
    DATA, ROOT, INDEX, CONFIG, load_index, read_json, save_json,
    stored, register, download, safe_url, art_rows, canonical,
)

def pickup_rows(feed, game):
    if feed.get("game") != game or feed.get("schema") != 1:
        raise ValueError("Invalid schedule feed")
    return [e for e in feed["events"] if e.get("game")==game and e.get("type")=="pickup" and isinstance(e.get("title"), str)]

def import_legacy_nte(index, rows, config):
    path = DATA / "nte-banner-index.json"
    if not path.exists():
        return 0
    entries = read_json(path)["entries"]
    added = 0
    for key, entry in entries.items():
        if entry.get("kind") != "official":
            continue
        title, sep, start = key.rpartition("|")
        rows_match = [e for e in art_rows(rows,title) if str(e.get("start",""))[:10] == start and (not entry.get("end") or str(e.get("end",""))[:10] == entry["end"])]
        source = entry.get("source")
        match = re.fullmatch(r"https://(?:x\.com|twitter\.com)/([A-Za-z0-9_]+)/status/\d+(?:\?.*)?", source or "") if isinstance(source,str) else None
        url = entry.get("url","")
        if len(rows_match) != 1 or not match or match[1].lower() != config["x_account"].lower() or not re.fullmatch(r"\./data/nte-banners/[a-f0-9]{24}\.(?:png|jpg|webp)", url):
            continue
        name = rows_match[0]["title"]
        if stored(index,"nte",name):
            continue
        try:
            added += register(index,"nte",name,"official-x",source,(ROOT/url[2:]).read_bytes())
        except (OSError, ValueError) as exc:
            print("NTE official import skipped:",name,type(exc).__name__)
    return added

def import_formal_cards(index, game, rows, config, offline=False):
    if offline or not config.get("formal_card_feed"):
        return 0
    added = 0
    today = dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).date().isoformat()
    for e in rows:
        if e.get("preview") is not False or e.get("imageKind") != "official-card" or e.get("source") != game+"-official":
            continue
        if e.get("end") and e["end"][:10] < today:
            continue
        name, source, url = e["title"], e.get("imageSource",""), e.get("image","")
        if not source or (source != e.get("url") and not (game=="zzz" and e.get("imageMatch")=="lounge-section-v1" and re.fullmatch(r"https://game.naver.com/lounge/ZZZ/board/detail/\d+",source))) or not safe_url(source,config["site_hosts"]) or not safe_url(url,config["image_hosts"]):
            continue
        key=canonical(index,game,name)
        prior=index["entries"].get(key)
        # The original ZZZ adapter matched the previous image. Re-register
        # only those legacy automatic site entries against validated new matches.
        if game=="zzz" and e.get("imageMatch") not in ("after-heading-v2","lounge-section-v1"):
            continue
        migration=game=="zzz" and prior and prior.get("kind")=="official-site" and not prior.get("zzzMatch")
        if stored(index,game,name) and not migration:
            continue
        try:
            if game=="zzz" and e.get("imageMatch")=="lounge-section-v1":
                from zzz_preview import download as lounge_download
                raw=lounge_download(url)
            else:raw=download(url,config["image_hosts"])
            if migration:index["entries"].pop(key,None)
            changed=register(index,game,name,"official-site",source,raw)
            if game=="zzz" and changed:index["entries"][key]["zzzMatch"]=e["imageMatch"]
            if migration and not changed:index["entries"][key]=prior
            added += changed
        except Exception as exc:
            if migration:index["entries"][key]=prior
            print("Official card unavailable; existing image retained:",game,name,type(exc).__name__)
    return added

def main(offline=False):
    index = load_index()
    config = read_json(CONFIG)
    if config.get("schema") != 1:
        raise ValueError("Invalid source configuration")
    added = 0
    for game,cfg in config["games"].items():
        feed = DATA / cfg["feed"]
        if not feed.exists():
            continue
        rows = pickup_rows(read_json(feed),game)
        if game=="nte":
            added += import_legacy_nte(index,rows,cfg)
        added += import_formal_cards(index,game,rows,cfg,offline)
        today = dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).date().isoformat()
        pending = sorted({e["title"] for e in rows if (not e.get("end") or e["end"][:10]>=today) and not stored(index,game,e["title"])})
        print(game,"pending official art:",json.dumps(pending,ensure_ascii=False))
    save_json(INDEX,index)
    print("OFFICIAL BANNERS ADDED:",added,"TOTAL:",len(index["entries"]))

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--offline",action="store_true")
    main(parser.parse_args().offline)
