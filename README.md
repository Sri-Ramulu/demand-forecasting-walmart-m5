# Walmart M5 · Demand Forecasting

**SCOR P1 Plan Supply Chain** · *How can Walmart forecast daily sales and a reliable range for every item in every store over the next 28 days, and beat the best M5 benchmarks so planners can set safety stock from that range?*

Project ① of three connected supply chain projects: ① Walmart M5 (forecast and range) → ② PwC Bibitor (stock rule) → ③ AdventureWorks (dated make and buy plan).

## Seven stages, seven files

| Stage | File | Tool | Status |
|---|---|---|---|
| 1 · Foundational | `notebooks/03_foundation.ipynb` · Catalog + First Look, `notebooks/04_descriptive.ipynb` · Descriptive, and section 1 of `notebooks/05_diagnostic.ipynb` · Prepare | Notebook (SQL on DuckDB) | ✅ Built |
| 2 · Descriptive | Section 2 of `notebooks/05_diagnostic.ipynb` · North Star + Scorecard, and `dashboards/06_scorecard.xlsx` · Dashboard 1 · Scorecard | Notebook (SQL on DuckDB) · Excel | ✅ Built |
| 3 · Diagnostic | Section 3 of `notebooks/05_diagnostic.ipynb` · Drivers + Root Cause, and `dashboards/07_issue_tree.pbip` · Dashboard 2 · Issue Tree | Notebook (SQL on DuckDB) · Power BI (PBIP project) | ✅ Built |
| 4 · Predictive | `notebooks/08_predictive.ipynb` · Prediction | Notebook (SQL + LightGBM) | ✅ Built |
| 5 · Prescriptive | `notebooks/09_prescriptive.ipynb` · Decision | Notebook (SQL) | ✅ Built |
| 6 · Cognitive | `dashboards/10_closed_loop.twb` · Dashboard 3 · Closed Loop | Tableau (4 extracts) | ✅ Built |
| 7 · Fully Mature | `reports/11_poster.pdf` · Poster | PDF, 24 × 36 in | ✅ Built |

## Stage 1 in one look

| | |
|---|---|
| Design | Data lake · star schema |
| Stack | MongoDB Atlas on Google Cloud keeps the 5 source files as documents → the notebooks bring them and build every layer in DuckDB → a Google Cloud Storage bucket keeps the lake's files and Databricks (Unity Catalog) its tables, counted back (`platform/README.md`) |
| Layers | Stage (the 5 files as delivered) · Core (typed calendar, prices, sales and series) · Mart (the star schema and 5 KPI tables) |
| Source | 5 Kaggle M5 files, 429.6 MB · competition rules, no open license, so the files stay private and out of Git |
| Model | 1 fact of 46,796,220 item-store days · 3 dimensions (3,049 items, 10 stores, 1,969 days) · 9 of 9 reconciliation lines pass |
| Catalog | `data/exports/03_foundation/`: data needs, architecture, source files and columns, collection log, PII tags, registry |
| Gaps found | No stock on hand or promotions · 59.5% of days after launch sell nothing · likely stockouts estimated at 1.3% of days |

## Stage 2 in one look

| | |
|---|---|
| North Star | Units sold: 14,548,395 in the last 52 weeks, 13,129,347 in the 52 before (+10.8%) |
| Scorecard | Financial · Customer · Process · Growth, two KPIs each; every figure is a formula over Notebook 05's export |
| Situation | Revenue +14.5% to $45,041,698 while estimated lost sales from empty shelves stay at 2.0% of revenue |
| Source | `data/exports/06_scorecard/weekly.csv`, written by Notebook 05 |

## Stage 3 in one look

| | |
|---|---|
| Issue tree | Units +1,419,048 = range +536,104 · frequency +866,713 · size +16,231, split again by store group (midpoint method; rows and columns both add up) |
| Insight | Growth is narrow: CA_2 gives 38.9% of the gain and the three WI stores 40.2%; the other six stores grew 3.5% |
| Root cause | CA_2 stepped up as the window opened: 221 new items in four weeks, weekly units from 16,847 to 26,336 |
| Question for Stage 4 | How many units will each item sell in each store over the next 28 days, and how much stock is at risk if the forecast is off? |
| Source | `data/exports/07_issue_tree/` (sales.csv, bridge.csv, weekly_by_store.csv), written by Notebook 05; the data sits inside the report |
| Checks | Opened and refreshed in Power BI Desktop on 5 December 2026 |

## Stage 4 in one look

| | |
|---|---|
| Question | How many units will each item sell in each store over the next 28 days, and how much stock is at risk if the forecast is off? |
| Model | One LightGBM model for all 30,490 item-store series, scored on 42,840 series in 12 levels as in the M5 competition |
| Forecast | WRMSSE 0.5414 on the test month with feedback, against 0.7470 for exponential smoothing (ES_bu): 27.5% better |
| Range | WSPL 0.1459 against 0.2153 (−32.2%); actual sales fell inside the 95% range on 95.0% of days |
| At risk | Demand above the daily forecast: $1,794,064 over the next 28 days, 44.9% of expected sales |
| Source | `data/exports/08_predictive/` (daily.csv, cycles.csv, levels.csv, live_by_store_dept.csv) |

