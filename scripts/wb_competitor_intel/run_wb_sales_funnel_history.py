from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import time
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


SALES_FUNNEL_HISTORY_URL = "https://seller-analytics-api.wildberries.ru/api/analytics/v3/sales-funnel/products/history"
HTTP_TIMEOUT = 120
MAX_WB_NM_IDS_PER_REQUEST = 20


def now_stamp() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S")


def stable_hash(value) -> str:
    blob = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def new_run_id(prefix: str) -> str:
    return f"{prefix}_{now_stamp()}_{uuid.uuid4().hex[:8]}"


def default_date_to() -> str:
    return date.today().isoformat()


def default_date_from() -> str:
    return (date.today() - timedelta(days=6)).isoformat()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Fetch WB seller analytics sales-funnel product history to CSV.")
    parser.add_argument("--token-owner", required=True, help="Human readable owner id, e.g. self or friend_tulle.")
    parser.add_argument("--token-env", default="", help="Environment variable with WB token.")
    parser.add_argument("--tokens-file", default="", help="CSV with token_owner,token_env columns.")
    parser.add_argument("--date-from", default=default_date_from(), help="Selected period start, YYYY-MM-DD. Default: today minus 6 days.")
    parser.add_argument("--date-to", default=default_date_to(), help="Selected period end, YYYY-MM-DD. Default: today.")
    parser.add_argument("--allow-future-date", action="store_true", help="Do not clamp date-to to today.")
    parser.add_argument("--aggregation-level", default="day", choices=["day", "week"], help="WB aggregation level.")
    parser.add_argument("--skip-deleted-nm", action="store_true", help="Hide deleted nm cards.")
    parser.add_argument("--nm-id", action="append", default=[], help="nmId filter. Can be repeated or comma/space separated.")
    parser.add_argument("--nm-ids-file", default="", help="TXT/CSV file with nmId values.")
    parser.add_argument(
        "--source-products-csv",
        action="append",
        default=[],
        help="CSV from run_wb_sales_funnel_products.py. Can be repeated.",
    )
    parser.add_argument(
        "--source-products-dir",
        default="",
        help="Directory with wb_sales_funnel_products_*.csv files to read nmId values from.",
    )
    parser.add_argument("--batch-size", type=int, default=20, help="nmIds per request. WB max is 20.")
    parser.add_argument("--max-nm-ids", type=int, default=0, help="Safety cap for nmIds; 0 means all.")
    parser.add_argument("--max-batches", type=int, default=0, help="Safety cap for request batches; 0 means all.")
    parser.add_argument("--sleep-seconds", type=float, default=21.0, help="Sleep between successful requests. WB limit is usually 3 requests/min.")
    parser.add_argument("--retry-429-seconds", type=float, default=61.0, help="Sleep after HTTP 429.")
    parser.add_argument("--max-retries", type=int, default=5, help="Max retries per batch after 429/5xx.")
    parser.add_argument("--continue-on-error", action="store_true", help="Write failed batch info and continue instead of stopping.")
    parser.add_argument("--output-dir", default="", help="Output directory. Default: output/sales_funnel_history/<owner>/run_<stamp>.")
    parser.add_argument("--save-raw-pages", action="store_true", help="Save each response batch as raw JSON.")
    return parser.parse_args()


def read_tokens_file(path: str) -> dict[str, str]:
    if not path:
        return {}
    source = Path(path)
    if not source.exists():
        raise FileNotFoundError(f"Tokens file not found: {source}")
    with source.open("r", newline="", encoding="utf-8-sig") as file:
        result = {}
        for row in csv.DictReader(file):
            owner = (row.get("token_owner") or row.get("owner") or "").strip()
            token_env = (row.get("token_env") or "").strip()
            if owner and token_env:
                result[owner] = token_env
    return result


def resolve_token(args: argparse.Namespace) -> tuple[str, str]:
    token_env = args.token_env.strip()
    if not token_env:
        token_env = read_tokens_file(args.tokens_file).get(args.token_owner, "")
    if not token_env:
        token_env = f"WB_ANALYTICS_{args.token_owner.upper()}_TOKEN"

    token = os.getenv(token_env, "").strip()
    if not token:
        raise SystemExit(
            f"Token for owner '{args.token_owner}' not found. "
            f"Set env var {token_env} or pass --token-env/--tokens-file."
        )
    return token_env, token


