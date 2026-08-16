from __future__ import annotations

import argparse
import json
import time
from datetime import datetime
from pathlib import Path

from run_wb_finance_sales_reports import (
    DEFAULT_ENV_FILE,
    load_env_file,
    new_run_id,
    normalize_date_to,
    post_json,
    resolve_token,
    stable_hash,
    write_csv,
    write_json,
)


FINANCE_LIST_URL = "https://finance-api.wildberries.ru/api/finance/v1/sales-reports/list"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Fetch the WB Finance sales report registry used as an accounting control.")
    parser.add_argument("--token-owner", required=True)
    parser.add_argument("--token-env", default="")
    parser.add_argument("--tokens-file", default="")
    parser.add_argument("--env-file", default=str(DEFAULT_ENV_FILE))
    parser.add_argument("--date-from", required=True)
    parser.add_argument("--date-to", required=True)
    parser.add_argument("--allow-future-date", action="store_true")
    parser.add_argument("--period", default="weekly", choices=["daily", "weekly"])
    parser.add_argument("--limit", type=int, default=1000)
    parser.add_argument("--max-retries", type=int, default=4)
    parser.add_argument("--retry-429-seconds", type=float, default=61.0)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--save-raw-pages", action="store_true")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    load_env_file(Path(args.env_file))
    token_env, token = resolve_token(args)
    date_to = normalize_date_to(args.date_to, args.allow_future_date)
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    run_id = new_run_id("wb_finance_reports_list")
    snapshot_ts = datetime.now().isoformat(timespec="seconds")
    rows: list[dict] = []
    offset = 0
    page = 0
    page_files: list[str] = []

    while True:
        page += 1
        payload = {
            "dateFrom": args.date_from,
            "dateTo": date_to,
            "limit": args.limit,
            "offset": offset,
            "period": args.period,
        }
        retry = 0
        while True:
            status, data, raw = post_json(FINANCE_LIST_URL, token, payload)
            if status == 429 and retry < args.max_retries:
                retry += 1
                time.sleep(args.retry_429_seconds)
                continue
            if status >= 500 and retry < args.max_retries:
                retry += 1
                time.sleep(min(60.0, 2.0 ** retry))
                continue
            break
        if status != 200 or not isinstance(data, list):
            write_json(output_dir / "error_response.json", {"status": status, "payload": payload, "body": raw[:2000]})
            raise RuntimeError(f"Finance list request failed: owner={args.token_owner}, status={status}")
        if args.save_raw_pages:
            page_path = output_dir / f"finance_list_page_{page:04d}.json"
            write_json(page_path, data)
            page_files.append(str(page_path.resolve()))
        fetched_at = datetime.now().isoformat(timespec="seconds")
        for item in data:
            rows.append({
                "token_owner": args.token_owner,
                "token_env": token_env,
                "request_date_from": args.date_from,
                "request_date_to": date_to,
                "request_period": args.period,
                "fetched_at": fetched_at,
                "page": page,
                "run_id": run_id,
                "snapshot_ts": snapshot_ts,
                "source_name": "finance_sales_reports_list",
                "raw_hash": stable_hash(item),
                **item,
            })
        if len(data) < args.limit:
            break
        offset += args.limit

    output_csv = output_dir / f"wb_sales_reports_list_{args.token_owner}_{args.date_from}_{date_to}_{args.period}.csv"
    write_csv(output_csv, rows)
    manifest = {
        "status": "completed",
        "run_id": run_id,
        "snapshot_ts": snapshot_ts,
        "source_name": "finance_sales_reports_list",
        "token_owner": args.token_owner,
        "token_env": token_env,
        "date_from": args.date_from,
        "date_to": date_to,
        "period": args.period,
        "row_count": len(rows),
        "report_ids": sorted({str(row.get("reportId")) for row in rows}),
        "output_csv": str(output_csv.resolve()),
        "raw_pages": page_files,
    }
    write_json(output_dir / "run_manifest.json", manifest)
    print(f"Finance list completed: owner={args.token_owner}, reports={len(rows)}, csv={output_csv.resolve()}")


if __name__ == "__main__":
    main()
