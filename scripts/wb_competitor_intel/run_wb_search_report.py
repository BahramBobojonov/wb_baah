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
from urllib.request import Request, urlopen


SEARCH_REPORT_URL = "https://seller-analytics-api.wildberries.ru/api/v2/search-report/report"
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
    parser = argparse.ArgumentParser(description="Fetch WB seller analytics search report main page to CSV.")
    parser.add_argument("--token-owner", required=True, help="Human readable owner id, e.g. self or friend_tulle.")
    parser.add_argument("--token-env", default="", help="Environment variable with WB token.")
    parser.add_argument("--tokens-file", default="", help="CSV with token_owner,token_env columns.")
    parser.add_argument("--date-from", default=default_date_from(), help="Current period start, YYYY-MM-DD.")
    parser.add_argument("--date-to", default=default_date_to(), help="Current period end, YYYY-MM-DD.")
    parser.add_argument("--past-date-from", default="", help="Past comparison period start, YYYY-MM-DD. Default: previous same-length period.")
    parser.add_argument("--past-date-to", default="", help="Past comparison period end, YYYY-MM-DD. Default: day before date-from.")
    parser.add_argument("--no-past-period", action="store_true", help="Do not send pastPeriod.")
    parser.add_argument("--allow-future-date", action="store_true", help="Do not clamp date-to to today.")
    parser.add_argument("--nm-id", action="append", default=[], help="Optional nmId filter. Can be repeated or comma/space separated.")
    parser.add_argument("--nm-ids-file", default="", help="Optional TXT/CSV file with nmId values.")
    parser.add_argument("--brand-name", action="append", default=[], help="Optional brand filter. Can be repeated.")
    parser.add_argument("--subject-id", action="append", default=[], help="Optional subjectId filter. Can be repeated or comma/space separated.")
    parser.add_argument("--tag-id", action="append", default=[], help="Optional tagId filter. Can be repeated or comma/space separated.")
    parser.add_argument(
        "--position-cluster",
        default="all",
        choices=["all", "firstHundred", "secondHundred", "below"],
        help="Average search position cluster to show in the report.",
    )
    parser.add_argument(
        "--order-field",
        default="openCard",
        choices=["avgPosition", "openCard", "addToCart", "openToCart", "orders", "cartToOrder", "visibility", "minPrice", "maxPrice"],
        help="WB orderBy.field.",
    )
    parser.add_argument("--order-mode", default="desc", choices=["asc", "desc"], help="WB orderBy.mode.")
    parser.add_argument("--exclude-substituted-skus", action="store_true", help="Set includeSubstitutedSKUs=false.")
    parser.add_argument("--exclude-search-texts", action="store_true", help="Set includeSearchTexts=false.")
    parser.add_argument("--limit", type=int, default=1000, help="Page size for groups. WB max is 1000.")
    parser.add_argument("--start-offset", type=int, default=0, help="Initial offset.")
    parser.add_argument("--max-pages", type=int, default=0, help="Safety cap; 0 means unlimited.")
    parser.add_argument("--sleep-seconds", type=float, default=21.0, help="Sleep between successful requests. WB limit is usually 3 requests/min.")
    parser.add_argument("--retry-429-seconds", type=float, default=61.0, help="Sleep after HTTP 429.")
    parser.add_argument("--output-dir", default="", help="Output directory. Default: output/search_report/<owner>/run_<stamp>.")
    parser.add_argument("--save-raw-pages", action="store_true", help="Save each response page as raw JSON.")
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
    today = date.today()
    if start < today - timedelta(days=365) or end < today - timedelta(days=365):
        raise SystemExit("WB search report periods cannot be earlier than 365 days from today.")


def default_past_period(date_from: str, date_to: str) -> tuple[str, str]:
    start = date.fromisoformat(date_from)
    end = date.fromisoformat(date_to)
    days = (end - start).days + 1
    past_end = start - timedelta(days=1)
    past_start = past_end - timedelta(days=days - 1)
    return past_start.isoformat(), past_end.isoformat()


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


def meta_row(args: argparse.Namespace, token_env: str, run_id: str, snapshot_ts: str, source_name: str, page: int, offset: int, limit: int) -> dict:
    return {
        "token_owner": args.token_owner,
        "token_env": token_env,
        "run_id": run_id,
        "snapshot_ts": snapshot_ts,
        "source_name": source_name,
        "request_current_start": args.date_from,
        "request_current_end": args.date_to,
        "request_past_start": "" if args.no_past_period else (args.past_date_from or ""),
        "request_past_end": "" if args.no_past_period else (args.past_date_to or ""),
        "positionCluster": args.position_cluster,
        "orderBy_field": args.order_field,
        "orderBy_mode": args.order_mode,
        "includeSubstitutedSKUs": int(not args.exclude_substituted_skus),
        "includeSearchTexts": int(not args.exclude_search_texts),
        "fetched_at": datetime.now().isoformat(timespec="seconds"),
        "page": page,
        "offset": offset,
        "limit": limit,
    }


