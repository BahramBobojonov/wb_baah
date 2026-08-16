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


PROMOTION_COUNT_URL = "https://advert-api.wildberries.ru/adv/v1/promotion/count"
UPD_URL = "https://advert-api.wildberries.ru/adv/v1/upd"
FULLSTATS_URL = "https://advert-api.wildberries.ru/adv/v3/fullstats"
NORMQUERY_STATS_URL = "https://advert-api.wildberries.ru/adv/v0/normquery/stats"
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
    parser = argparse.ArgumentParser(description="Fetch WB advert campaigns, costs, fullstats and normquery stats.")
    parser.add_argument("--token-owner", required=True)
    parser.add_argument("--token-env", default="")
    parser.add_argument("--tokens-file", default="")
    parser.add_argument("--date-from", default=default_date_from(), help="Period start, YYYY-MM-DD. Max chunk is 31 days.")
    parser.add_argument("--date-to", default=default_date_to(), help="Period end, YYYY-MM-DD. Max chunk is 31 days.")
    parser.add_argument("--campaign-id", action="append", default=[], help="Advert IDs. Can be repeated or comma/space separated.")
    parser.add_argument("--campaign-ids-file", default="", help="TXT/CSV with advert IDs.")
    parser.add_argument("--normquery-items-csv", default="", help="Optional CSV with advert_id,nm_id pairs for normquery stats.")
    parser.add_argument("--skip-count", action="store_true")
    parser.add_argument("--skip-upd", action="store_true")
    parser.add_argument("--skip-fullstats", action="store_true")
    parser.add_argument("--skip-normquery", action="store_true")
    parser.add_argument("--max-campaigns", type=int, default=0, help="Safety cap for campaign IDs; 0 means all.")
    parser.add_argument("--fullstats-batch-size", type=int, default=50, help="Campaign IDs per fullstats request. WB max is 50.")
    parser.add_argument("--normquery-batch-size", type=int, default=100, help="advert_id/nm_id pairs per normquery request. WB max is 100.")
    parser.add_argument("--sleep-count-seconds", type=float, default=0.25)
    parser.add_argument("--sleep-upd-seconds", type=float, default=1.2)
    parser.add_argument("--sleep-fullstats-seconds", type=float, default=21.0)
    parser.add_argument("--sleep-normquery-seconds", type=float, default=6.5)
    parser.add_argument("--retry-429-seconds", type=float, default=61.0)
    parser.add_argument("--max-retries", type=int, default=5)
    parser.add_argument("--output-dir", default="", help="Default: output/adv_campaigns/<owner>/run_<stamp>.")
    parser.add_argument("--save-raw-pages", action="store_true")
    return parser.parse_args()


def read_tokens_file(path: str) -> dict[str, str]:
    if not path:
        return {}
    source = Path(path)
    if not source.exists():
        raise FileNotFoundError(f"Tokens file not found: {source}")
    with source.open("r", newline="", encoding="utf-8-sig") as file:
        return {
            (row.get("token_owner") or row.get("owner") or "").strip(): (row.get("token_env") or "").strip()
            for row in csv.DictReader(file)
            if (row.get("token_owner") or row.get("owner") or "").strip() and (row.get("token_env") or "").strip()
        }


def resolve_token(args: argparse.Namespace) -> tuple[str, str]:
    token_env = args.token_env.strip() or read_tokens_file(args.tokens_file).get(args.token_owner, "")
    if not token_env:
        token_env = f"WB_ADVERT_{args.token_owner.upper()}_TOKEN"
    token = os.getenv(token_env, "").strip()
    if not token:
        raise SystemExit(f"Token for owner '{args.token_owner}' not found. Set {token_env} or pass --token-env.")
    return token_env, token


