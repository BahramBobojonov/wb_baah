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
from urllib.parse import urlencode
from urllib.request import Request, urlopen


SALES_URL = "https://statistics-api.wildberries.ru/api/v1/supplier/sales"
HTTP_TIMEOUT = 120


def now_stamp() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S")


def stable_hash(value) -> str:
    blob = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def new_run_id(prefix: str) -> str:
    return f"{prefix}_{now_stamp()}_{uuid.uuid4().hex[:8]}"


def default_date_from() -> str:
    return (date.today() - timedelta(days=90)).isoformat()


def today_iso() -> str:
    return date.today().isoformat()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Fetch WB Statistics API supplier sales/returns to CSV.")
    parser.add_argument("--token-owner", required=True, help="Human readable owner id, e.g. self or friend_tulle.")
    parser.add_argument("--token-env", default="", help="Environment variable with WB token.")
    parser.add_argument("--tokens-file", default="", help="CSV with token_owner,token_env columns.")
    parser.add_argument("--date-from", default=default_date_from(), help="Initial dateFrom. Default: today minus 90 days.")
    parser.add_argument("--date-to", default="", help="Final date for flag=1 range export, YYYY-MM-DD. Ignored for flag=0.")
    parser.add_argument("--flag", type=int, choices=[0, 1], default=0, help="WB flag parameter. 0 = by lastChangeDate, 1 = exact sale date.")
    parser.add_argument("--sleep-seconds", type=float, default=61.0, help="Sleep between successful requests.")
    parser.add_argument("--retry-429-seconds", type=float, default=61.0, help="Sleep after HTTP 429.")
    parser.add_argument("--max-pages", type=int, default=0, help="Safety cap; 0 means unlimited.")
    parser.add_argument("--output-dir", default="", help="Output directory. Default: output/statistics_sales/<owner>/run_<stamp>.")
    parser.add_argument("--save-raw-pages", action="store_true", help="Save each response page as raw JSON.")
    parser.add_argument("--keep-duplicates", action="store_true", help="Do not dedupe final rows by saleID/srid.")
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
        token_env = f"WB_STATISTICS_{args.token_owner.upper()}_TOKEN"

    token = os.getenv(token_env, "").strip()
    if not token:
        raise SystemExit(
            f"Token for owner '{args.token_owner}' not found. "
            f"Set env var {token_env} or pass --token-env/--tokens-file."
        )
    return token_env, token


def get_json(url: str, token: str, params: dict) -> tuple[int, object | None, str]:
    request_url = f"{url}?{urlencode(params)}"
    request = Request(request_url, headers={"Authorization": token}, method="GET")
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


def parse_wb_datetime(value: str) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def sale_sort_key(row: dict) -> tuple[datetime, str, str]:
    changed = parse_wb_datetime(row.get("lastChangeDate", "")) or datetime.min
    return changed, str(row.get("saleID") or ""), str(row.get("srid") or "")


def dedupe_sales(rows: list[dict]) -> list[dict]:
    deduped: dict[tuple[str, str], dict] = {}
    no_key = []
    for row in rows:
        sale_id = str(row.get("saleID") or "").strip()
        srid = str(row.get("srid") or "").strip()
        if not sale_id and not srid:
            no_key.append(row)
            continue
        key = (sale_id, srid)
        current = deduped.get(key)
        if current is None or sale_sort_key(row) >= sale_sort_key(current):
            deduped[key] = row
    return [*deduped.values(), *no_key]


def write_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    preferred = [
        "token_owner",
        "token_env",
        "request_date_from",
        "request_flag",
        "fetched_at",
        "page",
        "date",
        "lastChangeDate",
        "saleID",
        "srid",
        "nmId",
    ]
    fieldnames = []
    seen = set()
    for key in preferred:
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
        writer.writerows(rows)


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


def date_only(value: str) -> date:
    text = str(value or "").strip()
    if "T" in text:
        text = text.split("T", 1)[0]
    return date.fromisoformat(text)


def flag1_dates(date_from: str, date_to: str) -> list[str]:
    start = date_only(date_from)
    end = date_only(date_to or date_from)
    if end < start:
        raise SystemExit(f"date-to {end.isoformat()} is earlier than date-from {start.isoformat()}")
    days = (end - start).days
    return [(start + timedelta(days=offset)).isoformat() for offset in range(days + 1)]


