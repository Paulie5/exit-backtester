# NQ Exit Strategy Research Tool

## What This Is

A Python tool that replays discretionary NQ futures trades tick-by-tick under multiple configurable exit strategies, then outputs an interactive HTML report comparing their performance. The goal is to determine which exit rule — fixed trail, fixed trail with hard target, or multi-level stepping trail — produces the best expectancy on the same set of entries.

**The tool never uses the exit recorded in TraderSync.** It calculates its own exits from scratch using raw MBP-1 tick data from Databento.

---

## Project Structure

```
nq_exit_tool/
├── main.py                  # Entry point
├── config.yaml              # All user-configurable parameters (variants, column names, etc.)
├── config.example.yaml      # Safe template config for sharing/commits
├── loader.py                # Parses TraderSync CSV and config.yaml
├── databento_fetcher.py     # Fetches and caches MBP-1 tick data from Databento
├── replay_engine.py         # Core tick-by-tick simulation engine
├── report.py                # Builds interactive HTML report
├── requirements.txt         # Python dependencies
├── data/
│   └── cache/               # Local parquet cache of downloaded tick data
└── output/
    └── report.html          # Generated report (git-ignored)
```

---

## Data Flow

```
TraderSync CSV
      │
      ▼
  loader.py  ──────────────────────────────► parse 5 fields per trade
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

CSV format expected by the loader:

| Field | Config key | Description |
|---|---|---|
| Date | `date_col` | Trade date, format `DD-MM-YYYY` |
| Entry time | `entry_time_col` | Entry time, format `HH:MM` |
| Entry price | `entry_price_col` | Exact fill price |
| Direction | `direction_col` | `Long` or `Short` |
| Stop loss | `stop_loss_col` | Initial stop at trade open — defines 1R |
| Exit price | `exit_price_col` | Logged in CSV but ignored by replay |
| Exit time | `exit_time_col` | Logged in CSV but ignored by replay |
| Tags | `tags_col` | Comma-separated setup labels from TraderSync |

**1R per trade = `abs(entry_price - stop_loss)`** — this varies trade by trade.

CSV column names are mapped in `config.yaml` under the `csv:` section. If TraderSync changes its export format, only `config.yaml` needs updating.

---

## Databento Data Specification

| Parameter | Value |
|---|---|
| Dataset | `GLBX.MDP3` (CME Globex) |
| Schema | `mbp-1` (top of book, every tick) |
| Symbol | `NQ.c.0` (continuous front-month, auto-handles rolls) |
| Tick fields used | `bid_px_00`, `ask_px_00` |

**Why MBP-1:** Trailing stops trigger at a specific price. MBP-1 updates on every book change, so the exact tick where a trail is breached is captured. TBBO misses intrabar trigger points. OHLCV bars are unsuitable.

**Caching:** Each day of data is downloaded once and stored as a parquet file in `data/cache/`. Subsequent runs read from cache — no repeated API calls or charges.

**Cost gate:** `metadata.get_cost()` is always called before any download. The user must confirm before the download proceeds. Never download blind.

---

## Exit Variant System

Variants are defined entirely in `config.yaml`. No code changes are needed to add, remove, or modify variants.

### Three Modes

#### Mode 1 — Fixed trail, no target
Trail stays a fixed R distance behind the high watermark indefinitely. Exit only when trail is hit.

```yaml
- name: "Fixed trail, no target"
  mode: fixed
  trail: 2.0
  hard_target: null
```

#### Mode 2 — Fixed trail, fixed take profit target
Same fixed trail, but exits at `hard_target` R if reached first.

```yaml
- name: "Fixed trail, fixed take profit target"
  mode: fixed
  trail: 2.0
  hard_target: 4.0
```

#### Mode 3 — Multi-level stepping trail, fixed take profit target
Up to 4 levels. Each level activates when price reaches its `start` R threshold. The stop then trails `trailing` R behind the high watermark, advancing in discrete `step` R increments as the watermark progresses.

```yaml
- name: "Multi-level stepping trail, fixed take profit target"
  mode: stepped
  hard_target: 4.0          # set to null for no target
  levels:
    - start: 1.0             # activate when watermark reaches 1R
      trailing: 1.6          # stop trails 1.6R behind watermark
      step: 0.1              # stop steps up every 0.1R of watermark progress
    - start: 1.5             # tighter trail activates at 1.5R
      trailing: 1.0
      step: 0.1
    - start: 1.8
      trailing: 0.7
      step: 0.1
```

---

## Trail Simulation Logic — Exact Mechanics

### Fundamental Rules
1. **The stop never moves backwards.** This is an absolute constraint.
2. **High watermark** tracks the best price achieved in R, updated on every tick.
3. **Stop level** = `high_watermark - (current_trail_distance × 1R)`, floored at `-1R` (initial stop).

### Fixed Mode
- Trail distance is constant throughout the trade.
- Stop advances smoothly with every watermark update.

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
- **Hard target** checked first: if watermark reaches `hard_target` R, exit at target price.
- **Trail stop** checked second: if trigger price (bid for long, ask for short) crosses stop level, exit at stop price.
- Whichever triggers first wins.
- If tick data runs out before either triggers: exit recorded as `end_of_data` at last available price.

### Long vs Short
- **Long:** watermark driven by `ask_px_00`; stop triggered when `bid_px_00 ≤ stop_price`
- **Short:** watermark driven by `bid_px_00`; stop triggered when `ask_px_00 ≥ stop_price`

---

## Report Output

Single self-contained `output/report.html`. Opens in any browser, no server needed.

### Contents
| Section | Description |
|---|---|
| Summary table | One row per variant: total R, expectancy, win rate, avg winner, avg loser, profit factor |
| Cumulative R chart | All variants overlaid, sorted by trade date |
| MFE distribution | Histogram of max favourable excursion in R across trades |
| Per-trade breakdown | Sortable table: every trade × every variant, with entry, exit, reason, outcome R, MFE R |

### Filters
- **Direction:** All / Long / Short
- **Tags:** Multi-select buttons — filter by one or more setup tags simultaneously
- All charts and tables recalculate and redraw instantly on filter change.

---

## Configuration Reference (`config.yaml`)

```yaml
variants:                        # Define as many as needed — no code changes required
  - name: "..."
    mode: fixed | stepped
    trail: float                 # fixed mode only
    hard_target: float | null    # applies to both modes
    levels:                      # stepped mode only
      - start: float
        trailing: float
        step: float

databento:
  api_key: "${DATABENTO_API_KEY}" # Uses environment variable
  dataset: "GLBX.MDP3"
  schema: "mbp-1"
  symbol: "NQ.c.0"
  cache_dir: "data/cache"

csv:                             # Map to exact column headers in TraderSync export
  date_col: "date"
  entry_time_col: "entry_time"
  direction_col: "direction"
  entry_price_col: "entry_price"
  stop_loss_col: "stop_loss"
  exit_price_col: "exit_price"
  exit_time_col: "exit_time"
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

# Optional: control how many hours of tick data to load per trade (default 48)
python main.py --csv trades.csv --config config.yaml --lookahead 72
```

---

## Key Constraints — Do Not Change

- **No scaling in or out.** All trades are single entry, single exit.
- **No bar data.** MBP-1 tick data only, ever.
- **TraderSync exits are ignored.** The exit price and PnL in the CSV are never used.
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
