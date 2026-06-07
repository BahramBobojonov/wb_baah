from __future__ import annotations

import argparse
import json
from datetime import datetime
from pathlib import Path

import pandas as pd
from pandas.errors import EmptyDataError


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build query-level competition mart from public SERP snapshots and query-frequency CSV."
    )
    parser.add_argument(
        "--bronze-dir",
        default="",
        help="Bronze directory with public_competitor/public or public_feedbacks/public. Used as the main/latest snapshot.",
    )
    parser.add_argument(
        "--public-dir",
        default="",
        help="Direct directory containing public/serp_products.csv files or the public directory itself.",
    )
    parser.add_argument(
        "--history-root",
        action="append",
        default=[],
        help="Optional root to scan recursively for additional serp_products.csv snapshots for position dynamics. Can be repeated.",
    )
    parser.add_argument(
        "--query-frequency-dir",
        action="append",
        default=[],
        help="Directory with wb_search_queries.csv. Can be repeated.",
    )
    parser.add_argument(
        "--query-frequency-csv",
        action="append",
        default=[],
        help="Direct wb_search_queries.csv path. Can be repeated.",
    )
    parser.add_argument("--friend-name", default="Comfort Base", help="Friend brand/supplier name to track in SERP.")
    parser.add_argument("--top-n", type=int, default=100, help="SERP top N to use. Default: 100.")
    parser.add_argument("--output-dir", default="", help="Output directory. Default: <bronze-dir>/query_competition_mart.")
    return parser.parse_args()


def norm_text(value) -> str:
    return " ".join(str(value or "").strip().lower().split())


def to_num(series, default=0.0):
    return pd.to_numeric(series, errors="coerce").fillna(default)


def csv_delimiter(path: Path) -> str:
    lines = path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    if not lines:
        return ","
    first_line = lines[0]
    return ";" if first_line.count(";") > first_line.count(",") else ","


def read_csv(path: Path) -> pd.DataFrame:
    if not path.exists() or path.stat().st_size == 0:
        return pd.DataFrame()
    try:
        return pd.read_csv(path, sep=csv_delimiter(path), encoding="utf-8-sig", low_memory=False)
    except EmptyDataError:
        return pd.DataFrame()


def resolve_public_dir(args: argparse.Namespace) -> Path:
    if args.public_dir:
        public_dir = Path(args.public_dir)
        if (public_dir / "serp_products.csv").exists():
            return public_dir
        if (public_dir / "public" / "serp_products.csv").exists():
            return public_dir / "public"
        raise FileNotFoundError(f"Cannot find serp_products.csv in {public_dir}")
    if args.bronze_dir:
        bronze = Path(args.bronze_dir)
        candidates = [
            bronze / "public_competitor" / "public",
            bronze / "public_feedbacks" / "public",
            bronze / "public",
        ]
        for candidate in candidates:
            if (candidate / "serp_products.csv").exists():
                return candidate
        raise FileNotFoundError(f"Cannot find public/serp_products.csv under {bronze}")
    default = Path("output") / "feedback_texts_from_presets_20260605" / "bronze" / "public_feedbacks" / "public"
    if (default / "serp_products.csv").exists():
        return default
    raise SystemExit("Pass --bronze-dir or --public-dir.")


def serp_paths_for_history(public_dir: Path, history_roots: list[str]) -> list[Path]:
    paths: list[Path] = []
    latest = public_dir / "serp_products.csv"
    if latest.exists():
        paths.append(latest)
    for root_text in history_roots:
        root = Path(root_text)
        if not root.exists():
            continue
        for path in root.rglob("serp_products.csv"):
            if path not in paths:
                paths.append(path)
    return paths


