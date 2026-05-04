"""
main.py
Entry point. Orchestrates loading, fetching, replaying, and reporting.

Usage:
    # Bulk download a date range upfront (recommended before first analysis run)
    python main.py --prefetch --start 2024-01-01 --end 2026-01-01

    # Run full analysis
    python main.py --csv trades.csv [--lookahead 7]

    # Optional: specify a different config file
    python main.py --csv trades.csv --config config.yaml
"""
import argparse
import datetime
from pathlib import Path

import databento as db

from loader import load_config, parse_variants, load_trades
from databento_fetcher import load_ticks_for_trade, prefetch_range
from replay_engine import replay_all
from report import build_report


def main():
    parser = argparse.ArgumentParser(description="NQ Exit Strategy Research Tool")
    parser.add_argument("--config", default="config.yaml", help="Path to config YAML")

    # Prefetch mode
    parser.add_argument("--prefetch", action="store_true",
                        help="Bulk download a date range to local cache")
    parser.add_argument("--start", help="Start date for prefetch (YYYY-MM-DD)")
    parser.add_argument("--end", help="End date for prefetch (YYYY-MM-DD)")
    parser.add_argument("--yes", action="store_true",
                        help="Auto-confirm cost prompts (prefetch and per-day analysis downloads)")

    # Analysis mode
    parser.add_argument("--csv", help="Path to TraderSync CSV export")
    parser.add_argument("--lookahead", type=int, default=7,
                        help="Hours of tick data to load after entry (default: 7)")

    args = parser.parse_args()
    config = load_config(args.config)
    db_cfg = config["databento"]
    client = db.Historical(db_cfg["api_key"])
    cache_dir = db_cfg["cache_dir"]
    Path(cache_dir).mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------ #
    # Prefetch mode
    # ------------------------------------------------------------------ #
    if args.prefetch:
        if not args.start or not args.end:
            parser.error("--prefetch requires --start and --end (format: YYYY-MM-DD)")
        try:
            start_date = datetime.date.fromisoformat(args.start)
            end_date = datetime.date.fromisoformat(args.end)
        except ValueError:
            parser.error("--start and --end must be valid dates in YYYY-MM-DD format")
        if start_date > end_date:
            parser.error("--start must be on or before --end")
        prefetch_range(
            client=client,
            dataset=db_cfg["dataset"],
            schema=db_cfg["schema"],
            symbol=db_cfg["symbol"],
            start_date=start_date,
            end_date=end_date,
            cache_dir=cache_dir,
            auto_confirm=args.yes,
        )
        return

    # ------------------------------------------------------------------ #
    # Analysis mode
    # ------------------------------------------------------------------ #
    if not args.csv:
        parser.error("--csv is required unless using --prefetch")

    variants = parse_variants(config)
    trades = load_trades(args.csv, config)

    print(f"\nLoaded {len(trades)} trades, {len(variants)} variants.")
    print("Variants:")
    for v in variants:
        print(f"  - {v.name}")

    def tick_loader(trade: dict):
        return load_ticks_for_trade(
            trade_timestamp=trade["timestamp"],
            lookahead_hours=args.lookahead,
            symbol=db_cfg["symbol"],
            cache_dir=cache_dir,
            client=client,
            dataset=db_cfg["dataset"],
            schema=db_cfg["schema"],
            expected_entry_price=trade.get("entry_price"),
            auto_confirm=args.yes,
        )

    print("\nStarting replay...\n")
    results = replay_all(trades, tick_loader, variants)
    print(f"\nReplay complete. {len(results)} results generated.")

    output_path = config["output"]["report_path"]
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    build_report(results, trades, output_path)
    print(f"\nDone. Open {output_path} in your browser.")


if __name__ == "__main__":
    main()

