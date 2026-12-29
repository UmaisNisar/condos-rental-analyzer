#!/usr/bin/env python3
"""
condos.ca fetcher.

The site server-renders its whole result set into a `window.__INITIAL_STATE__`
blob, so there is no browser or JS engine needed here — fetch the search URL,
carve the listings array out of that blob, and parse it as JSON.

Two wrinkles that shape the code below:

* The blob is a JavaScript object *literal*, not JSON — it contains bare
  `undefined` and `function(){}` values, so `json.loads` on the whole thing
  fails. The listings array inside it *is* clean JSON, so we bracket-match just
  that slice and parse it alone.
* The site sits behind Cloudflare, which fingerprints the TLS handshake rather
  than just reading headers. Plain `requests` gets a flat 403 no matter what
  headers you set; curl's handshake passes. So the fetch layer uses `curl_cffi`
  (which impersonates Chrome) and falls back to the system `curl` binary that
  ships with Windows. Cloudflare also throttles bursts, hence the pause between
  pages and the backoff ladder.
"""

import json
import os
import random
import re
import subprocess
import time
from urllib.parse import urlparse, urlencode, parse_qsl, urlunparse

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")

HEADERS = {
    "user-agent": UA,
    "accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "accept-language": "en-CA,en-US;q=0.9,en;q=0.8",
    "upgrade-insecure-requests": "1",
    "sec-fetch-dest": "document",
    "sec-fetch-mode": "navigate",
    "sec-fetch-site": "none",
    "sec-fetch-user": "?1",
}

# Their state key is misspelled in the site's own code; keep the correct
# spelling as a fallback in case they ever fix it.
LIST_KEYS = ("searchAlogliaList", "searchAlgoliaList", "listingsListDisplay")

MAX_PAGES = 40
PAGE_PAUSE = (2.0, 4.0)          # seconds between pages, randomised
BACKOFF = (20, 45, 90, 150)      # 403 cool-off ladder


class ScrapeError(Exception):
    """Anything that stops us returning listings, phrased for the user."""


# ---------------------------------------------------------------------------
# Fetch layer — must clear Cloudflare's TLS fingerprinting
# ---------------------------------------------------------------------------
class _CurlCffi:
    """curl_cffi impersonating Chrome. Keeps a session so any clearance cookie
    Cloudflare hands out is reused across pages."""

    name = "curl_cffi"

    def __init__(self):
        from curl_cffi import requests as cr      # noqa: PLC0415 - probed at runtime
        self._session = cr.Session(impersonate="chrome")

    def get(self, url):
        r = self._session.get(url, headers=HEADERS, timeout=30)
        return r.status_code, r.text


class _SystemCurl:
    """The curl binary that ships with Windows 10/11 (and every Unix). Slower —
    a fresh process and handshake per page — but needs nothing installed."""

    name = "system curl"

    def __init__(self):
        self._exe = _find_curl()
        if not self._exe:
            raise RuntimeError("curl not found")
        self._jar = None

    def get(self, url):
        args = [self._exe, "-sS", "--compressed", "-w", "\n%{http_code}", "-A", UA]
        for k, v in HEADERS.items():
            if k != "user-agent":
                args += ["-H", "%s: %s" % (k, v)]
        args.append(url)
        try:
            out = subprocess.run(args, capture_output=True, text=True, timeout=45,
                                 encoding="utf-8", errors="replace")
        except subprocess.SubprocessError as e:
            raise ScrapeError("curl failed: %s" % e)
        if out.returncode != 0:
            raise ScrapeError("curl failed: %s" % (out.stderr or "").strip()[:200])
        body, _, code = out.stdout.rpartition("\n")
        return int(code.strip() or 0), body


def _find_curl():
    from shutil import which
    return which("curl") or (r"C:\Windows\System32\curl.exe"
                             if os.path.exists(r"C:\Windows\System32\curl.exe") else None)


def make_fetcher():
    """First transport that both imports and exists. Order matters: curl_cffi is
    faster and keeps cookies; system curl is the no-install fallback."""
    errors = []
    for cls in (_CurlCffi, _SystemCurl):
        try:
            return cls()
        except Exception as e:                    # noqa: BLE001 - probing on purpose
            errors.append("%s: %s" % (cls.name, e))
    raise ScrapeError(
        "No usable HTTP client. condos.ca blocks Python's default one, so this "
        "needs either the curl_cffi package (pip install curl_cffi) or the curl "
        "command. Tried — " + "; ".join(errors)
    )


def is_condos_url(url):
    try:
        host = (urlparse(url).hostname or "").lower()
    except ValueError:
        return False
    return host == "condos.ca" or host.endswith(".condos.ca")


