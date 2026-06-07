from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import re
import uuid
from collections import defaultdict
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
from pandas.errors import EmptyDataError

import build_silver_sku_identity as sku_identity


MSK = ZoneInfo("Europe/Moscow")


MATERIAL_TOKENS = [
    "лен",
    "лён",
    "вуаль",
    "блэкаут",
    "blackout",
    "полиэстер",
    "органза",
    "сетка",
    "жаккард",
    "хлопок",
]
ROOM_TOKENS = ["спальня", "гостиная", "зал", "кухня", "детская", "балкон"]
COLOR_TOKENS = ["белый", "молочный", "бежевый", "серый", "кремовый", "айвори", "черный", "голубой", "розовый"]
FASTENING_TOKENS = ["лента", "люверсы", "крючки", "кулиска", "шторная лента", "тесьма"]
COMMERCIAL_TOKENS = ["купить", "комплект", "готов", "готовая", "цена", "на ленте", "короткая", "длинная"]


def now_stamp() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S")


def new_run_id(prefix: str) -> str:
    return f"{prefix}_{now_stamp()}_{uuid.uuid4().hex[:8]}"


def stable_hash(value) -> str:
    blob = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build Silver normalized CSV layer from Bronze WB CSV files.")
    parser.add_argument("--bronze-dir", default="output/bronze_full_20260602", help="Bronze root directory.")
    parser.add_argument("--output-dir", default="", help="Output directory. Default: output/silver_full_<stamp>.")
    parser.add_argument(
        "--local-timezone",
        default="Asia/Yekaterinburg",
        help="Timezone for naive local script timestamps. WB business timestamps are normalized to Moscow time.",
    )
    return parser.parse_args()


def sniff_delimiter(path: Path) -> str:
    sample = path.read_text(encoding="utf-8-sig", errors="replace")[:8192]
    first_line = sample.splitlines()[0] if sample.splitlines() else ""
    return ";" if first_line.count(";") > first_line.count(",") else ","


def read_csv(path: Path, **kwargs) -> pd.DataFrame:
    if not path.exists() or path.stat().st_size == 0:
        return pd.DataFrame()
    try:
        return pd.read_csv(path, sep=sniff_delimiter(path), dtype=str, encoding="utf-8-sig", keep_default_na=False, **kwargs)
    except EmptyDataError:
        return pd.DataFrame()


def write_csv(path: Path, frame: pd.DataFrame) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    frame.to_csv(path, index=False, encoding="utf-8-sig", sep=";")


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


def clean_text(value) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    return "" if text.lower() in {"none", "null", "nan", "nat"} else text


def clean_id(value) -> str:
    text = clean_text(value)
    if re.fullmatch(r"\d+\.0", text):
        return text[:-2]
    return text


def to_number(value):
    text = clean_text(value).replace(",", ".")
    if not text:
        return math.nan
    try:
        return float(text)
    except ValueError:
        return math.nan


def normalize_query(query: str) -> str:
    text = clean_text(query).lower().replace("ё", "е")
    text = text.replace("х", "x").replace("×", "x")
    text = re.sub(r"[^0-9a-zа-я*хx×\s-]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def extract_size(text: str) -> tuple[str, str]:
    normalized = normalize_query(text)
    match = re.search(r"(?<!\d)(\d{2,4})\s*(?:x|х|\*|×|\s+)\s*(\d{2,4})(?!\d)", normalized)
    if not match:
        return "", ""
    return match.group(1), match.group(2)


def first_token(text: str, tokens: list[str]) -> str:
    normalized = normalize_query(text)
    for token in tokens:
        if normalize_query(token) in normalized:
            return token
    return ""


def all_tokens(text: str, tokens: list[str]) -> str:
    normalized = normalize_query(text)
    found = [token for token in tokens if normalize_query(token) in normalized]
    return "|".join(dict.fromkeys(found))


def parse_dt(value: str, default_tz: ZoneInfo) -> datetime | None:
    text = clean_text(value)
    if not text or text.startswith("0001-01-01"):
        return None
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        return datetime.combine(date.fromisoformat(text), time.min, tzinfo=MSK)
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        parsed_ts = pd.to_datetime(text, errors="coerce")
        if pd.isna(parsed_ts):
            return None
        parsed = parsed_ts.to_pydatetime()
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=default_tz)
    return parsed


def time_parts(value: str, default_tz: ZoneInfo) -> dict:
    parsed = parse_dt(value, default_tz)
    if parsed is None:
        return {}
    utc = parsed.astimezone(ZoneInfo("UTC"))
    msk = parsed.astimezone(MSK)
    hour = msk.hour
    if 6 <= hour < 12:
        bucket = "morning"
    elif 12 <= hour < 18:
        bucket = "day"
    elif 18 <= hour < 24:
        bucket = "evening"
    else:
        bucket = "night"
    iso = msk.isocalendar()
    return {
        "snapshot_ts_utc": utc.isoformat(),
        "snapshot_ts_msk": msk.isoformat(),
        "wb_date": msk.date().isoformat(),
        "hour_bucket": bucket,
        "hour_msk": hour,
        "week": f"{iso.year}-W{iso.week:02d}",
        "month": f"{msk.year}-{msk.month:02d}",
        "quarter": f"{msk.year}-Q{((msk.month - 1) // 3) + 1}",
        "year": msk.year,
    }


def find_files(bronze_dir: Path, name: str) -> list[Path]:
    return sorted(path for path in bronze_dir.rglob(name) if path.is_file())


def read_all(bronze_dir: Path, name: str) -> pd.DataFrame:
    frames = [read_csv(path) for path in find_files(bronze_dir, name)]
    frames = [frame for frame in frames if not frame.empty]
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def first_existing(bronze_dir: Path, names: list[str]) -> pd.DataFrame:
    for name in names:
        frame = read_all(bronze_dir, name)
        if not frame.empty:
            return frame
    return pd.DataFrame()


def add_silver_metadata(frame: pd.DataFrame, run_id: str, snapshot_ts: str, source_name: str) -> pd.DataFrame:
    frame = frame.copy()
    frame.insert(0, "source_name", source_name)
    frame.insert(0, "snapshot_ts", snapshot_ts)
    frame.insert(0, "run_id", run_id)
    hashes = []
    for row in frame.drop(columns=["raw_hash"], errors="ignore").to_dict(orient="records"):
        hashes.append(stable_hash(row))
    frame["raw_hash"] = hashes
    return frame


def frame_column(frame: pd.DataFrame, column: str, default: str = "") -> pd.Series:
    if column in frame.columns:
        return frame[column].fillna("").astype(str)
    return pd.Series([default] * len(frame), index=frame.index, dtype=str)


def parse_wb_date_series(series: pd.Series, default_tz: ZoneInfo) -> pd.Series:
    return series.map(lambda value: (time_parts(value, default_tz) or {}).get("wb_date", ""))


def parse_msk_naive_series(series: pd.Series, default_tz: ZoneInfo) -> pd.Series:
    def convert(value):
        parsed = parse_dt(value, default_tz)
        if parsed is None:
            return pd.NaT
        return parsed.astimezone(MSK).replace(tzinfo=None)

    return series.map(convert)


def enrich_sku_map(frame: pd.DataFrame, sku_map: pd.DataFrame) -> pd.DataFrame:
    if frame.empty or sku_map.empty or "nm_id" not in frame.columns:
        return frame
    out = frame.copy()
    out["nm_id"] = out["nm_id"].map(clean_id)
    sku = sku_map.copy()
    sku = sku.drop(columns=["run_id", "snapshot_ts", "source_name", "raw_hash"], errors="ignore")
    sku["nm_id"] = sku["nm_id"].map(clean_id)
    sku = sku[sku["nm_id"] != ""].drop_duplicates("nm_id")
    rename = {col: f"manual_{col}" for col in sku.columns if col != "nm_id" and col in out.columns}
    return out.merge(sku.rename(columns=rename), on="nm_id", how="left")


def latest_query_frequency_for_join(query_frequency: pd.DataFrame) -> pd.DataFrame:
    if query_frequency.empty:
        return pd.DataFrame(columns=["norm_query", "period_grain", "avg_queries_per_day", "query_trend", "query_seasonality"])
    data = query_frequency.copy()
    if "norm_query" not in data.columns:
        query_col = "query" if "query" in data.columns else "search_query"
        data["norm_query"] = data.get(query_col, "").map(normalize_query)
    if "period_to" not in data.columns:
        data["period_to"] = ""
    avg_series = data["avg_queries_per_day"] if "avg_queries_per_day" in data.columns else pd.Series([0] * len(data), index=data.index)
    trend_series = data["query_count_delta_percent"] if "query_count_delta_percent" in data.columns else pd.Series([0] * len(data), index=data.index)
    data["avg_queries_per_day_num"] = pd.to_numeric(avg_series, errors="coerce").fillna(0)
    data["query_count_delta_percent_num"] = pd.to_numeric(trend_series, errors="coerce").fillna(0)
    grain_rank = {"yesterday": 5, "day": 5, "week": 4, "month": 3, "quarter": 2, "custom": 1}
    period_grain = data["period_grain"] if "period_grain" in data.columns else pd.Series([""] * len(data), index=data.index)
    data["_grain_rank"] = period_grain.map(lambda value: grain_rank.get(clean_text(value), 0))
    latest = (
        data.sort_values(["norm_query", "period_to", "_grain_rank", "avg_queries_per_day_num"], ascending=[True, True, True, True])
        .groupby("norm_query", as_index=False)
        .tail(1)
        .copy()
    )
    quarter = data[period_grain.astype(str).eq("quarter")].copy()
    if not quarter.empty:
        quarter = quarter.sort_values(["norm_query", "period_to"]).groupby("norm_query", as_index=False).tail(1)
        quarter = quarter[["norm_query", "avg_queries_per_day_num"]].rename(columns={"avg_queries_per_day_num": "quarter_avg_queries_per_day"})
        latest = latest.merge(quarter, on="norm_query", how="left")
    else:
        latest["quarter_avg_queries_per_day"] = 0
    latest["query_trend"] = latest["query_count_delta_percent_num"]
    latest["query_seasonality"] = (
        latest["avg_queries_per_day_num"] / latest["quarter_avg_queries_per_day"].where(latest["quarter_avg_queries_per_day"] > 0, 1)
    ).round(4)
    return latest[["norm_query", "period_grain", "avg_queries_per_day", "query_trend", "query_seasonality"]].rename(
        columns={
            "period_grain": "query_frequency_period_grain",
            "avg_queries_per_day": "avg_queries_per_day",
        }
    )


def build_dim_time(bronze_dir: Path, output_dir: Path, run_id: str, snapshot_ts: str, default_tz: ZoneInfo) -> pd.DataFrame:
    values: set[str] = set()
    fields = {"snapshot_ts", "fetched_at", "date", "lastChangeDate", "orderDt", "saleDt", "rrDate", "dateFrom", "dateTo"}
    for path in bronze_dir.rglob("*.csv"):
        delimiter = sniff_delimiter(path)
        with path.open("r", newline="", encoding="utf-8-sig") as file:
            reader = csv.DictReader(file, delimiter=delimiter)
            present = [field for field in fields if field in (reader.fieldnames or [])]
            if not present:
                continue
            for row in reader:
                for field in present:
                    value = clean_text(row.get(field))
                    if value:
                        values.add(value)

    rows = []
    for value in sorted(values):
        parts = time_parts(value, default_tz)
        if not parts:
            continue
        row = {"source_ts": value, **parts}
        row["time_key"] = row["snapshot_ts_utc"]
        rows.append(row)
    frame = pd.DataFrame(rows).drop_duplicates("time_key") if rows else pd.DataFrame()
    if not frame.empty:
        frame = add_silver_metadata(frame, run_id, snapshot_ts, "silver.dim_time")
    write_csv(output_dir / "dim_time.csv", frame)
    return frame


