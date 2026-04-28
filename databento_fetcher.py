"""
databento_fetcher.py
Handles all Databento API interaction: cost checking, downloading, and local cache reads.
"""

import os
import json
import datetime
from pathlib import Path
import pandas as pd


def get_cache_path(cache_dir: str, symbol: str, date_str: str) -> Path:
    """Returns the local cache file path for a given symbol and date."""
    return Path(cache_dir) / f"{symbol}_{date_str}.parquet"


def cache_symbol(symbol: str) -> str:
    """Normalizes configured symbol string for cache file names."""
    return symbol.replace(".", "_")


def check_cost(client, dataset: str, schema: str, symbol: str,
               start: datetime.datetime, end: datetime.datetime,
               stype_in: str = "continuous") -> float:
    """Calls Databento metadata cost check. Returns estimated cost in USD."""
    cost = client.metadata.get_cost(
        dataset=dataset,
        schema=schema,
        symbols=[symbol],
        stype_in=stype_in,
        start=start,
        end=end,
    )
    return cost


def resolve_front_month_symbol(client, dataset: str, date: datetime.date,
                               continuous_symbol: str) -> str | None:
    """
    Resolves a continuous symbol to a raw_symbol for a specific date.
    Returns None when resolution fails or produces no symbol.
    """
    try:
        resolved = client.symbology.resolve(
            dataset=dataset,
            symbols=[continuous_symbol],
            stype_in="continuous",
            stype_out="raw_symbol",
            start_date=date,
            end_date=date,
        )
    except Exception:
        return None

    # Databento response shape can vary by client version; handle common forms.
    if isinstance(resolved, dict):
        value = resolved.get(continuous_symbol)
        if isinstance(value, str) and value:
            return value
        if isinstance(value, list) and value:
            first = value[0]
            if isinstance(first, str) and first:
                return first
            if isinstance(first, dict):
                candidate = first.get("raw_symbol") or first.get("symbol") or first.get("s")
                if isinstance(candidate, str) and candidate:
                    return candidate

    to_df = getattr(resolved, "to_df", None)
    if callable(to_df):
        try:
            df = resolved.to_df()
            if not df.empty:
                for col in ("raw_symbol", "symbol", "s"):
                    if col in df.columns:
                        val = str(df.iloc[0][col]).strip()
                        if val:
                            return val
        except Exception:
            pass

    return None


def download_date(client, dataset: str, schema: str, symbol: str,
                  date: datetime.date, cache_dir: str) -> Path:
    """
    Downloads one full day of MBP-1 tick data for the given date.
    Performs cost check first and prompts user to confirm before downloading.
    Saves to local parquet cache. Returns cache path.
    """
    cache_sym = cache_symbol(symbol)
    cache_path = get_cache_path(cache_dir, cache_sym, date.strftime("%Y%m%d"))
    if cache_path.exists():
        return cache_path

    start_dt = datetime.datetime.combine(date, datetime.time(0, 0), tzinfo=datetime.timezone.utc)
    end_dt = start_dt + datetime.timedelta(days=1)
    request_symbol = symbol
    request_stype_in = "continuous"

    print(f"Checking cost for {symbol} on {date}...")
    try:
        cost = check_cost(client, dataset, schema, request_symbol, start_dt, end_dt, stype_in=request_stype_in)
    except Exception as e:
        # Fallback: resolve continuous symbol to front-month raw symbol for this date.
        resolved = resolve_front_month_symbol(client, dataset, date, symbol)
        if not resolved:
            raise
        request_symbol = resolved
        request_stype_in = "raw_symbol"
        print(f"Continuous lookup failed ({e}). Resolved {symbol} -> {request_symbol} for {date}.")
        cost = check_cost(client, dataset, schema, request_symbol, start_dt, end_dt, stype_in=request_stype_in)
    print(f"Estimated cost: ${cost:.4f} USD")

    confirm = input("Proceed with download? [y/N]: ").strip().lower()
    if confirm != "y":
        raise RuntimeError(f"Download cancelled for {date}.")

    print(f"Downloading {request_symbol} MBP-1 for {date}...")
    data = client.timeseries.get_range(
        dataset=dataset,
        schema=schema,
        symbols=[request_symbol],
        stype_in=request_stype_in,
        start=start_dt,
        end=end_dt,
    )
    df = data.to_df()
    Path(cache_dir).mkdir(parents=True, exist_ok=True)
    df.to_parquet(cache_path, index=True)
    print(f"Cached to {cache_path}")
    return cache_path


