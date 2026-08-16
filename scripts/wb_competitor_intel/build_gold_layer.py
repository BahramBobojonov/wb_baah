from __future__ import annotations

import argparse
import json
import math
import uuid
from datetime import datetime
from pathlib import Path

import pandas as pd
from pandas.errors import EmptyDataError

import import_unit_costs_excel
import import_wb_search_queries_excel


REGION_COEFFICIENTS = {
    "moscow_center": 1.25,
    "moscow_west": 1.2,
    "moscow_east": 1.2,
    "tatarstan_kazan": 0.85,
    "sverdlovsk_ekb": 0.8,
    "krasnodar_city": 0.9,
}

FIRST_PAGE_LIMIT = 100


def now_stamp() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S")


def new_run_id(prefix: str) -> str:
    return f"{prefix}_{now_stamp()}_{uuid.uuid4().hex[:8]}"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build Gold analytical marts and feature store from Silver/Bronze CSV files.")
    parser.add_argument("--silver-dir", default="output/silver_full_20260602", help="Silver layer directory.")
    parser.add_argument("--bronze-dir", default="output/bronze_full_20260602", help="Bronze layer directory.")
    parser.add_argument("--input-dir", default=str(Path(__file__).resolve().parent / "input"), help="Mandatory business input layer directory.")
    parser.add_argument("--output-dir", default="", help="Output directory. Default: output/gold_full/run_<stamp>.")
    return parser.parse_args()


def sniff_delimiter(path: Path) -> str:
    if not path.exists() or path.stat().st_size == 0:
        return ","
    sample = path.read_text(encoding="utf-8-sig", errors="replace")[:8192]
    first_line = sample.splitlines()[0] if sample.splitlines() else ""
    return ";" if first_line.count(";") > first_line.count(",") else ","


def read_csv(path: Path) -> pd.DataFrame:
    if not path.exists() or path.stat().st_size == 0:
        return pd.DataFrame()
    try:
        return pd.read_csv(path, sep=sniff_delimiter(path), dtype=str, encoding="utf-8-sig", keep_default_na=False)
    except EmptyDataError:
        return pd.DataFrame()


def write_csv(path: Path, frame: pd.DataFrame) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    frame = add_first_page_aliases(frame)
    frame.to_csv(path, index=False, encoding="utf-8-sig", sep=";")


def add_first_page_aliases(frame: pd.DataFrame) -> pd.DataFrame:
    if frame.empty:
        return frame
    aliases = {
        "top20_products": "top100_products",
        "avg_price_top20": "avg_price_top100",
        "median_price_top20": "median_price_top100",
        "median_feedbacks_top20": "median_feedbacks_top100",
        "weak_top20_count": "weak_top100_count",
        "ad_share_top20": "ad_share_top100",
        "avg_price_top20_public": "avg_price_top100_public",
        "median_feedbacks_top20_public": "median_feedbacks_top100_public",
        "avg_rating_top20": "avg_rating_top100",
        "ad_share_top20_public": "ad_share_top100_public",
        "weak_top20_count_public": "weak_top100_count_public",
        "avg_delivery_time_top20": "avg_delivery_time_top100",
        "stock_available_top20": "stock_available_top100",
    }
    existing = {src: dst for src, dst in aliases.items() if src in frame.columns and dst not in frame.columns}
    if not existing:
        return frame
    result = frame.copy()
    for src, dst in existing.items():
        result[dst] = result[src]
    return result


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


def to_num(series, default=0.0):
    converted = pd.to_numeric(series, errors="coerce")
    if hasattr(converted, "fillna"):
        return converted.fillna(default)
    return default if pd.isna(converted) else converted


def clean_id(series):
    return series.astype(str).str.strip().str.replace(r"\.0$", "", regex=True)


def add_token_owner(frame: pd.DataFrame, default: str = "") -> pd.DataFrame:
    if frame.empty:
        return frame
    result = frame.copy()
    if "token_owner" not in result.columns:
        result["token_owner"] = default
    result["token_owner"] = result["token_owner"].fillna("").astype(str).str.strip()
    return result


def join_keys(left: pd.DataFrame, right: pd.DataFrame, base_keys: list[str]) -> list[str]:
    if "token_owner" in left.columns and "token_owner" in right.columns:
        return ["token_owner", *base_keys]
    return base_keys


def norm_query(series):
    return (
        series.astype(str)
        .str.lower()
        .str.replace("ё", "е", regex=False)
        .str.replace("×", "x", regex=False)
        .str.replace("х", "x", regex=False)
        .str.replace(r"\s+", " ", regex=True)
        .str.strip()
    )


UNIT_COSTS_MANUAL_COLUMNS = [
    "sku_group",
    "width_cm",
    "height_cm",
    "set_qty",
    "fabric_cost",
    "sewing_cost",
    "packaging_cost",
    "label_cost",
    "delivery_to_wb_cost",
    "cogs_total",
]

SKU_MAP_COLUMNS = [
    "nm_id",
    "vendor_code",
    "brand",
    "sku_group",
    "width_cm",
    "height_cm",
    "set_qty",
    "is_own_sku",
    "is_friend_sku",
    "is_focus_competitor",
    "launch_priority",
]

SKU_MAP_OPTIONAL_COLUMNS = [
    "sku_size",
    "is_competitor_focus",
    "inference_confidence",
    "sku_map_source",
]

MANUAL_ACTIONS_COLUMNS = [
    "action_ts",
    "nm_id",
    "sku_group",
    "action_type",
    "old_value",
    "new_value",
    "cost_rub",
    "comment",
]

QUERY_INPUT_COLUMNS = [
    "query",
    "period_grain",
    "query_count",
    "avg_queries_per_day",
    "query_count_delta_percent",
    "top_order_subject",
]


def require_columns(frame: pd.DataFrame, path: Path, columns: list[str]) -> None:
    missing = [col for col in columns if col not in frame.columns]
    if missing:
        raise SystemExit(f"Input file {path} is missing required columns: {', '.join(missing)}")


def search_query_xlsx_files(input_dir: Path) -> list[Path]:
    search_dir = input_dir / "search_queries"
    files = sorted(search_dir.glob("*.xlsx")) if search_dir.exists() else sorted(input_dir.glob("*.xlsx"))
    return [path for path in files if not path.name.startswith("~$") and path.name.lower() != "sebestoimost.xlsx"]


def load_input_query_frequency(input_dir: Path, run_id: str, snapshot_ts: str) -> pd.DataFrame:
    files = search_query_xlsx_files(input_dir)
    if not files:
        raise SystemExit(f"No WB query-frequency .xlsx files found in {input_dir / 'search_queries'} or {input_dir}")
    rows: list[dict] = []
    for path in files:
        period_from, period_to = import_wb_search_queries_excel.infer_period_from_filename(path)
        if not period_from or not period_to:
            raise SystemExit(f"Cannot infer query-frequency period from filename: {path}")
        period_grain = import_wb_search_queries_excel.infer_period_grain(path, period_from, period_to)
        rows.extend(
            import_wb_search_queries_excel.read_query_rows(
                path,
                import_wb_search_queries_excel.DEFAULT_SHEET,
                period_from,
                period_to,
                period_grain,
                False,
                run_id,
                snapshot_ts,
            )
        )
    frame = pd.DataFrame(rows)
    if frame.empty:
        raise SystemExit(f"WB query-frequency input produced no rows from {len(files)} .xlsx files.")
    if "search_query" in frame.columns and "query" not in frame.columns:
        frame["query"] = frame["search_query"]
    require_columns(frame, files[0], QUERY_INPUT_COLUMNS)
    frame["norm_query"] = norm_query(frame["query"])
    return frame


def load_manual_csv(input_dir: Path, name: str, columns: list[str]) -> pd.DataFrame:
    path = input_dir / name
    if not path.exists():
        raise SystemExit(f"Mandatory input file is missing: {path}")
    frame = read_csv(path)
    if frame.empty and len(frame.columns) == 0:
        frame = pd.DataFrame(columns=columns)
    require_columns(frame, path, columns)
    return frame[columns].copy()


def load_input_layer(input_dir: Path, output_dir: Path, run_id: str, snapshot_ts: str) -> dict[str, pd.DataFrame]:
    if not input_dir.exists():
        raise SystemExit(f"Mandatory input directory is missing: {input_dir}")
    cost_xlsx = input_dir / "sebestoimost.xlsx"
    if not cost_xlsx.exists():
        raise SystemExit(f"Mandatory cost Excel is missing: {cost_xlsx}")

    query_frequency = load_input_query_frequency(input_dir, run_id, snapshot_ts)
    unit_costs = pd.DataFrame(import_unit_costs_excel.read_rows(cost_xlsx, "", "tulle_under_linen", run_id, snapshot_ts))
    if unit_costs.empty:
        raise SystemExit(f"Cost Excel produced no rows: {cost_xlsx}")
    unit_costs_manual = load_manual_csv(input_dir, "unit_costs_manual.csv", UNIT_COSTS_MANUAL_COLUMNS)
    sku_map = load_manual_csv(input_dir, "sku_map.csv", SKU_MAP_COLUMNS)
    manual_actions = load_manual_csv(input_dir, "manual_actions.csv", MANUAL_ACTIONS_COLUMNS)
    if not sku_map.empty:
        sku_map["nm_id"] = clean_id(sku_map["nm_id"])
    if not manual_actions.empty:
        manual_actions["nm_id"] = clean_id(manual_actions["nm_id"])

    input_output = output_dir / "input"
    write_csv(input_output / "query_frequency.csv", query_frequency)
    write_csv(input_output / "unit_cost_assumptions.csv", unit_costs)
    write_csv(input_output / "unit_costs_manual.csv", unit_costs_manual)
    write_csv(input_output / "sku_map.csv", sku_map)
    write_csv(input_output / "manual_actions.csv", manual_actions)

    return {
        "query_frequency": query_frequency,
        "unit_costs": unit_costs,
        "unit_costs_manual": unit_costs_manual,
        "sku_map": sku_map,
        "manual_actions": manual_actions,
    }


def combined_query_frequency(bronze_dir: Path, input_tables: dict[str, pd.DataFrame]) -> pd.DataFrame:
    frames = []
    input_qf = input_tables.get("query_frequency", pd.DataFrame())
    if not input_qf.empty:
        frames.append(input_qf)
    for path in bronze_dir.rglob("wb_search_queries.csv"):
        frame = read_csv(path)
        if not frame.empty:
            frames.append(frame)
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def enrich_with_sku_map(frame: pd.DataFrame, sku_map: pd.DataFrame) -> pd.DataFrame:
    if frame.empty or sku_map.empty or "nm_id" not in frame.columns:
        return frame
    mapped = frame.copy()
    mapped["nm_id"] = clean_id(mapped["nm_id"])
    sku = sku_map[[col for col in [*SKU_MAP_COLUMNS, *SKU_MAP_OPTIONAL_COLUMNS] if col in sku_map.columns]].copy()
    sku["nm_id"] = clean_id(sku["nm_id"])
    sku = sku[(sku["nm_id"] != "") & (sku["nm_id"] != "0")].drop_duplicates("nm_id")
    rename = {col: f"manual_{col}" for col in sku.columns if col != "nm_id" and col in mapped.columns}
    return mapped.merge(sku.rename(columns=rename), on="nm_id", how="left")


def combine_sku_maps(manual: pd.DataFrame, inferred: pd.DataFrame) -> pd.DataFrame:
    frames = []
    if inferred is not None and not inferred.empty:
        inferred = inferred.copy()
        inferred["sku_map_source"] = "inferred_serp"
        frames.append(inferred)
    if manual is not None and not manual.empty:
        manual = manual.copy()
        manual["sku_map_source"] = "manual"
        frames.append(manual)
    if not frames:
        return pd.DataFrame(columns=[*SKU_MAP_COLUMNS, *SKU_MAP_OPTIONAL_COLUMNS])
    data = pd.concat(frames, ignore_index=True)
    data["nm_id"] = clean_id(data["nm_id"])
    data = data[(data["nm_id"] != "") & (data["nm_id"] != "0")].copy()
    data["_priority"] = data["sku_map_source"].eq("manual").astype(int)
    data = data.sort_values(["nm_id", "_priority"]).groupby("nm_id", as_index=False).tail(1)
    return data.drop(columns=["_priority"], errors="ignore")


def position_weight(position) -> float:
    try:
        pos = float(position)
    except (TypeError, ValueError):
        return 0.0
    if pos <= 0:
        return 0.0
    if pos <= 1:
        return 1.0
    if pos <= 5:
        return 1.0 - (pos - 1) * (0.55 / 4)
    if pos <= 10:
        return 0.45 - (pos - 5) * (0.25 / 5)
    if pos <= 30:
        return max(0.03, 0.2 - (pos - 10) * (0.17 / 20))
    if pos <= 100:
        return max(0.005, 0.03 - (pos - 30) * (0.025 / 70))
    return 0.002


def load_query_frequency(bronze_dir: Path, input_tables: dict[str, pd.DataFrame]) -> pd.DataFrame:
    qf = combined_query_frequency(bronze_dir, input_tables)
    if qf.empty:
        return pd.DataFrame(columns=["query", "norm_query", "date", "query_frequency_day", "query_frequency_week", "query_frequency_month", "query_frequency_quarter", "query_trend_7d", "query_seasonality_index"])
    if "query" not in qf.columns and "search_query" in qf.columns:
        qf["query"] = qf["search_query"].astype(str)
    elif "query" not in qf.columns:
        qf["query"] = ""
    qf["norm_query"] = norm_query(qf["query"])
    qf["date"] = qf["period_to"].astype(str) if "period_to" in qf.columns else ""
    qf["query_count_num"] = to_num(qf["query_count"])
    qf["avg_queries_per_day_num"] = to_num(qf["avg_queries_per_day"])
    qf["query_count_delta_percent_num"] = to_num(qf["query_count_delta_percent"])
    pivot = qf.pivot_table(
        index=["norm_query", "date"],
        columns="period_grain",
        values="query_count_num",
        aggfunc="max",
        fill_value=0,
    ).reset_index()
    for col in ["yesterday", "day", "week", "month", "quarter"]:
        if col not in pivot.columns:
            pivot[col] = 0
    pivot["query_frequency_day"] = pivot[["yesterday", "day"]].max(axis=1)
    pivot["query_frequency_week"] = pivot["week"]
    pivot["query_frequency_month"] = pivot["month"]
    pivot["query_frequency_quarter"] = pivot["quarter"]
    trend = qf[qf["period_grain"].isin(["week", "yesterday", "day"])].groupby(["norm_query", "date"])["query_count_delta_percent_num"].mean().reset_index(name="query_trend_7d")
    avg_day = qf.pivot_table(index=["norm_query", "date"], columns="period_grain", values="avg_queries_per_day_num", aggfunc="max", fill_value=0).reset_index()
    for col in ["yesterday", "day", "quarter"]:
        if col not in avg_day.columns:
            avg_day[col] = 0
    avg_day["daily_avg"] = avg_day[["yesterday", "day"]].max(axis=1)
    avg_day["query_seasonality_index"] = avg_day.apply(lambda r: (r["daily_avg"] / r["quarter"]) if r["quarter"] else 0, axis=1)
    result = pivot.merge(trend, on=["norm_query", "date"], how="left").merge(avg_day[["norm_query", "date", "query_seasonality_index"]], on=["norm_query", "date"], how="left")
    if "top_order_subject" not in qf.columns:
        qf["top_order_subject"] = ""
    query_names = qf.sort_values(["period_grain", "query_count_num"], ascending=[True, False]).drop_duplicates("norm_query")[["norm_query", "query", "top_order_subject"]]
    result = result.merge(query_names, on="norm_query", how="left")
    return result


def build_fact_query_day(silver_dir: Path, bronze_dir: Path, output_dir: Path, input_tables: dict[str, pd.DataFrame]) -> pd.DataFrame:
    serp = read_csv(silver_dir / "silver_serp_products.csv")
    dim_query = read_csv(silver_dir / "dim_query.csv")
    qf = load_query_frequency(bronze_dir, input_tables)
    if serp.empty:
        result = qf.rename(columns={"date": "wb_date"})
        write_csv(output_dir / "fact_query_day.csv", result)
        return result

    serp["best_position_num"] = to_num(serp["best_position"], math.nan)
    serp["price"] = to_num(serp["price_snapshot_avg"], math.nan)
    serp["was_advert_num"] = to_num(serp["was_advert"])
    serp["supplier_id_clean"] = clean_id(serp.get("supplier_id", pd.Series("", index=serp.index)))
    attrs = read_csv(silver_dir / "silver_sku_attributes.csv")
    if not attrs.empty:
        attrs["feedbacks_num"] = to_num(attrs["feedbacks"])
        attrs["weak_card"] = ((to_num(attrs["feedbacks"]) < 50) | (to_num(attrs["photo_count"]) < 5) | (to_num(attrs["keyword_coverage_score"]) < 0.35)).astype(int)
        serp = serp.merge(attrs[["nm_id", "feedbacks_num", "weak_card"]], on="nm_id", how="left")
    else:
        serp["feedbacks_num"] = 0
        serp["weak_card"] = 0

    top20 = serp[serp["best_position_num"] <= FIRST_PAGE_LIMIT].copy()
    if top20.empty:
        metrics = pd.DataFrame()
    else:
        def concentration(s: pd.Series) -> float:
            counts = s[s != ""].value_counts()
            return 0.0 if counts.empty else round(float(counts.iloc[0] / counts.sum()), 4)
        metrics = top20.groupby(["norm_query", "query", "wb_date"]).agg(
            avg_price_top20=("price", "mean"),
            median_feedbacks_top20=("feedbacks_num", "median"),
            weak_top20_count=("weak_card", "sum"),
            ad_share_top20=("was_advert_num", "mean"),
            top_suppliers_concentration=("supplier_id_clean", concentration),
        ).reset_index()

    qf2 = qf.rename(columns={"date": "wb_date"})
    result = metrics.merge(qf2, on=["norm_query", "wb_date"], how="outer", suffixes=("", "_freq"))
    result["query"] = result["query"].fillna(result.get("query_freq", ""))
    if not dim_query.empty:
        result = result.merge(dim_query[["norm_query", "query_cluster", "intent", "has_size", "width_from_query", "height_from_query", "material_token", "room_token", "commercial_score"]].drop_duplicates("norm_query"), on="norm_query", how="left")
    for col in ["avg_price_top20", "median_feedbacks_top20", "ad_share_top20", "top_suppliers_concentration", "query_trend_7d", "query_seasonality_index"]:
        if col in result.columns:
            result[col] = to_num(result[col], 0).round(4)
    for col in ["weak_top20_count", "query_frequency_day", "query_frequency_week", "query_frequency_month", "query_frequency_quarter"]:
        if col in result.columns:
            result[col] = to_num(result[col], 0).round(0).astype(int)
    write_csv(output_dir / "fact_query_day.csv", result)
    return result


def query_frequency_lookup(fact_query_day: pd.DataFrame) -> pd.DataFrame:
    if fact_query_day.empty:
        return pd.DataFrame(columns=["norm_query", "wb_date", "query_frequency"])
    cols = ["query_frequency_day", "query_frequency_week", "query_frequency_month", "query_frequency_quarter"]
    for col in cols:
        if col not in fact_query_day.columns:
            fact_query_day[col] = 0
    out = fact_query_day[["norm_query", "wb_date", *cols]].copy()
    out["query_frequency"] = out["query_frequency_day"].where(to_num(out["query_frequency_day"]) > 0, to_num(out["query_frequency_week"]) / 7)
    out["query_frequency"] = out["query_frequency"].where(to_num(out["query_frequency"]) > 0, to_num(out["query_frequency_month"]) / 30)
    out["query_frequency"] = out["query_frequency"].where(to_num(out["query_frequency"]) > 0, to_num(out["query_frequency_quarter"]) / 90)
    positive = out[to_num(out["query_frequency"], 0) > 0].copy()
    latest = (
        positive.sort_values(["norm_query", "wb_date"])
        .groupby("norm_query", as_index=False)
        .tail(1)[["norm_query", "query_frequency"]]
        .rename(columns={"query_frequency": "query_frequency_latest"})
    )
    return out[["norm_query", "wb_date", "query_frequency"]].drop_duplicates(["norm_query", "wb_date"]).merge(latest, on="norm_query", how="left")


def build_fact_sku_query_dest_day(silver_dir: Path, output_dir: Path, fact_query_day: pd.DataFrame, input_tables: dict[str, pd.DataFrame]) -> pd.DataFrame:
    serp = read_csv(silver_dir / "silver_serp_products.csv")
    attrs = read_csv(silver_dir / "silver_sku_attributes.csv")
    if serp.empty:
        result = pd.DataFrame()
        write_csv(output_dir / "fact_sku_query_dest_day.csv", result)
        return result
    qfreq = query_frequency_lookup(fact_query_day)
    serp["best_position_num"] = to_num(serp["best_position"], math.nan)
    serp["position_weight"] = serp["best_position_num"].map(position_weight)
    serp["region_coefficient"] = serp["dest_label"].map(REGION_COEFFICIENTS).fillna(1.0)
    result = serp.merge(qfreq, on=["norm_query", "wb_date"], how="left")
    if "query_frequency_latest" in qfreq.columns:
        latest_map = qfreq.drop_duplicates("norm_query").set_index("norm_query")["query_frequency_latest"]
        result["query_frequency_latest"] = result["query_frequency_latest"].where(
            to_num(result.get("query_frequency_latest", 0), 0) > 0,
            result["norm_query"].map(latest_map),
        )
    result["query_frequency"] = to_num(result.get("query_frequency", 0), 0)
    result["query_frequency"] = result["query_frequency"].where(result["query_frequency"] > 0, to_num(result.get("query_frequency_latest", 0), 0))
    result["exposure_score"] = (result["query_frequency"] * result["position_weight"] * result["region_coefficient"]).round(4)
    if not attrs.empty:
        result = result.merge(attrs[["nm_id", "feedbacks", "review_rating", "delivery_time2"]].drop_duplicates("nm_id"), on="nm_id", how="left", suffixes=("", "_attr"))
    keep = [
        "nm_id", "query", "norm_query", "dest", "dest_label", "snapshot_ts_utc", "snapshot_ts_msk", "wb_date", "best_position", "organic_position", "ad_position",
        "was_advert", "price_snapshot_avg", "discount_percent_max", "feedbacks", "review_rating", "total_quantity_max",
        "delivery_time2_min", "query_frequency", "position_weight", "region_coefficient", "exposure_score", "brand", "supplier", "supplier_id", "wh_label",
        "product_name",
    ]
    result = result[[col for col in keep if col in result.columns]].rename(columns={
        "was_advert": "is_advert",
        "price_snapshot_avg": "price_rub",
        "discount_percent_max": "discount_percent",
        "total_quantity_max": "total_quantity",
        "delivery_time2_min": "time2",
        "product_name": "name",
    })
    result = enrich_with_sku_map(result, input_tables.get("sku_map", pd.DataFrame()))
    write_csv(output_dir / "fact_sku_query_dest_day.csv", result)
    return result


