"""每日早晨財經報告產生器。

抓取：川普 Truth Social 發文、台灣財經新聞、台指期夜盤、權值股、美股，
輸出成 docs/index.html（GitHub Pages 會直接顯示），並在 docs/archive/ 留存每日一份。
每個資料來源各自獨立，任何一個失敗都只會在報告裡註明，不會讓整份報告失敗。
"""
from __future__ import annotations

import csv
import html
import io
import json
import os
import re
import sys
import time
import traceback
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import quote

import requests

import forecast
import optimism

TPE = timezone(timedelta(hours=8))
NOW = datetime.now(TPE)
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"}
DOCS = Path(__file__).parent / "docs"

WEIGHT_STOCKS = [  # 代號, 名稱
    ("2330.TW", "台積電"),
    ("2317.TW", "鴻海"),
    ("2454.TW", "聯發科"),
    ("2308.TW", "台達電"),
    ("2382.TW", "廣達"),
]
US_INDICES = [
    ("^DJI", "道瓊工業"),
    ("^GSPC", "標普 500"),
    ("^IXIC", "那斯達克"),
    ("^SOX", "費城半導體"),
]
US_STOCKS = [
    ("TSM", "台積電 ADR"),
    ("NVDA", "輝達"),
    ("AAPL", "蘋果"),
]

log: list[str] = []  # 給 Actions 紀錄看的除錯訊息


def get(url: str, **kw) -> requests.Response:
    headers = {**UA, **kw.pop("headers", {})}
    for attempt in range(2):  # 逾時或連線失敗時重試一次
        try:
            r = requests.get(url, headers=headers, timeout=25, **kw)
            r.raise_for_status()
            return r
        except (requests.Timeout, requests.ConnectionError):
            if attempt:
                raise


def safe(name):
    """包一層：失敗時回傳 {'error': 訊息}，不讓整份報告掛掉。"""
    def deco(fn):
        def wrapper(*a, **kw):
            try:
                return fn(*a, **kw)
            except Exception as e:  # noqa: BLE001
                log.append(f"[{name}] {type(e).__name__}: {e}")
                traceback.print_exc()
                return {"error": f"{type(e).__name__}: {e}"}
        return wrapper
    return deco


# ---------------------------------------------------------------- 翻譯
def translate_zh(text: str) -> str | None:
    """用 Google 翻譯的公開端點翻成繁中；失敗就回 None（報告會只顯示原文）。"""
    if not text.strip():
        return None
    try:
        r = get("https://translate.googleapis.com/translate_a/single",
                params={"client": "gtx", "sl": "auto", "tl": "zh-TW", "dt": "t", "q": text[:4500]})
        return "".join(seg[0] for seg in r.json()[0] if seg and seg[0])
    except Exception as e:  # noqa: BLE001
        log.append(f"[translate] {str(e)[:120]}")
        return None


# ---------------------------------------------------------------- 1. 川普
def strip_tags(s: str) -> str:
    s = re.sub(r"<br\s*/?>|</p>", "\n", s or "")
    s = re.sub(r"<[^>]+>", "", s)
    return html.unescape(s).strip()


@safe("trump")
def fetch_trump(hours: int = 26):
    since = NOW - timedelta(hours=hours)
    r = get("https://www.trumpstruth.org/feed", params={"limit": 60})
    root = ET.fromstring(r.content)
    posts = []
    for item in root.iter("item"):
        pub = item.findtext("pubDate")
        try:
            t = parsedate_to_datetime(pub).astimezone(TPE)
        except Exception:  # noqa: BLE001
            continue
        if t < since:
            continue
        desc = strip_tags(item.findtext("description") or "")
        title = strip_tags(item.findtext("title") or "")
        text = desc or title
        link = item.findtext("link") or ""
        # 純轉貼連結 / 空白貼文也保留，但標示
        posts.append({"time": t, "text": text, "link": link})
    posts.sort(key=lambda p: p["time"], reverse=True)
    for p in posts[:25]:
        p["zh"] = translate_zh(p["text"]) if len(p["text"]) > 3 else None
    return {"posts": posts[:25], "total": len(posts)}


# ---------------------------------------------------------------- 2. 台灣財經新聞
def parse_rss(content: bytes, source: str):
    root = ET.fromstring(content)
    out = []
    for item in root.iter("item"):
        title = strip_tags(item.findtext("title") or "")
        link = item.findtext("link") or ""
        pub = item.findtext("pubDate")
        src = item.findtext("source") or source
        try:
            t = parsedate_to_datetime(pub).astimezone(TPE)
        except Exception:  # noqa: BLE001
            t = None
        out.append({"title": title, "link": link, "time": t, "source": src})
    return out


@safe("news")
def fetch_news(hours: int = 16):
    since = NOW - timedelta(hours=hours)
    items, errors = [], []

    # 鉅亨網：台股 / 國際股 / 頭條
    for cat, label in [("tw_stock", "鉅亨網・台股"), ("headline", "鉅亨網・頭條"), ("wd_stock", "鉅亨網・國際股")]:
        try:
            r = get(f"https://api.cnyes.com/media/api/v1/newslist/category/{cat}", params={"limit": 30})
            for n in r.json()["items"]["data"]:
                items.append({
                    "title": n["title"],
                    "link": f"https://news.cnyes.com/news/id/{n['newsId']}",
                    "time": datetime.fromtimestamp(n["publishAt"], TPE),
                    "source": label,
                })
        except Exception as e:  # noqa: BLE001
            errors.append(f"{label}: {e}")

    # 中央社財經、Google 新聞（經濟日報、工商時報等都會出現在這）
    feeds = [
        ("https://feeds.feedburner.com/rsscna/finance", "中央社・財經"),
        ("https://news.google.com/rss/search?q=" + quote("台股 OR 經濟日報 OR 工商時報 when:1d")
         + "&hl=zh-TW&gl=TW&ceid=TW:zh-Hant", "Google 新聞"),
        ("https://news.google.com/rss/topics/CAAqKggKIiRDQkFTRlFvSUwyMHZNRGx6TVdZU0JYcG9MVlJYR2dKVVZ5Z0FQAQ"
         "?hl=zh-TW&gl=TW&ceid=TW:zh-Hant", "Google 新聞・財經"),
    ]
    for url, label in feeds:
        try:
            items += parse_rss(get(url).content, label)
        except Exception as e:  # noqa: BLE001
            errors.append(f"{label}: {e}")

    if errors:
        log.append("[news] " + " | ".join(errors))

    # 去重、篩時間
    seen, result = set(), []
    for it in sorted(items, key=lambda x: x["time"] or since, reverse=True):
        if it["time"] and it["time"] < since:
            continue
        key = re.sub(r"\W", "", it["title"].split(" - ")[0])[:22]
        if not key or key in seen:
            continue
        seen.add(key)
        result.append(it)

    groups = {"台股": [], "國際與總經": [], "其他財經": []}
    for it in result:
        t = it["title"]
        if re.search(r"台股|台積|加權|櫃買|外資|投信|自營|法說|營收|上市|上櫃|\d{4}\)|權值|ETF|台指", t):
            groups["台股"].append(it)
        elif re.search(r"美股|Fed|聯準會|美國|川普|關稅|美元|日股|陸股|中國|歐洲|油價|黃金|通膨|CPI|利率|降息|升息|國際|日圓|美債", t):
            groups["國際與總經"].append(it)
        else:
            groups["其他財經"].append(it)
    limits = {"台股": 15, "國際與總經": 12, "其他財經": 8}
    groups = {k: v[:limits[k]] for k, v in groups.items()}
    if not any(groups.values()):
        raise RuntimeError("所有新聞來源都沒抓到資料：" + " | ".join(errors))
    return {"groups": groups, "errors": errors}


# ---------------------------------------------------------------- Yahoo 報價
def yahoo_chart(symbol: str, rng: str, interval: str):
    r = get(f"https://query1.finance.yahoo.com/v8/finance/chart/{quote(symbol)}",
            params={"range": rng, "interval": interval, "includePrePost": "false"})
    res = r.json()["chart"]["result"][0]
    meta = res["meta"]
    ts = res.get("timestamp") or []
    closes = res["indicators"]["quote"][0].get("close") or []
    pts = [(datetime.fromtimestamp(t, TPE), c) for t, c in zip(ts, closes) if c is not None]
    return meta, pts


def twse_index_closes(since=None):
    """證交所公布的加權指數每日收盤 {日期: 收盤}；本月資料不足兩天時連上個月一起抓。

    給 since（日期）時，一路抓到含 since 的那個月。
    """
    out = {}
    month = NOW.replace(day=1)
    while True:
        j = get("https://www.twse.com.tw/rwd/zh/afterTrading/FMTQIK",
                params={"response": "json", "date": f"{month:%Y%m}01"}).json()
        for row in j.get("data") or []:
            y, m, d = row[0].split("/")  # 民國年，例如 115/12/22
            out[datetime(int(y) + 1911, int(m), int(d)).date()] = float(row[4].replace(",", ""))
        first = month.date().replace(day=1)
        if (first <= since) if since else (len([d for d in out if d < NOW.date()]) >= 2 or first.month != NOW.month):
            return out
        month = month.replace(day=1) - timedelta(days=1)
        time.sleep(2)  # 證交所會擋太密集的查詢


