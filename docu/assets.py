"""Pictures and archival footage from Wikimedia Commons and the Library of Congress, with their licences checked.

A scene asks for a picture in its visual ("photo", "document", "footage"):
    "asset": "commons:File:Destoyed Buildings in Stalingrad, 1942 (1).jpg"      one exact file
    "asset": "loc:https://www.loc.gov/item/2017878800/"                          one exact LOC item
    "asset": "local:my_photo.jpg"                                                your own file (in <project>/local/)
    "asset": {"search": "Stalingrad 1942 ruins", "source": "commons" | "loc" | "any", "pick": 0}

Only these licences are accepted (config images.licences_allowed): public domain, CC0, CC BY, CC BY-SA.
Refused: NC (non-commercial: a monetized channel is commercial), ND (no changes: we crop and grade), GFDL-only,
fair use, unknown. LOC items are accepted only when the LOC says "No known restrictions on publication".
A local file needs its licence written in <project>/local/licences.json ({"my_photo.jpg": {"licence": "own work",
"author": "..."}}).

Licence data is the source's own declaration (Commons file page / LOC rights statement), saved with the file. It is
recorded, not guessed; look at anything marked with a restriction (insignia, personality rights) before publishing.
Picks are saved in <project>/assets.json and reused, so a search gives the same picture next time.
"""
import hashlib
import html
import json
import os
import re
import time

from common import CACHE, Stop, load_config, read_json, write_json

COMMONS = "https://commons.wikimedia.org/w/api.php"
DL = os.path.join(CACHE, "assets")
NEEDS_ASSET = ("photo", "document", "footage")


def _get(url, params=None, cfg=None, stream=False, tries=6):
    import requests
    cfg = cfg or load_config()
    for i in range(tries):
        try:
            r = requests.get(url, params=params, timeout=60, stream=stream,
                             headers={"User-Agent": cfg["images"]["user_agent"]})
        except Exception as e:  # noqa: BLE001
            if i == tries - 1:
                raise Stop("could not reach %s (%s): check the internet connection" % (url.split("/")[2], e))
            time.sleep(2 * (i + 1))
            continue
        if r.status_code == 429 or r.status_code >= 500:
            ra = r.headers.get("retry-after", "")
            if ra.isdigit() and int(ra) > 90:
                raise Stop("%s asks to wait %d minutes before more downloads (too many requests): run the same "
                           "command again later" % (url.split("/")[2], (int(ra) + 59) // 60))
            time.sleep(int(ra) if ra.isdigit() else 5 * (i + 1))   # wait as long as the site asks
            continue
        return r
    raise Stop("%s keeps refusing (busy): try again in a few minutes" % url.split("/")[2])


def strip(h):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"(?s)<[^>]+>", " ", h or ""))).strip()


def licence_kind(code, short=""):
    """Commons licence code -> 'pd' | 'cc0' | 'cc-by' | 'cc-by-sa' | None (refused) and why."""
    c = (code or "").lower().strip()
    s = (short or "").lower()
    if not c and "public domain" in s:
        c = "pd"
    if "nc" in c.split("-") or "-nc" in c or "nd" in c.split("-") or "-nd" in c:
        return None, "non-commercial or no-derivatives licence (%s)" % (short or code)
    if c.startswith("cc0") or c == "cc-zero":
        return "cc0", ""
    if c.startswith("pd") or c == "public domain":
        return "pd", ""
    if c.startswith("cc-by-sa"):
        return "cc-by-sa", ""
    if c.startswith("cc-by"):
        return "cc-by", ""
    return None, "licence not on the allowed list (%s)" % (short or code or "unknown")


def _commons_record(page, cfg):
    ii = page["imageinfo"][0]
    m = {k: v.get("value", "") for k, v in ii.get("extmetadata", {}).items()}
    kind, why = licence_kind(m.get("License"), m.get("LicenseShortName"))
    thumb = bool(ii.get("thumburl") and ii.get("width", 0) > 1920)
    return {
        "source": "commons", "id": page["title"], "title": page["title"].replace("File:", ""),
        "page": ii.get("descriptionurl") or "https://commons.wikimedia.org/wiki/" + page["title"].replace(" ", "_"),
        # a standard-size thumbnail when the original is bigger: what Wikimedia asks tools to download
        "file_url": _thumb_host(ii["thumburl"]) if thumb else ii["url"],
        "width": ii.get("thumbwidth") if thumb else ii.get("width"),
        "height": ii.get("thumbheight") if thumb else ii.get("height"), "mime": ii.get("mime"),
        "licence": kind, "licence_name": m.get("LicenseShortName") or m.get("License") or "unknown",
        "licence_url": m.get("LicenseUrl", ""), "refused": why,
        "author": strip(m.get("Artist")) or "unknown", "credit": strip(m.get("Credit"))[:200],
        "description": strip(m.get("ImageDescription"))[:300], "date": strip(m.get("DateTimeOriginal"))[:40],
        "attribution_required": m.get("AttributionRequired", "true") != "false",
        "restrictions": m.get("Restrictions", ""),
    }


