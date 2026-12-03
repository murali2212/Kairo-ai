---
name: data-analysis-and-charts
description: Analyse data from CSV, Excel or copied tables - clean it, compute totals, averages, growth and comparisons, find trends and outliers, and make clear charts (bar, line, pie) as image files or live on-screen overlays. Use when the user says "analyse this spreadsheet", "make a chart of", "what are the trends", "compare these numbers", "plot my expenses", "summarise this data", or shares a .csv/.xlsx file.
license: Apache-2.0
allowed-tools: files.search files.open files.write shell.run overlay.draw
metadata:
  author: kairo
  version: "1.0"
  kairo-triggers: analyse this data; analyze this spreadsheet; make a chart; plot this; graph my; what are the trends; compare these numbers; summarise this data; my expenses; pivot table; average of; growth rate; csv file
  kairo-summary: Load with pandas (read_csv/read_excel), print shape, columns and 5 rows, clean types and missing values, answer with exact numbers, chart with matplotlib (one message per chart, labelled axes, saved PNG) or overlay.draw chart for a quick look. Never modify the source file.
---

# Data analysis and charts

1. **Load** with pandas via `shell.run` (`pd.read_csv`, `pd.read_excel(sheet_name=None)`
   to see all sheets). Report rows, columns and a 5-row preview.
2. **Clean** (on a copy): parse dates, numbers stored as text, currency
   symbols, duplicated rows, missing values. Say what you changed.
3. **Answer the question** with exact numbers (totals, means, medians, growth
   %, top-N, group-bys). Show the code result, not guesses.
4. **Chart** (one message per chart): bar for categories, line for time, pie
   only for <= 5 parts of a whole; title states the takeaway ("Food is 41% of
   spending"), labelled axes with units, sorted bars, no 3D. Save PNG next to
   the data (`<name>_chart.png`) with matplotlib, or draw it live with
   `overlay.draw` `chart` (see `explain-with-visuals`).
5. **Explain**: 3 bullet insights, one caveat (sample size, missing months).

Export results to Excel with `df.to_excel` (new file) when asked. Large files
(> 1M rows): sample first and say so.
