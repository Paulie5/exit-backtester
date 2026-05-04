"""
report.py
Builds the interactive HTML report from replay results.
All charts and tables respond to direction + tag filters.
"""

import json
from html import escape as html_escape
from pathlib import Path

from replay_engine import TradeResult
import pandas as pd
import datetime
from zoneinfo import ZoneInfo


def results_to_df(results: list[TradeResult], trades: list[dict]) -> pd.DataFrame:
    rows = []
    trade_map = {t["index"]: t for t in trades}
    london_tz = ZoneInfo("Europe/London")
    for r in results:
        trade = trade_map.get(r.trade_index, {})
        if r.variant_name.startswith("Hard target"):
            mode = "target_only"
            has_target = True
        elif r.variant_name.startswith("Trail ") and ", no target" in r.variant_name:
            mode = "trailing_stop_no_target"
            has_target = False
        elif r.variant_name.startswith("Trail ") and ", target " in r.variant_name:
            mode = "trailing_stop_with_target"
            has_target = True
        elif r.variant_name.startswith("BE trigger"):
            mode = "breakeven_stop_with_target"
            has_target = True
        else:
            mode = "stepped"
            has_target = "no target" not in r.variant_name
        ts = trade.get("timestamp")
        if ts is not None and hasattr(ts, "astimezone"):
            ts_london = ts.astimezone(london_tz)
            entry_time_london_minutes = ts_london.hour * 60 + ts_london.minute
        else:
            entry_time_london_minutes = None
        rows.append({
            "trade_index": r.trade_index,
            "timestamp": trade.get("timestamp", "").isoformat() if trade.get("timestamp") else "",
            "entry_time_london_minutes": entry_time_london_minutes,
            "direction": r.direction,
            "tags": ", ".join(trade.get("tags", [])),
            "variant": r.variant_name,
            "mode": mode,
            "has_target": has_target,
            "entry_price": r.entry_price,
            "exit_price": round(r.exit_price, 2),
            "exit_reason": r.exit_reason,
            "outcome_r": round(r.outcome_r, 3),
            "mfe_r": round(r.mfe_r, 3),
            "one_r": round(r.one_r, 2),
        })
    return pd.DataFrame(rows)


