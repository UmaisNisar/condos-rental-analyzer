#!/usr/bin/env python3
"""SQLite persistence for scrape runs (one row per scrape)."""

import json
import os
import sqlite3
import sys
import threading
from datetime import datetime


def _data_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


DB_PATH = os.path.join(_data_dir(), "condos.db")
_lock = threading.Lock()


def _conn():
    c = sqlite3.connect(DB_PATH)
    c.row_factory = sqlite3.Row
    return c


def init():
    with _lock, _conn() as c:
        c.execute(
            """CREATE TABLE IF NOT EXISTS runs (
                   id INTEGER PRIMARY KEY AUTOINCREMENT,
                   created_at TEXT NOT NULL,
                   label TEXT,
                   url TEXT,
                   count INTEGER,
                   listings_json TEXT NOT NULL
               )"""
        )


def save_run(label, url, listings):
    with _lock, _conn() as c:
        cur = c.execute(
            "INSERT INTO runs (created_at, label, url, count, listings_json) VALUES (?,?,?,?,?)",
            (datetime.now().strftime("%Y-%m-%d %H:%M"), label or "scrape", url or "",
             len(listings), json.dumps(listings)),
        )
        return cur.lastrowid


def list_runs(limit=40):
    with _lock, _conn() as c:
        rows = c.execute(
            "SELECT id, created_at, label, url, count FROM runs ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]


def get_run(run_id):
    with _lock, _conn() as c:
        row = c.execute(
            "SELECT id, created_at, label, url, count, listings_json FROM runs WHERE id=?",
            (run_id,),
        ).fetchone()
        if not row:
            return None
        d = dict(row)
        d["listings"] = json.loads(d.pop("listings_json"))
        return d


def previous_ids(url, before_run_id):
    """MLS numbers from the last run of the *same search*, so "new" means new to
    this search rather than new since whatever was scraped last."""
    if not url:
        return []
    with _lock, _conn() as c:
        row = c.execute(
            "SELECT listings_json FROM runs WHERE url = ? AND id < ? ORDER BY id DESC LIMIT 1",
            (url, before_run_id),
        ).fetchone()
        if not row:
            return []
        try:
            return [x.get("listing_id") for x in json.loads(row["listings_json"])]
        except (ValueError, AttributeError):
            return []
