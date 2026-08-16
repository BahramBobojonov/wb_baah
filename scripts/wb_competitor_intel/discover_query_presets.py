from __future__ import annotations

import argparse
import csv
import json
import math
import re
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd
import requests

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from run_wb_competitor_intel import build_search_url, parse_curl_template, search_metadata, search_total


DEFAULT_DEST = "-1257786"

MATERIAL_TOKENS = [
    "лен",
    "лён",
    "вуаль",
    "органза",
    "сетка",
    "жаккард",
    "бархат",
    "рогожка",
    "блэкаут",
    "blackout",
    "дождик",
    "мрамор",
]
ROOM_TOKENS = [
    "кухн",
    "гостин",
    "зал",
    "спальн",
    "детск",
    "балкон",
    "лоджи",
]
MOUNT_TOKENS = [
    "лент",
    "люверс",
    "крюч",
    "липуч",
    "кулиск",
    "магнит",
]
COMMERCIAL_TOKENS = [
    "готов",
    "комплект",
    "купить",
    "набор",
    "2 шт",
    "пара",
]

INTENT_LIMIT_DEFAULTS = {
    "material_room_size": 25,
    "material_size": 30,
    "room_size": 30,
    "size": 35,
    "material_room": 20,
    "material": 25,
    "room": 20,
    "mounting": 15,
    "general": 15,
    "other": 10,
}

INTENT_WEIGHTS = {
    "material_room_size": 1.55,
    "material_size": 1.45,
    "room_size": 1.3,
    "size": 1.2,
    "material_room": 1.25,
    "material": 1.1,
    "room": 1.0,
    "mounting": 0.95,
    "general": 0.75,
    "other": 0.6,
}


def now_stamp() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S")


def new_run_id(prefix: str) -> str:
    return f"{prefix}_{now_stamp()}_{uuid.uuid4().hex[:8]}"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Discover WB search presets for raw query-frequency rows and select canonical "
            "normquery_main values for heavy public parsing."
        )
    )
    parser.add_argument("--xlsx-file", default="", help="Quarter WB query Excel. If empty, the largest WB .xlsx in --input-dir is used.")
    parser.add_argument("--input-dir", default=str(SCRIPT_DIR / "input"), help="Directory with WB query Excel files.")
    parser.add_argument("--curl-file", required=True, help="DevTools curl file for WB search endpoint.")
    parser.add_argument("--output-dir", default="", help="Output directory. Default: output/query_presets/run_<stamp>.")
    parser.add_argument("--dest", default=DEFAULT_DEST, help="Dest used for lightweight preset discovery.")
    parser.add_argument("--workers", type=int, default=8, help="Parallel HTTP workers.")
    parser.add_argument("--max-raw-queries", type=int, default=0, help="Limit raw queries for testing. 0 means all.")
    parser.add_argument("--min-query-count", type=float, default=50, help="Minimum summed quarter query_count to select a preset.")
    parser.add_argument("--max-selected-presets", type=int, default=160, help="Maximum presets selected for heavy parsing.")
    parser.add_argument("--focus-term", action="append", default=[], help="Always keep presets containing this term. Can be repeated.")
    parser.add_argument("--include-mergers", action="store_true", help="Allow catalog_type=merger groups without numeric preset_id to be selected.")
    parser.add_argument("--request-sleep", type=float, default=0.0, help="Small sleep after each request in a worker.")
    return parser.parse_args()


def to_num(value: Any, default: float = 0.0) -> float:
    if value is None or value == "":
        return default
    if isinstance(value, (int, float)):
        if isinstance(value, float) and math.isnan(value):
            return default
        return float(value)
    text = str(value).replace("\u00a0", "").replace(" ", "").replace(",", ".").strip()
    try:
        return float(text)
    except ValueError:
        return default


def normalize_query(value: Any) -> str:
    text = str(value or "").lower().replace("ё", "е")
    text = text.replace("×", "x").replace("х", "x")
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def safe_filename(text: str) -> str:
    value = normalize_query(text)
    value = re.sub(r"[^\w]+", "_", value, flags=re.UNICODE)
    value = re.sub(r"_+", "_", value).strip("_")
    return value or "value"