def load_serp(path: Path, source_path: bool = False) -> pd.DataFrame:
    df = read_csv(path)
    if df.empty:
        return df
    required = ["query", "dest_label", "nm_id", "global_position"]
    for col in required:
        if col not in df.columns:
            df[col] = ""
    df["query_norm_key"] = df["query"].map(norm_text)
    df["dest_label"] = df["dest_label"].astype(str).fillna("")
    df["nm_id"] = to_num(df["nm_id"], 0).astype("int64")
    df["global_position"] = to_num(df["global_position"], 0)
    if "snapshot_ts" in df.columns:
        df["snapshot_dt"] = pd.to_datetime(df["snapshot_ts"], errors="coerce")
    else:
        df["snapshot_dt"] = pd.NaT
    if source_path:
        df["serp_source_path"] = str(path)
    return df[df["nm_id"] > 0].copy()


def load_latest_serp(public_dir: Path) -> pd.DataFrame:
    df = load_serp(public_dir / "serp_products.csv")
    if df.empty:
        raise SystemExit(f"serp_products.csv is empty: {public_dir / 'serp_products.csv'}")
    numeric_cols = [
        "page",
        "position_on_page",
        "total_catalog",
        "rating",
        "reviewRating",
        "feedbacks",
        "price_rub",
        "basic_price_rub",
        "discount_percent",
        "totalQuantity",
        "time1",
        "time2",
        "is_advert",
        "panelPromoId",
    ]
    for col in numeric_cols:
        if col in df.columns:
            df[col] = to_num(df[col], 0)
    if "is_advert" not in df.columns:
        df["is_advert"] = 0
    if "panelPromoId" not in df.columns:
        df["panelPromoId"] = 0
    if "brand" not in df.columns:
        df["brand"] = ""
    if "supplier" not in df.columns:
        df["supplier"] = ""
    if "name" not in df.columns:
        df["name"] = ""
    if "total_catalog" not in df.columns:
        df["total_catalog"] = 0
    return df


def resolve_query_frequency_paths(args: argparse.Namespace, public_dir: Path) -> list[Path]:
    paths = [Path(path) for path in args.query_frequency_csv]
    for directory in args.query_frequency_dir:
        root = Path(directory)
        if root.is_file():
            paths.append(root)
        elif root.exists():
            paths.extend(sorted(root.rglob("wb_search_queries.csv")))
    bronze = public_dir.parent.parent
    candidate = bronze / "query_frequency" / "wb_search_queries.csv"
    if candidate.exists():
        paths.append(candidate)
    sibling = bronze.parent / "query_frequency" / "wb_search_queries.csv"
    if sibling.exists():
        paths.append(sibling)
    # Keep order and remove duplicates.
    result = []
    seen = set()
    for path in paths:
        key = str(path.resolve()) if path.exists() else str(path)
        if path.exists() and key not in seen:
            seen.add(key)
            result.append(path)
    return result


def load_query_frequency(paths: list[Path]) -> pd.DataFrame:
    frames = []
    for path in paths:
        df = read_csv(path)
        if df.empty or "search_query" not in df.columns:
            continue
        df["query_norm_key"] = df["search_query"].map(norm_text)
        df["query_count"] = to_num(df.get("query_count", 0), 0)
        df["avg_queries_per_day"] = to_num(df.get("avg_queries_per_day", 0), 0)
        df["query_count_delta_percent"] = to_num(df.get("query_count_delta_percent", 0), 0)
        frames.append(df)
    if not frames:
        return pd.DataFrame()
    combined = pd.concat(frames, ignore_index=True)
    if "period_grain" not in combined.columns:
        combined["period_grain"] = "unknown"
    grain_priority = {
        "quarter": 5,
        "month": 4,
        "week": 3,
        "yesterday": 2,
        "unknown": 1,
    }
    combined["grain_priority"] = combined["period_grain"].map(lambda item: grain_priority.get(str(item), 0))
    combined = combined.sort_values(["query_norm_key", "grain_priority", "query_count"], ascending=[True, False, False])
    best = combined.drop_duplicates("query_norm_key", keep="first")[
        [
            "query_norm_key",
            "search_query",
            "period_grain",
            "period_from",
            "period_to",
            "query_count",
            "avg_queries_per_day",
            "query_count_delta_percent",
        ]
    ].rename(
        columns={
            "search_query": "frequency_source_query",
            "period_grain": "frequency_period_grain",
            "period_from": "frequency_period_from",
            "period_to": "frequency_period_to",
        }
    )
    pivots = []
    for grain in ["yesterday", "week", "month", "quarter"]:
        part = combined[combined["period_grain"].astype(str).eq(grain)]
        if part.empty:
            continue
        part = part.sort_values(["query_norm_key", "query_count"], ascending=[True, False]).drop_duplicates("query_norm_key")
        pivots.append(part[["query_norm_key", "query_count"]].rename(columns={"query_count": f"query_count_{grain}"}))
    result = best
    for part in pivots:
        result = result.merge(part, on="query_norm_key", how="left")
    return result