def build_report(results: list[TradeResult], trades: list[dict], output_path: str):
    p = Path(output_path)
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M")
    if p.suffix == ".html":
        output_path = str(p.with_name(f"{p.stem}_{ts}.html"))
    else:
        output_path = str(p.parent / f"{p.stem}_{ts}{p.suffix}")
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)

    df = results_to_df(results, trades)
    all_tags = sorted(set(
        tag for t in trades for tag in t.get("tags", []) if tag
    ))
    if df.empty:
        all_variants = []
    else:
        all_variants = sorted(df["variant"].unique().tolist())

    data_json = df.to_json(orient="records")
    tags_json = json.dumps(all_tags)
    variants_json = json.dumps(all_variants)

    # Build 30-minute dropdown options for entry time filtering.
    # Requirement: options come from 09:30 to 17:00 US Eastern, converted to Europe/London.
    et_tz = ZoneInfo("America/New_York")
    london_tz = ZoneInfo("Europe/London")
    reference_ts = None
    for t in trades:
        if t.get("timestamp") is not None:
            reference_ts = t["timestamp"]
            break
    if reference_ts is not None and hasattr(reference_ts, "astimezone"):
        reference_date = reference_ts.astimezone(london_tz).date()
    else:
        reference_date = datetime.date.today()

    def et_minutes_to_london_option(mins_from_midnight_et: int) -> dict:
        et_hour = mins_from_midnight_et // 60
        et_min = mins_from_midnight_et % 60
        et_dt = datetime.datetime(
            reference_date.year, reference_date.month, reference_date.day,
            et_hour, et_min, tzinfo=et_tz,
        )
        london_dt = et_dt.astimezone(london_tz)
        value = london_dt.hour * 60 + london_dt.minute
        return {"label": london_dt.strftime("%H:%M"), "value": value}

    start_et = 9 * 60 + 30
    end_et = 17 * 60
    TIME_OPTIONS = [
        et_minutes_to_london_option(m)
        for m in range(start_et, end_et + 1, 30)
    ]
    DEFAULT_TIME_FROM = TIME_OPTIONS[0]["value"] if TIME_OPTIONS else start_et
    DEFAULT_TIME_TO = TIME_OPTIONS[-1]["value"] if TIME_OPTIONS else end_et
    time_options_json = json.dumps(TIME_OPTIONS)

    utc = datetime.timezone.utc
    entry_times: list[datetime.datetime] = []
    for t in trades:
        ts = t.get("timestamp")
        if ts is None or not isinstance(ts, datetime.datetime):
            continue
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=utc)
        else:
            ts = ts.astimezone(utc)
        entry_times.append(ts)
    if entry_times:
        t_min, t_max = min(entry_times), max(entry_times)
        summary_period = f"{t_min.strftime('%d %b %Y')} – {t_max.strftime('%d %b %Y')}"
    else:
        summary_period = "—"
    unique_trade_count = len({t["index"] for t in trades if "index" in t})
    if unique_trade_count == 0:
        unique_trade_count = len(trades)
    trade_plural = "trade" if unique_trade_count == 1 else "trades"
    summary_period_esc = html_escape(summary_period)

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>NQ Exit Strategy Research</title>
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{ font-family: 'Segoe UI', Arial, sans-serif; background: #0d1117; color: #e6edf3; padding: 20px; }}
  h1 {{ font-size: 1.4rem; margin-bottom: 12px; color: #58a6ff; }}
  .report-summary-bar {{ font-size: 0.85rem; color: #8b949e; margin-bottom: 18px; padding-bottom: 12px;
                         border-bottom: 1px solid #30363d; display: flex; flex-wrap: wrap; gap: 8px 28px; }}
  .report-summary-bar strong {{ color: #c9d1d9; font-weight: 600; }}
  h2 {{ font-size: 1.05rem; margin: 24px 0 10px; color: #79c0ff; }}
  .section-subtitle {{ font-size: 0.8rem; color: #8b949e; margin: -4px 0 10px; }}
  .filters {{ display: flex; gap: 16px; flex-wrap: wrap; margin-bottom: 20px;
              background: #161b22; padding: 14px; border-radius: 8px; border: 1px solid #30363d; }}
  .filter-group {{ display: flex; flex-direction: column; gap: 6px; }}
  .filter-group label {{ font-size: 0.78rem; color: #8b949e; text-transform: uppercase; letter-spacing: 0.05em; }}
  select, .tag-btn {{ background: #21262d; color: #e6edf3; border: 1px solid #30363d;
                      border-radius: 6px; padding: 5px 10px; font-size: 0.85rem; cursor: pointer; }}
  select:focus {{ outline: none; border-color: #58a6ff; }}
  .tag-buttons {{ display: flex; flex-wrap: wrap; gap: 6px; }}
  .tag-btn {{ transition: background 0.15s; }}
  .tag-btn.active {{ background: #1f6feb; border-color: #58a6ff; color: #fff; }}
  .tag-btn:hover {{ background: #30363d; }}
  [id^="stats-table"] {{ width: 100%; border-collapse: collapse; font-size: 0.83rem; margin-bottom: 8px; }}
  [id^="stats-table"] th {{ background: #21262d; color: #8b949e; padding: 8px 12px;
                            text-align: right; border-bottom: 1px solid #30363d; font-weight: 600;
                            cursor: pointer; user-select: none; white-space: nowrap; }}
  [id^="stats-table"] th:first-child {{ text-align: left; }}
  [id^="stats-table"] td {{ padding: 7px 12px; text-align: right; border-bottom: 1px solid #21262d; }}
  [id^="stats-table"] td:first-child {{ text-align: left; color: #79c0ff; }}
  [id^="stats-table"] tr:hover td {{ background: #1c2128; }}
  .chart-container {{ background: #161b22; border: 1px solid #30363d; border-radius: 8px;
                      padding: 12px; margin-bottom: 16px; }}
  #trade-table-wrap {{ overflow-x: auto; }}
  #trade-table {{ width: 100%; border-collapse: collapse; font-size: 0.78rem; }}
  #trade-table th {{ background: #21262d; color: #8b949e; padding: 7px 10px;
                     text-align: right; border-bottom: 1px solid #30363d;
                     cursor: pointer; user-select: none; white-space: nowrap; }}
  #trade-table th:first-child, #trade-table th:nth-child(2),
  #trade-table th:nth-child(3) {{ text-align: left; }}
  #trade-table td {{ padding: 5px 10px; text-align: right; border-bottom: 1px solid #1c2128; white-space: nowrap; }}
  #trade-table td:first-child, #trade-table td:nth-child(2),
  #trade-table td:nth-child(3) {{ text-align: left; }}
  .pos {{ color: #3fb950; }} .neg {{ color: #f85149; }} .neu {{ color: #8b949e; }}
  #trade-count {{ font-size: 0.8rem; color: #8b949e; margin-bottom: 6px; }}
  .pager {{ display: flex; align-items: center; gap: 8px; margin: 6px 0 10px; }}
  .pager button {{ background: #21262d; color: #e6edf3; border: 1px solid #30363d;
                   border-radius: 6px; padding: 4px 10px; font-size: 0.8rem; cursor: pointer; }}
  .pager button:disabled {{ opacity: 0.45; cursor: not-allowed; }}
  .pager-label {{ font-size: 0.8rem; color: #8b949e; }}
  .global-csv-export-bar {{ margin-bottom: 18px; }}
  .table-export-bar {{ margin: 0 0 8px 0; }}
  .btn-csv-export {{ background: #21262d; color: #e6edf3; border: 1px solid #30363d;
                    border-radius: 6px; padding: 6px 12px; font-size: 0.82rem; cursor: pointer; }}
  .btn-csv-export:hover {{ background: #30363d; border-color: #58a6ff; }}
</style>
</head>
<body>
<h1>NQ Exit Strategy Research Report</h1>
<div class="report-summary-bar">
  <span><strong>Period:</strong> {summary_period_esc}</span>
  <span><strong>Trades:</strong> {unique_trade_count} {trade_plural}</span>
</div>

<div class="filters">
  <div class="filter-group">
    <label>Direction</label>
    <select id="dir-filter">
      <option value="all">All</option>
      <option value="long">Long</option>
      <option value="short">Short</option>
    </select>
  </div>
  <div class="filter-group">
    <label>Tags</label>
    <div class="tag-buttons" id="tag-buttons">
      <button class="tag-btn active" data-tag="__all__">All</button>
    </div>
  </div>
  <div class="filter-group">
    <label>Entry Time (London)</label>
    <div style="display:flex; gap: 10px; align-items:center;">
      <select id="time-from-filter"></select>
      <span style="color:#8b949e; font-size:0.8rem;">to</span>
      <select id="time-to-filter"></select>
    </div>
  </div>
</div>

<div class="global-csv-export-bar">
  <button type="button" class="btn-csv-export" id="export-full-report-csv">Export All CSV</button>
</div>

<h2>Trailing Stop, No Target</h2>
<div class="section-subtitle" id="stats-meta-trailing-no-target"></div>
<div class="table-export-bar">
  <button type="button" class="btn-csv-export" data-csv-scope="ranked" data-table-id="stats-table-trailing-no-target" data-csv-file="trailing_stop_no_target.csv">Export CSV</button>
</div>
<div class="chart-container">
<table id="stats-table-trailing-no-target">
  <thead>
    <tr>
      <th>Variant</th>
      <th data-numeric="true">Trades</th>
      <th data-numeric="true">Total R</th>
      <th data-numeric="true">Expectancy</th>
      <th data-numeric="true">Win Rate</th>
      <th data-numeric="true">Avg Winner</th>
      <th data-numeric="true">Avg Loser</th>
      <th data-numeric="true">Profit Factor</th>
    </tr>
  </thead>
  <tbody id="stats-body-trailing-no-target"></tbody>
</table>
</div>

<h2>Trailing Stop, With Target</h2>
<div class="section-subtitle" id="stats-meta-trailing-with-target"></div>
<div class="table-export-bar">
  <button type="button" class="btn-csv-export" data-csv-scope="ranked" data-table-id="stats-table-trailing-with-target" data-csv-file="trailing_stop_with_target.csv">Export CSV</button>
</div>
<div class="chart-container">
<table id="stats-table-trailing-with-target">
  <thead>
    <tr>
      <th>Variant</th>
      <th data-numeric="true">Trades</th>
      <th data-numeric="true">Total R</th>
      <th data-numeric="true">Expectancy</th>
      <th data-numeric="true">Win Rate</th>
      <th data-numeric="true">Avg Winner</th>
      <th data-numeric="true">Avg Loser</th>
      <th data-numeric="true">Profit Factor</th>
    </tr>
  </thead>
  <tbody id="stats-body-trailing-with-target"></tbody>
</table>
</div>

<h2>Breakeven Stop, With Target</h2>
<div class="section-subtitle" id="stats-meta-breakeven-with-target"></div>
<div class="table-export-bar">
  <button type="button" class="btn-csv-export" data-csv-scope="ranked" data-table-id="stats-table-breakeven-with-target" data-csv-file="breakeven_stop_with_target.csv">Export CSV</button>
</div>
<div class="chart-container">
<table id="stats-table-breakeven-with-target">
  <thead>
    <tr>
      <th>Variant</th>
      <th data-numeric="true">Trades</th>
      <th data-numeric="true">Total R</th>
      <th data-numeric="true">Expectancy</th>
      <th data-numeric="true">Win Rate</th>
      <th data-numeric="true">Avg Winner</th>
      <th data-numeric="true">Avg Loser</th>
      <th data-numeric="true">Profit Factor</th>
    </tr>
  </thead>
  <tbody id="stats-body-breakeven-with-target"></tbody>
</table>
</div>

<h2>Stepped Trail, Fixed Take Profit Target</h2>
<div class="section-subtitle" id="stats-meta-stepped-target"></div>
<div class="table-export-bar">
  <button type="button" class="btn-csv-export" data-csv-scope="ranked" data-table-id="stats-table-stepped-target" data-csv-file="stepped.csv">Export CSV</button>
</div>
<div class="chart-container">
<table id="stats-table-stepped-target">
  <thead>
    <tr>
      <th>Variant</th>
      <th data-numeric="true">Trades</th>
      <th data-numeric="true">Total R</th>
      <th data-numeric="true">Expectancy</th>
      <th data-numeric="true">Win Rate</th>
      <th data-numeric="true">Avg Winner</th>
      <th data-numeric="true">Avg Loser</th>
      <th data-numeric="true">Profit Factor</th>
    </tr>
  </thead>
  <tbody id="stats-body-stepped-target"></tbody>
</table>
</div>

<h2>Hard Target, No Trail</h2>
<div class="section-subtitle" id="stats-meta-target-only"></div>
<div class="table-export-bar">
  <button type="button" class="btn-csv-export" data-csv-scope="ranked" data-table-id="stats-table-target-only" data-csv-file="target_only.csv">Export CSV</button>
</div>
<div class="chart-container">
<table id="stats-table-target-only">
  <thead>
    <tr>
      <th>Variant</th>
      <th data-numeric="true">Trades</th>
      <th data-numeric="true">Total R</th>
      <th data-numeric="true">Expectancy</th>
      <th data-numeric="true">Win Rate</th>
      <th data-numeric="true">Avg Winner</th>
      <th data-numeric="true">Avg Loser</th>
      <th data-numeric="true">Profit Factor</th>
    </tr>
  </thead>
  <tbody id="stats-body-target-only"></tbody>
</table>
</div>

<h2>Per-Trade Breakdown</h2>
<div id="trade-count"></div>
<div class="pager">
  <button id="prev-page">Previous</button>
  <span class="pager-label" id="page-label"></span>
  <button id="next-page">Next</button>
</div>
<div class="chart-container" id="trade-table-wrap">
<table id="trade-table">
  <thead>
    <tr>
      <th data-col="0">Date</th>
      <th data-col="1">Direction</th>
      <th data-col="2">Tags</th>
      <th data-col="3">Variant</th>
      <th data-col="4" data-numeric="true">Entry</th>
      <th data-col="5" data-numeric="true">Exit</th>
      <th data-col="6">Reason</th>
      <th data-col="7" data-numeric="true">Outcome R</th>
      <th data-col="8" data-numeric="true">MFE R</th>
    </tr>
  </thead>
  <tbody id="trade-body"></tbody>
</table>
</div>

<script>
const RAW = {data_json};
const ALL_TAGS = {tags_json};
const ALL_VARIANTS = {variants_json};
const TIME_OPTIONS = {time_options_json};
const DEFAULT_TIME_FROM = {DEFAULT_TIME_FROM};
const DEFAULT_TIME_TO = {DEFAULT_TIME_TO};
const VARIANT_META = {{}};
RAW.forEach(r => {{
  if (!VARIANT_META[r.variant]) {{
    VARIANT_META[r.variant] = {{ mode: r.mode, has_target: r.has_target }};
  }}
}});

// Colour palette per variant
const PALETTE = [
  '#58a6ff','#3fb950','#f78166','#d2a8ff','#ffa657',
  '#79c0ff','#56d364','#ff7b72','#bc8cff','#ffb647'
];
const variantColor = {{}};
ALL_VARIANTS.forEach((v, i) => {{ variantColor[v] = PALETTE[i % PALETTE.length]; }});

// Build tag buttons
const tagContainer = document.getElementById('tag-buttons');
ALL_TAGS.forEach(tag => {{
  const btn = document.createElement('button');
  btn.className = 'tag-btn';
  btn.dataset.tag = tag;
  btn.textContent = tag;
  btn.onclick = () => toggleTag(tag);
  tagContainer.appendChild(btn);
}});

let activeTags = new Set(['__all__']);
const MAX_STATS_ROWS = 200;
const PAGE_SIZE = 100;
let currentPage = 1;

const STATS_TABLE_IDS = [
  'stats-table-trailing-no-target',
  'stats-table-trailing-with-target',
  'stats-table-breakeven-with-target',
  'stats-table-stepped-target',
  'stats-table-target-only',
];

/** Per stats table: {{ colIndex, mode: 'none'|'asc'|'desc' }} */
const statsSortState = new Map();
/** Trade breakdown: {{ colIndex, mode: 'none'|'asc'|'desc' }} */
let tradeSortState = {{ colIndex: -1, mode: 'none' }};

function escAttr(s) {{
  return String(s ?? '').replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/</g, '&lt;');
}}

function escHtml(s) {{
  return String(s ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}}

function isRowVisible(tr) {{
  if (!tr || !tr.parentNode) return false;
  if (tr.style.display === 'none') return false;
  return window.getComputedStyle(tr).display !== 'none';
}}

function stripSortArrow(text) {{
  return String(text).replace(/\\s*[↑↓]\\s*$/u, '').trim();
}}

function initSortLabels() {{
  document.querySelectorAll('#trade-table thead th, [id^="stats-table"] thead th').forEach(th => {{
    if (!th.dataset.sortLabel) th.dataset.sortLabel = stripSortArrow(th.textContent);
  }});
}}

function setHeaderIndicator(th, mode) {{
  const base = th.dataset.sortLabel || stripSortArrow(th.textContent);
  th.textContent = base + (mode === 'asc' ? ' ↑' : mode === 'desc' ? ' ↓' : '');
}}

function clearTableHeaderIndicators(table) {{
  table.querySelectorAll('thead th').forEach(th => {{
    const base = th.dataset.sortLabel || stripSortArrow(th.textContent);
    th.textContent = base;
  }});
}}

function parseCellSortValue(tr, colIndex, numeric) {{
  const cell = tr.cells[colIndex];
  if (!cell) return numeric ? NaN : '';
  const raw = cell.dataset.sortValue;
  if (raw !== undefined && raw !== '') {{
    if (numeric) {{
      const n = parseFloat(raw);
      if (Object.is(n, Infinity) || Object.is(n, -Infinity)) return n;
      return Number.isFinite(n) ? n : NaN;
    }}
    return raw;
  }}
  const t = cell.textContent.trim();
  if (numeric) {{
    const n = parseFloat(t.replace(/[^0-9.+-eE]/g, ''));
    if (Object.is(n, Infinity) || Object.is(n, -Infinity)) return n;
    return Number.isFinite(n) ? n : NaN;
  }}
  return t;
}}

function compareSortValues(a, b, numeric, ascending) {{
  if (numeric) {{
    const na = Number(a), nb = Number(b);
    const aF = Number.isFinite(na), bF = Number.isFinite(nb);
    if (aF && bF) return ascending ? na - nb : nb - na;
    if (!aF && !bF) {{
      if (Object.is(na, nb)) return 0;
      if (Number.isNaN(na) && Number.isNaN(nb)) return 0;
      if (Number.isNaN(na)) return 1;
      if (Number.isNaN(nb)) return -1;
      return ascending ? na - nb : nb - na;
    }}
    if (!aF) return Number.isNaN(na) ? 1 : (ascending ? 1 : -1);
    return Number.isNaN(nb) ? -1 : (ascending ? -1 : 1);
  }}
  const as = String(a ?? ''), bs = String(b ?? '');
  const c = as.localeCompare(bs, undefined, {{ sensitivity: 'base', numeric: true }});
  return ascending ? c : -c;
}}

/** Stats: restore = sort all rows by data-original-index. Otherwise merge visible-only sort. */
function applyStatsBodySort(table, colIndex, mode) {{
  const tbody = table.querySelector('tbody');
  if (!tbody) return;
  const rows = Array.from(tbody.querySelectorAll('tr'));
  if (!rows.length || rows.some(r => r.cells.length < 8)) return;

  const ths = table.querySelectorAll('thead th');
  const th = ths[colIndex];
  const numeric = th && th.dataset.numeric === 'true';

  clearTableHeaderIndicators(table);
  if (th) setHeaderIndicator(th, mode === 'none' ? 'none' : mode);

  if (mode === 'none') {{
    rows.sort((a, b) =>
      parseInt(a.dataset.originalIndex, 10) - parseInt(b.dataset.originalIndex, 10)
    );
    rows.forEach(r => tbody.appendChild(r));
    return;
  }}

  const ascending = mode === 'asc';
  const snapshot = Array.from(tbody.children);
  const visible = snapshot.filter(isRowVisible);
  const sortedVisible = [...visible].sort((a, b) => {{
    const av = parseCellSortValue(a, colIndex, numeric);
    const bv = parseCellSortValue(b, colIndex, numeric);
    return compareSortValues(av, bv, numeric, ascending);
  }});
  let si = 0;
  const merged = snapshot.map(r => (isRowVisible(r) ? sortedVisible[si++] : r));
  merged.forEach(r => tbody.appendChild(r));
}}

function resetStatsSortStateAndRedraw() {{
  STATS_TABLE_IDS.forEach(id => {{
    const t = document.getElementById(id);
    if (!t) return;
    statsSortState.set(t, {{ colIndex: -1, mode: 'none' }});
    clearTableHeaderIndicators(t);
  }});
}}

function onStatsHeaderClick(table, colIndex) {{
  let st = statsSortState.get(table) || {{ colIndex: -1, mode: 'none' }};
  if (st.colIndex !== colIndex) {{
    st = {{ colIndex, mode: 'asc' }};
  }} else {{
    if (st.mode === 'asc') st = {{ colIndex, mode: 'desc' }};
    else if (st.mode === 'desc') st = {{ colIndex: -1, mode: 'none' }};
    else st = {{ colIndex, mode: 'asc' }};
  }}
  statsSortState.set(table, st);
  if (st.mode === 'none') {{
    applyStatsBodySort(table, colIndex, 'none');
  }} else {{
    applyStatsBodySort(table, colIndex, st.mode);
  }}
}}

function tradeStableKey(r) {{
  return `${{r.trade_index}}\\t${{r.variant}}\\t${{r.timestamp}}`;
}}

function defaultTradeRowOrder(data) {{
  return [...data].sort((a, b) => {{
    const av = a.timestamp ?? '', bv = b.timestamp ?? '';
    return String(av).localeCompare(String(bv));
  }});
}}

function buildTradeOrigIndexMap(data) {{
  const ordered = defaultTradeRowOrder(data);
  const m = new Map();
  ordered.forEach((r, i) => m.set(tradeStableKey(r), i));
  return m;
}}

function sortTradeDataFull(data) {{
  if (tradeSortState.mode === 'none' || tradeSortState.colIndex < 0) {{
    return defaultTradeRowOrder(data);
  }}
  const col = tradeSortState.colIndex;
  const numeric = [4, 5, 7, 8].includes(col);
  const asc = tradeSortState.mode === 'asc';
  return [...data].sort((a, b) => {{
    let av, bv;
    if (col === 0) {{ av = a.timestamp ?? ''; bv = b.timestamp ?? ''; }}
    else if (col === 1) {{ av = a.direction ?? ''; bv = b.direction ?? ''; }}
    else if (col === 2) {{ av = a.tags ?? ''; bv = b.tags ?? ''; }}
    else if (col === 3) {{ av = a.variant ?? ''; bv = b.variant ?? ''; }}
    else if (col === 4) {{ av = a.entry_price; bv = b.entry_price; }}
    else if (col === 5) {{ av = a.exit_price; bv = b.exit_price; }}
    else if (col === 6) {{ av = a.exit_reason ?? ''; bv = b.exit_reason ?? ''; }}
    else if (col === 7) {{ av = a.outcome_r; bv = b.outcome_r; }}
    else {{ av = a.mfe_r; bv = b.mfe_r; }}
    if (numeric) return compareSortValues(av, bv, true, asc);
    return compareSortValues(av, bv, false, asc);
  }});
}}

function onTradeHeaderClick(colIndex) {{
  const th = document.querySelector(`#trade-table thead th[data-col="${{colIndex}}"]`);
  if (!th) return;
  if (tradeSortState.colIndex !== colIndex) {{
    tradeSortState = {{ colIndex, mode: 'asc' }};
  }} else {{
    if (tradeSortState.mode === 'asc') tradeSortState = {{ colIndex, mode: 'desc' }};
    else if (tradeSortState.mode === 'desc') tradeSortState = {{ colIndex: -1, mode: 'none' }};
    else tradeSortState = {{ colIndex, mode: 'asc' }};
  }}
  const tt = document.getElementById('trade-table');
  clearTableHeaderIndicators(tt);
  const st = tradeSortState;
  if (st.mode !== 'none' && st.colIndex >= 0) {{
    const thMark = tt.querySelector(`thead th[data-col="${{st.colIndex}}"]`);
    if (thMark) setHeaderIndicator(thMark, st.mode);
  }}
  renderTradeTable(getFiltered());
}}

// Populate Entry Time dropdowns (values are minutes since midnight in Europe/London).
function populateTimeSelect(selectId, defaultValue) {{
  const sel = document.getElementById(selectId);
  TIME_OPTIONS.forEach(opt => {{
    const o = document.createElement('option');
    o.value = opt.value;
    o.textContent = opt.label;
    sel.appendChild(o);
  }});
  sel.value = String(defaultValue);
}}

populateTimeSelect('time-from-filter', DEFAULT_TIME_FROM);
populateTimeSelect('time-to-filter', DEFAULT_TIME_TO);

function toggleTag(tag) {{
  if (tag === '__all__') {{
    activeTags = new Set(['__all__']);
  }} else {{
    activeTags.delete('__all__');
    if (activeTags.has(tag)) {{ activeTags.delete(tag); }}
    else {{ activeTags.add(tag); }}
    if (activeTags.size === 0) activeTags.add('__all__');
  }}
  document.querySelectorAll('.tag-btn').forEach(b => {{
    b.classList.toggle('active', activeTags.has(b.dataset.tag));
  }});
  currentPage = 1;
  updateFromFilters();
}}

function getFiltered() {{
  const dir = document.getElementById('dir-filter').value;
  const fromVal = parseInt(document.getElementById('time-from-filter').value, 10);
  const toVal = parseInt(document.getElementById('time-to-filter').value, 10);
  const applyTimeFilter = !(fromVal === DEFAULT_TIME_FROM && toVal === DEFAULT_TIME_TO);
  const lo = Math.min(fromVal, toVal);
  const hi = Math.max(fromVal, toVal);
  return RAW.filter(r => {{
    if (dir !== 'all' && r.direction !== dir) return false;
    if (!activeTags.has('__all__')) {{
      const tradeTags = r.tags ? r.tags.split(', ') : [];
      if (!tradeTags.some(t => activeTags.has(t))) return false;
    }}
    if (applyTimeFilter) {{
      const mins = r.entry_time_london_minutes;
      if (mins === null || mins === undefined || Number.isNaN(mins)) return false;
      if (mins < lo || mins > hi) return false;
    }}
    return true;
  }});
}}

function computeStats(rows) {{
  if (!rows.length) return {{ n: 0 }};
  const outcomes = rows.map(r => r.outcome_r);
  const wins = outcomes.filter(x => x > 0);
  const losses = outcomes.filter(x => x <= 0);
  const totalR = outcomes.reduce((a, b) => a + b, 0);
  const avgWin = wins.length ? wins.reduce((a,b)=>a+b,0)/wins.length : 0;
  const avgLoss = losses.length ? losses.reduce((a,b)=>a+b,0)/losses.length : 0;
  const grossWin = wins.reduce((a,b)=>a+b,0);
  const grossLoss = Math.abs(losses.reduce((a,b)=>a+b,0));
  return {{
    n: rows.length,
    totalR: totalR.toFixed(2),
    expectancy: (totalR / rows.length).toFixed(3),
    expectancyValue: totalR / rows.length,
    winRate: ((wins.length / rows.length) * 100).toFixed(1),
    avgWin: avgWin.toFixed(2),
    avgLoss: avgLoss.toFixed(2),
    pf: grossLoss > 0 ? (grossWin / grossLoss).toFixed(2) : '∞',
  }};
}}

function buildRankedSection(data, sectionKey) {{
  const variants = ALL_VARIANTS.filter(v => {{
    const meta = VARIANT_META[v];
    if (!meta) return false;
    if (sectionKey === 'target_only') return meta.mode === 'target_only';
    if (sectionKey === 'trailing_no_target') return meta.mode === 'trailing_stop_no_target';
    if (sectionKey === 'trailing_with_target') return meta.mode === 'trailing_stop_with_target';
    if (sectionKey === 'breakeven_stop_with_target') return meta.mode === 'breakeven_stop_with_target';
    return meta.mode === 'stepped';
  }});
  const byVariant = {{}};
  variants.forEach(v => {{ byVariant[v] = []; }});
  data.forEach(r => {{
    if (Object.prototype.hasOwnProperty.call(byVariant, r.variant)) {{
      byVariant[r.variant].push(r);
    }}
  }});

  return variants.map(v => {{
    const stats = computeStats(byVariant[v]);
    return {{ variant: v, ...stats }};
  }}).sort((a, b) => {{
    const ae = a.n ? a.expectancyValue : -Infinity;
    const be = b.n ? b.expectancyValue : -Infinity;
    if (be !== ae) return be - ae;
    return a.variant.localeCompare(b.variant);
  }});
}}

function renderStatsSection(stats, bodyId, metaId) {{
  const body = document.getElementById(bodyId);
  const meta = document.getElementById(metaId);
  if (!stats.length) {{
    meta.textContent = 'Showing top 0 of 0 variants';
    body.innerHTML = '<tr><td colspan="8" style="color:#8b949e">No variants in this section</td></tr>';
    return;
  }}
  const total = stats.length;
  const limited = stats.slice(0, MAX_STATS_ROWS);
  meta.textContent = `Showing top ${{Math.min(MAX_STATS_ROWS, total)}} of ${{total}} variants`;
  body.innerHTML = limited.map((s, idx) => {{
    if (!s.n) {{
      return `<tr data-original-index="${{idx}}"><td data-sort-value="${{escAttr(s.variant)}}">${{escHtml(s.variant)}}</td><td colspan="7" style="color:#8b949e">No data</td></tr>`;
    }}
    const rClass = parseFloat(s.totalR) >= 0 ? 'pos' : 'neg';
    const eClass = parseFloat(s.expectancy) >= 0 ? 'pos' : 'neg';
    const wrNum = parseFloat(s.winRate);
    const pfSort = (s.pf === '∞' || s.pf === 'Infinity' || !Number.isFinite(parseFloat(s.pf))) ? 'Infinity' : parseFloat(s.pf);
    return `<tr data-original-index="${{idx}}">
      <td data-sort-value="${{escAttr(s.variant)}}">${{idx + 1}}. ${{escHtml(s.variant)}}</td>
      <td data-sort-value="${{s.n}}">${{s.n}}</td>
      <td data-sort-value="${{parseFloat(s.totalR)}}" class="${{rClass}}">${{s.totalR}}R</td>
      <td data-sort-value="${{parseFloat(s.expectancy)}}" class="${{eClass}}">${{s.expectancy}}R</td>
      <td data-sort-value="${{Number.isFinite(wrNum) ? wrNum : 0}}">${{s.winRate}}%</td>
      <td data-sort-value="${{parseFloat(s.avgWin)}}" class="pos">${{s.avgWin}}R</td>
      <td data-sort-value="${{parseFloat(s.avgLoss)}}" class="neg">${{s.avgLoss}}R</td>
      <td data-sort-value="${{pfSort}}">${{s.pf}}</td>
    </tr>`;
  }}).join('');
}}

function renderTradeTable(data) {{
  const tt = document.getElementById('trade-table');
  clearTableHeaderIndicators(tt);
  const st = tradeSortState;
  if (st.mode !== 'none' && st.colIndex >= 0) {{
    const thMark = tt.querySelector(`thead th[data-col="${{st.colIndex}}"]`);
    if (thMark) setHeaderIndicator(thMark, st.mode);
  }}

  const origMap = buildTradeOrigIndexMap(data);
  const sorted = sortTradeDataFull(data);
  const totalRows = sorted.length;
  const totalPages = Math.max(1, Math.ceil(totalRows / PAGE_SIZE));
  if (currentPage > totalPages) currentPage = totalPages;
  const startIdx = (currentPage - 1) * PAGE_SIZE;
  const paged = sorted.slice(startIdx, startIdx + PAGE_SIZE);
  document.getElementById('trade-count').textContent =
    `Showing ${{paged.length}} of ${{totalRows}} rows (${{new Set(sorted.map(r=>r.trade_index)).size}} trades × variants)`;
  document.getElementById('page-label').textContent = `Page ${{currentPage}} / ${{totalPages}}`;
  document.getElementById('prev-page').disabled = currentPage <= 1;
  document.getElementById('next-page').disabled = currentPage >= totalPages;
  const body = document.getElementById('trade-body');
  body.innerHTML = paged.map(r => {{
    const rc = r.outcome_r > 0 ? 'pos' : r.outcome_r < 0 ? 'neg' : 'neu';
    const date = r.timestamp ? r.timestamp.split('T')[0] : '';
    const oi = origMap.get(tradeStableKey(r)) ?? 0;
    const tagsDisp = r.tags || '—';
    return `<tr data-original-index="${{oi}}">
      <td data-sort-value="${{escAttr(r.timestamp ?? '')}}">${{escHtml(date)}}</td>
      <td data-sort-value="${{escAttr(r.direction ?? '')}}">${{escHtml(r.direction ?? '')}}</td>
      <td data-sort-value="${{escAttr(r.tags ?? '')}}">${{escHtml(tagsDisp)}}</td>
      <td data-sort-value="${{escAttr(r.variant ?? '')}}" style="color:${{variantColor[r.variant] || '#e6edf3'}}">${{escHtml(r.variant ?? '')}}</td>
      <td data-sort-value="${{r.entry_price}}">${{r.entry_price}}</td>
      <td data-sort-value="${{r.exit_price}}">${{r.exit_price}}</td>
      <td data-sort-value="${{escAttr(r.exit_reason ?? '')}}">${{escHtml(r.exit_reason ?? '')}}</td>
      <td data-sort-value="${{r.outcome_r}}" class="${{rc}}">${{r.outcome_r > 0 ? '+' : ''}}${{r.outcome_r}}R</td>
      <td data-sort-value="${{r.mfe_r}}">${{r.mfe_r}}R</td>
    </tr>`;
  }}).join('');
}}

function updateFromFilters() {{
  currentPage = 1;
  resetStatsSortStateAndRedraw();
  tradeSortState = {{ colIndex: -1, mode: 'none' }};
  const filtered = getFiltered();
  renderStatsSection(buildRankedSection(filtered, 'trailing_no_target'), 'stats-body-trailing-no-target', 'stats-meta-trailing-no-target');
  renderStatsSection(buildRankedSection(filtered, 'trailing_with_target'), 'stats-body-trailing-with-target', 'stats-meta-trailing-with-target');
  renderStatsSection(buildRankedSection(filtered, 'breakeven_stop_with_target'), 'stats-body-breakeven-with-target', 'stats-meta-breakeven-with-target');
  renderStatsSection(buildRankedSection(filtered, 'stepped_target'), 'stats-body-stepped-target', 'stats-meta-stepped-target');
  renderStatsSection(buildRankedSection(filtered, 'target_only'), 'stats-body-target-only', 'stats-meta-target-only');
  renderTradeTable(filtered);
}}

function updateFromPage() {{
  renderTradeTable(getFiltered());
}}

const FULL_EXPORT_RANKED = [
  {{ tableId: 'stats-table-trailing-no-target', section: 'trailing_stop_no_target' }},
  {{ tableId: 'stats-table-trailing-with-target', section: 'trailing_stop_with_target' }},
  {{ tableId: 'stats-table-breakeven-with-target', section: 'breakeven_stop_with_target' }},
  {{ tableId: 'stats-table-stepped-target', section: 'stepped' }},
  {{ tableId: 'stats-table-target-only', section: 'target_only' }},
];
const FULL_CSV_STATS_HEADERS = ['Variant', 'Trades', 'Total R', 'Expectancy', 'Win Rate', 'Avg Winner', 'Avg Loser', 'Profit Factor'];
const FULL_CSV_TRADE_HEADERS = ['Date', 'Direction', 'Tags', 'Variant', 'Entry', 'Exit', 'Reason', 'Outcome R', 'MFE R'];

function csvThLabel(th) {{
  return (th.dataset.sortLabel || stripSortArrow(th.textContent)).trim();
}}

function csvEscapeCell(val) {{
  const s = val == null ? '' : String(val);
  const needQuote = s.includes('"') || s.includes(',')
    || s.includes(String.fromCharCode(10)) || s.includes(String.fromCharCode(13));
  if (needQuote) return '"' + s.replace(/"/g, '""') + '"';
  return s;
}}

const CSV_ROW_SEP = String.fromCharCode(13, 10);

function buildCsvFromMatrix(headers, rows) {{
  const lines = [headers.map(csvEscapeCell).join(',')];
  rows.forEach(r => {{ lines.push(r.map(csvEscapeCell).join(',')); }});
  return lines.join(CSV_ROW_SEP);
}}

function downloadCsvFile(filename, csvBody) {{
  const text = csvBody.startsWith('\\ufeff') ? csvBody : '\\ufeff' + csvBody;
  const blob = new Blob([text], {{ type: 'text/csv;charset=utf-8;' }});
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  a.style.visibility = 'hidden';
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
}}

function collectRankedTableCsvRows(tableEl) {{
  const headers = Array.from(tableEl.querySelectorAll('thead th')).map(csvThLabel);
  const tbody = tableEl.querySelector('tbody');
  const rows = [];
  if (!tbody) return {{ headers, rows }};
  Array.from(tbody.querySelectorAll('tr')).filter(isRowVisible).forEach(tr => {{
    const n = tr.cells.length;
    if (n >= 8) {{
      rows.push(Array.from(tr.cells).map(td => td.textContent.trim()));
    }} else if (n >= 1) {{
      const pad = Array(8).fill('');
      pad[0] = tr.cells[0].textContent.trim();
      for (let i = 1; i < n; i++) {{
        const t = tr.cells[i].textContent.trim();
        if (t) pad[7] = (pad[7] ? pad[7] + ' ' : '') + t;
      }}
      rows.push(pad);
    }}
  }});
  return {{ headers, rows }};
}}

function exportRankedTableCsv(tableId, filename) {{
  const table = document.getElementById(tableId);
  if (!table) return;
  const {{ headers, rows }} = collectRankedTableCsvRows(table);
  downloadCsvFile(filename, buildCsvFromMatrix(headers, rows));
}}

function getSortedFilteredTradeRows() {{
  return sortTradeDataFull(getFiltered());
}}

function exportFullReportCsv() {{
  const combinedHeader = ['Section', ...FULL_CSV_STATS_HEADERS, ...FULL_CSV_TRADE_HEADERS];
  const lines = [combinedHeader.map(csvEscapeCell).join(',')];
  const emptyStats = Array(8).fill('');
  const emptyTrade = Array(9).fill('');
  FULL_EXPORT_RANKED.forEach(cfg => {{
    const table = document.getElementById(cfg.tableId);
    if (!table) return;
    const {{ rows }} = collectRankedTableCsvRows(table);
    rows.forEach(cells => {{
      lines.push([cfg.section, ...cells, ...emptyTrade].map(csvEscapeCell).join(','));
    }});
  }});
  getSortedFilteredTradeRows().forEach(r => {{
    const date = r.timestamp ? String(r.timestamp).split('T')[0] : '';
    const tradeCells = [
      date,
      r.direction || '',
      r.tags || '',
      r.variant || '',
      String(r.entry_price ?? ''),
      String(r.exit_price ?? ''),
      r.exit_reason || '',
      String(r.outcome_r ?? ''),
      String(r.mfe_r ?? ''),
    ];
    lines.push(['per_trade', ...emptyStats, ...tradeCells].map(csvEscapeCell).join(','));
  }});
  downloadCsvFile('full_report.csv', lines.join(CSV_ROW_SEP));
}}

document.getElementById('export-full-report-csv').addEventListener('click', exportFullReportCsv);
document.querySelectorAll('.btn-csv-export[data-csv-scope="ranked"]').forEach(btn => {{
  btn.addEventListener('click', () => {{
    exportRankedTableCsv(btn.dataset.tableId, btn.dataset.csvFile);
  }});
}});

document.getElementById('dir-filter').addEventListener('change', () => {{ currentPage = 1; updateFromFilters(); }});
document.getElementById('time-from-filter').addEventListener('change', () => {{ currentPage = 1; updateFromFilters(); }});
document.getElementById('time-to-filter').addEventListener('change', () => {{ currentPage = 1; updateFromFilters(); }});
document.getElementById('prev-page').addEventListener('click', () => {{ currentPage -= 1; updateFromPage(); }});
document.getElementById('next-page').addEventListener('click', () => {{ currentPage += 1; updateFromPage(); }});

initSortLabels();
STATS_TABLE_IDS.forEach(id => {{
  const table = document.getElementById(id);
  if (!table) return;
  table.querySelectorAll('thead th').forEach((th, idx) => {{
    th.addEventListener('click', () => onStatsHeaderClick(table, idx));
  }});
}});
document.querySelectorAll('#trade-table thead th[data-col]').forEach(th => {{
  const c = parseInt(th.dataset.col, 10);
  th.addEventListener('click', () => onTradeHeaderClick(c));
}});

updateFromFilters();
</script>
</body>
</html>"""

    with open(output_path, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"Report written to {output_path}")