def common_to_rows(data: dict, meta: dict) -> tuple[list[dict], list[dict], list[dict]]:
    common = data.get("commonInfo") if isinstance(data.get("commonInfo"), dict) else {}
    common_row = dict(meta)
    flatten("commonInfo", common, common_row)
    common_rows = [add_hash(common_row)]

    position_info = common.get("positionInfo") if isinstance(common.get("positionInfo"), dict) else {}
    chart_rows: list[dict] = []
    for item in position_info.get("chartItems") or []:
        if not isinstance(item, dict):
            continue
        row = dict(meta)
        flatten("", item, row)
        chart_rows.append(add_hash(row))

    visibility_info = common.get("visibilityInfo") if isinstance(common.get("visibilityInfo"), dict) else {}
    visibility_rows: list[dict] = []
    for grain, key in [("day", "byDay"), ("week", "byWeek"), ("month", "byMonth")]:
        for item in visibility_info.get(key) or []:
            if not isinstance(item, dict):
                continue
            row = dict(meta)
            row["grain"] = grain
            flatten("", item, row)
            visibility_rows.append(add_hash(row))
    return common_rows, chart_rows, visibility_rows


def group_to_rows(group: dict, meta: dict) -> tuple[dict, list[dict]]:
    group_row = dict(meta)
    items = group.get("items") if isinstance(group.get("items"), list) else []
    metrics = group.get("metrics") if isinstance(group.get("metrics"), dict) else {}
    for key, value in group.items():
        if key in {"items", "metrics"}:
            continue
        flatten("", value, group_row if key == "" else group_row)
    flatten("metrics", metrics, group_row)
    group_row["items_count"] = len(items)
    group_row = add_hash(group_row)

    group_context: dict = {}
    for key, value in group.items():
        if key in {"items", "metrics"}:
            continue
        flatten(f"group_{key}", value, group_context)
    flatten("group_metrics", metrics, group_context)

    item_rows: list[dict] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        row = dict(meta)
        row.update(group_context)
        flatten("", item, row)
        item_rows.append(add_hash(row))
    return group_row, item_rows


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
    if args.exclude_substituted_skus and args.exclude_search_texts:
        raise SystemExit("WB requires includeSubstitutedSKUs and includeSearchTexts not both false.")

    token_env, token = resolve_token(args)
    if not args.no_past_period:
        if not args.past_date_from or not args.past_date_to:
            args.past_date_from, args.past_date_to = default_past_period(args.date_from, args.date_to)
        validate_period(args.past_date_from, args.past_date_to)

    limit = min(max(args.limit, 1), 1000)
    nm_ids = split_int_values([*args.nm_id, *read_nm_ids_file(args.nm_ids_file)])
    brand_names = [value.strip() for value in args.brand_name if value.strip()]
    subject_ids = split_int_values(args.subject_id)
    tag_ids = split_int_values(args.tag_id)

    run_id = new_run_id("wb_search_report")
    snapshot_ts = datetime.now().isoformat(timespec="seconds")
    output_dir = Path(args.output_dir) if args.output_dir else Path("output") / "search_report" / args.token_owner / f"run_{now_stamp()}"
    output_dir.mkdir(parents=True, exist_ok=True)

    common_rows: list[dict] = []
    chart_rows: list[dict] = []
    visibility_rows: list[dict] = []
    group_rows: list[dict] = []
    item_rows: list[dict] = []

    page = 0
    offset = args.start_offset
    common_written = False

    while True:
        if args.max_pages and page >= args.max_pages:
            print(f"Reached max pages: {args.max_pages}")
            break
        page += 1
        payload = {
            "currentPeriod": {"start": args.date_from, "end": args.date_to},
            "nmIds": nm_ids,
            "subjectIds": subject_ids,
            "brandNames": brand_names,
            "tagIds": tag_ids,
            "positionCluster": args.position_cluster,
            "orderBy": {"field": args.order_field, "mode": args.order_mode},
            "includeSubstitutedSKUs": not args.exclude_substituted_skus,
            "includeSearchTexts": not args.exclude_search_texts,
            "limit": limit,
            "offset": offset,
        }
        if not args.no_past_period:
            payload["pastPeriod"] = {"start": args.past_date_from, "end": args.past_date_to}

        print("=" * 80)
        print(f"owner={args.token_owner} page={page} offset={offset} limit={limit} period={args.date_from}..{args.date_to}")
        status, data, raw = post_json(SEARCH_REPORT_URL, token, payload)
        print(f"STATUS: {status}")

        if status == 429:
            print(f"Rate limit. Sleeping {args.retry_429_seconds} sec...")
            time.sleep(args.retry_429_seconds)
            page -= 1
            continue
        if status != 200:
            write_json(output_dir / "error_response.json", {"status": status, "body": raw, "payload": payload})
            raise SystemExit(f"WB search report request failed with status {status}. See {output_dir / 'error_response.json'}")

        if args.save_raw_pages:
            write_json(output_dir / "raw" / f"page_{page:05d}_offset_{offset}.json", data)

        parsed = response_data(data)
        meta = meta_row(args, token_env, run_id, snapshot_ts, "analytics.search_report", page, offset, limit)

        if not common_written:
            common, chart, visibility = common_to_rows(parsed, meta)
            common_rows.extend(common)
            chart_rows.extend(chart)
            visibility_rows.extend(visibility)
            common_written = True

        groups = parsed.get("groups") if isinstance(parsed.get("groups"), list) else []
        for group in groups:
            if not isinstance(group, dict):
                continue
            group_row, rows = group_to_rows(group, meta)
            group_rows.append(group_row)
            item_rows.extend(rows)

        print(f"Groups in response: {len(groups)}")
        print(f"Groups accumulated: {len(group_rows)}")
        print(f"Items accumulated: {len(item_rows)}")

        if len(groups) < limit:
            print("Last page detected.")
            break
        offset += limit
        if args.sleep_seconds > 0:
            time.sleep(args.sleep_seconds)

    suffix = f"{args.date_from}_{args.date_to}"
    preferred_common = [
        "token_owner",
        "token_env",
        "run_id",
        "snapshot_ts",
        "source_name",
        "request_current_start",
        "request_current_end",
        "request_past_start",
        "request_past_end",
        "positionCluster",
        "orderBy_field",
        "orderBy_mode",
        "includeSubstitutedSKUs",
        "includeSearchTexts",
        "fetched_at",
        "raw_hash",
    ]
    preferred_group = [
        *preferred_common,
        "page",
        "offset",
        "limit",
        "subjectName",
        "subjectId",
        "brandName",
        "tagName",
        "tagId",
        "currency",
        "items_count",
        "metrics_avgPosition_current",
        "metrics_visibility_current",
        "metrics_openCard_current",
        "metrics_orders_current",
        "raw_hash",
    ]
    preferred_item = [
        *preferred_common,
        "page",
        "offset",
        "limit",
        "group_subjectName",
        "group_subjectId",
        "group_brandName",
        "group_tagName",
        "group_tagId",
        "nmId",
        "title",
        "vendorCode",
        "brandName",
        "subjectId",
        "subjectName",
        "raw_hash",
    ]
    write_csv(output_dir / f"wb_search_report_common_{suffix}.csv", common_rows, preferred_common)
    write_csv(output_dir / f"wb_search_report_position_chart_{suffix}.csv", chart_rows, [*preferred_common, "dt", "average", "median"])
    write_csv(output_dir / f"wb_search_report_visibility_chart_{suffix}.csv", visibility_rows, [*preferred_common, "grain", "dt", "visibility", "open"])
    write_csv(output_dir / f"wb_search_report_groups_{suffix}.csv", group_rows, preferred_group)
    write_csv(output_dir / f"wb_search_report_group_items_{suffix}.csv", item_rows, preferred_item)
    write_json(
        output_dir / "run_manifest.json",
        {
            "run_id": run_id,
            "snapshot_ts": snapshot_ts,
            "token_owner": args.token_owner,
            "token_env": token_env,
            "endpoint": SEARCH_REPORT_URL,
            "current_period": {"start": args.date_from, "end": args.date_to},
            "past_period": None if args.no_past_period else {"start": args.past_date_from, "end": args.past_date_to},
            "filters": {
                "nmIds_count": len(nm_ids),
                "brandNames": brand_names,
                "subjectIds": subject_ids,
                "tagIds": tag_ids,
                "positionCluster": args.position_cluster,
                "includeSubstitutedSKUs": not args.exclude_substituted_skus,
                "includeSearchTexts": not args.exclude_search_texts,
            },
            "orderBy": {"field": args.order_field, "mode": args.order_mode},
            "limit": limit,
            "start_offset": args.start_offset,
            "pages": page,
            "rows": {
                "common": len(common_rows),
                "position_chart": len(chart_rows),
                "visibility_chart": len(visibility_rows),
                "groups": len(group_rows),
                "group_items": len(item_rows),
            },
        },
    )
    print("=" * 80)
    print(f"Done: {output_dir.resolve()}")
    print(f"Common rows: {len(common_rows)}")
    print(f"Position chart rows: {len(chart_rows)}")
    print(f"Visibility chart rows: {len(visibility_rows)}")
    print(f"Group rows: {len(group_rows)}")
    print(f"Group item rows: {len(item_rows)}")


if __name__ == "__main__":
    main()