def build_top100_details(latest: pd.DataFrame, top_n: int, friend_name: str) -> pd.DataFrame:
    top = latest[latest["global_position"].between(1, top_n)].copy()
    friend_key = norm_text(friend_name)
    top["is_friend"] = (
        top["brand"].map(norm_text).eq(friend_key)
        | top["supplier"].map(norm_text).eq(friend_key)
    ).astype(int)
    top["is_advert"] = ((to_num(top.get("is_advert", 0), 0) > 0) | (to_num(top.get("panelPromoId", 0), 0) > 0)).astype(int)
    keep = [
        "snapshot_ts",
        "query",
        "normquery",
        "dest_label",
        "dest",
        "page",
        "position_on_page",
        "global_position",
        "nm_id",
        "name",
        "brand",
        "supplier",
        "price_rub",
        "basic_price_rub",
        "discount_percent",
        "feedbacks",
        "rating",
        "reviewRating",
        "is_advert",
        "panelPromoId",
        "totalQuantity",
        "time1",
        "time2",
        "wh_name",
        "is_friend",
    ]
    for col in keep:
        if col not in top.columns:
            top[col] = ""
    return top[keep].sort_values(["query", "dest_label", "global_position", "nm_id"])


def named_agg(group: pd.DataFrame) -> dict:
    prices = to_num(group.get("price_rub", 0), 0)
    prices = prices[prices > 0]
    feedbacks = to_num(group.get("feedbacks", 0), 0)
    rating = to_num(group.get("rating", 0), 0)
    review_rating = to_num(group.get("reviewRating", 0), 0)
    ad = to_num(group.get("is_advert", 0), 0)
    supplier = group.get("supplier", pd.Series([], dtype=str)).astype(str)
    nm_count = int(group["nm_id"].nunique())
    top_supplier_share = 0.0
    if len(supplier) > 0:
        counts = supplier[supplier.ne("")].value_counts()
        if not counts.empty:
            top_supplier_share = float(counts.iloc[0] / max(len(group), 1))
    return {
        "top100_rows": int(len(group)),
        "top100_unique_nm": nm_count,
        "price_min_top100": float(prices.min()) if not prices.empty else None,
        "price_p25_top100": float(prices.quantile(0.25)) if not prices.empty else None,
        "price_median_top100": float(prices.median()) if not prices.empty else None,
        "price_avg_top100": float(prices.mean()) if not prices.empty else None,
        "price_p75_top100": float(prices.quantile(0.75)) if not prices.empty else None,
        "price_max_top100": float(prices.max()) if not prices.empty else None,
        "feedbacks_median_top100": float(feedbacks.median()) if len(feedbacks) else None,
        "feedbacks_avg_top100": float(feedbacks.mean()) if len(feedbacks) else None,
        "feedbacks_min_top100": float(feedbacks.min()) if len(feedbacks) else None,
        "feedbacks_max_top100": float(feedbacks.max()) if len(feedbacks) else None,
        "rating_avg_top100": float(rating[rating > 0].mean()) if (rating > 0).any() else None,
        "review_rating_avg_top100": float(review_rating[review_rating > 0].mean()) if (review_rating > 0).any() else None,
        "ad_count_top100": int((ad > 0).sum()),
        "ad_share_top100": float((ad > 0).mean()) if len(ad) else None,
        "top_supplier_share_top100": top_supplier_share,
    }


