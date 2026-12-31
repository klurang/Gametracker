"""Shared, character-level official pickup art cache; no guessed character matches."""
import hashlib
import json
import re
import unicodedata
from pathlib import Path
from io import BytesIO
from urllib.parse import urlsplit, unquote
from urllib.request import Request, build_opener, HTTPRedirectHandler
from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
INDEX = DATA / "pickup-banner-index.json"
CONFIG = DATA / "pickup-banner-sources.json"
LIMIT = 25 * 1024 * 1024
Image.MAX_IMAGE_PIXELS = 40_000_000

def normalize(name):
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", str(name)).strip()).lower()

def character_key(game, name):
    if not re.fullmatch(r"[a-z0-9_-]+", game) or not normalize(name) or "|" in normalize(name):
        raise ValueError("Invalid character identity")
    return game + "|" + normalize(name)

def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))

def save_json(path, value):
    value = json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if path.exists() and path.read_text(encoding="utf-8") == value:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(value, encoding="utf-8")
    tmp.replace(path)

def load_index(path=INDEX):
    if not path.exists():
        return {"schema": 1, "entries": {}, "aliases": {}, "manualEntries": {}}
    d = read_json(path)
    if d.get("schema") != 1 or not isinstance(d.get("entries"), dict) or not isinstance(d.get("aliases"), dict):
        raise ValueError("Invalid shared banner index; refusing to overwrite")
    if not isinstance(d.setdefault("manualEntries", {}), dict):
        raise ValueError("Invalid manual banner index")
    for alias, target in d["aliases"].items():
        if not isinstance(target, str) or "|" not in alias or "|" not in target or alias.split("|")[0] != target.split("|")[0] or target in d["aliases"] or alias in d["entries"] or alias in d["manualEntries"]:
            raise ValueError("Ambiguous or cross-game alias")
    return d

# Keep persisted keys and upload IDs stable. Only relax presentation separators
# on lookup. Preserve +, #, digits, costume labels and other meaningful text.
def art_name(name):
    return re.sub(r"[\s\u200b\ufeff·・•._‐‑–—「」『』‘’“”'-]", "", normalize(name))

def art_rows(rows, title):
    exact = [e for e in rows if normalize(e["title"]) == normalize(title)]
    if exact:
        return exact
    token = art_name(title)
    hits = [e for e in rows if token and art_name(e["title"]) == token]
    return hits if len({normalize(e["title"]) for e in hits}) == 1 else []

def canonical(index, game, name):
    key = character_key(game, name)
    aliases = index["aliases"]
    if key in aliases:
        return aliases[key]
    manual = index.get("manualEntries", {})
    if key in index["entries"] or key in manual:
        return key
    token = art_name(name)
    if not token:
        return key
    prefix = game + "|"
    candidates = {aliases.get(k, k) for group in (index["entries"], manual, aliases)
                  for k in group if k.startswith(prefix) and art_name(k[len(prefix):]) == token}
    return next(iter(candidates)) if len(candidates) == 1 else key

def asset_path(url, root=ROOT):
    if not re.fullmatch(r"\./data/pickup-banners/[a-z0-9_-]+/[\w-]+\.webp", url or ""):
        raise ValueError("Invalid asset path")
    return root / url[2:]

def stored(index, game, name, root=ROOT):
    entry = index["entries"].get(canonical(index, game, name))
    if entry and entry.get("kind") in ("official-x", "official-site", "official-manual"):
        try:
            p = asset_path(entry.get("url"), root)
            if p.is_file() and p.stat().st_size > 0:
                return entry
        except ValueError:
            pass
    return None

def safe_url(url, hosts):
    p = urlsplit(url)
    return p.scheme == "https" and p.hostname in hosts and not p.username and not p.password and p.port in (None, 443)

class RestrictedRedirect(HTTPRedirectHandler):
    def __init__(self, hosts):
        self.hosts = hosts
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not safe_url(newurl, self.hosts):
            raise ValueError("Unapproved image redirect")
        return super().redirect_request(req, fp, code, msg, headers, newurl)

