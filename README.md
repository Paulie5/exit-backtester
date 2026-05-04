# NQ Exit Strategy Research Tool

## What This Is

A Python tool that replays discretionary NQ futures trades tick-by-tick under multiple configurable exit strategies, then outputs an interactive HTML report comparing their performance. The goal is to compare rules such as **hard target only (no trail)**, **trailing stop without a profit target**, **trailing stop with a hard target**, and **multi-level stepped trails** on the same set of entries.

**The tool never uses the exit recorded in the TradesViz CSV.** It calculates its own exits from scratch using raw MBP-1 tick data from Databento.

---

## Project Structure

```
nq_exit_tool/
├── main.py                  # Entry point
├── config.yaml              # All user-configurable parameters (variants, column names, etc.)
├── config.example.yaml      # Safe template config for sharing/commits
├── loader.py                # Parses TradesViz CSV export and config.yaml
├── databento_fetcher.py     # Fetches and caches MBP-1 tick data from Databento
├── replay_engine.py         # Core tick-by-tick simulation engine
├── report.py                # Builds interactive HTML report
├── requirements.txt         # Python dependencies
├── data/
│   └── cache/               # Default tick cache location (override via databento.cache_dir)
└── output/
    └── report.html          # Generated report (git-ignored)
```

---

## Data Flow

```
TradesViz CSV
      │
      ▼
  loader.py  ──────────────────────────────► parse entry fields per trade
      │
      ▼
databento_fetcher.py  ───────────────────► fetch MBP-1 ticks for each trade timestamp
      │                                    (download once, cache locally as parquet)
      ▼
replay_engine.py  ───────────────────────► replay each trade under every variant
      │                                    tick-by-tick, output TradeResult per trade/variant
      ▼
  report.py  ──────────────────────────► build interactive HTML report
```

---

## CSV Fields Used

CSV format expected by the loader (TradesViz export):

| Field | Config key | Description |
|---|---|---|
| Open date / time | `timestamp_col` | Entry time as ISO 8601 with offset (e.g. `2025-11-12T14:40:01+0000`). Parsed in Python after normalising `+0000` → `+00:00` for `fromisoformat`. Stored as UTC. |
| Open price | `entry_price_col` | Exact fill price |
| Trade position | `direction_col` | `long` or `short` (case-insensitive) |
| Stop loss | `stop_loss_col` | Initial stop at trade open — defines 1R |
| Profit target | `target_col` | Present in export; read but ignored by replay |
| Tags | `tags_col` | Comma-separated setup labels |

**1R per trade = `abs(entry_price - stop_loss)`** — this varies trade by trade.

CSV column names are mapped in `config.yaml` under the `csv:` section. If TradesViz changes its export format, only `config.yaml` needs updating.

---

## Databento Data Specification

| Parameter | Value |
|---|---|
| Dataset | `GLBX.MDP3` (CME Globex) |
| Schema | `mbp-1` (top of book, every tick) |
| Symbol | `NQ.c.0` (continuous front-month, auto-handles rolls) |
| Tick fields used | `bid_px_00`, `ask_px_00` |

**Why MBP-1:** Trailing stops trigger at a specific price. MBP-1 updates on every book change, so the exact tick where a trail is breached is captured. TBBO misses intrabar trigger points. OHLCV bars are unsuitable.

**Caching:** Each day of data is downloaded once and stored as a parquet file under **`databento.cache_dir`** in `config.yaml` (defaults often use `data/cache/`). Subsequent runs read from cache — no repeated API calls or charges for days already stored.

**Cost gate:** `metadata.get_cost()` is always called before any download. Without **`--yes`**, the tool prompts for confirmation; with **`main.py --yes`**, per-day analysis downloads and prefetch confirm automatically. Never call `timeseries.get_range` without `get_cost` first.

---

## Exit Variant System

Variants are defined entirely in `config.yaml`. No code changes are needed to add, remove, or modify variants (within the supported `mode` values).

### Mode overview

