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


PAID_STORAGE_URL = "https://seller-analytics-api.wildberries.ru/api/v1/paid_storage"
HTTP_TIMEOUT = 120
DEFAULT_ENV_FILE = Path(r"C:\Users\vivar\wb_promotion\.env")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Fetch WB paid storage detail to CSV.")
    parser.add_argument("--token-owner", required=True)
    parser.add_argument("--token-env", default="")
    parser.add_argument("--env-file", default=str(DEFAULT_ENV_FILE))
    parser.add_argument("--date-from", required=True)
    parser.add_argument("--date-to", required=True)
    parser.add_argument("--window-days", type=int, default=8)
    parser.add_argument("--poll-seconds", type=float, default=5.0)
    parser.add_argument("--max-polls", type=int, default=60)
    parser.add_argument("--retry-429-seconds", type=float, default=15.0)
    parser.add_argument("--max-retries", type=int, default=4)
    parser.add_argument("--output-dir", default="")
    parser.add_argument("--save-raw-pages", action="store_true")
    return parser.parse_args()


def clean_env_value(value: str) -> str:
    return value.strip().strip('"').strip("'")


def load_env_file(path: Path) -> int:
    if not path.exists():
        return 0
    count = 0
    for raw_line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        name = name.strip()
        if name and name.replace("_", "").isalnum() and not name[0].isdigit():
            os.environ.setdefault(name, clean_env_value(value))
            count += 1
    return count


def stable_hash(value: object) -> str:
    blob = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def request_json(url: str, token: str, *, max_retries: int, retry_429_seconds: float) -> tuple[int, object, str]:
    retry = 0
    while True:
        request = Request(url, headers={"Authorization": token}, method="GET")
        try:
            with urlopen(request, timeout=HTTP_TIMEOUT) as response:
                status = response.status
                raw = response.read().decode("utf-8", errors="replace")
        except HTTPError as exc:
            status = exc.code
            raw = exc.read().decode("utf-8", errors="replace")
        except URLError as exc:
            retry += 1
            if retry > max_retries:
                raise RuntimeError(f"Request failed after retries: {exc}") from exc
            time.sleep(min(60.0, 2.0**retry))
            continue
        if status == 429 and retry < max_retries:
            retry += 1
            time.sleep(retry_429_seconds)
            continue
        if status >= 500 and retry < max_retries:
            retry += 1
            time.sleep(min(60.0, 2.0**retry))
            continue
        try:
            payload = json.loads(raw) if raw else None
        except json.JSONDecodeError:
            payload = None
        return status, payload, raw


def task_id_from(payload: object) -> str:
    if not isinstance(payload, dict):
        return ""
    data = payload.get("data")
    if isinstance(data, dict):
        return str(data.get("taskId") or data.get("task_id") or "")
    return str(payload.get("taskId") or payload.get("task_id") or "")


def status_from(payload: object) -> str:
    if not isinstance(payload, dict):
        return ""
    data = payload.get("data")
    if isinstance(data, dict):
        return str(data.get("status") or "").casefold()
    return str(payload.get("status") or "").casefold()


def date_windows(date_from: date, date_to: date, window_days: int) -> list[tuple[date, date]]:
    result = []
    cursor = date_from
    span = max(1, window_days) - 1
    while cursor <= date_to:
        end = min(date_to, cursor + timedelta(days=span))
        result.append((cursor, end))
        cursor = end + timedelta(days=1)
    return result


def write_csv(path: Path, rows: list[dict[str, object]]) -> None:
    preferred = [
        "token_owner", "token_env", "request_date_from", "request_date_to", "fetched_at",
        "run_id", "snapshot_ts", "source_name", "raw_hash",
    ]
    fieldnames = list(preferred)
    seen = set(fieldnames)
    for row in rows:
        for key in row:
            if key not in seen:
                seen.add(key)
                fieldnames.append(key)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.DictWriter(file, fieldnames=fieldnames, delimiter=";")
        writer.writeheader()
        writer.writerows(rows)


def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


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

    run_id = f"wb_paid_storage_{datetime.now():%Y%m%d_%H%M%S}_{uuid.uuid4().hex[:8]}"
    snapshot_ts = datetime.now().isoformat(timespec="seconds")
    output_dir = Path(args.output_dir) if args.output_dir else Path("output") / "paid_storage" / args.token_owner / run_id
    output_dir.mkdir(parents=True, exist_ok=True)
    rows: list[dict[str, object]] = []
    errors: list[dict[str, object]] = []
    raw_pages: list[str] = []

    for index, (window_from, window_to) in enumerate(date_windows(date_from, date_to, args.window_days), start=1):
        query = urlencode({"dateFrom": window_from.isoformat(), "dateTo": window_to.isoformat()})
        status, created, raw = request_json(
            f"{PAID_STORAGE_URL}?{query}", token,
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
                f"{PAID_STORAGE_URL}/tasks/{task_id}/status", token,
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
            f"{PAID_STORAGE_URL}/tasks/{task_id}/download", token,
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
                "source_name": "seller_analytics.paid_storage",
                "raw_hash": stable_hash(item),
            }
            enriched.update(item)
            rows.append(enriched)

    deduped = list({str(row["raw_hash"]): row for row in rows}.values())
    output_csv = output_dir / f"wb_paid_storage_{args.token_owner}_{date_from}_{date_to}.csv"
    write_csv(output_csv, deduped)
    status = "completed" if not errors else "partial"
    manifest = {
        "status": status,
        "run_id": run_id,
        "snapshot_ts": snapshot_ts,
        "token_owner": args.token_owner,
        "token_env": token_env,
        "date_from": date_from,
        "date_to": date_to,
        "windows": len(date_windows(date_from, date_to, args.window_days)),
        "rows_received": len(rows),
        "rows": len(deduped),
        "duplicates_removed": len(rows) - len(deduped),
        "output_csv": str(output_csv.resolve()),
        "raw_pages": raw_pages,
        "errors": errors,
        "source_url": PAID_STORAGE_URL,
    }
    write_json(output_dir / "run_manifest.json", manifest)
    if errors:
        write_csv(output_dir / "errors.csv", errors)
        raise SystemExit(f"Paid storage collector finished partially for {args.token_owner}; see run_manifest.json")
    print(f"Completed paid storage: owner={args.token_owner}, rows={len(deduped)}, csv={output_csv.resolve()}")


if __name__ == "__main__":
    main()
