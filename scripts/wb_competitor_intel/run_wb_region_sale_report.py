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


REGION_SALE_URL = "https://seller-analytics-api.wildberries.ru/api/v1/analytics/region-sale"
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
    parser = argparse.ArgumentParser(description="Fetch WB seller analytics region-sale report to CSV.")
    parser.add_argument("--token-owner", required=True, help="Human readable owner id, e.g. self or friend_tulle.")
    parser.add_argument("--token-env", default="", help="Environment variable with WB token.")
    parser.add_argument("--tokens-file", default="", help="CSV with token_owner,token_env columns.")
    parser.add_argument("--date-from", default=default_date_from(), help="Report period start, YYYY-MM-DD. Max period is 31 days.")
    parser.add_argument("--date-to", default=default_date_to(), help="Report period end, YYYY-MM-DD. Max period is 31 days.")
    parser.add_argument("--sleep-seconds", type=float, default=10.5, help="Sleep after request. WB limit is 1 request per 10 seconds.")
    parser.add_argument("--retry-429-seconds", type=float, default=61.0, help="Sleep after HTTP 429.")
    parser.add_argument("--max-retries", type=int, default=5, help="Max retries after 429/5xx.")
    parser.add_argument("--output-dir", default="", help="Output directory. Default: output/region_sale_report/<owner>/run_<stamp>.")
    parser.add_argument("--save-raw-pages", action="store_true", help="Save raw JSON response.")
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
    token_env = args.token_env.strip() or read_tokens_file(args.tokens_file).get(args.token_owner, "")
    if not token_env:
        token_env = f"WB_ANALYTICS_{args.token_owner.upper()}_TOKEN"
    token = os.getenv(token_env, "").strip()
    if not token:
        raise SystemExit(f"Token for owner '{args.token_owner}' not found. Set {token_env} or pass --token-env.")
    return token_env, token


def validate_period(date_from: str, date_to: str) -> None:
    start = date.fromisoformat(date_from)
    end = date.fromisoformat(date_to)
    if start > end:
        raise SystemExit(f"date-from must be <= date-to: {date_from} > {date_to}")
    inclusive_days = (end - start).days + 1
    if inclusive_days > 31:
        raise SystemExit(f"Region-sale report supports maximum 31 days. Requested {inclusive_days}: {date_from}..{date_to}.")


def get_json(url: str, token: str, params: list[tuple[str, object]]) -> tuple[int, object | None, str]:
    request = Request(f"{url}?{urlencode(params, doseq=True)}", headers={"Authorization": token}, method="GET")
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


def write_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames: list[str] = []
    seen: set[str] = set()
    preferred = [
        "run_id",
        "snapshot_ts",
        "source_name",
        "raw_hash",
        "token_owner",
        "token_env",
        "fetched_at",
        "request_date_from",
        "request_date_to",
        "nmID",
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


def row_with_hash(row: dict) -> dict:
    row["raw_hash"] = stable_hash({k: v for k, v in row.items() if k != "raw_hash"})
    return row


def main() -> None:
    args = parse_args()
    validate_period(args.date_from, args.date_to)
    token_env, token = resolve_token(args)
    run_id = new_run_id("wb_region_sale_report")
    snapshot_ts = datetime.now().isoformat(timespec="seconds")
    output_dir = Path(args.output_dir) if args.output_dir else Path("output") / "region_sale_report" / args.token_owner / f"run_{now_stamp()}"
    output_dir.mkdir(parents=True, exist_ok=True)

    params = [("dateFrom", args.date_from), ("dateTo", args.date_to)]
    errors: list[dict] = []
    status = 0
    data = None
    raw = ""
    for attempt in range(1, max(1, args.max_retries) + 1):
        status, data, raw = get_json(REGION_SALE_URL, token, params)
        if status == 200 and isinstance(data, dict):
            break
        errors.append({"endpoint": "analytics.region_sale", "status": status, "error": raw[:1000], "attempt": attempt})
        if status == 429:
            time.sleep(args.retry_429_seconds)
        elif 500 <= status < 600:
            time.sleep(min(args.retry_429_seconds, 10.0))
        else:
            break

    if args.save_raw_pages:
        write_json(output_dir / "raw" / "region_sale_report.json", {"status": status, "data": data, "raw": raw})

    rows: list[dict] = []
    if status == 200 and isinstance(data, dict):
        fetched_at = datetime.now().isoformat(timespec="seconds")
        for item in data.get("report") or []:
            row = {
                "run_id": run_id,
                "snapshot_ts": snapshot_ts,
                "source_name": "analytics.region_sale",
                "raw_hash": "",
                "token_owner": args.token_owner,
                "token_env": token_env,
                "fetched_at": fetched_at,
                "request_date_from": args.date_from,
                "request_date_to": args.date_to,
                **item,
            }
            rows.append(row_with_hash(row))

    write_csv(output_dir / f"wb_region_sale_report_{args.token_owner}_{now_stamp()}.csv", rows)
    write_csv(output_dir / "wb_region_sale_report_errors.csv", errors)
    write_json(
        output_dir / "run_manifest.json",
        {"run_id": run_id, "snapshot_ts": snapshot_ts, "date_from": args.date_from, "date_to": args.date_to, "rows": len(rows), "errors": len(errors)},
    )
    if args.sleep_seconds > 0:
        time.sleep(args.sleep_seconds)
    print(f"Rows: {len(rows)} Errors: {len(errors)}")


if __name__ == "__main__":
    main()