def build_dim_query(bronze_dir: Path, output_dir: Path, run_id: str, snapshot_ts: str) -> pd.DataFrame:
    queries: set[str] = set()
    query_files = [*find_files(bronze_dir, "wb_search_queries.csv"), *find_files(bronze_dir, "search_queries.csv")]
    for path in [*find_files(bronze_dir, "serp_products.csv"), *query_files]:
        frame = read_csv(path)
        for column in ("query", "search_query"):
            if column in frame.columns:
                queries.update(clean_text(value) for value in frame[column].tolist() if clean_text(value))

    rows = []
    for query in sorted(queries, key=normalize_query):
        norm = normalize_query(query)
        width, height = extract_size(norm)
        material = first_token(norm, MATERIAL_TOKENS)
        room = first_token(norm, ROOM_TOKENS)
        has_size = bool(width and height)
        if has_size:
            intent = "size"
            cluster = f"тюль {width}x{height}"
        elif material:
            intent = "material"
            cluster = f"тюль {material}"
        elif room:
            intent = "room"
            cluster = f"тюль {room}"
        else:
            intent = "general"
            cluster = "тюль общий"
        score = 0.25
        score += 0.35 if has_size else 0
        score += 0.2 if material else 0
        score += 0.15 if room else 0
        score += 0.15 if first_token(norm, COMMERCIAL_TOKENS) else 0
        score = min(score, 1.0)
        rows.append(
            {
                "query": query,
                "norm_query": norm,
                "query_cluster": cluster,
                "intent": intent,
                "has_size": int(has_size),
                "width_from_query": width,
                "height_from_query": height,
                "material_token": material,
                "room_token": room,
                "commercial_score": round(score, 3),
            }
        )
    frame = pd.DataFrame(rows)
    if not frame.empty:
        frame = add_silver_metadata(frame, run_id, snapshot_ts, "silver.dim_query")
    write_csv(output_dir / "dim_query.csv", frame)
    return frame


def build_silver_query_frequency(bronze_dir: Path, output_dir: Path, run_id: str, snapshot_ts: str) -> pd.DataFrame:
    data = first_existing(bronze_dir, ["search_queries.csv", "wb_search_queries.csv"])
    if data.empty:
        result = pd.DataFrame()
        write_csv(output_dir / "silver_query_frequency.csv", result)
        return result
    if "query" not in data.columns and "search_query" in data.columns:
        data["query"] = data["search_query"]
    data["query"] = frame_column(data, "query").map(clean_text)
    data["norm_query"] = data["query"].map(normalize_query)
    for col in ["query_count", "avg_queries_per_day", "query_count_delta_percent", "avg_queries_per_day_delta_percent"]:
        if col in data.columns:
            data[col] = pd.to_numeric(data[col], errors="coerce").fillna(0)
    trend_series = data["query_count_delta_percent"] if "query_count_delta_percent" in data.columns else pd.Series([0] * len(data), index=data.index)
    data["query_trend"] = pd.to_numeric(trend_series, errors="coerce").fillna(0)
    lookup = latest_query_frequency_for_join(data)
    data = data.merge(lookup[["norm_query", "query_seasonality"]].drop_duplicates("norm_query"), on="norm_query", how="left")
    keep = [
        "query",
        "norm_query",
        "period_from",
        "period_to",
        "period_grain",
        "period_days",
        "query_count",
        "avg_queries_per_day",
        "query_count_delta_percent",
        "avg_queries_per_day_delta_percent",
        "query_trend",
        "query_seasonality",
        "top_order_subject",
    ]
    result = data[[col for col in keep if col in data.columns]].drop_duplicates()
    result = add_silver_metadata(result, run_id, snapshot_ts, "silver.query_frequency")
    write_csv(output_dir / "silver_query_frequency.csv", result)
    return result


def build_silver_unit_costs(bronze_dir: Path, output_dir: Path, run_id: str, snapshot_ts: str) -> pd.DataFrame:
    data = first_existing(bronze_dir, ["unit_costs.csv", "unit_cost_assumptions.csv"])
    if data.empty:
        result = pd.DataFrame()
        write_csv(output_dir / "silver_unit_costs.csv", result)
        return result
    for col in ["amount_rub", "percent"]:
        if col in data.columns:
            data[col] = pd.to_numeric(data[col], errors="coerce").fillna(0)
    keep = ["product_group", "cost_category", "amount_rub", "percent", "cost_timing", "cost_scope", "calculation_rule"]
    result = data[[col for col in keep if col in data.columns]].drop_duplicates()
    result = add_silver_metadata(result, run_id, snapshot_ts, "silver.unit_costs")
    write_csv(output_dir / "silver_unit_costs.csv", result)
    return result


def build_silver_sku_map(bronze_dir: Path, output_dir: Path, run_id: str, snapshot_ts: str) -> pd.DataFrame:
    data = read_all(bronze_dir, "sku_map.csv")
    if data.empty:
        result = pd.DataFrame()
        write_csv(output_dir / "silver_sku_map.csv", result)
        return result
    data["nm_id"] = frame_column(data, "nm_id").map(clean_id)
    data = data[data["nm_id"] != ""].copy()
    for col in ["width_cm", "height_cm", "set_qty", "launch_priority"]:
        if col in data.columns:
            data[col] = data[col].map(clean_text)
    for col in ["is_own_sku", "is_friend_sku", "is_focus_competitor"]:
        if col in data.columns:
            data[col] = data[col].astype(str).str.lower().isin(["1", "true", "yes", "y", "да"]).astype(int)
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
    ]
    result = data[[col for col in keep if col in data.columns]].drop_duplicates("nm_id")
    result = add_silver_metadata(result, run_id, snapshot_ts, "silver.sku_map")
    write_csv(output_dir / "silver_sku_map.csv", result)
    return result


def build_silver_manual_actions(bronze_dir: Path, output_dir: Path, run_id: str, snapshot_ts: str, default_tz: ZoneInfo) -> pd.DataFrame:
    data = read_all(bronze_dir, "manual_actions.csv")
    if data.empty:
        result = pd.DataFrame()
        write_csv(output_dir / "silver_manual_actions.csv", result)
        return result
    data["nm_id"] = frame_column(data, "nm_id").map(clean_id)
    data["action_type"] = frame_column(data, "action_type").map(clean_text)
    data["sku_group"] = frame_column(data, "sku_group").map(clean_text)
    data["action_ts_raw"] = frame_column(data, "action_ts").map(clean_text)
    parts = data["action_ts_raw"].map(lambda value: time_parts(value, default_tz))
    data["action_ts_msk"] = parts.map(lambda item: item.get("snapshot_ts_msk", "") if item else "")
    data["action_date"] = parts.map(lambda item: item.get("wb_date", "") if item else "")
    action_dt = pd.to_datetime(data["action_ts_msk"], errors="coerce")
    data["before_7d_from"] = (action_dt - pd.to_timedelta(7, unit="D")).dt.date.astype(str).replace("NaT", "")
    data["before_7d_to"] = (action_dt - pd.to_timedelta(1, unit="D")).dt.date.astype(str).replace("NaT", "")
    for days in [3, 7, 14]:
        data[f"after_{days}d_from"] = action_dt.dt.date.astype(str).replace("NaT", "")
        data[f"after_{days}d_to"] = (action_dt + pd.to_timedelta(days, unit="D")).dt.date.astype(str).replace("NaT", "")
    if "cost_rub" in data.columns:
        data["cost_rub"] = pd.to_numeric(data["cost_rub"], errors="coerce").fillna(0)
    keep = [
        "action_ts_msk",
        "action_date",
        "nm_id",
        "sku_group",
        "action_type",
        "old_value",
        "new_value",
        "cost_rub",
        "comment",
        "before_7d_from",
        "before_7d_to",
        "after_3d_from",
        "after_3d_to",
        "after_7d_from",
        "after_7d_to",
        "after_14d_from",
        "after_14d_to",
    ]
    result = data[[col for col in keep if col in data.columns]].copy()
    result = add_silver_metadata(result, run_id, snapshot_ts, "silver.manual_actions")
    write_csv(output_dir / "silver_manual_actions.csv", result)
    return result


def build_silver_content_cards(bronze_dir: Path, output_dir: Path, run_id: str, snapshot_ts: str) -> pd.DataFrame:
    data = read_all(bronze_dir, "wb_content_cards_*.csv")
    if data.empty:
        result = pd.DataFrame()
        write_csv(output_dir / "silver_content_cards.csv", result)
        return result
    rename = {
        "nmID": "nm_id",
        "imtID": "imt_id",
        "nmUUID": "nm_uuid",
        "subjectID": "subject_id",
        "subjectName": "subject_name",
        "vendorCode": "vendor_code",
    }
    data = data.rename(columns=rename)
    data["nm_id"] = frame_column(data, "nm_id").map(clean_id)
    data["token_owner"] = frame_column(data, "token_owner")
    data = data[data["nm_id"] != ""].copy()
    for col in ["imt_id", "subject_id", "dimension_length", "dimension_width", "dimension_height", "photos_count", "sizes_count", "characteristics_count", "tags_count"]:
        if col in data.columns:
            data[col] = pd.to_numeric(data[col], errors="coerce").fillna(0)
    if "updatedAt" in data.columns:
        data["_updated_sort"] = pd.to_datetime(data["updatedAt"], errors="coerce")
    else:
        data["_updated_sort"] = pd.NaT
    keep = [
        "token_owner",
        "nm_id",
        "imt_id",
        "nm_uuid",
        "subject_id",
        "subject_name",
        "vendor_code",
        "brand",
        "title",
        "description",
        "needKiz",
        "kizMarked",
        "video",
        "createdAt",
        "updatedAt",
        "wholesale_enabled",
        "wholesale_quantum",
        "dimension_length",
        "dimension_width",
        "dimension_height",
        "dimension_weightBrutto",
        "dimension_isValid",
        "photos_count",
        "sizes_count",
        "characteristics_count",
        "tags_count",
    ]
    result = data.sort_values(["token_owner", "nm_id", "_updated_sort"]).groupby(["token_owner", "nm_id"], as_index=False).tail(1)
    result = result[[col for col in keep if col in result.columns]].drop_duplicates(["token_owner", "nm_id"])
    result = add_silver_metadata(result, run_id, snapshot_ts, "silver.content_cards")
    write_csv(output_dir / "silver_content_cards.csv", result)
    return result


def build_silver_content_card_sizes(bronze_dir: Path, output_dir: Path, run_id: str, snapshot_ts: str) -> pd.DataFrame:
    data = read_all(bronze_dir, "wb_content_card_sizes_*.csv")
    if data.empty:
        result = pd.DataFrame()
        write_csv(output_dir / "silver_content_card_sizes.csv", result)
        return result
    data = data.rename(columns={"nmID": "nm_id"})
    data["nm_id"] = frame_column(data, "nm_id").map(clean_id)
    data = data[data["nm_id"] != ""].copy()
    for col in ["size_index", "chrtID", "skus_count"]:
        if col in data.columns:
            data[col] = pd.to_numeric(data[col], errors="coerce").fillna(0)
    keep = ["nm_id", "size_index", "chrtID", "techSize", "wbSize", "skus_count", "fetched_at"]
    result = data[[col for col in keep if col in data.columns]].drop_duplicates()
    result = add_silver_metadata(result, run_id, snapshot_ts, "silver.content_card_sizes")
    write_csv(output_dir / "silver_content_card_sizes.csv", result)
    return result


def build_silver_content_card_skus(bronze_dir: Path, output_dir: Path, run_id: str, snapshot_ts: str) -> pd.DataFrame:
    data = read_all(bronze_dir, "wb_content_card_skus_*.csv")
    if data.empty:
        result = pd.DataFrame()
        write_csv(output_dir / "silver_content_card_skus.csv", result)
        return result
    data = data.rename(columns={"nmID": "nm_id"})
    data["nm_id"] = frame_column(data, "nm_id").map(clean_id)
    data = data[data["nm_id"] != ""].copy()
    for col in ["size_index", "chrtID", "sku_index"]:
        if col in data.columns:
            data[col] = pd.to_numeric(data[col], errors="coerce").fillna(0)
    keep = ["nm_id", "size_index", "chrtID", "sku_index", "sku", "fetched_at"]
    result = data[[col for col in keep if col in data.columns]].drop_duplicates()
    result = add_silver_metadata(result, run_id, snapshot_ts, "silver.content_card_skus")
    write_csv(output_dir / "silver_content_card_skus.csv", result)
    return result


def build_silver_content_card_tags(bronze_dir: Path, output_dir: Path, run_id: str, snapshot_ts: str) -> pd.DataFrame:
    data = read_all(bronze_dir, "wb_content_card_tags_*.csv")
    if data.empty:
        result = pd.DataFrame()
        write_csv(output_dir / "silver_content_card_tags.csv", result)
        return result
    data = data.rename(columns={"nmID": "nm_id"})
    data["nm_id"] = frame_column(data, "nm_id").map(clean_id)
    data = data[data["nm_id"] != ""].copy()
    if "tag_id" in data.columns:
        data["tag_id"] = pd.to_numeric(data["tag_id"], errors="coerce").fillna(0)
    keep = ["nm_id", "tag_index", "tag_id", "tag_name", "tag_color", "fetched_at"]
    result = data[[col for col in keep if col in data.columns]].drop_duplicates()
    result = add_silver_metadata(result, run_id, snapshot_ts, "silver.content_card_tags")
    write_csv(output_dir / "silver_content_card_tags.csv", result)
    return result


