"""研究用：抓回測需要的歷史資料，存成 research/data/*.json.gz（完成後不併入 main）。"""
import csv, gzip, io, json, sys, time, traceback
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote
import requests
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"}
OUT = Path(__file__).parent / "data"; OUT.mkdir(exist_ok=True)
S = requests.Session()
def save(n, o):
    with gzip.open(OUT / f"{n}.json.gz", "wt", encoding="utf-8") as f: json.dump(o, f, ensure_ascii=False)
    print(n, "saved", len(o))
def get(u, n=3, **k):
    for i in range(n):
        try:
            r = S.get(u, headers=UA, timeout=40, **k); r.raise_for_status(); return r
        except Exception as e:
            err = e; time.sleep(3 * (i + 1))
    raise err
def yahoo():
    syms = """^TWII ^SOX ^IXIC ^GSPC ^DJI ^VIX ^TNX ^N225 ^KS11 TSM NVDA AAPL AMD SMCI DELL MU WDC TSLA ZIM MATX XLF CL=F XLE SLX HG=F TWD=X JPY=X
      AVGO MSFT GOOGL AMZN META EWT SMH ASX UMC INTC QCOM ASML ES=F NQ=F DX-Y.NYB
      2330.TW 2317.TW 2454.TW 2308.TW 2382.TW 2303.TW 3711.TW 3231.TW 6669.TW 2356.TW 2408.TW 2344.TW 2337.TW 4938.TW 3008.TW 2201.TW 1536.TW
      2603.TW 2609.TW 2615.TW 2881.TW 2882.TW 2891.TW 1301.TW 1303.TW 6505.TW 2002.TW 2027.TW 1605.TW 2345.TW 3017.TW 2383.TW 0050.TW""".split()
    out = {}
    for s in syms:
        try:
            r = get(f"https://query1.finance.yahoo.com/v8/finance/chart/{quote(s)}", params={"period1": 1483228800, "period2": int(time.time()), "interval": "1d"}).json()["chart"]["result"][0]
            off = r["meta"].get("gmtoffset", 0); q = r["indicators"]["quote"][0]
            out[s] = {"tz": r["meta"].get("exchangeTimezoneName"), "rows": [[datetime.fromtimestamp(t + off, timezone.utc).strftime("%Y-%m-%d"), q["open"][i], q["high"][i], q["low"][i], q["close"][i]] for i, t in enumerate(r["timestamp"])]}
        except Exception as e: print("yahoo", s, e)
        time.sleep(0.5)
    save("yahoo", out)
def yahoo_diag():
    """看日線缺收盤的實際樣子。"""
    out = {}
    for s in ["TSM", "NVDA", "^SOX", "XLF", "CL=F", "HG=F", "TWD=X", "2330.TW", "2317.TW", "^TWII", "ES=F", "^N225"]:
        for rng, iv in (("1mo", "1d"), ("5d", "1d"), ("5d", "5m"), ("1d", "5m")):
            try:
                r = get(f"https://query1.finance.yahoo.com/v8/finance/chart/{quote(s)}", params={"range": rng, "interval": iv, "includePrePost": "false"}).json()["chart"]["result"][0]
                off = r["meta"].get("gmtoffset", 0); c = r["indicators"]["quote"][0].get("close") or []
                rows = [[datetime.fromtimestamp(t + off, timezone.utc).strftime("%m-%d %H:%M"), x] for t, x in zip(r.get("timestamp") or [], c)]
                m = {k: r["meta"].get(k) for k in ("gmtoffset", "regularMarketPrice", "regularMarketTime", "chartPreviousClose", "previousClose", "exchangeTimezoneName")}
                if iv == "5m":
                    last = {}
                    for t, x in rows:
                        if x is not None: last[t[:5]] = [t, x]
                    rows = list(last.values())
                out[f"{s}|{rng}|{iv}"] = {"meta": m, "rows": rows[-7:]}
            except Exception as e: out[f"{s}|{rng}|{iv}"] = str(e)
    save("diag", out)
