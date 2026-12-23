# 早晨財經報告

每天台北時間 07:30 由 GitHub Actions 自動執行 `generate.py`，抓取：

1. 川普 Truth Social 發文（附機器翻譯）
2. 台灣財經新聞（鉅亨網、中央社、Google 新聞）
3. 台指期夜盤走勢與權值股（台積電、鴻海、聯發科、台達電、廣達）、台積電 ADR
4. 美股四大指數走勢與重點個股

平日另有盤中報告（10:30）、走勢預測（12:00）與收盤總結（15:30）。走勢預測的機率、區間、對答案與命中率在 `forecast.py`，結果存在 `docs/data/forecast-log.json`。

結果寫到 `docs/index.html`，由 GitHub Pages（main 分支 /docs 資料夾）發布；每天一份存在 `docs/archive/`。

想手動立刻產生一次：到 Actions 分頁 →「每日早晨財經報告」→ Run workflow。
