# Condos.ca Rental Analyzer

Paste a condos.ca rental search and see which listings are cheap or expensive compared with the rest of that search. A local web app for personal use.

![Python](https://img.shields.io/badge/Python-3-3776AB?logo=python&logoColor=white)
![Flask](https://img.shields.io/badge/Flask-000000?logo=flask&logoColor=white)
![SQLite](https://img.shields.io/badge/SQLite-003B57?logo=sqlite&logoColor=white)
![JavaScript](https://img.shields.io/badge/JavaScript-no%20framework-F7DF1E?logo=javascript&logoColor=black)

Not affiliated with or endorsed by Condos.ca.

## What it does

- Fetches every results page of a search (up to 40) and removes duplicates by MLS number
- Estimates a market rent for each unit and shows the gap; click it to see the arithmetic
- Flags outliers such as $1 placeholder rents and leaves them out of the estimate
- Filters by beds, baths, size, rent, parking and locker
- Keeps named shortlists, with a printable report, copy as text, and CSV export
- Saves each scrape and marks listings that are new since the last scrape of the same search
- Includes demo data, so you can try the interface without fetching anything

## How it works

Flask serves one HTML page. Python fetches and parses; the scoring runs in the browser in plain JavaScript.

| File | Role |
|---|---|
| [app.py](app.py) | routes, progress streaming, image proxy |
| [scraper.py](scraper.py) | fetching, pagination, extracting the page data |
| [listings.py](listings.py) | turns a condos.ca record into a `Rental`; demo data |
| [db.py](db.py) | SQLite history (`condos.db`), one row per scrape |
| [templates/index.html](templates/index.html) | the interface and the scoring |

### Reading listings without a browser

condos.ca puts its results in a `window.__INITIAL_STATE__` block in the HTML. That block is a JavaScript literal, not JSON: it contains bare `undefined` and `function(){}` values, so `json.loads` fails on it. The listings array inside it is clean JSON. [scraper.py](scraper.py) finds that array by matching brackets, ignoring any inside strings, and parses only that part.

The site refuses Python's `requests` because of its TLS handshake, whatever headers are sent. The scraper uses `curl_cffi`, which has a browser-like handshake, and falls back to the system `curl`. It waits 2 to 4 seconds between pages and backs off for 20, 45, 90 and then 150 seconds when throttled. If a later page still fails, it keeps the results it already has.

### Scoring

1. **Effective rent** is the asking rent minus the assumed value of extras: parking $175, locker $45, furnished $150.
2. **Outliers** are found with a median absolute deviation test within each property type (or across all listings when a type has fewer than 5), plus limits on rent and $/sqft.
3. **Expected rent** comes from a least-squares fit on beds, baths and square feet, with a small ridge term for stability. A den counts as half a bedroom. A neighbourhood gets its own fit when it has 10 or more listings; otherwise the whole search is used, then medians.
4. **Deal** is the difference. $150 or more below expected is good, and $150 or more above is pricey.

The regression is written out in JavaScript (normal equations and Gaussian elimination), with no library.

### Live progress

The scraper runs in a worker thread and puts its messages on a queue. `/scrape` streams them as newline-delimited JSON, so the page shows which page is being fetched and any wait.

## Run it locally

```
pip install flask requests curl_cffi
python app.py
```

It opens <http://127.0.0.1:5002>. On Windows you can double-click `Start Condos Analyzer.bat`, which installs anything missing first. No API keys or environment variables are needed.

To use it, build a rental search on condos.ca, copy the address, paste it in and press **Scrape**. `Rebuild exe.bat` packages the app as a single Windows executable with PyInstaller.

## Limits

- The estimate only knows about the listings in your search. It does not know a unit's condition, floor or view, and the values for extras are fixed assumptions.
- Square footage marked `~` is the midpoint of a range, so its $/sqft is approximate.
- It depends on the site's current page structure and will break if that changes.
- There are no automated tests.

## Responsible use

This is a personal tool for small, occasional searches. Check the site's terms before using it, keep the delays in place, and do not republish listing data.
