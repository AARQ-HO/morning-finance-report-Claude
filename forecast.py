"""中午「走勢預測」的計算、檢查、對答案與命中率（不連網，資料由 generate.py 傳入）。

預測由 Claude 寫在 docs/summary/<date>-noon.json，寫好後不再修改；
收盤後把實際結果記在 docs/data/forecast-log.json。

檢查預測檔格式：python forecast.py docs/summary/<date>-noon.json
"""
from __future__ import annotations

import html
import json
import sys
from datetime import date
from pathlib import Path

FLAT = 0.5          # 當天漲跌在 ±0.5% 內算「盤整」
COVERAGE = 80       # 點數區間的目標：約八成機率收在區間內
DIRS = {"up": "漲", "flat": "盤整", "down": "跌"}
DOCS = Path(__file__).parent / "docs"


def direction(pct: float) -> str:
    return "up" if pct > FLAT else ("down" if pct < -FLAT else "flat")


def call(f: dict) -> str:
    """機率最高的方向，就是這次預測的答案。"""
    return max(DIRS, key=lambda k: f[k])


# ---------------------------------------------------------------- 統計基準
def _quantile(vals, q):
    s = sorted(vals)
    i = (len(s) - 1) * q
    lo = int(i)
    hi = min(lo + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (i - lo)


def _share(pcts):
    n = len(pcts)
    return {k: round(sum(direction(p) == k for p in pcts) / n * 100) for k in DIRS}


BUCKETS = [(-99, -2), (-2, -1), (-1, -0.3), (-0.3, 0.3), (0.3, 1), (1, 2), (2, 99)]


def base_forecast(closes: list[float], now_price: float, targets: list[str]) -> dict:
    """用歷史波動算出機率與區間的起點，給 Claude 依盤勢與新聞調整。

    closes 是今天以前的每日收盤。波動率用指數加權（近期權重高），今天到中午的漲跌也算進去。
    """
    rets = [(b / a - 1) * 100 for a, b in zip(closes, closes[1:])]
    warm = 40
    if len(rets) < warm + 60:
        raise RuntimeError(f"歷史資料只有 {len(rets)} 天，不足以計算")
    var = sum(r * r for r in rets[:warm]) / warm
    sigmas = {}  # 第 i 天開盤前估計的波動率
    for i in range(warm, len(rets)):
        sigmas[i] = var ** 0.5
        var = 0.94 * var + 0.06 * rets[i] ** 2
    today = (now_price / closes[-1] - 1) * 100
    sigma = (0.94 * var + 0.06 * today ** 2) ** 0.5

    daily = [rets[i] / s * sigma for i, s in sigmas.items()]  # 換算成目前波動率下的漲跌
    probs = _share(daily)
    probs["flat"] = 100 - probs["up"] - probs["down"]
    out = []
    for h, target in enumerate(targets, 1):
        z = [(closes[i + h] / closes[i] - 1) * 100 / (s * h ** 0.5)
             for i, s in sigmas.items() if i + h < len(closes)]
        scale = sigma * (h + 0.2) ** 0.5  # 0.2：中午到今天收盤也還會動
        tail = (100 - COVERAGE) / 200
        out.append({"horizon": h, "target": target, **probs,
                    "low": round(now_price * (1 + _quantile(z, tail) * scale / 100), -1),
                    "high": round(now_price * (1 + _quantile(z, 1 - tail) * scale / 100), -1)})

    lo, hi = next(b for b in BUCKETS if b[0] <= today < b[1])
    bucket = f"{hi}% 以下" if lo == -99 else (f"{lo}% 以上" if hi == 99 else f"{lo}%～{hi}%")
    similar = {"today_pct": today, "bucket": bucket, "days": 0}
    idx = [i for i, r in enumerate(rets) if lo <= r < hi and i + 2 < len(rets)]
    if idx:
        similar["days"] = len(idx)
        for h in (1, 2):
            after = [rets[i + h] for i in idx]
            similar[f"day{h}"] = {**_share(after), "avg_pct": sum(after) / len(after)}
    return {"now_price": now_price, "daily_sigma_pct": sigma, "history_days": len(rets),
            "forecasts": out, "similar_days": similar}


# ---------------------------------------------------------------- 讀取與檢查
def problems(d: dict) -> list[str]:
    """回傳預測檔的問題清單；空的表示沒問題。"""
    try:
        bad = []
        made = date.fromisoformat(d["date"])
        if not "11:30" <= d["generated_at"] <= "13:30":
            bad.append("generated_at 要在 11:30～13:30（收盤後才寫就不算預測）")
        fs = d["forecasts"]
        if [f["horizon"] for f in fs] != [1, 2]:
            bad.append("forecasts 要剛好兩筆，horizon 依序是 1、2")
        prev = made
        for f in fs:
            who = f"horizon {f['horizon']}"
            t = date.fromisoformat(f["target"])
            if t <= prev:
                bad.append(f"{who}：target 日期順序不對")
            prev = t
            ps = [f[k] for k in DIRS]
            if sum(ps) != 100 or min(ps) < 0:
                bad.append(f"{who}：漲、盤整、跌的機率加起來要等於 100")
            if ps.count(max(ps)) > 1:
                bad.append(f"{who}：最高機率不能平手，要選出一個方向")
            if not 0 < f["low"] < f["high"]:
                bad.append(f"{who}：low 要小於 high")
            if not f.get("reasons") or not f.get("risks"):
                bad.append(f"{who}：reasons 和 risks 都要寫")
        return bad
    except (KeyError, TypeError, ValueError, AttributeError) as ex:
        return [f"格式錯誤：{type(ex).__name__} {ex}"]


def load_forecasts(log: list[str] | None = None) -> list[dict]:
    """所有格式正確的預測，由舊到新。"""
    out = []
    for p in sorted((DOCS / "summary").glob("*-noon.json")):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except ValueError as ex:
            bad = [str(ex)]
        else:
            bad = problems(d)
        if bad:
            if log is not None:
                log.append(f"[forecast] 略過 {p.name}：{'；'.join(bad)}")
        else:
            out.append(d)
    return out


def load_results() -> list[dict]:
    p = DOCS / "data" / "forecast-log.json"
    return json.loads(p.read_text(encoding="utf-8"))["results"] if p.exists() else []


# ---------------------------------------------------------------- 對答案
def pending_since(forecasts, results) -> date | None:
    """還沒對完答案的最早一份預測日期。"""
    done = {(r["made_on"], r["horizon"]) for r in results}
    days = [d["date"] for d in forecasts for f in d["forecasts"] if (d["date"], f["horizon"]) not in done]
    return date.fromisoformat(min(days)) if days else None


def score(forecasts, results, closes: dict) -> list[dict]:
    """closes：{日期: 官方收盤}，要包含預測當天起的每個交易日。已對過的結果不重算。

    以「預測日之後第 N 個實際交易日」對答案，所以臨時休市（例如颱風）會自動順延。
    """
    done = {(r["made_on"], r["horizon"]): r for r in results}
    days = sorted(closes)
    for d in forecasts:
        made = date.fromisoformat(d["date"])
        if made not in closes:
            continue
        for f in d["forecasts"]:
            key = (d["date"], f["horizon"])
            i = days.index(made) + f["horizon"]
            if key in done or i >= len(days):
                continue
            close, prev = closes[days[i]], closes[days[i - 1]]
            pct = (close / prev - 1) * 100
            done[key] = {"made_on": d["date"], "horizon": f["horizon"], "target": days[i].isoformat(),
                         "call": call(f), "prob": f[call(f)], "low": f["low"], "high": f["high"],
                         "close": round(close, 2), "pct": round(pct, 2), "actual": direction(pct),
                         "hit": call(f) == direction(pct), "in_range": f["low"] <= close <= f["high"],
                         "always_up_hit": direction(pct) == "up"}
    return [done[k] for k in sorted(done)]


def stats(results) -> dict:
    out = {}
    for name, rs in (("all", results), ("day1", [r for r in results if r["horizon"] == 1]),
                     ("day2", [r for r in results if r["horizon"] == 2])):
        out[name] = {"n": len(rs), **{k: sum(r[k] for r in rs) for k in ("hit", "in_range", "always_up_hit")}}
    return out


def save_results(results):
    p = DOCS / "data" / "forecast-log.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"stats": stats(results), "results": results}, ensure_ascii=False, indent=1),
                 encoding="utf-8")