def build_silver_content_card_characteristics(bronze_dir: Path, output_dir: Path, run_id: str, snapshot_ts: str) -> pd.DataFrame:
    data = read_all(bronze_dir, "wb_content_card_characteristics_*.csv")
    if data.empty:
        result = pd.DataFrame()
        write_csv(output_dir / "silver_content_card_characteristics.csv", result)
        return result
    data = data.rename(columns={"nmID": "nm_id"})
    data["nm_id"] = frame_column(data, "nm_id").map(clean_id)
    data = data[data["nm_id"] != ""].copy()
    for col in ["characteristic_index", "characteristic_id"]:
        if col in data.columns:
            data[col] = pd.to_numeric(data[col], errors="coerce").fillna(0)
    keep = ["nm_id", "characteristic_index", "characteristic_id", "characteristic_name", "characteristic_value", "fetched_at"]
    result = data[[col for col in keep if col in data.columns]].drop_duplicates()
    result = add_silver_metadata(result, run_id, snapshot_ts, "silver.content_card_characteristics")
    write_csv(output_dir / "silver_content_card_characteristics.csv", result)
    return result


def folder_quality(path: Path) -> str:
    root = path.parent
    while root.name not in {"public_intraday_top30_regions", "public_weekly_cardjson_top30_regions", "friend_public_cardjson"} and root.parent != root:
        root = root.parent
    errors = root / "collection_errors.csv"
    if not errors.exists() or errors.stat().st_size == 0:
        return "ok"
    try:
        frame = read_csv(errors)
    except Exception:
        return "degraded"
    return "ok" if frame.empty else "degraded"


def build_silver_serp(
    bronze_dir: Path,
    output_dir: Path,
    run_id: str,
    snapshot_ts: str,
    default_tz: ZoneInfo,
    query_frequency: pd.DataFrame | None = None,
) -> pd.DataFrame:
    frames = []
    for path in find_files(bronze_dir, "serp_products.csv"):
        frame = read_csv(path)
        if frame.empty or "nm_id" not in frame.columns:
            continue
        frame["bronze_file"] = str(path)
        frame["snapshot_quality"] = folder_quality(path)
        frames.append(frame)
    if not frames:
        result = pd.DataFrame()
        write_csv(output_dir / "silver_serp_products.csv", result)
        return result

    data = pd.concat(frames, ignore_index=True)
    data["nm_id"] = data["nm_id"].map(clean_id)
    data = data[data["nm_id"] != ""].copy()
    data["norm_query"] = data.get("normquery", data.get("query", "")).map(normalize_query)
    data["global_position_num"] = pd.to_numeric(data.get("global_position"), errors="coerce")
    data["page_num"] = pd.to_numeric(data.get("page"), errors="coerce")
    data["is_advert_bool"] = data.get("is_advert", "").astype(str).str.lower().isin(["1", "true", "yes"])
    data["price_rub_num"] = pd.to_numeric(data.get("price_rub"), errors="coerce")
    data["basic_price_rub_num"] = pd.to_numeric(data.get("basic_price_rub"), errors="coerce")
    data["discount_percent_num"] = pd.to_numeric(data.get("discount_percent"), errors="coerce")
    data["total_quantity_num"] = pd.to_numeric(data.get("totalQuantity"), errors="coerce")
    data["feedbacks_num"] = pd.to_numeric(data.get("feedbacks"), errors="coerce")
    data["review_rating_num"] = pd.to_numeric(data.get("reviewRating"), errors="coerce")
    data["time1_num"] = pd.to_numeric(data.get("time1"), errors="coerce")
    data["time2_num"] = pd.to_numeric(data.get("time2"), errors="coerce")

    time_rows = data["snapshot_ts"].map(lambda value: time_parts(value, default_tz))
    data["snapshot_ts_utc"] = time_rows.map(lambda item: item.get("snapshot_ts_utc", "") if item else "")
    data["snapshot_ts_msk"] = time_rows.map(lambda item: item.get("snapshot_ts_msk", "") if item else "")
    data["wb_date"] = time_rows.map(lambda item: item.get("wb_date", "") if item else "")

    group_cols = ["snapshot_ts_utc", "snapshot_ts_msk", "wb_date", "query", "norm_query", "dest", "dest_label", "nm_id"]

    def min_or_blank(series):
        valid = series.dropna()
        return "" if valid.empty else int(valid.min())

    def first_clean(series: pd.Series) -> str:
        return next((clean_text(value) for value in series if clean_text(value)), "")

    grouped = data.groupby(group_cols, dropna=False)
    result = grouped.agg(
        best_position=("global_position_num", min_or_blank),
        first_page=("page_num", min_or_blank),
        price_snapshot_min=("price_rub_num", "min"),
        price_snapshot_avg=("price_rub_num", "mean"),
        price_snapshot_max=("price_rub_num", "max"),
        basic_price_snapshot_min=("basic_price_rub_num", "min"),
        discount_percent_max=("discount_percent_num", "max"),
        total_quantity_max=("total_quantity_num", "max"),
        feedbacks=("feedbacks_num", "max"),
        review_rating=("review_rating_num", "max"),
        delivery_time1_min=("time1_num", "min"),
        delivery_time2_min=("time2_num", "min"),
        appearances_count=("nm_id", "size"),
        snapshot_quality=("snapshot_quality", lambda s: "degraded" if "degraded" in set(s) else "ok"),
        product_name=("name", first_clean),
        brand=("brand", lambda s: "|".join(sorted(set(filter(None, map(clean_text, s)))))),
        supplier=("supplier", first_clean),
        supplier_id=("supplierId", lambda s: next((clean_id(v) for v in s if clean_id(v)), "")),
        subject_id=("subjectId", lambda s: next((clean_id(v) for v in s if clean_id(v)), "")),
        wh_label=("wh_label", first_clean),
    ).reset_index()

    organic = data[~data["is_advert_bool"]].groupby(group_cols, dropna=False)["global_position_num"].min().reset_index(name="organic_position")
    ads = data[data["is_advert_bool"]].groupby(group_cols, dropna=False)["global_position_num"].min().reset_index(name="ad_position")
    result = result.merge(organic, on=group_cols, how="left").merge(ads, on=group_cols, how="left")
    result["was_advert"] = result["ad_position"].notna().astype(int)
    result["was_organic"] = result["organic_position"].notna().astype(int)

    daily_cols = ["wb_date", "query", "dest", "nm_id"]
    result["price_daily_min"] = result.groupby(daily_cols)["price_snapshot_min"].transform("min")
    result["price_daily_avg"] = result.groupby(daily_cols)["price_snapshot_avg"].transform("mean")
    result["price_daily_max"] = result.groupby(daily_cols)["price_snapshot_max"].transform("max")

    for column in ["price_snapshot_min", "price_snapshot_avg", "price_snapshot_max", "price_daily_min", "price_daily_avg", "price_daily_max"]:
        result[column] = result[column].round(2)
    qf_lookup = latest_query_frequency_for_join(query_frequency if query_frequency is not None else pd.DataFrame())
    if not qf_lookup.empty:
        result = result.merge(qf_lookup, on="norm_query", how="left")
    result = add_silver_metadata(result, run_id, snapshot_ts, "silver.serp_products")
    write_csv(output_dir / "silver_serp_products.csv", result)
    return result


def build_sku_attributes(bronze_dir: Path, output_dir: Path, run_id: str, snapshot_ts: str, silver_serp: pd.DataFrame) -> pd.DataFrame:
    seo_cards = read_all(bronze_dir, "seo_cards.csv")
    seo_options = read_all(bronze_dir, "seo_options.csv")
    card_products = read_all(bronze_dir, "card_products.csv")

    records: dict[str, dict] = defaultdict(dict)

    def max_known(left, right):
        values = [to_number(left), to_number(right)]
        values = [value for value in values if not math.isnan(value)]
        return max(values) if values else math.nan

    for _, row in seo_cards.iterrows() if not seo_cards.empty else []:
        nm_id = clean_id(row.get("nm_id"))
        if not nm_id:
            continue
        rec = records[nm_id]
        rec["nm_id"] = nm_id
        rec["imt_id"] = clean_id(row.get("imt_id"))
        rec["product_name"] = clean_text(row.get("imt_name"))
        rec["vendor_code"] = clean_text(row.get("vendor_code"))
        rec["description_len"] = to_number(row.get("description_len"))
        rec["photo_count"] = to_number(row.get("photo_count"))
        rec["subject_id"] = clean_id(row.get("subject_id"))
        rec["options_count"] = to_number(row.get("options_count"))
        rec["grouped_options_count"] = to_number(row.get("grouped_options_count"))
        rec.setdefault("_text", "")
        rec["_text"] += " " + " ".join([clean_text(row.get("imt_name")), clean_text(row.get("description")), clean_text(row.get("vendor_code"))])

    if not seo_options.empty:
        for _, row in seo_options.iterrows():
            nm_id = clean_id(row.get("nm_id"))
            if not nm_id:
                continue
            rec = records[nm_id]
            rec["nm_id"] = nm_id
            name = normalize_query(row.get("option_name"))
            value = clean_text(row.get("option_value"))
            rec.setdefault("_text", "")
            rec["_text"] += " " + name + " " + value
            if "цвет" in name and value:
                rec.setdefault("_colors", set()).add(value.lower())
            if "ширин" in name:
                width, _ = extract_size(value)
                if width:
                    rec["width_from_attributes"] = width
            if "высот" in name or "длин" in name:
                _, height = extract_size("1x" + value) if re.search(r"\d", value) else ("", "")
                if height:
                    rec["height_from_attributes"] = height

    for _, row in card_products.iterrows() if not card_products.empty else []:
        nm_id = clean_id(row.get("nm_id"))
        if not nm_id:
            continue
        rec = records[nm_id]
        rec["nm_id"] = nm_id
        rec.setdefault("review_rating", to_number(row.get("reviewRating")))
        rec.setdefault("feedbacks", to_number(row.get("feedbacks")))
        rec.setdefault("total_quantity", to_number(row.get("totalQuantity")))
        rec.setdefault("stock_qty_sum", to_number(row.get("stock_qty_sum")))
        rec.setdefault("delivery_time1", to_number(row.get("time1")))
        rec.setdefault("delivery_time2", to_number(row.get("time2")))

    if not silver_serp.empty:
        serp_agg = silver_serp.groupby("nm_id").agg(
            serp_feedbacks=("appearances_count", "sum"),
            serp_product_name=("product_name", lambda s: next((clean_text(v) for v in s if clean_text(v)), "")),
            serp_brand=("brand", lambda s: next((clean_text(v) for v in s if clean_text(v)), "")),
            serp_feedbacks_max=("feedbacks", "max"),
            serp_review_rating_max=("review_rating", "max"),
            serp_total_quantity_max=("total_quantity_max", "max"),
            serp_delivery_time1_min=("delivery_time1_min", "min"),
            serp_delivery_time2_min=("delivery_time2_min", "min"),
            best_serp_position=("best_position", "min"),
            advert_seen=("was_advert", "max"),
        )
        for nm_id, row in serp_agg.iterrows():
            rec = records[clean_id(nm_id)]
            rec["nm_id"] = clean_id(nm_id)
            if not clean_text(rec.get("product_name")):
                rec["product_name"] = clean_text(row.get("serp_product_name"))
            if not clean_text(rec.get("brand")):
                rec["brand"] = clean_text(row.get("serp_brand"))
            rec.setdefault("_text", "")
            rec["_text"] += " " + clean_text(row.get("serp_product_name"))
            rec["feedbacks"] = max_known(rec.get("feedbacks"), row.get("serp_feedbacks_max"))
            rec["review_rating"] = max_known(rec.get("review_rating"), row.get("serp_review_rating_max"))
            rec["total_quantity"] = max(to_number(rec.get("total_quantity")), to_number(row.get("serp_total_quantity_max")))
            rec["delivery_time1"] = min(
                value for value in [to_number(rec.get("delivery_time1")), to_number(row.get("serp_delivery_time1_min"))] if not math.isnan(value)
            ) if any(not math.isnan(value) for value in [to_number(rec.get("delivery_time1")), to_number(row.get("serp_delivery_time1_min"))]) else math.nan
            rec["delivery_time2"] = min(
                value for value in [to_number(rec.get("delivery_time2")), to_number(row.get("serp_delivery_time2_min"))] if not math.isnan(value)
            ) if any(not math.isnan(value) for value in [to_number(rec.get("delivery_time2")), to_number(row.get("serp_delivery_time2_min"))]) else math.nan
            rec["best_serp_position"] = row.get("best_serp_position")
            rec["advert_seen"] = row.get("advert_seen")

    rows = []
    for nm_id, rec in records.items():
        text = rec.get("_text", "")
        width, height = extract_size(text)
        colors = rec.get("_colors", set())
        material = all_tokens(text, MATERIAL_TOKENS)
        fastening = all_tokens(text, FASTENING_TOKENS)
        room = all_tokens(text, ROOM_TOKENS)
        title = normalize_query(rec.get("product_name", ""))
        desc_len = to_number(rec.get("description_len"))
        options_count = to_number(rec.get("options_count"))
        seo_hits = sum(
            1
            for token in ["тюль", "лен", "вуаль", "спальня", "гостиная", "кухня", width, height]
            if token and token in normalize_query(text)
        )
        row = {
            "nm_id": nm_id,
            "imt_id": rec.get("imt_id", ""),
            "vendor_code": rec.get("vendor_code", ""),
            "brand": rec.get("brand", ""),
            "subject_id": rec.get("subject_id", ""),
            "product_name": rec.get("product_name", ""),
            "width": width or rec.get("width_from_attributes", ""),
            "height": height or rec.get("height_from_attributes", ""),
            "is_set": int("комплект" in normalize_query(text)),
            "material_tokens": material,
            "color_tokens": "|".join(sorted(colors)) or all_tokens(text, COLOR_TOKENS),
            "fastening_tokens": fastening,
            "room_tokens": room,
            "photo_count": rec.get("photo_count", ""),
            "description_len": "" if math.isnan(desc_len) else int(desc_len),
            "options_count": "" if math.isnan(options_count) else int(options_count),
            "characteristics_filled_score": round(min((0 if math.isnan(options_count) else options_count) / 12, 1), 3),
            "title_has_size": int(bool(width and height and width in title and height in title)),
            "title_has_material": int(bool(first_token(title, MATERIAL_TOKENS))),
            "keyword_coverage_score": round(min(seo_hits / 8, 1), 3),
            "review_rating": rec.get("review_rating", ""),
            "feedbacks": rec.get("feedbacks", ""),
            "total_quantity": rec.get("total_quantity", ""),
            "stock_qty_sum": rec.get("stock_qty_sum", ""),
            "delivery_time1": rec.get("delivery_time1", ""),
            "delivery_time2": rec.get("delivery_time2", ""),
            "best_serp_position": rec.get("best_serp_position", ""),
            "advert_seen": rec.get("advert_seen", ""),
        }
        rows.append(row)
    result = pd.DataFrame(rows)
    if not result.empty:
        result = add_silver_metadata(result, run_id, snapshot_ts, "silver.sku_attributes")
    write_csv(output_dir / "silver_sku_attributes.csv", result)
    return result