def normalize_date_to(value: str, allow_future: bool) -> str:
    if allow_future:
        return value
    requested = date.fromisoformat(value)
    today = date.today()
    if requested > today:
        print(f"WARNING: date-to {value} is in the future; using today {today.isoformat()} instead.")
        return today.isoformat()
    return value


def validate_period(date_from: str, date_to: str) -> None:
    start = date.fromisoformat(date_from)
    end = date.fromisoformat(date_to)
    if start > end:
        raise SystemExit(f"date-from must be <= date-to: {date_from} > {date_to}")
    inclusive_days = (end - start).days + 1
    if inclusive_days > 7:
        raise SystemExit(
            "WB sales-funnel history method returns maximum the last week. "
            f"Requested {inclusive_days} days: {date_from}..{date_to}. "
            "Use a 7-day period or shorter."
        )


def split_values(values: list[str]) -> list[str]:
    result: list[str] = []
    seen = set()
    for value in values:
        for item in str(value or "").replace(",", " ").split():
            text = item.strip()
            if text and text not in seen:
                seen.add(text)
                result.append(text)
    return result


def clean_nm_id(value) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    if text.endswith(".0"):
        text = text[:-2]
    return text if text.isdigit() and int(text) > 0 else ""


def split_int_values(values: list[str]) -> list[int]:
    result: list[int] = []
    seen = set()
    for value in split_values(values):
        nm = clean_nm_id(value)
        if nm and nm not in seen:
            seen.add(nm)
            result.append(int(nm))
    return result


def csv_delimiter(path: Path) -> str:
    if not path.exists() or path.stat().st_size == 0:
        return ","
    first_line = path.read_text(encoding="utf-8-sig", errors="replace").splitlines()[0]
    return ";" if first_line.count(";") > first_line.count(",") else ","


def read_nm_ids_file(path: str) -> list[str]:
    if not path:
        return []
    source = Path(path)
    if not source.exists():
        raise FileNotFoundError(f"nmIds file not found: {source}")
    values: list[str] = []
    text = source.read_text(encoding="utf-8-sig", errors="replace")
    lines = text.splitlines()
    first_line = lines[0] if lines else ""
    delimiter = ";" if first_line.count(";") > first_line.count(",") else ","
    has_delimiter = delimiter in text
    header_tokens = {token.strip().lower() for token in first_line.split(delimiter)}
    nm_header_names = {"nmid", "nm_id", "nm id", "nm-id", "nmids"}
    if has_delimiter and header_tokens.intersection(nm_header_names):
        with source.open("r", newline="", encoding="utf-8-sig") as file:
            reader = csv.DictReader(file, delimiter=delimiter)
            for row in reader:
                values.append(str(row.get("nmId") or row.get("nm_id") or row.get("nmid") or "").strip())
    else:
        normalized = text.replace(";", "\n").replace(",", "\n")
        values.extend(line.strip() for line in normalized.splitlines())
    return [value for value in values if value]


def read_nm_ids_from_products_csv(path: Path) -> list[str]:
    delimiter = csv_delimiter(path)
    values: list[str] = []
    with path.open("r", newline="", encoding="utf-8-sig") as file:
        reader = csv.DictReader(file, delimiter=delimiter)
        for row in reader:
            values.append(str(row.get("nmId") or row.get("nm_id") or row.get("nmid") or "").strip())
    return values


def resolve_nm_ids(args: argparse.Namespace) -> list[int]:
    raw_values: list[str] = []
    raw_values.extend(args.nm_id)
    raw_values.extend(read_nm_ids_file(args.nm_ids_file))

    for csv_path in args.source_products_csv:
        source = Path(csv_path)
        if not source.exists():
            raise FileNotFoundError(f"source products CSV not found: {source}")
        raw_values.extend(read_nm_ids_from_products_csv(source))

    if args.source_products_dir:
        source_dir = Path(args.source_products_dir)
        if not source_dir.exists():
            raise FileNotFoundError(f"source products dir not found: {source_dir}")
        for path in sorted(source_dir.glob("wb_sales_funnel_products_*.csv")):
            raw_values.extend(read_nm_ids_from_products_csv(path))

    result = split_int_values(raw_values)
    if args.max_nm_ids and len(result) > args.max_nm_ids:
        result = result[: args.max_nm_ids]
    return result


