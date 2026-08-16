from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import time
import uuid
from datetime import date, datetime
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


FINANCE_DETAIL_URL = "https://finance-api.wildberries.ru/api/finance/v1/sales-reports/detailed"
HTTP_TIMEOUT = 120
DEFAULT_ENV_FILE = Path(r"C:\Users\vivar\wb_promotion\.env")


def today_iso() -> str:
    return date.today().isoformat()


def now_stamp() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S")


def stable_hash(value) -> str:
    blob = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def new_run_id(prefix: str) -> str:
    return f"{prefix}_{now_stamp()}_{uuid.uuid4().hex[:8]}"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Fetch WB finance detailed sales reports to CSV.")
    parser.add_argument("--token-owner", required=True, help="Human readable owner id, e.g. self or friend_tulle.")
    parser.add_argument("--token-env", default="", help="Environment variable with WB token.")
    parser.add_argument("--tokens-file", default="", help="CSV with token_owner,token_env columns.")
    parser.add_argument("--env-file", default=str(DEFAULT_ENV_FILE), help="Optional .env file; secret values are never printed.")
    parser.add_argument("--date-from", default="2024-05-01", help="Report dateFrom, YYYY-MM-DD.")
    parser.add_argument("--date-to", default=today_iso(), help="Report dateTo, YYYY-MM-DD. Defaults to today.")
    parser.add_argument("--allow-future-date", action="store_true", help="Do not clamp date-to to today.")
    parser.add_argument("--period", default="weekly", choices=["daily", "weekly"], help="WB report period.")
    parser.add_argument("--limit", type=int, default=100000, help="WB page limit.")
    parser.add_argument("--start-rrd-id", type=int, default=0, help="Initial rrdId cursor.")
    parser.add_argument("--sleep-seconds", type=float, default=61.0, help="Sleep between successful requests.")
    parser.add_argument("--retry-429-seconds", type=float, default=61.0, help="Sleep after HTTP 429.")
    parser.add_argument("--max-pages", type=int, default=0, help="Safety cap; 0 means unlimited.")
    parser.add_argument("--max-retries", type=int, default=4, help="Retries for network errors and HTTP 5xx.")
    parser.add_argument("--output-dir", default="", help="Output directory. Default: output/finance_sales_reports/<owner>/run_<stamp>.")
    parser.add_argument("--save-raw-pages", action="store_true", help="Save each response page as raw JSON.")
    return parser.parse_args()


def clean_env_value(value: str) -> str:
    return value.strip().strip('"').strip("'")


def load_env_file(path: Path) -> list[str]:
    if not path.exists():
        return []
    loaded: list[str] = []
    for raw_line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        name = name.strip()
        if not name or not name.replace("_", "").isalnum() or name[0].isdigit():
            continue
        if name not in os.environ:
            os.environ[name] = clean_env_value(value)
        loaded.append(name)
    return loaded


def read_tokens_file(path: str) -> dict[str, str]:
    if not path:
        return {}
    source = Path(path)
    if not source.exists():
        raise FileNotFoundError(f"Tokens file not found: {source}")
    with source.open("r", newline="", encoding="utf-8-sig") as file:
        rows = csv.DictReader(file)
        result = {}
        for row in rows:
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
        token_env = f"WB_FINANCE_{args.token_owner.upper()}_TOKEN"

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
    current = date.today()
    if requested > current:
        print(f"WARNING: date-to {value} is in the future; using today {current.isoformat()} instead.")
        return current.isoformat()
    return value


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


def extract_rrd_id(row: dict) -> int | None:
    for key in ("rrdId", "rrd_id", "rrd_id_", "rrdID"):
        value = row.get(key)
        if value not in (None, ""):
            try:
                return int(value)
            except (TypeError, ValueError):
                return None
    return None


def write_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = []
    seen = set()
    preferred = [
        "token_owner",
        "token_env",
        "request_date_from",
        "request_date_to",
        "request_period",
        "fetched_at",
        "page",
    ]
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