def build_mart_intraday_serp_change(output_dir: Path, fact_sku_query_dest_day: pd.DataFrame) -> pd.DataFrame:
    if fact_sku_query_dest_day.empty:
        result = pd.DataFrame()
        write_csv(output_dir / "mart_intraday_serp_change.csv", result)
        return result
    data = fact_sku_query_dest_day.copy()
    if "snapshot_ts_msk" not in data.columns:
        data["snapshot_ts_msk"] = data.get("wb_date", "")
    data["snapshot_sort"] = pd.to_datetime(data["snapshot_ts_msk"], errors="coerce")
    data["best_position_num"] = to_num(first_existing(data, ["best_position"], 999), 999)
    data["price_num"] = to_num(first_existing(data, ["price_rub"], 0), 0)
    data["is_advert_num"] = to_num(first_existing(data, ["is_advert"], 0), 0)
    group_cols = ["wb_date", "query", "dest", "nm_id"]
    if "dest_label" in data.columns:
        group_cols.append("dest_label")
    if "sku_group" in data.columns:
        group_cols.append("sku_group")
    for identity_col in ["sku_size", "width_cm", "height_cm", "set_qty", "is_own_sku", "is_friend_sku", "is_focus_competitor", "is_competitor_focus"]:
        if identity_col in data.columns:
            group_cols.append(identity_col)
    ordered = data.sort_values([*group_cols, "snapshot_sort"])
    grouped = ordered.groupby(group_cols, dropna=False)
    result = grouped.agg(
        first_snapshot_ts=("snapshot_ts_msk", "first"),
        latest_snapshot_ts=("snapshot_ts_msk", "last"),
        first_position=("best_position_num", "first"),
        latest_position=("best_position_num", "last"),
        best_position=("best_position_num", "min"),
        worst_position=("best_position_num", "max"),
        avg_position=("best_position_num", "mean"),
        first_price=("price_num", "first"),
        latest_price=("price_num", "last"),
        avg_price=("price_num", "mean"),
        ad_seen_count=("is_advert_num", "sum"),
        snapshot_count=("snapshot_ts_msk", "nunique"),
    ).reset_index()
    result["position_delta"] = result["latest_position"] - result["first_position"]
    result["price_delta"] = result["latest_price"] - result["first_price"]
    result["data_confidence"] = confidence_from_score(
        (to_num(result["snapshot_count"], 0).clip(upper=4) / 4) * 0.65
        + (to_num(result["best_position"], 999).lt(999).astype(int) * 0.35)
    )
    numeric_cols = [
        "first_position", "latest_position", "best_position", "worst_position", "avg_position",
        "first_price", "latest_price", "avg_price", "ad_seen_count", "snapshot_count", "position_delta", "price_delta",
    ]
    for col in numeric_cols:
        result[col] = to_num(result[col], 0).round(4)
    write_csv(output_dir / "mart_intraday_serp_change.csv", result)
    return result


def load_orders(bronze_dir: Path) -> pd.DataFrame:
    frames = [read_csv(path) for path in bronze_dir.rglob("wb_supplier_orders_*.csv")]
    frames = [f for f in frames if not f.empty]
    if not frames:
        return pd.DataFrame()
    data = pd.concat(frames, ignore_index=True)
    data = add_token_owner(data)
    data["nm_id"] = clean_id(data["nmId"])
    data = data[(data["nm_id"] != "") & (data["nm_id"] != "0")].copy()
    data["wb_date"] = pd.to_datetime(data["date"], errors="coerce").dt.date.astype(str)
    data["is_cancel_num"] = data["isCancel"].astype(str).str.lower().isin(["true", "1"]).astype(int)
    return data


def load_finance(bronze_dir: Path) -> pd.DataFrame:
    frames = [read_csv(path) for path in bronze_dir.rglob("wb_sales_reports_detailed_*.csv")]
    frames = [f for f in frames if not f.empty]
    if not frames:
        return pd.DataFrame()
    data = pd.concat(frames, ignore_index=True)
    data = add_token_owner(data)
    data["nm_id"] = clean_id(data["nmId"])
    date_source = data["saleDt"].where(data["saleDt"].astype(str) != "", data["rrDate"])
    data["wb_date"] = pd.to_datetime(date_source, errors="coerce").dt.date.astype(str)
    for col in ["retailAmount", "retailPriceWithDisc", "forPay", "ppvzSalesCommission", "deliveryAmount", "returnAmount", "rebillLogisticCost", "paidStorage", "paidAcceptance", "penalty", "deduction", "additionalPayment", "acquiringFee", "quantity"]:
        if col in data.columns:
            data[col + "_num"] = to_num(data[col])
    return data


def build_fact_friend_sales_day(silver_dir: Path, bronze_dir: Path, output_dir: Path) -> pd.DataFrame:
    sales = read_csv(silver_dir / "silver_friend_sales_asof.csv")
    orders_asof = read_csv(silver_dir / "silver_friend_orders_asof.csv")
    orders = orders_asof if not orders_asof.empty else load_orders(bronze_dir)
    finance = load_finance(bronze_dir)
    sales = add_token_owner(sales)
    orders = add_token_owner(orders)
    finance = add_token_owner(finance)
    keys = ["token_owner", "friend_sku", "nm_id", "wb_date"]
    parts = []
    if not orders.empty:
        if "friend_sku" not in orders.columns:
            orders["friend_sku"] = orders["supplierArticle"].astype(str).str.strip()
        else:
            orders["friend_sku"] = orders["friend_sku"].astype(str).str.strip()
        if "is_cancel_num" not in orders.columns:
            if "is_cancel" in orders.columns:
                orders["is_cancel_num"] = to_num(orders["is_cancel"], 0)
            else:
                orders["is_cancel_num"] = orders.get("isCancel", pd.Series("", index=orders.index)).astype(str).str.lower().isin(["true", "1"]).astype(int)
        if "asof_match_found" not in orders.columns:
            orders["asof_match_found"] = 0
        orders["asof_match_found_num"] = to_num(orders["asof_match_found"], 0)
        o = orders.groupby(keys).agg(
            orders_qty=("srid", "nunique"),
            cancel_qty=("is_cancel_num", "sum"),
            orders_asof_matched_qty=("asof_match_found_num", "sum"),
        ).reset_index()
        o["orders_asof_unmatched_qty"] = to_num(o["orders_qty"], 0) - to_num(o["orders_asof_matched_qty"], 0)
        parts.append(o)
    if not sales.empty:
        sales["is_return_num"] = to_num(sales["is_return"])
        sales["sales_unit"] = (sales["is_return_num"] == 0).astype(int)
        sales["return_unit"] = (sales["is_return_num"] == 1).astype(int)
        for col in ["priceWithDisc", "finishedPrice", "forPay"]:
            sales[col + "_num"] = to_num(sales[col])
        s = sales.groupby(keys).agg(
            sales_qty=("sales_unit", "sum"),
            return_qty=("return_unit", "sum"),
            revenue=("priceWithDisc_num", "sum"),
            wb_payout=("forPay_num", "sum"),
        ).reset_index()
        parts.append(s)
    if not finance.empty:
        finance["friend_sku"] = finance["vendorCode"].astype(str).str.strip()
        f = finance.groupby(keys).agg(
            finance_rows=("rrdId", "count"),
            finance_revenue=("retailAmount_num", "sum"),
            finance_wb_payout=("forPay_num", "sum"),
            wb_commission=("ppvzSalesCommission_num", "sum"),
            wb_logistics=("deliveryAmount_num", "sum"),
            wb_returns=("returnAmount_num", "sum"),
            storage=("paidStorage_num", "sum"),
            paid_acceptance=("paidAcceptance_num", "sum"),
            penalties=("penalty_num", "sum"),
            deductions=("deduction_num", "sum"),
            acquiring_fee=("acquiringFee_num", "sum"),
        ).reset_index()
        parts.append(f)
    if not parts:
        result = pd.DataFrame()
    else:
        result = parts[0]
        for part in parts[1:]:
            result = result.merge(part, on=keys, how="outer")
    if not result.empty and "nm_id" in result.columns:
        result["nm_id"] = clean_id(result["nm_id"])
        result = result[(result["nm_id"] != "") & (result["nm_id"] != "0")].copy()
    for col in ["orders_qty", "cancel_qty", "orders_asof_matched_qty", "orders_asof_unmatched_qty", "sales_qty", "return_qty", "revenue", "wb_payout"]:
        if col not in result.columns:
            result[col] = 0
        result[col] = to_num(result[col], 0)
    orders_qty = to_num(result["orders_qty"], 0).astype(float)
    sales_qty = to_num(result["sales_qty"], 0).astype(float)
    result["buyout_rate"] = (sales_qty.where(orders_qty > 0, 0) / orders_qty.where(orders_qty > 0, 1)).round(4)
    write_csv(output_dir / "fact_friend_sales_day.csv", result)
    return result


def price_bucket(value) -> str:
    price = float(value or 0)
    if price <= 0:
        return "unknown"
    if price < 700:
        return "<700"
    if price < 1000:
        return "700-999"
    if price < 1500:
        return "1000-1499"
    if price < 2500:
        return "1500-2499"
    return "2500+"


def rating_bucket(value) -> str:
    rating = float(value or 0)
    if rating <= 0:
        return "unknown"
    if rating < 4.5:
        return "<4.5"
    if rating < 4.8:
        return "4.5-4.79"
    if rating < 4.9:
        return "4.8-4.89"
    return "4.9+"