def fill_missing_closes(symbol, days, intraday=None):
    """補上日線缺的收盤價。

    Yahoo 的加權指數日線，前一個交易日的收盤常是空值（隔天晚一點才補），直接用會拿到前兩天的收盤。
    加權指數以證交所官方收盤為準；證交所抓不到時，用該日最後一筆 5 分鐘線代替（可能差幾點）。
    """
    closes = {t.date(): (t, c) for t, c in days}

    def put(day, close):
        t = datetime(day.year, day.month, day.day, 9, 0, tzinfo=TPE)
        closes[day] = (t, close)

    if symbol == "^TWII":
        try:
            start = min(closes) if closes else None
            for day, c in twse_index_closes().items():
                if day < NOW.date() and (start is None or day >= start):
                    put(day, c)
        except Exception as ex:  # noqa: BLE001
            log.append(f"[twse_index] {type(ex).__name__}: {ex}")
        if intraday is None:
            try:
                intraday = yahoo_chart(symbol, "5d", "5m")[1]
            except Exception as ex:  # noqa: BLE001
                log.append(f"[fill_missing] {symbol} 5 分鐘線: {ex}")
    for day, c in {t.date(): c for t, c in intraday or []}.items():
        if day < NOW.date() and day not in closes:
            put(day, c)
            log.append(f"[fill_missing] {symbol} {day} 日線缺收盤，改用當日最後一筆 5 分鐘線 {c:,.2f}")
    return [closes[d] for d in sorted(closes)]


def repair_daily(symbol, meta, pts):
    """補上日線最近缺的收盤，避免把兩天的漲跌算成一天。

    Yahoo 日線有時缺最新一天或前一天（12/24 早報的美股個股與 ETF 就缺 12/22）。
    最新一天用報價本身的最新成交價補；前一個平日缺的話，用報價附的昨收補，
    昨收看起來是更早以前的價格時，改用那天最後一筆 5 分鐘線（台股不含最後撮合，可能差一點）。
    日期一律用交易所當地時間，因為美股一個交易日在台北會跨兩天。
    """
    local = timezone(timedelta(seconds=meta.get("gmtoffset") or 8 * 3600))
    days = {t.astimezone(local).date(): (t, c) for t, c in pts}
    if not days:
        return pts
    price, at = meta.get("regularMarketPrice"), meta.get("regularMarketTime")
    if price and at:
        t = datetime.fromtimestamp(at, local)
        if t.date() > max(days) and t.weekday() < 5:
            log.append(f"[repair_daily] {symbol} 日線缺最新的 {t:%m/%d}，改用最新成交價 {price:,.2f}")
            days[t.date()] = (t.astimezone(TPE), price)
    order = sorted(days)
    if len(order) >= 2:
        gap = {order[-2] + timedelta(days=i) for i in range(1, (order[-1] - order[-2]).days)}
        gap = {d for d in gap if d.weekday() < 5}
        if gap:
            found, future = {}, symbol.endswith("=F")
            try:
                meta5, five = yahoo_chart(symbol, "5d", "5m")
                for t, c in five:
                    t = t.astimezone(local)
                    if t.date() in gap and not (future and t.hour >= 17):  # 期貨 17 點後算隔天
                        found[t.date()] = (t.astimezone(TPE), c)
                official, old = meta5.get("previousClose"), days[order[-2]][1]
                if found and official and not future and abs(official / old - 1) > 0.0002:
                    d = max(found)
                    if abs(official / found[d][1] - 1) < 0.03:
                        found[d] = (found[d][0], official)
            except Exception as ex:  # noqa: BLE001
                log.append(f"[repair_daily] {symbol} 5 分鐘線: {ex}")
            days.update(found)
            for d in sorted(gap):
                log.append(f"[repair_daily] {symbol} 日線缺 {d:%m/%d}，" + (
                    f"用 {found[d][1]:,.2f} 補上" if d in found else "也沒有盤中資料（多半是休市）"))
    return [days[d] for d in sorted(days)]


def quote_daily(symbol: str, name: str, rng: str = "1mo"):
    """日線：最新收盤、漲跌（跟前一個交易日比）、近期走勢。"""
    meta, pts = yahoo_chart(symbol, rng, "1d")
    if symbol == "^TWII":
        pts = fill_missing_closes(symbol, pts)
    else:
        pts = repair_daily(symbol, meta, pts)
    if len(pts) < 2:
        raise RuntimeError(f"{symbol} 資料不足")
    last_t, last = pts[-1]
    prev = pts[-2][1]
    return {"symbol": symbol, "name": name, "price": last, "prev": prev,
            "chg": last - prev, "pct": (last / prev - 1) * 100, "date": last_t,
            "series": pts, "currency": meta.get("currency", "")}


def quote_intraday(symbol: str, name: str):
    """最近一個交易日的 5 分鐘走勢，前一日收盤當基準線。"""
    meta, pts = yahoo_chart(symbol, "5d", "5m")
    if not pts:
        raise RuntimeError(f"{symbol} 沒有盤中資料")
    last_day = pts[-1][0].astimezone(timezone(timedelta(hours=-5))).date()  # 以美東日期切日
    day = [p for p in pts if p[0].astimezone(timezone(timedelta(hours=-5))).date() == last_day]
    before = [p for p in pts if p[0].astimezone(timezone(timedelta(hours=-5))).date() < last_day]
    prev = before[-1][1] if before else meta.get("chartPreviousClose")
    last = meta.get("regularMarketPrice") or day[-1][1]
    return {"symbol": symbol, "name": name, "price": last, "prev": prev,
            "chg": last - prev, "pct": (last / prev - 1) * 100, "date": day[-1][0], "series": day}


@safe("us")
def fetch_us():
    idx, stocks, errs = [], [], []
    for sym, name in US_INDICES:
        try:
            idx.append(quote_intraday(sym, name))
        except Exception as e:  # noqa: BLE001
            errs.append(f"{name}: {e}")
            try:
                idx.append(quote_daily(sym, name))
            except Exception as e2:  # noqa: BLE001
                errs.append(f"{name}(日線): {e2}")
    for sym, name in US_STOCKS:
        try:
            stocks.append(quote_daily(sym, name))
        except Exception as e:  # noqa: BLE001
            errs.append(f"{name}: {e}")
    if errs:
        log.append("[us] " + " | ".join(errs))
    if not idx:
        raise RuntimeError(" | ".join(errs))
    return {"indices": idx, "stocks": stocks, "errors": errs}


@safe("weights")
def fetch_weights():
    rows, errs = [], []
    for sym, name in WEIGHT_STOCKS:
        try:
            rows.append(quote_daily(sym, name))
        except Exception as e:  # noqa: BLE001
            errs.append(f"{name}: {e}")
    twii = None
    try:
        twii = quote_daily("^TWII", "加權指數")
    except Exception as e:  # noqa: BLE001
        errs.append(f"加權指數: {e}")
    adr = None
    try:
        tsm = quote_daily("TSM", "台積電 ADR")
        fx = quote_daily("TWD=X", "美元/台幣", "5d")["price"]
        tw = next((r for r in rows if r["symbol"] == "2330.TW"), None)
        adr = {"tsm": tsm, "fx": fx}
        if tw:
            per_share = tsm["price"] * fx / 5  # 1 ADR = 5 股
            adr["equiv"] = per_share
            adr["premium"] = (per_share / tw["price"] - 1) * 100
    except Exception as e:  # noqa: BLE001
        errs.append(f"ADR: {e}")
    if errs:
        log.append("[weights] " + " | ".join(errs))
    if not rows:
        raise RuntimeError(" | ".join(errs))
    return {"rows": rows, "twii": twii, "adr": adr, "errors": errs}


# ---------------------------------------------------------------- 3. 台指期夜盤
def _num(s):
    s = (s or "").strip().replace(",", "")
    try:
        return float(s)
    except ValueError:
        return None


def taifex_rows():
    """期交所「期貨每日交易行情」CSV 的台指期各月份、各時段。"""
    start = (NOW - timedelta(days=20)).strftime("%Y/%m/%d")
    end = NOW.strftime("%Y/%m/%d")
    r = requests.post("https://www.taifex.com.tw/cht/3/futDataDown",
                      data={"down_type": "1", "commodity_id": "TX", "commodity_id2": "",
                            "queryStartDate": start, "queryEndDate": end},
                      headers=UA, timeout=30)
    r.raise_for_status()
    text = r.content.decode("big5", errors="replace")
    reader = csv.reader(io.StringIO(text))
    header = [h.strip() for h in next(reader)]
    col = {h: i for i, h in enumerate(header)}

    def c(row, name):
        i = col.get(name)
        return row[i].strip() if i is not None and i < len(row) else ""

    rows = []
    for row in reader:
        if len(row) < 5:
            continue
        month = c(row, "到期月份(週別)")
        if "/" in month or "W" in month.upper():  # 跳過價差與週契約
            continue
        rows.append({
            "date": c(row, "交易日期"), "month": month, "session": c(row, "交易時段"),
            "open": _num(c(row, "開盤價")), "high": _num(c(row, "最高價")),
            "low": _num(c(row, "最低價")), "close": _num(c(row, "收盤價")),
            "chg": _num(c(row, "漲跌價")), "pct": c(row, "漲跌%"),
            "volume": _num(c(row, "成交量")), "settle": _num(c(row, "結算價")),
        })
    if not rows:
        raise RuntimeError("期交所沒有回傳台指期資料（欄位：" + ",".join(header[:8]) + "）")
    return rows


