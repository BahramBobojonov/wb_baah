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


SALES_FUNNEL_PRODUCTS_URL = "https://seller-analytics-api.wildberries.ru/api/analytics/v3/sales-funnel/products"
HTTP_TIMEOUT = 120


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
    return (date.today() - timedelta(days=30)).isoformat()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Fetch WB seller analytics sales-funnel product statistics to CSV.")
    parser.add_argument("--token-owner", required=True, help="Human readable owner id, e.g. self or friend_tulle.")
    parser.add_argument("--token-env", default="", help="Environment variable with WB token.")
    parser.add_argument("--tokens-file", default="", help="CSV with token_owner,token_env columns.")
    parser.add_argument("--date-from", default=default_date_from(), help="Selected period start, YYYY-MM-DD. Default: today minus 30 days.")
    parser.add_argument("--date-to", default=default_date_to(), help="Selected period end, YYYY-MM-DD. Default: today.")
    parser.add_argument("--past-date-from", default="", help="Past comparison period start, YYYY-MM-DD. Default: previous same-length period.")
    parser.add_argument("--past-date-to", default="", help="Past comparison period end, YYYY-MM-DD. Default: day before date-from.")
    parser.add_argument("--allow-future-date", action="store_true", help="Do not clamp date-to to today.")
    parser.add_argument("--limit", type=int, default=1000, help="Page size. WB limit is 1000.")
    parser.add_argument("--start-offset", type=int, default=0, help="Initial offset.")
    parser.add_argument("--max-pages", type=int, default=0, help="Safety cap; 0 means unlimited.")
    parser.add_argument("--order-field", default="openCard", help="WB orderBy.field, e.g. openCard, orderCount, buyoutSum, avgPrice.")
    parser.add_argument("--order-mode", default="desc", choices=["asc", "desc"], help="WB orderBy.mode.")
    parser.add_argument("--skip-deleted-nm", action="store_true", help="Hide deleted nm cards.")
    parser.add_argument("--nm-id", action="append", default=[], help="Optional nmId filter. Can be repeated or comma/space separated.")
    parser.add_argument("--nm-ids-file", default="", help="Optional TXT/CSV file with nmId values. Empty by default means all seller cards.")
    parser.add_argument("--brand-name", action="append", default=[], help="Optional brand filter. Can be repeated.")
    parser.add_argument("--subject-id", action="append", default=[], help="Optional subjectId filter. Can be repeated or comma/space separated.")
    parser.add_argument("--tag-id", action="append", default=[], help="Optional tagId filter. Can be repeated or comma/space separated.")
    parser.add_argument("--sleep-seconds", type=float, default=21.0, help="Sleep between successful requests. WB limit is usually 3 requests/min.")
    parser.add_argument("--retry-429-seconds", type=float, default=61.0, help="Sleep after HTTP 429.")
    parser.add_argument("--output-dir", default="", help="Output directory. Default: output/sales_funnel_products/<owner>/run_<stamp>.")
    parser.add_argument("--save-raw-pages", action="store_true", help="Save each response page as raw JSON.")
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


def default_past_period(date_from: str, date_to: str) -> tuple[str, str]:
    start = date.fromisoformat(date_from)
    end = date.fromisoformat(date_to)
    days = (end - start).days + 1
    past_end = start - timedelta(days=1)
    past_start = past_end - timedelta(days=days - 1)
    return past_start.isoformat(), past_end.isoformat()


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


def split_int_values(values: list[str]) -> list[int]:
    result = []
    for value in split_values(values):
        try:
            result.append(int(value))
        except ValueError:
            continue
    return result