def normalize_url(url):
    """Accept what someone actually pastes: bare host, http, stray whitespace."""
    url = (url or "").strip().strip('"').strip("'")
    if not url:
        raise ScrapeError("No URL given.")
    if not re.match(r"^https?://", url, re.I):
        url = "https://" + url.lstrip("/")
    url = re.sub(r"^http://", "https://", url, flags=re.I)
    if not is_condos_url(url):
        raise ScrapeError("That doesn't look like a condos.ca link. Paste a search URL "
                          "from condos.ca — e.g. https://condos.ca/toronto?mode=Rent&…")
    return url


def with_page(url, page):
    parts = urlparse(url)
    q = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k != "page"]
    if page > 1:
        q.append(("page", str(page)))
    # safe="," keeps the comma-separated id lists readable and matching the site
    return urlunparse(parts._replace(query=urlencode(q, safe=",")))


def _balanced(text, start, open_c, close_c):
    """Return text[start:end] where end closes the bracket opened at `start`,
    ignoring brackets that appear inside JSON strings."""
    depth = 0
    in_str = False
    esc = False
    for i in range(start, len(text)):
        c = text[i]
        if in_str:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
            continue
        if c == '"':
            in_str = True
        elif c == open_c:
            depth += 1
        elif c == close_c:
            depth -= 1
            if depth == 0:
                return text[start:i + 1]
    return None


def _carve(html, key, open_c="[", close_c="]"):
    """Pull the JSON value of `"key":` out of the surrounding JS literal."""
    at = html.find('"%s":' % key)
    if at < 0:
        return None
    start = html.find(open_c, at)
    if start < 0:
        return None
    raw = _balanced(html, start, open_c, close_c)
    if raw is None:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return None


def parse_page(html):
    """HTML of one search page -> (listings, pagination dict)."""
    if "__INITIAL_STATE__" not in html:
        raise ScrapeError(
            "The page came back without its listing data — condos.ca served a bot "
            "check instead. Wait a minute and try again."
        )
    listings = None
    for key in LIST_KEYS:
        listings = _carve(html, key)
        if listings:
            break
    pagination = _carve(html, "searchAlgoliaPagination", "{", "}") or {}
    return (listings or []), pagination


def fetch(url, fetcher, log=None):
    """GET one page, retrying through Cloudflare's cool-off. Returns HTML."""
    last = None
    for wait in [0] + list(BACKOFF):
        if wait:
            if log:
                log("Rate-limited by condos.ca — waiting %ds before retrying…" % wait)
            time.sleep(wait)
        try:
            status, body = fetcher.get(url)
        except ScrapeError:
            raise
        except Exception as e:                    # noqa: BLE001 - network flakiness
            last = "Couldn't reach condos.ca (%s)." % e.__class__.__name__
            continue
        if status == 200:
            return body
        last = "condos.ca returned HTTP %d." % status
        if status not in (403, 429, 503):
            break
    raise ScrapeError(
        (last or "Request failed.") + " condos.ca throttles rapid requests; "
        "give it a couple of minutes and try again."
    )


def scrape(url, max_pages=MAX_PAGES, log=None):
    """Scrape every page of a condos.ca search URL.

    Returns (raw_listings, meta). Deduplicated by MLS number — a promoted
    listing is repeated on every page.
    """
    url = normalize_url(url)
    say = log or (lambda _m: None)
    fetcher = make_fetcher()

    say("Fetching page 1…")
    listings, pagination = parse_page(fetch(with_page(url, 1), fetcher, log))
    if not listings:
        raise ScrapeError(
            "No listings on that page. The search may have no results, or the URL "
            "may point at a building/agent page rather than a search."
        )

    total = pagination.get("total")
    last_page = min(int(pagination.get("lastPage") or 1), max_pages)

    out, seen = [], set()

    def take(batch):
        for x in batch:
            key = x.get("mls_number") or x.get("id")
            if key and key not in seen:
                seen.add(key)
                out.append(x)

    take(listings)
    say("Page 1 of %d — %d listings." % (last_page, len(out)))

    for page in range(2, last_page + 1):
        time.sleep(random.uniform(*PAGE_PAUSE))
        say("Fetching page %d of %d…" % (page, last_page))
        try:
            batch, _ = parse_page(fetch(with_page(url, page), fetcher, log))
        except ScrapeError as e:
            # Partial results beat none — keep what we have and say why.
            say("Stopped at page %d: %s" % (page, e))
            break
        if not batch:
            break
        take(batch)
        say("Page %d of %d — %d listings so far." % (page, last_page, len(out)))

    return out, {"url": url, "pages": last_page, "reported_total": total,
                 "unique": len(out)}


if __name__ == "__main__":
    import sys
    rows, meta = scrape(sys.argv[1], log=lambda m: print(m, file=sys.stderr))
    print(json.dumps({"meta": meta, "listings": rows}, indent=2)[:4000])