def finmind_rows():
    """期交所擋下連線時的備援：FinMind 整理的同一份期交所資料。"""
    j = get("https://api.finmindtrade.com/api/v4/data", params={
        "dataset": "TaiwanFuturesDaily", "data_id": "TX",
        "start_date": (NOW - timedelta(days=20)).strftime("%Y-%m-%d")}).json()
    rows = []
    for x in j["data"]:
        if len(str(x["contract_date"])) != 6:  # 跳過價差與週契約
            continue
        rows.append({
            "date": x["date"].replace("-", "/"), "month": str(x["contract_date"]),
            "session": "盤後" if x["trading_session"] == "after_market" else "一般",
            "open": x["open"] or None, "high": x["max"] or None, "low": x["min"] or None, "close": x["close"] or None,
            "chg": x["spread"], "pct": f'{x["spread_per"]}%', "volume": x["volume"], "settle": x["settlement_price"]})
    if not rows:
        raise RuntimeError("FinMind 沒有回傳台指期資料")
    return rows


@safe("taifex")
def fetch_taifex():
    """台指期(TX)近月的一般與盤後時段。"""
    try:
        rows = taifex_rows()
    except Exception as ex:  # noqa: BLE001
        log.append(f"[taifex] 期交所抓不到（{type(ex).__name__} {str(ex)[:60]}），改用 FinMind")
        rows = finmind_rows()

    # 每個日期、時段取最近月（月份字串最小者）
    def nearest(rs):
        rs = [x for x in rs if x["close"] is not None]
        return min(rs, key=lambda x: x["month"]) if rs else None

    dates = sorted({x["date"] for x in rows})
    night = [x for x in rows if "盤後" in x["session"]]
    day = [x for x in rows if "盤後" not in x["session"]]
    hist = []
    for d in dates:
        n = nearest([x for x in day if x["date"] == d])
        if n:
            hist.append((datetime.strptime(d, "%Y/%m/%d").replace(tzinfo=TPE), n["close"]))
    latest_night = None
    if night:
        last_d = max(x["date"] for x in night)
        latest_night = nearest([x for x in night if x["date"] == last_d])
        if latest_night:
            latest_night["trade_date"] = last_d
    latest_day = nearest([x for x in day if x["date"] == max(x["date"] for x in day)]) if day else None
    return {"night": latest_night, "day": latest_day, "hist": hist[-15:]}


@safe("tx_intraday")
def fetch_tx_intraday():
    """台指期近一的盤中走勢（Yahoo 奇摩股市），抓不到就只顯示期交所數字。"""
    url = ("https://tw.stock.yahoo.com/_td-stock/api/resource/FinanceChartService.ApacLibraCharts;"
           "symbols=%5B%22WTX%26%22%5D;type=tick?bkt=&device=desktop&lang=zh-Hant-TW&region=TW")
    data = get(url).json()
    chart = data[0]["chart"] if isinstance(data, list) else data["chart"]
    ts = chart["timestamp"]
    closes = chart["indicators"]["quote"][0]["close"]
    pts = [(datetime.fromtimestamp(t, TPE), c) for t, c in zip(ts, closes) if c is not None]
    meta = chart.get("meta", {})
    if not pts:
        raise RuntimeError("沒有資料")
    return {"series": pts, "prev": meta.get("previousClose") or meta.get("chartPreviousClose")}



# ---------------------------------------------------------------- 樂觀指數
# 台股類股 → 隔夜可參考的美股/商品（台股晚上不交易，用前一晚相關市場推估開盤氣氛）
SECTORS = [
    ("半導體", [("^SOX", "費城半導體"), ("TSM", "台積電 ADR"), ("AMD", "超微")]),
    ("AI 伺服器", [("NVDA", "輝達"), ("SMCI", "美超微"), ("DELL", "戴爾")]),
    ("記憶體", [("MU", "美光"), ("WDC", "威騰")]),
    ("蘋果供應鏈", [("AAPL", "蘋果")]),
    ("電動車", [("TSLA", "特斯拉")]),
    ("航運", [("ZIM", "以星航運"), ("MATX", "美森")]),
    ("金融", [("XLF", "美國金融股 ETF")]),
    ("塑化・油價", [("CL=F", "西德州原油"), ("XLE", "美國能源股 ETF")]),
    ("鋼鐵・原物料", [("SLX", "鋼鐵 ETF"), ("HG=F", "銅期貨")]),
]


def _clip(v, lo=5, hi=95):
    return max(lo, min(hi, v))


def label(score):
    if score >= 80:
        return "很樂觀"
    if score >= 60:
        return "偏樂觀"
    if score > 40:
        return "中性"
    if score > 20:
        return "偏悲觀"
    return "很悲觀"


def night_change(tx, intra):
    """台指期夜盤收盤對前一個日盤結算價的漲跌 %；抓不到回 None。"""
    base = tx["day"]["settle"] if "error" not in tx and tx.get("day") else None
    if "error" not in intra and intra.get("series"):
        base = base or intra.get("prev")
        return (intra["series"][-1][1] / base - 1) * 100 if base else None
    if "error" not in tx and tx.get("night") and base:
        return (tx["night"]["close"] / base - 1) * 100
    return None


def futures_since_night(last_tw_day):
    """台指期夜盤收盤（台股最近交易日的隔天 05:00）到現在，美股期貨的漲跌 %。

    夜盤收盤後才出現的消息會反映在這裡：美股盤後財報、週末新聞、台股連假期間的美股漲跌。
    """
    cut = datetime(last_tw_day.year, last_tw_day.month, last_tw_day.day, 5, tzinfo=TPE) + timedelta(days=1)
    out = {}
    for sym in ("ES=F", "NQ=F"):
        try:
            meta, pts = yahoo_chart(sym, "1mo", "15m")
            before = [c for t, c in pts if t + timedelta(minutes=15) <= cut]
            now = meta.get("regularMarketPrice") or pts[-1][1]
            out[sym] = (now / before[-1] - 1) * 100
        except Exception as ex:  # noqa: BLE001
            log.append(f"[futures_since_night] {sym}: {type(ex).__name__} {ex}")
    if len(out) == 2 and abs(out["ES=F"] - out["NQ=F"]) > 2:
        log.append(f"[futures_since_night] 兩種美股期貨差很多，可能剛好換月：{out}")
    return sum(out.values()) / len(out) if out else None


@safe("score_inputs")
def fetch_score_inputs(tx, intra, weights):
    """大盤與類股分數共用的因素。"""
    twii = None if "error" in weights else weights.get("twii")
    night = night_change(tx, intra)
    basis = after = vol = None
    if twii:
        day = tx.get("day") if "error" not in tx else None
        if day and day["date"] == f'{twii["date"]:%Y/%m/%d}':
            basis = ((day["settle"] or day["close"]) / twii["price"] - 1) * 100
        elif "error" in tx and "error" not in intra and intra.get("prev"):  # 期交所抓不到時，用奇摩附的日盤結算價
            basis = (intra["prev"] / twii["price"] - 1) * 100
        after = futures_since_night(twii["date"].date())
        closes = [c for t, c in fill_missing_closes("^TWII", yahoo_chart("^TWII", "3mo", "1d")[1])
                  if t.date() <= twii["date"].date()]
        vol = optimism.volatility(closes)
    out = {"night": night, "basis": basis, "after": after, "vol": vol}
    missing = [k for k, v in out.items() if v is None]
    if missing:
        log.append(f"[score_inputs] 缺少 {missing}，分數會比較不準")
    return out


@safe("sectors")
def fetch_sectors(inputs):
    out = []
    for name, syms in SECTORS:
        comps = []
        for sym, sname in syms:
            try:
                q = quote_daily(sym, sname, "5d")
                comps.append({"symbol": sym, "name": sname, "pct": q["pct"]})
            except Exception as ex:  # noqa: BLE001
                log.append(f"[sectors] {sym}: {ex}")
        if not comps:
            continue
        avg = sum(c["pct"] for c in comps) / len(comps)
        score, pushes = optimism.score(
            optimism.SECTORS[name], [inputs.get(k) for k in ("night", "basis", "after")] + [avg], inputs.get("vol"))
        out.append({"name": name, "score": score, "label": label(score), "avg_pct": avg, "drivers": comps,
                    "points_from_market": round(sum(pushes[:3]), 1), "points_from_drivers": pushes[3]})
    return {"sectors": out}


def compute_market_score(inputs, weights, us):
    """台股大盤樂觀指數（0～100，50＝中性），比重見 optimism.py。"""
    vol = inputs.get("vol")
    if inputs.get("night") is not None:
        coef, names = optimism.MARKET, ("台指期夜盤", "期貨與現貨價差", "夜盤收盤後的美股期貨")
        values = [inputs["night"], inputs["basis"], inputs["after"]]
    else:  # 夜盤抓不到，改用美股推估
        idx = {} if "error" in us else {r["symbol"]: r["pct"] for r in us["indices"]}
        adr = None if "error" in weights else weights.get("adr")
        coef, names = optimism.MARKET_NO_NIGHT, ("費城半導體", "那斯達克", "台積電 ADR")
        values = [idx.get("^SOX"), idx.get("^IXIC"), adr["tsm"]["pct"] if adr else None]
        if all(v is None for v in values):
            return {"error": "沒有足夠資料計算"}
        log.append("[score] 沒有夜盤資料，大盤分數改用美股推估，會比較不準")
    score, pushes = optimism.score(coef, values, vol)
    return {"score": score, "label": label(score), "volatility": vol,
            "components": [{"name": n, "pct": v, "points": p}
                           for n, v, p in zip(names, values, pushes) if v is not None]}