def choose_excel_file(args: argparse.Namespace) -> Path:
    if args.xlsx_file:
        path = Path(args.xlsx_file)
        if not path.exists():
            raise SystemExit(f"Excel file not found: {path}")
        return path
    input_dir = Path(args.input_dir)
    files = [path for path in input_dir.glob("*.xlsx") if not path.name.startswith("~$")]
    if not files:
        raise SystemExit(f"No .xlsx files found in {input_dir}")
    wb_files = [path for path in files if "WB" in path.name or "wb" in path.name.lower()]
    return max(wb_files or files, key=lambda path: path.stat().st_size)


def read_query_excel(path: Path, max_raw_queries: int = 0) -> pd.DataFrame:
    try:
        frame = pd.read_excel(path, sheet_name="Детальная информация")
    except Exception:
        frame = pd.read_excel(path, sheet_name=1)
    if frame.empty:
        return pd.DataFrame()
    columns = list(frame.columns)
    rename = {
        columns[0]: "query",
    }
    if len(columns) > 1:
        rename[columns[1]] = "query_count"
    if len(columns) > 2:
        rename[columns[2]] = "query_count_prev"
    if len(columns) > 3:
        rename[columns[3]] = "avg_queries_per_day"
    if len(columns) > 4:
        rename[columns[4]] = "avg_queries_per_day_prev"
    if len(columns) > 5:
        rename[columns[5]] = "top_order_subject"
    frame = frame.rename(columns=rename)
    for col in ["query_count", "query_count_prev", "avg_queries_per_day", "avg_queries_per_day_prev"]:
        if col not in frame.columns:
            frame[col] = 0
        frame[col] = frame[col].map(to_num)
    if "top_order_subject" not in frame.columns:
        frame["top_order_subject"] = ""
    frame["query"] = frame["query"].astype(str).str.strip()
    frame = frame[frame["query"] != ""].copy()
    frame = frame.drop_duplicates("query", keep="first").reset_index(drop=True)
    if max_raw_queries and max_raw_queries > 0:
        frame = frame.head(max_raw_queries).copy()
    return frame


def preset_from_catalog_value(value: Any) -> str:
    text = str(value or "")
    match = re.search(r"preset=(\d+)", text)
    return match.group(1) if match else ""


def first_token(norm: str, tokens: list[str]) -> str:
    for token in tokens:
        if token in norm:
            return token
    return ""


def first_material_token(norm: str) -> str:
    text = normalize_query(norm)
    if re.search(r"(?<![a-zа-яё])л[её]н(?![a-zа-яё])", text):
        return "лен"
    if re.search(r"(?<![a-zа-яё])льн[а-яё]*(?![a-zа-яё])", text):
        return "лен"
    for token in MATERIAL_TOKENS:
        if token in {"лен", "лён"}:
            continue
        if token in text:
            return token
    return ""


def extract_size(norm: str) -> tuple[str, str]:
    text = normalize_query(norm)
    patterns = [
        r"(?<!\d)(\d{2,4})\s*(?:x|\*|/)\s*(\d{2,4})(?!\d)",
        r"(?<!\d)(\d{2,4})\s+на\s+(\d{2,4})(?!\d)",
    ]
    for pattern in patterns:
        match = re.search(pattern, text)
        if match:
            return match.group(1), match.group(2)
    return "", ""