| `mode` | Role |
|---|---|
| `target_only` | No trailing stop. Exit at hard target R or initial stop (−1R). |
| `trailing_stop_no_target` | Constant trail behind the high watermark; no profit target. |
| `trailing_stop_with_target` | Same trail mechanics as above, plus optional exit at a hard target R (checked first each tick). |
| `stepped` | Multi-level rules: discrete stop steps and level-specific trail distances (see below). |

### `target_only`

Generates one variant per value in `target_range` (inclusive grid using `increment`). Display name: `Hard target {x}R, no trail`.

```yaml
- mode: target_only
  target_range: [3.0, 10.0]
  increment: 1.0
```

### `trailing_stop_no_target`

Generates one variant per trail distance in `trailing_stop_range` using `increment`. Display name: `Trail {x}R, no target`.

```yaml
- mode: trailing_stop_no_target
  trailing_stop_range: [1.5, 3.0]
  increment: 0.5
```

### `trailing_stop_with_target`

Cartesian product of trail values × hard-target values (each range built with `increment`). Combinations with `hard_target ≤ trail` are skipped. Display name: `Trail {x}R, target {y}R`.

```yaml
- mode: trailing_stop_with_target
  trailing_stop_range: [2.0, 3.0]
  hard_target_range: [3.0, 10.0]
  increment: 0.5
```

### `stepped`

Each YAML block defines ranges for starts, trailings, and targets; the loader expands valid level sets and optional `include_no_target`. Level `step` inside the engine is fixed at **0.1R** per level object (see `loader.py` / `replay_engine.py`).

```yaml
- mode: stepped
  target_range: [4.0, 4.0]
  include_no_target: false
  max_levels: 2
  start_range: [1.0, 2.0]
  trailing_range: [1.5, 2.5]
  increment: 0.5
```

---

## Trail Simulation Logic — Exact Mechanics

### Fundamental Rules
1. **The stop never moves backwards.** This is an absolute constraint.
2. **High watermark** tracks the best price achieved in R, updated on every tick.
3. **Stop level** = `high_watermark - (current_trail_distance × 1R)`, floored at `-1R` (initial stop).

### Trailing stop (`trailing_stop_no_target` and `trailing_stop_with_target`)
- Trail distance (in R) is constant for that variant throughout the trade.
- Stop advances with the high watermark using the same formula as the former “fixed trail” path: `stop_r = max(-1R, watermark_r - trail_r)`.
- With-target variants still evaluate the hard target before the trail stop on each tick.

### Stepped Mode
- Before any level activates: stop sits at initial `-1R`.
- When watermark crosses a level's `start` threshold, that level activates — but **only if the resulting stop is not lower than the current stop** (enforces no-backwards rule).
- Within an active level, the stop advances in discrete `step` increments:
  - `steps_taken = floor((watermark_r - level.start) / level.step)`
  - `stop_r = (level.start - level.trailing) + steps_taken × level.step`
- Each successive level must have a **tighter** (smaller) `trailing` value than the previous level — a wider trail would push the stop backwards, violating the absolute rule.

### Example — Level 1 (start: 1.0, trailing: 1.6, step: 0.1)

| Watermark | Steps taken | Stop |
|---|---|---|
| 1.0R | 0 | −0.6R |
| 1.1R | 1 | −0.5R |
| 1.2R | 2 | −0.4R |
| 1.3R | 3 | −0.3R |

The trail **distance** (1.6R) does not change within the level. The stop simply steps up in 0.1R increments as the watermark advances. Tightening only occurs at level transitions.

### Exit Priority
- **`target_only`:** hard target (if reached) else initial **−1R** stop; no trail updates.
- **Trailing / stepped with a hard target:** **Hard target** checked first when `hard_target` is set — if watermark reaches `hard_target` R, exit at target price.
- **Trail stop:** if trigger price (bid for long, ask for short) crosses the current stop level, exit at stop price (`exit_reason` is `trail`, or `initial_stop` for the −1R exit in `target_only`).
- Whichever condition fires first on a tick wins.
- If tick data runs out before an exit: **`end_of_data`** at last available price.

