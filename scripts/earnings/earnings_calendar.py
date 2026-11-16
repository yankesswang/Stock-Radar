#!/usr/bin/env python3
"""Earnings calendar + publication detector for the /earnings-note automation.

Table earnings_calendar (same DB as the registry) keeps the next expected
report date per watched ticker. Detection of an ACTUAL publication never
trusts the calendar; it re-checks EDGAR for an 8-K with Item 2.02, because
calendar dates move but filings do not lie.

CLI:
  earnings_calendar.py update                    refresh expected dates via yfinance
  earnings_calendar.py show                      table dump
  earnings_calendar.py watch TICKER              add a minimal company row to watch it
  earnings_calendar.py sync-portfolio            watch every operating company held
        in portfolio.csv. The watchlist is otherwise hand-curated, and a company
        missing from it is invisible to pending() — no note ever gets written.
  earnings_calendar.py pending [--wait-days 2] [--window 6]
        print "TICKER FILING_DATE" for every watched company whose earnings
        8-K was filed between wait-days and window days ago and which has no
        note recorded yet. wait-days=2 in Taipei time means roughly the day
        after the US earnings call, so transcripts are out.
"""
import argparse
import calendar
import html
import datetime as dt
import json
import pathlib
import re
import sys
import urllib.request
from zoneinfo import ZoneInfo

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import registry

