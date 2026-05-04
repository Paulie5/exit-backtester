"""
replay_engine.py
Replays each trade tick-by-tick under every configured exit variant.
Returns per-trade outcomes for all variants.
"""

import math
from dataclasses import dataclass, field
from typing import Optional

import numpy as np
import pandas as pd


@dataclass
class Level:
    start: float       # R-multiple at which this level activates
    trailing: float    # Trail distance in R when level is active
    step: float        # Stop advances in this R increment


@dataclass
class Variant:
    name: str
    mode: str                          # trailing_stop_no_target, trailing_stop_with_target,
                                       # target_only, stepped, or breakeven_stop_with_target
    trail: Optional[float] = None      # trailing stop modes: trail distance in R
    hard_target: Optional[float] = None
    levels: list = field(default_factory=list)  # stepped mode only
    breakeven_trigger: Optional[float] = None  # breakeven_stop_with_target: MFE R to move stop to 0R once


@dataclass
class TradeResult:
    trade_index: int
    variant_name: str
    entry_price: float
    direction: str
    one_r: float
    exit_price: float
    exit_reason: str   # 'trail', 'target', 'initial_stop', 'breakeven_stop', or 'end_of_data'
    outcome_r: float
    mfe_r: float       # max favourable excursion in R


def _sign(direction: str) -> int:
    normalized = direction.strip().lower()
    if normalized == "long":
        return 1
    if normalized == "short":
        return -1
    raise ValueError(f"Invalid direction '{direction}'. Expected 'long' or 'short'.")


def replay_trade(trade: dict, ticks: pd.DataFrame, variant: Variant) -> TradeResult:
    """
    Replays a single trade under a single variant.

    trade dict keys:
        entry_price, stop_loss, direction, index (row number)

    ticks: DataFrame with columns bid_px_00, ask_px_00 indexed by timestamp.
    """
    entry = trade["entry_price"]
    stop_loss = trade["stop_loss"]
    direction = trade["direction"].strip().lower()
    trade_index = trade["index"]
    sign = _sign(direction)
    one_r = abs(entry - stop_loss)

    if one_r == 0:
        raise ValueError(f"Trade {trade_index}: 1R is zero — entry and stop loss are identical.")

    if variant.mode == "target_only" and variant.hard_target is None:
        raise ValueError(f"Trade {trade_index}: target_only variant '{variant.name}' requires hard_target.")
    if variant.mode in ("trailing_stop_no_target", "trailing_stop_with_target") and variant.trail is None:
        raise ValueError(f"Trade {trade_index}: variant '{variant.name}' requires trail distance.")
    if variant.mode == "breakeven_stop_with_target":
        if variant.breakeven_trigger is None or variant.hard_target is None:
            raise ValueError(
                f"Trade {trade_index}: breakeven_stop_with_target variant '{variant.name}' "
                "requires breakeven_trigger and hard_target."
            )

    # ------------------------------------------------------------------ #
    # Initialise state
    # ------------------------------------------------------------------ #
    high_watermark_r = 0.0   # best excursion achieved, in R
    stop_r = -1.0            # stop level in R relative to entry (starts at -1R = initial stop)
    mfe_r = 0.0
    breakeven_armed = False  # breakeven_stop_with_target: stop moved once to 0R

    # For stepped mode: track which level is active and current trail distance
    active_level_idx = -1    # -1 = no level active yet
    current_trail_r = None   # set when first level activates

    def compute_fixed_stop_r(wm_r: float, trail_r: float) -> float:
        """Stop in R = watermark - trail distance, floored at initial stop."""
        return max(-1.0, wm_r - trail_r)

    def compute_stepped_stop_r(wm_r: float, levels: list, active_idx: int, trail_r: float) -> float:
        """
        Stop steps up in discrete step increments.
        Number of steps taken = floor((wm_r - level.start) / level.step)
        Stop = level.start - trail_r + steps_taken * step
        But never below -1R.
        """
        if active_idx < 0 or trail_r is None:
            return -1.0
        level = levels[active_idx]
        steps_taken = math.floor((wm_r - level.start) / level.step)
        raw_stop = (level.start - trail_r) + steps_taken * level.step
        return max(-1.0, raw_stop)

    # ------------------------------------------------------------------ #
    # Tick loop (NumPy arrays — avoids pandas iterrows() per-row overhead)
    # ------------------------------------------------------------------ #
    if ticks.empty:
        n = 0
        bids = np.empty(0, dtype=np.float64)
        asks = np.empty(0, dtype=np.float64)
    else:
        try:
            bids = np.ascontiguousarray(
                ticks["bid_px_00"].to_numpy(dtype=np.float64, copy=False)
            )
            asks = np.ascontiguousarray(
                ticks["ask_px_00"].to_numpy(dtype=np.float64, copy=False)
            )
        except KeyError as e:
            raise ValueError(
                f"Trade {trade_index}: ticks DataFrame missing required column: {e}"
            ) from e
        n = int(bids.shape[0])
        if asks.shape[0] != n:
            raise ValueError(
                f"Trade {trade_index}: bid_px_00 and ask_px_00 length mismatch "
                f"({n} vs {asks.shape[0]})."
            )

    for i in range(n):
        bid = bids[i]
        ask = asks[i]
        if not (np.isfinite(bid) and np.isfinite(ask)):
            continue

        # Price in R relative to entry
        if direction == "long":
            current_r = (ask - entry) / one_r
            trigger_price = bid   # stop triggered by bid falling to stop level
        else:
            current_r = (entry - bid) / one_r
            trigger_price = ask   # stop triggered by ask rising to stop level

        # Update high watermark
        if current_r > high_watermark_r:
            high_watermark_r = current_r
        if high_watermark_r > mfe_r:
            mfe_r = high_watermark_r

        # ---------------------------------------------------------------- #
        # Determine stop level in R
        # ---------------------------------------------------------------- #
        if variant.mode == "target_only":
            pass  # stop stays at initial -1R; no trailing
        elif variant.mode in ("trailing_stop_no_target", "trailing_stop_with_target"):
            stop_r = compute_fixed_stop_r(high_watermark_r, variant.trail)

        elif variant.mode == "breakeven_stop_with_target":
            if not breakeven_armed and high_watermark_r >= variant.breakeven_trigger:
                stop_r = 0.0
                breakeven_armed = True

        elif variant.mode == "stepped":
            levels = variant.levels

            # Check if a new level should activate
            # Levels activate in order; each level's start must be reached
            next_level_idx = active_level_idx + 1
            while next_level_idx < len(levels):
                next_level = levels[next_level_idx]
                if high_watermark_r >= next_level.start:
                    # Activate this level — but only if it would not push stop back
                    candidate_stop = compute_stepped_stop_r(
                        high_watermark_r, levels, next_level_idx, next_level.trailing
                    )
                    if candidate_stop >= stop_r:
                        active_level_idx = next_level_idx
                        current_trail_r = next_level.trailing
                        stop_r = candidate_stop
                    next_level_idx += 1
                else:
                    break

            # Recalculate stop under active level
            if active_level_idx >= 0:
                candidate = compute_stepped_stop_r(
                    high_watermark_r, levels, active_level_idx, current_trail_r
                )
                stop_r = max(stop_r, candidate)   # stop never moves back

        # ---------------------------------------------------------------- #
        # Check hard target (uses favourable price: ask for long, bid for short)
        # ---------------------------------------------------------------- #
        if variant.hard_target is not None:
            if high_watermark_r >= variant.hard_target:
                target_price = entry + sign * variant.hard_target * one_r
                outcome_r = variant.hard_target
                return TradeResult(
                    trade_index=trade_index,
                    variant_name=variant.name,
                    entry_price=entry,
                    direction=direction,
                    one_r=one_r,
                    exit_price=target_price,
                    exit_reason="target",
                    outcome_r=outcome_r,
                    mfe_r=mfe_r,
                )

        # ---------------------------------------------------------------- #
        # Check trail stop trigger
        # ---------------------------------------------------------------- #
        stop_price = entry + sign * stop_r * one_r
        triggered = (direction == "long" and bid <= stop_price) or \
                    (direction == "short" and ask >= stop_price)

        if triggered:
            outcome_r = (stop_price - entry) / one_r * sign
            if variant.mode == "target_only":
                exit_reason = "initial_stop"
            elif variant.mode == "breakeven_stop_with_target":
                exit_reason = "breakeven_stop" if breakeven_armed and stop_r == 0.0 else "initial_stop"
            else:
                exit_reason = "trail"
            return TradeResult(
                trade_index=trade_index,
                variant_name=variant.name,
                entry_price=entry,
                direction=direction,
                one_r=one_r,
                exit_price=stop_price,
                exit_reason=exit_reason,
                outcome_r=outcome_r,
                mfe_r=mfe_r,
            )

    # ------------------------------------------------------------------ #
    # End of data — close at last available price
    # ------------------------------------------------------------------ #
    if not ticks.empty:
        last = ticks.iloc[-1]
        if direction == "long":
            last_price = float(last["bid_px_00"])
        else:
            last_price = float(last["ask_px_00"])
    else:
        last_price = entry

    outcome_r = (last_price - entry) / one_r * sign
    return TradeResult(
        trade_index=trade_index,
        variant_name=variant.name,
        entry_price=entry,
        direction=direction,
        one_r=one_r,
        exit_price=last_price,
        exit_reason="end_of_data",
        outcome_r=outcome_r,
        mfe_r=mfe_r,
    )