def infer_set_qty(text: str) -> int:
    normalized = normalize_query(text)
    if re.search(r"\b2\s*(?:шт|штуки|pcs)\b", normalized):
        return 2
    if "комплект" in normalized or "набор" in normalized:
        return 2
    return 1


def build_silver_sku_map_inferred(output_dir: Path, run_id: str, snapshot_ts: str, sku_attributes: pd.DataFrame) -> pd.DataFrame:
    if sku_attributes.empty:
        result = pd.DataFrame()
        write_csv(output_dir / "silver_sku_map_inferred.csv", result)
        return result
    data = sku_attributes.copy()
    data["nm_id"] = frame_column(data, "nm_id").map(clean_id)
    data = data[data["nm_id"] != ""].copy()
    data["width_cm"] = frame_column(data, "width").map(clean_text)
    data["height_cm"] = frame_column(data, "height").map(clean_text)
    data["product_name"] = frame_column(data, "product_name").map(clean_text)
    data["set_qty"] = data["product_name"].map(infer_set_qty)
    data["sku_size"] = data.apply(lambda row: f"{row['width_cm']}x{row['height_cm']}" if row["width_cm"] and row["height_cm"] else "", axis=1)
    data["sku_group"] = data.apply(
        lambda row: f"{row['sku_size']} {'комплект' if int(row['set_qty']) > 1 else 'одиночка'}".strip() if row["sku_size"] else "",
        axis=1,
    )
    data["inference_confidence"] = data.apply(
        lambda row: "high" if row["sku_size"] and row["product_name"] else ("medium" if row["sku_size"] else "low"),
        axis=1,
    )
    data["is_own_sku"] = 0
    data["is_friend_sku"] = 0
    data["is_focus_competitor"] = 1
    data["is_competitor_focus"] = 1
    data["launch_priority"] = ""
    keep = [
        "nm_id",
        "vendor_code",
        "brand",
        "product_name",
        "sku_group",
        "sku_size",
        "width_cm",
        "height_cm",
        "set_qty",
        "is_own_sku",
        "is_friend_sku",
        "is_focus_competitor",
        "is_competitor_focus",
        "launch_priority",
        "inference_confidence",
    ]
    result = data[[col for col in keep if col in data.columns]].drop_duplicates("nm_id")
    result = add_silver_metadata(result, run_id, snapshot_ts, "silver.sku_map_inferred")
    write_csv(output_dir / "silver_sku_map_inferred.csv", result)
    return result


def build_sku_review_snapshots(
    bronze_dir: Path,
    output_dir: Path,
    run_id: str,
    snapshot_ts: str,
    default_tz: ZoneInfo,
) -> pd.DataFrame:
    frames = []
    for path in find_files(bronze_dir, "card_products.csv"):
        frame = read_csv(path)
        if frame.empty:
            continue
        frame["bronze_file"] = str(path)
        frames.append(frame)
    if not frames:
        result = pd.DataFrame()
        write_csv(output_dir / "silver_sku_review_snapshots.csv", result)
        return result

    data = pd.concat(frames, ignore_index=True)
    data["nm_id"] = data.get("nm_id", "").map(clean_id)
    data = data[data["nm_id"] != ""].copy()
    time_rows = data.get("snapshot_ts", pd.Series("", index=data.index)).map(lambda value: time_parts(value, default_tz))
    data["review_snapshot_ts_utc"] = time_rows.map(lambda item: item.get("snapshot_ts_utc", "") if item else "")
    data["review_snapshot_ts_msk"] = time_rows.map(lambda item: item.get("snapshot_ts_msk", "") if item else "")
    data["wb_date"] = time_rows.map(lambda item: item.get("wb_date", "") if item else "")
    data["feedbacks_num"] = data.get("feedbacks", "").map(to_number)
    data["review_rating_num"] = data.get("reviewRating", "").map(to_number)
    data["price_num"] = data.get("price_rub", "").map(to_number)

    def first_clean(series: pd.Series) -> str:
        return next((clean_text(value) for value in series if clean_text(value)), "")

    grouped = data.groupby(["nm_id", "review_snapshot_ts_utc", "review_snapshot_ts_msk", "wb_date"], dropna=False).agg(
        feedbacks=("feedbacks_num", "max"),
        review_rating=("review_rating_num", "max"),
        price_rub=("price_num", "mean"),
        product_name=("name", first_clean),
        brand=("brand", first_clean),
        supplier_id=("supplierId", lambda s: next((clean_id(v) for v in s if clean_id(v)), "")),
        supplier=("supplier", first_clean),
        subject_id=("subjectId", lambda s: next((clean_id(v) for v in s if clean_id(v)), "")),
        width=("width", first_clean),
        height=("height", first_clean),
    ).reset_index()
    grouped["price_rub"] = grouped["price_rub"].round(2)
    result = add_silver_metadata(grouped, run_id, snapshot_ts, "silver.sku_review_snapshots")
    write_csv(output_dir / "silver_sku_review_snapshots.csv", result)
    return result


def build_friend_sales_asof(
    bronze_dir: Path,
    output_dir: Path,
    run_id: str,
    snapshot_ts: str,
    default_tz: ZoneInfo,
    silver_serp: pd.DataFrame,
    dim_identity: pd.DataFrame,
) -> pd.DataFrame:
    sales_frames = []
    for path in find_files(bronze_dir, "wb_supplier_sales_*.csv"):
        frame = read_csv(path)
        if frame.empty:
            continue
        frame["bronze_file"] = str(path)
        sales_frames.append(frame)
    if not sales_frames:
        result = pd.DataFrame()
        write_csv(output_dir / "silver_friend_sales_asof.csv", result)
        return result
    sales = pd.concat(sales_frames, ignore_index=True)
    sales["nm_id"] = sales.get("nmId", "").map(clean_id)
    sales = sales[sales["nm_id"] != ""].copy()
    sale_parts = sales["date"].map(lambda value: time_parts(value, MSK))
    sales["sale_ts_utc"] = sale_parts.map(lambda item: item.get("snapshot_ts_utc", "") if item else "")
    sales["sale_ts_msk"] = sale_parts.map(lambda item: item.get("snapshot_ts_msk", "") if item else "")
    sales["wb_date"] = sale_parts.map(lambda item: item.get("wb_date", "") if item else "")

    identity_cols = ["nm_id", "imt_id", "chrt_id", "friend_sku", "friend_barcode", "brand", "subject_id", "identity_confidence"]
    identity = dim_identity[identity_cols].drop_duplicates("nm_id") if not dim_identity.empty else pd.DataFrame(columns=identity_cols)
    sales = sales.merge(identity, on="nm_id", how="left")

    sales["_sale_row_id"] = range(len(sales))
    sales["_sale_dt"] = pd.to_datetime(sales["sale_ts_msk"], errors="coerce", utc=True)

    asof_columns = {
        "snapshot_ts_msk": "asof_snapshot_ts_msk",
        "query": "asof_query",
        "dest": "asof_dest",
        "dest_label": "asof_dest_label",
        "best_position": "asof_best_position",
        "organic_position": "asof_organic_position",
        "ad_position": "asof_ad_position",
        "price_snapshot_min": "asof_price_min",
        "total_quantity_max": "asof_total_quantity",
        "snapshot_quality": "asof_snapshot_quality",
    }
    match_frames = []
    serp = silver_serp.copy()
    if not serp.empty:
        serp["snapshot_dt"] = pd.to_datetime(serp["snapshot_ts_msk"], errors="coerce", utc=True)
        serp["best_position_num"] = pd.to_numeric(serp.get("best_position", ""), errors="coerce")
        serp = serp.dropna(subset=["snapshot_dt"])
        serp = serp.sort_values(["nm_id", "snapshot_dt", "best_position_num"])
        serp = serp.drop_duplicates(["nm_id", "snapshot_dt"], keep="first")
        source_cols = ["snapshot_dt", *asof_columns.keys()]
        source_cols = [col for col in source_cols if col in serp.columns]
        serp_by_nm = {nm_id: group[source_cols].sort_values("snapshot_dt") for nm_id, group in serp.groupby("nm_id", sort=False)}

        valid_sales = sales.dropna(subset=["_sale_dt"])
        for nm_id, sale_group in valid_sales.groupby("nm_id", sort=False):
            serp_group = serp_by_nm.get(nm_id)
            if serp_group is None or serp_group.empty:
                continue
            left = sale_group[["_sale_row_id", "_sale_dt"]].sort_values("_sale_dt")
            right = serp_group.rename(columns=asof_columns)
            matched = pd.merge_asof(left, right, left_on="_sale_dt", right_on="snapshot_dt", direction="backward")
            match_frames.append(matched.drop(columns=["_sale_dt", "snapshot_dt"], errors="ignore"))

    if match_frames:
        matches = pd.concat(match_frames, ignore_index=True)
        sales = sales.merge(matches, on="_sale_row_id", how="left")
    else:
        for column in asof_columns.values():
            sales[column] = ""

    for column in asof_columns.values():
        if column not in sales.columns:
            sales[column] = ""
    sales["asof_match_found"] = sales["asof_snapshot_ts_msk"].fillna("").astype(str).str.strip().ne("").astype(int)

    def series_or_empty(column: str) -> pd.Series:
        if column in sales.columns:
            return sales[column].fillna("").astype(str)
        return pd.Series([""] * len(sales), index=sales.index, dtype=str)

    def coalesce(columns: list[str]) -> pd.Series:
        result = pd.Series([""] * len(sales), index=sales.index, dtype=str)
        for column in columns:
            values = series_or_empty(column)
            result = result.mask(result.str.strip().eq(""), values)
        return result

    result = pd.DataFrame(
        {
            "token_owner": series_or_empty("token_owner"),
            "saleID": series_or_empty("saleID"),
            "srid": series_or_empty("srid"),
            "sale_ts_utc": series_or_empty("sale_ts_utc"),
            "sale_ts_msk": series_or_empty("sale_ts_msk"),
            "wb_date": series_or_empty("wb_date"),
            "nm_id": series_or_empty("nm_id"),
            "imt_id": series_or_empty("imt_id"),
            "chrt_id": series_or_empty("chrt_id"),
            "friend_sku": coalesce(["friend_sku", "supplierArticle"]),
            "friend_barcode": coalesce(["friend_barcode", "barcode"]),
            "brand": coalesce(["brand", "brand_x", "brand_y"]),
            "subject_id": series_or_empty("subject_id"),
            "identity_confidence": series_or_empty("identity_confidence"),
            "quantity": 1,
            "is_return": series_or_empty("saleID").str.startswith("R").astype(int),
            "totalPrice": series_or_empty("totalPrice"),
            "finishedPrice": series_or_empty("finishedPrice"),
            "priceWithDisc": series_or_empty("priceWithDisc"),
            "forPay": series_or_empty("forPay"),
            "regionName": series_or_empty("regionName"),
            "oblastOkrugName": series_or_empty("oblastOkrugName"),
            "warehouseName": series_or_empty("warehouseName"),
            "asof_match_found": sales["asof_match_found"],
            "asof_snapshot_ts_msk": series_or_empty("asof_snapshot_ts_msk"),
            "asof_query": series_or_empty("asof_query"),
            "asof_dest": series_or_empty("asof_dest"),
            "asof_dest_label": series_or_empty("asof_dest_label"),
            "asof_best_position": series_or_empty("asof_best_position"),
            "asof_organic_position": series_or_empty("asof_organic_position"),
            "asof_ad_position": series_or_empty("asof_ad_position"),
            "asof_price_min": series_or_empty("asof_price_min"),
            "asof_total_quantity": series_or_empty("asof_total_quantity"),
            "asof_snapshot_quality": series_or_empty("asof_snapshot_quality"),
        }
    )
    if not result.empty:
        result = add_silver_metadata(result, run_id, snapshot_ts, "silver.friend_sales_asof")
    write_csv(output_dir / "silver_friend_sales_asof.csv", result)
    return result


