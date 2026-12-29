#!/usr/bin/env python3
"""
Condos.ca Rental Analyzer — web UI.

Paste a condos.ca search URL; this fetches every page of results, parses the
listings out of the page's own server-rendered state, scores each one against
the market implied by the rest of the set, and lets you filter and shortlist.

Run:
    python app.py
Then open http://127.0.0.1:5002
"""

import json
import os
import sys
import webbrowser
from queue import Queue, Empty
from threading import Timer, Thread
from urllib.parse import urlparse

import requests
from flask import Flask, render_template, request, jsonify, Response, stream_with_context

import listings
import scraper
import db

# Listing photos come from the MLS media CDNs, which don't reliably allow
# cross-origin hotlinking. Proxy them server-side from an allow-listed set.
ALLOWED_IMG_HOSTS = ("repliers.io", "property.ca", "condos.ca", "cloudfront.net")


def _resource(rel):
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, rel)


app = Flask(__name__, template_folder=_resource("templates"))
db.init()


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/scrape", methods=["POST"])
def scrape():
    """Scrape a condos.ca search URL, streaming progress as newline-delimited
    JSON so the browser can show what's happening during a multi-page fetch."""
    data = request.get_json(force=True, silent=True) or {}
    url = (data.get("url") or "").strip()
    label = (data.get("label") or "").strip()

    def run():
        # The scraper is blocking and chatty; run it on a worker and relay its
        # log lines through a queue so the response can stream as they arrive.
        q = Queue()
        result = {}

        def work():
            try:
                raw, meta = scraper.scrape(url, log=q.put)
                result["rows"] = listings.parse_all(raw)
                result["meta"] = meta
            except scraper.ScrapeError as e:
                result["error"] = str(e)
            except Exception as e:                      # noqa: BLE001 - surfaced to the UI
                result["error"] = "Unexpected failure: %s" % e
            finally:
                q.put(None)

        t = Thread(target=work, daemon=True)
        t.start()

        while True:
            try:
                msg = q.get(timeout=1.0)
            except Empty:
                yield json.dumps({"ping": 1}) + "\n"     # keep the socket alive
                continue
            if msg is None:
                break
            yield json.dumps({"progress": msg}) + "\n"

        t.join(timeout=5)

        if "error" in result:
            yield json.dumps({"error": result["error"]}) + "\n"
            return

        rows, meta = result["rows"], result["meta"]
        run_id, new_ids = None, []
        try:
            run_id = db.save_run(label or "scrape", meta["url"], rows)
            prev = db.previous_ids(meta["url"], run_id)
            if prev:
                known = set(prev)
                new_ids = [r["listing_id"] for r in rows if r["listing_id"] not in known]
        except Exception:                                # noqa: BLE001 - history is best-effort
            pass

        yield json.dumps({"done": True, "count": len(rows), "listings": rows,
                          "meta": meta, "run_id": run_id, "new_ids": new_ids}) + "\n"

    return Response(stream_with_context(run()), mimetype="application/x-ndjson",
                    headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.route("/demo")
def demo():
    from dataclasses import asdict
    mock = [asdict(r) for r in listings.generate_mock()]
    return jsonify({"count": len(mock), "listings": mock})


@app.route("/img")
def img():
    """Proxy a listing thumbnail from an allow-listed media host."""
    u = request.args.get("u", "")
    host = (urlparse(u).hostname or "").lower()
    if not (u.startswith("https://") and any(host == h or host.endswith("." + h)
                                             for h in ALLOWED_IMG_HOSTS)):
        return "blocked", 400
    try:
        r = requests.get(u, timeout=10, headers={"user-agent": scraper.UA,
                                                 "referer": "https://condos.ca/"})
    except requests.RequestException:
        return "error", 502
    if r.status_code != 200 or not r.content:
        return "not found", 404
    return Response(r.content, content_type=r.headers.get("Content-Type", "image/jpeg"),
                    headers={"Cache-Control": "private, max-age=3600"})


@app.route("/runs")
def runs():
    return jsonify(db.list_runs())


@app.route("/runs/<int:run_id>")
def run_detail(run_id):
    run = db.get_run(run_id)
    if run is None:
        return "Unknown run", 404
    return jsonify(run)


def _open_browser():
    webbrowser.open("http://127.0.0.1:5002/")


if __name__ == "__main__":
    if not os.environ.get("WERKZEUG_RUN_MAIN"):
        Timer(1.2, _open_browser).start()
    app.run(host="127.0.0.1", port=5002, debug=False, threaded=True)