def chunked(values: list[int], size: int) -> list[list[int]]:
    return [values[index : index + size] for index in range(0, len(values), size)]


def post_json(url: str, token: str, payload: dict) -> tuple[int, object | None, str]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = Request(
        url,
        data=body,
        headers={
            "Authorization": token,
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=HTTP_TIMEOUT) as response:
            status = response.status
            raw = response.read().decode("utf-8", errors="replace")
    except HTTPError as exc:
        status = exc.code
        raw = exc.read().decode("utf-8", errors="replace")
    except URLError as exc:
        raise RuntimeError(f"Request failed: {exc}") from exc

    if not raw:
        return status, None, raw
    try:
        return status, json.loads(raw), raw
    except json.JSONDecodeError:
        return status, None, raw


def flatten_value(value):
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return value


def flatten(prefix: str, value, output: dict) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            name = f"{prefix}_{key}" if prefix else str(key)
            flatten(name, item, output)
    elif isinstance(value, list):
        output[prefix] = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    else:
        output[prefix] = value


def extract_items(data) -> list[dict]:
    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict)]
    if isinstance(data, dict):
        for key in ("data", "products", "result"):
            value = data.get(key)
            if isinstance(value, list):
                return [item for item in value if isinstance(item, dict)]
    return []


def item_to_rows(item: dict) -> list[dict]:
    product = item.get("product") if isinstance(item.get("product"), dict) else {}
    history = item.get("history") if isinstance(item.get("history"), list) else []

    base: dict = {}
    flatten("", product, base)
    for key, value in item.items():
        if key not in {"product", "history"}:
            flatten(key, value, base)

    if not history:
        row = dict(base)
        row["history_empty"] = 1
        return [row]

    rows: list[dict] = []
    for event in history:
        row = dict(base)
        row["history_empty"] = 0
        if isinstance(event, dict):
            flatten("", event, row)
        else:
            row["history_value"] = event
        rows.append(row)
    return rows


def write_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    preferred = [
        "token_owner",
        "token_env",
        "run_id",
        "snapshot_ts",
        "source_name",
        "request_selected_start",
        "request_selected_end",
        "aggregationLevel",
        "skipDeletedNm",
        "fetched_at",
        "batch",
        "batch_size",
        "batch_nmIds",
        "nmId",
        "title",
        "vendorCode",
        "brandName",
        "subjectId",
        "subjectName",
        "history_empty",
        "date",
        "openCount",
        "cartCount",
        "orderCount",
        "orderSum",
        "buyoutCount",
        "buyoutSum",
        "buyoutPercent",
        "addToCartConversion",
        "cartToOrderConversion",
        "addToWishlistCount",
        "currency",
        "raw_hash",
    ]
    fieldnames = []
    seen = set()
    for key in preferred:
        if key not in seen:
            seen.add(key)
            fieldnames.append(key)
    for row in rows:
        for key in row:
            if key not in seen:
                seen.add(key)
                fieldnames.append(key)
    with path.open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.DictWriter(file, fieldnames=fieldnames, delimiter=";")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: flatten_value(row.get(key)) for key in fieldnames})


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


