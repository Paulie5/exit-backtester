"""
report.py
Builds the interactive HTML report from replay results.
All charts and tables respond to direction + tag filters.
"""

import json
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
        mode = "fixed" if r.variant_name.startswith("Fixed trail") else "stepped"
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

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>NQ Exit Strategy Research</title>
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{ font-family: 'Segoe UI', Arial, sans-serif; background: #0d1117; color: #e6edf3; padding: 20px; }}
  h1 {{ font-size: 1.4rem; margin-bottom: 16px; color: #58a6ff; }}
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
                            text-align: right; border-bottom: 1px solid #30363d; font-weight: 600; }}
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
</style>
</head>
<body>
<h1>NQ Exit Strategy Research Report</h1>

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

<h2>Fixed Trail, No Target</h2>
<div class="section-subtitle" id="stats-meta-fixed-no-target"></div>
<div class="chart-container">
<table id="stats-table-fixed-no-target">
  <thead>
    <tr>
      <th>Variant</th>
      <th>Trades</th>
      <th>Total R</th>
      <th>Expectancy</th>
      <th>Win Rate</th>
      <th>Avg Winner</th>
      <th>Avg Loser</th>
      <th>Profit Factor</th>
    </tr>
  </thead>
  <tbody id="stats-body-fixed-no-target"></tbody>
</table>
</div>

<h2>Fixed Trail, Fixed Take Profit Target</h2>
<div class="section-subtitle" id="stats-meta-fixed-target"></div>
<div class="chart-container">
<table id="stats-table-fixed-target">
  <thead>
    <tr>
      <th>Variant</th>
      <th>Trades</th>
      <th>Total R</th>
      <th>Expectancy</th>
      <th>Win Rate</th>
      <th>Avg Winner</th>
      <th>Avg Loser</th>
      <th>Profit Factor</th>
    </tr>
  </thead>
  <tbody id="stats-body-fixed-target"></tbody>
</table>
</div>

<h2>Stepped Trail, Fixed Take Profit Target</h2>
<div class="section-subtitle" id="stats-meta-stepped-target"></div>
<div class="chart-container">
<table id="stats-table-stepped-target">
  <thead>
    <tr>
      <th>Variant</th>
      <th>Trades</th>
      <th>Total R</th>
      <th>Expectancy</th>
      <th>Win Rate</th>
      <th>Avg Winner</th>
      <th>Avg Loser</th>
      <th>Profit Factor</th>
    </tr>
  </thead>
  <tbody id="stats-body-stepped-target"></tbody>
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
      <th onclick="sortTable('timestamp')">Date ↕</th>
      <th onclick="sortTable('direction')">Dir ↕</th>
      <th onclick="sortTable('tags')">Tags</th>
      <th onclick="sortTable('variant')">Variant ↕</th>
      <th onclick="sortTable('entry_price')">Entry ↕</th>
      <th onclick="sortTable('exit_price')">Exit ↕</th>
      <th onclick="sortTable('exit_reason')">Reason ↕</th>
      <th onclick="sortTable('outcome_r')">Outcome R ↕</th>
      <th onclick="sortTable('mfe_r')">MFE R ↕</th>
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
  update();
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
    if (sectionKey === 'fixed_no_target') return meta.mode === 'fixed' && !meta.has_target;
    if (sectionKey === 'fixed_target') return meta.mode === 'fixed' && meta.has_target;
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
    if (!s.n) return `<tr><td>${{s.variant}}</td><td colspan="7" style="color:#8b949e">No data</td></tr>`;
    const rClass = parseFloat(s.totalR) >= 0 ? 'pos' : 'neg';
    const eClass = parseFloat(s.expectancy) >= 0 ? 'pos' : 'neg';
    return `<tr>
      <td>${{idx + 1}}. ${{s.variant}}</td>
      <td>${{s.n}}</td>
      <td class="${{rClass}}">${{s.totalR}}R</td>
      <td class="${{eClass}}">${{s.expectancy}}R</td>
      <td>${{s.winRate}}%</td>
      <td class="pos">${{s.avgWin}}R</td>
      <td class="neg">${{s.avgLoss}}R</td>
      <td>${{s.pf}}</td>
    </tr>`;
  }}).join('');
}}

let sortCol = 'timestamp', sortAsc = true;
function sortTable(col) {{
  if (sortCol === col) sortAsc = !sortAsc;
  else {{ sortCol = col; sortAsc = true; }}
  update();
}}

function renderTradeTable(data) {{
  const sorted = [...data].sort((a, b) => {{
    const av = a[sortCol] ?? '', bv = b[sortCol] ?? '';
    if (typeof av === 'number') return sortAsc ? av - bv : bv - av;
    return sortAsc ? String(av).localeCompare(String(bv)) : String(bv).localeCompare(String(av));
  }});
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
    return `<tr>
      <td>${{date}}</td>
      <td>${{r.direction}}</td>
      <td>${{r.tags || '—'}}</td>
      <td style="color:${{variantColor[r.variant] || '#e6edf3'}}">${{r.variant}}</td>
      <td>${{r.entry_price}}</td>
      <td>${{r.exit_price}}</td>
      <td>${{r.exit_reason}}</td>
      <td class="${{rc}}">${{r.outcome_r > 0 ? '+' : ''}}${{r.outcome_r}}R</td>
      <td>${{r.mfe_r}}R</td>
    </tr>`;
  }}).join('');
}}

function update() {{
  const filtered = getFiltered();
  renderStatsSection(buildRankedSection(filtered, 'fixed_no_target'), 'stats-body-fixed-no-target', 'stats-meta-fixed-no-target');
  renderStatsSection(buildRankedSection(filtered, 'fixed_target'), 'stats-body-fixed-target', 'stats-meta-fixed-target');
  renderStatsSection(buildRankedSection(filtered, 'stepped_target'), 'stats-body-stepped-target', 'stats-meta-stepped-target');
  renderTradeTable(filtered);
}}

document.getElementById('dir-filter').addEventListener('change', () => {{ currentPage = 1; update(); }});
document.getElementById('time-from-filter').addEventListener('change', () => {{ currentPage = 1; update(); }});
document.getElementById('time-to-filter').addEventListener('change', () => {{ currentPage = 1; update(); }});
document.getElementById('prev-page').addEventListener('click', () => {{ currentPage -= 1; update(); }});
document.getElementById('next-page').addEventListener('click', () => {{ currentPage += 1; update(); }});
update();
</script>
</body>
</html>"""

    with open(output_path, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"Report written to {output_path}")
