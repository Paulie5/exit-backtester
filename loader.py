"""
loader.py
Parses the TraderSync CSV export and the YAML config file.
"""

import yaml
import pandas as pd
import datetime
import itertools
import os
from zoneinfo import ZoneInfo
from replay_engine import Variant, Level


def load_config(config_path: str) -> dict:
    with open(config_path, "r") as f:
        config = yaml.safe_load(f)

    db_cfg = config.get("databento", {})
    configured_key = str(db_cfg.get("api_key", "")).strip()
    if configured_key in {"", "YOUR_API_KEY_HERE", "${DATABENTO_API_KEY}"}:
        env_key = os.getenv("DATABENTO_API_KEY", "").strip()
        if not env_key:
            raise ValueError(
                "Databento API key missing. Set databento.api_key in config or "
                "export DATABENTO_API_KEY."
            )
        db_cfg["api_key"] = env_key
        config["databento"] = db_cfg

    return config


def parse_variants(config: dict) -> list[Variant]:
    variants = []
    EPS = 1e-9

    def fmt_r(value: float) -> str:
        return f"{float(value):.1f}"

    def frange_inclusive(start: float, end: float, step: float) -> list[float]:
        if step <= 0:
            raise ValueError(f"Increment must be > 0, got {step}.")
        values = []
        i = 0
        current = start
        while current <= end + EPS:
            values.append(round(current, 10))
            i += 1
            current = start + i * step
        return values

    for v in config["variants"]:
        if v["mode"] == "fixed":
            increment = float(v["increment"])
            trail_start, trail_end = float(v["trail_range"][0]), float(v["trail_range"][1])
            trails = frange_inclusive(trail_start, trail_end, increment)

            has_target_range = "target_range" in v and v["target_range"] is not None
            if not has_target_range:
                # Fixed, no target block
                for trail in trails:
                    variants.append(Variant(
                        name=f"Fixed trail {fmt_r(trail)}R, no target",
                        mode="fixed",
                        trail=trail,
                        hard_target=None,
                    ))
            else:
                # Fixed, with target block
                target_start, target_end = float(v["target_range"][0]), float(v["target_range"][1])
                targets = frange_inclusive(target_start, target_end, increment)
                for trail, target in itertools.product(trails, targets):
                    if target <= trail:
                        continue
                    variants.append(Variant(
                        name=f"Fixed trail {fmt_r(trail)}R, target {fmt_r(target)}R",
                        mode="fixed",
                        trail=trail,
                        hard_target=target,
                    ))
        elif v["mode"] == "stepped":
            increment = float(v["increment"])
            max_levels = int(v["max_levels"])
            include_no_target = bool(v.get("include_no_target", False))
            if max_levels < 1:
                raise ValueError(f"Stepped max_levels must be >= 1, got {max_levels}.")

            start_vals = frange_inclusive(float(v["start_range"][0]), float(v["start_range"][1]), increment)
            trailing_vals = frange_inclusive(float(v["trailing_range"][0]), float(v["trailing_range"][1]), increment)
            target_vals = frange_inclusive(float(v["target_range"][0]), float(v["target_range"][1]), increment)
            hard_targets = target_vals + ([None] if include_no_target else [])

            # Generate all valid level sets with 1..max_levels levels.
            level_sets: list[list[Level]] = []
            for level_count in range(1, max_levels + 1):
                for starts in itertools.combinations(start_vals, level_count):
                    valid_start = all(
                        (starts[i] - starts[i - 1]) >= (increment - EPS)
                        for i in range(1, level_count)
                    )
                    if not valid_start:
                        continue
                    for trailings in itertools.combinations(sorted(trailing_vals, reverse=True), level_count):
                        valid_trailing = all(
                            (trailings[i - 1] - trailings[i]) >= (increment - EPS)
                            for i in range(1, level_count)
                        )
                        if not valid_trailing:
                            continue

                        levels = [
                            Level(start=float(starts[i]), trailing=float(trailings[i]), step=0.1)
                            for i in range(level_count)
                        ]
                        level_sets.append(levels)

            for levels in level_sets:
                level_parts = []
                for idx, lv in enumerate(levels):
                    prefix = "At" if idx == 0 else "at"
                    level_parts.append(f"{prefix} {fmt_r(lv.start)}R trail {fmt_r(lv.trailing)}R")
                base_name = ", ".join(level_parts)

                first_trailing = levels[0].trailing
                for hard_target in hard_targets:
                    if hard_target is not None and hard_target <= first_trailing:
                        continue
                    name = (
                        f"{base_name}, no target"
                        if hard_target is None
                        else f"{base_name}, target {fmt_r(hard_target)}R"
                    )
                    variants.append(Variant(
                        name=name,
                        mode="stepped",
                        hard_target=hard_target,
                        levels=levels,
                    ))
            stepped_variant_count = sum(
                1
                for variant in variants
                if variant.mode == "stepped"
            )
            print(
                f"Generated {len(level_sets):,} valid level sets, "
                f"{stepped_variant_count:,} stepped variants total"
            )
        else:
            raise ValueError(f"Unknown variant mode: {v['mode']}")
    return variants