def main() -> None:
    args = parse_args()
    token_env, token = resolve_token(args)
    date_to = normalize_date_to(args.date_to, args.allow_future_date)
    date_from = args.date_from
    validate_period(date_from, date_to)

    batch_size = min(max(args.batch_size, 1), MAX_WB_NM_IDS_PER_REQUEST)
    nm_ids = resolve_nm_ids(args)
    if not nm_ids:
        raise SystemExit(
            "No nmIds provided. Pass --nm-id/--nm-ids-file or run "
            "run_wb_sales_funnel_products.py first and pass --source-products-dir."
        )

    batches = chunked(nm_ids, batch_size)
    if args.max_batches and len(batches) > args.max_batches:
        batches = batches[: args.max_batches]

    run_id = new_run_id("wb_sales_funnel_products_history")
    snapshot_ts = datetime.now().isoformat(timespec="seconds")
    output_dir = (
        Path(args.output_dir)
        if args.output_dir
        else Path("output") / "sales_funnel_history" / args.token_owner / f"run_{now_stamp()}"
    )
    output_dir.mkdir(parents=True, exist_ok=True)

    all_rows: list[dict] = []
    errors: list[dict] = []

    for batch_index, nm_batch in enumerate(batches, start=1):
        payload = {
            "selectedPeriod": {"start": date_from, "end": date_to},
            "nmIds": nm_batch,
            "skipDeletedNm": bool(args.skip_deleted_nm),
            "aggregationLevel": args.aggregation_level,
        }
        print("=" * 80)
        print(
            f"owner={args.token_owner} batch={batch_index}/{len(batches)} "
            f"nmIds={len(nm_batch)} period={date_from}..{date_to} aggregation={args.aggregation_level}"
        )

        retries = 0
        while True:
            status, data, raw = post_json(SALES_FUNNEL_HISTORY_URL, token, payload)
            print(f"STATUS: {status}")
            if status == 429 or status >= 500:
                retries += 1
                if retries > args.max_retries:
                    break
                sleep_for = args.retry_429_seconds if status == 429 else max(args.sleep_seconds, 21.0)
                print(f"Temporary error {status}. Sleeping {sleep_for} sec before retry {retries}/{args.max_retries}...")
                time.sleep(sleep_for)
                continue
            break

        if status != 200:
            error = {
                "batch": batch_index,
                "status": status,
                "body": raw,
                "payload": payload,
            }
            errors.append(error)
            write_json(output_dir / "errors" / f"batch_{batch_index:05d}.json", error)
            if not args.continue_on_error:
                write_json(output_dir / "error_response.json", error)
                raise SystemExit(
                    f"WB sales-funnel history request failed with status {status}. "
                    f"See {output_dir / 'error_response.json'}"
                )
            print(f"Batch failed and was skipped. Errors: {len(errors)}")
            continue

        if args.save_raw_pages:
            write_json(output_dir / "raw" / f"batch_{batch_index:05d}.json", data)

        items = extract_items(data)
        fetched_at = datetime.now().isoformat(timespec="seconds")
        batch_rows = 0
        for item in items:
            for row in item_to_rows(item):
                row.update(
                    {
                        "token_owner": args.token_owner,
                        "token_env": token_env,
                        "run_id": run_id,
                        "snapshot_ts": snapshot_ts,
                        "source_name": "analytics.sales_funnel_products_history",
                        "request_selected_start": date_from,
                        "request_selected_end": date_to,
                        "aggregationLevel": args.aggregation_level,
                        "skipDeletedNm": int(bool(args.skip_deleted_nm)),
                        "fetched_at": fetched_at,
                        "batch": batch_index,
                        "batch_size": len(nm_batch),
                        "batch_nmIds": json.dumps(nm_batch, ensure_ascii=False, separators=(",", ":")),
                    }
                )
                row["raw_hash"] = stable_hash({key: value for key, value in row.items() if key != "raw_hash"})
                all_rows.append(row)
                batch_rows += 1

        print(f"Items in response: {len(items)}")
        print(f"Rows in batch: {batch_rows}")
        print(f"Rows accumulated: {len(all_rows)}")

        if batch_index < len(batches) and args.sleep_seconds > 0:
            time.sleep(args.sleep_seconds)

    out_csv = output_dir / f"wb_sales_funnel_products_history_{date_from}_{date_to}_{args.aggregation_level}.csv"
    write_csv(out_csv, all_rows)
    write_json(
        output_dir / "run_manifest.json",
        {
            "run_id": run_id,
            "snapshot_ts": snapshot_ts,
            "token_owner": args.token_owner,
            "token_env": token_env,
            "endpoint": SALES_FUNNEL_HISTORY_URL,
            "selected_period": {"start": date_from, "end": date_to},
            "aggregationLevel": args.aggregation_level,
            "skipDeletedNm": bool(args.skip_deleted_nm),
            "nmIds_total": len(nm_ids),
            "batch_size": batch_size,
            "batches": len(batches),
            "rows": len(all_rows),
            "errors": len(errors),
            "output_csv": str(out_csv.resolve()),
        },
    )
    print("=" * 80)
    print(f"Done: {output_dir.resolve()}")
    print(f"Rows: {len(all_rows)}")
    print(f"Errors: {len(errors)}")
    print(f"CSV: {out_csv.resolve()}")


if __name__ == "__main__":
    main()