def taifex(year):
    out, d = [], date(year, 1, 1); bad = 0; end = min(date(year, 12, 31), date.today())
    while d <= end:
        e = min((d.replace(day=28) + timedelta(days=5)).replace(day=1) - timedelta(days=1), date.today())
        for a in range(3):
            try:
                r = S.post("https://www.taifex.com.tw/cht/3/futDataDown", data={"down_type": "1", "commodity_id": "TX", "commodity_id2": "", "queryStartDate": f"{d:%Y/%m/%d}", "queryEndDate": f"{e:%Y/%m/%d}"}, headers=UA, timeout=45)
                print(d, len(r.content), round(r.elapsed.total_seconds(), 1), flush=True)
                rd = csv.reader(io.StringIO(r.content.decode("big5", "replace"))); h = [x.strip() for x in next(rd)]
                ix = {k: h.index(k) for k in ("交易日期", "到期月份(週別)", "開盤價", "最高價", "最低價", "收盤價", "結算價", "成交量", "交易時段")}
                n = 0
                for row in rd:
                    if len(row) < 10: continue
                    mth = row[ix["到期月份(週別)"]].strip()
                    if "/" in mth or "W" in mth.upper() or len(mth) != 6: continue
                    out.append([row[i].strip() for i in ix.values()]); n += 1
                if not n: print("taifex 0", d)
                break
            except Exception as ex: bad += 1; print("taifex", d, type(ex).__name__, str(ex)[:100]); time.sleep(8)
        d = e + timedelta(days=1); time.sleep(2)
    save(f"taifex{year}", out)
def finmind():
    out = {}
    jobs = [("TaiwanStockPrice", "TAIEX"), ("TaiwanStockTotalInstitutionalInvestors", None), ("TaiwanStockTotalMarginPurchaseShortSale", None), ("TaiwanFuturesInstitutionalInvestors", "TX")]
    for s in ("2330", "2317", "2454", "2308", "2382"):
        jobs += [("TaiwanStockMonthRevenue", s), ("TaiwanStockFinancialStatements", s), ("TaiwanStockInstitutionalInvestorsBuySell", s), ("TaiwanStockPrice", s)]
    for ds, i in jobs:
        p = {"dataset": ds, "start_date": "2018-01-01"}
        if i: p["data_id"] = i
        try:
            j = get("https://api.finmindtrade.com/api/v4/data", params=p).json(); out[f"{ds}|{i}"] = j["data"]; print(ds, i, len(j["data"]), j["data"][-1:] )
        except Exception as e: print("finmind", ds, i, str(e)[:200])
        time.sleep(2)
    save("finmind", out)
def fmtx():
    rows = []
    for y in range(2018, 2027):
        for h in (("01-01", "06-30"), ("07-01", "12-31")):
            j = get("https://api.finmindtrade.com/api/v4/data", params={"dataset": "TaiwanFuturesDaily", "data_id": "TX", "start_date": f"{y}-{h[0]}", "end_date": f"{y}-{h[1]}"}).json()["data"]
            j = [r for r in j if len(str(r["contract_date"])) == 6]; print(y, h, len(j), j[-1:], flush=True)
            rows += [[r["date"], str(r["contract_date"]), r["trading_session"], r["open"], r["max"], r["min"], r["close"], r.get("settlement_price"), r["volume"]] for r in j]
    save("fmtx", rows)
def hourly():
    out = {}
    for s in ["NQ=F", "ES=F", "NVDA", "TSM", "MU", "AMD", "AVGO", "AAPL", "SMH", "^TWII", "NIY=F", "JPY=X"]:
        try:
            r = get(f"https://query1.finance.yahoo.com/v8/finance/chart/{quote(s)}", params={"range": "730d", "interval": "1h", "includePrePost": "true"}).json()["chart"]["result"][0]
            q = r["indicators"]["quote"][0]; out[s] = [[t, o, c] for t, o, c in zip(r["timestamp"], q["open"], q["close"]) if c]
            print(s, len(out[s]), datetime.fromtimestamp(out[s][0][0], timezone.utc))
        except Exception as e: print("hourly", s, e)
        time.sleep(1)
    save("hourly", out)
def tsm6k():
    r = requests.get("https://data.sec.gov/submissions/CIK0001046179.json", headers={"User-Agent": "research-script"}, timeout=40).json()["filings"]["recent"]
    save("tsm6k", [[a, t, d] for a, t, d, f in zip(r["filingDate"], r["acceptanceDateTime"], r["primaryDocDescription"], r["form"]) if f == "6-K"])
