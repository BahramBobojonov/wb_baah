from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import uuid
from collections import defaultdict
from datetime import datetime
from pathlib import Path


TECHNICAL_FIELDS = {"run_id", "snapshot_ts", "source_name", "raw_hash"}


def now_stamp() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S")


def new_run_id(prefix: str) -> str:
    return f"{prefix}_{now_stamp()}_{uuid.uuid4().hex[:8]}"


def stable_hash(value) -> str:
    blob = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build Silver SKU identity dimension from Bronze CSV files.")
    parser.add_argument(
        "--bronze-dir",
        default="output/bronze_full_20260602",
        help="Bronze root directory with public and seller API CSV files.",
    )
    parser.add_argument(
        "--output-dir",
        default="",
        help="Output directory. Default: output/silver_sku_identity/run_<stamp>.",
    )
    return parser.parse_args()


def sniff_delimiter(path: Path) -> str:
    sample = path.read_text(encoding="utf-8-sig", errors="replace")[:8192]
    first_line = sample.splitlines()[0] if sample.splitlines() else ""
    return ";" if first_line.count(";") > first_line.count(",") else ","


def read_csv_rows(path: Path):
    delimiter = sniff_delimiter(path)
    with path.open("r", newline="", encoding="utf-8-sig") as file:
        reader = csv.DictReader(file, delimiter=delimiter)
        for row in reader:
            yield row


def clean_text(value) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    return "" if text.lower() in {"none", "null", "nan"} else text


def clean_id(value) -> str:
    text = clean_text(value)
    if not text:
        return ""
    if re.fullmatch(r"\d+\.0", text):
        return text[:-2]
    return text


def split_ids(value) -> list[str]:
    text = clean_text(value)
    if not text:
        return []
    try:
        parsed = json.loads(text)
        if isinstance(parsed, list):
            return [clean_id(item) for item in parsed if clean_id(item)]
        if parsed not in (None, ""):
            return [clean_id(parsed)]
    except json.JSONDecodeError:
        pass
    parts = re.split(r"[|,;\s]+", text)
    return [clean_id(part) for part in parts if clean_id(part)]


def add_value(record: dict, field: str, value) -> None:
    value = clean_text(value)
    if not value:
        return
    record.setdefault("_values", defaultdict(set))[field].add(value)


def add_flag(record: dict, flag: str) -> None:
    record.setdefault("_flags", set()).add(flag)


def add_source(record: dict, source_name: str, source_file: Path, snapshot_ts: str = "") -> None:
    record.setdefault("_sources", set()).add(source_name)
    record.setdefault("_source_files", set()).add(str(source_file))
    record["_evidence_rows"] = record.get("_evidence_rows", 0) + 1
    if snapshot_ts:
        snapshots = record.setdefault("_snapshots", set())
        snapshots.add(snapshot_ts)


def merge_profile(target: dict, profile: dict) -> None:
    for field, value in profile.items():
        add_value(target, field, value)


def first_value(record: dict, field: str) -> str:
    values = sorted(record.get("_values", {}).get(field, set()))
    return values[0] if values else ""


def joined_values(record: dict, field: str) -> str:
    return "|".join(sorted(record.get("_values", {}).get(field, set())))


def collect_nm_profiles(paths: list[Path]) -> dict[str, dict]:
    profiles: dict[str, dict] = defaultdict(dict)

    for path in paths:
        name = path.name
        if name not in {"seo_cards.csv", "selected_top_cards.csv", "card_products.csv"} and not name.startswith("wb_content_cards_"):
            continue
        for row in read_csv_rows(path):
            nm_id = clean_id(row.get("nm_id") or row.get("nmId") or row.get("nmID"))
            if not nm_id:
                continue
            profile = profiles[nm_id]
            candidates = {
                "root": row.get("root"),
                "imt_id": row.get("imt_id") or row.get("imtID") or row.get("root"),
                "vendor_code": row.get("vendor_code") or row.get("vendorCode"),
                "brand": row.get("brand_name") or row.get("brand"),
                "supplier_id": row.get("supplier_id") or row.get("supplierId"),
                "supplier_name": row.get("supplier"),
                "subject_id": row.get("subject_id") or row.get("subjectId") or row.get("subjectID"),
                "subject_name": row.get("subj_name") or row.get("entity") or row.get("subjectName"),
                "subject_root_name": row.get("subj_root_name"),
                "product_name": row.get("imt_name") or row.get("name") or row.get("title"),
            }
            for field, value in candidates.items():
                if clean_text(value) and not profile.get(field):
                    profile[field] = clean_text(value)
    return profiles