UA = {"User-Agent": "Arthur Wang research gbt.ai.lab.intern1@gmail.com"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS earnings_filings (
  ticker TEXT NOT NULL,
  accession TEXT NOT NULL,
  filing_date TEXT NOT NULL,
  period_end TEXT,
  event_type TEXT NOT NULL,
  note_path TEXT,
  status TEXT NOT NULL,
  PRIMARY KEY (ticker, accession)
);
CREATE TABLE IF NOT EXISTS earnings_calendar (
  ticker TEXT PRIMARY KEY,
  next_report_date TEXT,
  source TEXT,
  updated_at TEXT
);
"""


def connect():
    con = registry.connect()
    con.executescript(SCHEMA)
    return con


def watched_tickers():
    with connect() as con:
        return [r["ticker"] for r in con.execute("SELECT ticker FROM companies ORDER BY ticker")]


def next_report_date(yf, ticker, today):
    """Next scheduled report date (US Eastern), or None.

    Uses get_earnings_dates(), whose index is the tz-aware timestamp of the call.
    Ticker.calendar is only a fallback: its date is UTC-rounded, so after-close
    reporters come back a day late, and it keeps showing the last report's date
    for weeks after the fact.
    """
    try:
        df = yf.Ticker(ticker).get_earnings_dates(limit=12)
        if df is not None and not df.empty:
            future = [idx for idx in df.index if idx.date().isoformat() >= today]
            if future:
                return min(future).date().isoformat()
    except Exception as e:
        print(f"{ticker}: get_earnings_dates error {e}", file=sys.stderr)
    # Yahoo's calendarEvents epochs, converted in US/Eastern. yfinance 0.2.x
    # parses them with fromtimestamp() in the host timezone, which on a Taipei
    # box (UTC+8) pushes every after-close report to the next calendar day.
    try:
        raw = yf.Ticker(ticker)._quote._fetch(modules=["calendarEvents"])
        epochs = raw["quoteSummary"]["result"][0]["calendarEvents"]["earnings"]["earningsDate"]
        et = ZoneInfo("America/New_York")
        future = sorted(d for d in (dt.datetime.fromtimestamp(int(e), et).date().isoformat()
                                    for e in epochs) if d >= today)
        if future:
            return future[0]
    except Exception as e:
        print(f"{ticker}: calendarEvents error {e}", file=sys.stderr)
    try:
        dates = (yf.Ticker(ticker).calendar or {}).get("Earnings Date") or []
        future = [d for d in dates if str(d) >= today]
        return str(min(future)) if future else None
    except Exception as e:
        print(f"{ticker}: yfinance error {e}", file=sys.stderr)
        return None


def update():
    try:
        import yfinance as yf
    except ImportError:
        sys.exit("yfinance not installed")
    today = dt.date.today().isoformat()
    for t in watched_tickers():
        nxt = next_report_date(yf, t, today)
        with connect() as con:
            con.execute(
                "INSERT INTO earnings_calendar (ticker, next_report_date, source, updated_at) "
                "VALUES (?,?,?,?) ON CONFLICT(ticker) DO UPDATE SET "
                "next_report_date=excluded.next_report_date, source=excluded.source, "
                "updated_at=excluded.updated_at",
                (t, nxt, "yfinance", today),
            )
        print(f"{t}: next report {nxt}")


def latest_earnings_8k(cik, details=False):
    """Most recent earnings filing date, or None.

    US filers: 8-K carrying Item 2.02 (Results of Operations). The item code
    alone is not enough — companies furnish plenty of non-quarterly things
    under 2.02: Tesla's quarterly production & deliveries release, Workday's
    restructuring charge plus guidance reiteration. Both of those triggered a
    full (wasted) note run in Oct 2026, so 8-Ks go through the same text check
    as 6-Ks.
    Foreign private issuers (ARM, TSM, ASX…): 6-K, which has no item codes at
    all, so the text check is the only signal — a bare 6-K can be any
    announcement.
    """
    url = f"https://data.sec.gov/submissions/CIK{cik:010d}.json"
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=30) as r:
        sub = json.load(r)
    rec = sub["filings"]["recent"]
    items = rec.get("items", [""] * len(rec["form"]))
    checked = 0
    for i in range(len(rec["form"])):
        form = rec["form"][i]
        if form == "8-K" and "2.02" not in (items[i] or ""):
            continue
        if form not in ("8-K", "6-K"):
            continue
        # Verification costs up to 4 SEC requests per candidate, so give up
        # rather than walk years of 6-Ks for a company that never qualifies.
        if checked >= _MAX_CANDIDATES:
            return None
        checked += 1
        info = _filing_details(cik, rec["accessionNumber"][i])
        if info:
            info.update(accession=rec["accessionNumber"][i], filing_date=rec["filingDate"][i])
            return info if details else info['filing_date']
    return None


_MAX_CANDIDATES = 6


# Terms that only a real earnings release carries, because it reproduces the
# financial statements. Deliberately excludes bare quarter names ("third
# quarter"): those show up in forward-looking-statement boilerplate, which is
# how Workday's restructuring 8-K scored 4/4 on the old word list.
_STATEMENT_WORDS = re.compile(
    r"(unaudited|net revenues?|total revenues?|net sales|"
    r"operating income|operating loss|earnings per|per diluted share|"
    r"diluted|gross margin|gross profit|net income|cost of revenue|"
    r"balance sheets?|statements? of operations|cash flows?|"
    r"stockholders.{0,3} equity|deferred revenue)", re.I)

# Measured over the 48 companies in the registry with a verified report date:
# every real release scored >= 8, the two false positives scored 2 and 0.
_STATEMENT_MIN = 5


def _filing_details(cik, accession):
    """Does this filing actually report quarterly results?

    Filenames are useless here: TSM uses a2q26e_withguidance..., ASX uses
    dp250875_6k... So read the exhibit text and require several distinct
    financial-statement terms.
    """
    acc = accession.replace("-", "")
    base = f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc}"
    # A transport error is not evidence that a company did not report.
    with urllib.request.urlopen(urllib.request.Request(base + "/", headers=UA), timeout=30) as r:
        idx = r.read().decode("utf-8", "replace")
    names = [n for n in re.findall(r'href="/Archives/[^"]*/([^/"]+\.htm)"', idx)
             if not re.match(r"R\d+\.htm$", n)]
    texts = []
    fetch_error = None
    for n in names[:3]:
        try:
            with urllib.request.urlopen(
                    urllib.request.Request(f"{base}/{n}", headers=UA), timeout=30) as r:
                raw = r.read().decode("utf-8", "replace")
        except Exception as exc:
            fetch_error = exc
            continue
        text = html.unescape(re.sub(r"<[^>]+>", " ", raw))
        if len({w.lower() for w in _STATEMENT_WORDS.findall(text)}) >= _STATEMENT_MIN:
            texts.append(re.sub(r"\s+", " ", text))
    if not texts:
        if fetch_error:
            raise fetch_error
        return None
    text = " ".join(texts)
    return classify_release(text)


def classify_release(text):
    """Conservative supplementary-statement detection; unknowns remain runnable.

    A complete statement can be a re-filing of a quarter already covered. A
    review report plus an explicit period is evidence; word density alone isn't.
    """
    dates = []
    for match in re.finditer(
        r"(?:months?|quarter|year)\s+ended\s+"
        r"(January|February|March|April|May|June|July|August|September|October|November|December)"
        r"\s+(\d{1,2}),?\s+(20\d{2})", text, re.I
    ):
        try:
            month = list(calendar.month_name).index(match[1].title())
            dates.append(dt.date(int(match[3]), month, int(match[2])))
        except ValueError:
            continue
    # A latest period (not the comparative prior-year period) must be explicit.
    period_end = max(dates).isoformat() if dates else None
    review = bool(re.search(r"independent auditors?[’'s\s]*.{0,20}review report", text, re.I))
    release = bool(re.search(
        r"(?:reports|announces)\s+(?:(?:its|the)\s+)?(?:20\d{2}\s+)?"
        r"(?:(?:first|second|third|fourth)[ -]quarter|quarterly|financial|fiscal)"
        r".{0,80}results|earnings release", text, re.I))
    return {'period_end': period_end,
            'event_type': 'supplementary' if review and not release else 'results'}


def _is_earnings_release(cik, accession):
    return bool(_filing_details(cik, accession))


def covered_supplement(ticker, info):
    if info['event_type'] != 'supplementary' or not info['period_end']:
        return None
    end = dt.date.fromisoformat(info['period_end'])
    if end.month % 3 or end.day != calendar.monthrange(end.year, end.month)[1]:
        return None
    key = f"{end.year}Q{end.month // 3}"
    with connect() as con:
        rows = con.execute('SELECT * FROM earnings_events WHERE ticker=? AND note_path IS NOT NULL',
                           (ticker,)).fetchall()
    for row in rows:
        # Legacy events have no period_end. Only use calendar-quarter keys with
        # a plausible original release date; don't guess foreign fiscal years.
        from verify_completion import quarter
        if quarter(row['quarter']) != key or not row['report_date']:
            continue
        if not 0 < (dt.date.fromisoformat(row['report_date']) - end).days <= 90:
            continue
        from verify_completion import event_paths
        for path in event_paths(row['note_path']):
            try:
                text = path.read_text()
            except OSError:
                continue
            heading = re.search(r"^# .+$", text, re.M)
            if heading and not re.search(r"預告|preliminary", heading[0], re.I):
                return row['note_path']
    return None


def note_exists(ticker, filing_date=None, note_path=None):
    from verify_completion import event_paths, validate_note
    with connect() as con:
        rows = con.execute(
            "SELECT * FROM earnings_events WHERE ticker=? AND "
            + ("note_path=?" if note_path else "report_date=?"),
            (ticker.upper(), note_path or filing_date),
        ).fetchall()
    for row in rows:
        if not row['note_path']:
            continue
        for path in event_paths(row['note_path']):
            try:
                if path.is_file():
                    validate_note(path, dict(row))
                    return True
            except (OSError, ValueError):
                continue
    return False


def pending(wait_days, window, record=True):
    today = dt.datetime.now(ZoneInfo("Asia/Taipei")).date()
    out = []
    errors = 0
    for t in watched_tickers():
        company = registry.get_company(t)
        if not company or not company.get("cik"):
            continue
        try:
            info = latest_earnings_8k(int(company["cik"]), details=True)
            filed = info['filing_date'] if info else None
        except Exception as e:
            print(f"{t}: EDGAR error {e}", file=sys.stderr)
            errors += 1
            continue
        if not filed:
            continue
        age = (today - dt.date.fromisoformat(filed)).days
        if wait_days <= age <= window:
            covered = covered_supplement(t, info)
            with connect() as con:
                # Associate the SEC accession with the independently verified
                # note even when the release date differs from the filing date.
                previous = con.execute(
                    'SELECT note_path FROM earnings_filings WHERE ticker=? AND accession=? AND status=?',
                    (t, info['accession'], 'validated')).fetchone()
                if record:
                    con.execute(
                        'INSERT INTO earnings_filings VALUES (?,?,?,?,?,?,?) '
                        'ON CONFLICT(ticker,accession) DO UPDATE SET period_end=excluded.period_end, '
                        'event_type=excluded.event_type, '
                        "status=CASE WHEN earnings_filings.status='validated' THEN 'validated' ELSE excluded.status END",
                        (t, info['accession'], filed, info['period_end'], info['event_type'], covered,
                         'already_covered' if covered else 'pending'))
            if previous and not note_exists(t, note_path=previous['note_path']):
                previous = None
            if covered:
                print(f"{t} {filed}: supplementary filing already covered by {covered}", file=sys.stderr)
            elif not previous and not note_exists(t, filed):
                out.append((t, filed))
    for t, filed in out:
        print(f"{t} {filed}")
    return int(errors > 0)


def show():
    with connect() as con:
        for r in con.execute("SELECT * FROM earnings_calendar ORDER BY next_report_date"):
            print(f"{r['ticker']:6s} 下次財報 {r['next_report_date'] or '?'}  (更新 {r['updated_at']})")


def sec_ticker_map():
    """SEC's ticker -> CIK table. ETFs and most funds simply aren't in it."""
    req = urllib.request.Request(
        "https://www.sec.gov/files/company_tickers.json", headers=UA)
    with urllib.request.urlopen(req, timeout=30) as r:
        return {row["ticker"].upper(): int(row["cik_str"]) for row in json.load(r).values()}


# Funds that DO resolve to a CIK (the issuing trust files with SEC) but never
# report earnings. Tickers absent from SEC's table (SMH, VT) drop out on their own.
FUND_TICKERS = {"VIXY"}


def sync_portfolio():
    """Add every operating company held in portfolio.csv to the watchlist.

    The watchlist was hand-curated, so a newly bought name silently never got an
    earnings note — pending() only iterates this table, and a company missing
    from it is invisible: no EDGAR check, no marker, not even a log line.
    (2026-08-09: AMD plus 7 held names had reported that week and none were seen.)
    """
    import portfolio_context

    held = {r["ticker"] for r in portfolio_context.load_rows()}
    with connect() as con:
        known = {r["ticker"] for r in con.execute("SELECT ticker FROM companies")}
        known_ciks = {r["cik"] for r in con.execute("SELECT cik FROM companies") if r["cik"]}
    missing = sorted(t for t in held - known
                     if t != "CASH" and not t.endswith(".TW") and t not in FUND_TICKERS)
    if not missing:
        print("portfolio sync: watchlist already covers every holding")
        return
    table = sec_ticker_map()
    for t in missing:
        cik = table.get(t)
        if not cik:
            print(f"portfolio sync: {t} not in SEC ticker table (ETF/fund?), skipped")
            continue
        if cik in known_ciks:
            # GOOG vs GOOGL: same filer, one watchlist row is enough
            print(f"portfolio sync: {t} shares CIK {cik} with a watched ticker, skipped")
            continue
        registry.upsert_company(t, cik=cik)
        known_ciks.add(cik)
        print(f"portfolio sync: now watching {t} (CIK {cik})")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["update", "show", "pending", "watch", "sync-portfolio"])
    ap.add_argument("ticker", nargs="?")
    ap.add_argument("--wait-days", type=int, default=2)
    ap.add_argument("--window", type=int, default=6)
    ap.add_argument("--no-record", action="store_true", help="do not record detected filings")
    a = ap.parse_args()
    if a.cmd == "update":
        update()
    elif a.cmd == "show":
        show()
    elif a.cmd == "sync-portfolio":
        sync_portfolio()
    elif a.cmd == "watch":
        if not a.ticker:
            sys.exit("watch needs TICKER")
        # resolve CIK now so pending() can detect filings immediately
        cik = None
        try:
            cik = sec_ticker_map().get(a.ticker.upper())
        except Exception as e:
            print(f"CIK lookup failed ({e}); fill manually with registry.py upsert", file=sys.stderr)
        if cik:
            registry.upsert_company(a.ticker, cik=cik)
        else:
            registry.upsert_company(a.ticker)
        print(f"watching {a.ticker.upper()} (CIK {cik or '?'}); IR templates fill on first /earnings-note run)")
    else:
        sys.exit(pending(a.wait_days, a.window, record=not a.no_record))


if __name__ == "__main__":
    main()