def read_nm_ids_file(path: str) -> list[str]:
    if not path:
        return []
    source = Path(path)
    if not source.exists():
        raise FileNotFoundError(f"nmIds file not found: {source}")
    values: list[str] = []
    text = source.read_text(encoding="utf-8-sig", errors="replace")
    first_line = text.splitlines()[0] if text.splitlines() else ""
    delimiter = ";" if first_line.count(";") > first_line.count(",") else ","
    has_delimiter = delimiter in text
    header_tokens = {token.strip().lower() for token in first_line.split(delimiter)}
    nm_header_names = {"nmid", "nm_id", "nm id", "nm-id"}
    if has_delimiter and header_tokens.intersection(nm_header_names):
        with source.open("r", newline="", encoding="utf-8-sig") as file:
            reader = csv.DictReader(file, delimiter=delimiter)
            for row in reader:
                values.append(str(row.get("nmId") or row.get("nm_id") or row.get("nmid") or "").strip())
    else:
        normalized = text.replace(";", "\n").replace(",", "\n")
        values.extend(line.strip() for line in normalized.splitlines())
    return [value for value in values if value]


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
        return 0, None, str(exc)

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


def extract_products(data) -> list[dict]:
    if not isinstance(data, dict):
        return []
    container = data.get("data") if isinstance(data.get("data"), dict) else data
    products = container.get("products") if isinstance(container, dict) else []
    return products if isinstance(products, list) else []


def product_to_row(item: dict) -> dict:
    row: dict = {}
    product = item.get("product") if isinstance(item.get("product"), dict) else {}
    statistic = item.get("statistic") if isinstance(item.get("statistic"), dict) else {}

    flatten("", product, row)
    if isinstance(statistic, dict):
        selected = statistic.get("selected")
        past = statistic.get("past")
        comparison = statistic.get("comparison")
        if isinstance(selected, dict):
            flatten("selected", selected, row)
        if isinstance(past, dict):
            flatten("past", past, row)
        if isinstance(comparison, dict):
            flatten("comparison", comparison, row)
        for key, value in statistic.items():
            if key not in {"selected", "past", "comparison"}:
                flatten(f"statistic_{key}", value, row)

    for key, value in item.items():
        if key not in {"product", "statistic"}:
            flatten(key, value, row)

    if "nmId" not in row and "nm_id" in row:
        row["nmId"] = row["nm_id"]
    return row