def make_identity_key(nm_id: str, option_id: str = "", friend_sku: str = "", friend_barcode: str = "") -> str:
    parts = [f"nm:{nm_id}"]
    if option_id:
        parts.append(f"option:{option_id}")
    if friend_sku:
        parts.append(f"friend_sku:{friend_sku}")
    if friend_barcode:
        parts.append(f"barcode:{friend_barcode}")
    return "|".join(parts)


def ensure_record(records: dict[str, dict], nm_profiles: dict[str, dict], nm_id: str, option_id: str = "", friend_sku: str = "", friend_barcode: str = "") -> dict:
    key = make_identity_key(nm_id, option_id, friend_sku, friend_barcode)
    record = records.setdefault(key, {"identity_key": key})
    add_value(record, "nm_id", nm_id)
    if option_id:
        add_value(record, "option_id", option_id)
        add_value(record, "chrt_id", option_id)
    merge_profile(record, nm_profiles.get(nm_id, {}))
    return record


def add_public_sources(records: dict[str, dict], nm_profiles: dict[str, dict], paths: list[Path]) -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    public_options_by_nm: dict[str, set[str]] = defaultdict(set)
    public_flags_by_nm: dict[str, set[str]] = defaultdict(set)
    for path in paths:
        name = path.name
        if name not in {"seo_cards.csv", "selected_top_cards.csv", "card_products.csv", "card_stocks.csv", "card_json_fields.csv"}:
            continue
        for row in read_csv_rows(path):
            nm_id = clean_id(row.get("nm_id") or row.get("nmId"))
            if not nm_id:
                continue
            option_ids: list[str] = []
            if name == "seo_cards.csv":
                option_ids = split_ids(row.get("chrt_ids"))
            elif name == "selected_top_cards.csv":
                option_ids = split_ids(row.get("option_ids"))
            elif name == "card_stocks.csv":
                option_ids = split_ids(row.get("optionId"))
            if not option_ids:
                option_ids = [""]
            for option_id in option_ids:
                if option_id:
                    public_options_by_nm[nm_id].add(option_id)
                record = ensure_record(records, nm_profiles, nm_id, option_id=option_id)
                source_name = clean_text(row.get("source_name")) or f"bronze.{name[:-4]}"
                add_source(record, source_name, path, clean_text(row.get("snapshot_ts")))
                if name in {"selected_top_cards.csv", "card_json_fields.csv", "seo_cards.csv"}:
                    flag = "has_public_serp" if name == "selected_top_cards.csv" else "has_public_card_json"
                    add_flag(record, flag)
                    public_flags_by_nm[nm_id].add(flag)
                if name in {"card_products.csv", "card_stocks.csv"}:
                    add_flag(record, "has_card_detail")
                    public_flags_by_nm[nm_id].add("has_card_detail")
                add_value(record, "vendor_code", row.get("vendor_code"))
                add_value(record, "brand", row.get("brand_name") or row.get("brand"))
                add_value(record, "supplier_id", row.get("supplier_id") or row.get("supplierId"))
                add_value(record, "supplier_name", row.get("supplier"))
                add_value(record, "subject_id", row.get("subject_id") or row.get("subjectId"))
                add_value(record, "subject_name", row.get("subj_name") or row.get("entity"))
                add_value(record, "subject_root_name", row.get("subj_root_name"))
                add_value(record, "product_name", row.get("imt_name") or row.get("name"))
    return public_options_by_nm, public_flags_by_nm


def only_public_option(public_options_by_nm: dict[str, set[str]], nm_id: str) -> str:
    options = sorted(public_options_by_nm.get(nm_id, set()))
    return options[0] if len(options) == 1 else ""