def build_position_dynamics(paths: list[Path], friend_name: str, top_n: int) -> pd.DataFrame:
    frames = [load_serp(path, source_path=True) for path in paths]
    frames = [frame for frame in frames if not frame.empty]
    if not frames:
        return pd.DataFrame()
    hist = pd.concat(frames, ignore_index=True)
    for col in ["brand", "supplier"]:
        if col not in hist.columns:
            hist[col] = ""
    friend_key = norm_text(friend_name)
    hist = hist[
        hist["brand"].map(norm_text).eq(friend_key)
        | hist["supplier"].map(norm_text).eq(friend_key)
    ].copy()
    if hist.empty:
        return pd.DataFrame()
    hist = hist[hist["global_position"] > 0].copy()
    # One best friend position per query/dest/snapshot.
    snap = (
        hist.sort_values(["query_norm_key", "dest_label", "snapshot_dt", "global_position"])
        .groupby(["query_norm_key", "dest_label", "snapshot_ts"], dropna=False)
        .first()
        .reset_index()
    )
    rows = []
    for (query_key, dest_label), group in snap.groupby(["query_norm_key", "dest_label"], dropna=False):
        group = group.sort_values(["snapshot_dt", "snapshot_ts"])
        latest = group.iloc[-1]
        previous = group.iloc[-2] if len(group) > 1 else None
        positions = to_num(group["global_position"], 0)
        rows.append(
            {
                "query_norm_key": query_key,
                "dest_label": dest_label,
                "friend_position_latest": float(latest["global_position"]),
                "friend_nm_id_latest": int(latest["nm_id"]),
                "friend_name_latest": latest.get("name", ""),
                "friend_brand_latest": latest.get("brand", ""),
                "friend_supplier_latest": latest.get("supplier", ""),
                "friend_snapshot_latest": latest.get("snapshot_ts", ""),
                "friend_position_previous": float(previous["global_position"]) if previous is not None else None,
                "friend_snapshot_previous": previous.get("snapshot_ts", "") if previous is not None else "",
                "friend_position_delta": (
                    float(latest["global_position"]) - float(previous["global_position"]) if previous is not None else None
                ),
                "friend_position_observations": int(len(group)),
                "friend_position_best_seen": float(positions.min()) if len(positions) else None,
                "friend_position_avg_seen": float(positions.mean()) if len(positions) else None,
                "friend_position_std_seen": float(positions.std(ddof=0)) if len(positions) > 1 else 0.0,
                "friend_in_top100_latest": int(float(latest["global_position"]) <= top_n),
            }
        )
    return pd.DataFrame(rows)