# ---------------------------------------------------------------- 網頁區塊
def md(iso: str) -> str:
    d = date.fromisoformat(iso)
    return f"{d.month}/{d.day}（{'一二三四五六日'[d.weekday()]}）"


def _embed(d, results, today):
    data = {"forecasts": d["forecasts"], "today": today,
            "results": [r for r in results if r["made_on"] == d["date"]]}
    return f'<div class="fc" data-fc="{html.escape(json.dumps(data, ensure_ascii=False))}"></div>'


def section_previous(forecasts, results, today: str) -> str:
    """早報最上方：先列出之前對今天的預測，展開可看最近兩次中午的完整預測與結果。"""
    recent = [d for d in forecasts if d["date"] < today][-2:][::-1]
    if not recent:
        return ""
    h = ["<section><h2>之前中午怎麼預測今天</h2>"]
    for d in recent:
        for f in d["forecasts"]:
            if f["target"] == today:
                k = call(f)
                h.append(f'<p><b>{md(d["date"])}中午：</b><span class="{k}">{DIRS[k]} {f[k]}%</span>'
                         f'，預估收盤 {f["low"]:,.0f}～{f["high"]:,.0f} 點</p>')
    h.append(record_line(results) + '<details><summary>展開前兩次的完整預測（原文保留、不修改）</summary>')
    for d in recent:
        h.append(f'<h3>{md(d["date"])}中午的預測</h3><p>{html.escape(d.get("headline", ""))}</p>')
        h.append(_embed(d, results, today))
    h.append("</details></section>")
    return "".join(h)