def write_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    preferred = [
        "token_owner",
        "token_env",
        "request_selected_start",
        "request_selected_end",
        "request_past_start",
        "request_past_end",
        "fetched_at",
        "page",
        "offset",
        "limit",
        "nmId",
        "title",
        "vendorCode",
        "brandName",
        "subjectId",
        "subjectName",
        "productRating",
        "feedbackRating",
        "selected_openCount",
        "selected_cartCount",
        "selected_orderCount",
        "selected_orderSum",
        "selected_buyoutCount",
        "selected_buyoutSum",
        "selected_cancelCount",
        "selected_cancelSum",
        "selected_avgPrice",
        "selected_avgOrdersCountPerDay",
        "selected_shareOrderPercent",
        "selected_addToWishlist",
        "selected_conversions_addToCartPercent",
        "selected_conversions_cartToOrderPercent",
        "selected_conversions_buyoutPercent",
        "past_orderCount",
        "comparison_orderCount",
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
    past_start, past_end = (
        (args.past_date_from, args.past_date_to)
        if args.past_date_from and args.past_date_to
        else default_past_period(date_from, date_to)
    )
    limit = min(max(args.limit, 1), 1000)
    nm_ids = split_int_values([*args.nm_id, *read_nm_ids_file(args.nm_ids_file)])
    brand_names = [value.strip() for value in args.brand_name if value.strip()]
    subject_ids = split_int_values(args.subject_id)
    tag_ids = split_int_values(args.tag_id)

    run_id = new_run_id("wb_sales_funnel_products")
    snapshot_ts = datetime.now().isoformat(timespec="seconds")
    fetched_at = datetime.now().isoformat(timespec="seconds")
    output_dir = (
        Path(args.output_dir)
        if args.output_dir
        else Path("output") / "sales_funnel_products" / args.token_owner / f"run_{now_stamp()}"
    )
    output_dir.mkdir(parents=True, exist_ok=True)

    all_rows: list[dict] = []
    page = 0
    offset = args.start_offset

    while True:
        if args.max_pages and page >= args.max_pages:
            print(f"Reached max pages: {args.max_pages}")
            break
        page += 1
        payload = {
            "selectedPeriod": {"start": date_from, "end": date_to},
            "pastPeriod": {"start": past_start, "end": past_end},
            "nmIds": nm_ids,
            "brandNames": brand_names,
            "subjectIds": subject_ids,
            "tagIds": tag_ids,
            "skipDeletedNm": bool(args.skip_deleted_nm),
            "orderBy": {"field": args.order_field, "mode": args.order_mode},
            "limit": limit,
            "offset": offset,
        }
        print("=" * 80)
        print(f"owner={args.token_owner} page={page} offset={offset} limit={limit} period={date_from}..{date_to}")

        status, data, raw = post_json(SALES_FUNNEL_PRODUCTS_URL, token, payload)
        print(f"STATUS: {status}")

        if status in {0, 429}:
            print(f"Retryable request failure status={status}. Sleeping {args.retry_429_seconds} sec...")
            time.sleep(args.retry_429_seconds)
            page -= 1
            continue
        if status != 200:
            write_json(output_dir / "error_response.json", {"status": status, "body": raw, "payload": payload})
            raise SystemExit(f"WB sales-funnel products request failed with status {status}. See {output_dir / 'error_response.json'}")

        products = extract_products(data)
        if args.save_raw_pages:
            write_json(output_dir / "raw" / f"page_{page:05d}_offset_{offset}.json", data)

        if not products:
            print("Empty products response. Export finished.")
            break

        for item in products:
            if not isinstance(item, dict):
                continue
            row = product_to_row(item)
            row.update(
                {
                    "token_owner": args.token_owner,
                    "token_env": token_env,
                    "run_id": run_id,
                    "snapshot_ts": snapshot_ts,
                    "source_name": "analytics.sales_funnel_products",
                    "request_selected_start": date_from,
                    "request_selected_end": date_to,
                    "request_past_start": past_start,
                    "request_past_end": past_end,
                    "request_order_field": args.order_field,
                    "request_order_mode": args.order_mode,
                    "request_skip_deleted_nm": int(bool(args.skip_deleted_nm)),
                    "fetched_at": fetched_at,
                    "page": page,
                    "offset": offset,
                    "limit": limit,
                }
            )
            row["raw_hash"] = stable_hash({key: value for key, value in row.items() if key != "raw_hash"})
            all_rows.append(row)

        print(f"Rows in response: {len(products)}")
        print(f"Rows accumulated: {len(all_rows)}")

        if len(products) < limit:
            print("Last page detected.")
            break
        offset += limit
        if args.sleep_seconds > 0:
            time.sleep(args.sleep_seconds)

    out_csv = output_dir / f"wb_sales_funnel_products_{date_from}_{date_to}.csv"
    write_csv(out_csv, all_rows)
    write_json(
        output_dir / "run_manifest.json",
        {
            "status": "completed",
            "run_id": run_id,
            "snapshot_ts": snapshot_ts,
            "token_owner": args.token_owner,
            "token_env": token_env,
            "endpoint": SALES_FUNNEL_PRODUCTS_URL,
            "selected_period": {"start": date_from, "end": date_to},
            "past_period": {"start": past_start, "end": past_end},
            "filters": {
                "nmIds_count": len(nm_ids),
                "brandNames": brand_names,
                "subjectIds": subject_ids,
                "tagIds": tag_ids,
                "skipDeletedNm": bool(args.skip_deleted_nm),
            },
            "limit": limit,
            "start_offset": args.start_offset,
            "pages": page,
            "rows": len(all_rows),
            "output_csv": str(out_csv.resolve()),
        },
    )
    print("=" * 80)
    print(f"Done: {output_dir.resolve()}")
    print(f"Rows: {len(all_rows)}")
    print(f"CSV: {out_csv.resolve()}")


if __name__ == "__main__":
    main()
