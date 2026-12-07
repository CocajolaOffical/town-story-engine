"""Sources: are the links alive, and is every quote really in its source?

Saved page text: <project>/research/<source id>.txt. When a page can't be fetched (offline, blocked, or a site that
refuses scripts), the check uses that saved copy instead. Claude saves it while researching (the text of the page
as read, with its address on the first line), so a quote is always checked against real source text.
"""
import html
import os
import re
import unicodedata

from common import load_config

TIMEOUT = 20


def page_text(raw):
    raw = re.sub(r"(?is)<(script|style|noscript)\b.*?</\1>", " ", raw)
    raw = re.sub(r"(?s)<[^>]+>", " ", raw)
    return html.unescape(raw)


def norm(text):
    """For matching quotes: lower case, plain quotes and dashes, no accents differences, single spaces."""
    t = unicodedata.normalize("NFKC", text).lower()
    t = t.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    t = re.sub(r"[‐-―]", "-", t)
    t = re.sub(r"[*_#>|]", " ", t)                       # markdown marks in saved copies
    return re.sub(r"\s+", " ", t).strip()


def fetch(url, cfg=None):
    """-> (status, text or None). status: 'ok', 'http 404', 'unreachable: ...'."""
    import requests
    cfg = cfg or load_config()
    try:
        r = requests.get(url, timeout=TIMEOUT, headers={"User-Agent": cfg["images"]["user_agent"]})
    except Exception as e:  # noqa: BLE001
        return "unreachable: %s" % type(e).__name__, None
    if r.status_code >= 400:
        return "http %d" % r.status_code, None
    ctype = r.headers.get("content-type", "")
    return "ok", (page_text(r.text) if "html" in ctype or "text" in ctype else None)


def saved(proj, sid):
    p = os.path.join(proj, "research", sid + ".txt")
    if not os.path.exists(p):
        return None
    with open(p, encoding="utf8") as f:
        return f.read()


def check(s, proj, online=True, cfg=None):
    """-> (errors, warnings, report {source id: status})."""
    cfg = cfg or load_config()
    E, W, report = [], [], {}
    texts = {}
    for sid, so in s.get("sources", {}).items():
        status, text = fetch(so["url"], cfg) if online else ("not checked (offline)", None)
        local = saved(proj, sid)
        report[sid] = status + (" (saved copy used)" if text is None and local else "")
        texts[sid] = text or local
        if status != "ok":
            msg = "source %s (%s): %s" % (sid, so["url"], status)
            if status.startswith("http 4") and status != "http 403":
                E.append(msg + ": find a working page")
            elif not local:
                (E if cfg["checks"]["strict_links"] else W).append(msg + "; no saved copy in research/%s.txt" % sid)
    for cid, c in s.get("claims", {}).items():
        q = c.get("quote")
        if not q:
            continue
        found = [sid for sid in c.get("sources", []) if texts.get(sid) and norm(q) in norm(texts[sid])]
        if not found:
            have = [sid for sid in c.get("sources", []) if texts.get(sid)]
            if have:
                E.append("claim %s: the quote is not in its source(s) %s: quote exactly, or don't quote"
                         % (cid, ", ".join(have)))
            else:
                E.append("claim %s: no source text to check the quote against (save research/<id>.txt)" % cid)
    return E, W, report