def main() -> None:
    args = parse_args()
    loaded_names = load_env_file(Path(args.env_file)) if args.env_file else []
    if loaded_names:
        print(f"Loaded environment variables: {len(loaded_names)}")
    token_env, token = resolve_token(args)
    date_to = normalize_date_to(args.date_to, args.allow_future_date)
    run_id = new_run_id("wb_finance_sales_reports")
    snapshot_ts = datetime.now().isoformat(timespec="seconds")

    output_dir = (
        Path(args.output_dir)
        if args.output_dir
        else Path("output") / "finance_sales_reports" / args.token_owner / f"run_{now_stamp()}"
    )
    output_dir.mkdir(parents=True, exist_ok=True)

    all_rows: list[dict] = []
    rrd_id = args.start_rrd_id
    page = 0
    fetched_at = datetime.now().isoformat(timespec="seconds")
    completed = False
    page_files: list[str] = []

    while True:
        if args.max_pages and page >= args.max_pages:
            print(f"Reached max pages: {args.max_pages}")
            break
        page += 1
        payload = {
            "dateFrom": args.date_from,
            "dateTo": date_to,
            "limit": args.limit,
            "rrdId": rrd_id,
            "period": args.period,
        }
        print("=" * 80)
        print(f"owner={args.token_owner} page={page} rrdId={rrd_id}")

        retry = 0
        while True:
            try:
                status, data, raw = post_json(FINANCE_DETAIL_URL, token, payload)
            except RuntimeError as exc:
                retry += 1
                if retry > args.max_retries:
                    write_json(output_dir / "error_response.json", {"error": str(exc), "payload": payload})
                    raise
                wait_seconds = min(60.0, 2.0 ** retry)
                print(f"Network error. Retry {retry}/{args.max_retries} after {wait_seconds:.0f} sec.")
                time.sleep(wait_seconds)
                continue
            if status >= 500 and retry < args.max_retries:
                retry += 1
                wait_seconds = min(60.0, 2.0 ** retry)
                print(f"Server error {status}. Retry {retry}/{args.max_retries} after {wait_seconds:.0f} sec.")
                time.sleep(wait_seconds)
                continue
            break
        print(f"STATUS: {status}")

        if status == 204:
            print("No more data.")
            completed = True
            break
        if status == 429:
            print(f"Rate limit. Sleeping {args.retry_429_seconds} sec...")
            time.sleep(args.retry_429_seconds)
            page -= 1
            continue
        if status != 200:
            write_json(output_dir / "error_response.json", {"status": status, "body": raw, "payload": payload})
            raise SystemExit(f"WB finance request failed with status {status}. See {output_dir / 'error_response.json'}")
        if not isinstance(data, list) or not data:
            print("Empty response.")
            break

        if args.save_raw_pages:
            page_path = output_dir / "raw" / f"page_{page:05d}_rrd_{rrd_id}.json"
            write_json(page_path, data)
            page_files.append(str(page_path.resolve()))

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
                    "source_name": "finance.sales_reports_detailed",
                    "request_date_from": args.date_from,
                    "request_date_to": date_to,
                    "request_period": args.period,
                    "fetched_at": fetched_at,
                    "page": page,
                }
            )
            enriched["raw_hash"] = stable_hash(row)
            all_rows.append(enriched)

        next_rrd_id = extract_rrd_id(data[-1])
        if next_rrd_id is None:
            raise KeyError(f"rrdId not found in last row. Fields: {list(data[-1].keys())}")
        print(f"Rows in response: {len(data)}")
        print(f"Rows accumulated: {len(all_rows)}")
        print(f"Next rrdId: {next_rrd_id}")

        if next_rrd_id == rrd_id:
            raise ValueError(f"rrdId did not change: {rrd_id}. Stopping to avoid infinite loop.")
        rrd_id = next_rrd_id

        if args.sleep_seconds > 0:
            time.sleep(args.sleep_seconds)

    deduped_rows: list[dict] = []
    seen_hashes: set[str] = set()
    for row in all_rows:
        row_hash = str(row.get("raw_hash", ""))
        if row_hash and row_hash in seen_hashes:
            continue
        seen_hashes.add(row_hash)
        deduped_rows.append(row)

    csv_path = output_dir / f"wb_sales_reports_detailed_{args.token_owner}_{args.date_from}_{date_to}.csv"
    write_csv(csv_path, deduped_rows)
    manifest = {
        "created_at": fetched_at,
        "run_id": run_id,
        "snapshot_ts": snapshot_ts,
        "token_owner": args.token_owner,
        "token_env": token_env,
        "date_from": args.date_from,
        "date_to": date_to,
        "period": args.period,
        "limit": args.limit,
        "start_rrd_id": args.start_rrd_id,
        "last_rrd_id": rrd_id,
        "status": "completed" if completed else "partial",
        "pages": page,
        "rows_received": len(all_rows),
        "rows": len(deduped_rows),
        "duplicates_removed": len(all_rows) - len(deduped_rows),
        "output_csv": str(csv_path.resolve()),
        "raw_pages": page_files,
        "source_url": FINANCE_DETAIL_URL,
    }
    write_json(output_dir / "run_manifest.json", manifest)

    print("=" * 80)
    print(f"Done: {output_dir.resolve()}")
    print(f"Status: {manifest['status']}")
    print(f"Rows: {len(deduped_rows)}")
    print(f"CSV: {csv_path.resolve()}")


if __name__ == "__main__":
    main()