def split_values(values: list[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        for item in str(value or "").replace(",", " ").split():
            text = item.strip()
            if text and text not in seen:
                seen.add(text)
                result.append(text)
    return result


def clean_int(value) -> str:
    text = str(value or "").strip()
    if text.endswith(".0"):
        text = text[:-2]
    return text if text.isdigit() and int(text) > 0 else ""


def split_int_values(values: list[str]) -> list[int]:
    result: list[int] = []
    seen: set[int] = set()
    for value in split_values(values):
        clean = clean_int(value)
        if clean:
            number = int(clean)
            if number not in seen:
                seen.add(number)
                result.append(number)
    return result


def read_int_file(path: str) -> list[int]:
    if not path:
        return []
    source = Path(path)
    if not source.exists():
        raise FileNotFoundError(f"IDs file not found: {source}")
    text = source.read_text(encoding="utf-8-sig", errors="replace")
    return split_int_values(text.replace(";", " ").replace("\n", " ").split())


def csv_delimiter(path: Path) -> str:
    if not path.exists() or path.stat().st_size == 0:
        return ","
    first = path.read_text(encoding="utf-8-sig", errors="replace").splitlines()[0]
    return ";" if first.count(";") > first.count(",") else ","


def date_periods(date_from: str, date_to: str, max_days: int = 31) -> list[tuple[str, str]]:
    start = date.fromisoformat(date_from)
    end = date.fromisoformat(date_to)
    if start > end:
        raise SystemExit(f"date-from must be <= date-to: {date_from} > {date_to}")
    periods = []
    current = start
    while current <= end:
        period_end = min(current + timedelta(days=max_days - 1), end)
        periods.append((current.isoformat(), period_end.isoformat()))
        current = period_end + timedelta(days=1)
    return periods


def get_json(url: str, token: str, params: list[tuple[str, object]] | None = None) -> tuple[int, object | None, str]:
    request_url = f"{url}?{urlencode(params or [], doseq=True)}" if params else url
    request = Request(request_url, headers={"Authorization": token}, method="GET")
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


def post_json(url: str, token: str, payload: dict) -> tuple[int, object | None, str]:
    request = Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Authorization": token, "Content-Type": "application/json"},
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


def write_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames: list[str] = []
    seen: set[str] = set()
    preferred = ["run_id", "snapshot_ts", "source_name", "raw_hash", "token_owner", "token_env", "fetched_at", "request_date_from", "request_date_to", "advertId", "nmId", "date"]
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


def request_with_retries(fn, errors: list[dict], endpoint: str, sleep_429: float, max_retries: int, **context):
    last = (0, None, "")
    for attempt in range(1, max(1, max_retries) + 1):
        status, data, raw = fn()
        last = (status, data, raw)
        if status == 200:
            return last
        errors.append({"endpoint": endpoint, "status": status, "error": raw[:1000], "attempt": attempt, **context})
        if status == 0:
            time.sleep(min(sleep_429, 10.0))
        elif status == 429:
            time.sleep(sleep_429)
        elif 500 <= status < 600:
            time.sleep(min(sleep_429, 10.0))
        else:
            break
    return last


def flatten_promotion_count(data, base: dict) -> tuple[list[dict], dict[int, dict]]:
    rows: list[dict] = []
    campaign_meta: dict[int, dict] = {}
    all_count = (data or {}).get("all") if isinstance(data, dict) else ""
    for group in ((data or {}).get("adverts") or []) if isinstance(data, dict) else []:
        group_base = {
            **base,
            "source_name": "adv.promotion_count",
            "campaign_type": group.get("type"),
            "campaign_status": group.get("status"),
            "campaign_count": group.get("count"),
            "all_count": all_count,
        }
        advert_list = group.get("advert_list") or []
        if not advert_list:
            rows.append(row_with_hash({**group_base}))
            continue
        for advert in advert_list:
            row = {**group_base, **advert}
            advert_id = clean_int(advert.get("advertId") or advert.get("advert_id") or advert.get("id"))
            if advert_id:
                row["advertId"] = int(advert_id)
                campaign_meta[int(advert_id)] = {
                    "campaign_type": group.get("type"),
                    "campaign_status": group.get("status"),
                    **advert,
                }
            rows.append(row_with_hash(row))
    return rows, campaign_meta


def flatten_upd(data, base: dict) -> tuple[list[dict], dict[int, dict]]:
    rows: list[dict] = []
    campaign_meta: dict[int, dict] = {}
    for item in data if isinstance(data, list) else []:
        row = {**base, "source_name": "adv.upd", **item}
        advert_id = clean_int(item.get("advertId"))
        if advert_id:
            campaign_meta[int(advert_id)] = {
                "campaign_status": item.get("advertStatus"),
                "campaign_type": item.get("advertType"),
                "campaign_name": item.get("campName"),
            }
        rows.append(row_with_hash(row))
    return rows, campaign_meta


def campaign_metrics(campaign: dict) -> dict:
    return {
        f"campaign_{key}": campaign.get(key)
        for key in ["atbs", "canceled", "clicks", "cpc", "cr", "ctr", "frq", "orders", "shks", "sum", "sum_price", "views"]
        if key in campaign
    }


def prefixed_metrics(prefix: str, source: dict, keys: list[str]) -> dict:
    return {f"{prefix}_{key}": source.get(key) for key in keys if key in source}


def flatten_fullstats(data, base: dict, campaign_meta: dict[int, dict]) -> tuple[list[dict], list[dict], set[tuple[int, int]]]:
    nm_rows: list[dict] = []
    booster_rows: list[dict] = []
    normquery_items: set[tuple[int, int]] = set()
    metric_keys = ["atbs", "canceled", "clicks", "cpc", "cr", "ctr", "frq", "orders", "shks", "sum", "sum_price", "views"]
    for campaign in data if isinstance(data, list) else []:
        advert_id = campaign.get("advertId")
        meta = campaign_meta.get(int(advert_id), {}) if clean_int(advert_id) else {}
        campaign_base = {**base, "advertId": advert_id, **meta, **campaign_metrics(campaign)}
        for booster in campaign.get("boosterStats") or []:
            booster_rows.append(row_with_hash({**campaign_base, "source_name": "adv.fullstats_booster", **booster}))
        days = campaign.get("days") or []
        if not days:
            nm_rows.append(row_with_hash({**campaign_base, "source_name": "adv.fullstats_nm"}))
            continue
        for day in days:
            day_base = {**campaign_base, "date": day.get("date"), **prefixed_metrics("day", day, metric_keys)}
            apps = day.get("apps") or []
            if not apps:
                nm_rows.append(row_with_hash({**day_base, "source_name": "adv.fullstats_nm"}))
                continue
            for app in apps:
                app_base = {**day_base, "appType": app.get("appType"), **prefixed_metrics("app", app, metric_keys)}
                nms = app.get("nms") or []
                if not nms:
                    nm_rows.append(row_with_hash({**app_base, "source_name": "adv.fullstats_nm"}))
                    continue
                for nm in nms:
                    row = {**app_base, "source_name": "adv.fullstats_nm", "nmId": nm.get("nmId"), "name": nm.get("name"), **prefixed_metrics("nm", nm, metric_keys)}
                    if clean_int(advert_id) and clean_int(nm.get("nmId")):
                        normquery_items.add((int(advert_id), int(clean_int(nm.get("nmId")))))
                    nm_rows.append(row_with_hash(row))
    return nm_rows, booster_rows, normquery_items


def read_normquery_items(path: str) -> set[tuple[int, int]]:
    if not path:
        return set()
    source = Path(path)
    if not source.exists():
        raise FileNotFoundError(f"Normquery items CSV not found: {source}")
    result: set[tuple[int, int]] = set()
    with source.open("r", newline="", encoding="utf-8-sig") as file:
        for row in csv.DictReader(file, delimiter=csv_delimiter(source)):
            advert_id = clean_int(row.get("advert_id") or row.get("advertId") or row.get("advertID"))
            nm_id = clean_int(row.get("nm_id") or row.get("nmId") or row.get("nmID"))
            if advert_id and nm_id:
                result.add((int(advert_id), int(nm_id)))
    return result


def flatten_normquery(data, base: dict) -> list[dict]:
    rows: list[dict] = []
    for item in ((data or {}).get("stats") or []) if isinstance(data, dict) else []:
        item_base = {**base, "source_name": "adv.normquery_stats", "advert_id": item.get("advert_id"), "nm_id": item.get("nm_id")}
        stats = item.get("stats") or []
        if not stats:
            rows.append(row_with_hash(item_base))
            continue
        for stat in stats:
            rows.append(row_with_hash({**item_base, **stat}))
    return rows


def main() -> None:
    args = parse_args()
    periods = date_periods(args.date_from, args.date_to, 31)
    token_env, token = resolve_token(args)
    run_id = new_run_id("wb_adv_campaigns")
    snapshot_ts = datetime.now().isoformat(timespec="seconds")
    output_dir = Path(args.output_dir) if args.output_dir else Path("output") / "adv_campaigns" / args.token_owner / f"run_{now_stamp()}"
    output_dir.mkdir(parents=True, exist_ok=True)
    errors: list[dict] = []
    base = {"run_id": run_id, "snapshot_ts": snapshot_ts, "token_owner": args.token_owner, "token_env": token_env}

    campaign_meta: dict[int, dict] = {}
    campaign_ids = split_int_values(args.campaign_id) + read_int_file(args.campaign_ids_file)
    campaign_ids = list(dict.fromkeys(campaign_ids))

    count_rows: list[dict] = []
    if not args.skip_count:
        status, data, raw = request_with_retries(lambda: get_json(PROMOTION_COUNT_URL, token), errors, "adv.promotion_count", args.retry_429_seconds, args.max_retries)
        if args.save_raw_pages:
            write_json(output_dir / "raw" / "promotion_count.json", {"status": status, "data": data, "raw": raw})
        if status == 200:
            rows, meta = flatten_promotion_count(data, {**base, "fetched_at": datetime.now().isoformat(timespec="seconds")})
            count_rows.extend(rows)
            campaign_meta.update(meta)
            if not campaign_ids:
                campaign_ids = sorted(meta)
        if args.sleep_count_seconds > 0:
            time.sleep(args.sleep_count_seconds)
    write_csv(output_dir / f"wb_adv_promotion_count_{args.token_owner}_{now_stamp()}.csv", count_rows)

    upd_rows: list[dict] = []
    if not args.skip_upd:
        for period_from, period_to in periods:
            context = {"request_date_from": period_from, "request_date_to": period_to}
            status, data, raw = request_with_retries(
                lambda p_from=period_from, p_to=period_to: get_json(UPD_URL, token, [("from", p_from), ("to", p_to)]),
                errors,
                "adv.upd",
                args.retry_429_seconds,
                args.max_retries,
                **context,
            )
            if args.save_raw_pages:
                write_json(output_dir / "raw" / f"upd_{period_from}_{period_to}.json", {"status": status, "data": data, "raw": raw})
            if status == 200:
                rows, meta = flatten_upd(data, {**base, **context, "fetched_at": datetime.now().isoformat(timespec="seconds")})
                upd_rows.extend(rows)
                campaign_meta.update(meta)
                if not campaign_ids:
                    campaign_ids = sorted(meta)
            if args.sleep_upd_seconds > 0:
                time.sleep(args.sleep_upd_seconds)
    write_csv(output_dir / f"wb_adv_upd_{args.token_owner}_{now_stamp()}.csv", upd_rows)

    if campaign_meta:
        active_ids = [advert_id for advert_id, meta in campaign_meta.items() if str(meta.get("campaign_status") or "") in {"7", "9", "11"}]
        if active_ids:
            selected = set(campaign_ids) if campaign_ids else set(active_ids)
            campaign_ids = [advert_id for advert_id in active_ids if advert_id in selected]
    if args.max_campaigns and len(campaign_ids) > args.max_campaigns:
        campaign_ids = campaign_ids[: args.max_campaigns]

    fullstats_nm_rows: list[dict] = []
    fullstats_booster_rows: list[dict] = []
    normquery_items = read_normquery_items(args.normquery_items_csv)
    if not args.skip_fullstats and campaign_ids:
        batch_size = max(1, min(args.fullstats_batch_size, 50))
        for period_from, period_to in periods:
            for index in range(0, len(campaign_ids), batch_size):
                batch = campaign_ids[index : index + batch_size]
                context = {"request_date_from": period_from, "request_date_to": period_to, "campaign_batch": index // batch_size + 1}
                status, data, raw = request_with_retries(
                    lambda ids=batch, p_from=period_from, p_to=period_to: get_json(FULLSTATS_URL, token, [("ids", ",".join(map(str, ids))), ("beginDate", p_from), ("endDate", p_to)]),
                    errors,
                    "adv.fullstats",
                    args.retry_429_seconds,
                    args.max_retries,
                    **context,
                )
                if args.save_raw_pages:
                    write_json(output_dir / "raw" / f"fullstats_{period_from}_{period_to}_{index // batch_size + 1}.json", {"status": status, "data": data, "raw": raw})
                if status == 200:
                    nm_rows, booster_rows, items = flatten_fullstats(data, {**base, **context, "fetched_at": datetime.now().isoformat(timespec="seconds")}, campaign_meta)
                    fullstats_nm_rows.extend(nm_rows)
                    fullstats_booster_rows.extend(booster_rows)
                    normquery_items.update(items)
                if args.sleep_fullstats_seconds > 0:
                    time.sleep(args.sleep_fullstats_seconds)
    write_csv(output_dir / f"wb_adv_fullstats_nm_{args.token_owner}_{now_stamp()}.csv", fullstats_nm_rows)
    write_csv(output_dir / f"wb_adv_fullstats_booster_{args.token_owner}_{now_stamp()}.csv", fullstats_booster_rows)

    normquery_rows: list[dict] = []
    if not args.skip_normquery and normquery_items:
        items = [{"advert_id": advert_id, "nm_id": nm_id} for advert_id, nm_id in sorted(normquery_items)]
        batch_size = max(1, min(args.normquery_batch_size, 100))
        for period_from, period_to in periods:
            for index in range(0, len(items), batch_size):
                batch = items[index : index + batch_size]
                context = {"request_date_from": period_from, "request_date_to": period_to, "normquery_batch": index // batch_size + 1}
                payload = {"from": period_from, "to": period_to, "items": batch}
                status, data, raw = request_with_retries(
                    lambda p=payload: post_json(NORMQUERY_STATS_URL, token, p),
                    errors,
                    "adv.normquery_stats",
                    args.retry_429_seconds,
                    args.max_retries,
                    **context,
                )
                if args.save_raw_pages:
                    write_json(output_dir / "raw" / f"normquery_{period_from}_{period_to}_{index // batch_size + 1}.json", {"status": status, "data": data, "raw": raw})
                if status == 200:
                    normquery_rows.extend(flatten_normquery(data, {**base, **context, "fetched_at": datetime.now().isoformat(timespec="seconds")}))
                if args.sleep_normquery_seconds > 0:
                    time.sleep(args.sleep_normquery_seconds)
    write_csv(output_dir / f"wb_adv_normquery_stats_{args.token_owner}_{now_stamp()}.csv", normquery_rows)
    write_csv(output_dir / "wb_adv_campaigns_errors.csv", errors)
    write_json(
        output_dir / "run_manifest.json",
        {
            "run_id": run_id,
            "snapshot_ts": snapshot_ts,
            "date_from": args.date_from,
            "date_to": args.date_to,
            "campaign_ids": len(campaign_ids),
            "promotion_count_rows": len(count_rows),
            "upd_rows": len(upd_rows),
            "fullstats_nm_rows": len(fullstats_nm_rows),
            "fullstats_booster_rows": len(fullstats_booster_rows),
            "normquery_rows": len(normquery_rows),
            "errors": len(errors),
        },
    )
    print(
        "Rows: "
        f"count={len(count_rows)} upd={len(upd_rows)} fullstats_nm={len(fullstats_nm_rows)} "
        f"fullstats_booster={len(fullstats_booster_rows)} normquery={len(normquery_rows)} errors={len(errors)}"
    )


if __name__ == "__main__":
    main()
