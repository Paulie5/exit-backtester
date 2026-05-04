"""
databento_fetcher.py
Handles all Databento API interaction: cost checking, downloading, and local cache reads.
"""

import os
import json
import datetime
from pathlib import Path
import pandas as pd
import numpy as np


def get_cache_path(cache_dir: str, symbol: str, date_str: str) -> Path:
    """Returns the local cache file path for a given symbol and date."""
    return Path(cache_dir) / f"{symbol}_{date_str}.parquet"


def cache_symbol(symbol: str) -> str:
    """Normalizes configured symbol string for cache file names."""
    return symbol.replace(".", "_")


def _maybe_scale_fixed_point_prices(df: pd.DataFrame) -> pd.DataFrame:
    """
    Databento can store price fields as fixed-point integers scaled by 1e9.
    If bid_px_00 / ask_px_00 look like they are scaled that way, convert to decimals.
    """
    required = ("bid_px_00", "ask_px_00")
    if not all(c in df.columns for c in required):
        return df

    # Coerce to numeric in case parquet deserializes as object.
    bid = pd.to_numeric(df["bid_px_00"], errors="coerce")
    ask = pd.to_numeric(df["ask_px_00"], errors="coerce")

    # Heuristic: raw decimal NQ prices are O(1e4-1e5). Fixed-point scaled by 1e9
    # will be O(1e13-1e14). Use a conservative threshold.
    sample = pd.concat([bid, ask]).dropna().to_numpy()
    if sample.size == 0:
        return df

    median_abs = float(np.nanmedian(np.abs(sample)))
    if median_abs > 1e8:
        scale = 1_000_000_000.0
        df = df.copy()
        df["bid_px_00"] = bid / scale
        df["ask_px_00"] = ask / scale
    else:
        # Still ensure we return numeric decimal types (not object).
        df = df.copy()
        df["bid_px_00"] = bid
        df["ask_px_00"] = ask

    bid0 = df["bid_px_00"].dropna().iloc[0] if df["bid_px_00"].notna().any() else None
    ask0 = df["ask_px_00"].dropna().iloc[0] if df["ask_px_00"].notna().any() else None
    print(f"Price check after load: first bid={bid0}, first ask={ask0}")
    return df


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
    # Databento symbology returns nested shapes like:
    #   {"result": {"NQ.c.0": [{"d0": "...", "d1": "...", "s": "<instrument_id>"}]}, ...}
    #
    # For GLBX.MDP3, continuous -> raw_symbol is not a supported combination, so we:
    #   continuous -> instrument_id -> raw_symbol
    # using a date range of [date, date+1) to satisfy API constraints.
    end_date = date + datetime.timedelta(days=1)

    try:
        resolved1 = client.symbology.resolve(
            dataset=dataset,
            symbols=[continuous_symbol],
            stype_in="continuous",
            stype_out="instrument_id",
            start_date=date,
            end_date=end_date,
        )
    except Exception:
        return None

    try:
        payload1 = resolved1.get("result", resolved1)
        inst_entries = payload1.get(continuous_symbol)
        if not inst_entries or not isinstance(inst_entries, list):
            return None
        inst_id = inst_entries[0].get("s") if isinstance(inst_entries[0], dict) else None
        if inst_id is None:
            return None

        resolved2 = client.symbology.resolve(
            dataset=dataset,
            symbols=[inst_id],
            stype_in="instrument_id",
            stype_out="raw_symbol",
            start_date=date,
            end_date=end_date,
        )
        payload2 = resolved2.get("result", resolved2)

        # payload2 is keyed by instrument_id as a string.
        key = str(inst_id)
        raw_entries = payload2.get(key)
        if not raw_entries or not isinstance(raw_entries, list):
            return None
        raw_symbol = raw_entries[0].get("s") if isinstance(raw_entries[0], dict) else None
        if isinstance(raw_symbol, str) and raw_symbol:
            return raw_symbol.strip()
    except Exception:
        return None

    return None


def download_date(client, dataset: str, schema: str, symbol: str,
                  date: datetime.date, cache_dir: str,
                  auto_confirm: bool = False) -> Path:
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

    if auto_confirm:
        print("Proceed with download? [y/N]: y")
    else:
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
                         schema: str,
                         expected_entry_price: float | None = None,
                         auto_confirm: bool = False) -> pd.DataFrame:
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
    trade_date = trade_timestamp.date()
    for date in required_dates:
        cache_path = get_cache_path(cache_dir, cache_sym, date.strftime("%Y%m%d"))
        if not cache_path.exists():
            download_date(
                client, dataset, schema, symbol, date, cache_dir,
                auto_confirm=auto_confirm,
            )
        df = pd.read_parquet(cache_path)
        df = _maybe_scale_fixed_point_prices(df)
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
    ticks = combined[mask].copy()

    # Debug: for this trade, print the raw contract resolved from the continuous
    # symbol and 5 bid samples from the *actual loaded tick window*.
    if expected_entry_price is not None and not ticks.empty:
        resolved_raw = resolve_front_month_symbol(client, dataset, trade_date, symbol)
        sample_bids = (
            ticks["bid_px_00"].head(5).to_list()
            if "bid_px_00" in ticks.columns
            else []
        )
        first_bid = sample_bids[0] if sample_bids else None
        diff_pct = (
            (abs(first_bid - expected_entry_price) / expected_entry_price) * 100
            if first_bid is not None and expected_entry_price
            else None
        )
        print(
            "\nDEBUG (continuous back-adjust check):"
            f"\n  Continuous symbol: {symbol}"
            f"\n  Trade date: {trade_date}"
            f"\n  Resolved raw contract: {resolved_raw}"
            f"\n  CSV entry_price: {expected_entry_price}"
            f"\n  Tick bid_px_00 first 5 samples (loaded window): {sample_bids}"
            f"\n  First bid vs CSV entry diff: {diff_pct:.3f}%"
            if diff_pct is not None
            else ""
        )

    return ticks