def main() -> None:
    args = parse_args()
    token_env, token = resolve_token(args)
    run_id = new_run_id("wb_statistics_sales")
    snapshot_ts = datetime.now().isoformat(timespec="seconds")
    output_dir = (
        Path(args.output_dir)
        if args.output_dir
        else Path("output") / "statistics_sales" / args.token_owner / f"run_{now_stamp()}"
    )
    output_dir.mkdir(parents=True, exist_ok=True)

    all_rows: list[dict] = []
    cursor = args.date_from
    flag1_queue = flag1_dates(args.date_from, args.date_to) if args.flag == 1 else []
    page = 0
    fetched_at = datetime.now().isoformat(timespec="seconds")
    seen_cursors = set()

    while True:
        if args.max_pages and page >= args.max_pages:
            print(f"Reached max pages: {args.max_pages}")
            break
        page += 1
        if args.flag == 1:
            if not flag1_queue:
                break
            cursor = flag1_queue.pop(0)
        params = {"dateFrom": cursor, "flag": args.flag}
        print("=" * 80)
        print(f"owner={args.token_owner} page={page} dateFrom={cursor} flag={args.flag}")

        status, data, raw = get_json(SALES_URL, token, params)
        print(f"STATUS: {status}")

        if status == 429:
            print(f"Rate limit. Sleeping {args.retry_429_seconds} sec...")
            time.sleep(args.retry_429_seconds)
            page -= 1
            continue
        if status != 200:
            write_json(output_dir / "error_response.json", {"status": status, "body": raw, "params": params})
            raise SystemExit(f"WB sales request failed with status {status}. See {output_dir / 'error_response.json'}")
        if not isinstance(data, list) or not data:
            print("Empty response. Sales and returns are fully exported.")
            break

        if args.save_raw_pages:
            write_json(output_dir / "raw" / f"page_{page:05d}_{cursor.replace(':', '-')}.json", data)

        for row in data:
            if not isinstance(row, dict):
                continue
            enriched = dict(row)
            enriched.update(
                {
                    "token_owner": args.token_owner,
                    "token_env": token_env,
                    "run_id": run_id,
                    "snapshot_ts": snapshot_ts,
                    "source_name": "statistics.sales",
                    "request_date_from": args.date_from,
                    "request_flag": args.flag,
                    "fetched_at": fetched_at,
                    "page": page,
                }
            )
            enriched["raw_hash"] = stable_hash({key: value for key, value in enriched.items() if key != "raw_hash"})
            all_rows.append(enriched)

        print(f"Rows in response: {len(data)}")
        print(f"Rows accumulated: {len(all_rows)}")

        if args.flag == 1:
            if args.sleep_seconds > 0 and flag1_queue:
                time.sleep(args.sleep_seconds)
            continue

        last_row = data[-1]
        next_cursor = str(last_row.get("lastChangeDate") or "").strip()
        if not next_cursor:
            raise KeyError(f"lastChangeDate not found in last row. Fields: {list(last_row.keys())}")
        print(f"Next dateFrom: {next_cursor}")

        if next_cursor in seen_cursors or next_cursor == cursor:
            print("Cursor did not advance. Stopping to avoid infinite loop; final CSV will be deduped.")
            break
        seen_cursors.add(cursor)
        cursor = next_cursor

        if args.sleep_seconds > 0:
            time.sleep(args.sleep_seconds)

    rows_to_write = all_rows if args.keep_duplicates else dedupe_sales(all_rows)
    csv_path = output_dir / f"wb_supplier_sales_{args.token_owner}_{args.date_from.replace(':', '-')}.csv"
    write_csv(csv_path, rows_to_write)
    manifest = {
        "created_at": fetched_at,
        "run_id": run_id,
        "snapshot_ts": snapshot_ts,
        "token_owner": args.token_owner,
        "token_env": token_env,
        "date_from": args.date_from,
        "date_to": args.date_to,
        "flag": args.flag,
        "last_cursor": cursor,
        "raw_rows": len(all_rows),
        "rows": len(rows_to_write),
        "deduped_by_sale_id_srid": not args.keep_duplicates,
        "output_csv": str(csv_path.resolve()),
        "source_url": SALES_URL,
    }
    write_json(output_dir / "run_manifest.json", manifest)

    print("=" * 80)
    print(f"Done: {output_dir.resolve()}")
    print(f"Raw rows: {len(all_rows)}")
    print(f"CSV rows: {len(rows_to_write)}")
    print(f"CSV: {csv_path.resolve()}")


if __name__ == "__main__":
    main()