def classify_query(text: str) -> dict[str, Any]:
    norm = normalize_query(text)
    width, height = extract_size(norm)
    material = first_material_token(norm)
    room = first_token(norm, ROOM_TOKENS)
    mount = first_token(norm, MOUNT_TOKENS)
    commercial = first_token(norm, COMMERCIAL_TOKENS)
    has_size = bool(width and height)
    if has_size and material and room:
        intent = "material_room_size"
    elif has_size and material:
        intent = "material_size"
    elif has_size and room:
        intent = "room_size"
    elif has_size:
        intent = "size"
    elif material and room:
        intent = "material_room"
    elif material:
        intent = "material"
    elif room:
        intent = "room"
    elif mount:
        intent = "mounting"
    elif "тюль" in norm:
        intent = "general"
    else:
        intent = "other"
    score = 0.2
    score += 0.3 if has_size else 0
    score += 0.22 if material else 0
    score += 0.16 if room else 0
    score += 0.08 if mount else 0
    score += 0.12 if commercial else 0
    return {
        "intent_type": intent,
        "has_size": int(has_size),
        "width_from_query": width,
        "height_from_query": height,
        "material_token": material,
        "room_token": room,
        "mount_token": mount,
        "commercial_token": commercial,
        "commercial_score": round(min(score, 1.0), 3),
    }


