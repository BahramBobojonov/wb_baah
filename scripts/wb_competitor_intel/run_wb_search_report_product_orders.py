from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import time
import uuid
from collections import OrderedDict
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


PRODUCT_ORDERS_URL = "https://seller-analytics-api.wildberries.ru/api/v2/search-report/product/orders"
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
    return (date.today() - timedelta(days=6)).isoformat()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Fetch WB seller analytics product orders by search text to CSV.")
    parser.add_argument("--token-owner", required=True, help="Human readable owner id, e.g. self or friend_tulle.")
    parser.add_argument("--token-env", default="", help="Environment variable with WB token.")
    parser.add_argument("--tokens-file", default="", help="CSV with token_owner,token_env columns.")
    parser.add_argument("--date-from", default=default_date_from(), help="Period start, YYYY-MM-DD. Max period is 7 days.")
    parser.add_argument("--date-to", default=default_date_to(), help="Period end, YYYY-MM-DD. Max period is 7 days.")
    parser.add_argument("--allow-future-date", action="store_true", help="Do not clamp date-to to today.")
    parser.add_argument("--nm-id", action="append", default=[], help="nmId. Can be repeated or comma/space separated.")
    parser.add_argument("--nm-ids-file", default="", help="TXT/CSV file with nmId values.")
    parser.add_argument("--search-text", action="append", default=[], help="Search text. Can be repeated. Applies to every --nm-id.")
    parser.add_argument("--search-texts-file", default="", help="TXT/CSV file with search texts. If CSV has nmId,text columns, texts are mapped per nmId.")
    parser.add_argument(
        "--source-product-texts-csv",
        action="append",
        default=[],
        help="CSV from run_wb_search_report_product_texts.py. Can be repeated.",
    )
    parser.add_argument(
        "--source-product-texts-dir",
        default="",
        help="Directory with wb_search_report_product_search_texts_*.csv files.",
    )
    parser.add_argument("--max-nm-ids", type=int, default=0, help="Safety cap for nmIds; 0 means all.")
    parser.add_argument("--max-requests", type=int, default=0, help="Safety cap for product requests; 0 means all.")
    parser.add_argument("--max-search-texts-per-nm", type=int, default=30, help="Search texts per nmId. Standard max is 30, advanced max is 100.")
    parser.add_argument("--sleep-seconds", type=float, default=21.0, help="Sleep between successful requests. WB limit is usually 3 requests/min.")
    parser.add_argument("--retry-429-seconds", type=float, default=61.0, help="Sleep after HTTP 429.")
    parser.add_argument("--max-retries", type=int, default=5, help="Max retries per product after 429/5xx.")
    parser.add_argument("--continue-on-error", action="store_true", help="Write failed request info and continue instead of stopping.")
    parser.add_argument("--output-dir", default="", help="Output directory. Default: output/search_report_product_orders/<owner>/run_<stamp>.")
    parser.add_argument("--save-raw-pages", action="store_true", help="Save each response as raw JSON.")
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
        raise SystemExit(f"WB product orders method accepts maximum 7 days. Requested {inclusive_days}: {date_from}..{date_to}.")
    today = date.today()
    if start < today - timedelta(days=365) or end < today - timedelta(days=365):
        raise SystemExit("WB search report periods cannot be earlier than 365 days from today.")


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


def normalize_text(value) -> str:
    return " ".join(str(value or "").strip().split())


def add_text(mapping: OrderedDict[int, OrderedDict[str, None]], nm_id: int, text: str) -> None:
    query = normalize_text(text)
    if not query:
        return
    if nm_id not in mapping:
        mapping[nm_id] = OrderedDict()
    mapping[nm_id][query] = None


def add_nm(mapping: OrderedDict[int, OrderedDict[str, None]], nm_id: int) -> None:
    if nm_id not in mapping:
        mapping[nm_id] = OrderedDict()


def read_search_texts_file(path: str, mapping: OrderedDict[int, OrderedDict[str, None]], global_texts: OrderedDict[str, None]) -> None:
    if not path:
        return
    source = Path(path)
    if not source.exists():
        raise FileNotFoundError(f"search texts file not found: {source}")
    text = source.read_text(encoding="utf-8-sig", errors="replace")
    lines = text.splitlines()
    first_line = lines[0] if lines else ""
    delimiter = ";" if first_line.count(";") > first_line.count(",") else ","
    has_delimiter = delimiter in text
    header_tokens = {token.strip().lower() for token in first_line.split(delimiter)}
    if has_delimiter and {"text"}.issubset(header_tokens):
        with source.open("r", newline="", encoding="utf-8-sig") as file:
            reader = csv.DictReader(file, delimiter=delimiter)
            for row in reader:
                row_text = normalize_text(row.get("text") or row.get("search_text") or row.get("query") or "")
                nm = clean_nm_id(row.get("nmId") or row.get("nm_id") or row.get("nmid") or "")
                if nm:
                    add_text(mapping, int(nm), row_text)
                elif row_text:
                    global_texts[row_text] = None
    else:
        for line in lines:
            query = normalize_text(line)
            if query:
                global_texts[query] = None


