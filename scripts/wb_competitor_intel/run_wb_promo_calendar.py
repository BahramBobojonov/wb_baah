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


PROMOTIONS_URL = "https://dp-calendar-api.wildberries.ru/api/v1/calendar/promotions"
DETAILS_URL = "https://dp-calendar-api.wildberries.ru/api/v1/calendar/promotions/details"
NOMENCLATURES_URL = "https://dp-calendar-api.wildberries.ru/api/v1/calendar/promotions/nomenclatures"
HTTP_TIMEOUT = 120


def now_stamp() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S")


def stable_hash(value) -> str:
    blob = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def new_run_id(prefix: str) -> str:
    return f"{prefix}_{now_stamp()}_{uuid.uuid4().hex[:8]}"


def default_start() -> str:
    return datetime.combine(date.today(), datetime.min.time()).isoformat(timespec="seconds") + "Z"


def default_end() -> str:
    return datetime.combine(date.today() + timedelta(days=60), datetime.max.time()).replace(microsecond=0).isoformat(timespec="seconds") + "Z"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Fetch WB promotion calendar, details and eligible nomenclatures.")
    parser.add_argument("--token-owner", required=True)
    parser.add_argument("--token-env", default="")
    parser.add_argument("--tokens-file", default="")
    parser.add_argument("--start-date-time", default=default_start())
    parser.add_argument("--end-date-time", default=default_end())
    parser.add_argument("--all-promo", action="store_true")
    parser.add_argument("--limit", type=int, default=1000)
    parser.add_argument("--max-pages", type=int, default=0)
    parser.add_argument("--fetch-details", action="store_true")
    parser.add_argument("--fetch-nomenclatures", action="store_true")
    parser.add_argument("--promotion-id", action="append", default=[], help="Optional IDs to fetch; defaults to list result.")
    parser.add_argument("--sleep-seconds", type=float, default=0.7)
    parser.add_argument("--retry-429-seconds", type=float, default=6.0)
    parser.add_argument("--output-dir", default="", help="Default: output/promo_calendar/<owner>/run_<stamp>.")
    parser.add_argument("--save-raw-pages", action="store_true")
    return parser.parse_args()


def read_tokens_file(path: str) -> dict[str, str]:
    if not path:
        return {}
    with Path(path).open("r", newline="", encoding="utf-8-sig") as file:
        return {
            (row.get("token_owner") or row.get("owner") or "").strip(): (row.get("token_env") or "").strip()
            for row in csv.DictReader(file)
            if (row.get("token_owner") or row.get("owner") or "").strip() and (row.get("token_env") or "").strip()
        }


def resolve_token(args: argparse.Namespace) -> tuple[str, str]:
    token_env = args.token_env.strip() or read_tokens_file(args.tokens_file).get(args.token_owner, "")
    if not token_env:
        token_env = f"WB_PROMO_{args.token_owner.upper()}_TOKEN"
    token = os.getenv(token_env, "").strip()
    if not token:
        raise SystemExit(f"Token for owner '{args.token_owner}' not found. Set {token_env} or pass --token-env.")
    return token_env, token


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
    preferred = ["run_id", "snapshot_ts", "source_name", "raw_hash", "token_owner", "token_env", "fetched_at", "promotion_id", "nmID"]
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


def parse_ids(values: list[str]) -> list[int]:
    result = []
    seen = set()
    for value in values:
        for item in str(value or "").replace(",", " ").split():
            if item.isdigit() and int(item) not in seen:
                seen.add(int(item))
                result.append(int(item))
    return result