def build_review_proxy_calibration(
    silver_dir: Path,
    bronze_dir: Path,
    output_dir: Path,
    fact_friend_sales_day: pd.DataFrame,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    snapshots = read_csv(silver_dir / "silver_sku_review_snapshots.csv")
    empty_proxy = pd.DataFrame(columns=["nm_id", "proxy_wb_date", "review_snapshot_date", "lag_days", "new_reviews_lagged", "calibrated_review_ratio", "review_ratio_source", "review_sales_proxy"])
    if snapshots.empty:
        result = pd.DataFrame(
            [
                {
                    "segment_type": "overall",
                    "segment_value": "all",
                    "lag_days": "",
                    "calibration_status": "insufficient_review_snapshots",
                    "sku_count": 0,
                    "review_delta_events": 0,
                    "new_reviews": 0,
                    "sales_qty_lagged": 0,
                    "orders_qty_lagged": 0,
                    "calibrated_review_ratio": "",
                    "recommended_review_ratio": 6.0,
                    "validation_mae": "",
                    "notes": "No silver_sku_review_snapshots rows yet.",
                }
            ]
        )
        write_csv(output_dir / "mart_review_proxy_calibration.csv", result)
        write_csv(output_dir / "fact_review_sales_proxy_day.csv", empty_proxy)
        return result, empty_proxy

    data = snapshots.copy()
    data["nm_id"] = clean_id(data["nm_id"])
    data["snapshot_dt"] = pd.to_datetime(data.get("review_snapshot_ts_msk", ""), errors="coerce")
    data["review_date"] = pd.to_datetime(data.get("wb_date", ""), errors="coerce")
    data["feedbacks_num"] = to_num(data.get("feedbacks", 0), 0)
    data["review_rating_num"] = to_num(data.get("review_rating", 0), 0)
    data["price_num"] = to_num(data.get("price_rub", 0), 0)
    data = data[(data["nm_id"] != "") & data["snapshot_dt"].notna()].sort_values(["nm_id", "snapshot_dt"]).copy()
    data = data.drop_duplicates(["nm_id", "snapshot_dt"], keep="last")
    data["prev_feedbacks"] = data.groupby("nm_id")["feedbacks_num"].shift(1)
    data["prev_review_date"] = data.groupby("nm_id")["review_date"].shift(1)
    data["new_reviews"] = (data["feedbacks_num"] - data["prev_feedbacks"]).clip(lower=0)
    deltas = data[data["prev_review_date"].notna()].copy()

    if deltas.empty:
        result = pd.DataFrame(
            [
                {
                    "segment_type": "overall",
                    "segment_value": "all",
                    "lag_days": "",
                    "calibration_status": "insufficient_review_snapshots",
                    "sku_count": data["nm_id"].nunique(),
                    "review_delta_events": 0,
                    "new_reviews": 0,
                    "sales_qty_lagged": 0,
                    "orders_qty_lagged": 0,
                    "calibrated_review_ratio": "",
                    "recommended_review_ratio": 6.0,
                    "validation_mae": "",
                    "notes": "At least two public review snapshots per nm_id are needed.",
                }
            ]
        )
        write_csv(output_dir / "mart_review_proxy_calibration.csv", result)
        write_csv(output_dir / "fact_review_sales_proxy_day.csv", empty_proxy)
        return result, empty_proxy

    orders = load_orders(bronze_dir)
    if not orders.empty and "brand" in orders.columns:
        brand_map = orders.groupby("nm_id")["brand"].agg(lambda s: s.astype(str).str.strip().replace("", pd.NA).dropna().mode().iloc[0] if not s.astype(str).str.strip().replace("", pd.NA).dropna().empty else "").to_dict()
    else:
        brand_map = {}
    deltas["friend_brand"] = deltas["nm_id"].map(brand_map).fillna("")
    deltas["price_bucket"] = deltas["price_num"].map(price_bucket)
    deltas["rating_bucket"] = deltas["review_rating_num"].map(rating_bucket)
    deltas["period_month"] = deltas["review_date"].dt.strftime("%Y-%m").fillna("unknown")

    sales = fact_friend_sales_day.copy()
    if sales.empty:
        sales = pd.DataFrame(columns=["nm_id", "wb_date", "sales_qty", "orders_qty"])
    sales["nm_id"] = clean_id(sales.get("nm_id", pd.Series("", index=sales.index)))
    sales["sale_date"] = pd.to_datetime(sales.get("wb_date", ""), errors="coerce")
    sales["sales_qty_num"] = to_num(sales.get("sales_qty", 0), 0)
    sales["orders_qty_num"] = to_num(sales.get("orders_qty", 0), 0)
    sales_by_nm = {nm_id: group.sort_values("sale_date") for nm_id, group in sales.dropna(subset=["sale_date"]).groupby("nm_id", sort=False)}

    event_rows = []
    lag_days_list = [0, 3, 7, 14, 21, 30]
    for _, row in deltas.iterrows():
        new_reviews = float(row.get("new_reviews") or 0)
        if new_reviews <= 0:
            continue
        nm_id = row["nm_id"]
        sales_group = sales_by_nm.get(nm_id, pd.DataFrame())
        for lag_days in lag_days_list:
            start_date = row["prev_review_date"] - pd.Timedelta(days=lag_days)
            end_date = row["review_date"] - pd.Timedelta(days=lag_days)
            if sales_group.empty:
                sales_qty = 0.0
                orders_qty = 0.0
            else:
                window = sales_group[(sales_group["sale_date"] >= start_date) & (sales_group["sale_date"] <= end_date)]
                sales_qty = float(window["sales_qty_num"].sum())
                orders_qty = float(window["orders_qty_num"].sum())
            event_rows.append(
                {
                    "nm_id": nm_id,
                    "review_snapshot_date": row["review_date"].date().isoformat() if not pd.isna(row["review_date"]) else "",
                    "prev_review_snapshot_date": row["prev_review_date"].date().isoformat() if not pd.isna(row["prev_review_date"]) else "",
                    "lag_days": lag_days,
                    "new_reviews": new_reviews,
                    "sales_qty_lagged": sales_qty,
                    "orders_qty_lagged": orders_qty,
                    "price_bucket": row.get("price_bucket", "unknown"),
                    "rating_bucket": row.get("rating_bucket", "unknown"),
                    "period_month": row.get("period_month", "unknown"),
                    "friend_brand": row.get("friend_brand", ""),
                }
            )

    events = pd.DataFrame(event_rows)
    if events.empty:
        result = pd.DataFrame(
            [
                {
                    "segment_type": "overall",
                    "segment_value": "all",
                    "lag_days": "",
                    "calibration_status": "insufficient_review_delta",
                    "sku_count": deltas["nm_id"].nunique(),
                    "review_delta_events": len(deltas),
                    "new_reviews": 0,
                    "sales_qty_lagged": 0,
                    "orders_qty_lagged": 0,
                    "calibrated_review_ratio": "",
                    "recommended_review_ratio": 6.0,
                    "validation_mae": "",
                    "notes": "No positive review deltas yet.",
                }
            ]
        )
        write_csv(output_dir / "mart_review_proxy_calibration.csv", result)
        write_csv(output_dir / "fact_review_sales_proxy_day.csv", empty_proxy)
        return result, empty_proxy

    segment_frames = []
    segment_frames.append(events.assign(segment_type="overall", segment_value="all"))
    segment_frames.append(events.assign(segment_type="sku", segment_value=events["nm_id"]))
    segment_frames.append(events.assign(segment_type="price_bucket", segment_value=events["price_bucket"]))
    segment_frames.append(events.assign(segment_type="rating_bucket", segment_value=events["rating_bucket"]))
    segment_frames.append(events.assign(segment_type="period_month", segment_value=events["period_month"]))
    comfort = events[events["friend_brand"].astype(str).str.lower().eq("comfort base")]
    if not comfort.empty:
        segment_frames.append(comfort.assign(segment_type="friend_brand", segment_value="Comfort Base"))
    segmented = pd.concat(segment_frames, ignore_index=True)

    grouped = segmented.groupby(["segment_type", "segment_value", "lag_days"], dropna=False).agg(
        sku_count=("nm_id", "nunique"),
        review_delta_events=("nm_id", "count"),
        new_reviews=("new_reviews", "sum"),
        sales_qty_lagged=("sales_qty_lagged", "sum"),
        orders_qty_lagged=("orders_qty_lagged", "sum"),
    ).reset_index()
    grouped["calibrated_review_ratio"] = grouped["sales_qty_lagged"] / grouped["new_reviews"].where(grouped["new_reviews"] > 0, pd.NA)
    grouped["recommended_review_ratio"] = grouped["calibrated_review_ratio"].where(grouped["new_reviews"] >= 3, 6.0)
    grouped["calibration_status"] = "ok"
    grouped.loc[grouped["new_reviews"] < 3, "calibration_status"] = "low_review_delta"
    grouped.loc[grouped["new_reviews"] <= 0, "calibration_status"] = "insufficient_review_delta"

    mae_rows = []
    for _, calib in grouped.iterrows():
        sample = segmented[
            (segmented["segment_type"] == calib["segment_type"])
            & (segmented["segment_value"].astype(str) == str(calib["segment_value"]))
            & (segmented["lag_days"] == calib["lag_days"])
        ].copy()
        ratio = float(calib["recommended_review_ratio"] or 6.0)
        mae = (sample["sales_qty_lagged"] - sample["new_reviews"] * ratio).abs().mean() if not sample.empty else 0
        mae_rows.append(round(float(mae or 0), 4))
    grouped["validation_mae"] = mae_rows
    grouped["notes"] = "sales_proxy = new_reviews_lagged * recommended_review_ratio"
    grouped["calibrated_review_ratio"] = grouped["calibrated_review_ratio"].round(4)
    grouped["recommended_review_ratio"] = grouped["recommended_review_ratio"].round(4)
    write_csv(output_dir / "mart_review_proxy_calibration.csv", grouped)

    usable = grouped[grouped["calibration_status"].isin(["ok", "low_review_delta"])].copy()
    if usable.empty:
        proxy = empty_proxy.copy()
    else:
        usable["status_rank"] = usable["calibration_status"].map({"ok": 0, "low_review_delta": 1}).fillna(2)
        usable = usable.sort_values(["segment_type", "segment_value", "status_rank", "validation_mae", "new_reviews"], ascending=[True, True, True, True, False])

        def best_ratio(segment_type: str, segment_value: str):
            rows = usable[(usable["segment_type"] == segment_type) & (usable["segment_value"].astype(str) == str(segment_value))]
            if rows.empty:
                return None
            row = rows.iloc[0]
            return float(row["recommended_review_ratio"] or 6.0), int(row["lag_days"]), f"{segment_type}:{segment_value}"

        proxy_rows = []
        for _, event in events.drop_duplicates(["nm_id", "review_snapshot_date", "prev_review_snapshot_date"]).iterrows():
            choice = (
                best_ratio("sku", event["nm_id"])
                or (best_ratio("friend_brand", "Comfort Base") if str(event.get("friend_brand", "")).lower() == "comfort base" else None)
                or best_ratio("price_bucket", event.get("price_bucket", "unknown"))
                or best_ratio("rating_bucket", event.get("rating_bucket", "unknown"))
                or best_ratio("overall", "all")
                or (6.0, 14, "fallback:global_6")
            )
            ratio, lag_days, source = choice
            proxy_date = pd.to_datetime(event["review_snapshot_date"], errors="coerce") - pd.Timedelta(days=lag_days)
            proxy_rows.append(
                {
                    "nm_id": event["nm_id"],
                    "proxy_wb_date": proxy_date.date().isoformat() if not pd.isna(proxy_date) else "",
                    "review_snapshot_date": event["review_snapshot_date"],
                    "lag_days": lag_days,
                    "new_reviews_lagged": event["new_reviews"],
                    "calibrated_review_ratio": round(ratio, 4),
                    "review_ratio_source": source,
                    "review_sales_proxy": round(float(event["new_reviews"] or 0) * ratio, 4),
                }
            )
        proxy = pd.DataFrame(proxy_rows)
    write_csv(output_dir / "fact_review_sales_proxy_day.csv", proxy)
    return grouped, proxy


def build_fact_sku_day(
    silver_dir: Path,
    output_dir: Path,
    fact_sku_query_dest_day: pd.DataFrame,
    fact_friend_sales_day: pd.DataFrame,
    input_tables: dict[str, pd.DataFrame],
    review_sales_proxy_day: pd.DataFrame | None = None,
) -> pd.DataFrame:
    attrs = read_csv(silver_dir / "silver_sku_attributes.csv")
    if fact_sku_query_dest_day.empty:
        base = pd.DataFrame(columns=["nm_id", "wb_date"])
    else:
        f = fact_sku_query_dest_day.copy()
        f["token_owner"] = ""
        f["price"] = to_num(f["price_rub"])
        f["position"] = to_num(f["best_position"], math.nan)
        f["ad"] = to_num(f["is_advert"])
        f["exposure"] = to_num(f["exposure_score"])
        f["stock"] = to_num(f["total_quantity"])
        f["delivery"] = to_num(f["time2"], math.nan)
        base = f.groupby(["token_owner", "nm_id", "wb_date"]).agg(
            exposure_proxy=("exposure", "sum"),
            avg_price=("price", "mean"),
            min_price=("price", "min"),
            best_position=("position", "min"),
            ad_share=("ad", "mean"),
            stock_qty=("stock", "max"),
            avg_delivery_time=("delivery", "mean"),
        ).reset_index()
    if not fact_friend_sales_day.empty:
        friend_data = add_token_owner(fact_friend_sales_day)
        friend = friend_data.groupby(["token_owner", "nm_id", "wb_date"]).agg(
            orders_qty=("orders_qty", "sum"),
            sales_qty=("sales_qty", "sum"),
            returns_qty=("return_qty", "sum"),
            orders_asof_matched_qty=("orders_asof_matched_qty", "sum"),
            orders_asof_unmatched_qty=("orders_asof_unmatched_qty", "sum"),
            buyout_rate=("buyout_rate", "mean"),
            revenue=("revenue", "sum"),
            wb_payout=("wb_payout", "sum"),
        ).reset_index()
        base = base.merge(friend, on=["token_owner", "nm_id", "wb_date"], how="outer")
    if not base.empty and "nm_id" in base.columns:
        base["nm_id"] = clean_id(base["nm_id"])
        base = base[(base["nm_id"] != "") & (base["nm_id"] != "0")].copy()
    for col in [
        "orders_qty",
        "sales_qty",
        "returns_qty",
        "orders_asof_matched_qty",
        "orders_asof_unmatched_qty",
        "buyout_rate",
        "revenue",
        "wb_payout",
        "stock_qty",
        "exposure_proxy",
        "avg_price",
        "min_price",
        "best_position",
        "ad_share",
        "avg_delivery_time",
    ]:
        if col not in base.columns:
            base[col] = 0
        base[col] = to_num(base[col], 0)
    base["stockout_flag"] = (base["stock_qty"] <= 0).astype(int)
    stock_qty = to_num(base["stock_qty"], 0).astype(float)
    sales_qty = to_num(base["sales_qty"], 0).astype(float)
    base["days_of_stock"] = (stock_qty.where(sales_qty > 0, 0) / sales_qty.where(sales_qty > 0, 1)).round(2)
    if review_sales_proxy_day is not None and not review_sales_proxy_day.empty:
        proxy = review_sales_proxy_day.copy()
        proxy["token_owner"] = ""
        proxy["nm_id"] = clean_id(proxy["nm_id"])
        proxy = proxy.rename(columns={"proxy_wb_date": "wb_date"})
        proxy["review_sales_proxy_num"] = to_num(proxy.get("review_sales_proxy", 0), 0)
        proxy_agg = proxy.groupby(["token_owner", "nm_id", "wb_date"], dropna=False).agg(
            review_sales_proxy=("review_sales_proxy_num", "sum"),
            new_reviews_lagged=("new_reviews_lagged", "sum"),
        ).reset_index()
        base = base.merge(proxy_agg, on=["token_owner", "nm_id", "wb_date"], how="left")
    if "review_sales_proxy" not in base.columns:
        base["review_sales_proxy"] = 0
    base["review_sales_proxy"] = to_num(base["review_sales_proxy"], 0)
    if "new_reviews_lagged" not in base.columns:
        base["new_reviews_lagged"] = 0
    base["new_reviews_lagged"] = to_num(base["new_reviews_lagged"], 0)
    base["stock_depletion_proxy"] = 0
    base["price_change_flag"] = base.groupby(["token_owner", "nm_id"])["avg_price"].transform(lambda s: to_num(s).diff().fillna(0).ne(0).astype(int))
    if not attrs.empty:
        attr_cols = ["nm_id", "feedbacks", "review_rating", "photo_count", "description_len", "keyword_coverage_score", "delivery_time2"]
        base = base.merge(attrs[[c for c in attr_cols if c in attrs.columns]].drop_duplicates("nm_id"), on="nm_id", how="left")
        base = base.rename(columns={"review_rating": "rating", "keyword_coverage_score": "seo_score"})
    base["new_feedbacks"] = base.groupby("nm_id")["feedbacks"].transform(lambda s: to_num(s).diff().fillna(0)) if "feedbacks" in base.columns else 0
    base["rating_delta"] = base.groupby("nm_id")["rating"].transform(lambda s: to_num(s).diff().fillna(0)) if "rating" in base.columns else 0
    base["ad_flag"] = (to_num(base.get("ad_share", 0)) > 0).astype(int)
    base = enrich_with_sku_map(base, input_tables.get("sku_map", pd.DataFrame()))
    write_csv(output_dir / "fact_sku_day.csv", base)
    return base


def estimate_unit_cogs(unit_costs: pd.DataFrame, attrs: pd.DataFrame, unit_costs_manual: pd.DataFrame | None = None, sku_map: pd.DataFrame | None = None) -> pd.DataFrame:
    if attrs.empty:
        return pd.DataFrame(columns=["nm_id", "fabric_cost", "sewing_cost", "packaging_cost", "fittings_cost", "cogs"])
    if unit_costs_manual is not None and not unit_costs_manual.empty and sku_map is not None and not sku_map.empty:
        sku = sku_map[["nm_id", "sku_group"]].copy()
        sku["nm_id"] = clean_id(sku["nm_id"])
        manual = unit_costs_manual.copy()
        for col in ["fabric_cost", "sewing_cost", "packaging_cost", "label_cost", "delivery_to_wb_cost", "cogs_total"]:
            manual[col] = to_num(manual.get(col, 0), 0)
        manual = manual.drop_duplicates("sku_group")
        out = attrs[["nm_id"]].copy()
        out["nm_id"] = clean_id(out["nm_id"])
        out = out.merge(sku.drop_duplicates("nm_id"), on="nm_id", how="left").merge(manual, on="sku_group", how="left")
        if "cogs_total" in out.columns and to_num(out["cogs_total"], 0).sum() > 0:
            out["fabric_cost"] = to_num(out.get("fabric_cost", 0), 0)
            out["sewing_cost"] = to_num(out.get("sewing_cost", 0), 0)
            out["packaging_cost"] = to_num(out.get("packaging_cost", 0), 0) + to_num(out.get("label_cost", 0), 0)
            out["fittings_cost"] = to_num(out.get("delivery_to_wb_cost", 0), 0)
            out["cogs"] = to_num(out["cogs_total"], 0)
            out["cogs_source"] = "unit_costs_manual_sku_group"
            return out[["nm_id", "fabric_cost", "sewing_cost", "packaging_cost", "fittings_cost", "cogs", "cogs_source"]]
    costs = unit_costs.copy()
    if costs.empty or len(costs.columns) == 1:
        return pd.DataFrame({"nm_id": attrs["nm_id"], "fabric_cost": 0, "sewing_cost": 0, "packaging_cost": 0, "fittings_cost": 0, "cogs": 0})
    costs["amount"] = to_num(costs.get("amount_rub", 0))

    width_cost_rows = []
    for _, row in costs.iterrows():
        category = str(row.get("cost_category", "")).lower().replace(",", ".")
        found = __import__("re").search(r"себестоимость\s+(\d+(?:\.\d+)?)\s*м", category)
        if found:
            width_cost_rows.append((float(found.group(1)), float(row.get("amount", 0))))
    if width_cost_rows:
        width_cost_rows = sorted(width_cost_rows)
        out = attrs[["nm_id", "width"]].copy()
        out["width_m"] = to_num(out["width"]) / 100

        def cost_for_width(width_m: float) -> float:
            if not width_m or math.isnan(width_m):
                return 0.0
            for max_width, amount in width_cost_rows:
                if width_m <= max_width:
                    return amount
            max_width, amount = width_cost_rows[-1]
            return round(amount * width_m / max_width, 2) if max_width else amount

        out["cogs"] = out["width_m"].map(cost_for_width)
        out["fabric_cost"] = 0
        out["sewing_cost"] = 0
        out["packaging_cost"] = 0
        out["fittings_cost"] = 0
        out["cogs_source"] = "width_unit_cost_assumption"
        return out.drop(columns=["width_m"])

    def amount_contains(token: str) -> float:
        rows = costs[costs.get("cost_category", "").astype(str).str.lower().str.contains(token, na=False)]
        return float(rows["amount"].iloc[0]) if not rows.empty else 0.0
    fabric_per_m = amount_contains("1 метра")
    sewing = amount_contains("швеи")
    packaging = amount_contains("упаков")
    zip_bag = amount_contains("зип")
    tape_per_m = amount_contains("лент")
    other = amount_contains("проч")
    out = attrs[["nm_id", "width"]].copy()
    out["width_m"] = to_num(out["width"]) / 100
    out["fabric_cost"] = (out["width_m"] * fabric_per_m).round(2)
    out["sewing_cost"] = sewing
    out["packaging_cost"] = packaging + zip_bag
    out["fittings_cost"] = (out["width_m"] * tape_per_m + other).round(2)
    out["cogs"] = (out["fabric_cost"] + out["sewing_cost"] + out["packaging_cost"] + out["fittings_cost"]).round(2)
    out["cogs_source"] = "component_cost_assumption"
    return out.drop(columns=["width_m"])


def cost_assumption_value(unit_costs: pd.DataFrame, token: str, column: str = "amount_rub", default: float = 0.0) -> float:
    if unit_costs.empty or column not in unit_costs.columns:
        return default
    rows = unit_costs[unit_costs.get("cost_category", "").astype(str).str.lower().str.contains(token.lower(), na=False)]
    if rows.empty:
        return default
    value = to_num(rows[column], default).iloc[0]
    return float(value)


def cost_assumption_series(unit_costs: pd.DataFrame, token: str, price: pd.Series) -> pd.Series:
    amount = cost_assumption_value(unit_costs, token, "amount_rub", 0.0)
    percent = cost_assumption_value(unit_costs, token, "percent", 0.0)
    price_num = to_num(price, 0)
    if percent:
        return price_num * percent
    return pd.Series(amount, index=price.index)


def load_estimated_cogs(silver_dir: Path, unit_costs: pd.DataFrame, input_tables: dict[str, pd.DataFrame]) -> pd.DataFrame:
    attrs = read_csv(silver_dir / "silver_sku_attributes.csv")
    return estimate_unit_cogs(
        unit_costs,
        attrs,
        input_tables.get("unit_costs_manual", pd.DataFrame()),
        input_tables.get("sku_map", pd.DataFrame()),
    )


def scale_01(series: pd.Series, inverse: bool = False) -> pd.Series:
    values = to_num(series, 0).astype(float)
    if values.empty:
        return values
    lo = values.quantile(0.05)
    hi = values.quantile(0.95)
    if hi <= lo:
        scaled = pd.Series(0.5, index=values.index)
    else:
        scaled = ((values - lo) / (hi - lo)).clip(0, 1)
    return 1 - scaled if inverse else scaled


def build_mart_niche_query_score(
    silver_dir: Path,
    bronze_dir: Path,
    output_dir: Path,
    fact_query_day: pd.DataFrame,
    fact_sku_query_dest_day: pd.DataFrame,
    unit_costs: pd.DataFrame,
    input_tables: dict[str, pd.DataFrame],
) -> pd.DataFrame:
    if fact_query_day.empty:
        result = pd.DataFrame()
        write_csv(output_dir / "mart_niche_query_score.csv", result)
        return result

    attrs = read_csv(silver_dir / "silver_sku_attributes.csv")
    cogs = load_estimated_cogs(silver_dir, unit_costs, input_tables)
    sku = fact_sku_query_dest_day.copy()
    if sku.empty:
        base = fact_query_day.copy()
        write_csv(output_dir / "mart_niche_query_score.csv", base)
        return base

    for col in ["best_position", "price_rub", "feedbacks", "review_rating", "time2", "total_quantity", "is_advert"]:
        if col not in sku.columns:
            sku[col] = 0
        sku[col + "_num"] = to_num(sku[col], math.nan if col in {"best_position", "price_rub"} else 0)

    sku["exposure_score_num"] = to_num(sku.get("exposure_score", 0), 0)
    top20 = (
        sku.sort_values(["norm_query", "query", "wb_date", "nm_id", "best_position_num", "exposure_score_num"], ascending=[True, True, True, True, True, False])
        .drop_duplicates(["norm_query", "query", "wb_date", "nm_id"], keep="first")
        .sort_values(["norm_query", "query", "wb_date", "best_position_num", "exposure_score_num"], ascending=[True, True, True, True, False])
        .groupby(["norm_query", "query", "wb_date"], as_index=False)
        .head(FIRST_PAGE_LIMIT)
        .copy()
    )
    if not attrs.empty:
        attrs_keep = [
            "nm_id",
            "width",
            "height",
            "photo_count",
            "keyword_coverage_score",
            "description_len",
            "material_tokens",
            "color_tokens",
            "fastening_tokens",
            "room_tokens",
        ]
        top20 = top20.merge(attrs[[c for c in attrs_keep if c in attrs.columns]].drop_duplicates("nm_id"), on="nm_id", how="left")
    if not cogs.empty:
        top20 = top20.merge(cogs[["nm_id", "cogs"]].drop_duplicates("nm_id"), on="nm_id", how="left")
    top20["photo_count_num"] = to_num(top20.get("photo_count", 0))
    top20["keyword_coverage_score_num"] = to_num(top20.get("keyword_coverage_score", 0))
    top20["cogs_num"] = to_num(top20.get("cogs", 0))
    top20["estimated_wb_commission"] = cost_assumption_series(unit_costs, "комиссия", top20["price_rub_num"])
    top20["estimated_wb_logistics"] = cost_assumption_series(unit_costs, "логистика", top20["price_rub_num"])
    top20["estimated_ad_spend"] = cost_assumption_series(unit_costs, "реклама", top20["price_rub_num"])
    top20["estimated_tax"] = cost_assumption_series(unit_costs, "налог", top20["price_rub_num"])
    top20["estimated_storage"] = cost_assumption_series(unit_costs, "хранение", top20["price_rub_num"])
    top20["estimated_return_cost"] = cost_assumption_series(unit_costs, "обратная", top20["price_rub_num"])
    top20["estimated_variable_cost"] = (
        top20["cogs_num"]
        + top20["estimated_wb_commission"]
        + top20["estimated_wb_logistics"]
        + top20["estimated_ad_spend"]
        + top20["estimated_tax"]
        + top20["estimated_storage"]
        + top20["estimated_return_cost"]
    )
    top20["estimated_margin"] = (top20["price_rub_num"] - top20["estimated_variable_cost"]).where(top20["price_rub_num"] > 0, 0)
    top20["estimated_margin_rate"] = (top20["estimated_margin"] / top20["price_rub_num"].where(top20["price_rub_num"] > 0, 1)).clip(-1, 1)
    top20["weak_card"] = (
        (top20["feedbacks_num"] < 50)
        | (top20["photo_count_num"] < 5)
        | (top20["keyword_coverage_score_num"] < 0.35)
        | (top20["time2_num"] > 48)
    ).astype(int)
    top20["size_token"] = (
        top20.get("width", "").astype(str).str.replace(r"\.0$", "", regex=True)
        + "x"
        + top20.get("height", "").astype(str).str.replace(r"\.0$", "", regex=True)
    )
    top20.loc[top20["size_token"].str.fullmatch(r"x|nanxnan|0x0", na=False), "size_token"] = ""

    def top_values(series: pd.Series, n: int = 5) -> str:
        values = series.astype(str).str.strip()
        values = values[(values != "") & (values != "nan")]
        counts = values.value_counts().head(n)
        return "|".join(f"{idx}:{int(val)}" for idx, val in counts.items())

    def concentration(series: pd.Series) -> float:
        values = series.astype(str).str.strip()
        values = values[values != ""]
        counts = values.value_counts()
        return 0.0 if counts.empty else round(float(counts.iloc[0] / counts.sum()), 4)

    scope = (
        sku.sort_values(["norm_query", "query", "wb_date", "nm_id", "best_position_num", "exposure_score_num"], ascending=[True, True, True, True, True, False])
        .drop_duplicates(["norm_query", "query", "wb_date", "nm_id"], keep="first")
        .copy()
    )
    scope["weak_card_simple"] = ((scope["feedbacks_num"] < 50) | (scope["time2_num"] > 48)).astype(int)
    top300_scope = scope[scope["best_position_num"] <= 300].copy()

    grouped = top20.groupby(["norm_query", "query", "wb_date"], dropna=False).agg(
        top20_products=("nm_id", "nunique"),
        median_price_top20=("price_rub_num", "median"),
        avg_price_top20_public=("price_rub_num", "mean"),
        median_feedbacks_top20_public=("feedbacks_num", "median"),
        avg_rating_top20=("review_rating_num", "mean"),
        ad_share_top20_public=("is_advert_num", "mean"),
        weak_top20_count_public=("weak_card", "sum"),
        avg_delivery_time_top20=("time2_num", "mean"),
        stock_available_top20=("total_quantity_num", lambda s: int((s > 0).sum())),
        median_cogs=("cogs_num", "median"),
        median_estimated_variable_cost=("estimated_variable_cost", "median"),
        median_estimated_margin=("estimated_margin", "median"),
        median_estimated_margin_rate=("estimated_margin_rate", "median"),
        top_suppliers_concentration_public=("nm_id", "count"),
        top_sizes=("size_token", top_values),
        top_materials=("material_tokens", top_values),
        top_colors=("color_tokens", top_values),
    ).reset_index()

    if not top300_scope.empty:
        top300_grouped = top300_scope.groupby(["norm_query", "query", "wb_date"], dropna=False).agg(
            niche_products_top300=("nm_id", "nunique"),
            avg_price_top300_public=("price_rub_num", "mean"),
            median_price_top300=("price_rub_num", "median"),
            median_feedbacks_top300_public=("feedbacks_num", "median"),
            avg_rating_top300=("review_rating_num", "mean"),
            ad_share_top300_public=("is_advert_num", "mean"),
            weak_top300_count_public=("weak_card_simple", "sum"),
            avg_delivery_time_top300=("time2_num", "mean"),
            stock_available_top300=("total_quantity_num", lambda s: int((s > 0).sum())),
        ).reset_index()
        grouped = grouped.merge(top300_grouped, on=["norm_query", "query", "wb_date"], how="outer")

    if not scope.empty:
        all_grouped = scope.groupby(["norm_query", "query", "wb_date"], dropna=False).agg(
            niche_products_all=("nm_id", "nunique"),
            avg_price_niche_all_public=("price_rub_num", "mean"),
            median_price_niche_all=("price_rub_num", "median"),
            median_feedbacks_niche_all_public=("feedbacks_num", "median"),
            avg_rating_niche_all=("review_rating_num", "mean"),
            ad_share_niche_all_public=("is_advert_num", "mean"),
            weak_niche_all_count_public=("weak_card_simple", "sum"),
            avg_delivery_time_niche_all=("time2_num", "mean"),
            stock_available_niche_all=("total_quantity_num", lambda s: int((s > 0).sum())),
            max_position_collected=("best_position_num", "max"),
        ).reset_index()
        grouped = grouped.merge(all_grouped, on=["norm_query", "query", "wb_date"], how="outer")

    if "supplier_id" in sku.columns:
        supplier_conc = top20.groupby(["norm_query", "query", "wb_date"], dropna=False)["supplier_id"].agg(concentration).reset_index(name="top_suppliers_concentration_public")
        grouped = grouped.drop(columns=["top_suppliers_concentration_public"]).merge(supplier_conc, on=["norm_query", "query", "wb_date"], how="left")
        if not top300_scope.empty:
            supplier_conc_top300 = top300_scope.groupby(["norm_query", "query", "wb_date"], dropna=False)["supplier_id"].agg(concentration).reset_index(name="top_suppliers_concentration_top300_public")
            grouped = grouped.merge(supplier_conc_top300, on=["norm_query", "query", "wb_date"], how="left")
        if not scope.empty:
            supplier_conc_all = scope.groupby(["norm_query", "query", "wb_date"], dropna=False)["supplier_id"].agg(concentration).reset_index(name="top_suppliers_concentration_niche_all_public")
            grouped = grouped.merge(supplier_conc_all, on=["norm_query", "query", "wb_date"], how="left")

    result = fact_query_day.merge(grouped, on=["norm_query", "query", "wb_date"], how="left", suffixes=("", "_public"))
    qfreq = query_frequency_lookup(fact_query_day)
    if "query_frequency_latest" in qfreq.columns:
        latest_map = qfreq.drop_duplicates("norm_query").set_index("norm_query")["query_frequency_latest"]
        result["query_frequency_latest_positive"] = result["norm_query"].map(latest_map).fillna(0)
    else:
        result["query_frequency_latest_positive"] = 0
    for col in [
        "query_frequency_day",
        "query_frequency_week",
        "query_frequency_month",
        "query_frequency_quarter",
        "query_trend_7d",
        "query_seasonality_index",
        "median_feedbacks_top20_public",
        "ad_share_top20_public",
        "top_suppliers_concentration_public",
        "weak_top20_count_public",
        "avg_delivery_time_top20",
        "stock_available_top20",
        "median_estimated_margin_rate",
        "niche_products_top300",
        "median_price_top300",
        "median_feedbacks_top300_public",
        "ad_share_top300_public",
        "weak_top300_count_public",
        "avg_delivery_time_top300",
        "stock_available_top300",
        "top_suppliers_concentration_top300_public",
        "niche_products_all",
        "median_price_niche_all",
        "median_feedbacks_niche_all_public",
        "ad_share_niche_all_public",
        "weak_niche_all_count_public",
        "avg_delivery_time_niche_all",
        "stock_available_niche_all",
        "top_suppliers_concentration_niche_all_public",
        "max_position_collected",
    ]:
        if col not in result.columns:
            result[col] = 0
    if "top_suppliers_concentration" in result.columns:
        result["top_suppliers_concentration_public"] = to_num(result["top_suppliers_concentration_public"], 0).where(
            to_num(result["top_suppliers_concentration_public"], 0) > 0,
            to_num(result["top_suppliers_concentration"], 0),
        )

    demand_exact = (
        to_num(result["query_frequency_day"], 0)
        .where(to_num(result["query_frequency_day"], 0) > 0, to_num(result["query_frequency_week"], 0) / 7)
        .where(lambda s: s > 0, to_num(result["query_frequency_month"], 0) / 30)
        .where(lambda s: s > 0, to_num(result["query_frequency_quarter"], 0) / 90)
    )
    demand_raw = demand_exact.where(demand_exact > 0, to_num(result["query_frequency_latest_positive"], 0))
    result["query_frequency_effective"] = demand_raw.round(2)
    result["demand_score"] = scale_01(demand_raw)
    trend = to_num(result["query_trend_7d"], 0)
    seasonality = to_num(result["query_seasonality_index"], 0)
    result["trend_score"] = ((trend.clip(-50, 50) + 50) / 100 * 0.7 + scale_01(seasonality) * 0.3).clip(0, 1)
    result["margin_score"] = to_num(result["median_estimated_margin_rate"], 0).clip(0, 0.8) / 0.8
    feedback_weakness = scale_01(result["median_feedbacks_top20_public"], inverse=True)
    ad_access = scale_01(result["ad_share_top20_public"], inverse=True)
    concentration_access = scale_01(result["top_suppliers_concentration_public"], inverse=True)
    weak_cards = (to_num(result["weak_top20_count_public"], 0) / FIRST_PAGE_LIMIT).clip(0, 1)
    result["competition_weakness_score"] = (feedback_weakness * 0.45 + weak_cards * 0.35 + concentration_access * 0.2).clip(0, 1)
    result["entry_accessibility_score"] = (ad_access * 0.5 + concentration_access * 0.3 + weak_cards * 0.2).clip(0, 1)
    stock_score = (to_num(result["stock_available_top20"], 0) / FIRST_PAGE_LIMIT).clip(0, 1)
    delivery_score = scale_01(result["avg_delivery_time_top20"], inverse=True)
    result["warehouse_feasibility_score"] = (stock_score * 0.45 + delivery_score * 0.55).clip(0, 1)
    result["niche_score"] = (
        result["demand_score"].clip(lower=0.05)
        * result["trend_score"].clip(lower=0.05)
        * result["margin_score"].clip(lower=0.05)
        * result["competition_weakness_score"].clip(lower=0.05)
        * result["entry_accessibility_score"].clip(lower=0.05)
        * result["warehouse_feasibility_score"].clip(lower=0.05)
        * 100
    ).round(4)

    result["niche_summary"] = result.apply(
        lambda r: (
            f"{r.get('query', '')} — спрос {int(float(r.get('query_frequency_effective') or 0))}/день, "
            f"конкуренция {'слабая' if r['competition_weakness_score'] >= 0.65 else 'средняя' if r['competition_weakness_score'] >= 0.35 else 'тяжелая'}, "
            f"маржа {'хорошая' if r['margin_score'] >= 0.6 else 'средняя' if r['margin_score'] >= 0.35 else 'низкая'}"
        ),
        axis=1,
    )

    result = result.sort_values("niche_score", ascending=False)
    write_csv(output_dir / "mart_niche_query_score.csv", result)
    return result


def preset_group_key_from_row(row: pd.Series) -> str:
    preset_id = str(row.get("preset_id", "") or "").strip()
    if preset_id:
        return f"preset::{preset_id}"
    return "fallback::" + "::".join(
        str(row.get(col, "") or "").strip()
        for col in ["catalog_type", "catalog_value", "normquery"]
    )


def load_query_preset_groups(bronze_dir: Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    group_paths = sorted(bronze_dir.rglob("preset_groups.csv"), key=lambda path: path.stat().st_mtime)
    map_paths = sorted(bronze_dir.rglob("query_preset_map.csv"), key=lambda path: path.stat().st_mtime)
    groups = read_csv(group_paths[-1]) if group_paths else pd.DataFrame()
    mapping = read_csv(map_paths[-1]) if map_paths else pd.DataFrame()
    return groups, mapping


def latest_niche_by_query(niche_score: pd.DataFrame) -> pd.DataFrame:
    if niche_score.empty:
        return pd.DataFrame()
    data = niche_score.copy()
    if "norm_query" not in data.columns:
        data["norm_query"] = norm_query(data.get("query", pd.Series("", index=data.index)))
    if "niche_score" not in data.columns:
        data["niche_score"] = 0
    data["wb_date_sort"] = pd.to_datetime(data.get("wb_date", ""), errors="coerce")
    data["niche_score_num"] = to_num(data.get("niche_score", 0), 0)
    data = data.sort_values(["norm_query", "wb_date_sort", "niche_score_num"], ascending=[True, True, True])
    return data.groupby("norm_query", as_index=False).tail(1).drop(columns=["wb_date_sort", "niche_score_num"], errors="ignore")


def first_pipe_token(value) -> str:
    text = str(value or "").strip()
    if not text or text.lower() in {"nan", "none", "null"}:
        return ""
    for delimiter in ["|", ";", ","]:
        if delimiter in text:
            text = text.split(delimiter)[0]
            break
    if ":" in text:
        text = text.split(":", 1)[0]
    return text.strip()


def compact_top_values(series: pd.Series, n: int = 5) -> str:
    values = series.fillna("").astype(str).str.strip()
    values = values[(values != "") & (values.str.lower() != "nan")]
    if values.empty:
        return ""
    counts = values.value_counts().head(n)
    return "|".join(f"{idx}:{int(count)}" for idx, count in counts.items())


def query_recommendation(row: pd.Series) -> tuple[str, str]:
    intent = str(row.get("intent_type", "") or "other")
    score = float(row.get("query_opportunity_score", 0) or 0)
    demand = float(row.get("avg_queries_per_day_sum", 0) or 0)
    ad_share = float(row.get("ad_share_top20_public", row.get("ad_share_top20", 0)) or 0)
    competition = float(row.get("competition_weakness_score", 0) or 0)
    margin = float(row.get("margin_score", 0) or 0)
    parsed = bool(int(float(row.get("parsed_serp_evidence", 0) or 0)))

    if not parsed:
        if demand >= 100:
            return "parse_next", "Высокий спрос, но нет SERP-метрик: добавить в следующий тяжелый парсинг."
        return "backlog", "Спрос есть, но SERP еще не собран: держать в резерве до следующего расширения."
    if "size" in intent and score >= 45:
        return "matrix_and_seo_priority", "Размерный интент: использовать для матрицы размеров и точного SEO карточки."
    if "material" in intent and score >= 40:
        return "core_indexing_priority", "Материальный интент близок к продукту: усиливать название, характеристики и описание."
    if intent == "general" and demand >= 1000 and competition < 0.35:
        return "broad_growth_test", "Общий высокочастотный запрос, но конкуренция не выглядит запертой: тестировать рост осторожно."
    if intent == "general" and (ad_share >= 0.35 or competition < 0.25):
        return "seo_background", "Общий запрос тяжелый: держать SEO-покрытие, но не делать главным рекламным входом."
    if score >= 35 and margin >= 0.35:
        return "promotion_candidate", "Метрики ниши и маржа позволяют тестировать продвижение."
    if demand >= 100 and "size" in intent:
        return "matrix_watch", "Размерный спрос заметен: использовать как сигнал для ассортимента, даже если ниша тяжелая."
    return "monitor", "Пока наблюдать: сигнал есть, но приоритет ниже относительно других пресетов."


def build_mart_query_recommendations(bronze_dir: Path, output_dir: Path, niche_score: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    groups, mapping = load_query_preset_groups(bronze_dir)
    if groups.empty:
        empty = pd.DataFrame()
        write_csv(output_dir / "mart_query_recommendations.csv", empty)
        write_csv(output_dir / "mart_query_variant_recommendations.csv", empty)
        return empty, empty

    groups = groups.copy()
    groups["norm_query"] = norm_query(groups.get("normquery_main", pd.Series("", index=groups.index)))
    groups["avg_queries_per_day_sum_num"] = to_num(groups.get("avg_queries_per_day_sum", 0), 0)
    groups["query_count_sum_num"] = to_num(groups.get("query_count_sum", 0), 0)
    groups["preparse_score_num"] = to_num(groups.get("preparse_score", 0), 0)

    niche = latest_niche_by_query(niche_score)
    metric_cols = [
        "norm_query",
        "query",
        "wb_date",
        "avg_price_top20",
        "median_feedbacks_top20",
        "weak_top20_count",
        "ad_share_top20",
        "top_suppliers_concentration",
        "top20_products",
        "median_price_top20",
        "median_feedbacks_top20_public",
        "avg_rating_top20",
        "ad_share_top20_public",
        "weak_top20_count_public",
        "avg_delivery_time_top20",
        "stock_available_top20",
        "median_estimated_margin_rate",
        "top_suppliers_concentration_public",
        "top_sizes",
        "top_materials",
        "top_colors",
        "demand_score",
        "trend_score",
        "margin_score",
        "competition_weakness_score",
        "entry_accessibility_score",
        "warehouse_feasibility_score",
        "niche_score",
    ]
    if not niche.empty:
        niche = niche[[col for col in metric_cols if col in niche.columns]].drop_duplicates("norm_query")
    if niche.empty or "norm_query" not in niche.columns:
        result = groups.copy()
    else:
        result = groups.merge(niche, on="norm_query", how="left", suffixes=("", "_parsed"))
    if "niche_score" not in result.columns:
        result["niche_score"] = ""
    result["parsed_serp_evidence"] = result["niche_score"].astype(str).ne("").astype(int)

    demand_scaled = scale_01(result["avg_queries_per_day_sum_num"])
    preparse_scaled = scale_01(result["preparse_score_num"])
    parsed_score = to_num(result["niche_score"], 0)
    result["query_opportunity_score"] = (
        parsed_score.where(parsed_score > 0, preparse_scaled * 100) * 0.72
        + demand_scaled * 100 * 0.18
        + preparse_scaled * 100 * 0.10
    ).round(4)
    result["query_frequency_effective_preset"] = result["avg_queries_per_day_sum_num"].round(2)
    recommendations = result.apply(query_recommendation, axis=1)
    result["recommended_action"] = [item[0] for item in recommendations]
    result["recommendation_reason"] = [item[1] for item in recommendations]

    keep = [
        "preset_group_key",
        "preset_id",
        "normquery_main",
        "query",
        "wb_date",
        "recommended_action",
        "recommendation_reason",
        "query_opportunity_score",
        "parsed_serp_evidence",
        "intent_type",
        "has_size",
        "width_from_query",
        "height_from_query",
        "material_token",
        "room_token",
        "mount_token",
        "commercial_token",
        "commercial_score",
        "query_variants_count",
        "query_count_sum",
        "avg_queries_per_day_sum",
        "query_frequency_effective_preset",
        "top_query",
        "top_query_count",
        "total_catalog_top_query",
        "avg_price_top20",
        "median_price_top20",
        "median_feedbacks_top20",
        "median_feedbacks_top20_public",
        "weak_top20_count",
        "weak_top20_count_public",
        "ad_share_top20",
        "ad_share_top20_public",
        "top_suppliers_concentration",
        "top_suppliers_concentration_public",
        "avg_delivery_time_top20",
        "stock_available_top20",
        "median_estimated_margin_rate",
        "demand_score",
        "trend_score",
        "margin_score",
        "competition_weakness_score",
        "entry_accessibility_score",
        "warehouse_feasibility_score",
        "niche_score",
        "top_sizes",
        "top_materials",
        "top_colors",
        "queries",
    ]
    result = result[[col for col in keep if col in result.columns]].sort_values("query_opportunity_score", ascending=False)
    write_csv(output_dir / "mart_query_recommendations.csv", result)

    if mapping.empty:
        variants = pd.DataFrame()
    else:
        variants = mapping.copy()
        if "preset_group_key" not in variants.columns:
            variants["preset_group_key"] = variants.apply(preset_group_key_from_row, axis=1)
        variant_cols = [
            "preset_group_key",
            "normquery_main",
            "recommended_action",
            "recommendation_reason",
            "query_opportunity_score",
            "intent_type",
            "query_frequency_effective_preset",
            "niche_score",
        ]
        variants = variants.merge(result[[col for col in variant_cols if col in result.columns]], on="preset_group_key", how="left")
        keep_variants = [
            "query",
            "query_count",
            "avg_queries_per_day",
            "preset_group_key",
            "preset_id",
            "normquery",
            "normquery_main",
            "catalog_type",
            "catalog_value",
            "total_catalog",
            "recommended_action",
            "recommendation_reason",
            "query_opportunity_score",
            "intent_type",
            "query_frequency_effective_preset",
            "niche_score",
        ]
        variants = variants[[col for col in keep_variants if col in variants.columns]]
        variants = variants.sort_values(["query_opportunity_score", "query_count"], ascending=[False, False])
    write_csv(output_dir / "mart_query_variant_recommendations.csv", variants)
    return result, variants


def build_mart_query_coverage(bronze_dir: Path, output_dir: Path, input_tables: dict[str, pd.DataFrame]) -> pd.DataFrame:
    groups, mapping = load_query_preset_groups(bronze_dir)
    selected_paths = sorted(bronze_dir.rglob("selected_presets.csv"), key=lambda path: path.stat().st_mtime)
    selected = read_csv(selected_paths[-1]) if selected_paths else pd.DataFrame()
    input_q = input_tables.get("query_frequency", pd.DataFrame()).copy()
    if input_q.empty:
        result = pd.DataFrame()
        write_csv(output_dir / "mart_query_coverage.csv", result)
        return result
    input_q["norm_query"] = norm_query(input_q.get("query", pd.Series("", index=input_q.index)))
    input_q["raw_query_count"] = to_num(first_existing(input_q, ["query_count"], 0), 0)
    input_q["raw_avg_queries_per_day"] = to_num(first_existing(input_q, ["avg_queries_per_day"], 0), 0)
    base_cols = ["query", "norm_query", "period_grain", "top_order_subject", "raw_query_count", "raw_avg_queries_per_day"]
    result = input_q[[col for col in base_cols if col in input_q.columns]].copy()

    if not mapping.empty:
        mapping = mapping.copy()
        if "preset_group_key" not in mapping.columns:
            mapping["preset_group_key"] = mapping.apply(preset_group_key_from_row, axis=1)
        mapping["norm_query"] = norm_query(mapping.get("query", pd.Series("", index=mapping.index)))
        map_cols = [
            "norm_query",
            "preset_group_key",
            "preset_id",
            "normquery",
            "normquery_main",
            "catalog_type",
            "catalog_value",
            "total_catalog",
            "intent_type",
            "top_query",
        ]
        result = result.merge(mapping[[col for col in map_cols if col in mapping.columns]].drop_duplicates("norm_query"), on="norm_query", how="left")
    else:
        result["preset_group_key"] = ""

    selected_keys: set[str] = set()
    selected_queries: dict[str, str] = {}
    if not selected.empty:
        if "preset_group_key" not in selected.columns:
            selected["preset_group_key"] = selected.apply(preset_group_key_from_row, axis=1)
        selected_keys = set(selected.get("preset_group_key", pd.Series(dtype=str)).astype(str))
        selected_queries = dict(
            zip(
                selected.get("preset_group_key", pd.Series(dtype=str)).astype(str),
                selected.get("normquery_main", selected.get("top_query", pd.Series("", index=selected.index))).astype(str),
            )
        )
    result["selected_flag"] = result.get("preset_group_key", pd.Series("", index=result.index)).astype(str).isin(selected_keys).astype(int)
    result["selected_query"] = result.get("preset_group_key", pd.Series("", index=result.index)).astype(str).map(selected_queries).fillna("")
    result["covered_query_count"] = result["raw_query_count"].where(result["selected_flag"] > 0, 0)
    result["lost_query_count"] = result["raw_query_count"].where(result["selected_flag"] <= 0, 0)
    result["covered_avg_queries_per_day"] = result["raw_avg_queries_per_day"].where(result["selected_flag"] > 0, 0)
    result["lost_avg_queries_per_day"] = result["raw_avg_queries_per_day"].where(result["selected_flag"] <= 0, 0)
    total_demand = float(result["raw_avg_queries_per_day"].sum() or 0)
    covered_demand = float(result["covered_avg_queries_per_day"].sum() or 0)
    result["coverage_ratio_total"] = round(covered_demand / total_demand, 4) if total_demand else 0
    result["coverage_status"] = "lost"
    result.loc[result["selected_flag"] > 0, "coverage_status"] = "covered"
    result.loc[result.get("preset_group_key", pd.Series("", index=result.index)).astype(str).str.strip().eq(""), "coverage_status"] = "unmapped"
    result["data_confidence"] = confidence_from_score(
        result["selected_flag"] * 0.70 + result.get("preset_group_key", pd.Series("", index=result.index)).astype(str).str.strip().ne("").astype(int) * 0.30
    )
    sort_cols = ["selected_flag", "raw_avg_queries_per_day", "raw_query_count"]
    result = result.sort_values(sort_cols, ascending=[True, False, False])
    write_csv(output_dir / "mart_query_coverage.csv", result)
    return result


def build_mart_matrix_candidates(
    silver_dir: Path,
    output_dir: Path,
    fact_sku_query_dest_day: pd.DataFrame,
    niche_score: pd.DataFrame,
) -> pd.DataFrame:
    attrs = read_csv(silver_dir / "silver_sku_attributes.csv")
    if fact_sku_query_dest_day.empty or attrs.empty or niche_score.empty:
        result = pd.DataFrame()
        write_csv(output_dir / "mart_matrix_candidates.csv", result)
        return result

    attr_cols = [
        "nm_id",
        "subject_id",
        "width",
        "height",
        "is_set",
        "material_tokens",
        "color_tokens",
        "feedbacks",
        "total_quantity",
        "delivery_time2",
    ]
    attr = attrs[[col for col in attr_cols if col in attrs.columns]].drop_duplicates("nm_id").copy()
    attr = attr.rename(columns={col: f"attr_{col}" for col in attr.columns if col != "nm_id"})

    latest = latest_niche_by_query(niche_score)
    niche_cols = [
        "norm_query",
        "query",
        "query_cluster",
        "intent",
        "width_from_query",
        "height_from_query",
        "material_token",
        "room_token",
        "query_frequency_effective",
        "demand_score",
        "trend_score",
        "margin_score",
        "competition_weakness_score",
        "entry_accessibility_score",
        "warehouse_feasibility_score",
        "median_price_top20",
        "ad_share_top20_public",
        "top_suppliers_concentration_public",
        "stock_available_top20",
        "avg_delivery_time_top20",
        "top_materials",
        "top_colors",
    ]
    latest = latest[[col for col in niche_cols if col in latest.columns]].copy().rename(columns={"query": "niche_query"})

    data = fact_sku_query_dest_day.merge(attr, on="nm_id", how="left").merge(latest, on="norm_query", how="left")
    if data.empty:
        result = pd.DataFrame()
        write_csv(output_dir / "mart_matrix_candidates.csv", result)
        return result

    def clean_dimension(series: pd.Series, fallback: str = "unknown") -> pd.Series:
        out = series.fillna("").astype(str).str.strip().str.replace(r"\.0$", "", regex=True)
        out = out.mask(out.str.lower().isin(["", "nan", "none", "null"]), fallback)
        return out

    data["category"] = clean_dimension(data.get("attr_subject_id", pd.Series("", index=data.index)))
    data["query_cluster"] = clean_dimension(data.get("query_cluster", pd.Series("", index=data.index)))
    data["query_cluster"] = data["query_cluster"].mask(data["query_cluster"].eq("unknown"), clean_dimension(data.get("norm_query", pd.Series("", index=data.index))))
    data["width"] = clean_dimension(data.get("attr_width", pd.Series("", index=data.index)), "")
    data["height"] = clean_dimension(data.get("attr_height", pd.Series("", index=data.index)), "")
    data["width"] = data["width"].mask(data["width"].eq(""), clean_dimension(data.get("width_from_query", pd.Series("", index=data.index)), "unknown"))
    data["height"] = data["height"].mask(data["height"].eq(""), clean_dimension(data.get("height_from_query", pd.Series("", index=data.index)), "unknown"))
    data["color"] = data.get("attr_color_tokens", pd.Series("", index=data.index)).map(first_pipe_token)
    data["color"] = clean_dimension(data["color"])
    data["material"] = data.get("attr_material_tokens", pd.Series("", index=data.index)).map(first_pipe_token)
    data["material"] = data["material"].mask(data["material"].eq(""), data.get("material_token", pd.Series("", index=data.index)).fillna("").astype(str))
    data["material"] = clean_dimension(data["material"])

    attr_is_set = to_num(data.get("attr_is_set", pd.Series(0, index=data.index)), 0)
    query_set = norm_query(data.get("query", pd.Series("", index=data.index))).str.contains("комплект", regex=False)
    data["komplektnost"] = "single"
    data.loc[(attr_is_set > 0) | query_set, "komplektnost"] = "set"

    data["price_num"] = to_num(data.get("price_rub", 0), 0)
    data["feedbacks_num"] = to_num(data.get("feedbacks", 0), 0)
    attr_feedbacks = to_num(data.get("attr_feedbacks", 0), 0)
    data["feedbacks_num"] = data["feedbacks_num"].where(data["feedbacks_num"] > 0, attr_feedbacks)
    data["is_advert_num"] = to_num(data.get("is_advert", 0), 0)
    data["stock_num"] = to_num(data.get("total_quantity", 0), 0).where(
        to_num(data.get("total_quantity", 0), 0) > 0,
        to_num(data.get("attr_total_quantity", 0), 0),
    )
    data["delivery_num"] = to_num(data.get("time2", 0), 0).where(
        to_num(data.get("time2", 0), 0) > 0,
        to_num(data.get("attr_delivery_time2", 0), 0),
    )
    data["query_frequency_effective_num"] = to_num(data.get("query_frequency_effective", 0), 0)
    data["demand_score_num"] = to_num(data.get("demand_score", 0), 0)
    data["trend_score_num"] = to_num(data.get("trend_score", 0), 0)
    data["margin_score_num"] = to_num(data.get("margin_score", 0), 0)
    data["competition_weakness_score_num"] = to_num(data.get("competition_weakness_score", 0), 0)
    data["entry_accessibility_score_num"] = to_num(data.get("entry_accessibility_score", 0), 0)
    data["warehouse_feasibility_score_num"] = to_num(data.get("warehouse_feasibility_score", 0), 0)
    data["ad_share_top20_num"] = to_num(data.get("ad_share_top20_public", 0), 0)
    data["concentration_num"] = to_num(data.get("top_suppliers_concentration_public", 0), 0)
    data["avg_delivery_top20_num"] = to_num(data.get("avg_delivery_time_top20", 0), 0)
    data["stock_available_top20_num"] = to_num(data.get("stock_available_top20", 0), 0)

    group_cols = ["category", "query_cluster", "width", "height", "color", "komplektnost"]

    def top_join(series: pd.Series, n: int = 5) -> str:
        values = series.fillna("").astype(str).str.strip()
        values = values[(values != "") & (values.str.lower() != "nan")]
        if values.empty:
            return ""
        counts = values.value_counts().head(n)
        return "|".join(f"{idx}:{int(count)}" for idx, count in counts.items())

    candidate_query = data.drop_duplicates([*group_cols, "norm_query"]).copy()
    query_part = candidate_query.groupby(group_cols, dropna=False).agg(
        parsed_query_count=("norm_query", "nunique"),
        demand_daily_est=("query_frequency_effective_num", "sum"),
        demand_score=("demand_score_num", "max"),
        trend_score=("trend_score_num", "mean"),
        margin_score=("margin_score_num", "mean"),
        competition_weakness_score=("competition_weakness_score_num", "mean"),
        entry_accessibility_score=("entry_accessibility_score_num", "mean"),
        warehouse_feasibility_score=("warehouse_feasibility_score_num", "mean"),
        ad_share_top20=("ad_share_top20_num", "mean"),
        top_suppliers_concentration=("concentration_num", "mean"),
        stock_available_top20=("stock_available_top20_num", "mean"),
        avg_delivery_time_top20=("avg_delivery_top20_num", "mean"),
        top_queries=("query", top_join),
        top_materials=("top_materials", top_join),
        top_colors_from_query=("top_colors", top_join),
    ).reset_index()

    sku_part = data.groupby(group_cols, dropna=False).agg(
        candidate_sku_count=("nm_id", "nunique"),
        serp_rows=("nm_id", "count"),
        avg_price=("price_num", "mean"),
        median_price=("price_num", "median"),
        median_feedbacks=("feedbacks_num", "median"),
        ad_share_serp=("is_advert_num", "mean"),
        stock_qty_max=("stock_num", "max"),
        avg_delivery_time=("delivery_num", "mean"),
        sample_nm_ids=("nm_id", top_join),
        sample_materials=("material", top_join),
    ).reset_index()

    result = query_part.merge(sku_part, on=group_cols, how="outer")
    for col in [
        "demand_score",
        "trend_score",
        "margin_score",
        "competition_weakness_score",
        "warehouse_feasibility_score",
        "ad_share_top20",
        "top_suppliers_concentration",
        "stock_available_top20",
        "avg_delivery_time_top20",
        "avg_price",
        "median_price",
        "median_feedbacks",
        "ad_share_serp",
        "stock_qty_max",
        "avg_delivery_time",
    ]:
        if col not in result.columns:
            result[col] = 0
        result[col] = to_num(result[col], 0)

    competition_from_weakness = 1 - result["competition_weakness_score"].clip(0, 1)
    result["competition_score"] = (
        competition_from_weakness * 0.7
        + result["ad_share_top20"].clip(0, 1) * 0.2
        + result["top_suppliers_concentration"].clip(0, 1) * 0.1
    ).clip(0, 1)

    width_complexity = (to_num(result["width"], 0) / 600).clip(0, 1)
    height_complexity = (to_num(result["height"], 0) / 300).clip(0, 1)
    stock_shortage = (1 - (result["stock_available_top20"] / FIRST_PAGE_LIMIT).clip(0, 1)).clip(0, 1)
    delivery_pressure = scale_01(result["avg_delivery_time_top20"])
    result["stock_complexity"] = (
        stock_shortage * 0.45
        + delivery_pressure * 0.25
        + width_complexity * 0.2
        + height_complexity * 0.1
    ).clip(0, 1)

    result["matrix_score"] = (
        result["demand_score"].clip(0, 1) * 0.35
        + result["margin_score"].clip(0, 1) * 0.3
        + (1 - result["competition_score"]).clip(0, 1) * 0.2
        + (1 - result["stock_complexity"]).clip(0, 1) * 0.15
    ).round(4)
    missing_size = result["width"].astype(str).str.lower().isin(["", "unknown", "nan"]) | result["height"].astype(str).str.lower().isin(["", "unknown", "nan"])
    result.loc[missing_size, "matrix_score"] = result.loc[missing_size, "matrix_score"].clip(upper=0.25)

    result["launch_priority"] = "C"
    result.loc[
        (result["matrix_score"] >= 0.38)
        & (result["demand_score"] >= 0.15)
        & (result["margin_score"] >= 0.20),
        "launch_priority",
    ] = "B"
    result.loc[
        (result["matrix_score"] >= 0.62)
        & (result["demand_score"] >= 0.35)
        & (result["margin_score"] >= 0.35)
        & (result["stock_complexity"] <= 0.75),
        "launch_priority",
    ] = "A"
    result.loc[missing_size, "launch_priority"] = "C"

    def launch_reason(row: pd.Series) -> str:
        if str(row.get("width", "")).lower() == "unknown" or str(row.get("height", "")).lower() == "unknown":
            return "Need more card parsing: width or height is unknown, so this is not launch-ready."
        if row.get("launch_priority") == "A":
            return "High priority: demand and margin are strong enough, entry looks feasible."
        if row.get("launch_priority") == "B":
            return "Test batch: signal exists, but at least one factor is moderate."
        return "Do not launch yet: weak demand/margin signal or difficult entry conditions."

    result["launch_reason"] = result.apply(launch_reason, axis=1)
    for col in ["demand_score", "competition_score", "margin_score", "stock_complexity", "avg_price", "median_price", "median_feedbacks", "ad_share_top20", "ad_share_serp", "avg_delivery_time", "avg_delivery_time_top20"]:
        result[col] = to_num(result[col], 0).round(4)
    result["demand_daily_est"] = to_num(result.get("demand_daily_est", 0), 0).round(2)

    keep = [
        "category",
        "query_cluster",
        "width",
        "height",
        "color",
        "komplektnost",
        "launch_priority",
        "matrix_score",
        "demand_score",
        "competition_score",
        "margin_score",
        "stock_complexity",
        "demand_daily_est",
        "parsed_query_count",
        "candidate_sku_count",
        "serp_rows",
        "avg_price",
        "median_price",
        "median_feedbacks",
        "ad_share_top20",
        "ad_share_serp",
        "top_suppliers_concentration",
        "stock_available_top20",
        "avg_delivery_time_top20",
        "stock_qty_max",
        "avg_delivery_time",
        "top_queries",
        "sample_nm_ids",
        "sample_materials",
        "top_materials",
        "top_colors_from_query",
        "launch_reason",
    ]
    result = result[[col for col in keep if col in result.columns]].sort_values(
        ["launch_priority", "matrix_score", "demand_daily_est"],
        ascending=[True, False, False],
    )
    write_csv(output_dir / "mart_matrix_candidates.csv", result)
    return result


def build_fact_sku_economics_day(
    silver_dir: Path,
    output_dir: Path,
    fact_friend_sales_day: pd.DataFrame,
    unit_costs: pd.DataFrame,
    input_tables: dict[str, pd.DataFrame],
) -> pd.DataFrame:
    attrs = read_csv(silver_dir / "silver_sku_attributes.csv")
    cogs = estimate_unit_cogs(
        unit_costs,
        attrs,
        input_tables.get("unit_costs_manual", pd.DataFrame()),
        input_tables.get("sku_map", pd.DataFrame()),
    )
    if fact_friend_sales_day.empty:
        result = pd.DataFrame()
        write_csv(output_dir / "fact_sku_economics_day.csv", result)
        return result
    source = add_token_owner(fact_friend_sales_day)
    result = source.groupby(["token_owner", "nm_id", "wb_date"]).sum(numeric_only=True).reset_index()
    result["nm_id"] = clean_id(result["nm_id"])
    result = result[(result["nm_id"] != "") & (result["nm_id"] != "0")].copy()
    result = result.merge(cogs, on="nm_id", how="left")
    for col in ["wb_commission", "wb_logistics", "storage", "paid_acceptance", "penalties", "deductions", "acquiring_fee", "return_qty", "sales_qty", "revenue", "wb_payout", "cogs", "packaging_cost"]:
        if col not in result.columns:
            result[col] = 0
        result[col] = to_num(result[col], 0)
    revenue = to_num(result["revenue"], 0)
    sales_qty = to_num(result["sales_qty"], 0)
    return_qty = to_num(result["return_qty"], 0)
    result["wb_commission_assumption"] = cost_assumption_series(unit_costs, "комиссия", revenue)
    result["wb_logistics_assumption"] = cost_assumption_series(unit_costs, "логистика", revenue)
    result["storage_assumption"] = cost_assumption_series(unit_costs, "хранение", revenue)
    result["paid_acceptance_assumption"] = cost_assumption_series(unit_costs, "при", revenue)
    result["ad_spend_assumption"] = cost_assumption_series(unit_costs, "реклама", revenue)
    result["tax_assumption"] = cost_assumption_series(unit_costs, "налог", revenue)
    result["return_losses_assumption"] = cost_assumption_series(unit_costs, "обратная", revenue)
    for actual_col, assumption_col in [
        ("wb_commission", "wb_commission_assumption"),
        ("wb_logistics", "wb_logistics_assumption"),
        ("storage", "storage_assumption"),
        ("paid_acceptance", "paid_acceptance_assumption"),
    ]:
        result[actual_col] = result[actual_col].where(result[actual_col] != 0, result[assumption_col])
    result["cogs_total"] = result["cogs"] * result["sales_qty"]
    result["return_losses"] = (return_qty * cost_assumption_value(unit_costs, "обратная", "amount_rub", 43.0)).where(return_qty > 0, 0)
    result["return_losses"] = result["return_losses"].where(result["return_losses"] > 0, result["return_losses_assumption"] * (return_qty > 0).astype(int))
    result["tax"] = result["tax_assumption"]
    result["ad_spend"] = result["ad_spend_assumption"]
    result["gross_profit"] = result["revenue"] - result["wb_commission"] - result["wb_logistics"] - result["cogs_total"]
    result["contribution_margin"] = result["gross_profit"] - result["storage"] - result["paid_acceptance"] - result["ad_spend"] - result["return_losses"]
    result["net_profit"] = result["contribution_margin"] - result["tax"] - result["penalties"] - result["deductions"] - result["acquiring_fee"]
    result = enrich_with_sku_map(result, input_tables.get("sku_map", pd.DataFrame()))
    write_csv(output_dir / "fact_sku_economics_day.csv", result)
    return result


def build_mart_profit_score(
    silver_dir: Path,
    bronze_dir: Path,
    output_dir: Path,
    fact_sku_day: pd.DataFrame,
    economics: pd.DataFrame,
    unit_costs: pd.DataFrame,
    input_tables: dict[str, pd.DataFrame],
) -> pd.DataFrame:
    if fact_sku_day.empty and economics.empty:
        result = pd.DataFrame()
        write_csv(output_dir / "mart_profit_score.csv", result)
        return result

    if fact_sku_day.empty:
        base_cols = ["token_owner", "nm_id", "wb_date"] if "token_owner" in economics.columns else ["nm_id", "wb_date"]
        base = economics[base_cols].drop_duplicates().copy()
    else:
        base_cols = ["token_owner", "nm_id", "wb_date", "avg_price", "sales_qty", "return_qty", "returns_qty", "revenue", "buyout_rate", "stock_qty"]
        base = fact_sku_day[[col for col in base_cols if col in fact_sku_day.columns]].copy()
    base["nm_id"] = clean_id(base["nm_id"])
    base = base[(base["nm_id"] != "") & (base["nm_id"] != "0")].copy()

    econ_cols = [
        "nm_id",
        "wb_date",
        "sales_qty",
        "return_qty",
        "revenue",
        "wb_payout",
        "cogs",
        "cogs_total",
        "gross_profit",
        "contribution_margin",
        "net_profit",
        "wb_commission",
        "wb_logistics",
        "storage",
        "paid_acceptance",
        "ad_spend",
        "return_losses",
        "tax",
    ]
    if not economics.empty:
        econ = economics[[col for col in econ_cols if col in economics.columns]].copy()
        if "token_owner" in economics.columns and "token_owner" not in econ.columns:
            econ["token_owner"] = economics["token_owner"]
        econ = econ.rename(columns={col: f"actual_{col}" for col in econ.columns if col not in {"token_owner", "nm_id", "wb_date"}})
        base = base.merge(econ, on=join_keys(base, econ, ["nm_id", "wb_date"]), how="outer")

    cogs = load_estimated_cogs(silver_dir, unit_costs, input_tables)
    if not cogs.empty:
        base = base.merge(cogs[["nm_id", "cogs", "cogs_source"]].drop_duplicates("nm_id"), on="nm_id", how="left")

    for col in ["avg_price", "sales_qty", "return_qty", "returns_qty", "revenue", "actual_sales_qty", "actual_return_qty", "actual_revenue", "actual_contribution_margin", "actual_net_profit", "actual_cogs", "cogs"]:
        if col not in base.columns:
            base[col] = 0
        base[col] = to_num(base[col], 0)

    base["sales_qty_effective"] = base["actual_sales_qty"].where(base["actual_sales_qty"] > 0, base["sales_qty"])
    base["revenue_effective"] = base["actual_revenue"].where(base["actual_revenue"] != 0, base["revenue"])
    avg_price = to_num(base.get("avg_price", 0), 0)
    unit_price_from_revenue = base["revenue_effective"] / base["sales_qty_effective"].where(base["sales_qty_effective"] > 0, 1)
    base["unit_price"] = avg_price.where(avg_price > 0, unit_price_from_revenue)
    base["unit_cogs"] = base["actual_cogs"].where(base["actual_cogs"] > 0, base["cogs"])

    estimated_commission = cost_assumption_series(unit_costs, "РєРѕРјРёСЃСЃРёСЏ", base["unit_price"])
    estimated_logistics = cost_assumption_series(unit_costs, "Р»РѕРіРёСЃС‚РёРєР°", base["unit_price"])
    estimated_storage = cost_assumption_series(unit_costs, "С…СЂР°РЅРµРЅРёРµ", base["unit_price"])
    estimated_acceptance = cost_assumption_series(unit_costs, "РїСЂРё", base["unit_price"])
    estimated_ad = cost_assumption_series(unit_costs, "СЂРµРєР»Р°РјР°", base["unit_price"])
    estimated_tax = cost_assumption_series(unit_costs, "РЅР°Р»РѕРі", base["unit_price"])
    estimated_return = cost_assumption_series(unit_costs, "РѕР±СЂР°С‚РЅР°СЏ", base["unit_price"])
    base["estimated_variable_cost_per_unit"] = (
        base["unit_cogs"]
        + estimated_commission
        + estimated_logistics
        + estimated_storage
        + estimated_acceptance
        + estimated_ad
        + estimated_tax
        + estimated_return
    )
    base["estimated_contribution_margin_per_unit"] = base["unit_price"] - base["estimated_variable_cost_per_unit"]
    actual_margin_per_unit = base["actual_contribution_margin"] / base["actual_sales_qty"].where(base["actual_sales_qty"] > 0, 1)
    base["contribution_margin_per_unit"] = actual_margin_per_unit.where(base["actual_sales_qty"] > 0, base["estimated_contribution_margin_per_unit"])
    actual_profit_per_unit = base["actual_net_profit"] / base["actual_sales_qty"].where(base["actual_sales_qty"] > 0, 1)
    base["net_profit_per_unit"] = actual_profit_per_unit.where(base["actual_sales_qty"] > 0, base["estimated_contribution_margin_per_unit"])
    base["margin_rate"] = (base["contribution_margin_per_unit"] / base["unit_price"].where(base["unit_price"] > 0, 1)).clip(-1, 1)
    base["profit_score"] = (
        scale_01(base["contribution_margin_per_unit"]) * 0.45
        + scale_01(base["net_profit_per_unit"]) * 0.25
        + (base["margin_rate"].clip(0, 0.8) / 0.8) * 0.30
    ).clip(0, 1).round(4)
    has_actual_sales = base["actual_sales_qty"] > 0
    has_cogs = base["unit_cogs"] > 0
    base["cost_data_quality"] = "insufficient_cost_data"
    base.loc[has_cogs & ~has_actual_sales, "cost_data_quality"] = "estimated_with_cogs"
    base.loc[has_actual_sales & ~has_cogs, "cost_data_quality"] = "actual_without_cogs"
    base.loc[has_actual_sales & has_cogs, "cost_data_quality"] = "actual_with_cogs"
    base.loc[(~has_cogs) & (~has_actual_sales), "profit_score"] = base.loc[(~has_cogs) & (~has_actual_sales), "profit_score"].clip(upper=0.35)
    base.loc[has_actual_sales & (~has_cogs), "profit_score"] = base.loc[has_actual_sales & (~has_cogs), "profit_score"].clip(upper=0.50)
    base["profit_priority"] = "C"
    base.loc[(base["profit_score"] >= 0.50) & (base["margin_rate"] > 0), "profit_priority"] = "B"
    base.loc[(base["profit_score"] >= 0.70) & (base["margin_rate"] >= 0.25), "profit_priority"] = "A"
    base["profit_basis"] = "estimated_public"
    base.loc[base["actual_sales_qty"] > 0, "profit_basis"] = "actual_friend_sales"
    base = enrich_with_sku_map(base, input_tables.get("sku_map", pd.DataFrame()))

    keep = [
        "nm_id",
        "vendor_code",
        "brand",
        "sku_group",
        "width_cm",
        "height_cm",
        "set_qty",
        "is_own_sku",
        "is_friend_sku",
        "is_focus_competitor",
        "launch_priority",
        "wb_date",
        "profit_priority",
        "profit_score",
        "profit_basis",
        "cost_data_quality",
        "unit_price",
        "unit_cogs",
        "estimated_variable_cost_per_unit",
        "estimated_contribution_margin_per_unit",
        "contribution_margin_per_unit",
        "net_profit_per_unit",
        "margin_rate",
        "sales_qty_effective",
        "revenue_effective",
        "actual_contribution_margin",
        "actual_net_profit",
        "cogs_source",
    ]
    result = base[[col for col in keep if col in base.columns]].copy()
    for col in ["unit_price", "unit_cogs", "estimated_variable_cost_per_unit", "estimated_contribution_margin_per_unit", "contribution_margin_per_unit", "net_profit_per_unit", "margin_rate", "sales_qty_effective", "revenue_effective", "actual_contribution_margin", "actual_net_profit"]:
        if col in result.columns:
            result[col] = to_num(result[col], 0).round(4)
    result = result.sort_values(["profit_priority", "profit_score", "contribution_margin_per_unit"], ascending=[True, False, False])
    write_csv(output_dir / "mart_profit_score.csv", result)
    return result


def build_mart_warehouse_score(output_dir: Path, fact_sku_query_dest_day: pd.DataFrame, niche_score: pd.DataFrame) -> pd.DataFrame:
    if fact_sku_query_dest_day.empty:
        result = pd.DataFrame()
        write_csv(output_dir / "mart_warehouse_score.csv", result)
        return result

    data = fact_sku_query_dest_day.copy()
    latest = latest_niche_by_query(niche_score)
    if not latest.empty:
        keep = ["norm_query", "query_cluster", "intent"]
        data = data.merge(latest[[col for col in keep if col in latest.columns]].drop_duplicates("norm_query"), on="norm_query", how="left")
    if "query_cluster" not in data.columns:
        data["query_cluster"] = data.get("norm_query", "")
    data["query_cluster"] = data["query_cluster"].fillna("").astype(str).str.strip().replace("", "unknown")
    data["query_frequency_num"] = to_num(data.get("query_frequency", 0), 0)
    data["exposure_num"] = to_num(data.get("exposure_score", 0), 0)
    data["position_num"] = to_num(data.get("best_position", 0), 0)
    data["stock_num"] = to_num(data.get("total_quantity", 0), 0)
    data["delivery_num"] = to_num(data.get("time2", 0), 0)
    data["ad_num"] = to_num(data.get("is_advert", 0), 0)
    group_cols = ["dest", "dest_label", "wb_date", "query_cluster"]

    query_part = data.drop_duplicates([*group_cols, "norm_query"]).groupby(group_cols, dropna=False).agg(
        parsed_query_count=("norm_query", "nunique"),
        demand_daily_est=("query_frequency_num", "sum"),
        top_queries=("query", compact_top_values),
    ).reset_index()
    serp_part = data.groupby(group_cols, dropna=False).agg(
        sku_count=("nm_id", "nunique"),
        serp_rows=("nm_id", "count"),
        exposure_score_sum=("exposure_num", "sum"),
        best_position_median=("position_num", "median"),
        avg_delivery_time=("delivery_num", "mean"),
        stock_available_share=("stock_num", lambda s: float((to_num(s, 0) > 0).mean()) if len(s) else 0),
        avg_stock_qty=("stock_num", "mean"),
        ad_share=("ad_num", "mean"),
        sample_nm_ids=("nm_id", compact_top_values),
    ).reset_index()
    result = query_part.merge(serp_part, on=group_cols, how="outer")
    for col in ["demand_daily_est", "exposure_score_sum", "avg_delivery_time", "stock_available_share", "avg_stock_qty", "ad_share"]:
        if col not in result.columns:
            result[col] = 0
        result[col] = to_num(result[col], 0)
    result["demand_score"] = scale_01(result["demand_daily_est"])
    result["delivery_gap_score"] = scale_01(result["avg_delivery_time"])
    result["stock_gap_score"] = (1 - result["stock_available_share"].clip(0, 1)).clip(0, 1)
    result["ad_access_score"] = (1 - result["ad_share"].clip(0, 1)).clip(0, 1)
    result["warehouse_score"] = (
        result["demand_score"] * 0.45
        + result["delivery_gap_score"] * 0.25
        + result["stock_gap_score"] * 0.15
        + result["ad_access_score"] * 0.15
    ).clip(0, 1).round(4)
    result["warehouse_priority"] = "C"
    result.loc[result["warehouse_score"] >= 0.45, "warehouse_priority"] = "B"
    result.loc[result["warehouse_score"] >= 0.65, "warehouse_priority"] = "A"
    result["warehouse_recommendation"] = "low_priority"
    result.loc[result["warehouse_priority"].eq("B"), "warehouse_recommendation"] = "test_stock"
    result.loc[result["warehouse_priority"].eq("A"), "warehouse_recommendation"] = "ship_priority"

    keep = [
        "dest",
        "dest_label",
        "wb_date",
        "query_cluster",
        "warehouse_priority",
        "warehouse_score",
        "warehouse_recommendation",
        "demand_score",
        "delivery_gap_score",
        "stock_gap_score",
        "ad_access_score",
        "demand_daily_est",
        "parsed_query_count",
        "sku_count",
        "serp_rows",
        "exposure_score_sum",
        "best_position_median",
        "avg_delivery_time",
        "stock_available_share",
        "avg_stock_qty",
        "ad_share",
        "top_queries",
        "sample_nm_ids",
    ]
    result = result[[col for col in keep if col in result.columns]].sort_values(["warehouse_priority", "warehouse_score", "demand_daily_est"], ascending=[True, False, False])
    write_csv(output_dir / "mart_warehouse_score.csv", result)
    return result


def build_mart_sku_opportunity_score(
    silver_dir: Path,
    output_dir: Path,
    fact_sku_day: pd.DataFrame,
    fact_sku_query_dest_day: pd.DataFrame,
    profit_score: pd.DataFrame,
) -> pd.DataFrame:
    if fact_sku_day.empty:
        result = pd.DataFrame()
        write_csv(output_dir / "mart_sku_opportunity_score.csv", result)
        return result

    base = fact_sku_day.copy()
    base["nm_id"] = clean_id(base["nm_id"])
    base = base[(base["nm_id"] != "") & (base["nm_id"] != "0")].copy()
    attrs = read_csv(silver_dir / "silver_sku_attributes.csv")
    if not attrs.empty:
        attr_cols = ["nm_id", "product_name", "subject_id", "width", "height", "is_set", "material_tokens", "color_tokens", "photo_count", "description_len", "keyword_coverage_score", "feedbacks", "review_rating"]
        attrs_keep = attrs[[col for col in attr_cols if col in attrs.columns]].drop_duplicates("nm_id")
        base = base.merge(attrs_keep, on="nm_id", how="left", suffixes=("", "_attr"))

    if not fact_sku_query_dest_day.empty:
        q = fact_sku_query_dest_day.copy()
        q["query_frequency_num"] = to_num(q.get("query_frequency", 0), 0)
        q["exposure_num"] = to_num(q.get("exposure_score", 0), 0)
        q["position_num"] = to_num(q.get("best_position", 0), 0)
        query_summary = q.groupby(["nm_id", "wb_date"], dropna=False).agg(
            query_count=("query", "nunique"),
            query_demand=("query_frequency_num", "sum"),
            exposure_sum=("exposure_num", "sum"),
            best_query_position=("position_num", "min"),
            top_queries=("query", compact_top_values),
            dest_coverage=("dest_label", compact_top_values),
        ).reset_index()
        base = base.merge(query_summary, on=["nm_id", "wb_date"], how="left")

    if not profit_score.empty:
        profit_keep = ["nm_id", "wb_date", "profit_score", "profit_priority", "profit_basis", "cost_data_quality", "contribution_margin_per_unit", "margin_rate"]
        base = base.merge(profit_score[[col for col in profit_keep if col in profit_score.columns]], on=["nm_id", "wb_date"], how="left")

    for col in ["query_demand", "exposure_sum", "exposure_proxy", "best_position", "best_query_position", "feedbacks", "feedbacks_attr", "photo_count", "photo_count_attr", "description_len", "description_len_attr", "seo_score", "keyword_coverage_score", "stock_qty", "avg_delivery_time", "sales_qty", "revenue", "profit_score"]:
        if col not in base.columns:
            base[col] = 0
        base[col] = to_num(base[col], 0)
    base["feedbacks_effective"] = base["feedbacks"].where(base["feedbacks"] > 0, base["feedbacks_attr"])
    base["photo_count_effective"] = base["photo_count"].where(base["photo_count"] > 0, base["photo_count_attr"])
    base["description_len_effective"] = base["description_len"].where(base["description_len"] > 0, base["description_len_attr"])
    base["seo_score_effective"] = base["seo_score"].where(base["seo_score"] > 0, base["keyword_coverage_score"])
    base["demand_signal"] = base["query_demand"].where(base["query_demand"] > 0, base["exposure_proxy"])
    base["demand_score"] = scale_01(base["demand_signal"])
    base["exposure_score_norm"] = scale_01(base["exposure_sum"].where(base["exposure_sum"] > 0, base["exposure_proxy"]))
    position_signal = base["best_query_position"].where(base["best_query_position"] > 0, base["best_position"])
    base["position_score"] = scale_01(position_signal.replace(0, math.nan).fillna(position_signal.max() if len(position_signal) else 0), inverse=True)
    content_quality = (
        (base["photo_count_effective"].clip(0, 10) / 10) * 0.35
        + base["seo_score_effective"].clip(0, 1) * 0.40
        + (base["description_len_effective"].clip(0, 1500) / 1500) * 0.25
    ).clip(0, 1)
    base["content_gap_score"] = (1 - content_quality).clip(0, 1)
    width_present = to_num(first_existing(base, ["width"], 0), 0) > 0
    height_present = to_num(first_existing(base, ["height"], 0), 0) > 0
    base["card_data_quality_score"] = (
        base.get("product_name", pd.Series("", index=base.index)).fillna("").astype(str).str.strip().ne("").astype(float) * 0.25
        + (width_present & height_present).astype(float) * 0.35
        + (base["photo_count_effective"] > 0).astype(float) * 0.20
        + (base["seo_score_effective"] > 0).astype(float) * 0.20
    ).clip(0, 1)
    base["feedback_entry_score"] = scale_01(base["feedbacks_effective"], inverse=True)
    stock_score = (base["stock_qty"] > 0).astype(float)
    delivery_score = scale_01(base["avg_delivery_time"], inverse=True)
    base["availability_score"] = (stock_score * 0.55 + delivery_score * 0.45).clip(0, 1)
    base["profit_score"] = to_num(base.get("profit_score", 0), 0)
    base["sku_opportunity_score"] = (
        base["demand_score"] * 0.25
        + base["profit_score"] * 0.25
        + base["content_gap_score"] * 0.15
        + base["feedback_entry_score"] * 0.15
        + base["availability_score"] * 0.10
        + base["position_score"] * 0.10
    ).clip(0, 1).round(4)
    weak_card_data = base["card_data_quality_score"] < 0.35
    weak_profit_data = base.get("cost_data_quality", pd.Series("", index=base.index)).fillna("").astype(str).isin(["", "insufficient_cost_data"])
    base.loc[weak_card_data, "sku_opportunity_score"] = base.loc[weak_card_data, "sku_opportunity_score"].clip(upper=0.44)
    base.loc[weak_profit_data, "sku_opportunity_score"] = base.loc[weak_profit_data, "sku_opportunity_score"].clip(upper=0.54)
    base["sku_priority"] = "C"
    base.loc[base["sku_opportunity_score"] >= 0.45, "sku_priority"] = "B"
    base.loc[base["sku_opportunity_score"] >= 0.65, "sku_priority"] = "A"
    base["sku_recommendation"] = "watch"
    base.loc[base["sku_priority"].eq("C"), "sku_recommendation"] = "avoid_or_wait"
    base.loc[base["sku_priority"].eq("B"), "sku_recommendation"] = "test_or_improve"
    base.loc[base["sku_priority"].eq("A"), "sku_recommendation"] = "launch_or_scale"
    base.loc[(base["content_gap_score"] >= 0.55) & (base["sku_priority"].isin(["A", "B"])), "sku_recommendation"] = "improve_card_or_clone_weak_winner"
    base.loc[weak_card_data, "sku_recommendation"] = "parse_card_before_decision"
    base.loc[weak_profit_data & ~weak_card_data, "sku_recommendation"] = "add_cost_before_decision"
    base["sku_basis"] = "public_or_estimated"
    base.loc[to_num(base.get("sales_qty", 0), 0) > 0, "sku_basis"] = "friend_actual_sales"

    keep = [
        "nm_id",
        "wb_date",
        "brand",
        "sku_group",
        "sku_size",
        "width_cm",
        "height_cm",
        "set_qty",
        "is_own_sku",
        "is_friend_sku",
        "is_focus_competitor",
        "is_competitor_focus",
        "sku_priority",
        "sku_opportunity_score",
        "sku_recommendation",
        "sku_basis",
        "product_name",
        "subject_id",
        "width",
        "height",
        "is_set",
        "material_tokens",
        "color_tokens",
        "demand_score",
        "profit_score",
        "content_gap_score",
        "card_data_quality_score",
        "feedback_entry_score",
        "availability_score",
        "position_score",
        "query_demand",
        "exposure_sum",
        "best_query_position",
        "query_count",
        "top_queries",
        "dest_coverage",
        "feedbacks_effective",
        "photo_count_effective",
        "seo_score_effective",
        "stock_qty",
        "avg_delivery_time",
        "contribution_margin_per_unit",
        "margin_rate",
        "profit_priority",
        "profit_basis",
        "cost_data_quality",
    ]
    result = base[[col for col in keep if col in base.columns]].copy()
    for col in ["sku_opportunity_score", "demand_score", "profit_score", "content_gap_score", "card_data_quality_score", "feedback_entry_score", "availability_score", "position_score", "query_demand", "exposure_sum", "best_query_position", "feedbacks_effective", "photo_count_effective", "seo_score_effective", "stock_qty", "avg_delivery_time", "contribution_margin_per_unit", "margin_rate"]:
        if col in result.columns:
            result[col] = to_num(result[col], 0).round(4)
    result = result.sort_values(["sku_priority", "sku_opportunity_score", "query_demand"], ascending=[True, False, False])
    write_csv(output_dir / "mart_sku_opportunity_score.csv", result)
    return result


def build_features_sku_day(output_dir: Path, fact_sku_day: pd.DataFrame, fact_sku_query_dest_day: pd.DataFrame, fact_query_day: pd.DataFrame, economics: pd.DataFrame) -> pd.DataFrame:
    if fact_sku_day.empty:
        result = pd.DataFrame()
        write_csv(output_dir / "features_sku_day.csv", result)
        return result
    base = fact_sku_day.copy()
    base["date_dt"] = pd.to_datetime(base["wb_date"], errors="coerce")
    base = base.sort_values(["nm_id", "date_dt"])
    for col in ["best_position", "avg_price", "feedbacks", "rating", "stock_qty", "avg_delivery_time", "exposure_proxy"]:
        if col not in base.columns:
            base[col] = 0
        base[col + "_num"] = to_num(base[col])
    base["best_position_1d"] = base["best_position_num"]
    base["avg_position_7d"] = base.groupby("nm_id")["best_position_num"].transform(lambda s: s.rolling(7, min_periods=1).mean())
    base["position_delta_3d"] = base.groupby("nm_id")["best_position_num"].transform(lambda s: s.diff(3).fillna(0))
    base["price_delta_7d"] = base.groupby("nm_id")["avg_price_num"].transform(lambda s: s.diff(7).fillna(0))
    base["feedback_velocity_7d"] = base.groupby("nm_id")["feedbacks_num"].transform(lambda s: s.diff(7).fillna(0))
    base["stockout_flag"] = (base["stock_qty_num"] <= 0).astype(int)
    base = add_calendar_window_metrics(
        base,
        "nm_id",
        "wb_date",
        [
            ("avg_position_7d_calendar", "best_position_num", 7, "mean"),
            ("avg_position_30d_calendar", "best_position_num", 30, "mean"),
            ("price_delta_7d_calendar", "avg_price_num", 7, "delta"),
            ("price_delta_30d_calendar", "avg_price_num", 30, "delta"),
            ("feedback_velocity_7d_calendar", "feedbacks_num", 7, "delta"),
            ("feedback_velocity_30d_calendar", "feedbacks_num", 30, "delta"),
            ("stockout_days_7d", "stockout_flag", 7, "sum"),
            ("stockout_days_30d", "stockout_flag", 30, "sum"),
            ("history_days_7d", "best_position_num", 7, "count"),
            ("history_days_30d", "best_position_num", 30, "count"),
        ],
    )
    base["stock_days_left"] = base.get("days_of_stock", 0)
    demand = fact_sku_query_dest_day.groupby(["nm_id", "wb_date"]).agg(
        query_demand_1d=("query_frequency", "sum"),
        query_demand_7d=("query_frequency", "sum"),
        weak_top20_count=("query", "count"),
        ad_share_7d=("is_advert", lambda s: to_num(s).mean()),
    ).reset_index() if not fact_sku_query_dest_day.empty else pd.DataFrame()
    if not demand.empty:
        base = base.merge(demand, on=["nm_id", "wb_date"], how="left")
    if not economics.empty:
        econ = economics[["nm_id", "wb_date", "net_profit", "contribution_margin", "cogs"]].copy()
        econ["margin_per_unit"] = to_num(econ["contribution_margin"]) / 1
        econ["profit_per_order"] = to_num(econ["net_profit"]) / 1
        base = base.merge(econ, on=["nm_id", "wb_date"], how="left")
    keep = [
        "nm_id", "wb_date", "best_position_1d", "avg_position_7d", "position_delta_3d",
        "orders_asof_matched_qty", "orders_asof_unmatched_qty",
        "query_demand_1d", "query_demand_7d", "price_delta_7d", "feedbacks", "new_reviews_lagged", "review_sales_proxy", "feedback_velocity_7d",
        "avg_position_7d_calendar", "avg_position_30d_calendar", "price_delta_7d_calendar", "price_delta_30d_calendar",
        "feedback_velocity_7d_calendar", "feedback_velocity_30d_calendar", "stockout_days_7d", "stockout_days_30d", "history_days_7d", "history_days_30d",
        "rating_delta", "stock_qty", "stockout_flag", "stock_days_left", "avg_delivery_time",
        "photo_count", "seo_score", "description_len", "weak_top20_count", "ad_share", "ad_share_7d",
        "margin_per_unit", "profit_per_order", "net_profit", "contribution_margin",
    ]
    result = base[[col for col in keep if col in base.columns]].copy()
    write_csv(output_dir / "features_sku_day.csv", result)
    return result


def first_existing(frame: pd.DataFrame, names: list[str], default=""):
    for name in names:
        if name in frame.columns:
            return frame[name]
    return pd.Series(default, index=frame.index)


def coalesce_num(frame: pd.DataFrame, names: list[str], default=0.0, positive_only: bool = False) -> pd.Series:
    result = pd.Series(default, index=frame.index, dtype="float64")
    filled = pd.Series(False, index=frame.index)
    for name in names:
        if name not in frame.columns:
            continue
        values = to_num(frame[name], math.nan)
        valid = values.notna()
        if positive_only:
            valid = valid & (values > 0)
        take = valid & ~filled
        result.loc[take] = values.loc[take]
        filled.loc[take] = True
    return result.fillna(default)


def add_calendar_window_metrics(
    frame: pd.DataFrame,
    group_col: str | list[str],
    date_col: str,
    specs: list[tuple[str, str, int, str]],
) -> pd.DataFrame:
    group_cols = [group_col] if isinstance(group_col, str) else list(group_col)
    if frame.empty or any(col not in frame.columns for col in group_cols) or date_col not in frame.columns:
        return frame
    result = frame.copy()
    date_key = "__window_date"
    result[date_key] = pd.to_datetime(result[date_col], errors="coerce")
    for output_col, _source_col, _days, _agg in specs:
        if output_col not in result.columns:
            result[output_col] = 0.0
    valid = result[result[date_key].notna()].sort_values([*group_cols, date_key]).copy()
    if valid.empty:
        return result.drop(columns=[date_key])
    for output_col, source_col, days, agg in specs:
        if source_col not in result.columns:
            continue
        value_key = "__window_value"
        valid[value_key] = to_num(result.loc[valid.index, source_col], 0).to_numpy()
        roller = valid.groupby(group_cols, dropna=False).rolling(f"{days}D", on=date_key)[value_key]
        if agg == "sum":
            values = roller.sum().to_numpy()
        elif agg == "mean":
            values = roller.mean().to_numpy()
        elif agg == "max":
            values = roller.max().to_numpy()
        elif agg == "count":
            values = roller.count().to_numpy()
        elif agg == "delta":
            values = roller.apply(lambda arr: arr[-1] - arr[0], raw=True).to_numpy()
        else:
            values = roller.apply(lambda arr: arr[-1], raw=True).to_numpy()
        result.loc[valid.index, output_col] = values
        valid = valid.drop(columns=[value_key])
    return result.drop(columns=[date_key])


def confidence_from_score(score: pd.Series) -> pd.Series:
    numeric = to_num(score, 0).clip(0, 1)
    return pd.Series("low", index=numeric.index).where(numeric < 0.5, "medium").where(numeric < 0.8, "high")


def file_freshness_hours(path: Path, snapshot_ts: str) -> float:
    if not path.exists():
        return math.nan
    snapshot_dt = pd.to_datetime(snapshot_ts, errors="coerce")
    if pd.isna(snapshot_dt):
        snapshot_dt = pd.Timestamp.now()
    mtime = pd.to_datetime(datetime.fromtimestamp(path.stat().st_mtime))
    return round(max((snapshot_dt - mtime).total_seconds() / 3600, 0), 4)


def source_quality_row(source_name: str, path: Path, snapshot_ts: str, required: bool = True, allow_empty: bool = False) -> dict:
    exists = path.exists()
    size = path.stat().st_size if exists else 0
    frame = read_csv(path) if exists and size > 0 else pd.DataFrame()
    rows = len(frame) if exists and size > 0 else 0
    errors: list[str] = []
    if required and not exists:
        errors.append("missing")
    elif exists and size == 0:
        errors.append("empty_file")
    elif required and rows == 0 and not allow_empty:
        errors.append("no_rows")
    status = "ok"
    if errors:
        status = "error" if required else "warn"
    elif not required and not exists:
        status = "warn"
    return {
        "source_name": source_name,
        "file_path": str(path),
        "file_name": path.name,
        "required_flag": int(required),
        "rows": rows,
        "last_fetched_at": datetime.fromtimestamp(path.stat().st_mtime).isoformat(timespec="seconds") if exists else "",
        "freshness_hours": file_freshness_hours(path, snapshot_ts) if exists else "",
        "errors": "|".join(errors),
        "quality_status": status,
    }


def build_data_quality_report(
    bronze_dir: Path,
    silver_dir: Path,
    input_dir: Path,
    output_dir: Path,
    snapshot_ts: str,
) -> pd.DataFrame:
    sources: list[tuple[str, Path, bool, bool]] = [
        ("bronze.public.serp_products", bronze_dir / "public_competitor" / "public" / "serp_products.csv", True, False),
        ("bronze.public.query_totals", bronze_dir / "public_competitor" / "public" / "query_totals.csv", True, False),
        ("bronze.public.serp_summary", bronze_dir / "public_competitor" / "public" / "serp_summary.csv", True, False),
        ("bronze.public.warehouse_distribution", bronze_dir / "public_competitor" / "public" / "warehouse_distribution.csv", True, False),
        ("bronze.query_presets.selected", bronze_dir / "query_presets" / "selected_presets.csv", False, True),
        ("bronze.query_presets.map", bronze_dir / "query_presets" / "query_preset_map.csv", False, True),
        ("input.search_queries", input_dir, True, False),
        ("input.unit_costs_manual", input_dir / "unit_costs_manual.csv", True, True),
        ("input.sku_map", input_dir / "sku_map.csv", True, True),
        ("input.manual_actions", input_dir / "manual_actions.csv", True, True),
        ("silver.serp_products", silver_dir / "silver_serp_products.csv", True, False),
        ("silver.query_frequency", silver_dir / "silver_query_frequency.csv", True, False),
        ("silver.sku_map", silver_dir / "silver_sku_map.csv", True, True),
        ("silver.manual_actions", silver_dir / "silver_manual_actions.csv", True, True),
        ("silver.ad_nm_day", silver_dir / "silver_ad_nm_day.csv", False, True),
        ("silver.ad_query_day", silver_dir / "silver_ad_query_day.csv", False, True),
        ("silver.promo_sku_day", silver_dir / "silver_promo_sku_day.csv", False, True),
        ("silver.price_sku_day", silver_dir / "silver_price_sku_day.csv", False, True),
        ("silver.region_sales_day", silver_dir / "silver_region_sales_day.csv", False, True),
    ]

    rows = []
    for source_name, path, required, allow_empty in sources:
        if path.is_dir():
            files = search_query_xlsx_files(path) if source_name == "input.search_queries" else [item for item in path.glob("*.xlsx") if not item.name.startswith("~$")]
            row = {
                "source_name": source_name,
                "file_path": str(path),
                "file_name": path.name,
                "required_flag": int(required),
                "rows": len(files),
                "last_fetched_at": max((datetime.fromtimestamp(item.stat().st_mtime).isoformat(timespec="seconds") for item in files), default=""),
                "freshness_hours": min((file_freshness_hours(item, snapshot_ts) for item in files), default=""),
                "errors": "" if files else "missing",
                "quality_status": "ok" if files else "error",
            }
            rows.append(row)
            continue
        rows.append(source_quality_row(source_name, path, snapshot_ts, required, allow_empty))

    for path in sorted(output_dir.glob("*.csv")):
        if path.name == "data_quality_report.csv":
            continue
        rows.append(source_quality_row(f"gold.{path.stem}", path, snapshot_ts, required=False))

    result = pd.DataFrame(rows)
    write_csv(output_dir / "data_quality_report.csv", result)
    return result


def build_mart_query_sku_visibility(output_dir: Path, fact_sku_query_dest_day: pd.DataFrame, input_tables: dict[str, pd.DataFrame]) -> pd.DataFrame:
    if fact_sku_query_dest_day.empty:
        result = pd.DataFrame()
        write_csv(output_dir / "mart_query_sku_visibility.csv", result)
        return result
    data = fact_sku_query_dest_day.copy()
    data["nm_id"] = clean_id(data["nm_id"])
    data = enrich_with_sku_map(data, input_tables.get("sku_map", pd.DataFrame()))
    rename = {"time2": "delivery_time2", "review_rating": "rating"}
    data = data.rename(columns={k: v for k, v in rename.items() if k in data.columns})
    if "wh_label" not in data.columns:
        data["wh_label"] = data.get("dest_label", "")
    if "supplier" not in data.columns:
        data["supplier"] = first_existing(data, ["supplier_name", "supplier_id"], "")
    for col in ["query_frequency", "position_weight", "region_coefficient", "exposure_score", "price_rub", "discount_percent", "feedbacks", "rating", "total_quantity", "delivery_time2"]:
        if col in data.columns:
            data[col] = to_num(data[col], 0).round(4)
    for col in ["best_position", "organic_position", "ad_position"]:
        if col in data.columns:
            values = to_num(data[col], math.nan).round(4)
            missing = values.isna() | values.le(0)
            data[col] = values.astype(object)
            if col in {"organic_position", "ad_position"}:
                data.loc[missing, col] = ""
    data["data_confidence"] = confidence_from_score(
        (to_num(first_existing(data, ["query_frequency"], 0), 0).gt(0).astype(int) * 0.35)
        + (to_num(first_existing(data, ["best_position"], 999), 999).lt(999).astype(int) * 0.35)
        + (to_num(first_existing(data, ["price_rub"], 0), 0).gt(0).astype(int) * 0.15)
        + (to_num(first_existing(data, ["total_quantity"], 0), 0).ge(0).astype(int) * 0.15)
    )
    keep = [
        "wb_date", "query", "dest", "dest_label", "nm_id", "name", "brand", "supplier", "sku_group", "sku_size", "width_cm", "height_cm", "set_qty",
        "query_frequency", "best_position", "organic_position", "ad_position", "is_advert",
        "price_rub", "discount_percent", "feedbacks", "rating", "total_quantity", "delivery_time2", "wh_label",
        "position_weight", "region_coefficient", "exposure_score",
        "is_own_sku", "is_friend_sku", "is_focus_competitor", "is_competitor_focus", "data_confidence",
    ]
    result = data[[col for col in keep if col in data.columns]].copy()
    result = result.sort_values(["wb_date", "query", "dest_label", "best_position"], ascending=[False, True, True, True])
    write_csv(output_dir / "mart_query_sku_visibility.csv", result)
    return result


def query_recommended_action(row: pd.Series) -> str:
    score = float(row.get("opportunity_score", 0) or 0)
    freq = float(row.get("query_frequency", 0) or 0)
    ad_share = float(row.get("ad_share_top20", 0) or 0)
    weak = float(row.get("weak_top20_count", 0) or 0)
    price = float(row.get("median_price_top20", row.get("avg_price_top20", 0)) or 0)
    if freq <= 0:
        return "parse_deeper"
    if score >= 0.70 and ad_share < 0.35:
        return "seo_priority"
    if score >= 0.55 and ad_share >= 0.35:
        return "ad_test"
    if score >= 0.50 and weak >= 5 and price > 0:
        return "matrix_candidate"
    if score < 0.20:
        return "avoid"
    return "monitor"


def load_query_totals_for_gold(bronze_dir: Path) -> pd.DataFrame:
    frames = [read_csv(path) for path in bronze_dir.rglob("query_totals.csv")]
    frames = [frame for frame in frames if not frame.empty]
    if not frames:
        return pd.DataFrame()
    data = pd.concat(frames, ignore_index=True)
    data["norm_query"] = norm_query(first_existing(data, ["normquery", "query"], ""))
    data["dest"] = clean_id(first_existing(data, ["dest"], ""))
    data["wb_date"] = pd.to_datetime(first_existing(data, ["snapshot_ts"], ""), errors="coerce").dt.date.astype(str)
    data["total_catalog_num"] = to_num(first_existing(data, ["total_catalog"], 0), 0)
    data = data[(data["norm_query"] != "") & (data["wb_date"] != "NaT")].copy()
    if data.empty:
        return pd.DataFrame()
    return data.groupby(["wb_date", "norm_query", "dest"], dropna=False).agg(total_catalog=("total_catalog_num", "max")).reset_index()


def build_mart_query_opportunity(
    output_dir: Path,
    fact_query_day: pd.DataFrame,
    fact_sku_query_dest_day: pd.DataFrame,
    bronze_dir: Path,
) -> pd.DataFrame:
    if fact_query_day.empty and fact_sku_query_dest_day.empty:
        result = pd.DataFrame()
        write_csv(output_dir / "mart_query_opportunity.csv", result)
        return result

    base = pd.DataFrame()
    if not fact_sku_query_dest_day.empty:
        f = fact_sku_query_dest_day.copy()
        f["norm_query"] = norm_query(first_existing(f, ["norm_query", "query"], ""))
        f["dest"] = clean_id(first_existing(f, ["dest"], ""))
        f["best_position_num"] = to_num(first_existing(f, ["best_position"], 0), 999)
        f["price_num"] = to_num(first_existing(f, ["price_rub"], 0), 0)
        f["feedbacks_num"] = to_num(first_existing(f, ["feedbacks"], 0), 0)
        f["is_advert_num"] = to_num(first_existing(f, ["is_advert"], 0), 0)
        f["delivery_time2_num"] = to_num(first_existing(f, ["time2", "delivery_time2"], 0), 0)
        f["supplier_clean"] = first_existing(f, ["supplier_id", "supplier", "brand"], "").astype(str).str.strip()
        f["weak_card"] = (f["feedbacks_num"] < 50).astype(int)

        def concentration(series: pd.Series) -> float:
            values = series.astype(str).str.strip()
            values = values[values != ""]
            counts = values.value_counts()
            return 0.0 if counts.empty else round(float(counts.iloc[0] / counts.sum()), 4)

        group_cols = ["wb_date", "query", "norm_query", "dest", "dest_label"]
        top20 = f[f["best_position_num"] <= 20].copy()
        top100 = f[f["best_position_num"] <= FIRST_PAGE_LIMIT].copy()
        top300 = f[f["best_position_num"] <= 300].copy()
        niche_all = f.copy()
        if not top100.empty:
            base = top100.groupby(group_cols, dropna=False).agg(
                avg_price_top100=("price_num", "mean"),
                median_price_top100=("price_num", "median"),
                median_feedbacks_top100=("feedbacks_num", "median"),
                ad_share_top100=("is_advert_num", "mean"),
                weak_top100_count=("weak_card", "sum"),
                top_suppliers_concentration=("supplier_clean", concentration),
                avg_delivery_time_top100=("delivery_time2_num", "mean"),
            ).reset_index()
        if not top300.empty:
            top300_metrics = top300.groupby(group_cols, dropna=False).agg(
                niche_products_top300=("nm_id", "nunique"),
                avg_price_top300=("price_num", "mean"),
                median_price_top300=("price_num", "median"),
                median_feedbacks_top300=("feedbacks_num", "median"),
                ad_share_top300=("is_advert_num", "mean"),
                weak_top300_count=("weak_card", "sum"),
                top_suppliers_concentration_top300=("supplier_clean", concentration),
                avg_delivery_time_top300=("delivery_time2_num", "mean"),
            ).reset_index()
            base = top300_metrics if base.empty else base.merge(top300_metrics, on=group_cols, how="outer")
        if not niche_all.empty:
            niche_metrics = niche_all.groupby(group_cols, dropna=False).agg(
                niche_products_all=("nm_id", "nunique"),
                avg_price_niche_all=("price_num", "mean"),
                median_price_niche_all=("price_num", "median"),
                median_feedbacks_niche_all=("feedbacks_num", "median"),
                ad_share_niche_all=("is_advert_num", "mean"),
                weak_niche_all_count=("weak_card", "sum"),
                top_suppliers_concentration_niche_all=("supplier_clean", concentration),
                avg_delivery_time_niche_all=("delivery_time2_num", "mean"),
                max_position_collected=("best_position_num", "max"),
            ).reset_index()
            base = niche_metrics if base.empty else base.merge(niche_metrics, on=group_cols, how="outer")
        if not top20.empty:
            top20_metrics = top20.groupby(group_cols, dropna=False).agg(
                avg_price_top20=("price_num", "mean"),
                median_price_top20=("price_num", "median"),
                median_feedbacks_top20=("feedbacks_num", "median"),
                ad_share_top20=("is_advert_num", "mean"),
                weak_top20_count=("weak_card", "sum"),
                avg_delivery_time_top20=("delivery_time2_num", "mean"),
            ).reset_index()
            base = top20_metrics if base.empty else base.merge(top20_metrics, on=group_cols, how="outer")

    if base.empty:
        q = fact_query_day.copy()
        q["norm_query"] = norm_query(first_existing(q, ["norm_query", "query"], ""))
        q["dest"] = clean_id(first_existing(q, ["dest"], ""))
        q["dest_label"] = first_existing(q, ["dest_label"], "")
        base = q[["wb_date", "query", "norm_query", "dest", "dest_label"]].drop_duplicates().copy()

    qfreq = query_frequency_lookup(fact_query_day)
    if not qfreq.empty:
        base = base.merge(qfreq[["norm_query", "wb_date", "query_frequency", "query_frequency_latest"]].drop_duplicates(["norm_query", "wb_date"]), on=["norm_query", "wb_date"], how="left")
    if "query_frequency" not in base.columns:
        base["query_frequency"] = 0
    base["query_frequency"] = to_num(base["query_frequency"], 0).where(
        to_num(base["query_frequency"], 0) > 0,
        to_num(first_existing(base, ["query_frequency_latest"], 0), 0),
    )

    totals = load_query_totals_for_gold(bronze_dir)
    if not totals.empty:
        base = base.merge(totals, on=["wb_date", "norm_query", "dest"], how="left")
    if "total_catalog" not in base.columns:
        base["total_catalog"] = 0

    for source, fallback in [
        ("avg_price_top20", "avg_price_top100"),
        ("median_price_top20", "median_price_top100"),
        ("median_feedbacks_top20", "median_feedbacks_top100"),
        ("ad_share_top20", "ad_share_top100"),
        ("weak_top20_count", "weak_top100_count"),
        ("avg_delivery_time_top20", "avg_delivery_time_top100"),
        ("avg_price_top300", "avg_price_top100"),
        ("median_price_top300", "median_price_top100"),
        ("median_feedbacks_top300", "median_feedbacks_top100"),
        ("ad_share_top300", "ad_share_top100"),
        ("weak_top300_count", "weak_top100_count"),
        ("avg_delivery_time_top300", "avg_delivery_time_top100"),
        ("avg_price_niche_all", "avg_price_top300"),
        ("median_price_niche_all", "median_price_top300"),
        ("median_feedbacks_niche_all", "median_feedbacks_top300"),
        ("ad_share_niche_all", "ad_share_top300"),
        ("weak_niche_all_count", "weak_top300_count"),
        ("avg_delivery_time_niche_all", "avg_delivery_time_top300"),
        ("top_suppliers_concentration_top300", "top_suppliers_concentration"),
        ("top_suppliers_concentration_niche_all", "top_suppliers_concentration_top300"),
    ]:
        if source not in base.columns:
            base[source] = first_existing(base, [fallback], 0)
    for col in [
        "query_frequency", "total_catalog",
        "avg_price_top20", "median_price_top20", "median_feedbacks_top20", "ad_share_top20", "weak_top20_count", "avg_delivery_time_top20",
        "avg_price_top100", "median_price_top100", "median_feedbacks_top100", "ad_share_top100", "weak_top100_count", "top_suppliers_concentration", "avg_delivery_time_top100",
        "niche_products_top300", "avg_price_top300", "median_price_top300", "median_feedbacks_top300", "ad_share_top300", "weak_top300_count", "top_suppliers_concentration_top300", "avg_delivery_time_top300",
        "niche_products_all", "avg_price_niche_all", "median_price_niche_all", "median_feedbacks_niche_all", "ad_share_niche_all", "weak_niche_all_count", "top_suppliers_concentration_niche_all", "avg_delivery_time_niche_all", "max_position_collected",
    ]:
        if col not in base.columns:
            base[col] = 0
        base[col] = to_num(base[col], 0)
    base["opportunity_score"] = (
        scale_01(base["query_frequency"]) * 0.35
        + scale_01(base["weak_top100_count"]) * 0.25
        + (1 - base["ad_share_top100"].clip(0, 1)) * 0.20
        + (1 - base["top_suppliers_concentration"].clip(0, 1)) * 0.20
    ).round(4)
    base["recommended_action"] = base.apply(query_recommended_action, axis=1)
    base["data_confidence"] = confidence_from_score(
        base["query_frequency"].gt(0).astype(int) * 0.40
        + base["total_catalog"].gt(0).astype(int) * 0.20
        + to_num(base["median_price_top100"], 0).gt(0).astype(int) * 0.20
        + to_num(base["ad_share_top100"], 0).ge(0).astype(int) * 0.20
    )
    keep = [
        "wb_date", "query", "dest", "dest_label", "query_frequency", "total_catalog",
        "avg_price_top20", "median_price_top20", "median_feedbacks_top20", "ad_share_top20",
        "weak_top20_count", "avg_delivery_time_top20",
        "avg_price_top100", "median_price_top100", "median_feedbacks_top100", "ad_share_top100",
        "weak_top100_count", "top_suppliers_concentration", "avg_delivery_time_top100",
        "niche_products_top300", "avg_price_top300", "median_price_top300", "median_feedbacks_top300", "ad_share_top300",
        "weak_top300_count", "top_suppliers_concentration_top300", "avg_delivery_time_top300",
        "niche_products_all", "avg_price_niche_all", "median_price_niche_all", "median_feedbacks_niche_all", "ad_share_niche_all",
        "weak_niche_all_count", "top_suppliers_concentration_niche_all", "avg_delivery_time_niche_all", "max_position_collected",
        "opportunity_score", "recommended_action", "data_confidence",
    ]
    result = base[[col for col in keep if col in base.columns]].sort_values(["opportunity_score", "query_frequency"], ascending=[False, False])
    write_csv(output_dir / "mart_query_opportunity.csv", result)
    return result


def build_mart_daily_sku_control(
    silver_dir: Path,
    output_dir: Path,
    fact_sku_day: pd.DataFrame,
    fact_sku_query_dest_day: pd.DataFrame,
    economics: pd.DataFrame,
    input_tables: dict[str, pd.DataFrame],
) -> pd.DataFrame:
    if fact_sku_day.empty and economics.empty:
        result = pd.DataFrame()
        write_csv(output_dir / "mart_daily_sku_control.csv", result)
        return result
    if not fact_sku_day.empty:
        base = fact_sku_day.copy()
    else:
        base_cols = ["token_owner", "nm_id", "wb_date"] if "token_owner" in economics.columns else ["nm_id", "wb_date"]
        base = economics[base_cols].drop_duplicates().copy()
    if not economics.empty:
        econ_cols = ["token_owner", "nm_id", "wb_date", "revenue", "wb_payout", "net_profit", "cogs", "ad_spend"]
        econ = economics[[col for col in econ_cols if col in economics.columns]].copy()
        base = base.merge(econ, on=join_keys(base, econ, ["nm_id", "wb_date"]), how="outer", suffixes=("", "_econ"))
    if not fact_sku_query_dest_day.empty:
        q = fact_sku_query_dest_day.copy()
        q["position_num"] = to_num(first_existing(q, ["best_position"], 0), 999)
        q["ad_num"] = to_num(first_existing(q, ["is_advert"], 0), 0)
        qd = q.groupby(["nm_id", "wb_date"], dropna=False).agg(
            query_exposure_score=("exposure_score", "sum"),
            avg_position_top_queries=("position_num", "mean"),
            organic_visibility_score=("organic_position", lambda s: (to_num(s, 999) <= FIRST_PAGE_LIMIT).mean()),
            ad_share=("ad_num", "mean"),
        ).reset_index()
        base = base.merge(qd, on=["nm_id", "wb_date"], how="left")
    prices = read_csv(silver_dir / "silver_price_sku_day.csv")
    has_official_price_source = False
    if not prices.empty:
        price_cols = [
            "token_owner", "nm_id", "wb_date", "price_official", "price_serp_avg", "discount_official", "discount_percent_max",
            "discounted_price_official", "club_discounted_price", "club_discount_official",
            "price_official_first", "price_official_latest", "price_official_delta",
            "discount_official_first", "discount_official_latest", "discount_official_delta",
            "club_discount_official_delta", "official_price_change_flag", "auto_promo_active_flag",
            "auto_promo_started_today_flag", "active_auto_promotion_ids", "started_auto_promotion_ids",
            "price_change_source", "price_confidence",
        ]
        prices = prices[[col for col in price_cols if col in prices.columns]].copy()
        has_official_price_source = "price_official" in prices.columns and to_num(prices["price_official"], 0).gt(0).any()
        base = base.merge(prices, on=join_keys(base, prices, ["nm_id", "wb_date"]), how="left")
    ads = read_csv(silver_dir / "silver_ad_nm_day.csv")
    has_ads_source = not ads.empty
    if not ads.empty:
        ads["ad_spend"] = to_num(first_existing(ads, ["nm_sum", "spend"], 0), 0)
        ads["ad_orders"] = to_num(first_existing(ads, ["nm_orders", "orders"], 0), 0)
        ads = add_token_owner(ads)
        ad_day = ads.groupby(["token_owner", "nm_id", "wb_date"], dropna=False).agg(ad_spend_real=("ad_spend", "sum"), ad_orders=("ad_orders", "sum")).reset_index()
        base = base.merge(ad_day, on=join_keys(base, ad_day, ["nm_id", "wb_date"]), how="left")
    promo = read_csv(silver_dir / "silver_promo_sku_day.csv")
    has_promo_source = not promo.empty
    if not promo.empty:
        if "promo_in_action" in promo.columns:
            promo["promo_active_flag"] = (to_num(promo["promo_in_action"], 0) > 0).astype(int)
        else:
            promo["promo_active_flag"] = (
                first_existing(promo, ["panelPromoId", "promotion_id", "promo_id"], "").astype(str).str.strip().ne("")
                | to_num(first_existing(promo, ["promo_serp_rows"], 0), 0).gt(0)
            ).astype(int)
        promo = add_token_owner(promo)
        promo_day = promo.groupby(["token_owner", "nm_id", "wb_date"], dropna=False).agg(promo_active_flag=("promo_active_flag", "max")).reset_index()
        base = base.merge(promo_day, on=join_keys(base, promo_day, ["nm_id", "wb_date"]), how="left")
    actions = input_tables.get("manual_actions", pd.DataFrame()).copy()
    if not actions.empty:
        actions["action_date"] = pd.to_datetime(actions["action_ts"], errors="coerce").dt.date.astype(str)
        latest = actions.sort_values("action_ts").drop_duplicates("nm_id", keep="last")[["nm_id", "action_type", "action_date"]]
        base = base.merge(latest, on="nm_id", how="left").rename(columns={"action_type": "last_action_type"})
        base["last_action_days_ago"] = (pd.to_datetime(base["wb_date"], errors="coerce") - pd.to_datetime(base["action_date"], errors="coerce")).dt.days
    orders_source_available = (
        not read_csv(silver_dir / "silver_friend_orders_asof.csv").empty
        or not read_csv(silver_dir / "silver_friend_sales_asof.csv").empty
        or to_num(first_existing(base, ["orders_qty", "sales_qty"], 0), 0).gt(0).any()
    )
    base["orders_qty"] = to_num(first_existing(base, ["orders_qty"], 0), 0)
    base["sales_qty"] = to_num(first_existing(base, ["sales_qty"], 0), 0)
    base["returns_qty"] = to_num(first_existing(base, ["return_qty", "returns_qty"], 0), 0)
    base["ad_share"] = to_num(first_existing(base, ["ad_share", "ad_share_y", "ad_share_x"], 0), 0)
    base["buyout_rate"] = (base["sales_qty"] / base["orders_qty"].where(base["orders_qty"] > 0, 1)).round(4)
    base["profit_per_order"] = to_num(first_existing(base, ["net_profit"], 0), 0) / base["orders_qty"].where(base["orders_qty"] > 0, 1)
    base["official_price"] = coalesce_num(base, ["price_official"], 0, positive_only=True)
    base["public_price"] = coalesce_num(base, ["price_serp_avg", "avg_price"], 0, positive_only=True)
    base["discount_percent"] = coalesce_num(base, ["discount_official", "discount_percent_max"], 0)
    base["seller_price_rub"] = base["official_price"]
    base["seller_discount_percent"] = coalesce_num(base, ["discount_official"], 0)
    base["seller_discounted_price_rub"] = coalesce_num(base, ["discounted_price_official"], 0, positive_only=True)
    base["wb_club_discount_percent"] = coalesce_num(base, ["club_discount_official"], 0)
    base["wb_club_price_rub"] = coalesce_num(base, ["club_discounted_price"], 0, positive_only=True)
    base["client_price_rub"] = base["public_price"]
    seller_discounted = to_num(first_existing(base, ["seller_discounted_price_rub"], 0), 0)
    client_price = to_num(first_existing(base, ["client_price_rub"], 0), 0)
    valid_spp = seller_discounted.gt(0) & client_price.gt(0)
    base["spp_discount_percent_est"] = math.nan
    base.loc[valid_spp, "spp_discount_percent_est"] = ((1 - client_price[valid_spp] / seller_discounted[valid_spp]) * 100).clip(lower=0)
    base["auto_promo_discount_percent_est"] = 0.0
    inferred_auto = first_existing(base, ["price_change_source"], "").astype(str).eq("inferred_wb_auto_promo")
    base.loc[inferred_auto, "auto_promo_discount_percent_est"] = to_num(first_existing(base, ["discount_official_delta"], 0), 0)
    official_change = to_num(first_existing(base, ["official_price_change_flag"], 0), 0)
    diff_change = base.groupby(join_keys(base, base, ["nm_id"]))["official_price"].transform(lambda s: (s.diff().fillna(0) != 0).astype(int)) if "official_price" in base.columns else 0
    base["price_change_flag"] = ((official_change > 0) | (diff_change > 0)).astype(int)
    base["stock_qty"] = to_num(first_existing(base, ["stock_qty", "stock_qty_sum"], 0), 0)
    base["stockout_flag"] = (base["stock_qty"] <= 0).astype(int)
    base["days_of_stock"] = base["stock_qty"] / base["orders_qty"].where(base["orders_qty"] > 0, 1)
    base["avg_delivery_time"] = to_num(first_existing(base, ["avg_delivery_time", "delivery_time2"], 0), 0)
    base["ad_spend"] = to_num(first_existing(base, ["ad_spend_real", "ad_spend"], 0), 0)
    base["ad_orders"] = to_num(first_existing(base, ["ad_orders"], 0), 0)
    revenue_series = to_num(first_existing(base, ["revenue"], 0), 0)
    base["ad_drr"] = base["ad_spend"] / revenue_series.where(revenue_series > 0, 1)
    base["promo_active_flag"] = to_num(first_existing(base, ["promo_active_flag"], 0), 0).astype(int)
    base["promo_margin_risk_flag"] = ((base["promo_active_flag"] > 0) & (to_num(first_existing(base, ["net_profit"], 0), 0) < 120)).astype(int)
    base = add_calendar_window_metrics(
        base,
        ["token_owner", "nm_id"] if "token_owner" in base.columns else "nm_id",
        "wb_date",
        [
            ("query_exposure_score_7d", "query_exposure_score", 7, "sum"),
            ("query_exposure_score_30d", "query_exposure_score", 30, "sum"),
            ("avg_position_top_queries_7d", "avg_position_top_queries", 7, "mean"),
            ("avg_position_top_queries_30d", "avg_position_top_queries", 30, "mean"),
            ("ad_share_7d", "ad_share", 7, "mean"),
            ("ad_share_30d", "ad_share", 30, "mean"),
            ("public_price_delta_7d", "public_price", 7, "delta"),
            ("public_price_delta_30d", "public_price", 30, "delta"),
            ("official_price_delta_7d", "official_price", 7, "delta"),
            ("official_price_delta_30d", "official_price", 30, "delta"),
            ("stockout_days_7d", "stockout_flag", 7, "sum"),
            ("stockout_days_30d", "stockout_flag", 30, "sum"),
            ("history_days_7d", "query_exposure_score", 7, "count"),
            ("history_days_30d", "query_exposure_score", 30, "count"),
        ],
    )
    base["data_confidence"] = confidence_from_score(
        to_num(first_existing(base, ["orders_qty"], 0), 0).ge(0).astype(int) * 0.25
        + to_num(first_existing(base, ["public_price", "official_price"], 0), 0).gt(0).astype(int) * 0.25
        + to_num(first_existing(base, ["query_exposure_score"], 0), 0).ge(0).astype(int) * 0.25
        + to_num(first_existing(base, ["stock_qty"], 0), 0).ge(0).astype(int) * 0.25
    )
    base["profit_confidence"] = confidence_from_score(
        to_num(first_existing(base, ["net_profit"], 0), 0).ne(0).astype(int) * 0.40
        + to_num(first_existing(base, ["cogs"], 0), 0).gt(0).astype(int) * 0.35
        + revenue_series.gt(0).astype(int) * 0.25
    )
    base["ad_confidence"] = confidence_from_score(
        to_num(first_existing(base, ["ad_spend"], 0), 0).ge(0).astype(int) * 0.45
        + to_num(first_existing(base, ["ad_orders"], 0), 0).ge(0).astype(int) * 0.25
        + revenue_series.ge(0).astype(int) * 0.30
    )
    if not orders_source_available:
        for col in ["orders_qty", "sales_qty", "returns_qty", "buyout_rate", "revenue", "wb_payout", "net_profit", "profit_per_order"]:
            if col in base.columns:
                base[col] = ""
    if not has_official_price_source:
        for col in [
            "official_price", "official_price_delta_7d", "official_price_delta_30d",
            "seller_price_rub", "seller_discount_percent", "seller_discounted_price_rub",
            "wb_club_discount_percent", "wb_club_price_rub", "spp_discount_percent_est",
            "auto_promo_discount_percent_est", "auto_promo_active_flag", "auto_promo_started_today_flag",
            "active_auto_promotion_ids", "started_auto_promotion_ids",
            "price_change_source", "price_confidence",
        ]:
            if col in base.columns:
                base[col] = ""
    else:
        no_seller_price = to_num(first_existing(base, ["seller_price_rub"], 0), 0).le(0)
        for col in [
            "seller_price_rub", "seller_discount_percent", "seller_discounted_price_rub",
            "wb_club_discount_percent", "wb_club_price_rub", "spp_discount_percent_est",
            "auto_promo_discount_percent_est", "auto_promo_active_flag", "auto_promo_started_today_flag",
            "active_auto_promotion_ids", "started_auto_promotion_ids",
            "price_change_source", "price_confidence",
        ]:
            if col in base.columns:
                base[col] = base[col].astype(object)
                base.loc[no_seller_price, col] = ""
    if not has_ads_source:
        for col in ["ad_spend", "ad_orders", "ad_drr", "ad_share_7d", "ad_share_30d"]:
            if col in base.columns:
                base[col] = ""
    if not has_promo_source:
        for col in ["promo_active_flag", "promo_margin_risk_flag"]:
            if col in base.columns:
                base[col] = ""
    keep = [
        "token_owner", "wb_date", "nm_id", "brand", "sku_group", "sku_size", "width_cm", "height_cm", "set_qty", "is_own_sku", "is_friend_sku", "is_focus_competitor", "is_competitor_focus",
        "orders_qty", "sales_qty", "returns_qty", "buyout_rate", "revenue", "wb_payout", "net_profit", "profit_per_order",
        "query_exposure_score", "best_position", "avg_position_top_queries", "ad_share", "organic_visibility_score",
        "query_exposure_score_7d", "query_exposure_score_30d", "avg_position_top_queries_7d", "avg_position_top_queries_30d", "ad_share_7d", "ad_share_30d",
        "official_price", "public_price", "discount_percent", "price_change_flag",
        "seller_price_rub", "seller_discount_percent", "seller_discounted_price_rub", "wb_club_discount_percent", "wb_club_price_rub",
        "client_price_rub", "spp_discount_percent_est", "auto_promo_discount_percent_est", "auto_promo_active_flag",
        "auto_promo_started_today_flag", "active_auto_promotion_ids", "started_auto_promotion_ids",
        "price_change_source", "price_confidence",
        "official_price_delta_7d", "official_price_delta_30d", "public_price_delta_7d", "public_price_delta_30d",
        "stock_qty", "stockout_flag", "days_of_stock", "avg_delivery_time",
        "stockout_days_7d", "stockout_days_30d", "history_days_7d", "history_days_30d",
        "ad_spend", "ad_orders", "ad_drr", "promo_active_flag", "promo_margin_risk_flag",
        "last_action_type", "last_action_days_ago", "data_confidence", "profit_confidence", "ad_confidence",
    ]
    result = base[[col for col in keep if col in base.columns]].copy()
    write_csv(output_dir / "mart_daily_sku_control.csv", result)
    return result


def build_mart_ad_profitability(silver_dir: Path, bronze_dir: Path, output_dir: Path, input_tables: dict[str, pd.DataFrame]) -> pd.DataFrame:
    silver_ads = read_csv(silver_dir / "silver_ad_nm_day.csv")
    if not silver_ads.empty and "advert_id" in silver_ads.columns and silver_ads["advert_id"].astype(str).str.strip().ne("").any():
        data = silver_ads.copy()
        data = add_token_owner(data)
        data["advert_id"] = clean_id(first_existing(data, ["advert_id", "advertId"], ""))
        data["nm_id"] = clean_id(first_existing(data, ["nm_id", "nmId"], ""))
        data["wb_date"] = pd.to_datetime(first_existing(data, ["wb_date", "date"], ""), errors="coerce").dt.date.astype(str)
        metric_map = {
            "views": ["nm_views", "views"],
            "clicks": ["nm_clicks", "clicks"],
            "ctr": ["nm_ctr", "ctr"],
            "cpc": ["nm_cpc", "cpc"],
            "ad_spend": ["nm_sum", "ad_spend", "spend"],
            "ad_orders": ["nm_orders", "ad_orders", "orders"],
            "ad_revenue": ["nm_sum_price", "ad_revenue", "sum_price"],
        }
        for target, candidates in metric_map.items():
            data[target] = to_num(first_existing(data, candidates, 0), 0)
    else:
        frames = [read_csv(path) for path in bronze_dir.rglob("wb_adv_fullstats_nm_*.csv")]
        frames = [frame for frame in frames if not frame.empty]
        if not frames:
            result = pd.DataFrame()
            write_csv(output_dir / "mart_ad_profitability.csv", result)
            return result
        data = pd.concat(frames, ignore_index=True)
        data = add_token_owner(data)
        data["advert_id"] = clean_id(first_existing(data, ["advertId", "advert_id"], ""))
        data["nm_id"] = clean_id(first_existing(data, ["nmId", "nm_id"], ""))
        data["wb_date"] = pd.to_datetime(first_existing(data, ["date", "request_date_to"], ""), errors="coerce").dt.date.astype(str)
        for col in ["nm_views", "nm_clicks", "nm_orders", "nm_sum_price", "nm_sum", "nm_ctr", "nm_cpc"]:
            if col not in data.columns:
                data[col] = 0
            data[col] = to_num(data[col], 0)
        data["views"] = data["nm_views"]
        data["clicks"] = data["nm_clicks"]
        data["ctr"] = data["nm_ctr"]
        data["cpc"] = data["nm_cpc"]
        data["ad_spend"] = data["nm_sum"]
        data["ad_orders"] = data["nm_orders"]
        data["ad_revenue"] = data["nm_sum_price"]
    data = data[(data["advert_id"] != "") & (data["nm_id"] != "")].copy()
    if data.empty:
        result = pd.DataFrame()
        write_csv(output_dir / "mart_ad_profitability.csv", result)
        return result
    result = data.groupby(["token_owner", "wb_date", "advert_id", "nm_id"], dropna=False).agg(
        views=("views", "sum"),
        clicks=("clicks", "sum"),
        ctr=("ctr", "mean"),
        cpc=("cpc", "mean"),
        ad_spend=("ad_spend", "sum"),
        ad_orders=("ad_orders", "sum"),
        ad_revenue=("ad_revenue", "sum"),
    ).reset_index()
    result["cpm"] = result["ad_spend"] / result["views"].where(result["views"] > 0, 1) * 1000
    result["ad_drr"] = result["ad_spend"] / result["ad_revenue"].where(result["ad_revenue"] > 0, 1)
    result["ad_profit_est"] = result["ad_revenue"] - result["ad_spend"]
    booster_frames = [read_csv(path) for path in bronze_dir.rglob("wb_adv_fullstats_booster_*.csv")]
    booster_frames = [frame for frame in booster_frames if not frame.empty]
    booster = pd.concat(booster_frames, ignore_index=True) if booster_frames else pd.DataFrame()
    if not booster.empty:
        booster["advert_id"] = clean_id(first_existing(booster, ["advertId", "advert_id"], ""))
        booster = add_token_owner(booster)
        booster["nm_id"] = clean_id(first_existing(booster, ["nm", "nmId", "nm_id"], ""))
        booster["wb_date"] = pd.to_datetime(first_existing(booster, ["date", "request_date_to"], ""), errors="coerce").dt.date.astype(str)
        booster["avg_position_num"] = to_num(first_existing(booster, ["avg_position"], 0), 0)
        pos = booster.groupby(["token_owner", "wb_date", "advert_id", "nm_id"], dropna=False).agg(avg_ad_position=("avg_position_num", "mean")).reset_index()
        result = result.merge(pos, on=["token_owner", "wb_date", "advert_id", "nm_id"], how="left")
    if "avg_ad_position" not in result.columns:
        result["avg_ad_position"] = 0
    result["recommended_action"] = "keep"
    result.loc[(result["ad_drr"] < 0.12) & (result["ad_orders"] > 0), "recommended_action"] = "scale"
    result.loc[(result["ad_drr"] > 0.35) & (result["ad_orders"] > 0), "recommended_action"] = "reduce_bid"
    result.loc[(result["clicks"] > 20) & (result["ad_orders"] <= 0), "recommended_action"] = "pause"
    result.loc[(result["clicks"] > 20) & (result["ctr"] < 1), "recommended_action"] = "need_minus_phrases"
    result["data_confidence"] = confidence_from_score(
        result["views"].ge(0).astype(int) * 0.25
        + result["clicks"].ge(0).astype(int) * 0.25
        + result["ad_spend"].ge(0).astype(int) * 0.25
        + result["ad_revenue"].ge(0).astype(int) * 0.25
    )
    result["ad_confidence"] = confidence_from_score(
        result["ad_spend"].gt(0).astype(int) * 0.40
        + result["clicks"].gt(0).astype(int) * 0.25
        + result["ad_orders"].ge(0).astype(int) * 0.20
        + result["ad_revenue"].ge(0).astype(int) * 0.15
    )
    result = enrich_with_sku_map(result, input_tables.get("sku_map", pd.DataFrame()))
    keep = [
        "token_owner", "wb_date", "advert_id", "nm_id", "brand", "sku_group", "sku_size", "width_cm", "height_cm", "set_qty",
        "is_own_sku", "is_friend_sku", "is_focus_competitor", "is_competitor_focus",
        "views", "clicks", "ctr", "cpc", "ad_spend", "ad_orders", "ad_revenue", "cpm", "ad_drr", "ad_profit_est",
        "avg_ad_position", "recommended_action", "data_confidence", "ad_confidence",
    ]
    result = result[[col for col in keep if col in result.columns]].copy()
    write_csv(output_dir / "mart_ad_profitability.csv", result)
    return result


def build_mart_promo_margin_guard(silver_dir: Path, output_dir: Path, economics: pd.DataFrame, input_tables: dict[str, pd.DataFrame]) -> pd.DataFrame:
    promo = read_csv(silver_dir / "silver_promo_sku_day.csv")
    if promo.empty:
        result = pd.DataFrame()
        write_csv(output_dir / "mart_promo_margin_guard.csv", result)
        return result
    prices = read_csv(silver_dir / "silver_price_sku_day.csv")
    data = promo.copy()
    data = add_token_owner(data)
    if "promotion_id" not in data.columns:
        data["promotion_id"] = first_existing(data, ["panelPromoId", "promo_id", "promotionID"], "")
    if not prices.empty:
        data = data.merge(prices, on=join_keys(data, prices, ["nm_id", "wb_date"]), how="left")
    if not economics.empty:
        econ_cols = ["token_owner", "nm_id", "wb_date", "cogs", "wb_commission", "wb_logistics", "tax", "ad_spend"]
        econ = economics[[col for col in econ_cols if col in economics.columns]].copy()
        data = data.merge(econ, on=join_keys(data, econ, ["nm_id", "wb_date"]), how="left")
    has_economics_source = not economics.empty and to_num(first_existing(economics, ["cogs"], 0), 0).gt(0).any()
    data["public_price"] = coalesce_num(data, ["price_serp_avg", "price_card_avg"], 0, positive_only=True)
    data["current_price"] = coalesce_num(data, ["price_official", "promo_price", "public_price"], 0, positive_only=True)
    data["seller_price_rub"] = coalesce_num(data, ["price_official"], 0, positive_only=True)
    data["seller_discount_percent"] = coalesce_num(data, ["discount_official"], 0)
    data["seller_discounted_price_rub"] = coalesce_num(data, ["discounted_price_official"], 0, positive_only=True)
    data["wb_club_discount_percent"] = coalesce_num(data, ["club_discount_official"], 0)
    data["wb_club_price_rub"] = coalesce_num(data, ["club_discounted_price"], 0, positive_only=True)
    data["client_price_rub"] = data["public_price"]
    seller_discounted = to_num(first_existing(data, ["seller_discounted_price_rub"], 0), 0)
    client_price = to_num(first_existing(data, ["client_price_rub"], 0), 0)
    valid_spp = seller_discounted.gt(0) & client_price.gt(0)
    data["spp_discount_percent_est"] = math.nan
    data.loc[valid_spp, "spp_discount_percent_est"] = ((1 - client_price[valid_spp] / seller_discounted[valid_spp]) * 100).clip(lower=0)
    data["auto_promo_discount_percent_est"] = 0.0
    inferred_auto = first_existing(data, ["price_change_source"], "").astype(str).eq("inferred_wb_auto_promo")
    data.loc[inferred_auto, "auto_promo_discount_percent_est"] = to_num(first_existing(data, ["discount_official_delta"], 0), 0)
    no_seller_price = to_num(first_existing(data, ["seller_price_rub"], 0), 0).le(0)
    for col in [
        "seller_price_rub", "seller_discount_percent", "seller_discounted_price_rub",
        "wb_club_discount_percent", "wb_club_price_rub", "spp_discount_percent_est",
        "auto_promo_discount_percent_est", "auto_promo_active_flag", "auto_promo_started_today_flag",
        "active_auto_promotion_ids", "started_auto_promotion_ids",
        "price_change_source", "price_confidence",
    ]:
        if col in data.columns:
            data[col] = data[col].astype(object)
            data.loc[no_seller_price, col] = ""
    data["plan_price"] = coalesce_num(data, ["promo_plan_price"], 0, positive_only=True)
    data["plan_discount"] = coalesce_num(data, ["promo_plan_discount"], 0)
    data["cogs"] = to_num(first_existing(data, ["cogs"], 0), 0)
    data["commission_est"] = to_num(first_existing(data, ["wb_commission"], 0), 0)
    data["logistics_est"] = to_num(first_existing(data, ["wb_logistics"], 0), 0)
    data["tax_est"] = to_num(first_existing(data, ["tax"], 0), 0)
    data["ad_cost_est"] = to_num(first_existing(data, ["ad_spend"], 0), 0)
    enough_for_current_profit = data["current_price"].gt(0) & data["cogs"].gt(0)
    enough_for_promo_profit = data["plan_price"].gt(0) & data["cogs"].gt(0)
    data["profit_current"] = data["current_price"] - data["cogs"] - data["commission_est"] - data["logistics_est"] - data["tax_est"] - data["ad_cost_est"]
    data["profit_promo"] = data["plan_price"] - data["cogs"] - data["commission_est"] - data["logistics_est"] - data["tax_est"] - data["ad_cost_est"]
    data.loc[~enough_for_current_profit, "profit_current"] = math.nan
    data.loc[~enough_for_promo_profit, "profit_promo"] = math.nan
    data["profit_delta"] = data["profit_promo"] - data["profit_current"]
    data["margin_risk_flag"] = (data["profit_promo"] < 120).where(enough_for_promo_profit, math.nan)
    data["recommended_action"] = "test"
    data.loc[~enough_for_promo_profit, "recommended_action"] = "insufficient_data"
    data.loc[enough_for_promo_profit & (data["profit_promo"] < 0), "recommended_action"] = "hard_stop"
    data.loc[enough_for_promo_profit & (data["profit_promo"] >= 0) & (data["profit_promo"] < 120), "recommended_action"] = "avoid_or_exit"
    data.loc[enough_for_promo_profit & (data["profit_promo"] >= 120), "recommended_action"] = "can_test"
    data["data_confidence"] = confidence_from_score(
        data["plan_price"].gt(0).astype(int) * 0.30
        + data["current_price"].gt(0).astype(int) * 0.20
        + data["cogs"].gt(0).astype(int) * 0.30
        + data["promotion_id"].astype(str).str.strip().ne("").astype(int) * 0.20
    )
    data["profit_confidence"] = confidence_from_score(
        data["cogs"].gt(0).astype(int) * 0.35
        + data["commission_est"].ge(0).astype(int) * 0.20
        + data["logistics_est"].ge(0).astype(int) * 0.20
        + data["tax_est"].ge(0).astype(int) * 0.10
        + data["plan_price"].gt(0).astype(int) * 0.15
    )
    for col in ["plan_price", "plan_discount", "cogs", "commission_est", "logistics_est", "tax_est", "ad_cost_est"]:
        if col in data.columns:
            data[col] = data[col].astype(object)
    missing_plan = ~data["plan_price"].gt(0)
    data.loc[missing_plan, ["plan_price", "plan_discount"]] = ""
    if not has_economics_source:
        for col in ["cogs", "commission_est", "logistics_est", "tax_est", "ad_cost_est"]:
            if col in data.columns:
                data[col] = ""
    data = enrich_with_sku_map(data, input_tables.get("sku_map", pd.DataFrame()))
    keep = [
        "token_owner", "wb_date", "nm_id", "brand", "sku_group", "sku_size", "width_cm", "height_cm", "set_qty",
        "is_own_sku", "is_friend_sku", "is_focus_competitor", "is_competitor_focus",
        "promotion_id", "current_price", "public_price",
        "seller_price_rub", "seller_discount_percent", "seller_discounted_price_rub", "wb_club_discount_percent", "wb_club_price_rub",
        "client_price_rub", "spp_discount_percent_est", "auto_promo_discount_percent_est", "auto_promo_active_flag",
        "auto_promo_started_today_flag", "active_auto_promotion_ids", "started_auto_promotion_ids",
        "price_change_source", "price_confidence",
        "plan_price", "plan_discount", "cogs", "commission_est", "logistics_est", "tax_est", "ad_cost_est",
        "profit_current", "profit_promo", "profit_delta", "margin_risk_flag", "recommended_action", "data_confidence", "profit_confidence",
    ]
    result = data[[col for col in keep if col in data.columns]].copy()
    write_csv(output_dir / "mart_promo_margin_guard.csv", result)
    return result


def window_sum(frame: pd.DataFrame, date_col: str, value_col: str, start, end):
    mask = (frame[date_col] >= start) & (frame[date_col] <= end)
    return to_num(frame.loc[mask, value_col], 0).sum() if value_col in frame.columns else 0


def window_mean(frame: pd.DataFrame, date_col: str, value_col: str, start, end):
    mask = (frame[date_col] >= start) & (frame[date_col] <= end)
    values = to_num(frame.loc[mask, value_col], math.nan) if value_col in frame.columns else pd.Series(dtype=float)
    return float(values.mean()) if len(values.dropna()) else 0


def build_mart_action_impact(
    output_dir: Path,
    input_tables: dict[str, pd.DataFrame],
    fact_sku_day: pd.DataFrame,
    economics: pd.DataFrame,
    fact_sku_query_dest_day: pd.DataFrame,
    silver_dir: Path,
) -> pd.DataFrame:
    actions = input_tables.get("manual_actions", pd.DataFrame()).copy()
    if actions.empty:
        result = pd.DataFrame()
        write_csv(output_dir / "mart_action_impact.csv", result)
        return result
    actions["action_id"] = [f"manual_{i+1}" for i in range(len(actions))]
    actions["action_dt"] = pd.to_datetime(actions["action_ts"], errors="coerce")
    sku = fact_sku_day.copy()
    sku["date_dt"] = pd.to_datetime(sku.get("wb_date", ""), errors="coerce")
    econ = economics.copy()
    econ["date_dt"] = pd.to_datetime(econ.get("wb_date", ""), errors="coerce")
    pos = fact_sku_query_dest_day.copy()
    pos["date_dt"] = pd.to_datetime(pos.get("wb_date", ""), errors="coerce")
    ads = read_csv(silver_dir / "silver_ad_nm_day.csv")
    if not ads.empty:
        ads["date_dt"] = pd.to_datetime(ads.get("wb_date", ""), errors="coerce")
        ads["ad_spend"] = to_num(first_existing(ads, ["nm_sum", "spend"], 0), 0)
    rows = []
    for _, action in actions.iterrows():
        action_dt = action["action_dt"]
        nm_id = clean_id(pd.Series([action.get("nm_id", "")])).iloc[0]
        before_start = action_dt - pd.Timedelta(days=7)
        before_end = action_dt - pd.Timedelta(days=1)
        after_3 = action_dt + pd.Timedelta(days=3)
        after_7 = action_dt + pd.Timedelta(days=7)
        after_14 = action_dt + pd.Timedelta(days=14)
        sku_nm = sku[sku.get("nm_id", "").astype(str) == nm_id] if not sku.empty else pd.DataFrame()
        econ_nm = econ[econ.get("nm_id", "").astype(str) == nm_id] if not econ.empty else pd.DataFrame()
        pos_nm = pos[pos.get("nm_id", "").astype(str) == nm_id] if not pos.empty else pd.DataFrame()
        ads_nm = ads[ads.get("nm_id", "").astype(str) == nm_id] if not ads.empty else pd.DataFrame()
        orders_before = window_sum(sku_nm, "date_dt", "orders_qty", before_start, before_end)
        orders_after = window_sum(sku_nm, "date_dt", "orders_qty", action_dt, after_7)
        profit_before = window_sum(econ_nm, "date_dt", "net_profit", before_start, before_end)
        profit_after = window_sum(econ_nm, "date_dt", "net_profit", action_dt, after_7)
        pos_before = window_mean(pos_nm, "date_dt", "best_position", before_start, before_end)
        pos_after = window_mean(pos_nm, "date_dt", "best_position", action_dt, after_7)
        ad_before = window_sum(ads_nm, "date_dt", "ad_spend", before_start, before_end)
        ad_after = window_sum(ads_nm, "date_dt", "ad_spend", action_dt, after_7)
        stockout_before = int(window_mean(sku_nm, "date_dt", "stockout_flag", before_start, before_end) > 0)
        stockout_after = int(window_mean(sku_nm, "date_dt", "stockout_flag", action_dt, after_7) > 0)
        orders_delta = ((orders_after - orders_before) / orders_before * 100) if orders_before else 0
        profit_delta = ((profit_after - profit_before) / abs(profit_before) * 100) if profit_before else 0
        position_delta = pos_after - pos_before if pos_before and pos_after else 0
        impact = "unclear"
        if orders_after >= orders_before * 1.15 and profit_after >= profit_before:
            impact = "positive"
        elif orders_after <= orders_before * 0.85 or profit_after < profit_before * 0.8:
            impact = "negative"
        elif orders_before or orders_after:
            impact = "neutral"
        observation_score = (
            (1 if orders_before or orders_after else 0) * 0.30
            + (1 if profit_before or profit_after else 0) * 0.25
            + (1 if pos_before or pos_after else 0) * 0.20
            + (0 if stockout_before or stockout_after else 1) * 0.15
            + (1 if ad_before == ad_after else 0) * 0.10
        )
        if observation_score >= 0.80:
            impact_confidence = "high"
        elif observation_score >= 0.50:
            impact_confidence = "medium"
        else:
            impact_confidence = "low"
        rows.append({
            "action_id": action["action_id"],
            "nm_id": nm_id,
            "sku_group": action.get("sku_group", ""),
            "action_ts": action.get("action_ts", ""),
            "action_type": action.get("action_type", ""),
            "orders_before_7d": orders_before,
            "orders_after_3d": window_sum(sku_nm, "date_dt", "orders_qty", action_dt, after_3),
            "orders_after_7d": orders_after,
            "orders_after_14d": window_sum(sku_nm, "date_dt", "orders_qty", action_dt, after_14),
            "orders_delta_pct": round(orders_delta, 2),
            "net_profit_before_7d": profit_before,
            "net_profit_after_7d": profit_after,
            "net_profit_delta_pct": round(profit_delta, 2),
            "position_before_7d": round(pos_before, 2),
            "position_after_7d": round(pos_after, 2),
            "position_delta": round(position_delta, 2),
            "ad_spend_before_7d": ad_before,
            "ad_spend_after_7d": ad_after,
            "stockout_before": stockout_before,
            "stockout_after": stockout_after,
            "impact_label": impact,
            "data_confidence": impact_confidence,
            "impact_confidence": impact_confidence,
        })
    result = pd.DataFrame(rows)
    result = enrich_with_sku_map(result, input_tables.get("sku_map", pd.DataFrame()))
    write_csv(output_dir / "mart_action_impact.csv", result)
    return result


def main() -> None:
    args = parse_args()
    silver_dir = Path(args.silver_dir)
    bronze_dir = Path(args.bronze_dir)
    input_dir = Path(args.input_dir)
    output_dir = Path(args.output_dir) if args.output_dir else Path("output") / "gold_full" / f"run_{now_stamp()}"
    output_dir.mkdir(parents=True, exist_ok=True)
    run_id = new_run_id("gold_layer")
    snapshot_ts = datetime.now().isoformat(timespec="seconds")

    print("Loading mandatory input layer...")
    input_tables = load_input_layer(input_dir, output_dir, run_id, snapshot_ts)
    inferred_sku_map = read_csv(silver_dir / "silver_sku_map_inferred.csv")
    input_tables["sku_map_manual"] = input_tables.get("sku_map", pd.DataFrame()).copy()
    input_tables["sku_map_inferred"] = inferred_sku_map
    input_tables["sku_map"] = combine_sku_maps(input_tables["sku_map_manual"], inferred_sku_map)
    write_csv(output_dir / "input" / "sku_map_combined.csv", input_tables["sku_map"])
    unit_costs = input_tables["unit_costs"]
    write_csv(output_dir / "fact_manual_actions.csv", input_tables["manual_actions"])

    print("Building fact_query_day...")
    fact_query_day = build_fact_query_day(silver_dir, bronze_dir, output_dir, input_tables)
    print("Building fact_sku_query_dest_day...")
    fact_sku_query_dest_day = build_fact_sku_query_dest_day(silver_dir, output_dir, fact_query_day, input_tables)
    print("Building mart_intraday_serp_change...")
    intraday_serp_change = build_mart_intraday_serp_change(output_dir, fact_sku_query_dest_day)
    print("Building fact_friend_sales_day...")
    fact_friend_sales_day = build_fact_friend_sales_day(silver_dir, bronze_dir, output_dir)
    print("Building review proxy calibration...")
    review_proxy_calibration, review_sales_proxy_day = build_review_proxy_calibration(silver_dir, bronze_dir, output_dir, fact_friend_sales_day)
    print("Building fact_sku_day...")
    fact_sku_day = build_fact_sku_day(silver_dir, output_dir, fact_sku_query_dest_day, fact_friend_sales_day, input_tables, review_sales_proxy_day)
    print("Building fact_sku_economics_day...")
    economics = build_fact_sku_economics_day(silver_dir, output_dir, fact_friend_sales_day, unit_costs, input_tables)
    print("Building mart_profit_score...")
    profit_score = build_mart_profit_score(silver_dir, bronze_dir, output_dir, fact_sku_day, economics, unit_costs, input_tables)
    print("Building features_sku_day...")
    features = build_features_sku_day(output_dir, fact_sku_day, fact_sku_query_dest_day, fact_query_day, economics)
    print("Building mart_niche_query_score...")
    niche_score = build_mart_niche_query_score(silver_dir, bronze_dir, output_dir, fact_query_day, fact_sku_query_dest_day, unit_costs, input_tables)
    print("Building mart_query_recommendations...")
    query_recommendations, query_variant_recommendations = build_mart_query_recommendations(bronze_dir, output_dir, niche_score)
    print("Building mart_query_coverage...")
    query_coverage = build_mart_query_coverage(bronze_dir, output_dir, input_tables)
    print("Building mart_matrix_candidates...")
    matrix_candidates = build_mart_matrix_candidates(silver_dir, output_dir, fact_sku_query_dest_day, niche_score)
    print("Building mart_warehouse_score...")
    warehouse_score = build_mart_warehouse_score(output_dir, fact_sku_query_dest_day, niche_score)
    print("Building mart_sku_opportunity_score...")
    sku_opportunity_score = build_mart_sku_opportunity_score(silver_dir, output_dir, fact_sku_day, fact_sku_query_dest_day, profit_score)
    print("Building mart_query_sku_visibility...")
    query_sku_visibility = build_mart_query_sku_visibility(output_dir, fact_sku_query_dest_day, input_tables)
    print("Building mart_query_opportunity...")
    query_opportunity = build_mart_query_opportunity(output_dir, fact_query_day, fact_sku_query_dest_day, bronze_dir)
    print("Building mart_daily_sku_control...")
    daily_sku_control = build_mart_daily_sku_control(silver_dir, output_dir, fact_sku_day, fact_sku_query_dest_day, economics, input_tables)
    print("Building mart_ad_profitability...")
    ad_profitability = build_mart_ad_profitability(silver_dir, bronze_dir, output_dir, input_tables)
    print("Building mart_promo_margin_guard...")
    promo_margin_guard = build_mart_promo_margin_guard(silver_dir, output_dir, economics, input_tables)
    print("Building mart_action_impact...")
    action_impact = build_mart_action_impact(output_dir, input_tables, fact_sku_day, economics, fact_sku_query_dest_day, silver_dir)
    print("Building data_quality_report...")
    data_quality_report = build_data_quality_report(bronze_dir, silver_dir, input_dir, output_dir, snapshot_ts)

    manifest = {
        "run_id": run_id,
        "snapshot_ts": snapshot_ts,
        "silver_dir": str(silver_dir.resolve()),
        "bronze_dir": str(bronze_dir.resolve()),
        "input_dir": str(input_dir.resolve()),
        "output_dir": str(output_dir.resolve()),
        "input_rows": {
            "query_frequency.csv": len(input_tables["query_frequency"]),
            "unit_cost_assumptions.csv": len(input_tables["unit_costs"]),
            "unit_costs_manual.csv": len(input_tables["unit_costs_manual"]),
            "sku_map.csv": len(input_tables["sku_map"]),
            "manual_actions.csv": len(input_tables["manual_actions"]),
        },
        "tables": {
            "fact_manual_actions.csv": len(input_tables["manual_actions"]),
            "fact_query_day.csv": len(fact_query_day),
            "fact_sku_query_dest_day.csv": len(fact_sku_query_dest_day),
            "mart_intraday_serp_change.csv": len(intraday_serp_change),
            "fact_sku_day.csv": len(fact_sku_day),
            "mart_review_proxy_calibration.csv": len(review_proxy_calibration),
            "fact_review_sales_proxy_day.csv": len(review_sales_proxy_day),
            "fact_friend_sales_day.csv": len(fact_friend_sales_day),
            "fact_sku_economics_day.csv": len(economics),
            "features_sku_day.csv": len(features),
            "mart_niche_query_score.csv": len(niche_score),
            "mart_query_recommendations.csv": len(query_recommendations),
            "mart_query_variant_recommendations.csv": len(query_variant_recommendations),
            "mart_query_coverage.csv": len(query_coverage),
            "mart_matrix_candidates.csv": len(matrix_candidates),
            "mart_sku_opportunity_score.csv": len(sku_opportunity_score),
            "mart_warehouse_score.csv": len(warehouse_score),
            "mart_profit_score.csv": len(profit_score),
            "mart_query_sku_visibility.csv": len(query_sku_visibility),
            "mart_query_opportunity.csv": len(query_opportunity),
            "mart_daily_sku_control.csv": len(daily_sku_control),
            "mart_ad_profitability.csv": len(ad_profitability),
            "mart_promo_margin_guard.csv": len(promo_margin_guard),
            "mart_action_impact.csv": len(action_impact),
            "data_quality_report.csv": len(data_quality_report),
        },
        "notes": [
            "ad_spend uses advert cabinet data when available and falls back to unit cost assumptions elsewhere.",
            "COGS is estimated from current unit cost assumptions and parsed width.",
            "Exposure weights are initial rule-based values and should be calibrated on friend sales.",
            "Action impact is observational MVP window comparison, not strict causal inference.",
        ],
    }
    write_json(output_dir / "run_manifest.json", manifest)
    print("=" * 80)
    print(f"Done: {output_dir.resolve()}")
    for table, rows in manifest["tables"].items():
        print(f"{rows:>10}  {table}")


if __name__ == "__main__":
    main()
