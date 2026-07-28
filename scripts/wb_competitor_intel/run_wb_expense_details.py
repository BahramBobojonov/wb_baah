from __future__ import annotations

import argparse
import os
import uuid
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlencode

from run_wb_paid_storage import DEFAULT_ENV_FILE, date_windows, load_env_file, request_json, stable_hash, write_csv, write_json


SOURCES = {
    "measurement_penalties": {
        "url": "https://seller-analytics-api.wildberries.ru/api/analytics/v1/measurement-penalties",
        "field": "penalty",
        "list_keys": ("reports", "report"),
    },
    "deductions": {
        "url": "https://seller-analytics-api.wildberries.ru/api/analytics/v1/deductions",
        "field": "deduction",
        "list_keys": ("reports", "report"),
    },
    "goods_labeling": {
        "url": "https://seller-analytics-api.wildberries.ru/api/v1/analytics/goods-labeling",
        "field": "deduction",
        "list_keys": ("report", "reports"),
    },
}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Fetch product-level WB penalties and deductions to one normalized CSV.")
    parser.add_argument("--token-owner", required=True)
    parser.add_argument("--token-env", default="")
    parser.add_argument("--env-file", default=str(DEFAULT_ENV_FILE))
    parser.add_argument("--date-from", required=True)
    parser.add_argument("--date-to", required=True)
    parser.add_argument("--sources", default=",".join(SOURCES))
    parser.add_argument("--window-days", type=int, default=31)
    parser.add_argument("--page-limit", type=int, default=1000)
    parser.add_argument("--retry-429-seconds", type=float, default=61.0)
    parser.add_argument("--max-retries", type=int, default=4)
    parser.add_argument("--output-dir", default="")
    parser.add_argument("--save-raw-pages", action="store_true")
    return parser.parse_args()


def list_from_payload(payload: object, list_keys: tuple[str, ...]) -> list[dict[str, object]]:
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if not isinstance(payload, dict):
        return []
    candidates = [payload]
    data = payload.get("data")
    if isinstance(data, dict):
        candidates.insert(0, data)
    for candidate in candidates:
        for key in list_keys:
            value = candidate.get(key)
            if isinstance(value, list):
                return [item for item in value if isinstance(item, dict)]
    return []


def normalized_amount(source: str, item: dict[str, object]) -> float:
    def number(value: object) -> float:
        try:
            return float(str(value or "0").replace(" ", "").replace(",", "."))
        except ValueError:
            return 0.0

    if source == "measurement_penalties":
        return number(item.get("penaltyAmount")) - number(item.get("reversalAmount"))
    if source == "goods_labeling":
        return number(item.get("amount"))
    return number(item.get("bonusSumm") or item.get("amount") or item.get("deduction"))


def normalized_date(item: dict[str, object]) -> str:
    value = item.get("dtBonus") or item.get("date") or item.get("dateFrom") or item.get("rrDate") or ""
    return str(value)[:10]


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
    selected = [value.strip() for value in args.sources.split(",") if value.strip()]
    unknown = sorted(set(selected) - set(SOURCES))
    if unknown:
        raise SystemExit(f"Unknown expense detail sources: {', '.join(unknown)}")

    run_id = f"wb_expense_details_{datetime.now():%Y%m%d_%H%M%S}_{uuid.uuid4().hex[:8]}"
    snapshot_ts = datetime.now().isoformat(timespec="seconds")
    output_dir = Path(args.output_dir) if args.output_dir else Path("output") / "expense_details" / args.token_owner / run_id
    output_dir.mkdir(parents=True, exist_ok=True)
    rows: list[dict[str, object]] = []
    errors: list[dict[str, object]] = []
    raw_pages: list[str] = []

    windows = date_windows(date_from, date_to, min(31, max(1, args.window_days)))
    for source in selected:
        config = SOURCES[source]
        for window_index, (window_from, window_to) in enumerate(windows, start=1):
            offset = 0
            page = 0
            while True:
                page += 1
                query = {
                    "dateFrom": f"{window_from.isoformat()}T00:00:00Z",
                    "dateTo": f"{window_to.isoformat()}T23:59:59Z",
                }
                if source != "goods_labeling":
                    query.update({"limit": str(args.page_limit), "offset": str(offset)})
                url = f"{config['url']}?{urlencode(query)}"
                status, payload, raw = request_json(
                    url, token, max_retries=args.max_retries, retry_429_seconds=args.retry_429_seconds,
                )
                if status == 204:
                    payload = []
                if status not in {200, 204}:
                    errors.append({
                        "source": source, "stage": "fetch", "window": f"{window_from}..{window_to}",
                        "page": page, "status": status, "body": raw[:1000],
                    })
                    break
                page_rows = list_from_payload(payload, config["list_keys"])
                if args.save_raw_pages:
                    raw_path = output_dir / "raw" / f"{source}_{window_index:03d}_{page:04d}.json"
                    write_json(raw_path, payload)
                    raw_pages.append(str(raw_path.resolve()))
                for item in page_rows:
                    enriched: dict[str, object] = {
                        "token_owner": args.token_owner,
                        "token_env": token_env,
                        "request_date_from": window_from.isoformat(),
                        "request_date_to": window_to.isoformat(),
                        "fetched_at": snapshot_ts,
                        "run_id": run_id,
                        "snapshot_ts": snapshot_ts,
                        "source_name": f"seller_analytics.{source}",
                        "expenseType": source,
                        "expenseField": config["field"],
                        "date": normalized_date(item),
                        "nmId": item.get("nmId") or item.get("nmID") or item.get("nm_id") or "",
                        "amount": normalized_amount(source, item),
                        "raw_hash": stable_hash({"source": source, "item": item}),
                    }
                    enriched.update(item)
                    rows.append(enriched)
                if source == "goods_labeling" or len(page_rows) < args.page_limit:
                    break
                offset += args.page_limit

    deduped = list({str(row["raw_hash"]): row for row in rows}.values())
    output_csv = output_dir / f"wb_expense_details_{args.token_owner}_{date_from}_{date_to}.csv"
    write_csv(output_csv, deduped)
    manifest = {
        "status": "completed" if not errors else "partial", "run_id": run_id,
        "snapshot_ts": snapshot_ts, "token_owner": args.token_owner, "token_env": token_env,
        "date_from": date_from, "date_to": date_to, "sources": selected, "windows": len(windows),
        "rows_received": len(rows), "rows": len(deduped), "duplicates_removed": len(rows) - len(deduped),
        "output_csv": str(output_csv.resolve()), "raw_pages": raw_pages, "errors": errors,
        "source_urls": {name: SOURCES[name]["url"] for name in selected},
    }
    write_json(output_dir / "run_manifest.json", manifest)
    if errors:
        write_csv(output_dir / "errors.csv", errors)
        raise SystemExit(f"Expense detail collector finished partially for {args.token_owner}; see run_manifest.json")
    print(f"Completed expense details: owner={args.token_owner}, rows={len(deduped)}, csv={output_csv.resolve()}")


if __name__ == "__main__":
    main()