def add_friend_sources(
    records: dict[str, dict],
    nm_profiles: dict[str, dict],
    public_options_by_nm: dict[str, set[str]],
    public_flags_by_nm: dict[str, set[str]],
    paths: list[Path],
) -> None:
    for path in paths:
        name = path.name
        if not (
            name.startswith("wb_sales_reports_detailed_")
            or name.startswith("wb_supplier_orders_")
            or name.startswith("wb_supplier_sales_")
        ):
            continue
        for row in read_csv_rows(path):
            nm_id = clean_id(row.get("nmId") or row.get("nm_id"))
            if not nm_id or nm_id == "0":
                continue
            friend_sku = clean_text(row.get("supplierArticle") or row.get("vendorCode"))
            friend_barcode = clean_id(row.get("barcode") or row.get("sku"))
            option_id = only_public_option(public_options_by_nm, nm_id)
            record = ensure_record(
                records,
                nm_profiles,
                nm_id,
                option_id=option_id,
                friend_sku=friend_sku,
                friend_barcode=friend_barcode,
            )
            source_name = clean_text(row.get("source_name")) or f"bronze.{name[:-4]}"
            add_source(record, source_name, path, clean_text(row.get("snapshot_ts")))
            for flag in public_flags_by_nm.get(nm_id, set()):
                add_flag(record, flag)
            if source_name == "finance.sales_reports_detailed":
                add_flag(record, "has_friend_finance")
            elif source_name == "statistics.orders":
                add_flag(record, "has_friend_orders")
            elif source_name == "statistics.sales":
                add_flag(record, "has_friend_sales")
            add_value(record, "vendor_code", row.get("vendorCode"))
            add_value(record, "friend_sku", friend_sku)
            add_value(record, "friend_barcode", friend_barcode)
            add_value(record, "friend_tech_size", row.get("techSize"))
            add_value(record, "brand", row.get("brandName") or row.get("brand"))
            add_value(record, "subject_name", row.get("subjectName") or row.get("subject"))
            add_value(record, "subject_root_name", row.get("category"))
            add_value(record, "product_name", row.get("title"))


def add_content_sources(records: dict[str, dict], nm_profiles: dict[str, dict], paths: list[Path]) -> None:
    for path in paths:
        if not path.name.startswith("wb_content_cards_"):
            continue
        for row in read_csv_rows(path):
            nm_id = clean_id(row.get("nmID") or row.get("nm_id"))
            if not nm_id:
                continue
            record = ensure_record(records, nm_profiles, nm_id)
            source_name = clean_text(row.get("source_name")) or "content.cards"
            add_source(record, source_name, path, clean_text(row.get("snapshot_ts")))
            add_flag(record, "has_official_content")
            add_value(record, "imt_id", row.get("imtID"))
            add_value(record, "vendor_code", row.get("vendorCode"))
            add_value(record, "brand", row.get("brand"))
            add_value(record, "subject_id", row.get("subjectID"))
            add_value(record, "subject_name", row.get("subjectName"))
            add_value(record, "product_name", row.get("title"))


def confidence_and_notes(record: dict) -> tuple[str, str]:
    flags = record.get("_flags", set())
    has_nm = bool(first_value(record, "nm_id"))
    has_imt = bool(first_value(record, "imt_id") or first_value(record, "root"))
    has_variant = bool(first_value(record, "option_id") or first_value(record, "chrt_id") or first_value(record, "friend_barcode"))
    has_friend = any(flag in flags for flag in {"has_friend_finance", "has_friend_orders", "has_friend_sales"})
    has_content = "has_official_content" in flags
    has_public = any(flag in flags for flag in {"has_public_card_json", "has_public_serp", "has_card_detail"})

    notes = []
    if has_content and has_imt:
        confidence = "high"
    elif has_public and has_friend and has_imt and has_variant:
        confidence = "high"
    elif has_nm and (has_public or has_friend or has_content):
        confidence = "medium"
    else:
        confidence = "low"
    if has_friend and not has_public:
        notes.append("friend seller API row is linked by nm_id but was not seen in current public parsed sample")
    if has_friend and not (first_value(record, "option_id") or first_value(record, "chrt_id")):
        notes.append("official seller API does not expose WB chrt_id; use friend_sku/barcode/tech_size as variant evidence")
    if has_public and not has_friend:
        notes.append("public competitor/catalog row has no friend sales evidence")
    return confidence, "; ".join(notes)


