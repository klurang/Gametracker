"""Shared, character-level official pickup art cache; no guessed character matches."""
import hashlib
import json
import re
import unicodedata
from pathlib import Path
from io import BytesIO
from urllib.parse import urlsplit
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
    if not re.fullmatch(r"[a-z0-9_-]+", game) or not normalize(name) or "|" in name:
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
        return {"schema": 1, "entries": {}, "aliases": {}}
    d = read_json(path)
    if d.get("schema") != 1 or not isinstance(d.get("entries"), dict) or not isinstance(d.get("aliases"), dict):
        raise ValueError("Invalid shared banner index; refusing to overwrite")
    for alias, target in d["aliases"].items():
        if not isinstance(target, str) or "|" not in alias or "|" not in target or alias.split("|")[0] != target.split("|")[0] or target in d["aliases"] or alias in d["entries"]:
            raise ValueError("Ambiguous or cross-game alias")
    return d

def canonical(index, game, name):
    key = character_key(game, name)
    return index["aliases"].get(key, key)

def asset_path(url, root=ROOT):
    if not re.fullmatch(r"\./data/pickup-banners/[a-z0-9_-]+/[a-z0-9_-]+\.webp", url or ""):
        raise ValueError("Invalid asset path")
    return root / url[2:]

def stored(index, game, name, root=ROOT):
    entry = index["entries"].get(canonical(index, game, name))
    if entry and entry.get("kind") in ("official-x", "official-site"):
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
    digest = hashlib.sha256(raw).hexdigest()
    # Reuse identical bytes across character records rather than storing another copy.
    url = next((v["url"] for v in index["entries"].values() if v.get("sha256")==digest and asset_path(v.get("url"), root).is_file()), None)
    ident = game + "-" + hashlib.sha256(key.encode()).hexdigest()[:16]
    if not url:
        url = f"./data/pickup-banners/{game}/{ident}-{digest[:12]}.webp"
        path = asset_path(url, root)
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            path.write_bytes(raw)
    index["entries"][key] = {"id": ident, "name": name, "kind": kind, "source": source, "url": url, "width": w, "height": h, "sha256": digest}
    return True