def load_trades(csv_path: str, cfg: dict) -> list[dict]:
    """
    Reads the trades CSV and returns a list of trade dicts.
    Column names are driven entirely by the csv section of config.yaml.
    """
    c = cfg["csv"]
    df = pd.read_csv(csv_path, dtype=str)
    df.columns = df.columns.str.strip()

    def csv_row_num(df_index) -> str:
        # Usually +2 because pandas indices are 0-based and CSV row 1 is the header.
        try:
            return str(int(df_index) + 2)
        except Exception:
            return str(df_index)

    trades = []
    for i, row in df.iterrows():
        try:
            date_str = row[c["date_col"]].strip()
            time_str = row[c["entry_time_col"]].strip()
            local_dt = datetime.datetime.strptime(
                f"{date_str} {time_str}",
                "%d-%m-%Y %H:%M",
            ).replace(tzinfo=ZoneInfo("Europe/London"))
            timestamp = local_dt.astimezone(datetime.timezone.utc)

            entry_price = float(row[c["entry_price_col"]])
            stop_loss = float(row[c["stop_loss_col"]])
            direction = row[c["direction_col"]].strip().lower()
            tags_raw = row.get(c["tags_col"], "")
            tags = [t.strip() for t in str(tags_raw).split(",") if t.strip()]
            _ = row[c["exit_price_col"]]
            _ = row[c["exit_time_col"]]

            if direction not in {"long", "short"}:
                raise ValueError(
                    f"invalid direction '{row[c['direction_col']]}' "
                    f"(expected 'long' or 'short')"
                )
            if entry_price <= 0 or stop_loss <= 0:
                raise ValueError(
                    f"non-positive price detected (entry={entry_price}, stop={stop_loss})"
                )
            if direction == "long" and stop_loss >= entry_price:
                raise ValueError(
                    f"long trade has stop_loss >= entry_price "
                    f"({stop_loss} >= {entry_price})"
                )
            if direction == "short" and stop_loss <= entry_price:
                raise ValueError(
                    f"short trade has stop_loss <= entry_price "
                    f"({stop_loss} <= {entry_price})"
                )

            one_r = abs(entry_price - stop_loss)
            if entry_price > 0 and (one_r / entry_price) > 0.10:
                print(
                    f"WARNING: CSV row {csv_row_num(i)} has unusually large 1R "
                    f"({one_r:.2f} points, {one_r / entry_price:.1%} of entry). "
                    "Check entry and stop mapping."
                )

            trades.append({
                "index": i,
                "timestamp": timestamp,
                "entry_price": entry_price,
                "stop_loss": stop_loss,
                "direction": direction,
                "tags": tags,
            })
        except Exception as e:
            print(f"WARNING: Skipping CSV row {csv_row_num(i)}: {e}")

    print(f"Loaded {len(trades)} trades from {csv_path}")
    return trades