def build_friend_orders_asof(
    bronze_dir: Path,
    output_dir: Path,
    run_id: str,
    snapshot_ts: str,
    default_tz: ZoneInfo,
    silver_serp: pd.DataFrame,
    dim_identity: pd.DataFrame,
) -> pd.DataFrame:
    order_frames = []
    for path in find_files(bronze_dir, "wb_supplier_orders_*.csv"):
        frame = read_csv(path)
        if frame.empty:
            continue
        frame["bronze_file"] = str(path)
        order_frames.append(frame)
    if not order_frames:
        result = pd.DataFrame()
        write_csv(output_dir / "silver_friend_orders_asof.csv", result)
        return result

    orders = pd.concat(order_frames, ignore_index=True)
    orders["nm_id"] = orders.get("nmId", "").map(clean_id)
    orders = orders[orders["nm_id"] != ""].copy()
    order_parts = orders["date"].map(lambda value: time_parts(value, MSK))
    orders["order_ts_utc"] = order_parts.map(lambda item: item.get("snapshot_ts_utc", "") if item else "")
    orders["order_ts_msk"] = order_parts.map(lambda item: item.get("snapshot_ts_msk", "") if item else "")
    orders["wb_date"] = order_parts.map(lambda item: item.get("wb_date", "") if item else "")

    identity_cols = ["nm_id", "imt_id", "chrt_id", "friend_sku", "friend_barcode", "brand", "subject_id", "identity_confidence"]
    identity = dim_identity[identity_cols].drop_duplicates("nm_id") if not dim_identity.empty else pd.DataFrame(columns=identity_cols)
    orders = orders.merge(identity, on="nm_id", how="left")

    orders["_order_row_id"] = range(len(orders))
    orders["_order_dt"] = pd.to_datetime(orders["order_ts_msk"], errors="coerce", utc=True)

    asof_columns = {
        "snapshot_ts_msk": "asof_snapshot_ts_msk",
        "query": "asof_query",
        "dest": "asof_dest",
        "dest_label": "asof_dest_label",
        "best_position": "asof_best_position",
        "organic_position": "asof_organic_position",
        "ad_position": "asof_ad_position",
        "price_snapshot_min": "asof_price_min",
        "total_quantity_max": "asof_total_quantity",
        "snapshot_quality": "asof_snapshot_quality",
    }
    match_frames = []
    serp = silver_serp.copy()
    if not serp.empty:
        serp["snapshot_dt"] = pd.to_datetime(serp["snapshot_ts_msk"], errors="coerce", utc=True)
        serp["best_position_num"] = pd.to_numeric(serp.get("best_position", ""), errors="coerce")
        serp = serp.dropna(subset=["snapshot_dt"])
        serp = serp.sort_values(["nm_id", "snapshot_dt", "best_position_num"])
        serp = serp.drop_duplicates(["nm_id", "snapshot_dt"], keep="first")
        source_cols = ["snapshot_dt", *asof_columns.keys()]
        source_cols = [col for col in source_cols if col in serp.columns]
        serp_by_nm = {nm_id: group[source_cols].sort_values("snapshot_dt") for nm_id, group in serp.groupby("nm_id", sort=False)}

        valid_orders = orders.dropna(subset=["_order_dt"])
        for nm_id, order_group in valid_orders.groupby("nm_id", sort=False):
            serp_group = serp_by_nm.get(nm_id)
            if serp_group is None or serp_group.empty:
                continue
            left = order_group[["_order_row_id", "_order_dt"]].sort_values("_order_dt")
            right = serp_group.rename(columns=asof_columns)
            matched = pd.merge_asof(left, right, left_on="_order_dt", right_on="snapshot_dt", direction="backward")
            match_frames.append(matched.drop(columns=["_order_dt", "snapshot_dt"], errors="ignore"))

    if match_frames:
        matches = pd.concat(match_frames, ignore_index=True)
        orders = orders.merge(matches, on="_order_row_id", how="left")
    else:
        for column in asof_columns.values():
            orders[column] = ""

    for column in asof_columns.values():
        if column not in orders.columns:
            orders[column] = ""
    orders["asof_match_found"] = orders["asof_snapshot_ts_msk"].fillna("").astype(str).str.strip().ne("").astype(int)

    card_frames = []
    for path in find_files(bronze_dir, "card_products.csv"):
        frame = read_csv(path)
        if frame.empty:
            continue
        card_frames.append(frame)

    card_asof_columns = {
        "card_snapshot_ts_msk": "asof_card_snapshot_ts_msk",
        "price_rub": "asof_card_price_rub",
        "discount_percent": "asof_card_discount_percent",
        "totalQuantity": "asof_card_total_quantity",
        "stock_qty_sum": "asof_card_stock_qty_sum",
        "time2": "asof_card_time2",
        "wh": "asof_card_wh",
    }
    card_match_frames = []
    if card_frames:
        cards = pd.concat(card_frames, ignore_index=True)
        cards["nm_id"] = cards.get("nm_id", cards.get("requested_nm", "")).map(clean_id)
        cards = cards[cards["nm_id"] != ""].copy()
        card_parts = cards.get("snapshot_ts", pd.Series([""] * len(cards), index=cards.index)).map(lambda value: time_parts(value, default_tz))
        cards["card_snapshot_ts_msk"] = card_parts.map(lambda item: item.get("snapshot_ts_msk", "") if item else "")
        cards["card_snapshot_dt"] = pd.to_datetime(cards["card_snapshot_ts_msk"], errors="coerce", utc=True)
        cards["card_stock_num"] = pd.to_numeric(cards.get("totalQuantity", ""), errors="coerce")
        cards = cards.dropna(subset=["card_snapshot_dt"])
        cards = cards.sort_values(["nm_id", "card_snapshot_dt", "card_stock_num"], ascending=[True, True, False])
        cards = cards.drop_duplicates(["nm_id", "card_snapshot_dt"], keep="first")
        source_cols = ["card_snapshot_dt", *card_asof_columns.keys()]
        source_cols = [col for col in source_cols if col in cards.columns]
        cards_by_nm = {nm_id: group[source_cols].sort_values("card_snapshot_dt") for nm_id, group in cards.groupby("nm_id", sort=False)}

        valid_orders = orders.dropna(subset=["_order_dt"])
        for nm_id, order_group in valid_orders.groupby("nm_id", sort=False):
            card_group = cards_by_nm.get(nm_id)
            if card_group is None or card_group.empty:
                continue
            left = order_group[["_order_row_id", "_order_dt"]].sort_values("_order_dt")
            right = card_group.rename(columns=card_asof_columns)
            matched = pd.merge_asof(left, right, left_on="_order_dt", right_on="card_snapshot_dt", direction="backward")
            card_match_frames.append(matched.drop(columns=["_order_dt", "card_snapshot_dt"], errors="ignore"))

    if card_match_frames:
        card_matches = pd.concat(card_match_frames, ignore_index=True)
        orders = orders.merge(card_matches, on="_order_row_id", how="left")
    else:
        for column in card_asof_columns.values():
            orders[column] = ""

    for column in card_asof_columns.values():
        if column not in orders.columns:
            orders[column] = ""
    orders["asof_card_match_found"] = orders["asof_card_snapshot_ts_msk"].fillna("").astype(str).str.strip().ne("").astype(int)

    def series_or_empty(column: str) -> pd.Series:
        if column in orders.columns:
            return orders[column].fillna("").astype(str)
        return pd.Series([""] * len(orders), index=orders.index, dtype=str)

    def coalesce(columns: list[str]) -> pd.Series:
        result = pd.Series([""] * len(orders), index=orders.index, dtype=str)
        for column in columns:
            values = series_or_empty(column)
            result = result.mask(result.str.strip().eq(""), values)
        return result

    result = pd.DataFrame(
        {
            "token_owner": series_or_empty("token_owner"),
            "srid": series_or_empty("srid"),
            "gNumber": series_or_empty("gNumber"),
            "order_ts_utc": series_or_empty("order_ts_utc"),
            "order_ts_msk": series_or_empty("order_ts_msk"),
            "wb_date": series_or_empty("wb_date"),
            "nm_id": series_or_empty("nm_id"),
            "imt_id": series_or_empty("imt_id"),
            "chrt_id": series_or_empty("chrt_id"),
            "friend_sku": coalesce(["friend_sku", "supplierArticle"]),
            "friend_barcode": coalesce(["friend_barcode", "barcode"]),
            "brand": coalesce(["brand", "brand_x", "brand_y"]),
            "subject_id": series_or_empty("subject_id"),
            "identity_confidence": series_or_empty("identity_confidence"),
            "quantity": 1,
            "is_cancel": series_or_empty("isCancel").str.lower().isin(["true", "1"]).astype(int),
            "totalPrice": series_or_empty("totalPrice"),
            "discountPercent": series_or_empty("discountPercent"),
            "finishedPrice": series_or_empty("finishedPrice"),
            "priceWithDisc": series_or_empty("priceWithDisc"),
            "regionName": series_or_empty("regionName"),
            "oblastOkrugName": series_or_empty("oblastOkrugName"),
            "warehouseName": series_or_empty("warehouseName"),
            "asof_match_found": orders["asof_match_found"],
            "asof_snapshot_ts_msk": series_or_empty("asof_snapshot_ts_msk"),
            "asof_query": series_or_empty("asof_query"),
            "asof_dest": series_or_empty("asof_dest"),
            "asof_dest_label": series_or_empty("asof_dest_label"),
            "asof_best_position": series_or_empty("asof_best_position"),
            "asof_organic_position": series_or_empty("asof_organic_position"),
            "asof_ad_position": series_or_empty("asof_ad_position"),
            "asof_price_min": series_or_empty("asof_price_min"),
            "asof_total_quantity": series_or_empty("asof_total_quantity"),
            "asof_snapshot_quality": series_or_empty("asof_snapshot_quality"),
            "asof_card_match_found": orders["asof_card_match_found"],
            "asof_card_snapshot_ts_msk": series_or_empty("asof_card_snapshot_ts_msk"),
            "asof_card_price_rub": series_or_empty("asof_card_price_rub"),
            "asof_card_discount_percent": series_or_empty("asof_card_discount_percent"),
            "asof_card_total_quantity": series_or_empty("asof_card_total_quantity"),
            "asof_card_stock_qty_sum": series_or_empty("asof_card_stock_qty_sum"),
            "asof_card_time2": series_or_empty("asof_card_time2"),
            "asof_card_wh": series_or_empty("asof_card_wh"),
        }
    )
    if not result.empty:
        result = add_silver_metadata(result, run_id, snapshot_ts, "silver.friend_orders_asof")
    write_csv(output_dir / "silver_friend_orders_asof.csv", result)
    return result