# ---------------------------------------------------------------- 台股盤中 / 收盤
TW_SECTORS = [  # 名稱需與 SECTORS 相同，方便跟早上樂觀指數比較
    ("半導體", [("2330.TW", "台積電"), ("2303.TW", "聯電"), ("3711.TW", "日月光")]),
    ("AI 伺服器", [("2382.TW", "廣達"), ("3231.TW", "緯創"), ("6669.TW", "緯穎"), ("2356.TW", "英業達")]),
    ("記憶體", [("2408.TW", "南亞科"), ("2344.TW", "華邦電"), ("2337.TW", "旺宏")]),
    ("蘋果供應鏈", [("2317.TW", "鴻海"), ("4938.TW", "和碩"), ("3008.TW", "大立光")]),
    ("電動車", [("2201.TW", "裕隆"), ("1536.TW", "和大"), ("2308.TW", "台達電")]),
    ("航運", [("2603.TW", "長榮"), ("2609.TW", "陽明"), ("2615.TW", "萬海")]),
    ("金融", [("2881.TW", "富邦金"), ("2882.TW", "國泰金"), ("2891.TW", "中信金")]),
    ("塑化・油價", [("1301.TW", "台塑"), ("1303.TW", "南亞"), ("6505.TW", "台塑化")]),
    ("鋼鐵・原物料", [("2002.TW", "中鋼"), ("2027.TW", "大成鋼"), ("1605.TW", "華新")]),
]


def tw_quote(symbol: str, name: str):
    """台股當日 5 分鐘走勢；回傳最新價、對昨收漲跌。最後一筆不是今天就丟錯（休市）。"""
    meta, recent = yahoo_chart(symbol, "5d", "5m")
    if not recent:
        raise RuntimeError(f"{symbol} 沒有今日資料")
    pts = [p for p in recent if p[0].date() == recent[-1][0].date()]
    if pts[-1][0].date() != NOW.date():
        raise RuntimeError(f"{symbol} 最新資料是 {pts[-1][0]:%m/%d}，今天可能休市")
    # 昨收用日線找「今天之前最後一根」的收盤；Yahoo 的 chartPreviousClose 收盤後常會錯成前兩天
    days = []
    try:
        _, days = yahoo_chart(symbol, "10d", "1d")
    except Exception as ex:  # noqa: BLE001
        log.append(f"[tw_quote] {symbol} 日線: {ex}")
    before = [c for t, c in fill_missing_closes(symbol, days, recent) if t.date() < NOW.date()]
    prev = before[-1] if before else None
    prev = prev or meta.get("previousClose") or meta.get("chartPreviousClose")
    last = meta.get("regularMarketPrice") or pts[-1][1]
    return {"symbol": symbol, "name": name, "price": last, "prev": prev, "chg": last - prev,
            "pct": (last / prev - 1) * 100, "date": pts[-1][0], "series": pts,
            "high": max(v for _, v in pts), "low": min(v for _, v in pts)}


@safe("tw_market")
def fetch_tw_market():
    twii = tw_quote("^TWII", "加權指數")
    rows, errs = [], []
    for sym, name in WEIGHT_STOCKS:
        try:
            rows.append(tw_quote(sym, name))
        except Exception as ex:  # noqa: BLE001
            errs.append(f"{name}: {ex}")
    if errs:
        log.append("[tw_market] " + " | ".join(errs))
    return {"twii": twii, "rows": rows, "errors": errs}


@safe("tw_sectors")
def fetch_tw_sectors():
    out = []
    for name, syms in TW_SECTORS:
        comps = []
        for sym, sname in syms:
            try:
                q = tw_quote(sym, sname)
                comps.append({"symbol": sym, "name": sname, "price": q["price"], "pct": q["pct"]})
            except Exception as ex:  # noqa: BLE001
                log.append(f"[tw_sectors] {sym}: {ex}")
        if comps:
            out.append({"name": name, "avg_pct": sum(c["pct"] for c in comps) / len(comps), "members": comps})
    out.sort(key=lambda x: x["avg_pct"], reverse=True)
    return {"sectors": out}


@safe("institutional")
def fetch_institutional(day=None):
    """證交所三大法人買賣金額（約 14:30～15:00 公布）；預設今天。"""
    r = get("https://www.twse.com.tw/rwd/zh/fund/BFI82U",
            params={"type": "day", "dayDate": (day or NOW).strftime("%Y%m%d"), "response": "json"})
    j = r.json()
    if j.get("stat") != "OK" or not j.get("data"):
        raise RuntimeError("證交所尚未公布今日三大法人資料（通常 15:00 前後）" if day is None
                           else f"證交所沒有 {day} 的三大法人資料")
    rows = []
    for row in j["data"]:
        rows.append({"name": row[0], "buy": _num(row[1]), "sell": _num(row[2]), "net": _num(row[3])})
    return {"rows": rows}


_holidays: dict[int, dict] = {}
KNOWN_HOLIDAYS = {"2026-12-25": "行憲紀念日"}  # 證交所查不到該年度時的備援


def twse_holidays(year: int) -> dict[str, str]:
    """證交所休市日 {YYYY-MM-DD: 名稱}（已排除「開始交易」「最後交易」這種有開盤的日子）。"""
    if year not in _holidays:
        out = {}
        # 年底時證交所預設只回傳明年的休市日，所以要用 date 指定年份
        for params in ({"date": f"{year}0101"}, {"queryYear": year}):
            try:
                j = get("https://www.twse.com.tw/rwd/zh/holidaySchedule/holidaySchedule",
                        params={"response": "json", **params}).json()
                for row in j.get("data") or []:
                    if row[0].startswith(str(year)) and "開始交易" not in row[1] and "最後交易" not in row[1]:
                        out[row[0]] = row[1]
            except Exception as ex:  # noqa: BLE001
                log.append(f"[holiday] {ex}")
            if out:
                break
        if not out:
            log.append(f"[holiday] 沒有 {year} 年的休市日資料，只能排除週末與已知假日")
            out = {d: n for d, n in KNOWN_HOLIDAYS.items() if d.startswith(str(year))}
        _holidays[year] = out
    return _holidays[year]


def closed_reason(day) -> str | None:
    """週末或證交所休市日回傳原因字串，否則 None。"""
    if day.weekday() >= 5:
        return "週末"
    name = twse_holidays(day.year).get(day.strftime("%Y-%m-%d"))
    return f"休市（{name}）" if name else None


def market_closed_today() -> str | None:
    return closed_reason(NOW)


def next_trading_days(n: int = 2) -> list[str]:
    out, day = [], NOW
    while len(out) < n:
        day += timedelta(days=1)
        if not closed_reason(day):
            out.append(day.strftime("%Y-%m-%d"))
    return out


# ---------------------------------------------------------------- 中午走勢預測
GLOBAL_LIVE = [  # 台灣中午時還在交易、會影響明後天的市場
    ("ES=F", "標普 500 期貨"), ("NQ=F", "那斯達克 100 期貨"), ("^N225", "日經 225"), ("^KS11", "韓國 KOSPI"),
    ("TWD=X", "美元/台幣"), ("JPY=X", "美元/日圓"), ("^VIX", "VIX 恐慌指數"), ("^TNX", "美國 10 年期公債殖利率"),
    ("CL=F", "西德州原油"), ("^SOX", "費城半導體（昨夜收盤）"), ("TSM", "台積電 ADR（昨夜收盤）"),
]


@safe("global_live")
def fetch_global_live():
    rows = []
    for sym, name in GLOBAL_LIVE:
        try:
            rows.append(quote_daily(sym, name, "1mo"))
        except Exception as ex:  # noqa: BLE001
            log.append(f"[global_live] {name}: {ex}")
    if not rows:
        raise RuntimeError("國際行情全部沒抓到")
    return {"rows": rows}


@safe("forecast_base")
def fetch_forecast_base(m):
    """預測的統計起點：下兩個交易日、機率、區間，以及近 5 日收盤。"""
    if "error" in m:
        raise RuntimeError(m["error"])
    days = fill_missing_closes("^TWII", yahoo_chart("^TWII", "2y", "1d")[1])
    days = [(t, c) for t, c in days if t.date() < NOW.date()]
    out = forecast.base_forecast([c for _, c in days], m["twii"]["price"], next_trading_days())
    out["recent_closes"] = [[f"{t:%Y-%m-%d}", c] for t, c in days[-20:]]
    return out


@safe("institutional_recent")
def fetch_institutional_recent(base, n: int = 5):
    """最近幾個交易日的三大法人買賣超（億元），由舊到新。"""
    if "error" in base:
        raise RuntimeError("沒有近期交易日清單")
    out = []
    for iso, _ in base["recent_closes"][-n:]:
        r = fetch_institutional(datetime.strptime(iso, "%Y-%m-%d").date())
        if "error" not in r:
            out.append({"date": iso, "net_100m": {x["name"]: (x["net"] or 0) / 1e8 for x in r["rows"]}})
        time.sleep(2)
    return {"days": out}


def update_forecast_scores(today_close=None):
    """替已收盤的預測對答案。回傳（所有預測, 所有結果）；抓不到官方收盤就等下次再補。"""
    forecasts, results = forecast.load_forecasts(log), forecast.load_results()
    since = forecast.pending_since(forecasts, results)
    if since is None or since >= NOW.date():
        return forecasts, results
    try:
        closes = twse_index_closes(since)
        official = closes.pop(NOW.date(), None)
        if today_close and NOW.hour >= 14:  # 結果記下後不再改，收盤前手動執行時不能對今天的答案
            closes[NOW.date()] = official or today_close
        results = forecast.score(forecasts, results, closes)
        forecast.save_results(results)
    except Exception as ex:  # noqa: BLE001
        log.append(f"[forecast] 對答案失敗：{type(ex).__name__}: {ex}")
    return forecasts, results


