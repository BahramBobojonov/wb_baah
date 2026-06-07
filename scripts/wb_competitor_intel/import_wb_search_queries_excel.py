from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import uuid
from datetime import date, datetime
from pathlib import Path
from typing import Any

try:
    from openpyxl import load_workbook
except ImportError as exc:
    raise SystemExit("openpyxl is required to read .xlsx files. Install it or run in the current project environment.") from exc


DEFAULT_SHEET = "Детальная информация"

HEADER_MAP = {
    "ыы": "search_query",
    "поисковый запрос": "search_query",
    "количество запросов": "query_count",
    "количество запросов (предыдущий период)": "query_count_prev",
    "запросов в среднем за день": "avg_queries_per_day",
    "запросов в среднем за день (предыдущий период)": "avg_queries_per_day_prev",
    "больше всего заказов в предмете": "top_order_subject",
}


def now_stamp() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S")


def stable_hash(value) -> str:
    blob = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def new_run_id(prefix: str) -> str:
    return f"{prefix}_{now_stamp()}_{uuid.uuid4().hex[:8]}"


def safe_filename(text: str) -> str:
    text = str(text or "").strip().lower()
    text = re.sub(r"[^\w]+", "_", text, flags=re.UNICODE)
    text = re.sub(r"_+", "_", text)
    return text.strip("_") or "value"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Import WB search query analytics Excel files to normalized CSV.")
    parser.add_argument("--xlsx-file", action="append", default=[], help="Excel file to import. Can be repeated.")
    parser.add_argument("--input-dir", default="", help="Directory with .xlsx files. Default: scripts/wb_competitor_intel/input.")
    parser.add_argument("--sheet", default=DEFAULT_SHEET, help="Sheet with detailed query rows.")
    parser.add_argument("--output-dir", default="", help="Output directory. Default: output/search_queries_excel/run_<stamp>.")
    parser.add_argument("--period-from", default="", help="Override period start, YYYY-MM-DD.")
    parser.add_argument("--period-to", default="", help="Override period end, YYYY-MM-DD.")
    parser.add_argument("--keep-empty-query", action="store_true", help="Keep rows with empty search query.")
    return parser.parse_args()


def default_input_dir() -> Path:
    return Path(__file__).resolve().parent / "input"


def parse_ru_date(value: str) -> str:
    day, month, year = value.split("-")
    return f"{int(year):04d}-{int(month):02d}-{int(day):02d}"


def infer_period_from_filename(path: Path) -> tuple[str, str]:
    match = re.search(r"с\s+(\d{1,2}-\d{1,2}-\d{4})\s+по\s+(\d{1,2}-\d{1,2}-\d{4})", path.stem, flags=re.IGNORECASE)
    if not match:
        return "", ""
    return parse_ru_date(match.group(1)), parse_ru_date(match.group(2))


def infer_period_grain(path: Path, period_from: str, period_to: str) -> str:
    name = path.stem.lower()
    if "вчера" in name:
        return "yesterday"
    if "неделя" in name:
        return "week"
    if "месяц" in name:
        return "month"
    if "квартал" in name or "поисковые запросы на wb" in name:
        return "quarter"
    days = period_days(period_from, period_to)
    if days == 1:
        return "day"
    if isinstance(days, int) and 6 <= days <= 8:
        return "week"
    if isinstance(days, int) and 28 <= days <= 31:
        return "month"
    if isinstance(days, int) and 85 <= days <= 95:
        return "quarter"
    return "custom"


def period_days(period_from: str, period_to: str) -> int | str:
    if not period_from or not period_to:
        return ""
    try:
        start = date.fromisoformat(period_from)
        end = date.fromisoformat(period_to)
    except ValueError:
        return ""
    return (end - start).days + 1


def normalize_header(value: Any, index: int) -> str:
    text = str(value or "").strip().lower()
    if text in HEADER_MAP:
        return HEADER_MAP[text]
    if not text:
        return f"unnamed_{index}"
    text = re.sub(r"\s+", " ", text)
    return safe_filename(text)


def as_number(value: Any):
    if value is None or value == "":
        return ""
    if isinstance(value, (int, float)):
        return value
    text = str(value).replace("\u00a0", "").replace(" ", "").replace(",", ".").strip()
    try:
        number = float(text)
    except ValueError:
        return value
    return int(number) if number.is_integer() else number


def pct_delta(current, previous) -> str:
    try:
        current_num = float(current)
        previous_num = float(previous)
    except (TypeError, ValueError):
        return ""
    if previous_num == 0:
        return ""
    return round((current_num - previous_num) * 100 / previous_num, 4)