def download(url, hosts):
    if not safe_url(url, hosts):
        raise ValueError("Unapproved image host")
    with build_opener(RestrictedRedirect(hosts)).open(Request(url, headers={"User-Agent": "Gametracker/1.0"}), timeout=25) as response:
        data = response.read(LIMIT + 1)
    if len(data) > LIMIT:
        raise ValueError("Image too large")
    return data

def register(index, game, name, kind, source, data, root=ROOT):
    """First confirmed official art wins. Call only after a source adapter identifies the character."""
    if kind not in ("official-x", "official-site") or not isinstance(source, str) or not source.startswith("https://"):
        raise ValueError("Official source required")
    if stored(index, game, name, root):
        return False
    key = canonical(index, game, name)
    if len(data) > LIMIT:
        raise ValueError("Image too large")
    with Image.open(BytesIO(data)) as original:
        if original.format not in ("PNG", "JPEG", "WEBP") or getattr(original, "is_animated", False):
            raise ValueError("Unsupported image")
        im = ImageOps.exif_transpose(original)
        w, h = im.size
        if w < 500 or h < 240 or not 1.25 <= w / h <= 3.5:
            raise ValueError("Not a suitable landscape banner")
        im = im.convert("RGBA" if "A" in im.getbands() or "transparency" in im.info else "RGB")
        buf = BytesIO()
        im.save(buf, "WEBP", quality=85, method=6)
        raw = buf.getvalue()
    return write_entry(index, game, name, kind, source, raw, w, h, root)

def identity(key):
    return key.split("|", 1)[0] + "-" + hashlib.sha256(key.encode()).hexdigest()[:16]

def write_entry(index, game, name, kind, source, raw, w, h, root=ROOT):
    key = canonical(index, game, name)
    digest = hashlib.sha256(raw).hexdigest()
    manual = index.setdefault("manualEntries", {})
    target = manual if kind == "manual" else index["entries"]
    if target.get(key, {}).get("sha256") == digest and asset_path(target[key]["url"], root).is_file():
        return False
    url = None
    for v in list(index["entries"].values()) + list(manual.values()):
        if v.get("sha256") == digest and asset_path(v.get("url"), root).is_file():
            url = v["url"]
            break
    ident = identity(key)
    slug = re.sub(r"[^\w-]+", "-", key.split("|",1)[1]).strip("-")[:32] or "character"
    if not url:
        url = f"./data/pickup-banners/{game}/{game}-{slug}-{hashlib.sha256(key.encode()).hexdigest()[:16]}-{digest[:12]}.webp"
        path = asset_path(url, root)
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            path.write_bytes(raw)
    target[key] = {"id": ident, "name": name, "kind": kind, "source": source, "url": url, "width": w, "height": h, "sha256": digest}
    return True

def event_key(game, event_id, kind="event"):
    if not re.fullmatch(r"[a-z0-9_-]+", game) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,160}", event_id):
        raise ValueError("Invalid event identity")
    if kind not in ("event", "pickup-temporary") or kind == "pickup-temporary" and game not in ("ww", "endfield"):
        raise ValueError("Invalid round type")
    return f"{game}:{'event' if kind == 'event' else 'pickup'}:{event_id}"


def write_event(index, game, event_id, raw, w, h, root, kind="event"):
    key = event_key(game, event_id, kind)
    uid = hashlib.sha256(key.encode()).hexdigest()[:16]
    digest = hashlib.sha256(raw).hexdigest()
    prefix = "event" if kind == "event" else "pickup-temp"
    url = f"./data/pickup-banners/{game}/{prefix}-{uid}.webp"
    path = asset_path(url, root)
    entries = index.setdefault("eventEntries", {})
    if entries.get(key, {}).get("sha256") == digest and path.is_file() and path.read_bytes() == raw:
        return "already_registered"
    # One stable file per occurrence. The client uses the digest to refresh its cache.
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(raw)
    tmp.replace(path)
    entries[key] = {"kind": kind, "url": url, "width": w, "height": h, "sha256": digest}
    return kind