def twse_probe():
    out = {}
    for n, u in {"rev_openapi": "https://openapi.twse.com.tw/v1/opendata/t187ap05_L", "eps_openapi": "https://openapi.twse.com.tw/v1/opendata/t187ap14_L", "conf_openapi": "https://openapi.twse.com.tw/v1/opendata/t187ap46_L_1",
                 "news_openapi": "https://openapi.twse.com.tw/v1/opendata/t187ap04_L", "swagger": "https://openapi.twse.com.tw/v1/swagger.json",
                 "nasdaq_cal": "https://api.nasdaq.com/api/calendar/earnings?date=2027-01-28", "nasdaq_nvda": "https://api.nasdaq.com/api/analyst/NVDA/earnings-date",
                 "mi_5mins_hist": "https://www.twse.com.tw/rwd/zh/TAIEX/MI_5MINS_HIST?date=20261201&response=json",
                 "mi_index": "https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX?date=20261224&type=IND&response=json"}.items():
        try:
            r = get(u, n=1); t = r.content.decode("utf-8", "replace")
            if n == "swagger": t = json.dumps({k: v["get"].get("summary") for k, v in json.loads(t)["paths"].items()}, ensure_ascii=False); out[n] = t
            elif n.endswith("openapi"):
                j = json.loads(t); out[n] = json.dumps([len(j), j[:1], [x for x in j if "2330" in x.values()][:3]], ensure_ascii=False)
            else: out[n] = t[:6000]
        except Exception as e: out[n] = "ERR " + str(e)[:200]
    save("probe", out)
def verify_fix():
    """用真實資料跑修好的 quote_daily。"""
    sys.path.insert(0, str(Path(__file__).parent.parent)); import generate as g
    for s in [x for _, l in g.SECTORS for x, _ in l] + [x for x, _ in g.WEIGHT_STOCKS] + ["TSM", "NVDA", "AAPL", "TWD=X", "JPY=X", "ES=F", "^N225", "^TNX"]:
        q = g.quote_daily(s, s, "5d"); print(s, q["date"], round(q["price"], 2), round(q["prev"], 2), round(q["pct"], 2), [(f"{t:%m-%d %H}", round(c, 2)) for t, c in q["series"]])
    print("\n".join(g.log))
def probe_taifex():
    for m in ("get", "post"):
        r = getattr(requests, m)("https://www.taifex.com.tw/cht/3/futDataDown", data={"down_type": "1", "commodity_id": "TX", "commodity_id2": "", "queryStartDate": "2026/12/23", "queryEndDate": "2026/12/24"} if m == "post" else None, headers=UA, timeout=30)
        print(m, r.status_code, r.headers.get("server"), len(r.content), r.content[:300].decode("big5", "replace")); time.sleep(3)
def live_score():
    sys.path.insert(0, str(Path(__file__).parent.parent)); import generate as g
    tx, intra, w, us = g.fetch_taifex(), g.fetch_tx_intraday(), g.fetch_weights(), g.fetch_us()
    print(g.section_taifex(tx, intra, w)[:900]); i = g.fetch_score_inputs(tx, intra, w); print("inputs", i)
    print("night row", tx.get("night"), "day row", tx.get("day"), "intra last", intra["series"][-1], "twii", w["twii"]["price"], w["twii"]["date"])
    print(json.dumps(g.compute_market_score(i, w, us), ensure_ascii=False)); print(json.dumps(g.compute_market_score({}, w, us), ensure_ascii=False))
    for x in g.fetch_sectors(i)["sectors"]: print(json.dumps(x, ensure_ascii=False))
    print("\n".join(g.log))
def sec():
    """美股重要公司的財報公布日（8-K 2.02 項）。"""
    out = {}
    for s, cik in {"NVDA": 1045810, "AAPL": 320193, "AMD": 2488, "MU": 723125, "AVGO": 1730168, "MSFT": 789019, "GOOGL": 1652044, "AMZN": 1018724, "META": 1326801}.items():
        try:
            r = requests.get(f"https://data.sec.gov/submissions/CIK{cik:010d}.json", headers={"User-Agent": "research-script"}, timeout=40); r.raise_for_status()
            j = r.json()["filings"]; rs = [j["recent"]]
            for f in j.get("files", [])[:2]:
                time.sleep(0.5); rs.append(requests.get("https://data.sec.gov/submissions/" + f["name"], headers={"User-Agent": "research-script"}, timeout=40).json())
            out[s] = sorted({(a, t) for x in rs for a, t, fm, it in zip(x["filingDate"], x["acceptanceDateTime"], x["form"], x["items"]) if fm == "8-K" and "2.02" in it and a >= "2018"})
        except Exception as e: print("sec", s, str(e)[:200])
        time.sleep(0.5)
    save("sec", out)
for f in sys.argv[1:] or ["yahoo_diag", "yahoo", "finmind", "twse_probe", "sec", "taifex"]:
    try: taifex(int(f[6:])) if f.startswith("taifex") else globals()[f]()
    except Exception: traceback.print_exc()