def read_product_texts_csv(path: Path, mapping: OrderedDict[int, OrderedDict[str, None]]) -> None:
    delimiter = csv_delimiter(path)
    with path.open("r", newline="", encoding="utf-8-sig") as file:
        reader = csv.DictReader(file, delimiter=delimiter)
        for row in reader:
            nm = clean_nm_id(row.get("nmId") or row.get("nm_id") or row.get("nmid") or "")
            text = normalize_text(row.get("text") or row.get("search_text") or row.get("query") or "")
            if nm and text:
                add_text(mapping, int(nm), text)


def resolve_nm_texts(args: argparse.Namespace) -> OrderedDict[int, list[str]]:
    mapping: OrderedDict[int, OrderedDict[str, None]] = OrderedDict()
    global_texts: OrderedDict[str, None] = OrderedDict()

    for nm in split_int_values([*args.nm_id, *read_nm_ids_file(args.nm_ids_file)]):
        add_nm(mapping, nm)
    for text in args.search_text:
        query = normalize_text(text)
        if query:
            global_texts[query] = None
    read_search_texts_file(args.search_texts_file, mapping, global_texts)

    for csv_path in args.source_product_texts_csv:
        source = Path(csv_path)
        if not source.exists():
            raise FileNotFoundError(f"source product texts CSV not found: {source}")
        read_product_texts_csv(source, mapping)

    if args.source_product_texts_dir:
        source_dir = Path(args.source_product_texts_dir)
        if not source_dir.exists():
            raise FileNotFoundError(f"source product texts dir not found: {source_dir}")
        for path in sorted(source_dir.glob("wb_search_report_product_search_texts_*.csv")):
            read_product_texts_csv(path, mapping)

    if global_texts:
        for nm_id in list(mapping):
            for query in global_texts:
                add_text(mapping, nm_id, query)

    max_texts = args.max_search_texts_per_nm
    if max_texts < 1 or max_texts > 100:
        raise SystemExit("--max-search-texts-per-nm must be between 1 and 100. Standard tariff max is 30; advanced max is 100.")

    result: OrderedDict[int, list[str]] = OrderedDict()
    for nm_id, texts in mapping.items():
        selected = list(texts.keys())[:max_texts]
        if selected:
            result[nm_id] = selected
    if args.max_nm_ids and len(result) > args.max_nm_ids:
        limited = OrderedDict()
        for nm_id in list(result.keys())[: args.max_nm_ids]:
            limited[nm_id] = result[nm_id]
        result = limited
    return result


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


def response_data(data) -> dict:
    if isinstance(data, dict) and isinstance(data.get("data"), dict):
        return data["data"]
    return data if isinstance(data, dict) else {}


def add_hash(row: dict) -> dict:
    row["raw_hash"] = stable_hash({key: value for key, value in row.items() if key != "raw_hash"})
    return row


def base_meta(args: argparse.Namespace, token_env: str, run_id: str, snapshot_ts: str, request_index: int, nm_id: int, texts: list[str]) -> dict:
    return {
        "token_owner": args.token_owner,
        "token_env": token_env,
        "run_id": run_id,
        "snapshot_ts": snapshot_ts,
        "source_name": "analytics.search_report_product_orders",
        "request_period_start": args.date_from,
        "request_period_end": args.date_to,
        "fetched_at": datetime.now().isoformat(timespec="seconds"),
        "request_index": request_index,
        "nmId": nm_id,
        "searchTexts_count": len(texts),
        "searchTexts": json.dumps(texts, ensure_ascii=False, separators=(",", ":")),
    }


def parse_rows(parsed: dict, meta: dict) -> tuple[list[dict], list[dict]]:
    total_rows: list[dict] = []
    item_rows: list[dict] = []

    total = parsed.get("total") if isinstance(parsed.get("total"), list) else []
    for item in total:
        if not isinstance(item, dict):
            continue
        row = dict(meta)
        flatten("", item, row)
        total_rows.append(add_hash(row))

    items = parsed.get("items") if isinstance(parsed.get("items"), list) else []
    for item in items:
        if not isinstance(item, dict):
            continue
        text = normalize_text(item.get("text") or "")
        frequency = item.get("frequency")
        date_items = item.get("dateItems") if isinstance(item.get("dateItems"), list) else []
        if not date_items:
            row = dict(meta)
            row["text"] = text
            row["frequency"] = frequency
            row["dateItems_empty"] = 1
            item_rows.append(add_hash(row))
            continue
        for date_item in date_items:
            row = dict(meta)
            row["text"] = text
            row["frequency"] = frequency
            row["dateItems_empty"] = 0
            if isinstance(date_item, dict):
                flatten("", date_item, row)
            else:
                row["dateItem_value"] = date_item
            item_rows.append(add_hash(row))
    return total_rows, item_rows


