# 「今日重點」撰寫說明（給每天 7:45 的 Claude 排程）

## 流程
1. `git pull`，讀 `docs/data/latest.json`。確認裡面的 `date` 是今天（台北時間）。
   - 如果不是今天：**立刻**用 GitHub API 觸發 `daily.yml` 的 workflow_dispatch（`gh api -X POST repos/AARQ-HO/morning-finance-report-Claude/actions/workflows/daily.yml/dispatches -f ref=main`），然後每 1 分鐘 `git pull` 一次，最多等 10 分鐘。仍然沒有就放棄，不要寫重點，回報卡在哪裡。
2. 如果 `docs/summary/<date>.json` 已經存在：沒有 `optimism` 欄位，或 data.json 的 `generated_at` 比它新，就整份重寫；否則不用動。
3. 依下面的格式寫 `docs/summary/<date>.json`（`<date>` = data.json 的 `date`）。
4. commit（訊息：`今日重點 <date>`）並 push 到 main。網頁會自動在最上方顯示。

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