def section_global_live(g):
    h = ["<section><h2>國際行情（中午）</h2>"]
    if "error" in g:
        h.append(err_box("國際行情", g))
    else:
        h.append("<table><tr><th>項目</th><th>最新</th><th>漲跌</th></tr>")
        for r in g["rows"]:
            h.append(f'<tr><td>{e(r["name"])}</td><td>{r["price"]:,.2f}</td><td>{chg_html(r["chg"], r["pct"])}</td></tr>')
        h.append("</table>")
    h.append('<p class="src">來源：Yahoo Finance</p></section>')
    return "".join(h)


def load_morning_optimism():
    p = DOCS / "summary" / f"{NOW:%Y-%m-%d}.json"
    try:
        return json.loads(p.read_text(encoding="utf-8")).get("optimism")
    except Exception:  # noqa: BLE001
        return None


def section_tw_live(m, sectors, mode, inst=None):
    word = "收盤" if mode == "close" else "盤中"
    h = [f'<section><h2>台股{word}</h2>']
    if "error" in m:
        h.append(err_box("台股報價", m))
    else:
        t = m["twii"]
        h.append('<div class="hero">')
        h.append(f'<div class="label">加權指數 {word}（{t["date"]:%H:%M}）</div>')
        h.append(f'<div class="big">{t["price"]:,.2f}</div><div>{chg_html(t["chg"], t["pct"])}</div>')
        h.append(f'<div class="muted">最高 {t["high"]:,.0f}　最低 {t["low"]:,.0f}</div></div>')
        h.append(svg_line(t["series"], t["prev"]))
        h.append('<p class="muted">虛線＝昨日收盤。</p><h3>權值股</h3><div class="grid2">')
        for r in m["rows"]:
            h.append(f'<div class="card"><div class="name">{e(r["name"])} <span class="muted">{e(r["symbol"][:4])}</span></div>'
                     f'<div class="px">{r["price"]:,.1f}</div><div>{chg_html(r["chg"], r["pct"])}</div>'
                     f'{svg_line(r["series"], r["prev"], height=130, width=240)}</div>')
        h.append("</div>")
    if "error" not in sectors and sectors["sectors"]:
        h.append(f'<h3>類股{word}表現</h3><table><tr><th>類股</th><th>平均</th><th>代表股</th></tr>')
        for sc in sectors["sectors"]:
            a = sc["avg_pct"]
            cls = "up" if a > 0 else ("down" if a < 0 else "flat")
            mem = "、".join(f'{c["name"]} {c["pct"]:+.1f}%' for c in sc["members"])
            h.append(f'<tr><td>{e(sc["name"])}</td><td class="{cls}">{a:+.2f}%</td><td class="muted">{e(mem)}</td></tr>')
        h.append("</table>")
    if inst is not None:
        h.append("<h3>三大法人（集中市場）</h3>")
        if "error" in inst:
            h.append(f'<p class="muted">{e(inst["error"])}</p>')
        else:
            h.append("<table><tr><th>法人</th><th>買賣超</th></tr>")
            for r in inst["rows"]:
                net = (r["net"] or 0) / 1e8
                cls = "up" if net > 0 else ("down" if net < 0 else "flat")
                h.append(f'<tr><td>{e(r["name"])}</td><td class="{cls}">{net:+,.1f} 億</td></tr>')
            h.append("</table>")
    h.append('<p class="src">來源：Yahoo Finance、臺灣證券交易所</p></section>')
    return "".join(h)


def section_tx_day(intra):
    if "error" in intra or not intra.get("series"):
        return ""
    ser = intra["series"]
    return ('<section><h2>台指期近月</h2>' + svg_line(ser, intra.get("prev")) +
            f'<p class="muted">最新 {ser[-1][1]:,.0f}（{ser[-1][0]:%H:%M}），虛線＝前一盤收盤。</p></section>')

# ---------------------------------------------------------------- 繪圖（純 SVG，不需外部套件）
_chart_id = 0