def build_summary(latest: pd.DataFrame, top_details: pd.DataFrame, dynamics: pd.DataFrame, frequency: pd.DataFrame) -> pd.DataFrame:
    top = top_details.copy()
    grouped_rows = []
    for (query, dest_label), group in top.groupby(["query", "dest_label"], dropna=False):
        base = named_agg(group)
        first = group.iloc[0]
        base.update(
            {
                "snapshot_ts": first.get("snapshot_ts", ""),
                "query": query,
                "query_norm_key": norm_text(query),
                "normquery": first.get("normquery", ""),
                "dest_label": dest_label,
                "dest": first.get("dest", ""),
            }
        )
        grouped_rows.append(base)
    summary = pd.DataFrame(grouped_rows)
    if summary.empty:
        return summary

    totals = latest.groupby(["query", "dest_label"], dropna=False).agg(
        found_products_total=("total_catalog", "max"),
    ).reset_index()
    summary = summary.merge(totals, on=["query", "dest_label"], how="left")
    if not dynamics.empty:
        summary = summary.merge(dynamics, on=["query_norm_key", "dest_label"], how="left")
    if not frequency.empty:
        summary = summary.merge(frequency, on="query_norm_key", how="left")
    else:
        summary["query_count"] = None
        summary["avg_queries_per_day"] = None
    # Demand fallback for sorting: true query count when present, otherwise found products.
    if "query_count" not in summary.columns:
        summary["query_count"] = None
    summary["demand_signal"] = to_num(summary["query_count"], 0)
    summary.loc[summary["demand_signal"].eq(0), "demand_signal"] = to_num(summary.get("found_products_total", 0), 0)
    summary["competition_barrier_score"] = (
        to_num(summary.get("feedbacks_median_top100", 0), 0) * 0.6
        + to_num(summary.get("ad_share_top100", 0), 0) * 1000
        + to_num(summary.get("top_supplier_share_top100", 0), 0) * 500
    )
    columns = [
        "snapshot_ts",
        "query",
        "normquery",
        "dest_label",
        "dest",
        "frequency_source_query",
        "frequency_period_grain",
        "frequency_period_from",
        "frequency_period_to",
        "query_count",
        "query_count_yesterday",
        "query_count_week",
        "query_count_month",
        "query_count_quarter",
        "avg_queries_per_day",
        "query_count_delta_percent",
        "found_products_total",
        "top100_rows",
        "top100_unique_nm",
        "price_min_top100",
        "price_p25_top100",
        "price_median_top100",
        "price_avg_top100",
        "price_p75_top100",
        "price_max_top100",
        "feedbacks_median_top100",
        "feedbacks_avg_top100",
        "feedbacks_min_top100",
        "feedbacks_max_top100",
        "rating_avg_top100",
        "review_rating_avg_top100",
        "ad_count_top100",
        "ad_share_top100",
        "top_supplier_share_top100",
        "friend_position_latest",
        "friend_nm_id_latest",
        "friend_name_latest",
        "friend_brand_latest",
        "friend_supplier_latest",
        "friend_snapshot_latest",
        "friend_position_previous",
        "friend_snapshot_previous",
        "friend_position_delta",
        "friend_position_observations",
        "friend_position_best_seen",
        "friend_position_avg_seen",
        "friend_position_std_seen",
        "friend_in_top100_latest",
        "demand_signal",
        "competition_barrier_score",
    ]
    for col in columns:
        if col not in summary.columns:
            summary[col] = None
    return summary[columns].sort_values(["demand_signal", "query", "dest_label"], ascending=[False, True, True])


def write_csv(path: Path, df: pd.DataFrame) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(path, index=False, sep=";", encoding="utf-8-sig")


def main() -> None:
    args = parse_args()
    public_dir = resolve_public_dir(args)
    output_dir = Path(args.output_dir) if args.output_dir else public_dir.parent / "query_competition_mart"
    latest = load_latest_serp(public_dir)
    history_paths = serp_paths_for_history(public_dir, args.history_root)
    top_details = build_top100_details(latest, args.top_n, args.friend_name)
    dynamics = build_position_dynamics(history_paths, args.friend_name, args.top_n)
    frequency_paths = resolve_query_frequency_paths(args, public_dir)
    frequency = load_query_frequency(frequency_paths)
    summary = build_summary(latest, top_details, dynamics, frequency)

    write_csv(output_dir / "query_competition_summary.csv", summary)
    write_csv(output_dir / "query_competition_top100.csv", top_details)
    if not dynamics.empty:
        write_csv(output_dir / "query_friend_position_dynamics.csv", dynamics)
    manifest = {
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "public_dir": str(public_dir.resolve()),
        "output_dir": str(output_dir.resolve()),
        "friend_name": args.friend_name,
        "top_n": args.top_n,
        "history_serp_files": [str(path.resolve()) for path in history_paths],
        "query_frequency_files": [str(path.resolve()) for path in frequency_paths],
        "rows": {
            "query_competition_summary": int(len(summary)),
            "query_competition_top100": int(len(top_details)),
            "query_friend_position_dynamics": int(len(dynamics)),
        },
        "notes": [
            "query_count columns come from WB search query Excel imports when available.",
            "found_products_total comes from public SERP total_catalog and is not the same as demand frequency.",
            "friend position dynamics needs multiple SERP snapshots in --history-root; with one snapshot only latest position is available.",
        ],
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "run_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print("=" * 80)
    print(f"Public dir: {public_dir.resolve()}")
    print(f"Output dir: {output_dir.resolve()}")
    print(f"Summary rows: {len(summary)}")
    print(f"Top100 rows: {len(top_details)}")
    print(f"Friend dynamics rows: {len(dynamics)}")


if __name__ == "__main__":
    main()