def build_silver_ad_nm_day(bronze_dir: Path, output_dir: Path, run_id: str, snapshot_ts: str) -> pd.DataFrame:
    frames = []
    for name in ["wb_search_report_group_items_*.csv", "wb_search_report_product_search_texts_*.csv", "wb_search_report_product_orders_items_*.csv", "wb_adv_fullstats_nm_*.csv"]:
        frame = read_all(bronze_dir, name)
        if not frame.empty:
            frames.append(frame)
    if not frames:
        result = pd.DataFrame()
        write_csv(output_dir / "silver_ad_nm_day.csv", result)
        return result
    data = pd.concat(frames, ignore_index=True)
    nm_col = next((col for col in ["nm_id", "nmId", "nmID", "nmid"] if col in data.columns), "")
    if not nm_col:
        result = pd.DataFrame()
        write_csv(output_dir / "silver_ad_nm_day.csv", result)
        return result
    data["nm_id"] = data[nm_col].map(clean_id)
    data["token_owner"] = frame_column(data, "token_owner")
    data = data[data["nm_id"] != ""].copy()
    advert_col = next((col for col in ["advertId", "advert_id", "advertID", "campaign_id"] if col in data.columns), "")
    data["advert_id"] = data[advert_col].map(clean_id) if advert_col else ""
    date_col = next((col for col in ["dt", "date", "wb_date", "period_date", "request_date_to"] if col in data.columns), "")
    data["wb_date"] = data[date_col].map(clean_text) if date_col else ""
    parsed_wb_date = pd.to_datetime(data["wb_date"], errors="coerce")
    data["wb_date"] = parsed_wb_date.dt.date.astype("string").where(parsed_wb_date.notna(), data["wb_date"])
    for col in [
        "avgPosition", "average", "median", "openCard", "addToCart", "orders", "visibility", "open", "cartToOrder", "minPrice", "maxPrice",
        "nm_views", "nm_clicks", "nm_atbs", "nm_orders", "nm_shks", "nm_sum", "nm_sum_price", "nm_canceled", "nm_cpc", "nm_ctr", "nm_cr",
        "day_views", "day_clicks", "day_atbs", "day_orders", "day_shks", "day_sum", "day_sum_price",
    ]:
        if col in data.columns:
            data[col + "_num"] = pd.to_numeric(data[col], errors="coerce").fillna(0)
    agg_map = {}
    for col in ["avgPosition_num", "average_num", "median_num", "nm_cpc_num", "nm_ctr_num", "nm_cr_num"]:
        if col in data.columns:
            agg_map[col.replace("_num", "")] = (col, "mean")
    for col in [
        "openCard_num", "addToCart_num", "orders_num", "visibility_num", "open_num",
        "nm_views_num", "nm_clicks_num", "nm_atbs_num", "nm_orders_num", "nm_shks_num", "nm_sum_num", "nm_sum_price_num", "nm_canceled_num",
        "day_views_num", "day_clicks_num", "day_atbs_num", "day_orders_num", "day_shks_num", "day_sum_num", "day_sum_price_num",
    ]:
        if col in data.columns:
            agg_map[col.replace("_num", "")] = (col, "sum")
    group_cols = ["token_owner", "advert_id", "nm_id", "wb_date"] if "advert_id" in data.columns else ["token_owner", "nm_id", "wb_date"]
    result = data.groupby(group_cols, dropna=False).agg(**agg_map).reset_index() if agg_map else data[group_cols].drop_duplicates()
    result = add_silver_metadata(result, run_id, snapshot_ts, "silver.ad_nm_day")
    write_csv(output_dir / "silver_ad_nm_day.csv", result)
    return result


def build_silver_ad_query_day(bronze_dir: Path, output_dir: Path, run_id: str, snapshot_ts: str) -> pd.DataFrame:
    frames = []
    for name in ["wb_search_report_product_search_texts_*.csv", "wb_search_report_product_orders_items_*.csv", "wb_adv_normquery_stats_*.csv"]:
        frame = read_all(bronze_dir, name)
        if not frame.empty:
            frames.append(frame)
    if not frames:
        result = pd.DataFrame()
        write_csv(output_dir / "silver_ad_query_day.csv", result)
        return result
    data = pd.concat(frames, ignore_index=True)
    query_col = next((col for col in ["searchText", "search_text", "text", "query", "norm_query"] if col in data.columns), "")
    nm_col = next((col for col in ["nm_id", "nmId", "nmID", "nmid"] if col in data.columns), "")
    if not query_col:
        result = pd.DataFrame()
        write_csv(output_dir / "silver_ad_query_day.csv", result)
        return result
    data["query"] = data[query_col].map(clean_text)
    data["token_owner"] = frame_column(data, "token_owner")
    data["norm_query"] = data["query"].map(normalize_query)
    data["nm_id"] = data[nm_col].map(clean_id) if nm_col else ""
    date_col = next((col for col in ["dt", "date", "wb_date", "period_date", "request_date_to"] if col in data.columns), "")
    data["wb_date"] = data[date_col].map(clean_text) if date_col else ""
    parsed_wb_date = pd.to_datetime(data["wb_date"], errors="coerce")
    data["wb_date"] = parsed_wb_date.dt.date.astype("string").where(parsed_wb_date.notna(), data["wb_date"])
    metric_cols = [
        "avgPosition", "openCard", "addToCart", "orders", "visibility", "open", "cartToOrder", "minPrice", "maxPrice",
        "views", "clicks", "atbs", "ctr", "cpc", "cpm", "avg_pos", "shks", "spend",
    ]
    agg_map = {}
    for col in metric_cols:
        if col in data.columns:
            data[col + "_num"] = pd.to_numeric(data[col], errors="coerce").fillna(0)
            agg_map[col] = (col + "_num", "mean" if col in {"avgPosition", "cartToOrder", "minPrice", "maxPrice", "ctr", "cpc", "cpm", "avg_pos"} else "sum")
    group_cols = ["token_owner", "wb_date", "query", "norm_query"]
    if nm_col:
        group_cols.insert(1, "nm_id")
    result = data.groupby(group_cols, dropna=False).agg(**agg_map).reset_index() if agg_map else data[group_cols].drop_duplicates()
    result = add_silver_metadata(result, run_id, snapshot_ts, "silver.ad_query_day")
    write_csv(output_dir / "silver_ad_query_day.csv", result)
    return result


def build_silver_promo_sku_day(bronze_dir: Path, output_dir: Path, run_id: str, snapshot_ts: str, default_tz: ZoneInfo, manual_actions: pd.DataFrame) -> pd.DataFrame:
    frames = []
    for path in find_files(bronze_dir, "serp_products.csv"):
        frame = read_csv(path)
        if not frame.empty:
            frames.append(frame)
    rows = []
    if frames:
        data = pd.concat(frames, ignore_index=True)
        data["nm_id"] = frame_column(data, "nm_id").map(clean_id)
        data["token_owner"] = ""
        data["wb_date"] = parse_wb_date_series(data.get("snapshot_ts", pd.Series("", index=data.index)), default_tz)
        data["panelPromoId"] = frame_column(data, "panelPromoId")
        data["promoText"] = frame_column(data, "promoText")
        promo = data[(data["nm_id"] != "") & ((data["panelPromoId"].str.strip() != "") | (data["promoText"].str.strip() != ""))].copy()
        if not promo.empty:
            grouped = promo.groupby(["token_owner", "nm_id", "wb_date"], dropna=False).agg(
                panelPromoId=("panelPromoId", lambda s: "|".join(sorted(set(filter(None, map(clean_text, s)))))),
                promoText=("promoText", lambda s: "|".join(sorted(set(filter(None, map(clean_text, s)))))),
                promo_serp_rows=("nm_id", "size"),
            ).reset_index()
            rows.extend(grouped.to_dict(orient="records"))
    promo_goods = read_all(bronze_dir, "wb_promo_nomenclatures_*.csv")
    if not promo_goods.empty:
        promo_goods["nm_id"] = frame_column(promo_goods, "nmID").where(frame_column(promo_goods, "nmID").str.strip() != "", frame_column(promo_goods, "id")).map(clean_id)
        promo_goods["token_owner"] = frame_column(promo_goods, "token_owner")
        promo_goods["promotion_id"] = frame_column(promo_goods, "promotion_id").where(frame_column(promo_goods, "promotion_id").str.strip() != "", frame_column(promo_goods, "id"))
        promo_goods["inAction"] = frame_column(promo_goods, "inAction")
        promo_goods["price"] = pd.to_numeric(frame_column(promo_goods, "price"), errors="coerce")
        promo_goods["planPrice"] = pd.to_numeric(frame_column(promo_goods, "planPrice"), errors="coerce")
        promo_goods["discount"] = pd.to_numeric(frame_column(promo_goods, "discount"), errors="coerce")
        promo_goods["planDiscount"] = pd.to_numeric(frame_column(promo_goods, "planDiscount"), errors="coerce")
        promo_goods["wb_date"] = parse_wb_date_series(frame_column(promo_goods, "fetched_at"), default_tz)
        promo_goods = promo_goods[promo_goods["nm_id"] != ""].copy()
        if not promo_goods.empty:
            goods_group = promo_goods.groupby(["token_owner", "nm_id", "wb_date", "promotion_id"], dropna=False).agg(
                promo_in_action=("inAction", lambda s: int(any(str(v).lower() in {"true", "1", "yes"} for v in s))),
                promo_price=("price", "mean"),
                promo_plan_price=("planPrice", "mean"),
                promo_discount=("discount", "max"),
                promo_plan_discount=("planDiscount", "max"),
            ).reset_index()
            rows.extend(goods_group.to_dict(orient="records"))
    if not manual_actions.empty and "action_type" in manual_actions.columns:
        actions = manual_actions[manual_actions["action_type"].isin(["promo_join", "promo_exit"])].copy()
        if not actions.empty:
            rows.extend(
                {
                    "nm_id": row.get("nm_id", ""),
                    "token_owner": row.get("token_owner", ""),
                    "wb_date": row.get("action_date", ""),
                    "manual_action_type": row.get("action_type", ""),
                    "manual_old_value": row.get("old_value", ""),
                    "manual_new_value": row.get("new_value", ""),
                }
                for _, row in actions.iterrows()
            )
    result = pd.DataFrame(rows)
    if not result.empty:
        result = add_silver_metadata(result, run_id, snapshot_ts, "silver.promo_sku_day")
    write_csv(output_dir / "silver_promo_sku_day.csv", result)
    return result


def build_silver_promo_calendar_day(bronze_dir: Path, output_dir: Path, run_id: str, snapshot_ts: str, default_tz: ZoneInfo) -> pd.DataFrame:
    details = read_all(bronze_dir, "wb_promo_details_*.csv")
    promotions = read_all(bronze_dir, "wb_promo_promotions_*.csv")
    frames = []
    for data in [details, promotions]:
        if data.empty:
            continue
        frame = pd.DataFrame()
        frame["token_owner"] = frame_column(data, "token_owner")
        frame["promotion_id"] = frame_column(data, "promotion_id").where(frame_column(data, "promotion_id").str.strip() != "", frame_column(data, "id"))
        frame["promotion_name"] = frame_column(data, "name")
        frame["promotion_type"] = frame_column(data, "type").str.lower()
        frame["promotion_start_ts"] = frame_column(data, "startDateTime")
        frame["promotion_end_ts"] = frame_column(data, "endDateTime")
        frame["fetched_at"] = frame_column(data, "fetched_at")
        frame["in_promo_action_total"] = pd.to_numeric(frame_column(data, "inPromoActionTotal"), errors="coerce")
        frame["in_promo_action_leftovers"] = pd.to_numeric(frame_column(data, "inPromoActionLeftovers"), errors="coerce")
        frame["not_in_promo_action_total"] = pd.to_numeric(frame_column(data, "notInPromoActionTotal"), errors="coerce")
        frame["participation_percentage"] = pd.to_numeric(frame_column(data, "participationPercentage"), errors="coerce")
        frames.append(frame)
    if not frames:
        result = pd.DataFrame()
        write_csv(output_dir / "silver_promo_calendar_day.csv", result)
        return result
    data = pd.concat(frames, ignore_index=True)
    data["promotion_id"] = data["promotion_id"].map(clean_id)
    data = data[data["promotion_id"] != ""].copy()
    data["fetched_dt"] = parse_msk_naive_series(data["fetched_at"], default_tz)
    data["start_dt"] = parse_msk_naive_series(data["promotion_start_ts"], default_tz)
    data["end_dt"] = parse_msk_naive_series(data["promotion_end_ts"], default_tz)
    data["wb_date"] = parse_wb_date_series(data["fetched_at"], default_tz)
    data["promotion_start_date_msk"] = data["start_dt"].dt.date.astype("string")
    data["promotion_end_date_msk"] = data["end_dt"].dt.date.astype("string")
    data["promo_active_at_fetch"] = ((data["fetched_dt"] >= data["start_dt"]) & (data["fetched_dt"] <= data["end_dt"])).astype(int)
    data["auto_promo_active_flag"] = ((data["promotion_type"] == "auto") & (data["promo_active_at_fetch"] > 0)).astype(int)
    data["auto_promo_started_today_flag"] = ((data["promotion_type"] == "auto") & (data["promotion_start_date_msk"] == data["wb_date"])).astype(int)
    data = data.sort_values(["token_owner", "promotion_id", "fetched_at"]).drop_duplicates(["token_owner", "promotion_id", "wb_date"], keep="last")
    keep = [
        "token_owner", "wb_date", "promotion_id", "promotion_name", "promotion_type", "promotion_start_ts", "promotion_end_ts",
        "promotion_start_date_msk", "promotion_end_date_msk",
        "promo_active_at_fetch", "auto_promo_active_flag", "auto_promo_started_today_flag", "in_promo_action_total", "in_promo_action_leftovers",
        "not_in_promo_action_total", "participation_percentage",
    ]
    result = data[[col for col in keep if col in data.columns]].copy()
    result = add_silver_metadata(result, run_id, snapshot_ts, "silver.promo_calendar_day")
    write_csv(output_dir / "silver_promo_calendar_day.csv", result)
    return result


