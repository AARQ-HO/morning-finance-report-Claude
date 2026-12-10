# 重點撰寫說明（給 Claude 排程）

每天平日有三份報告。排程會告訴你是哪一份；沒說的話，依台北時間判斷：9 點前＝早報、9～13 點＝盤中報告、13 點後＝收盤總結（15:30）。

**先檢查休市**：如果 `docs/data/market-closed.json` 的 `date` 是今天，或今天是週六、週日，什麼都不用做，直接結束。

| 報告 | 讀這份資料 | 寫到 | 寫法 |
|---|---|---|---|
| 早報 | `docs/data/latest.json` | `docs/summary/<date>.json` | 下方「早報」 |
| 盤中報告 | `docs/data/latest-midday.json` | `docs/summary/<date>-midday.json` | 下方「盤中與收盤」 |
| 收盤總結 | `docs/data/latest-close.json` | `docs/summary/<date>-close.json` | 下方「盤中與收盤」 |

觸發補抓時加上種類：`gh api -X POST repos/AARQ-HO/morning-finance-report-Claude/actions/workflows/daily.yml/dispatches -f ref=main -f 'inputs[mode]=midday'`（morning / midday / close）。

# 早報

## 流程
1. **一開始就先觸發抓資料**（GitHub 的自動排程常被跳過，不要等它）：記下現在台北時間，執行上面的觸發指令（帶 mode），然後每 1 分鐘 `git pull` 一次，直到該份資料檔的 `date` 是今天、而且 `generated_at` 不早於你觸發前 2 分鐘。最多等 10 分鐘；等不到就用資料檔裡現有的今天資料（若有），都沒有就放棄並回報。
   - 觸發後如果 `docs/data/market-closed.json` 變成今天，表示休市，直接結束。
2. 如果要寫的重點檔已經存在：沒有 `optimism` 欄位，或 data.json 的 `generated_at` 比它新，就整份重寫；否則不用動。
3. 依格式寫重點檔（`<date>` = 資料檔的 `date`）。
4. commit（訊息：`重點 <date> <報告種類>`），`git pull --rebase` 後 push 到 main。網頁會自動在最上方顯示。

## 格式
```json
{
  "date": "2026-12-10",
  "generated_at": "07:46",
  "headline": "一句話總結今天開盤前最重要的事（40 字內）",
  "optimism": {
    "market": {"score": 68, "label": "偏樂觀", "reason": "一兩句說明：夜盤漲多少、費半/台積電 ADR 怎麼走、有無新聞或川普發文讓你調整分數"},
    "sectors": [
      {"name": "AI 伺服器", "score": 78, "label": "偏樂觀", "reason": "輝達、美超微大漲…"},
      {"name": "航運", "score": 32, "label": "偏悲觀", "reason": "…"}
    ]
  },
  "sections": [
    {"title": "大盤", "points": ["美股…", "台指期夜盤…"]},
    {"title": "權值股", "points": ["…"]},
    {"title": "台灣財經新聞", "points": ["…"]},
    {"title": "川普發文", "points": ["…"]}
  ]
}
```

## 樂觀指數（放在網頁重點最上方）
- 分數 0～100，50＝中性。分級：80 以上很樂觀、60～79 偏樂觀、41～59 中性、21～40 偏悲觀、20 以下很悲觀。
- **大盤一定要有**。以 data.json 的 `optimism.market.score` 為基礎（程式依台指期夜盤、費半、那指、台積電 ADR 算出），可依新聞或川普發文的重大利多/利空調整，最多 ±10 分；有調整就在 reason 裡寫出原因和調了幾分。
- **類股只列突出的**：以 `optimism.sector_data.sectors` 為基礎（相關美股/商品漲跌換算），可依新聞調整 ±10。調整後分數 ≥ 62 或 ≤ 38 才列，按分數由高到低排；平淡的不要列。新聞裡有明顯利多/利空但程式沒涵蓋的類股（例如被點名的題材），可以額外列，reason 寫清楚依據。
- label 要跟分數分級一致。reason 一到兩句、白話、引用實際數字。
- 資料不足算不出大盤分數時，score 填 50、label 填「資料不足」並說明。

## 寫法
- 繁體中文、白話、像跟朋友說明。每點一到兩句，每區 2～5 點。
- 順序固定：大盤（美股四大指數、台指期夜盤對日盤結算的漲跌）→ 權值股（台積電 ADR 溢價、昨日表現、有新聞的個股）→ 台灣財經新聞（挑最重要的 3～5 則，合併重複的）→ 川普發文（只講跟市場、關稅、經濟、利率、台灣/中國有關的；都沒有就寫一點「沒有跟市場直接相關的發文」）。
- 數字直接引用 data.json，不要自己編數字；資料有 `error` 的區塊就寫「今天沒抓到」。
- 不給買賣建議。
- 只改 `docs/summary/`，不要動其他檔案。


# 盤中與收盤

不寫樂觀指數，改成**跟早上的樂觀指數比較實際表現**。早上的指數在資料檔的 `morning_optimism`（沒有的話讀 `docs/summary/<date>.json` 的 `optimism`；都沒有就省略 vs_morning，並在重點說明早上沒有指數）。

```json
{
  "date": "2026-12-10",
  "generated_at": "10:36",
  "headline": "一句話：大盤現在怎麼走、跟早上預期比如何（40 字內）",
  "vs_morning": {
    "market": {"morning_score": 77, "morning_label": "偏樂觀", "actual": "+0.85%", "verdict": "符合預期"},
    "sectors": [
      {"name": "記憶體", "morning_score": 95, "morning_label": "很樂觀", "actual": "+3.2%", "verdict": "符合預期"},
      {"name": "電動車", "morning_score": 33, "morning_label": "偏悲觀", "actual": "+1.5%", "verdict": "比預期好"}
    ],
    "comment": "一兩句總評：早上的判斷哪裡準、哪裡失準、可能原因"
  },
  "sections": [
    {"title": "盤勢", "points": ["加權指數…、台指期…、權值股…"]},
    {"title": "強弱類股", "points": ["最強…", "最弱…"]},
    {"title": "新聞", "points": ["盤中重要消息…"]}
  ]
}
```

- `actual` 用資料檔 `tw_market.twii.pct`（大盤）與 `tw_sectors.sectors[].avg_pct`（類股），格式 `+1.23%`。
- `verdict` 只能用：「符合預期」「比預期好」「比預期差」。判斷：早上 ≥60 分預期上漲、≤40 預期下跌、41～59 預期平盤（±0.5% 內）。方向對了就是符合預期；方向相反或幅度差很多就用比預期好/差。
- vs_morning 的類股：列早上有列出的類股，再加上今天實際漲跌超過 ±2% 的類股（早上沒列就用 sector_data 的分數當 morning_score）。
- **收盤總結**（15:30）的 sections 改成：「收盤」（加權指數收盤、權值股）、「三大法人」、「強弱類股」、「新聞」、「明日注意」（明天要留意的事件或數據，1～3 點）。
- **三大法人很重要，一定要分析**：資料檔 `institutional.rows` 有外資、投信、自營商各自的買賣超（元）。寫出各自買超或賣超幾億、合計多少，並解讀（例如外資連續賣超、投信作帳、法人跟大盤漲跌方向是否一致）。如果資料檔的 `institutional` 是 error（證交所還沒公布），每 3 分鐘再觸發一次 mode=close 抓資料，最多再等 15 分鐘；還是沒有才寫「證交所尚未公布」並照常發布。
- 數字只能引用資料檔，不要編。