### Long vs Short
- **Long:** watermark driven by `ask_px_00`; stop triggered when `bid_px_00 ≤ stop_price`
- **Short:** watermark driven by `bid_px_00`; stop triggered when `ask_px_00 ≥ stop_price`

---

## Report Output

Single self-contained `output/report.html`. Opens in any browser, no server needed.

### Contents
| Section | Description |
|---|---|
| Summary tables | Ranked by expectancy: **Trailing Stop, No Target**; **Trailing Stop, With Target**; **Stepped Trail, Fixed Take Profit Target**; **Hard Target, No Trail** (each table only lists variants of that family). |
| Per-trade breakdown | Sortable table: every trade × every variant, with entry, exit, reason, outcome R, MFE R |

### Filters
- **Direction:** All / Long / Short
- **Tags:** Multi-select buttons — filter by one or more setup tags simultaneously
- All charts and tables recalculate and redraw instantly on filter change.

---

## Configuration Reference (`config.yaml`)

```yaml
variants:
  # Hard target only — no trail; exits at target R or −1R stop
  - mode: target_only
    target_range: [3.0, 10.0]
    increment: 1.0

  # Constant trail; exit on trail or end of data only
  - mode: trailing_stop_no_target
    trailing_stop_range: [1.5, 3.0]
    increment: 0.5

  # Constant trail + hard take-profit grid (skips target <= trail)
  - mode: trailing_stop_with_target
    trailing_stop_range: [2.0, 3.0]
    hard_target_range: [3.0, 10.0]
    increment: 0.5

  # Multi-level stepped trail (see Exit Variant System)
  - mode: stepped
    target_range: [4.0, 8.0]
    include_no_target: false
    max_levels: 2
    start_range: [1.0, 2.0]
    trailing_range: [1.5, 2.5]
    increment: 0.5

databento:
  api_key: "${DATABENTO_API_KEY}" # Uses environment variable
  dataset: "GLBX.MDP3"
  schema: "mbp-1"
  symbol: "NQ.c.0"
  cache_dir: "data/cache"        # or any writable absolute path

csv:                             # Map to exact column headers in TradesViz export
  timestamp_col: "open_date"
  direction_col: "trade_position"
  entry_price_col: "open_price"
  stop_loss_col: "stop_loss"
  target_col: "profit_target"
  tags_col: "tags"

output:
  report_path: "output/report.html"
```

---

## Setup and Usage

```bash
# Install dependencies
pip install -r requirements.txt

# Set your Databento API key in an environment variable
export DATABENTO_API_KEY="db-..."

# Run
python main.py --csv trades.csv --config config.yaml

# Optional: override hours of tick data to load after entry (default 7)
python main.py --csv trades.csv --config config.yaml --lookahead 48

# Auto-confirm Databento cost prompts (per-day downloads and prefetch)
python main.py --csv trades.csv --config config.yaml --yes
```

---

## Key Constraints — Do Not Change

- **No scaling in or out.** All trades are single entry, single exit.
- **No bar data.** MBP-1 tick data only, ever.
- **TradesViz exits are ignored.** The CSV may include closes and targets; only entry, stop, direction, and time drive the replay.
- **Stop loss must be precise.** It is the sole input for calculating 1R — everything downstream depends on it.
- **Variants defined in config only.** No hardcoded variant logic in Python.
- **Cost check before every Databento pull.** Never call `timeseries.get_range` without calling `metadata.get_cost` first.
- **Local cache is permanent.** Once a day is downloaded, it is never re-downloaded.

---

## Dependencies

| Package | Purpose |
|---|---|
| `databento` | Official Databento Python client |
| `pandas` | CSV reading, tick data manipulation |
| `plotly` | Interactive HTML charts (loaded via CDN in report) |
| `pyyaml` | Config file parsing |
| `pyarrow` | Parquet read/write for local tick cache |