## Stage 5 in one look

| | |
|---|---|
| Decision | Set every shelf each day at the 97.5% point of the model's range: the knee, where one more point of fill starts to cost 5.7 times as much stock |
| Test month | 98.9% of shelf-days in stock and 97.6% of demand filled, against 96.5% and 93.3% for the spreadsheet rule at the same setting |
| Value | At the same stock as the spreadsheet rule, 1.8 to 2.0 more points of demand filled: $799,800 to $917,390 of sales a year |
| Honest note | At the single shelf, exponential smoothing's range is level with the model's (0.6% to 1.9% less stock); the model's is kept because it holds at every level |
| Sensitivity | Every step up to 97.5% pays at a gross margin of 2.6% or less; the step to 99.5% pays above 7.3% at a 20% holding cost (3.6% at 10%, 14.6% at 40%), so with a higher margin and shelf room 99.5% earns more |
| Out-of-sample check | Picked on the test month's first two weeks alone, the knee is again 97.5%; on the last two weeks it fills 97.5% of demand with 98.9% of shelf-days in stock (97.8% and 99.0% on the weeks it was picked on), while the spreadsheet rule slips from 94.2% to 92.4% fill |
| Action | A shelf target for every item, store and day of the next 28 days, at each setting |
| Source | `data/exports/09_prescriptive/` (stock_curves.csv, value_same_service.csv, value_same_stock.csv, targets_by_store_dept.csv) |

## Stage 6 in one look

| | |
|---|---|
| North Star | Units sold: forecast error 0.7470 → 0.5414 against the benchmark; demand filled at the 97.5% shelf 93.3% → 97.6% against the spreadsheet rule |
| Prediction against outcome | Units sold a day across four 28-day cycles with the 95% range; the last cycle is live |
| Action against outcome | Extra demand filled at the spreadsheet rule's own stock: +1.8 to +2.0 points with the model's range, +2.3 to +2.6 with exponential smoothing's |
| Model drift | Error cycle by cycle: the model beats the benchmark on every cycle, and the correction it learns from its own misses helps on the test month |
| Checks | Opened in Tableau Public 2026.3 on 5 December 2026: all four tiles draw from the extracts |
| Source | `data/exports/10_closed_loop/` (four Tableau extracts, each with a CSV twin), written by Notebook 09 |

## Stage 7 in one look

| | |
|---|---|
| The answer | A forecast that corrects itself cuts error by 27.5%, and its range fills 1.8 more points of demand than the spreadsheet rule at the same stock. |
| Story | Answer first, then Situation · Complication · Question, then the three key lines: predict, decide, close the loop |
| Maturity | Level 6 of 7: every stage is built and the loop runs on history. Next: run the loop every 28 days on live sales, and trial the shelf targets in a few stores against the rest. |
| Source | Every figure comes from the notebooks' exports in `data/exports/` |

## How to run

1. Once per computer, connect it to MongoDB, the bucket and Databricks: the steps in `platform/README.md`.
2. Open `notebooks/03_foundation.ipynb` and run all cells. It brings the 5 files from MongoDB (a file already intact in `data/raw/` is kept), catalogs them and puts the Stage layer and the catalog back: the files into the bucket, the tables into Databricks, which counts them back.
3. Open `notebooks/04_descriptive.ipynb` and run all cells: it reads the patterns and the gaps and writes nothing. Then open `notebooks/05_diagnostic.ipynb` and run all cells: it builds `data/lake/` (Parquet files + `m5.duckdb`), writes the KPI tables and the files in `data/exports/06_scorecard/` and `07_issue_tree/`, and puts Core, Mart and the catalog back.
4. Open `dashboards/06_scorecard.xlsx` in Excel. To refresh it after a new notebook run, follow the four steps on its Guide sheet.
5. Open `dashboards/07_issue_tree.pbip` in Power BI Desktop (Windows) and click Refresh (if the first refresh reports an error, click it once more). Keep the `.pbip` file next to its two `07_issue_tree.*` folders in `dashboards/`.
6. Open `notebooks/08_predictive.ipynb` and run all cells after Notebook 05 (about 10 minutes). It fetches Core and Mart from the bucket when the local lake lacks them, adds the schema `forecast`, puts it back into Databricks and writes `data/exports/08_predictive/`.
7. Open `notebooks/09_prescriptive.ipynb` and run all cells after Notebook 08 (under a minute). It puts `forecast.planner` back into Databricks and writes `data/exports/09_prescriptive/`.
8. Open `dashboards/10_closed_loop.twb` in Tableau Public or Tableau Desktop. It reads the four extracts Notebook 09 writes to `data/exports/10_closed_loop/` by their full path on this Mac; if the folder moves, point Tableau to the new place when it asks.
