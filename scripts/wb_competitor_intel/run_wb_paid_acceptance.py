from __future__ import annotations

import argparse
import os
import time
import uuid
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlencode

from run_wb_paid_storage import (
    DEFAULT_ENV_FILE,
    date_windows,
    load_env_file,
    request_json,
    stable_hash,
    status_from,
    task_id_from,
    write_csv,
    write_json,
)


PAID_ACCEPTANCE_URL = "https://seller-analytics-api.wildberries.ru/api/v1/acceptance_report"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Fetch WB paid acceptance detail to CSV.")
    parser.add_argument("--token-owner", required=True)
    parser.add_argument("--token-env", default="")
    parser.add_argument("--env-file", default=str(DEFAULT_ENV_FILE))
    parser.add_argument("--date-from", required=True)
    parser.add_argument("--date-to", required=True)
    parser.add_argument("--window-days", type=int, default=31)
    parser.add_argument("--poll-seconds", type=float, default=5.0)
    parser.add_argument("--max-polls", type=int, default=60)
    parser.add_argument("--retry-429-seconds", type=float, default=15.0)
    parser.add_argument("--max-retries", type=int, default=4)
    parser.add_argument("--output-dir", default="")
    parser.add_argument("--save-raw-pages", action="store_true")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    loaded = load_env_file(Path(args.env_file))
    print(f"Loaded environment variable names: {loaded}")
    token_env = args.token_env or f"WB_STATISTICS_{args.token_owner.upper()}_TOKEN"
    token = os.getenv(token_env, "").strip()
    if not token:
        raise SystemExit(f"Token for owner '{args.token_owner}' not found in {token_env}.")
    date_from = date.fromisoformat(args.date_from)
    date_to = min(date.fromisoformat(args.date_to), date.today())
    if date_from > date_to:
        raise SystemExit("date-from must not be after date-to")

    run_id = f"wb_paid_acceptance_{datetime.now():%Y%m%d_%H%M%S}_{uuid.uuid4().hex[:8]}"
    snapshot_ts = datetime.now().isoformat(timespec="seconds")
    output_dir = Path(args.output_dir) if args.output_dir else Path("output") / "paid_acceptance" / args.token_owner / run_id
    output_dir.mkdir(parents=True, exist_ok=True)
    rows: list[dict[str, object]] = []
    errors: list[dict[str, object]] = []
    raw_pages: list[str] = []
    windows = date_windows(date_from, date_to, min(31, max(1, args.window_days)))

    for index, (window_from, window_to) in enumerate(windows, start=1):
        query = urlencode({"dateFrom": window_from.isoformat(), "dateTo": window_to.isoformat()})
        status, created, raw = request_json(
            f"{PAID_ACCEPTANCE_URL}?{query}", token,
            max_retries=args.max_retries, retry_429_seconds=args.retry_429_seconds,
        )
        task_id = task_id_from(created)
        if status != 200 or not task_id:
            errors.append({"stage": "create", "window": f"{window_from}..{window_to}", "status": status, "body": raw[:1000]})
            continue
        print(f"owner={args.token_owner} window={window_from}..{window_to} task={task_id}")

        final_status = ""
        for _ in range(args.max_polls):
            poll_status, poll_payload, poll_raw = request_json(
                f"{PAID_ACCEPTANCE_URL}/tasks/{task_id}/status", token,
                max_retries=args.max_retries, retry_429_seconds=args.retry_429_seconds,
            )
            final_status = status_from(poll_payload)
            if poll_status != 200:
                errors.append({"stage": "status", "task_id": task_id, "status": poll_status, "body": poll_raw[:1000]})
                break
            if final_status in {"done", "success", "completed", "ready"}:
                break
            if final_status in {"error", "failed", "cancelled", "canceled"}:
                errors.append({"stage": "status", "task_id": task_id, "status": final_status})
                break
            time.sleep(args.poll_seconds)
        if final_status not in {"done", "success", "completed", "ready"}:
            if not any(item.get("task_id") == task_id for item in errors):
                errors.append({"stage": "status_timeout", "task_id": task_id, "status": final_status})
            continue

        download_status, payload, download_raw = request_json(
            f"{PAID_ACCEPTANCE_URL}/tasks/{task_id}/download", token,
            max_retries=args.max_retries, retry_429_seconds=args.retry_429_seconds,
        )
        if download_status == 204:
            payload = []
        if download_status not in {200, 204} or not isinstance(payload, list):
            errors.append({"stage": "download", "task_id": task_id, "status": download_status, "body": download_raw[:1000]})
            continue
        if args.save_raw_pages:
            raw_path = output_dir / "raw" / f"window_{index:03d}_{window_from}_{window_to}.json"
            write_json(raw_path, payload)
            raw_pages.append(str(raw_path.resolve()))
        for item in payload:
            if not isinstance(item, dict):
                continue
            enriched: dict[str, object] = {
                "token_owner": args.token_owner,
                "token_env": token_env,
                "request_date_from": window_from.isoformat(),
                "request_date_to": window_to.isoformat(),
                "fetched_at": snapshot_ts,
                "run_id": run_id,
                "snapshot_ts": snapshot_ts,
                "source_name": "seller_analytics.paid_acceptance",
                "raw_hash": stable_hash(item),
            }
            enriched.update(item)
            rows.append(enriched)

    deduped = list({str(row["raw_hash"]): row for row in rows}.values())
    output_csv = output_dir / f"wb_paid_acceptance_{args.token_owner}_{date_from}_{date_to}.csv"
    write_csv(output_csv, deduped)
    manifest = {
        "status": "completed" if not errors else "partial",
        "run_id": run_id, "snapshot_ts": snapshot_ts, "token_owner": args.token_owner,
        "token_env": token_env, "date_from": date_from, "date_to": date_to,
        "windows": len(windows), "rows_received": len(rows), "rows": len(deduped),
        "duplicates_removed": len(rows) - len(deduped), "output_csv": str(output_csv.resolve()),
        "raw_pages": raw_pages, "errors": errors, "source_url": PAID_ACCEPTANCE_URL,
    }
    write_json(output_dir / "run_manifest.json", manifest)
    if errors:
        write_csv(output_dir / "errors.csv", errors)
        raise SystemExit(f"Paid acceptance collector finished partially for {args.token_owner}; see run_manifest.json")
    print(f"Completed paid acceptance: owner={args.token_owner}, rows={len(deduped)}, csv={output_csv.resolve()}")


if __name__ == "__main__":
    main()