def replay_all(trades: list[dict], tick_loader, variants: list[Variant]) -> list[TradeResult]:
    """
    Runs every trade against every variant.
    tick_loader: callable(trade) -> pd.DataFrame of ticks
    """
    results = []
    total = len(trades)
    for i, trade in enumerate(trades):
        print(f"Replaying trade {i+1}/{total}: {trade['timestamp']} {trade['direction']}")
        try:
            ticks = tick_loader(trade)
        except Exception as e:
            print(f"  WARNING: Could not load ticks for trade {i}: {e}")
            continue

        # One-time debug logging for the first trade only.
        if i == 0:
            try:
                entry_ts = trade.get("timestamp")
                entry_price = trade.get("entry_price")
                if ticks is None or ticks.empty:
                    first_ts = last_ts = None
                    first_bid = first_ask = None
                else:
                    first_ts = ticks.index[0]
                    last_ts = ticks.index[-1]
                    first_bid = ticks["bid_px_00"].iloc[0] if "bid_px_00" in ticks.columns else None
                    first_ask = ticks["ask_px_00"].iloc[0] if "ask_px_00" in ticks.columns else None

                print("\nDEBUG (first trade only):")
                print(f"  Entry timestamp (UTC): {entry_ts.isoformat() if entry_ts else None}")
                print(f"  Tick first/last timestamp: {first_ts} .. {last_ts}")
                print(f"  Entry price (CSV): {entry_price}")
                print(f"  First bid/ask from ticks: bid={first_bid}, ask={first_ask}\n")
            except Exception as e:
                print(f"  DEBUG warning: failed to print first-trade diagnostics: {e}")

        for variant in variants:
            try:
                result = replay_trade(trade, ticks, variant)
                results.append(result)
            except Exception as e:
                print(f"  WARNING: Variant '{variant.name}' failed for trade {i}: {e}")

        print(f"Trade {i + 1}/{total} complete.")

    return results