def write_csv(path: Path, rows: list[dict[str, Any]], fieldnames: list[str] | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if fieldnames is None:
        fieldnames = []
        seen = set()
        for row in rows:
            for key in row:
                if key not in seen:
                    seen.add(key)
                    fieldnames.append(key)
    with path.open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.DictWriter(file, fieldnames=fieldnames, delimiter=";")
        writer.writeheader()
        writer.writerows(rows)


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


def build_group_key(row: dict[str, Any]) -> str:
    preset_id = str(row.get("preset_id") or "").strip()
    if preset_id:
        return f"preset::{preset_id}"
    return "fallback::" + "::".join(
        str(row.get(key) or "").strip()
        for key in ["catalog_type", "catalog_value", "normquery"]
    )


def discover_presets(args: argparse.Namespace, queries: pd.DataFrame) -> list[dict[str, Any]]:
    curl_url, curl_headers, cookies = parse_curl_template(Path(args.curl_file))
    base_headers = dict(curl_headers)
    base_headers.pop("cookie", None)
    base_headers.pop("accept-encoding", None)
    base_headers.setdefault("x-requested-with", "XMLHttpRequest")
    base_headers.setdefault("x-userid", "0")
    base_headers.setdefault("accept", "application/json,*/*")
    base_headers.setdefault(
        "user-agent",
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/148.0.0.0 Safari/537.36",
    )
    thread_local = threading.local()

    def session() -> requests.Session:
        current = getattr(thread_local, "session", None)
        if current is None:
            current = requests.Session()
            current.cookies.update(cookies)
            thread_local.session = current
        return current

    def fetch_one(item) -> dict[str, Any]:
        index, row = item
        query = str(row["query"]).strip()
        url = build_search_url(curl_url, query=query, page=1, dest=args.dest, resultset="filters")
        last_error = ""
        for attempt in range(1, 4):
            try:
                response = session().get(url, headers=base_headers, timeout=30)
                status = response.status_code
                if status == 200:
                    data = response.json()
                    metadata = search_metadata(data)
                    catalog_value = metadata.get("catalog_value", "")
                    preset_id = str(metadata.get("presetId") or "") or preset_from_catalog_value(catalog_value)
                    result = {
                        "source_row": index + 2,
                        "query": query,
                        "query_count": row.get("query_count", 0),
                        "query_count_prev": row.get("query_count_prev", 0),
                        "avg_queries_per_day": row.get("avg_queries_per_day", 0),
                        "avg_queries_per_day_prev": row.get("avg_queries_per_day_prev", 0),
                        "top_order_subject": row.get("top_order_subject", ""),
                        "dest": args.dest,
                        "status": status,
                        "preset_id": preset_id,
                        "normquery": metadata.get("normquery", ""),
                        "catalog_type": metadata.get("catalog_type", ""),
                        "catalog_value": catalog_value,
                        "total_catalog": search_total(data),
                        "error": "",
                    }
                    result["preset_group_key"] = build_group_key(result)
                    if args.request_sleep > 0:
                        time.sleep(args.request_sleep)
                    return result
                last_error = response.text[:500]
                if status in {429, 500, 502, 503, 504}:
                    time.sleep(1.5 * attempt)
                    continue
                break
            except Exception as exc:
                last_error = repr(exc)
                time.sleep(1.0 * attempt)
        result = {
            "source_row": index + 2,
            "query": query,
            "query_count": row.get("query_count", 0),
            "query_count_prev": row.get("query_count_prev", 0),
            "avg_queries_per_day": row.get("avg_queries_per_day", 0),
            "avg_queries_per_day_prev": row.get("avg_queries_per_day_prev", 0),
            "top_order_subject": row.get("top_order_subject", ""),
            "dest": args.dest,
            "status": 0,
            "preset_id": "",
            "normquery": "",
            "catalog_type": "",
            "catalog_value": "",
            "total_catalog": "",
            "error": last_error,
        }
        result["preset_group_key"] = build_group_key(result)
        return result

    results: list[dict[str, Any]] = []
    items = list(queries.iterrows())
    started = time.time()
    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as executor:
        futures = [executor.submit(fetch_one, item) for item in items]
        for count, future in enumerate(as_completed(futures), start=1):
            results.append(future.result())
            if count % 500 == 0 or count == len(futures):
                ok = sum(1 for row in results if row.get("status") == 200)
                print(
                    f"preset discovery {count}/{len(futures)} ok={ok} "
                    f"elapsed={time.time() - started:.1f}s",
                    flush=True,
                )
    results.sort(key=lambda row: int(row.get("source_row") or 0))
    return results


def top_values(rows: list[dict[str, Any]], key: str, n: int = 5) -> str:
    counts: dict[str, int] = {}
    for row in rows:
        value = str(row.get(key) or "").strip()
        if value:
            counts[value] = counts.get(value, 0) + 1
    return "|".join(f"{value}:{count}" for value, count in sorted(counts.items(), key=lambda item: (-item[1], item[0]))[:n])


def aggregate_groups(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        grouped.setdefault(str(row.get("preset_group_key") or ""), []).append(row)

    result = []
    for key, members in grouped.items():
        members_sorted = sorted(members, key=lambda row: (-to_num(row.get("query_count")), str(row.get("query"))))
        top = members_sorted[0]
        normquery_main = str(top.get("normquery") or "").strip() or str(top.get("query") or "").strip()
        intent = classify_query(normquery_main + " " + " ".join(str(row.get("query") or "") for row in members_sorted[:8]))
        query_count_sum = sum(to_num(row.get("query_count")) for row in members_sorted)
        avg_queries_per_day_sum = sum(to_num(row.get("avg_queries_per_day")) for row in members_sorted)
        row = {
            "preset_group_key": key,
            "preset_id": top.get("preset_id", ""),
            "normquery_main": normquery_main,
            "catalog_type": top.get("catalog_type", ""),
            "catalog_value": top.get("catalog_value", ""),
            "query_variants_count": len(members_sorted),
            "query_count_sum": round(query_count_sum, 2),
            "avg_queries_per_day_sum": round(avg_queries_per_day_sum, 2),
            "top_query": top.get("query", ""),
            "top_query_count": top.get("query_count", ""),
            "top_query_avg_per_day": top.get("avg_queries_per_day", ""),
            "total_catalog_top_query": top.get("total_catalog", ""),
            "queries": " | ".join(str(row.get("query") or "") for row in members_sorted),
            "top_subjects": top_values(members_sorted, "top_order_subject"),
            **intent,
        }
        intent_weight = INTENT_WEIGHTS.get(row["intent_type"], 0.6)
        row["intent_weight"] = intent_weight
        row["preparse_score"] = round(
            math.log1p(max(query_count_sum, 0)) * intent_weight * (0.7 + float(row["commercial_score"])) * (1 + min(len(members_sorted), 50) / 100),
            4,
        )
        result.append(row)
    result.sort(key=lambda row: (-to_num(row["query_count_sum"]), str(row["preset_group_key"])))
    return result


def focus_match(row: dict[str, Any], focus_terms: list[str]) -> bool:
    if not focus_terms:
        return False
    blob = normalize_query(" ".join(str(row.get(key) or "") for key in ["normquery_main", "top_query", "queries"]))
    for term in focus_terms:
        normalized = normalize_query(term)
        if not normalized:
            continue
        if " " in normalized:
            if normalized in blob:
                return True
            continue
        if re.search(rf"(?<![a-zа-яё]){re.escape(normalized)}(?![a-zа-яё])", blob):
            return True
    return False


def scaled_intent_limits(max_selected: int) -> dict[str, int]:
    defaults = dict(INTENT_LIMIT_DEFAULTS)
    total_default = sum(defaults.values())
    if max_selected <= 0 or max_selected >= total_default:
        return defaults

    raw = {intent: limit * max_selected / total_default for intent, limit in defaults.items()}
    limits = {intent: max(1, int(math.floor(value))) for intent, value in raw.items()}
    current = sum(limits.values())
    if current > max_selected:
        for intent in sorted(limits, key=lambda key: (raw[key] - math.floor(raw[key]), limits[key])):
            if current <= max_selected:
                break
            if limits[intent] > 1:
                limits[intent] -= 1
                current -= 1
    elif current < max_selected:
        for intent in sorted(limits, key=lambda key: raw[key] - math.floor(raw[key]), reverse=True):
            if current >= max_selected:
                break
            limits[intent] += 1
            current += 1
    return limits


def select_groups(args: argparse.Namespace, groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    eligible = []
    for row in groups:
        has_preset = bool(str(row.get("preset_id") or "").strip())
        if not has_preset and not args.include_mergers:
            continue
        if to_num(row.get("query_count_sum")) < args.min_query_count and not focus_match(row, args.focus_term):
            continue
        eligible.append(dict(row))

    selected: dict[str, dict[str, Any]] = {}

    def add(row: dict[str, Any], reason: str) -> None:
        key = str(row.get("preset_group_key") or "")
        current = selected.get(key)
        if current:
            current["selection_reason"] = current["selection_reason"] + "|" + reason
        else:
            item = dict(row)
            item["selection_reason"] = reason
            selected[key] = item

    for row in eligible:
        if focus_match(row, args.focus_term):
            add(row, "focus_term")

    by_intent: dict[str, list[dict[str, Any]]] = {}
    for row in eligible:
        by_intent.setdefault(str(row.get("intent_type") or "other"), []).append(row)
    intent_limits = scaled_intent_limits(args.max_selected_presets)
    for intent, rows in by_intent.items():
        limit = intent_limits.get(intent, intent_limits.get("other", 1))
        for row in sorted(rows, key=lambda item: (-to_num(item.get("preparse_score")), -to_num(item.get("query_count_sum"))))[:limit]:
            add(row, f"top_intent:{intent}")

    overall = sorted(eligible, key=lambda item: (-to_num(item.get("preparse_score")), -to_num(item.get("query_count_sum"))))
    for row in overall:
        if len(selected) >= args.max_selected_presets:
            break
        add(row, "top_overall")

    selected_rows = list(selected.values())
    focus_keys = {str(row.get("preset_group_key") or "") for row in selected_rows if "focus_term" in str(row.get("selection_reason") or "")}
    if len(selected_rows) > args.max_selected_presets:
        focus_rows = sorted(
            [row for row in selected_rows if str(row.get("preset_group_key") or "") in focus_keys],
            key=lambda item: (-to_num(item.get("preparse_score")), -to_num(item.get("query_count_sum"))),
        )
        other_rows = [row for row in selected_rows if str(row.get("preset_group_key") or "") not in focus_keys]
        other_rows = sorted(other_rows, key=lambda item: (-to_num(item.get("preparse_score")), -to_num(item.get("query_count_sum"))))
        if len(focus_rows) >= args.max_selected_presets:
            selected_rows = focus_rows[: args.max_selected_presets]
        else:
            selected_rows = focus_rows + other_rows[: max(0, args.max_selected_presets - len(focus_rows))]
    selected_rows.sort(key=lambda item: (-to_num(item.get("preparse_score")), -to_num(item.get("query_count_sum"))))
    return selected_rows


def main() -> None:
    args = parse_args()
    output_dir = Path(args.output_dir) if args.output_dir else Path("output") / "query_presets" / f"run_{now_stamp()}"
    output_dir.mkdir(parents=True, exist_ok=True)
    run_id = new_run_id("query_presets")
    snapshot_ts = datetime.now().isoformat(timespec="seconds")
    excel_file = choose_excel_file(args)
    queries = read_query_excel(excel_file, args.max_raw_queries)
    if queries.empty:
        raise SystemExit(f"No query rows found in {excel_file}")

    print(f"Excel: {excel_file}")
    print(f"Raw queries: {len(queries)}")
    print(f"Output: {output_dir}")

    rows = discover_presets(args, queries)
    for row in rows:
        row["run_id"] = run_id
        row["snapshot_ts"] = snapshot_ts
        row["source_name"] = "query_preset.discovery"
        row["source_file"] = str(excel_file.resolve())
    groups = aggregate_groups(rows)
    selected = select_groups(args, groups)

    map_fields = [
        "run_id",
        "snapshot_ts",
        "source_name",
        "source_file",
        "source_row",
        "query",
        "query_count",
        "query_count_prev",
        "avg_queries_per_day",
        "avg_queries_per_day_prev",
        "top_order_subject",
        "dest",
        "status",
        "preset_group_key",
        "preset_id",
        "normquery",
        "catalog_type",
        "catalog_value",
        "total_catalog",
        "error",
    ]
    group_fields = [
        "preset_group_key",
        "preset_id",
        "normquery_main",
        "catalog_type",
        "catalog_value",
        "query_variants_count",
        "query_count_sum",
        "avg_queries_per_day_sum",
        "top_query",
        "top_query_count",
        "top_query_avg_per_day",
        "total_catalog_top_query",
        "intent_type",
        "has_size",
        "width_from_query",
        "height_from_query",
        "material_token",
        "room_token",
        "mount_token",
        "commercial_token",
        "commercial_score",
        "intent_weight",
        "preparse_score",
        "top_subjects",
        "queries",
    ]
    write_csv(output_dir / "query_preset_map.csv", rows, map_fields)
    write_csv(output_dir / "preset_groups.csv", groups, group_fields)
    write_csv(output_dir / "preset_groups_multi_query.csv", [row for row in groups if int(row["query_variants_count"]) > 1], group_fields)
    selected_fields = ["selected_rank", "selection_reason", *group_fields]
    for index, row in enumerate(selected, start=1):
        row["selected_rank"] = index
    write_csv(output_dir / "selected_presets.csv", selected, selected_fields)

    selected_queries = []
    seen_queries = set()
    for row in selected:
        query = str(row.get("normquery_main") or row.get("top_query") or "").strip()
        if query and normalize_query(query) not in seen_queries:
            seen_queries.add(normalize_query(query))
            selected_queries.append(query)
    (output_dir / "selected_queries_for_pipeline.txt").write_text("\n".join(selected_queries) + ("\n" if selected_queries else ""), encoding="utf-8")

    manifest = {
        "run_id": run_id,
        "snapshot_ts": snapshot_ts,
        "source_file": str(excel_file.resolve()),
        "curl_file": str(Path(args.curl_file).resolve()),
        "dest": args.dest,
        "workers": args.workers,
        "raw_queries": len(queries),
        "rows_ok": sum(1 for row in rows if row.get("status") == 200),
        "rows_failed": sum(1 for row in rows if row.get("status") != 200),
        "preset_groups": len(groups),
        "selected_presets": len(selected),
        "selected_queries": len(selected_queries),
        "min_query_count": args.min_query_count,
        "max_selected_presets": args.max_selected_presets,
        "focus_terms": args.focus_term,
        "include_mergers": args.include_mergers,
        "output_files": [
            "query_preset_map.csv",
            "preset_groups.csv",
            "preset_groups_multi_query.csv",
            "selected_presets.csv",
            "selected_queries_for_pipeline.txt",
        ],
    }
    write_json(output_dir / "run_manifest.json", manifest)
    print(json.dumps(manifest, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