def build_silver_price_sku_day(
    bronze_dir: Path,
    output_dir: Path,
    run_id: str,
    snapshot_ts: str,
    default_tz: ZoneInfo,
    silver_serp: pd.DataFrame,
    promo_calendar_day: pd.DataFrame,
    manual_actions: pd.DataFrame,
) -> pd.DataFrame:
    rows = []
    if not silver_serp.empty:
        serp = silver_serp.copy()
        serp["token_owner"] = ""
        for col in ["price_snapshot_min", "price_snapshot_avg", "price_snapshot_max", "discount_percent_max"]:
            if col in serp.columns:
                serp[col] = pd.to_numeric(serp[col], errors="coerce")
        grouped = serp.groupby(["token_owner", "nm_id", "wb_date"], dropna=False).agg(
            price_serp_min=("price_snapshot_min", "min"),
            price_serp_avg=("price_snapshot_avg", "mean"),
            price_serp_max=("price_snapshot_max", "max"),
            discount_percent_max=("discount_percent_max", "max"),
        ).reset_index()
        rows.extend(grouped.to_dict(orient="records"))
    cards = read_all(bronze_dir, "card_products.csv")
    if not cards.empty:
        cards["nm_id"] = (cards["nm_id"] if "nm_id" in cards.columns else frame_column(cards, "requested_nm")).map(clean_id)
        cards["token_owner"] = ""
        cards["wb_date"] = parse_wb_date_series(cards.get("snapshot_ts", pd.Series("", index=cards.index)), default_tz)
        cards["price_rub_num"] = pd.to_numeric(frame_column(cards, "price_rub"), errors="coerce")
        card_group = cards[cards["nm_id"] != ""].groupby(["token_owner", "nm_id", "wb_date"], dropna=False).agg(price_card_avg=("price_rub_num", "mean")).reset_index()
        rows.extend(card_group.to_dict(orient="records"))
    official_prices = read_all(bronze_dir, "wb_prices_goods_filter_*.csv")
    if not official_prices.empty:
        official_prices["nm_id"] = frame_column(official_prices, "nmID").map(clean_id)
        official_prices["token_owner"] = frame_column(official_prices, "token_owner")
        official_prices["wb_date"] = parse_wb_date_series(frame_column(official_prices, "fetched_at"), default_tz)
        official_prices["price_snapshot_ts"] = frame_column(official_prices, "fetched_at")
        official_prices["price_snapshot_dt"] = parse_msk_naive_series(official_prices["price_snapshot_ts"], default_tz)
        official_prices["price_official"] = pd.to_numeric(frame_column(official_prices, "size_price"), errors="coerce")
        official_prices["discounted_price_official"] = pd.to_numeric(frame_column(official_prices, "size_discountedPrice"), errors="coerce")
        official_prices["club_discounted_price"] = pd.to_numeric(frame_column(official_prices, "size_clubDiscountedPrice"), errors="coerce")
        official_prices["discount_official"] = pd.to_numeric(frame_column(official_prices, "discount"), errors="coerce")
        official_prices["club_discount_official"] = pd.to_numeric(frame_column(official_prices, "clubDiscount"), errors="coerce")
        official_prices = official_prices[official_prices["nm_id"] != ""].copy()
        if not official_prices.empty:
            official_prices = official_prices.sort_values(["token_owner", "nm_id", "wb_date", "price_snapshot_dt", "price_snapshot_ts"])
            official_group = official_prices.groupby(["token_owner", "nm_id", "wb_date"], dropna=False).agg(
                price_snapshot_first_ts=("price_snapshot_ts", "first"),
                price_snapshot_latest_ts=("price_snapshot_ts", "last"),
                price_snapshot_count=("price_snapshot_ts", "nunique"),
                price_official=("price_official", "last"),
                price_official_first=("price_official", "first"),
                price_official_latest=("price_official", "last"),
                discounted_price_official=("discounted_price_official", "last"),
                discounted_price_official_first=("discounted_price_official", "first"),
                discounted_price_official_latest=("discounted_price_official", "last"),
                club_discounted_price=("club_discounted_price", "last"),
                club_discounted_price_first=("club_discounted_price", "first"),
                club_discounted_price_latest=("club_discounted_price", "last"),
                discount_official=("discount_official", "last"),
                discount_official_first=("discount_official", "first"),
                discount_official_latest=("discount_official", "last"),
                club_discount_official=("club_discount_official", "last"),
                club_discount_official_first=("club_discount_official", "first"),
                club_discount_official_latest=("club_discount_official", "last"),
                vendorCode=("vendorCode", lambda s: next((clean_text(v) for v in s if clean_text(v)), "")),
                currencyIsoCode4217=("currencyIsoCode4217", lambda s: next((clean_text(v) for v in s if clean_text(v)), "")),
            ).reset_index()
            official_group["price_official_delta"] = official_group["price_official_latest"] - official_group["price_official_first"]
            official_group["discounted_price_official_delta"] = official_group["discounted_price_official_latest"] - official_group["discounted_price_official_first"]
            official_group["discount_official_delta"] = official_group["discount_official_latest"] - official_group["discount_official_first"]
            official_group["club_discount_official_delta"] = official_group["club_discount_official_latest"] - official_group["club_discount_official_first"]
            rows.extend(official_group.to_dict(orient="records"))
    result = pd.DataFrame(rows)
    if not result.empty:
        result["token_owner"] = frame_column(result, "token_owner")
        public_prices = result[result["token_owner"].astype(str).str.strip().eq("")].copy()
        public_cols = ["nm_id", "wb_date", "price_serp_min", "price_serp_avg", "price_serp_max", "discount_percent_max", "price_card_avg"]
        public_prices = public_prices[[col for col in public_cols if col in public_prices.columns]].drop_duplicates(["nm_id", "wb_date"]) if not public_prices.empty else pd.DataFrame()
        result = result.groupby(["token_owner", "nm_id", "wb_date"], dropna=False).first().reset_index()
        if not public_prices.empty:
            result = result.merge(public_prices, on=["nm_id", "wb_date"], how="left", suffixes=("", "_public"))
            for col in ["price_serp_min", "price_serp_avg", "price_serp_max", "discount_percent_max", "price_card_avg"]:
                public_col = f"{col}_public"
                if public_col in result.columns:
                    if col in result.columns:
                        result[col] = result[col].where(result[col].notna() & (result[col].astype(str) != ""), result[public_col])
                    else:
                        result[col] = result[public_col]
                    result = result.drop(columns=[public_col])
        if not promo_calendar_day.empty:
            calendar = promo_calendar_day.copy()
            calendar["auto_promo_active_flag"] = pd.to_numeric(frame_column(calendar, "auto_promo_active_flag"), errors="coerce").fillna(0)
            calendar["auto_promo_started_today_flag"] = pd.to_numeric(frame_column(calendar, "auto_promo_started_today_flag"), errors="coerce").fillna(0)
            calendar_auto = calendar[calendar["auto_promo_active_flag"] > 0].copy()
            calendar_auto_started = calendar[calendar["auto_promo_started_today_flag"] > 0].copy()
            calendar["token_owner"] = frame_column(calendar, "token_owner")
            calendar_day = calendar.groupby(["token_owner", "wb_date"], dropna=False).agg(
                auto_promo_active_flag=("auto_promo_active_flag", "max"),
                auto_promo_started_today_flag=("auto_promo_started_today_flag", "max"),
            ).reset_index()
            auto_ids = calendar_auto.groupby(["token_owner", "wb_date"], dropna=False).agg(
                active_auto_promotion_ids=("promotion_id", lambda s: "|".join(sorted(set(clean_id(v) for v in s if clean_id(v))))),
            ).reset_index()
            auto_started_ids = calendar_auto_started.groupby(["token_owner", "wb_date"], dropna=False).agg(
                started_auto_promotion_ids=("promotion_id", lambda s: "|".join(sorted(set(clean_id(v) for v in s if clean_id(v))))),
            ).reset_index()
            calendar_day = calendar_day.merge(auto_ids, on=["token_owner", "wb_date"], how="left")
            calendar_day = calendar_day.merge(auto_started_ids, on=["token_owner", "wb_date"], how="left")
            result = result.merge(calendar_day, on=["token_owner", "wb_date"], how="left")
        if not manual_actions.empty and "action_type" in manual_actions.columns:
            actions = manual_actions[manual_actions["action_type"].isin(["price_change", "promo_join", "promo_exit"])].copy()
            if not actions.empty:
                actions["nm_id"] = frame_column(actions, "nm_id").map(clean_id)
                actions["wb_date"] = pd.to_datetime(frame_column(actions, "action_ts"), errors="coerce").dt.date.astype(str)
                action_day = actions.groupby(["nm_id", "wb_date"], dropna=False).agg(
                    manual_price_action_flag=("action_type", lambda s: int(any(clean_text(v) == "price_change" for v in s))),
                    manual_promo_action_flag=("action_type", lambda s: int(any(clean_text(v) in {"promo_join", "promo_exit"} for v in s))),
                    manual_price_action_types=("action_type", lambda s: "|".join(sorted(set(clean_text(v) for v in s if clean_text(v))))),
                ).reset_index()
                result = result.merge(action_day, on=["nm_id", "wb_date"], how="left")
        for col in ["auto_promo_active_flag", "auto_promo_started_today_flag", "manual_price_action_flag", "manual_promo_action_flag"]:
            if col not in result.columns:
                result[col] = 0
            result[col] = pd.to_numeric(result[col], errors="coerce").fillna(0).astype(int)
        result["official_price_change_flag"] = (
            pd.to_numeric(result.get("price_official_delta"), errors="coerce").fillna(0).ne(0)
            | pd.to_numeric(result.get("discount_official_delta"), errors="coerce").fillna(0).ne(0)
            | pd.to_numeric(result.get("club_discount_official_delta"), errors="coerce").fillna(0).ne(0)
        ).astype(int)
        result["price_change_source"] = "no_change"
        changed = result["official_price_change_flag"] > 0
        result.loc[changed, "price_change_source"] = "unknown_price_change"
        result.loc[changed & (result["manual_price_action_flag"] > 0), "price_change_source"] = "manual_price_change"
        auto_near_price_change = (result["auto_promo_active_flag"] > 0) | (result["auto_promo_started_today_flag"] > 0)
        result.loc[changed & (result["manual_price_action_flag"] == 0) & auto_near_price_change, "price_change_source"] = "inferred_wb_auto_promo"
        result["price_confidence"] = "medium"
        result.loc[result["official_price_change_flag"] == 0, "price_confidence"] = "high"
        result.loc[changed & (result["price_change_source"] == "unknown_price_change"), "price_confidence"] = "low"
        result.loc[changed & (result["price_change_source"] == "inferred_wb_auto_promo"), "price_confidence"] = "medium"
        result.loc[changed & (result["manual_price_action_flag"] > 0), "price_confidence"] = "high"
        result = add_silver_metadata(result, run_id, snapshot_ts, "silver.price_sku_day")
    write_csv(output_dir / "silver_price_sku_day.csv", result)
    return result


