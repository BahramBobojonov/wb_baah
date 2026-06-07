from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

try:
    from openpyxl import load_workbook
except ImportError as exc:
    raise SystemExit("openpyxl is required to read .xlsx files. Install it or run in the current project environment.") from exc


HEADER_MAP = {
    "категория расходов": "cost_category",
    "статья": "cost_category",
    "сумма,руб": "amount_rub",
    "сумма, руб": "amount_rub",
    "₽ / шт": "amount_rub",
    "руб / шт": "amount_rub",
    "руб/шт": "amount_rub",
    "процент": "percent",
    "% от цены": "percent",
    "тип расхода": "cost_timing",
    "когда возникает": "cost_timing",
    "как считать": "calculation_rule",
    "комментарий": "calculation_rule",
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
    parser = argparse.ArgumentParser(description="Import product unit cost assumptions from Excel to CSV.")
    parser.add_argument("--xlsx-file", default="", help="Excel file. Default: scripts/wb_competitor_intel/input/sebestoimost.xlsx.")
    parser.add_argument("--sheet", default="", help="Sheet name. Default: first sheet.")
    parser.add_argument("--output-dir", default="", help="Output directory. Default: output/unit_costs/run_<stamp>.")
    parser.add_argument("--product-group", default="tulle_under_linen", help="Product group label for the cost assumptions.")
    return parser.parse_args()


def default_xlsx_file() -> Path:
    return Path(__file__).resolve().parent / "input" / "sebestoimost.xlsx"


def normalize_header(value: Any, index: int) -> str:
    text = str(value or "").strip().lower()
    if text in HEADER_MAP:
        return HEADER_MAP[text]
    if not text:
        return f"unnamed_{index}"
    return safe_filename(text)


def as_number(value: Any):
    if value is None or value == "":
        return ""
    if isinstance(value, (int, float)):
        return value
    text = str(value).replace("\u00a0", "").replace(" ", "").replace(",", ".").strip()
    is_percent = text.endswith("%")
    if is_percent:
        text = text[:-1]
    try:
        number = float(text)
    except ValueError:
        return value
    if is_percent:
        number = number / 100
    return int(number) if number.is_integer() else number


def cost_scope(cost_timing: str) -> str:
    text = (cost_timing or "").strip().lower()
    if text == "до продажи" or "производ" in text or "изготов" in text:
        return "controllable_production"
    if text == "после продаж" or "после" in text or "продаж" in text or "возврат" in text or "отмен" in text:
        return "marketplace_post_sale"
    if "постав" in text or "приём" in text or "прием" in text:
        return "marketplace_post_sale"
    if not text:
        return "summary_or_unit_cogs"
    return "unknown"


def read_rows(path: Path, sheet_name: str, product_group: str, run_id: str, snapshot_ts: str) -> list[dict]:
    workbook = load_workbook(path, read_only=True, data_only=True)
    sheet = workbook[sheet_name] if sheet_name else workbook.worksheets[0]
    rows_iter = sheet.iter_rows(values_only=True)
    try:
        raw_headers = next(rows_iter)
    except StopIteration:
        return []
    headers = [normalize_header(value, index) for index, value in enumerate(raw_headers, start=1)]
    imported_at = datetime.now().isoformat(timespec="seconds")
    rows = []
    for source_row, values in enumerate(rows_iter, start=2):
        raw = {headers[index]: values[index] if index < len(values) else "" for index in range(len(headers))}
        category = str(raw.get("cost_category") or "").strip()
        if not category:
            continue
        timing = str(raw.get("cost_timing") or "").strip()
        amount = as_number(raw.get("amount_rub"))
        percent = as_number(raw.get("percent"))
        row = {
                "run_id": run_id,
                "snapshot_ts": snapshot_ts,
                "source_name": "unit_costs.assumptions_excel",
                "source_file": str(path.resolve()),
                "source_sheet": sheet.title,
                "source_row": source_row,
                "imported_at": imported_at,
                "product_group": product_group,
                "cost_category": category,
                "amount_rub": amount,
                "percent": percent,
                "cost_timing": timing,
                "cost_scope": cost_scope(timing),
                "calculation_rule": str(raw.get("calculation_rule") or "").strip(),
            }
        row["raw_hash"] = stable_hash({key: value for key, value in row.items() if key != "raw_hash"})
        rows.append(row)
    return rows


def write_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "run_id",
        "snapshot_ts",
        "source_name",
        "raw_hash",
        "source_file",
        "source_sheet",
        "source_row",
        "imported_at",
        "product_group",
        "cost_category",
        "amount_rub",
        "percent",
        "cost_timing",
        "cost_scope",
        "calculation_rule",
    ]
    with path.open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.DictWriter(file, fieldnames=fieldnames, delimiter=";")
        writer.writeheader()
        writer.writerows(rows)


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


def main() -> None:
    args = parse_args()
    xlsx_path = Path(args.xlsx_file) if args.xlsx_file else default_xlsx_file()
    if not xlsx_path.exists():
        raise SystemExit(f"Cost file not found: {xlsx_path}")
    output_dir = Path(args.output_dir) if args.output_dir else Path("output") / "unit_costs" / f"run_{now_stamp()}"
    run_id = new_run_id("unit_costs")
    snapshot_ts = datetime.now().isoformat(timespec="seconds")
    rows = read_rows(xlsx_path, args.sheet, args.product_group, run_id, snapshot_ts)
    csv_path = output_dir / "unit_cost_assumptions.csv"
    write_csv(csv_path, rows)
    write_json(
        output_dir / "run_manifest.json",
        {
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "run_id": run_id,
            "snapshot_ts": snapshot_ts,
            "source_file": str(xlsx_path.resolve()),
            "rows": len(rows),
            "product_group": args.product_group,
            "output_csv": str(csv_path.resolve()),
            "notes": "Costs before sale are controllable production costs. Costs after sale should later be replaced by actual sales/finance report data.",
        },
    )
    print("=" * 80)
    print(f"Done: {output_dir.resolve()}")
    print(f"Rows: {len(rows)}")
    print(f"CSV: {csv_path.resolve()}")


if __name__ == "__main__":
    main()