def read_query_rows(path: Path, sheet_name: str, period_from: str, period_to: str, period_grain: str, keep_empty_query: bool, run_id: str, snapshot_ts: str) -> list[dict]:
    workbook = load_workbook(path, read_only=True, data_only=True)
    if sheet_name not in workbook.sheetnames:
        raise ValueError(f"Sheet '{sheet_name}' not found in {path.name}. Available: {workbook.sheetnames}")
    sheet = workbook[sheet_name]
    rows_iter = sheet.iter_rows(values_only=True)
    try:
        raw_headers = next(rows_iter)
    except StopIteration:
        return []
    headers = [normalize_header(value, index) for index, value in enumerate(raw_headers, start=1)]

    imported_at = datetime.now().isoformat(timespec="seconds")
    rows = []
    for source_row_index, values in enumerate(rows_iter, start=2):
        row = {headers[index]: values[index] if index < len(values) else "" for index in range(len(headers))}
        query = str(row.get("search_query") or "").strip()
        if not query and not keep_empty_query:
            continue

        query_count = as_number(row.get("query_count"))
        query_count_prev = as_number(row.get("query_count_prev"))
        avg_queries_per_day = as_number(row.get("avg_queries_per_day"))
        avg_queries_per_day_prev = as_number(row.get("avg_queries_per_day_prev"))

        normalized = {
            "run_id": run_id,
            "snapshot_ts": snapshot_ts,
            "source_name": "query_frequency.wb_search_queries_excel",
            "source_file": str(path.resolve()),
            "source_sheet": sheet_name,
            "source_row": source_row_index,
            "imported_at": imported_at,
            "period_from": period_from,
            "period_to": period_to,
            "period_grain": period_grain,
            "period_days": period_days(period_from, period_to),
            "search_query": query,
            "query_count": query_count,
            "query_count_prev": query_count_prev,
            "query_count_delta": (query_count - query_count_prev) if isinstance(query_count, (int, float)) and isinstance(query_count_prev, (int, float)) else "",
            "query_count_delta_percent": pct_delta(query_count, query_count_prev),
            "avg_queries_per_day": avg_queries_per_day,
            "avg_queries_per_day_prev": avg_queries_per_day_prev,
            "avg_queries_per_day_delta": (avg_queries_per_day - avg_queries_per_day_prev) if isinstance(avg_queries_per_day, (int, float)) and isinstance(avg_queries_per_day_prev, (int, float)) else "",
            "avg_queries_per_day_delta_percent": pct_delta(avg_queries_per_day, avg_queries_per_day_prev),
            "top_order_subject": str(row.get("top_order_subject") or "").strip(),
        }
        for key, value in row.items():
            if key not in normalized:
                normalized[f"raw_{key}"] = value
        normalized["raw_hash"] = stable_hash({key: value for key, value in normalized.items() if key != "raw_hash"})
        rows.append(normalized)
    return rows


def write_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        path.write_text("", encoding="utf-8-sig")
        return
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


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


def input_files(args: argparse.Namespace) -> list[Path]:
    files = [Path(item) for item in args.xlsx_file]
    if not files:
        source_dir = Path(args.input_dir) if args.input_dir else default_input_dir()
        files = sorted(source_dir.glob("*.xlsx"))
    files = [path for path in files if not path.name.startswith("~$")]
    if not files:
        raise SystemExit("No .xlsx files found. Use --xlsx-file or put files into scripts/wb_competitor_intel/input.")
    return files


def main() -> None:
    args = parse_args()
    output_dir = Path(args.output_dir) if args.output_dir else Path("output") / "search_queries_excel" / f"run_{now_stamp()}"
    output_dir.mkdir(parents=True, exist_ok=True)
    run_id = new_run_id("wb_search_queries_excel")
    snapshot_ts = datetime.now().isoformat(timespec="seconds")

    all_rows = []
    file_summaries = []
    for path in input_files(args):
        inferred_from, inferred_to = infer_period_from_filename(path)
        period_from = args.period_from or inferred_from
        period_to = args.period_to or inferred_to
        if not period_from or not period_to:
            print(f"Skipping {path}: period was not found in filename. Use --period-from/--period-to to import it explicitly.")
            continue
        period_grain = infer_period_grain(path, period_from, period_to)
        print(f"Importing {path} period={period_from}..{period_to}")
        rows = read_query_rows(path, args.sheet, period_from, period_to, period_grain, args.keep_empty_query, run_id, snapshot_ts)
        all_rows.extend(rows)
        file_summaries.append(
            {
                "source_file": str(path.resolve()),
                "sheet": args.sheet,
                "period_from": period_from,
                "period_to": period_to,
                "period_grain": period_grain,
                "period_days": period_days(period_from, period_to),
                "rows": len(rows),
            }
        )

    csv_path = output_dir / "wb_search_queries.csv"
    write_csv(csv_path, all_rows)
    manifest = {
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "run_id": run_id,
        "snapshot_ts": snapshot_ts,
        "files": file_summaries,
        "rows": len(all_rows),
        "output_csv": str(csv_path.resolve()),
    }
    write_json(output_dir / "run_manifest.json", manifest)

    print("=" * 80)
    print(f"Done: {output_dir.resolve()}")
    print(f"Rows: {len(all_rows)}")
    print(f"CSV: {csv_path.resolve()}")


if __name__ == "__main__":
    main()
