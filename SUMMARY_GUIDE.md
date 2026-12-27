# 重點撰寫說明（給 Claude 排程）

每天平日有四份報告。排程會告訴你是哪一份；沒說的話，依台北時間判斷：9 點前＝早報、9 點～11:45＝盤中報告、11:45～13:30＝走勢預測、13:30 後＝收盤總結（15:30）。

**先檢查休市**：如果 `docs/data/market-closed.json` 的 `date` 是今天，或今天是週六、週日，什麼都不用做，直接結束。

| 報告 | 讀這份資料 | 寫到 | 寫法 |
|---|---|---|---|
| 早報 | `docs/data/latest.json` | `docs/summary/<date>.json` | 下方「早報」 |
| 盤中報告 | `docs/data/latest-midday.json` | `docs/summary/<date>-midday.json` | 下方「盤中與收盤」 |
| 走勢預測 | `docs/data/latest-noon.json` | `docs/summary/<date>-noon.json` | 下方「中午走勢預測」 |
| 收盤總結 | `docs/data/latest-close.json` | `docs/summary/<date>-close.json` | 下方「盤中與收盤」 |

觸發補抓時加上種類：`gh api -X POST repos/AARQ-HO/morning-finance-report-Claude/actions/workflows/daily.yml/dispatches -f ref=main -f 'inputs[mode]=midday'`（morning / midday / noon / close）。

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
- **大盤一定要有**。以 data.json 的 `optimism.market.score` 為基礎（程式用 2018 年以來的歷史資料算出，意思是「類似的早上，當天收盤上漲的比例」）。reason 要引用 `components` 裡的因素：台指期夜盤、夜盤收盤後的美股期貨、期貨與現貨價差；費半、那指、台積電 ADR 可以當背景說明，但不要因為它們再加減分，夜盤已經反映了。
- 只有**價格還沒反映**的重大消息才調整，最多 ±10 分，並在 reason 寫出原因和調了幾分。夜盤收盤後（05:00）的消息如果美股期貨已經有反應，也算反映過了。沒有明確理由就不要調整。
- **類股只列突出的**：以 `optimism.sector_data.sectors` 為基礎（大盤氣氛加上相關美股/商品漲跌，比重一樣來自歷史資料），只有價格還沒反映的類股消息才調整，最多 ±10。`points_from_market` 是大盤帶動的分數，`points_from_drivers` 是相關美股/商品帶動的分數；reason 要照實寫是哪個為主。調整後分數 ≥ 62 或 ≤ 38 才列，按分數由高到低排；平淡的不要列。新聞裡有明顯利多/利空但程式沒涵蓋的類股（例如被點名的題材），可以額外列，reason 寫清楚依據。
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
- **走勢預測對答案**：收盤總結的資料檔 `forecast_results.today` 是今天到期的中午預測和實際結果（網頁會自動列表）。有的話，在「收盤」那區加一點，說明猜中或猜錯、最可能的原因；猜錯要直說。沒有就不用寫。
- 數字只能引用資料檔，不要編。


# 中午走勢預測

平日 12:00，預測接下來兩個交易日的加權指數。遇到休市已自動順延，日期以資料檔 `forecast_base.forecasts[].target` 為準。

## 流程
1. 用 `inputs[mode]=noon` 觸發抓資料，等資料檔更新（方法同「早報」流程第 1 步）。休市就結束。
2. 如果 `docs/summary/<date>-noon.json` 已經存在，**不要改它**，直接結束。預測寫好就不能再動，命中率才公平。
3. 超過 13:30 還沒寫好就放棄並回報，收盤後才寫的不算預測。
4. 用 WebSearch 查未來兩個交易日（含中間的休市日與週末）會影響台股的事件，例如美國經濟數據、聯準會、重要財報、政策生效日。
5. 寫預測檔，執行 `python3 forecast.py docs/summary/<date>-noon.json`，顯示「格式正確」才能 commit 和 push（訊息：`重點 <date> 走勢預測`）。

## 怎麼決定機率和區間
- 起點是 `forecast_base.forecasts`：程式用近兩年歷史和目前波動率算出的漲、盤整、跌機率與點數區間。「漲跌」是**當天收盤跟前一個交易日收盤比**，±0.5% 內算盤整。
- 再依這些資料調整：`similar_days`（過去跟今天漲跌幅相近的日子，隔天和後天怎麼走，`days` 太少就別太相信）、今天盤中走勢與類股、`recent_closes` 近期趨勢、`institutional_recent` 法人買賣超、`global_live`（美股期貨、日韓股、匯率、VIX）、新聞、川普發文、查到的事件。
- 每個機率最多調整 15 個百分點，理由裡寫出是什麼讓你調整。沒有明確依據就貼近起點，不要為了看起來有把握而拉高機率。
- 區間目標是**八成**機率收在裡面。中間隔著重大事件或連假可以放寬；不要只因為有信心就縮窄。
- 看 `forecast_results` 的過往命中率與最近錯在哪裡，修正習慣性的偏誤。
- 三個機率用整數、加起來等於 100，最高的不能平手，它就是這次的答案。

## 格式
```json
{
  "date": "2026-12-23",
  "generated_at": "12:08",
  "headline": "一句話說出兩天的方向和最大變數（40 字內，不要說得像保證）",
  "forecasts": [
    {"horizon": 1, "target": "2026-12-24", "up": 41, "flat": 17, "down": 42, "low": 36800, "high": 38300,
     "reasons": ["2～4 點，引用實際數字"], "risks": ["1～2 點：發生什麼事會讓這個預測失準"]},
    {"horizon": 2, "target": "2026-12-28", "up": 44, "flat": 17, "down": 39, "low": 36400, "high": 38900,
     "reasons": ["…"], "risks": ["…"]}
  ],
  "sections": [
    {"title": "今天中午的盤勢", "points": ["…"]},
    {"title": "接下來要留意的事件", "points": ["日期＋事件＋為什麼重要"]}
  ]
}
```

- 白話、寫給新手看，專有名詞順手解釋。不給買賣建議。
- 市場數字引用資料檔；事件引用搜尋結果，在該點最後用括號註明來源名稱。查不到就不要寫。
