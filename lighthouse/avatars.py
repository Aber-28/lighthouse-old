"""Agent pictures. When an agent gets a name from your themes, Lighthouse looks the character up on Wikipedia
and keeps its picture on this computer. Nothing is bundled with Lighthouse.

Real people (an F1 driver, a scientist) get a coloured badge with their initials instead of a photo, and so
does anyone not found online. You can always upload your own picture for an agent."""

import hashlib
import json
import os
import re
import urllib.parse
import urllib.request

UA = "Lighthouse (https://github.com/Aber-28/Lighthouse; self-hosted agent dashboard)"
API = "https://en.wikipedia.org/w/api.php"
EXTS = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp", "image/gif": "gif", "image/svg+xml": "svg"}
MAX_BYTES = 1_500_000


def folder(home):
    d = os.path.join(home, "avatars")
    os.makedirs(d, exist_ok=True)
    return d


def find_file(home, role_id):
    d = folder(home)
    for ext in ("jpg", "png", "webp", "gif", "svg"):
        p = os.path.join(d, f"role-{role_id}.{ext}")
        if os.path.exists(p):
            return p
    return None


def clear(home, role_id):
    p = find_file(home, role_id)
    while p:
        os.remove(p)
        p = find_file(home, role_id)


def save(home, role_id, data, ext):
    clear(home, role_id)
    p = os.path.join(folder(home), f"role-{role_id}.{ext}")
    with open(p, "wb") as f:
        f.write(data)
    return p


def _get(url, timeout=15):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        ctype = r.headers.get("Content-Type", "").split(";")[0].strip()
        return r.read(MAX_BYTES + 1), ctype


def _api(**params):
    params.update(format="json", formatversion="2")
    data, _ = _get(API + "?" + urllib.parse.urlencode(params))
    return json.loads(data)


def is_person(qid):
    """True if Wikidata says this is a human (instance of Q5)."""
    if not qid:
        return False
    data, _ = _get(f"https://www.wikidata.org/wiki/Special:EntityData/{qid}.json")
    claims = json.loads(data).get("entities", {}).get(qid, {}).get("claims", {})
    for c in claims.get("P31", []):
        if c.get("mainsnak", {}).get("datavalue", {}).get("value", {}).get("id") == "Q5":
            return True
    return False


def look_up(name, themes):
    """(image bytes, file extension, page title) for a fictional or mythological character, else None."""
    queries = [f"{name} {t}" for t in themes[:2] if t] + [name]
    for q in queries:
        res = _api(action="query", generator="search", gsrsearch=q, gsrlimit=1, prop="pageimages|pageprops",
                   pithumbsize=256, pilicense="any", ppprop="wikibase_item")
        pages = (res.get("query") or {}).get("pages") or []
        if not pages:
            continue
        page = pages[0]
        if is_person((page.get("pageprops") or {}).get("wikibase_item")):
            return None   # a real person: no photo, just their initials
        thumb = (page.get("thumbnail") or {}).get("source")
        if not thumb:
            continue
        data, ctype = _get(thumb)
        ext = EXTS.get(ctype)
        if ext and len(data) <= MAX_BYTES:
            return data, ext, page.get("title", "")
    return None


def initials_svg(name):
    """A coloured badge with the agent's initials (used when there's no picture)."""
    words = [w for w in re.split(r"[\s\-_.]+", name) if w and w[0].isalnum()]
    letters = ((words[0][0] + (words[1][0] if len(words) > 1 else words[0][1:2])) if words else "?").upper()
    hue = int(hashlib.sha1(name.encode()).hexdigest()[:4], 16) % 360
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><rect width="64" height="64" rx="32" '
            f'fill="hsl({hue},45%,42%)"/><text x="32" y="41" font-family="system-ui,sans-serif" font-size="24" '
            f'font-weight="700" fill="#fff" text-anchor="middle">{letters}</text></svg>').encode()


def from_link(url):
    """Downloads a picture from a link you give. Returns (bytes, extension) or raises ValueError."""
    if not re.match(r"^https?://", url or "", re.I) or len(url) > 2000:
        raise ValueError("Use a link that starts with http:// or https://")
    try:
        data, ctype = _get(url, timeout=20)
    except Exception as e:
        raise ValueError(f"Couldn't download that link ({e}).")
    ext = EXTS.get(ctype)
    if ext is None or ext == "svg":   # SVG can carry scripts, so only plain pictures
        raise ValueError("That link isn't a PNG, JPG, WebP or GIF picture.")
    if len(data) > MAX_BYTES:
        raise ValueError("That picture is too big (1.5 MB at most).")
    return data, ext