def serialize_records(records: dict[str, dict], run_id: str, snapshot_ts: str) -> list[dict]:
    rows = []
    for record in records.values():
        snapshots = sorted(record.get("_snapshots", set()))
        confidence, notes = confidence_and_notes(record)
        flags = record.get("_flags", set())
        row = {
            "run_id": run_id,
            "snapshot_ts": snapshot_ts,
            "source_name": "silver.dim_sku_identity",
            "identity_key": record["identity_key"],
            "nm_id": first_value(record, "nm_id"),
            "root": first_value(record, "root"),
            "imt_id": first_value(record, "imt_id") or first_value(record, "root"),
            "chrt_id": first_value(record, "chrt_id"),
            "option_id": first_value(record, "option_id"),
            "vendor_code": joined_values(record, "vendor_code"),
            "friend_sku": joined_values(record, "friend_sku"),
            "friend_barcode": joined_values(record, "friend_barcode"),
            "friend_tech_size": joined_values(record, "friend_tech_size"),
            "brand": joined_values(record, "brand"),
            "supplier_id": first_value(record, "supplier_id"),
            "supplier_name": joined_values(record, "supplier_name"),
            "subject_id": first_value(record, "subject_id"),
            "subject_name": joined_values(record, "subject_name"),
            "subject_root_name": joined_values(record, "subject_root_name"),
            "product_name": joined_values(record, "product_name"),
            "has_public_card_json": int("has_public_card_json" in flags),
            "has_public_serp": int("has_public_serp" in flags),
            "has_card_detail": int("has_card_detail" in flags),
            "has_official_content": int("has_official_content" in flags),
            "has_friend_finance": int("has_friend_finance" in flags),
            "has_friend_orders": int("has_friend_orders" in flags),
            "has_friend_sales": int("has_friend_sales" in flags),
            "source_names": "|".join(sorted(record.get("_sources", set()))),
            "source_files": "|".join(sorted(record.get("_source_files", set()))),
            "first_seen_snapshot_ts": snapshots[0] if snapshots else "",
            "latest_snapshot_ts": snapshots[-1] if snapshots else "",
            "evidence_rows": record.get("_evidence_rows", 0),
            "identity_confidence": confidence,
            "identity_notes": notes,
        }
        row["raw_hash"] = stable_hash({key: value for key, value in row.items() if key != "raw_hash"})
        rows.append(row)
    rows.sort(key=lambda item: (item["nm_id"], item["option_id"], item["friend_sku"], item["friend_barcode"]))
    return rows


def write_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = list(rows[0].keys()) if rows else [
        "run_id",
        "snapshot_ts",
        "source_name",
        "identity_key",
        "nm_id",
    ]
    with path.open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.DictWriter(file, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


def main() -> None:
    args = parse_args()
    bronze_dir = Path(args.bronze_dir)
    if not bronze_dir.exists():
        raise SystemExit(f"Bronze dir not found: {bronze_dir}")
    output_dir = Path(args.output_dir) if args.output_dir else Path("output") / "silver_sku_identity" / f"run_{now_stamp()}"
    output_dir.mkdir(parents=True, exist_ok=True)

    run_id = new_run_id("silver_sku_identity")
    snapshot_ts = datetime.now().isoformat(timespec="seconds")
    csv_paths = sorted(bronze_dir.rglob("*.csv"))

    nm_profiles = collect_nm_profiles(csv_paths)
    records: dict[str, dict] = {}
    public_options_by_nm, public_flags_by_nm = add_public_sources(records, nm_profiles, csv_paths)
    add_content_sources(records, nm_profiles, csv_paths)
    add_friend_sources(records, nm_profiles, public_options_by_nm, public_flags_by_nm, csv_paths)
    rows = serialize_records(records, run_id, snapshot_ts)

    write_csv(output_dir / "dim_sku_identity.csv", rows)
    write_json(
        output_dir / "run_manifest.json",
        {
            "run_id": run_id,
            "snapshot_ts": snapshot_ts,
            "bronze_dir": str(bronze_dir.resolve()),
            "output_dir": str(output_dir.resolve()),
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

    print("=" * 80)
    print(f"Done: {output_dir.resolve()}")
    print(f"Rows: {len(rows)}")
    print(f"CSV: {(output_dir / 'dim_sku_identity.csv').resolve()}")


if __name__ == "__main__":
    main()