IIPROP = dict(prop="imageinfo", iiprop="url|size|mime|extmetadata", iiurlwidth=1920, format="json")


def _thumb_host(url):
    """Same thumbnail from upload.wikimedia.org (it serves /thumb/ paths too), without tracking parameters."""
    return url.split("?")[0].replace("://thumb.wikimedia.org/", "://upload.wikimedia.org/")


def commons_file(title, cfg=None):
    title = title if title.startswith("File:") else "File:" + title
    d = _get(COMMONS, dict(action="query", titles=title, **IIPROP), cfg).json()
    pages = list(d.get("query", {}).get("pages", {}).values())
    if not pages or "imageinfo" not in pages[0]:
        raise Stop("Commons has no file called %r" % title)
    return _commons_record(pages[0], cfg)


def commons_search(q, kind="photo", cfg=None, limit=30):
    ft = "filetype:video" if kind == "footage" else "filetype:bitmap"
    d = _get(COMMONS, dict(action="query", generator="search", gsrsearch="%s %s" % (q, ft), gsrnamespace=6,
                           gsrlimit=limit, **IIPROP), cfg).json()
    pages = sorted(d.get("query", {}).get("pages", {}).values(), key=lambda p: p.get("index", 0))
    return [_commons_record(p, cfg) for p in pages if "imageinfo" in p]


def loc_item(url, cfg=None):
    url = url if url.startswith("http") else "https://www.loc.gov/item/%s/" % url.strip("/")
    d = _get(url.replace("http://", "https://").split("?")[0], {"fo": "json"}, cfg).json()
    it = d.get("item", {})
    rights = it.get("rights_advisory") or it.get("rights_information") or ""
    rights = rights if isinstance(rights, str) else " ".join(rights)
    free = bool(re.search(r"no known restrictions|public domain", rights, re.I))
    files = [f for res in (d.get("resources") or []) for grp in (res.get("files") or []) for f in grp
             if f.get("mimetype") == "image/jpeg" and f.get("url")]
    best = max(files, key=lambda f: f.get("width") or 0) if files else None
    full = best["url"] if best else None
    return {
        "source": "loc", "id": url, "title": it.get("title", "")[:200], "page": url,
        "file_url": full, "width": best and best.get("width"), "height": best and best.get("height"), "mime": "image/jpeg",
        "licence": "pd" if free else None, "licence_name": rights[:160] or "not stated",
        "licence_url": "https://www.loc.gov/legal/understanding-copyright/", "author": ", ".join(c if isinstance(c, str) else str(c.get("title") or c.get("name") or "")
                            for c in (it.get("contributors") or it.get("contributor_names") or []))[:160] or "unknown",
        "credit": "Library of Congress, Prints & Photographs Division" + (" (%s)" % it["call_number"] if it.get("call_number") else ""),
        "description": " ".join(it.get("notes") or [])[:300] if isinstance(it.get("notes"), list) else "",
        "date": str(it.get("created_published_date") or it.get("date") or "")[:40],
        "attribution_required": False, "restrictions": "" if free else "rights not cleared",
        "refused": "" if free else "LOC rights: %s" % (rights[:120] or "not stated"),
    }


def loc_search(q, cfg=None, limit=25):
    d = _get("https://www.loc.gov/photos/", {"q": q, "fo": "json", "c": limit}, cfg).json()
    out = []
    for r in d.get("results", []):
        if r.get("access_restricted"):
            continue
        out.append(r.get("id") or r.get("url"))
    return out


def allowed(rec, cfg):
    if rec.get("refused"):
        return False
    return rec.get("licence") in cfg["images"]["licences_allowed"] and rec.get("file_url")