def parse_upload_name(filename, index):
    # The full normalized name is encoded in the basename; both hashes are verified.
    match = re.fullmatch(r"([a-z0-9_-]+)~([^~]+)~([a-f0-9]{16})~(official|temporary|event|pickup-temporary)~([a-f0-9]{12})\.(?:webp|json)", filename)
    if not match:
        raise ValueError("Filename must come from the admin download")
    game, token, uid, mode, digest = match.groups()
    name = unquote(token, errors="strict")
    if mode in ("event", "pickup-temporary"):
        key = event_key(game, name, mode)
        if uid != hashlib.sha256(key.encode()).hexdigest()[:16]:
            raise ValueError("Event ID mismatch")
        return game, name, mode, digest
    key = character_key(game, name)
    if key != canonical(index, game, name) or uid != identity(key).rsplit("-",1)[-1]:
        raise ValueError("Character ID mismatch; download again from the administrator page")
    return game, name, mode, digest

def valid_upload_size(w, h, event):
    return (0 < w <= 1920 and 0 < h <= 1080 and
            (event or (w >= 500 and h >= 240 and 1.25 <= w/h <= 3.5)))


def convert_admin_url_image(data, event=False):
    if len(data) > LIMIT:
        raise ValueError("Image too large")
    with Image.open(BytesIO(data)) as original:
        if original.format not in ("PNG","JPEG","WEBP") or getattr(original,"is_animated",False):
            raise ValueError("Unsupported image")
        if original.width * original.height > 40_000_000:
            raise ValueError("Image too large")
        im = ImageOps.exif_transpose(original)
        w,h = im.size
        scale = min(1, 1920/w, 1080/h)
        w,h = max(1,round(w*scale)),max(1,round(h*scale))
        if not valid_upload_size(w,h,event):
            raise ValueError("Not a suitable landscape banner")
        im = im.convert("RGBA" if "A" in im.getbands() or "transparency" in im.info else "RGB")
        if im.size != (w,h):
            im = im.resize((w,h),Image.Resampling.LANCZOS)
        buf = BytesIO()
        im.save(buf,"WEBP",quality=85,method=6)
        return buf.getvalue(),w,h

def allowed_upload_hosts(game, root=ROOT):
    # X image CDN for every game, plus per-game known official website/CDN hosts.
    config_path=root/"data"/CONFIG.name
    config=read_json(config_path) if config_path.exists() else {}
    cfg=config.get("games",{}).get(game,{})
    return {"pbs.twimg.com", *cfg.get("site_hosts",[]), *cfg.get("image_hosts",[]), *({"nng-phinf.pstatic.net", "game.naver.com"} if game=="nikke" else set())}

def import_upload(index, path, root=ROOT):
    game, name, mode, digest = parse_upload_name(path.name, index)
    event = mode == "event"
    round_pickup = mode == "pickup-temporary"
    if path.stat().st_size > (8192 if path.suffix==".json" else LIMIT):
        raise ValueError("Upload too large")
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest()[:12] != digest:
        raise ValueError("Upload checksum mismatch")
    kind = "official-manual" if mode == "official" else "manual"
    source = "admin-upload"
    if path.suffix == ".json":
        request=json.loads(raw.decode("utf-8"))
        if not isinstance(request,dict) or request.get("schema")!=1 or request.get("game")!=game or request.get("name")!=name or request.get("kind")!=mode:
            raise ValueError("URL request identity mismatch")
        url=request.get("url")
        hosts=allowed_upload_hosts(game,root)
        if not isinstance(url,str) or len(url)>3000 or not safe_url(url,hosts):
            raise ValueError("URL host not registered; use direct image file upload")
        if not event and not round_pickup and stored(index,game,name,root):
            return "already_official"
        raw,w,h=convert_admin_url_image(download(url,hosts),event)
        # Keep query parameters out of public source metadata.
        source="admin-url:"+urlsplit(url).hostname
    else:
        with Image.open(BytesIO(raw)) as im:
            w,h=im.size
            if im.format!="WEBP" or getattr(im,"is_animated",False) or not valid_upload_size(w,h,event):
                raise ValueError("Invalid WebP dimensions or format")
            im.load()
        if not event and not round_pickup and stored(index,game,name,root):
            return "already_official"
    if event or round_pickup:
        return write_event(index,game,name,raw,w,h,root,mode)
    if write_entry(index,game,name,kind,source,raw,w,h,root):
        return kind
    return "already_registered"