def main() -> None:
    args = parse_args()
    token_env, token = resolve_token(args)
    run_id = new_run_id("wb_promo_calendar")
    snapshot_ts = datetime.now().isoformat(timespec="seconds")
    output_dir = Path(args.output_dir) if args.output_dir else Path("output") / "promo_calendar" / args.token_owner / f"run_{now_stamp()}"
    output_dir.mkdir(parents=True, exist_ok=True)
    base = {"run_id": run_id, "snapshot_ts": snapshot_ts, "token_owner": args.token_owner, "token_env": token_env}

    promotions_rows = []
    errors = []
    offset = 0
    page = 0
    while True:
        page += 1
        params = [
            ("startDateTime", args.start_date_time),
            ("endDateTime", args.end_date_time),
            ("allPromo", str(bool(args.all_promo)).lower()),
            ("limit", max(1, min(args.limit, 1000))),
            ("offset", offset),
        ]
        status, data, raw = get_json(PROMOTIONS_URL, token, params)
        if args.save_raw_pages:
            write_json(output_dir / "raw" / f"promotions_{page}.json", {"status": status, "data": data, "raw": raw})
        if status != 200 or not isinstance(data, dict):
            errors.append({"endpoint": "promo.promotions", "status": status, "error": raw[:1000], "offset": offset})
            if status == 429:
                time.sleep(args.retry_429_seconds)
            break
        items = ((data.get("data") or {}).get("promotions") or [])
        fetched_at = datetime.now().isoformat(timespec="seconds")
        for item in items:
            row = {**base, "source_name": "promo.promotions", "raw_hash": "", "fetched_at": fetched_at, **item}
            row["promotion_id"] = item.get("id")
            promotions_rows.append(row_with_hash(row))
        if len(items) < min(args.limit, 1000):
            break
        if args.max_pages and page >= args.max_pages:
            break
        offset += len(items)
        if args.sleep_seconds > 0:
            time.sleep(args.sleep_seconds)

    write_csv(output_dir / f"wb_promo_promotions_{args.token_owner}_{now_stamp()}.csv", promotions_rows)
    promotion_ids = parse_ids(args.promotion_id) or [int(row["promotion_id"]) for row in promotions_rows if str(row.get("promotion_id", "")).isdigit()]

    details_rows = []
    if args.fetch_details and promotion_ids:
        for index in range(0, len(promotion_ids), 100):
            chunk = promotion_ids[index : index + 100]
            params = [("promotionIDs", item) for item in chunk]
            status, data, raw = get_json(DETAILS_URL, token, params)
            if args.save_raw_pages:
                write_json(output_dir / "raw" / f"details_{index // 100 + 1}.json", {"status": status, "data": data, "raw": raw})
            if status == 200 and isinstance(data, dict):
                fetched_at = datetime.now().isoformat(timespec="seconds")
                for item in ((data.get("data") or {}).get("promotions") or []):
                    row = {**base, "source_name": "promo.promotion_details", "raw_hash": "", "fetched_at": fetched_at, **item}
                    row["promotion_id"] = item.get("id")
                    row["advantages"] = "|".join(map(str, item.get("advantages") or []))
                    row["ranging"] = json.dumps(item.get("ranging") or [], ensure_ascii=False)
                    details_rows.append(row_with_hash(row))
            else:
                errors.append({"endpoint": "promo.promotion_details", "status": status, "error": raw[:1000], "promotion_ids": ",".join(map(str, chunk))})
            if args.sleep_seconds > 0:
                time.sleep(args.sleep_seconds)
    write_csv(output_dir / f"wb_promo_details_{args.token_owner}_{now_stamp()}.csv", details_rows)

    nomenclature_rows = []
    nomenclature_check_rows = []
    promo_type_by_id: dict[int, str] = {}
    for row in [*promotions_rows, *details_rows]:
        promo_id = row.get("promotion_id") or row.get("id")
        if str(promo_id).isdigit():
            promo_type_by_id[int(promo_id)] = str(row.get("type", "") or "").strip().lower()
    skipped_auto_nomenclatures = 0
    if args.fetch_nomenclatures and promotion_ids:
        for promotion_id in promotion_ids:
            if promo_type_by_id.get(promotion_id) == "auto":
                skipped_auto_nomenclatures += 1
                nomenclature_check_rows.append(
                    row_with_hash(
                        {
                            **base,
                            "source_name": "promo.nomenclature_check",
                            "raw_hash": "",
                            "fetched_at": datetime.now().isoformat(timespec="seconds"),
                            "promotion_id": promotion_id,
                            "promotion_type": "auto",
                            "inAction": "",
                            "status": "skipped",
                            "item_count": 0,
                            "reason": "auto_promotion_not_supported_by_nomenclatures_method",
                        }
                    )
                )
                continue
            for in_action in [True, False]:
                offset = 0
                page = 0
                while True:
                    page += 1
                    params = [("promotionID", promotion_id), ("inAction", str(in_action).lower()), ("limit", max(1, min(args.limit, 1000))), ("offset", offset)]
                    status, data, raw = get_json(NOMENCLATURES_URL, token, params)
                    if args.save_raw_pages:
                        write_json(output_dir / "raw" / f"nomenclatures_{promotion_id}_{in_action}_{page}.json", {"status": status, "data": data, "raw": raw})
                    if status != 200 or not isinstance(data, dict):
                        errors.append({"endpoint": "promo.nomenclatures", "status": status, "error": raw[:1000], "promotion_id": promotion_id, "inAction": in_action})
                        nomenclature_check_rows.append(
                            row_with_hash(
                                {
                                    **base,
                                    "source_name": "promo.nomenclature_check",
                                    "raw_hash": "",
                                    "fetched_at": datetime.now().isoformat(timespec="seconds"),
                                    "promotion_id": promotion_id,
                                    "promotion_type": promo_type_by_id.get(promotion_id, ""),
                                    "inAction": in_action,
                                    "status": status,
                                    "item_count": 0,
                                    "reason": raw[:1000],
                                }
                            )
                        )
                        break
                    items = ((data.get("data") or {}).get("nomenclatures") or [])
                    nomenclature_check_rows.append(
                        row_with_hash(
                            {
                                **base,
                                "source_name": "promo.nomenclature_check",
                                "raw_hash": "",
                                "fetched_at": datetime.now().isoformat(timespec="seconds"),
                                "promotion_id": promotion_id,
                                "promotion_type": promo_type_by_id.get(promotion_id, ""),
                                "inAction": in_action,
                                "status": status,
                                "item_count": len(items),
                                "offset": offset,
                                "reason": "empty_response" if not items else "ok",
                            }
                        )
                    )
                    fetched_at = datetime.now().isoformat(timespec="seconds")
                    for item in items:
                        row = {**base, "source_name": "promo.nomenclatures", "raw_hash": "", "fetched_at": fetched_at, "promotion_id": promotion_id, **item}
                        row["nmID"] = item.get("id")
                        nomenclature_rows.append(row_with_hash(row))
                    if len(items) < min(args.limit, 1000):
                        break
                    if args.max_pages and page >= args.max_pages:
                        break
                    offset += len(items)
                    if args.sleep_seconds > 0:
                        time.sleep(args.sleep_seconds)
    write_csv(output_dir / f"wb_promo_nomenclatures_{args.token_owner}_{now_stamp()}.csv", nomenclature_rows)
    write_csv(output_dir / f"wb_promo_nomenclature_checks_{args.token_owner}_{now_stamp()}.csv", nomenclature_check_rows)
    write_csv(output_dir / "wb_promo_calendar_errors.csv", errors)
    write_json(
        output_dir / "run_manifest.json",
        {
            "run_id": run_id,
            "snapshot_ts": snapshot_ts,
            "promotions": len(promotions_rows),
            "details": len(details_rows),
            "nomenclatures": len(nomenclature_rows),
            "skipped_auto_nomenclature_promotions": skipped_auto_nomenclatures,
            "errors": len(errors),
        },
    )
    print(
        f"Promotions: {len(promotions_rows)} Details: {len(details_rows)} "
        f"Nomenclatures: {len(nomenclature_rows)} Skipped auto: {skipped_auto_nomenclatures} Errors: {len(errors)}"
    )


if __name__ == "__main__":
    main()