def prefetch_range(client, dataset: str, schema: str, symbol: str,
                   start_date: datetime.date, end_date: datetime.date,
                   cache_dir: str, auto_confirm: bool = False):
    """
    Bulk downloads all trading days in a date range in one operation.
    Checks the total cost for the entire range upfront before downloading anything.
    Skips days already in cache.
    """
    if start_date > end_date:
        raise ValueError(f"Invalid prefetch range: start_date {start_date} is after end_date {end_date}.")

    # Build list of dates not yet cached
    missing_dates = []
    current = start_date
    while current <= end_date:
        cache_path = get_cache_path(cache_dir, cache_symbol(symbol), current.strftime("%Y%m%d"))
        if not cache_path.exists():
            missing_dates.append(current)
        current += datetime.timedelta(days=1)

    if not missing_dates:
        print("All dates already cached. Nothing to download.")
        return

    print(f"\n{len(missing_dates)} days to download ({missing_dates[0]} to {missing_dates[-1]}).")

    # Cost check for the entire missing range in one call
    start_dt = datetime.datetime.combine(missing_dates[0], datetime.time(0, 0), tzinfo=datetime.timezone.utc)
    end_dt = datetime.datetime.combine(missing_dates[-1], datetime.time(0, 0), tzinfo=datetime.timezone.utc) + datetime.timedelta(days=1)

    print(f"Checking total cost for entire range...")
    cost = check_cost(client, dataset, schema, symbol, start_dt, end_dt, stype_in="continuous")
    print(f"Estimated total cost: ${cost:.4f} USD")
    print(f"Note: weekends and holidays will be empty but are still billed at a minimal rate.")

    if auto_confirm:
        print("\nProceed with bulk download? [y/N]: y")
    else:
        confirm = input("\nProceed with bulk download? [y/N]: ").strip().lower()
        if confirm != "y":
            print("Bulk download cancelled.")
            return

    Path(cache_dir).mkdir(parents=True, exist_ok=True)

    # Download day by day, skipping already cached
    success_count = 0
    failed_dates = []
    for i, date in enumerate(missing_dates):
        cache_path = get_cache_path(cache_dir, cache_symbol(symbol), date.strftime("%Y%m%d"))
        print(f"[{i+1}/{len(missing_dates)}] Downloading {date}...")
        day_start = datetime.datetime.combine(date, datetime.time(0, 0), tzinfo=datetime.timezone.utc)
        day_end = day_start + datetime.timedelta(days=1)
        try:
            data = client.timeseries.get_range(
                dataset=dataset,
                schema=schema,
                symbols=[symbol],
                stype_in="continuous",
                start=day_start,
                end=day_end,
            )
            df = data.to_df()
            df.to_parquet(cache_path, index=True)
            print(f"  Cached: {cache_path} ({len(df):,} ticks)")
            success_count += 1
        except Exception as e:
            print(f"  WARNING: Failed to download {date}: {e}")
            failed_dates.append(date)

    print(f"\nBulk download complete. {success_count}/{len(missing_dates)} days cached to {cache_dir}/")
    if failed_dates:
        print("Failed dates:")
        for d in failed_dates:
            print(f"  - {d}")


def load_ticks_for_trade(trade_timestamp: datetime.datetime,
                         lookahead_hours: int,
                         symbol: str,
                         cache_dir: str,
                         client,
                         dataset: str,
                         schema: str) -> pd.DataFrame:
    """
    Returns tick data starting from trade_timestamp for lookahead_hours duration.
    Downloads and caches any missing days automatically (with cost check per day).
    """
    required_dates = []
    current = trade_timestamp.date()
    end_date = (trade_timestamp + datetime.timedelta(hours=lookahead_hours)).date()
    while current <= end_date:
        required_dates.append(current)
        current += datetime.timedelta(days=1)

    frames = []
    cache_sym = cache_symbol(symbol)
    for date in required_dates:
        cache_path = get_cache_path(cache_dir, cache_sym, date.strftime("%Y%m%d"))
        if not cache_path.exists():
            download_date(client, dataset, schema, symbol, date, cache_dir)
        df = pd.read_parquet(cache_path)
        frames.append(df)

    if not frames:
        raise RuntimeError(f"No tick data available for trade at {trade_timestamp}")

    combined = pd.concat(frames).sort_index()

    # Normalize timestamp to UTC without double-localizing tz-aware inputs.
    ts_start = pd.Timestamp(trade_timestamp)
    if ts_start.tzinfo is None:
        ts_start = ts_start.tz_localize("UTC")
    else:
        ts_start = ts_start.tz_convert("UTC")
    ts_end = ts_start + pd.Timedelta(hours=lookahead_hours)
    mask = (combined.index >= ts_start) & (combined.index <= ts_end)
    return combined[mask].copy()