def build_silver_region_sales_day(bronze_dir: Path, output_dir: Path, run_id: str, snapshot_ts: str, default_tz: ZoneInfo) -> pd.DataFrame:
    frames = []
    region_sale = read_all(bronze_dir, "wb_region_sale_report_*.csv")
    if not region_sale.empty:
        frame = pd.DataFrame()
        frame["token_owner"] = frame_column(region_sale, "token_owner")
        frame["event_date"] = pd.to_datetime(frame_column(region_sale, "request_date_to"), errors="coerce").dt.date.astype("string")
        frame["report_date_from"] = frame_column(region_sale, "request_date_from")
        frame["report_date_to"] = frame_column(region_sale, "request_date_to")
        frame["nm_id"] = frame_column(region_sale, "nmID").map(clean_id)
        frame["regionName"] = frame_column(region_sale, "regionName")
        frame["oblastOkrugName"] = frame_column(region_sale, "foName")
        frame["countryName"] = frame_column(region_sale, "countryName")
        frame["cityName"] = frame_column(region_sale, "cityName")
        frame["vendorCode"] = frame_column(region_sale, "sa")
        frame["region_sale_qty"] = pd.to_numeric(frame_column(region_sale, "saleItemInvoiceQty"), errors="coerce").fillna(0)
        frame["region_sale_invoice_cost_price"] = pd.to_numeric(frame_column(region_sale, "saleInvoiceCostPrice"), errors="coerce").fillna(0)
        frame["region_sale_invoice_cost_price_perc"] = pd.to_numeric(frame_column(region_sale, "saleInvoiceCostPricePerc"), errors="coerce")
        frames.append(
            frame[
                [
                    "event_date",
                    "token_owner",
                    "report_date_from",
                    "report_date_to",
                    "nm_id",
                    "regionName",
                    "oblastOkrugName",
                    "countryName",
                    "cityName",
                    "vendorCode",
                    "region_sale_qty",
                    "region_sale_invoice_cost_price",
                    "region_sale_invoice_cost_price_perc",
                ]
            ]
        )
    for name, date_col, qty_name in [
        ("wb_supplier_orders_*.csv", "date", "orders_qty"),
        ("wb_supplier_sales_*.csv", "date", "sales_qty"),
    ]:
        frame = read_all(bronze_dir, name)
        if frame.empty:
            continue
        frame["event_date"] = parse_wb_date_series(frame.get(date_col, pd.Series("", index=frame.index)), default_tz)
        frame["token_owner"] = frame_column(frame, "token_owner")
        frame["nm_id"] = frame_column(frame, "nmId").map(clean_id)
        frame["regionName"] = frame_column(frame, "regionName")
        frame["oblastOkrugName"] = frame_column(frame, "oblastOkrugName")
        frame[qty_name] = 1
        frames.append(frame[["event_date", "token_owner", "nm_id", "regionName", "oblastOkrugName", qty_name]])
    if not frames:
        result = pd.DataFrame()
        write_csv(output_dir / "silver_region_sales_day.csv", result)
        return result
    data = pd.concat(frames, ignore_index=True).fillna(0)
    for col in ["orders_qty", "sales_qty"]:
        if col not in data.columns:
            data[col] = 0
        data[col] = pd.to_numeric(data[col], errors="coerce").fillna(0)
    for col in ["region_sale_qty", "region_sale_invoice_cost_price", "region_sale_invoice_cost_price_perc"]:
        if col not in data.columns:
            data[col] = 0
        data[col] = pd.to_numeric(data[col], errors="coerce").fillna(0)
    for col in ["report_date_from", "report_date_to", "countryName", "cityName", "vendorCode"]:
        if col not in data.columns:
            data[col] = ""
    result = (
        data.groupby(["event_date", "token_owner", "nm_id", "regionName", "oblastOkrugName", "countryName", "cityName"], dropna=False)
        .agg(
            orders_qty=("orders_qty", "sum"),
            sales_qty=("sales_qty", "sum"),
            region_sale_qty=("region_sale_qty", "sum"),
            region_sale_invoice_cost_price=("region_sale_invoice_cost_price", "sum"),
            region_sale_invoice_cost_price_perc=("region_sale_invoice_cost_price_perc", "max"),
            report_date_from=("report_date_from", "first"),
            report_date_to=("report_date_to", "first"),
            vendorCode=("vendorCode", "first"),
        )
        .reset_index()
        .rename(columns={"event_date": "wb_date"})
    )
    result = add_silver_metadata(result, run_id, snapshot_ts, "silver.region_sales_day")
    write_csv(output_dir / "silver_region_sales_day.csv", result)
    return result


def build_identity(bronze_dir: Path, output_dir: Path, sku_map: pd.DataFrame | None = None) -> pd.DataFrame:
    identity_dir = output_dir / "sku_identity"
    csv_paths = sorted(bronze_dir.rglob("*.csv"))
    run_id = sku_identity.new_run_id("silver_sku_identity")
    snapshot_ts = datetime.now().isoformat(timespec="seconds")
    nm_profiles = sku_identity.collect_nm_profiles(csv_paths)
    records: dict[str, dict] = {}
    public_options_by_nm, public_flags_by_nm = sku_identity.add_public_sources(records, nm_profiles, csv_paths)
    sku_identity.add_content_sources(records, nm_profiles, csv_paths)
    sku_identity.add_friend_sources(records, nm_profiles, public_options_by_nm, public_flags_by_nm, csv_paths)
    rows = sku_identity.serialize_records(records, run_id, snapshot_ts)
    frame = pd.DataFrame(rows)
    if sku_map is not None and not sku_map.empty and not frame.empty:
        frame["nm_id"] = frame["nm_id"].map(clean_id)
        frame = enrich_sku_map(frame, sku_map)
        rows = frame.to_dict(orient="records")
    sku_identity.write_csv(identity_dir / "dim_sku_identity.csv", rows)
    sku_identity.write_json(
        identity_dir / "run_manifest.json",
        {
            "run_id": run_id,
            "snapshot_ts": snapshot_ts,
            "bronze_dir": str(bronze_dir.resolve()),
            "output_dir": str(identity_dir.resolve()),
            "source_csv_files": len(csv_paths),
            "nm_profiles": len(nm_profiles),
            "dim_sku_identity_rows": len(rows),
            "rows_with_friend_finance": sum(1 for row in rows if row["has_friend_finance"]),
            "rows_with_friend_orders": sum(1 for row in rows if row["has_friend_orders"]),
            "rows_with_friend_sales": sum(1 for row in rows if row["has_friend_sales"]),
            "rows_with_public_card_json": sum(1 for row in rows if row["has_public_card_json"]),
            "rows_high_confidence": sum(1 for row in rows if row["identity_confidence"] == "high"),
            "rows_medium_confidence": sum(1 for row in rows if row["identity_confidence"] == "medium"),
            "rows_low_confidence": sum(1 for row in rows if row["identity_confidence"] == "low"),
        },
    )
    return frame


def main() -> None:
    args = parse_args()
    bronze_dir = Path(args.bronze_dir)
    if not bronze_dir.exists():
        raise SystemExit(f"Bronze dir not found: {bronze_dir}")
    output_dir = Path(args.output_dir) if args.output_dir else Path("output") / "silver_full" / f"run_{now_stamp()}"
    output_dir.mkdir(parents=True, exist_ok=True)
    default_tz = ZoneInfo(args.local_timezone)
    run_id = new_run_id("silver_layer")
    snapshot_ts = datetime.now().isoformat(timespec="seconds")

    print("Building silver_query_frequency...")
    silver_query_frequency = build_silver_query_frequency(bronze_dir, output_dir, run_id, snapshot_ts)
    print("Building silver_unit_costs...")
    silver_unit_costs = build_silver_unit_costs(bronze_dir, output_dir, run_id, snapshot_ts)
    print("Building silver_sku_map...")
    silver_sku_map = build_silver_sku_map(bronze_dir, output_dir, run_id, snapshot_ts)
    print("Building silver_manual_actions...")
    silver_manual_actions = build_silver_manual_actions(bronze_dir, output_dir, run_id, snapshot_ts, default_tz)
    print("Building silver_content_cards...")
    silver_content_cards = build_silver_content_cards(bronze_dir, output_dir, run_id, snapshot_ts)
    print("Building silver_content_card_sizes...")
    silver_content_card_sizes = build_silver_content_card_sizes(bronze_dir, output_dir, run_id, snapshot_ts)
    print("Building silver_content_card_skus...")
    silver_content_card_skus = build_silver_content_card_skus(bronze_dir, output_dir, run_id, snapshot_ts)
    print("Building silver_content_card_tags...")
    silver_content_card_tags = build_silver_content_card_tags(bronze_dir, output_dir, run_id, snapshot_ts)
    print("Building silver_content_card_characteristics...")
    silver_content_card_characteristics = build_silver_content_card_characteristics(bronze_dir, output_dir, run_id, snapshot_ts)
    print("Building dim_sku_identity...")
    dim_identity = build_identity(bronze_dir, output_dir, silver_sku_map)
    print("Building dim_time...")
    dim_time = build_dim_time(bronze_dir, output_dir, run_id, snapshot_ts, default_tz)
    print("Building dim_query...")
    dim_query = build_dim_query(bronze_dir, output_dir, run_id, snapshot_ts)
    print("Building silver_serp_products...")
    silver_serp = build_silver_serp(bronze_dir, output_dir, run_id, snapshot_ts, default_tz, silver_query_frequency)
    print("Building silver_sku_attributes...")
    sku_attributes = build_sku_attributes(bronze_dir, output_dir, run_id, snapshot_ts, silver_serp)
    print("Building silver_sku_map_inferred...")
    silver_sku_map_inferred = build_silver_sku_map_inferred(output_dir, run_id, snapshot_ts, sku_attributes)
    print("Building silver_sku_review_snapshots...")
    sku_review_snapshots = build_sku_review_snapshots(bronze_dir, output_dir, run_id, snapshot_ts, default_tz)
    print("Building silver_friend_sales_asof...")
    friend_sales_asof = build_friend_sales_asof(bronze_dir, output_dir, run_id, snapshot_ts, default_tz, silver_serp, dim_identity)
    print("Building silver_friend_orders_asof...")
    friend_orders_asof = build_friend_orders_asof(bronze_dir, output_dir, run_id, snapshot_ts, default_tz, silver_serp, dim_identity)
    print("Building silver_ad_nm_day...")
    silver_ad_nm_day = build_silver_ad_nm_day(bronze_dir, output_dir, run_id, snapshot_ts)
    print("Building silver_ad_query_day...")
    silver_ad_query_day = build_silver_ad_query_day(bronze_dir, output_dir, run_id, snapshot_ts)
    print("Building silver_promo_sku_day...")
    silver_promo_sku_day = build_silver_promo_sku_day(bronze_dir, output_dir, run_id, snapshot_ts, default_tz, silver_manual_actions)
    print("Building silver_promo_calendar_day...")
    silver_promo_calendar_day = build_silver_promo_calendar_day(bronze_dir, output_dir, run_id, snapshot_ts, default_tz)
    print("Building silver_price_sku_day...")
    silver_price_sku_day = build_silver_price_sku_day(bronze_dir, output_dir, run_id, snapshot_ts, default_tz, silver_serp, silver_promo_calendar_day, silver_manual_actions)
    print("Building silver_region_sales_day...")
    silver_region_sales_day = build_silver_region_sales_day(bronze_dir, output_dir, run_id, snapshot_ts, default_tz)

    manifest = {
        "run_id": run_id,
        "snapshot_ts": snapshot_ts,
        "bronze_dir": str(bronze_dir.resolve()),
        "output_dir": str(output_dir.resolve()),
        "tables": {
            "silver_query_frequency.csv": len(silver_query_frequency),
            "silver_unit_costs.csv": len(silver_unit_costs),
            "silver_sku_map.csv": len(silver_sku_map),
            "silver_manual_actions.csv": len(silver_manual_actions),
            "silver_content_cards.csv": len(silver_content_cards),
            "silver_content_card_sizes.csv": len(silver_content_card_sizes),
            "silver_content_card_skus.csv": len(silver_content_card_skus),
            "silver_content_card_tags.csv": len(silver_content_card_tags),
            "silver_content_card_characteristics.csv": len(silver_content_card_characteristics),
            "sku_identity/dim_sku_identity.csv": len(dim_identity),
            "dim_time.csv": len(dim_time),
            "dim_query.csv": len(dim_query),
            "silver_serp_products.csv": len(silver_serp),
            "silver_sku_attributes.csv": len(sku_attributes),
            "silver_sku_map_inferred.csv": len(silver_sku_map_inferred),
            "silver_sku_review_snapshots.csv": len(sku_review_snapshots),
            "silver_friend_sales_asof.csv": len(friend_sales_asof),
            "silver_friend_orders_asof.csv": len(friend_orders_asof),
            "silver_ad_nm_day.csv": len(silver_ad_nm_day),
            "silver_ad_query_day.csv": len(silver_ad_query_day),
            "silver_promo_sku_day.csv": len(silver_promo_sku_day),
            "silver_promo_calendar_day.csv": len(silver_promo_calendar_day),
            "silver_price_sku_day.csv": len(silver_price_sku_day),
            "silver_region_sales_day.csv": len(silver_region_sales_day),
        },
    }
    write_json(output_dir / "run_manifest.json", manifest)
    print("=" * 80)
    print(f"Done: {output_dir.resolve()}")
    for table, rows in manifest["tables"].items():
        print(f"{rows:>10}  {table}")


if __name__ == "__main__":
    main()