def write_csv(path: Path, rows: list[dict], preferred: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames: list[str] = []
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
    args.date_to = normalize_date_to(args.date_to, args.allow_future_date)
    validate_period(args.date_from, args.date_to)
    token_env, token = resolve_token(args)
    nm_texts = resolve_nm_texts(args)
    if not nm_texts:
        raise SystemExit(
            "No nmId/searchTexts pairs found. Use --source-product-texts-dir, "
            "--source-product-texts-csv, or pass --nm-id with --search-text/--search-texts-file."
        )

    run_id = new_run_id("wb_search_report_product_orders")
    snapshot_ts = datetime.now().isoformat(timespec="seconds")
    output_dir = (
        Path(args.output_dir)
        if args.output_dir
        else Path("output") / "search_report_product_orders" / args.token_owner / f"run_{now_stamp()}"
    )
    output_dir.mkdir(parents=True, exist_ok=True)

    all_total_rows: list[dict] = []
    all_item_rows: list[dict] = []
    errors: list[dict] = []
    requests = list(nm_texts.items())
    if args.max_requests and len(requests) > args.max_requests:
        requests = requests[: args.max_requests]

    for request_index, (nm_id, texts) in enumerate(requests, start=1):
        payload = {
            "period": {"start": args.date_from, "end": args.date_to},
            "nmId": nm_id,
            "searchTexts": texts,
        }
        print("=" * 80)
        print(
            f"owner={args.token_owner} request={request_index}/{len(requests)} "
            f"nmId={nm_id} searchTexts={len(texts)} period={args.date_from}..{args.date_to}"
        )

        retries = 0
        while True:
            status, data, raw = post_json(PRODUCT_ORDERS_URL, token, payload)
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
            error = {"request_index": request_index, "status": status, "body": raw, "payload": payload}
            errors.append(error)
            write_json(output_dir / "errors" / f"request_{request_index:05d}_nm_{nm_id}.json", error)
            if not args.continue_on_error:
                write_json(output_dir / "error_response.json", error)
                raise SystemExit(
                    f"WB product orders request failed with status {status}. "
                    f"See {output_dir / 'error_response.json'}"
                )
            print(f"Request failed and was skipped. Errors: {len(errors)}")
            continue

        if args.save_raw_pages:
            write_json(output_dir / "raw" / f"request_{request_index:05d}_nm_{nm_id}.json", data)

        parsed = response_data(data)
        meta = base_meta(args, token_env, run_id, snapshot_ts, request_index, nm_id, texts)
        total_rows, item_rows = parse_rows(parsed, meta)
        all_total_rows.extend(total_rows)
        all_item_rows.extend(item_rows)
        print(f"Total rows in response: {len(total_rows)}")
        print(f"Item rows in response: {len(item_rows)}")
        print(f"Item rows accumulated: {len(all_item_rows)}")

        if request_index < len(requests) and args.sleep_seconds > 0:
            time.sleep(args.sleep_seconds)

    suffix = f"{args.date_from}_{args.date_to}"
    preferred = [
        "token_owner",
        "token_env",
        "run_id",
        "snapshot_ts",
        "source_name",
        "request_period_start",
        "request_period_end",
        "fetched_at",
        "request_index",
        "nmId",
        "searchTexts_count",
        "searchTexts",
        "text",
        "frequency",
        "dateItems_empty",
        "dt",
        "avgPosition",
        "orders",
        "raw_hash",
    ]
    write_csv(output_dir / f"wb_search_report_product_orders_total_{suffix}.csv", all_total_rows, preferred)
    write_csv(output_dir / f"wb_search_report_product_orders_items_{suffix}.csv", all_item_rows, preferred)
    write_json(
        output_dir / "run_manifest.json",
        {
            "run_id": run_id,
            "snapshot_ts": snapshot_ts,
            "token_owner": args.token_owner,
            "token_env": token_env,
            "endpoint": PRODUCT_ORDERS_URL,
            "period": {"start": args.date_from, "end": args.date_to},
            "nmIds_total": len(nm_texts),
            "requests": len(requests),
            "max_search_texts_per_nm": args.max_search_texts_per_nm,
            "rows": {
                "total": len(all_total_rows),
                "items": len(all_item_rows),
            },
            "errors": len(errors),
        },
    )
    print("=" * 80)
    print(f"Done: {output_dir.resolve()}")
    print(f"Total rows: {len(all_total_rows)}")
    print(f"Item rows: {len(all_item_rows)}")
    print(f"Errors: {len(errors)}")


if __name__ == "__main__":
    main()