def _rate(k, n):
    return f"{k}/{n}（{k / n * 100:.0f}%）"


def record_line(results) -> str:
    s = stats(results)["all"]
    if not s["n"]:
        return '<p class="muted">命中率：還沒有預測收盤對過答案。</p>'
    return (f'<p class="muted">累積命中率：方向 {_rate(s["hit"], s["n"])}、區間 {_rate(s["in_range"], s["n"])}；'
            f'如果每天都猜漲是 {_rate(s["always_up_hit"], s["n"])}。</p>')


def section_record(results, today: str | None = None) -> str:
    """命中率與最近的對答案紀錄；給 today 時標題改成今天的對答案。"""
    h = [f'<section><h2>{"走勢預測對答案" if today else "走勢預測命中率"}</h2>']
    if today and not any(r["target"] == today for r in results):
        h.append('<p class="muted">今天沒有要對答案的預測。</p>')
    if not results:
        h.append(record_line(results) + "</section>")
        return "".join(h)
    s = stats(results)
    h.append("<table><tr><th></th><th>方向猜中</th><th>落在區間</th><th>每天都猜漲</th></tr>")
    for key, name in (("all", "全部"), ("day1", "隔天"), ("day2", "後天")):
        x = s[key]
        if x["n"]:
            h.append(f'<tr><td>{name}</td><td>{_rate(x["hit"], x["n"])}</td><td>{_rate(x["in_range"], x["n"])}</td>'
                     f'<td>{_rate(x["always_up_hit"], x["n"])}</td></tr>')
    h.append("</table>")
    if s["all"]["n"] < 20:
        h.append('<p class="muted">次數還少，命中率參考性不高。</p>')
    h.append("<h3>最近的結果</h3><table><tr><th>日期</th><th>哪天預測</th><th>預測</th><th>實際</th><th>方向／區間</th></tr>")
    for r in sorted(results, key=lambda r: (r["target"], r["made_on"]), reverse=True)[:10]:
        cls = {"up": "up", "down": "down", "flat": "flat"}[r["actual"]]
        star = "⭐ " if r["target"] == today else ""
        h.append(f'<tr><td>{star}{md(r["target"])}</td><td>{md(r["made_on"])}</td><td>{DIRS[r["call"]]} {r["prob"]}%</td>'
                 f'<td class="{cls}">{DIRS[r["actual"]]} {r["pct"]:+.2f}%</td>'
                 f'<td>{"✓" if r["hit"] else "✗"}／{"✓" if r["in_range"] else "✗"}</td></tr>')
    h.append(f'</table><p class="muted">當天漲跌在 ±{FLAT}% 內算盤整。機率最高的方向就是預測答案；區間目標是約八成收在裡面。</p></section>')
    return "".join(h)


if __name__ == "__main__":
    found = problems(json.loads(Path(sys.argv[1]).read_text(encoding="utf-8")))
    print("\n".join(found) if found else "格式正確")
    sys.exit(bool(found))