def resolve(spec, kind, proj, cfg):
    """One asset spec -> record (or Stop with a plain reason)."""
    if isinstance(spec, str) and spec.startswith("commons:"):
        rec = commons_file(spec[8:], cfg)
    elif isinstance(spec, str) and spec.startswith("loc:"):
        rec = loc_item(spec[4:], cfg)
    elif isinstance(spec, str) and spec.startswith("local:"):
        name = spec[6:]
        path = os.path.join(proj, "local", name)
        lic = (read_json(os.path.join(proj, "local", "licences.json"), {}) or {}).get(name)
        if not os.path.exists(path):
            raise Stop("local file missing: %s" % path)
        if not lic or not lic.get("licence"):
            raise Stop("local file %s has no licence in local/licences.json (own work? bought? say which)" % name)
        return {"source": "local", "id": name, "title": name, "page": "", "path": path, "licence": "local",
                "licence_name": lic["licence"], "author": lic.get("author", ""), "attribution_required": bool(lic.get("author")),
                "restrictions": "", "refused": ""}
    elif isinstance(spec, dict) and spec.get("search"):
        src = spec.get("source", "any")
        cands = []
        if src in ("commons", "any"):
            cands += commons_search(spec["search"], kind, cfg)
        if src in ("loc", "any") and kind != "footage" and (src == "loc" or not [c for c in cands if allowed(c, cfg)]):
            for url in loc_search(spec["search"], cfg)[:8]:
                cands.append(loc_item(url, cfg))
        ok = [c for c in cands if allowed(c, cfg) and not re.search(r"collage|montage|logo|flag of|coat of arms",
                                                                          c["title"], re.I)]
        big = [c for c in ok if (c.get("width") or 9999) >= cfg["images"]["min_width"] * (0.5 if kind == "document" else 1)]
        pool = big or ok
        if not pool:
            refused = [c for c in cands if not allowed(c, cfg)][:3]
            why = "; ".join("%s: %s" % (c["title"][:40], c.get("refused") or "no file") for c in refused)
            raise Stop("no usable picture for %r (%d found, none with an allowed licence%s). Try other words, an exact "
                       "file, or a map/chart instead." % (spec["search"], len(cands), (": " + why) if why else ""))
        rec = pool[min(spec.get("pick", 0), len(pool) - 1)]
        rec["search"] = spec["search"]
    else:
        raise Stop("asset %r: use commons:File:..., loc:..., local:... or {\"search\": ...}" % (spec,))
    if not allowed(rec, cfg):
        raise Stop("%s can't be used: %s" % (rec["title"][:60], rec.get("refused") or "no file"))
    return rec


def download(rec, cfg):
    if rec.get("source") == "local":
        return rec["path"]
    os.makedirs(DL, exist_ok=True)
    url = rec["file_url"]
    ext = os.path.splitext(url.split("?")[0])[1].lower() or ".jpg"
    ext = ".jpg" if ext in (".jpeg", "") else ext
    path = os.path.join(DL, hashlib.sha1(url.encode()).hexdigest()[:16] + ext)
    if not os.path.exists(path):
        r = _get(url, cfg=cfg, stream=True)
        if r.status_code != 200:
            raise Stop("download failed (%d): %s" % (r.status_code, url))
        tmp = path + ".part"
        with open(tmp, "wb") as f:
            for chunk in r.iter_content(1 << 16):
                f.write(chunk)
        os.replace(tmp, path)
    if not rec.get("width") and ext in (".jpg", ".png"):
        from PIL import Image
        with Image.open(path) as im:
            rec["width"], rec["height"] = im.size
    return path


def specs(s):
    """[(scene id, kind, spec)] for every scene that needs a picture or footage."""
    out = []
    for sc in s["scenes"]:
        v = sc.get("visual") or {}
        if v.get("type") in NEEDS_ASSET or v.get("asset"):
            if not v.get("asset"):
                raise Stop("%s: a %s scene needs an \"asset\" (see docu/assets.py)" % (sc["id"], v.get("type")))
            out.append((sc["id"], v.get("type"), v["asset"]))
        if v.get("background"):                      # e.g. a quote or title over a photo
            out.append((sc["id"] + ":bg", "photo", v["background"]))
    return out


def fetch(s, proj, cfg=None, refresh=False):
    """Find, check and download every asset. -> (assets {key: record}, warnings)."""
    cfg = cfg or load_config()
    path = os.path.join(proj, "assets.json")
    saved = read_json(path, {}) or {}
    out, W = {}, []
    for key, kind, spec in specs(s):
        sig = json.dumps(spec, sort_keys=True)
        rec = saved.get(key)
        if not rec or rec.get("spec") != sig or refresh:
            rec = resolve(spec, kind, proj, cfg)
            rec["spec"] = sig
            print("  %s: %s (%s)" % (key, rec["title"][:70], rec["licence_name"]))
        rec["path"] = download(rec, cfg)
        if rec.get("width") and rec["width"] < cfg["images"]["min_width"] and kind != "document":
            W.append("%s: %s is only %d px wide (soft on a 1080p video)" % (key, rec["title"][:50], rec["width"]))
        if rec.get("restrictions"):
            W.append("%s: %s has a restriction note: %s (look before publishing)" % (key, rec["title"][:50],
                                                                                     rec["restrictions"]))
        out[key] = rec
        write_json(dict(saved, **out), path)
    write_json(out, path)
    return out, W


def credit_lines(assets):
    """Lines for the YouTube description."""
    seen, lines = set(), []
    for rec in assets.values():
        if rec["id"] in seen:
            continue
        seen.add(rec["id"])
        if rec["source"] == "local":
            lines.append("%s: %s%s" % (rec["title"], rec["licence_name"], (", " + rec["author"]) if rec.get("author") else ""))
            continue
        who = rec.get("author") or "unknown"
        lic = {"pd": "Public domain", "cc0": "CC0"}.get(rec["licence"], rec["licence_name"])
        where = "Wikimedia Commons" if rec["source"] == "commons" else "Library of Congress"
        lines.append("%s by %s, %s, via %s: %s" % (rec["title"][:90], who[:80], lic, where, rec["page"]))
    return lines