def svg_line(pts, base=None, fmt="{:,.0f}", time_fmt="%H:%M", height=170, width=420):
    """單一序列折線圖。base = 基準線（前一日收盤），會畫成虛線。"""
    global _chart_id
    if not pts or len(pts) < 2:
        return '<p class="muted">（無走勢資料）</p>'
    _chart_id += 1
    W, H, L, R, T, B = width, height, 4, (52 if width >= 400 else 50), 10, 20
    vals = [v for _, v in pts] + ([base] if base else [])
    lo, hi = min(vals), max(vals)
    if hi == lo:
        hi, lo = hi + 1, lo - 1
    pad = (hi - lo) * 0.08
    lo, hi = lo - pad, hi + pad
    n = len(pts)

    def x(i):
        return L + (W - L - R) * i / (n - 1)

    def y(v):
        return T + (H - T - B) * (1 - (v - lo) / (hi - lo))

    last = pts[-1][1]
    up = base is None or last >= base
    stroke = "var(--up)" if up else "var(--down)"
    path = " ".join(f"{'M' if i == 0 else 'L'}{x(i):.1f},{y(v):.1f}" for i, (_, v) in enumerate(pts))
    parts = [f'<svg viewBox="0 0 {W} {H}" class="chart" data-id="{_chart_id}" role="img">']
    for v in (hi - pad, lo + pad):  # 高低標
        parts.append(f'<line x1="{L}" x2="{W-R}" y1="{y(v):.1f}" y2="{y(v):.1f}" class="grid"/>'
                     f'<text x="{W-R+6}" y="{y(v)+4:.1f}" class="ax">{fmt.format(v)}</text>')
    if base:
        parts.append(f'<line x1="{L}" x2="{W-R}" y1="{y(base):.1f}" y2="{y(base):.1f}" class="base"/>')
    parts.append(f'<path d="{path}" fill="none" stroke="{stroke}" stroke-width="2" '
                 f'stroke-linejoin="round" stroke-linecap="round"/>')
    parts.append(f'<circle cx="{x(n-1):.1f}" cy="{y(last):.1f}" r="4" fill="{stroke}" '
                 f'stroke="var(--card)" stroke-width="2"/>')
    # 時間刻度：頭、中、尾
    for i in (0, n // 2, n - 1):
        anchor = "start" if i == 0 else ("end" if i == n - 1 else "middle")
        parts.append(f'<text x="{x(i):.1f}" y="{H-5}" text-anchor="{anchor}" class="ax">'
                     f'{pts[i][0].strftime(time_fmt)}</text>')
    data = [[pts[i][0].strftime(time_fmt), round(v, 2)] for i, (_, v) in enumerate(pts)]
    parts.append(f'<g class="hover"><line class="cross" y1="{T}" y2="{H-B}"/>'
                 f'<circle class="dot" r="5"/></g>')
    parts.append(f'<rect x="{L}" y="0" width="{W-L-R}" height="{H}" fill="transparent" class="hit" '
                 f'data-pts=\'{json.dumps(data)}\' data-lo="{lo}" data-hi="{hi}" '
                 f'data-geo="{L},{R},{T},{B},{W},{H}"/>')
    parts.append("</svg>")
    return "".join(parts)


# ---------------------------------------------------------------- HTML
def e(s):
    return html.escape(str(s if s is not None else ""))


def chg_html(chg, pct, fmt="{:,.2f}"):
    if chg is None:
        return ""
    if chg > 0:
        return f'<span class="up">▲ {fmt.format(chg)}（+{pct:.2f}%）</span>'
    if chg < 0:
        return f'<span class="down">▼ {fmt.format(abs(chg))}（{pct:.2f}%）</span>'
    return f'<span class="flat">— 0（0.00%）</span>'


def err_box(what, d):
    return f'<p class="warn">⚠ {e(what)}今天沒抓到：{e(d.get("error"))}</p>'


def section_trump(d):
    h = ['<section><h2>川普 Truth Social 發文</h2>']
    if "error" in d:
        h.append(err_box("川普發文", d))
    elif not d["posts"]:
        h.append('<p class="muted">過去 24 小時沒有新發文。</p>')
    else:
        h.append(f'<p class="muted">過去約 24 小時共 {d["total"]} 則（翻譯為機器翻譯，僅供參考）</p>')
        for p in d["posts"]:
            text = p["text"] or "（只有圖片、影片或連結）"
            h.append('<article class="post">')
            h.append(f'<div class="meta">{p["time"].strftime("%m/%d %H:%M")}'
                     f'{" ・ <a href=\"" + e(p["link"]) + "\" target=\"_blank\" rel=\"noopener\">原文</a>" if p["link"] else ""}</div>')
            zh = p.get("zh") or ""
            if len(zh) > 110:  # 長文先顯示開頭，點開看全文，手機才不會太長
                h.append(f'<details class="long"><summary><span class="zh">{e(zh[:100])}…</span>'
                         f'<span class="more">展開全文</span></summary><p class="zh">{e(zh)}</p>'
                         f'<p class="en">{e(text)}</p></details>')
            elif zh:
                h.append(f'<p class="zh">{e(zh)}</p><details><summary>英文原文</summary>'
                         f'<p class="en">{e(text)}</p></details>')
            else:
                h.append(f'<p class="en">{e(text)}</p>')
            h.append("</article>")
    h.append('<p class="src">來源：trumpstruth.org（Truth Social 發文存檔）</p></section>')
    return "".join(h)


def section_news(d):
    h = ['<section><h2>財經新聞</h2>']
    if "error" in d:
        h.append(err_box("財經新聞", d))
    else:
        for g, items in d["groups"].items():
            if not items:
                continue
            h.append(f"<h3>{e(g)}</h3><ul class='news'>")
            for it in items:
                t = it["time"].strftime("%H:%M") if it["time"] else ""
                title = it["title"]
                h.append(f'<li><a href="{e(it["link"])}" target="_blank" rel="noopener">{e(title)}</a>'
                         f'<span class="meta"> {e(t)} ・ {e(it["source"])}</span></li>')
            h.append("</ul>")
        if d.get("errors"):
            h.append(f'<p class="muted">部分來源沒抓到：{e("；".join(d["errors"]))}</p>')
    h.append('<p class="src">來源：鉅亨網、中央社、Google 新聞（經濟日報、工商時報等）</p></section>')
    return "".join(h)


def section_taifex(tx, intra, w):
    h = ['<section><h2>台指期夜盤與權值股</h2>']
    if "error" in tx:
        h.append(err_box("台指期夜盤", tx))
    else:
        n, dday = tx["night"], tx["day"]
        base = dday["settle"] if dday and dday.get("settle") else None
        if "error" not in intra and intra["series"]:
            # 以 Yahoo 盤中資料為主（最即時，涵蓋整段夜盤 15:00–05:00）
            ser = intra["series"]
            vals = [v for _, v in ser]
            base = base or intra.get("prev")
            last = vals[-1]
            chg = last - base if base else None
            h.append('<div class="hero">')
            h.append(f'<div class="label">台指期近月 夜盤最新（{ser[-1][0]:%m/%d %H:%M}）</div>')
            h.append(f'<div class="big">{last:,.0f}</div>')
            if base:
                h.append(f'<div>{chg_html(chg, chg / base * 100, "{:,.0f}")} <span class="muted">對日盤結算 {base:,.0f}</span></div>')
            h.append(f'<div class="muted">夜盤最高 {max(vals):,.0f}　最低 {min(vals):,.0f}</div></div>')
        elif n:
            chg = n["close"] - base if base else n["chg"]
            pct = (chg / base * 100) if base else 0
            h.append('<div class="hero">')
            h.append(f'<div class="label">台指期近月（{e(n["month"])}）夜盤收盤（期交所，交易日 {e(n.get("trade_date"))}）</div>')
            h.append(f'<div class="big">{n["close"]:,.0f}</div>')
            h.append(f'<div>{chg_html(chg, pct, "{:,.0f}")}</div>')
            h.append(f'<div class="muted">開 {n["open"]:,.0f}　高 {n["high"]:,.0f}　低 {n["low"]:,.0f}'
                     f'　量 {n["volume"]:,.0f} 口</div></div>')
        else:
            h.append('<p class="muted">尚未取得最新夜盤資料。</p>')
        if "error" not in intra:
            h.append("<h3>夜盤走勢</h3>")
            h.append(svg_line(intra["series"], base or intra.get("prev")))
            h.append('<p class="muted">虛線＝日盤結算價。</p>')
        else:
            log.append("[tx_intraday] 改用日線走勢")
        if tx["hist"]:
            h.append("<h3>台指期近月：近期日盤收盤</h3>")
            h.append(svg_line(tx["hist"], time_fmt="%m/%d"))

    # 權值股
    h.append("<h3>權值股（前一交易日收盤）</h3>")
    if "error" in w:
        h.append(err_box("權值股", w))
    else:
        h.append('<p class="muted">台股個股晚上不交易，以下是昨天收盤；夜間方向請看上方台指期夜盤與台積電 ADR。</p>')
        if w.get("twii"):
            t = w["twii"]
            h.append(f'<p><b>加權指數</b> {t["price"]:,.2f} {chg_html(t["chg"], t["pct"])}</p>')
        h.append('<div class="grid2">')
        for r in w["rows"]:
            h.append(f'<div class="card"><div class="name">{e(r["name"])} <span class="muted">{e(r["symbol"][:4])}</span></div>'
                     f'<div class="px">{r["price"]:,.1f}</div><div>{chg_html(r["chg"], r["pct"])}</div>'
                     f'{svg_line(r["series"], time_fmt="%m/%d", fmt="{:,.0f}", height=130, width=240)}</div>')
        h.append("</div>")
        a = w.get("adr")
        if a:
            tsm = a["tsm"]
            h.append(f'<p><b>台積電 ADR（TSM）</b> US${tsm["price"]:,.2f} {chg_html(tsm["chg"], tsm["pct"])}')
            if "equiv" in a:
                prem = a["premium"]
                h.append(f'<br><span class="muted">換算台股每股約 {a["equiv"]:,.0f} 元'
                         f'（匯率 {a["fx"]:.2f}），ADR 溢價 {prem:+.1f}%</span>')
            h.append("</p>")
        if w.get("errors"):
            h.append(f'<p class="muted">部分沒抓到：{e("；".join(w["errors"]))}</p>')
    h.append('<p class="src">來源：臺灣期貨交易所、Yahoo Finance</p></section>')
    return "".join(h)


def section_us(d):
    h = ['<section><h2>美股表現</h2>']
    if "error" in d:
        h.append(err_box("美股", d))
    else:
        h.append('<div class="grid2">')
        for r in d["indices"]:
            fmt = "{:,.0f}"
            intraday = len(r["series"]) > 30
            h.append(f'<div class="card"><div class="name">{e(r["name"])}</div>'
                     f'<div class="px">{r["price"]:,.2f}</div><div>{chg_html(r["chg"], r["pct"])}</div>'
                     f'{svg_line(r["series"], r["prev"] if intraday else None, fmt=fmt, time_fmt="%H:%M" if intraday else "%m/%d", height=130, width=240)}'
                     f'</div>')
        h.append("</div>")
        h.append('<p class="muted">走勢為最近一個交易日（台灣時間），虛線＝前一日收盤。</p>')
        if d["stocks"]:
            h.append("<h3>重點個股</h3><table><tr><th>股票</th><th>收盤</th><th>漲跌</th></tr>")
            for r in d["stocks"]:
                h.append(f'<tr><td>{e(r["name"])}</td><td>{r["price"]:,.2f}</td><td>{chg_html(r["chg"], r["pct"])}</td></tr>')
            h.append("</table>")
    h.append('<p class="src">來源：Yahoo Finance</p></section>')
    return "".join(h)


CSS = """
:root{--bg:#f6f7f9;--card:#fff;--ink:#1d2330;--muted:#6b7280;--line:#e5e7eb;--up:#d1242f;--down:#1a7f37;--accent:#2563eb}
@media (prefers-color-scheme:dark){:root{--bg:#0f1218;--card:#181c24;--ink:#e6e8ec;--muted:#9aa3b2;--line:#2a303b;--up:#ff6b6b;--down:#4ac26b;--accent:#7aa2ff}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.6 -apple-system,"PingFang TC","Noto Sans TC","Microsoft JhengHei",sans-serif}
main{max-width:760px;margin:auto;padding:12px}
header{padding:16px 4px 4px}h1{font-size:1.4rem;margin:0}
nav{display:flex;gap:6px;flex-wrap:wrap;margin:10px 0}nav a{background:var(--card);border:1px solid var(--line);border-radius:999px;padding:4px 12px;color:var(--ink);text-decoration:none;font-size:.9rem}
section{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:14px 16px;margin:14px 0}
h2{font-size:1.15rem;margin:0 0 8px}h3{font-size:1rem;margin:16px 0 6px}
a{color:var(--accent)}.muted,.meta,.src{color:var(--muted);font-size:.85rem}.src{margin-top:12px;border-top:1px solid var(--line);padding-top:6px}
.up{color:var(--up);font-weight:600}.down{color:var(--down);font-weight:600}.flat{color:var(--muted)}
.warn{background:#fff4e5;color:#8a4b00;padding:8px 10px;border-radius:8px}
@media (prefers-color-scheme:dark){.warn{background:#3a2a10;color:#ffcf8a}}
.post{border-left:3px solid var(--line);padding:4px 0 4px 10px;margin:10px 0}.post p{margin:4px 0;white-space:pre-wrap}.en{color:var(--muted);font-size:.9rem}
details summary{cursor:pointer;color:var(--muted);font-size:.85rem}details.long summary{list-style:none;color:var(--ink);font-size:1rem}details.long summary::-webkit-details-marker{display:none}details.long[open] summary{display:none}.more{color:var(--accent);font-size:.85rem;margin-left:6px}.en{white-space:pre-wrap}
ul.news{padding-left:18px;margin:4px 0}ul.news li{margin:6px 0}ul.news a{color:var(--ink);text-decoration:none}ul.news a:hover{text-decoration:underline}
.hero .big{font-size:2.2rem;font-weight:700;line-height:1.2}.hero .label{color:var(--muted)}
.grid2{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:8px}
.card{border:1px solid var(--line);border-radius:10px;padding:8px 10px}.card .name{font-weight:600}.card .px{font-size:1.25rem;font-weight:700}.card{font-size:.9rem}
svg.chart{width:100%;height:auto;display:block;margin-top:4px;touch-action:pan-y}
svg .grid{stroke:var(--line);stroke-width:1}svg .base{stroke:var(--muted);stroke-dasharray:4 4;stroke-width:1}
svg .ax{fill:var(--muted);font-size:12px}svg .hover{display:none}svg .cross{stroke:var(--muted);stroke-width:1}svg .dot{fill:var(--ink);stroke:var(--card);stroke-width:2}
#tip{position:fixed;pointer-events:none;background:var(--ink);color:var(--card);padding:3px 8px;border-radius:6px;font-size:.8rem;display:none;z-index:9}
table{border-collapse:collapse;width:100%}td,th{padding:6px 4px;border-bottom:1px solid var(--line);text-align:left}th{color:var(--muted);font-weight:500;font-size:.85rem}
.headline{font-size:1.05rem;font-weight:600;margin:4px 0}.summary ul{padding-left:18px;margin:4px 0}.summary li{margin:4px 0}
.opt{margin:6px 0 4px}.optrow{display:grid;grid-template-columns:6.5em 1fr 6.5em;align-items:center;gap:8px;margin-top:8px}
.optrow.big .optname,.optrow.big .optval{font-weight:700;font-size:1.05rem}.optbar{height:10px;background:var(--line);border-radius:5px;overflow:hidden;position:relative}
.optbar:after{content:"";position:absolute;left:50%;top:0;bottom:0;width:2px;background:var(--card)}
.optbar i{display:block;height:100%;border-radius:5px}.optbar i.pos{background:var(--up)}.optbar i.neg{background:var(--down)}.optbar i.mid{background:var(--muted)}
.optval{text-align:right;font-variant-numeric:tabular-nums}.optwhy{color:var(--muted);font-size:.85rem;margin:2px 0 0}
details.report{background:var(--card);border:1px solid var(--line);border-radius:12px;margin:14px 0;padding:0 10px}
details.report>summary{list-style:none;cursor:pointer;padding:14px 6px;display:flex;justify-content:space-between;align-items:center;font-size:1.15rem;color:var(--ink)}
details.report>summary::-webkit-details-marker{display:none}details.report>summary .rt{font-weight:700}
details.report>summary:after{content:"▸";color:var(--muted);margin-left:8px}details.report[open]>summary:after{content:"▾"}
details.report section{border-color:var(--line);margin:10px 0}details.report .summary{border:2px solid var(--accent)}
.fcday{border:1px solid var(--line);border-radius:10px;padding:10px 12px;margin:10px 0}.fcday.now{border:2px solid var(--accent)}
.fchead{display:flex;justify-content:space-between;gap:8px;font-weight:700;font-size:1.05rem}
.fcbar{display:flex;gap:2px;height:12px;border-radius:6px;overflow:hidden;margin:8px 0 4px}.fcbar i{display:block}
.fcbar .u{background:var(--up)}.fcbar .f{background:var(--muted)}.fcbar .d{background:var(--down)}
.fcleg{display:flex;justify-content:space-between;font-size:.9rem;font-variant-numeric:tabular-nums}
.fcday p{margin:6px 0}.fcday ul{padding-left:18px;margin:2px 0 6px}.fcday li{margin:3px 0}
table.vs td,table.vs th{font-size:.9rem}table.vs tr.big td{font-weight:700}
footer{color:var(--muted);font-size:.8rem;text-align:center;padding:16px}
"""

JS = """
const mkEl=(t,c,txt)=>{const x=document.createElement(t);if(c)x.className=c;if(txt!=null)x.textContent=txt;return x};
const DIR={up:'漲',flat:'盤整',down:'跌'};
function renderForecast(box,fc,results,today){box.innerHTML='';
 fc.forEach(f=>{const r=(results||[]).find(x=>x.horizon===f.horizon),target=r?r.target:f.target;
  const d=new Date(target+'T00:00:00'),best=['up','flat','down'].reduce((a,b)=>f[b]>f[a]?b:a);
  const c=mkEl('div','fcday'+(target===today?' now':''));
  const hd=mkEl('div','fchead');hd.append(mkEl('span',null,(d.getMonth()+1)+'/'+d.getDate()+'（'+'日一二三四五六'[d.getDay()]+'）'+(target===today?'今天':'')),
   mkEl('span',best,'最可能：'+DIR[best]));
  const bar=mkEl('div','fcbar');[['u',f.up],['f',f.flat],['d',f.down]].forEach(([k,v])=>{const i=mkEl('i',k);i.style.width=v+'%';bar.appendChild(i)});
  const lg=mkEl('div','fcleg');lg.append(mkEl('span','up','漲 '+f.up+'%'),mkEl('span','flat','盤整 '+f.flat+'%'),mkEl('span','down','跌 '+f.down+'%'));
  c.append(hd,bar,lg,mkEl('p',null,'預估收盤：'+f.low.toLocaleString()+'～'+f.high.toLocaleString()+' 點'));
  if(r)c.appendChild(mkEl('p',null,'結果：收 '+r.close.toLocaleString()+' 點，'+(r.pct>0?'+':'')+r.pct.toFixed(2)+'%（'+DIR[r.actual]+'）。方向'+(r.hit?'猜中 ✓':'猜錯 ✗')+'，'+(r.in_range?'落在區間內 ✓':'超出區間 ✗')));
  [['理由',f.reasons],['什麼情況會失準',f.risks]].forEach(([t,a])=>{if(!(a||[]).length)return;
   c.appendChild(mkEl('div','muted',t));const ul=mkEl('ul');a.forEach(x=>ul.appendChild(mkEl('li',null,x)));c.appendChild(ul)});
  box.appendChild(c);});}
document.querySelectorAll('.fc').forEach(b=>{const d=JSON.parse(b.dataset.fc);renderForecast(b,d.forecasts,d.results,d.today)});
document.querySelectorAll('.summary').forEach(sec=>{let tries=0;
 const $=c=>sec.querySelector(c);
 const mk=(t,c,txt)=>{const x=document.createElement(t);if(c)x.className=c;if(txt!=null)x.textContent=txt;return x};
 const load=async()=>{tries++;
  try{const r=await fetch(sec.dataset.src+'?t='+Date.now(),{cache:'no-store'});
   if(!r.ok)throw 0;const d=await r.json();
   $('.sum-time').textContent=d.generated_at?'（'+d.generated_at+' 整理）':'';
   $('.sum-head').textContent=d.headline||'';
   const body=$('.sum-body');body.innerHTML='';const top=$('.sum-top');top.innerHTML='';
   const o=d.optimism;if(o&&o.market){
    const row=(m,big)=>{const r=mk('div','optrow'+(big?' big':''));
     const bar=mk('div','optbar'),f=mk('i',m.score>=60?'pos':(m.score<=40?'neg':'mid'));f.style.width=Math.max(2,Math.min(100,m.score))+'%';bar.appendChild(f);
     r.append(mk('div','optname',m.name||'台股大盤'),bar,mk('div','optval',m.score+'　'+(m.label||'')));top.appendChild(r);
     if(m.reason)top.appendChild(mk('div','optwhy',m.reason));};
    top.appendChild(mk('h3',null,'樂觀指數（0～100，50＝中性）'));
    row(Object.assign({name:'台股大盤'},o.market),true);(o.sectors||[]).forEach(x=>row(x,false));
    if(!(o.sectors||[]).length)top.appendChild(mk('div','optwhy','今天沒有特別突出的類股。'));}
   if(d.forecasts){top.appendChild(mk('h3',null,'接下來兩個交易日'));
    top.appendChild(mk('div','optwhy','漲跌是跟前一個交易日收盤比，±0.5% 內算盤整。預估收盤的區間，目標是約八成機率收在裡面。'));
    const fb=mk('div');top.appendChild(fb);renderForecast(fb,d.forecasts,[],null);
    fetch(sec.dataset.src.replace(/summary\\/.*$/,'data/forecast-log.json')+'?t='+Date.now(),{cache:'no-store'}).then(r=>r.ok?r.json():null)
     .then(l=>{if(l)renderForecast(fb,d.forecasts,l.results.filter(x=>x.made_on===d.date),null)}).catch(()=>{});}
   const v=d.vs_morning;if(v&&(v.market||(v.sectors||[]).length)){
    top.appendChild(mk('h3',null,'跟早上樂觀指數比'));const tb=mk('table','vs');
    const tr=mk('tr');['項目','早上預期','實際','結果'].forEach(t=>tr.appendChild(mk('th',null,t)));tb.appendChild(tr);
    const add=(x,big)=>{const r=mk('tr',big?'big':'');
     r.append(mk('td',null,x.name||'台股大盤'),mk('td',null,(x.morning_score!=null?x.morning_score+' ':'')+(x.morning_label||'')),
      mk('td',(x.actual||'').trim().startsWith('-')?'down':'up',x.actual||''),mk('td',null,x.verdict||''));tb.appendChild(r);};
    if(v.market)add(v.market,true);(v.sectors||[]).forEach(x=>add(x,false));top.appendChild(tb);
    if(v.comment)top.appendChild(mk('div','optwhy',v.comment));}
   (d.sections||[]).forEach(s=>{body.appendChild(mk('h3',null,s.title));
    const ul=mk('ul');(s.points||[]).forEach(t=>ul.appendChild(mk('li',null,t)));body.appendChild(ul)});
  }catch(e){if(tries<30)setTimeout(load,90000);}};
 load();});
const tip=document.getElementById('tip');
document.querySelectorAll('rect.hit').forEach(r=>{
 const pts=JSON.parse(r.dataset.pts),lo=+r.dataset.lo,hi=+r.dataset.hi,[L,R,T,B,W,H]=r.dataset.geo.split(',').map(Number);
 const svg=r.ownerSVGElement,g=svg.querySelector('.hover'),ln=g.querySelector('line'),dot=g.querySelector('circle');
 const show=ev=>{const p=ev.touches?ev.touches[0]:ev,b=svg.getBoundingClientRect(),sx=(p.clientX-b.left)*W/b.width;
  let i=Math.round((sx-L)/(W-L-R)*(pts.length-1));i=Math.max(0,Math.min(pts.length-1,i));
  const x=L+(W-L-R)*i/(pts.length-1),y=T+(H-T-B)*(1-(pts[i][1]-lo)/(hi-lo));
  g.style.display='block';ln.setAttribute('x1',x);ln.setAttribute('x2',x);dot.setAttribute('cx',x);dot.setAttribute('cy',y);
  tip.style.display='block';tip.textContent=pts[i][0]+'　'+pts[i][1].toLocaleString();
  tip.style.left=Math.min(p.clientX+10,innerWidth-140)+'px';tip.style.top=(p.clientY-34)+'px';};
 const hide=()=>{g.style.display='none';tip.style.display='none'};
 r.addEventListener('mousemove',show);r.addEventListener('touchmove',show,{passive:true});r.addEventListener('touchstart',show,{passive:true});
 r.addEventListener('mouseleave',hide);r.addEventListener('touchend',()=>setTimeout(hide,1500));
});
"""

MODES = {  # 代號: (標題, 預計重點時間, 摘要檔後綴)
    "morning": ("早報", "7:50", ""),
    "midday": ("盤中報告", "10:35", "-midday"),
    "noon": ("走勢預測", "12:10", "-noon"),
    "close": ("收盤總結", "15:35", "-close"),
}


def summary_box(mode, date_str, prefix=""):
    title, t, suf = MODES[mode]
    return (f'<section class="summary" data-src="{prefix}summary/{date_str}{suf}.json"><h2>重點 <span class="muted sum-time"></span></h2>'
            f'<div class="sum-top"></div><p class="sum-head headline"><span class="muted" style="font-weight:400">'
            f'重點約 {t} 由 Claude 整理好，網頁開著會自動更新。</span></p><div class="sum-body"></div>'
            f'<p class="src">由 Claude 依下方資料整理，僅供參考，不構成投資建議。</p></section>')


def build_page(date_str, prefix=""):
    """把今天已產生的各份報告組成一頁：最新的在最上面並展開。"""
    parts_dir = DOCS / "parts" / date_str
    blocks = []
    for mode in ("close", "noon", "midday", "morning"):
        f = parts_dir / f"{mode}.html"
        if not f.exists():
            continue
        meta = json.loads((parts_dir / f"{mode}.json").read_text(encoding="utf-8"))
        title = MODES[mode][0]
        top = parts_dir / f"{mode}-top.html"
        top_html = top.read_text(encoding="utf-8") if top.exists() else ""
        is_open = " open" if not blocks else ""
        blocks.append(f'<details class="report"{is_open}><summary><span class="rt">{title}</span>'
                      f'<span class="muted">資料 {e(meta["time"])}</span></summary>'
                      f'{top_html}{summary_box(mode, date_str, prefix)}{f.read_text(encoding="utf-8")}</details>')
    d = datetime.strptime(date_str, "%Y-%m-%d")
    wd = "一二三四五六日"[d.weekday()]
    arch_dir = DOCS / "archive"
    links = sorted({p.stem for p in arch_dir.glob("*.html")} | {date_str}, reverse=True)
    ahref = "" if prefix else "archive/"
    arch = "".join(f'<a href="{ahref}{x}.html">{x}</a> ' for x in links[:14])
    return f"""<!DOCTYPE html>
<html lang="zh-Hant-TW"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>財經報告 {d:%Y/%m/%d}</title><style>{CSS}</style></head>
<body><main>
<header><h1>每日財經報告</h1>
<div class="muted">{d:%Y 年 %m 月 %d 日}（週{wd}）・ 更新 {NOW:%H:%M}（台北）</div></header>
{"".join(blocks)}
<footer>自動產生，資料僅供參考，不構成投資建議。<br>過去報告：{arch}</footer>
</main><div id="tip"></div><script>{JS}</script></body></html>"""


def _slim(x):
    """轉成給 Claude 讀的精簡 JSON：走勢只留起點、高低與最後一點。"""
    if isinstance(x, dict):
        out = {}
        for k, v in x.items():
            if k == "series" and isinstance(v, list) and v:
                vals = [p[1] for p in v]
                out["trend"] = {"first": [str(v[0][0]), vals[0]], "last": [str(v[-1][0]), vals[-1]],
                                "high": max(vals), "low": min(vals), "points": len(v)}
            elif k == "hist" and isinstance(v, list):
                out[k] = [[str(t)[:10], c] for t, c in v]
            else:
                out[k] = _slim(v)
        return out
    if isinstance(x, list):
        return [_slim(i) for i in x]
    if isinstance(x, datetime):
        return x.strftime("%Y-%m-%d %H:%M")
    if isinstance(x, float):
        return round(x, 2)
    return x



def export_data(today, mode, data):
    data = {"date": today, "mode": mode, "generated_at": NOW.strftime("%Y-%m-%d %H:%M"),
            "timezone": "Asia/Taipei", **data, "log": log}
    d = DOCS / "data"
    d.mkdir(parents=True, exist_ok=True)
    txt = json.dumps(_slim(data), ensure_ascii=False, indent=1)
    name = "latest" if mode == "morning" else f"latest-{mode}"
    (d / f"{name}.json").write_text(txt, encoding="utf-8")
    suf = "" if mode == "morning" else f"-{mode}"
    (d / f"{today}{suf}.json").write_text(txt, encoding="utf-8")


def detect_mode():
    m = os.environ.get("REPORT_MODE", "").strip()
    if m in MODES:
        return m
    if NOW.hour < 9:
        return "morning"
    if NOW.strftime("%H:%M") < "11:45":
        return "midday"
    if NOW.strftime("%H:%M") < "13:30":
        return "noon"
    return "close"


def main():
    today = NOW.strftime("%Y-%m-%d")
    mode = detect_mode()
    print(f"模式：{mode}")
    closed = market_closed_today()
    if closed and os.environ.get("FORCE") != "1":
        d = DOCS / "data"
        d.mkdir(parents=True, exist_ok=True)
        (d / "market-closed.json").write_text(
            json.dumps({"date": today, "reason": closed}, ensure_ascii=False), encoding="utf-8")
        print(f"今天{closed}，不產生報告")
        return 0

    if mode == "noon" and (DOCS / "summary" / f"{today}-noon.json").exists():
        print("今天的走勢預測已經寫好，保留當時的資料，不重新產生")
        return 0

    top_part = ""  # 放在「重點」上方的區塊
    if mode == "morning":
        trump, news, tx = fetch_trump(), fetch_news(), fetch_taifex()
        intra, weights, us = fetch_tx_intraday(), fetch_weights(), fetch_us()
        top_part = forecast.section_previous(*update_forecast_scores(), today)
        html_part = (section_trump(trump) + section_news(news) +
                     section_taifex(tx, intra, weights) + section_us(us))
        inputs = fetch_score_inputs(tx, intra, weights)
        scores = {"market": compute_market_score(inputs, weights, us), "sector_data": fetch_sectors(inputs),
                  "note": "分數＝歷史上類似的早上，當天收盤上漲的比例×100，50 中性，上下限 5～95。大盤看台指期夜盤、"
                          "期貨與現貨價差、夜盤收盤後的美股期貨；類股再加上相關美股/商品平均漲跌。"
                          "漲跌幅都除以近 20 日大盤波動（volatility）。points 是各因素大約推升或拉低幾分"}
        data = {"optimism": scores, "trump": trump, "tw_news": news, "taifex": tx,
                "tx_intraday": intra, "tw_weights": weights, "us": us}
        blocks = (trump, news, tx, weights, us)
    else:
        m = fetch_tw_market()
        if "error" in m and "休市" in m["error"] and os.environ.get("FORCE") != "1":
            print("加權指數沒有今天的資料，判斷為休市，不產生報告")
            return 0
        sectors = fetch_tw_sectors()
        intra = fetch_tx_intraday()
        inst = fetch_institutional() if mode == "close" else None
        news = fetch_news(hours={"midday": 4, "noon": 6, "close": 7}[mode])
        html_part = section_tw_live(m, sectors, mode, inst) + section_tx_day(intra) + section_news(news)
        data = {"morning_optimism": load_morning_optimism(), "tw_market": m, "tw_sectors": sectors,
                "tx_intraday": intra, "tw_news": news}
        if inst is not None:
            data["institutional"] = inst
        if mode == "close":
            _, results = update_forecast_scores(m["twii"]["price"] if "error" not in m else None)
            data["forecast_results"] = {"today": [r for r in results if r["target"] == today],
                                        "stats": forecast.stats(results)}
            html_part = forecast.section_record(results, today) + html_part
        if mode == "noon":
            _, results = update_forecast_scores()
            live, base = fetch_global_live(), fetch_forecast_base(m)
            data.update(forecast_base=base, global_live=live, institutional_recent=fetch_institutional_recent(base),
                        taifex=fetch_taifex(), trump=fetch_trump(hours=12),
                        forecast_results={"recent": results[-10:], "stats": forecast.stats(results)})
            html_part = forecast.section_record(results) + section_global_live(live) + html_part
        blocks = (m, sectors, news)

    parts = DOCS / "parts" / today
    parts.mkdir(parents=True, exist_ok=True)
    (parts / f"{mode}.html").write_text(html_part, encoding="utf-8")
    if top_part:
        (parts / f"{mode}-top.html").write_text(top_part, encoding="utf-8")
    (parts / f"{mode}.json").write_text(json.dumps({"time": NOW.strftime("%H:%M")}), encoding="utf-8")
    export_data(today, mode, data)

    arch_dir = DOCS / "archive"
    arch_dir.mkdir(parents=True, exist_ok=True)
    (DOCS / "index.html").write_text(build_page(today), encoding="utf-8")
    (arch_dir / f"{today}.html").write_text(build_page(today, prefix="../"), encoding="utf-8")
    (DOCS / ".nojekyll").write_text("")

    print("\n".join(log) if log else "所有來源都成功")
    ok = sum("error" not in b for b in blocks)
    print(f"成功 {ok}/{len(blocks)} 個區塊")
    return 0


if __name__ == "__main__":
    sys.exit(main())
