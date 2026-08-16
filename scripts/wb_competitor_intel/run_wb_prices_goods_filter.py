from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import time
import uuid
from datetime import datetime
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


GOODS_FILTER_URL = "https://discounts-prices-api.wildberries.ru/api/v2/list/goods/filter"
UPLOAD_TASK_URL = "https://discounts-prices-api.wildberries.ru/api/v2/upload/task"
HTTP_TIMEOUT = 120


def now_stamp() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S")


def stable_hash(value) -> str:
    blob = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def new_run_id(prefix: str) -> str:
    return f"{prefix}_{now_stamp()}_{uuid.uuid4().hex[:8]}"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Fetch or safely upload WB prices/discounts by nmID.")
    parser.add_argument("--token-owner", required=True)
    parser.add_argument("--token-env", default="")
    parser.add_argument("--tokens-file", default="")
    parser.add_argument("--nm-id", action="append", default=[], help="nmID values. Can be repeated or comma/space separated.")
    parser.add_argument("--nm-ids-file", default="", help="TXT/CSV file with nmID values.")
    parser.add_argument("--mode", default="fetch", choices=["fetch", "upload"], help="fetch reads prices; upload sends price/discount changes.")
    parser.add_argument("--upload-csv", default="", help="CSV for upload mode with nmID,price,discount columns.")
    parser.add_argument("--apply", action="store_true", help="Required for upload mode. Without it upload is dry-run only.")
    parser.add_argument("--batch-size", type=int, default=1000)
    parser.add_argument("--sleep-seconds", type=float, default=0.7)
    parser.add_argument("--retry-429-seconds", type=float, default=6.0)
    parser.add_argument("--output-dir", default="", help="Default: output/prices_goods_filter/<owner>/run_<stamp>.")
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
        token_env = f"WB_PRICES_{args.token_owner.upper()}_TOKEN"
    token = os.getenv(token_env, "").strip()
    if not token:
        raise SystemExit(f"Token for owner '{args.token_owner}' not found. Set {token_env} or pass --token-env.")
    return token_env, token


def clean_nm(value) -> str:
    text = str(value or "").strip()
    if text.endswith(".0"):
        text = text[:-2]
    return text if text.isdigit() and int(text) > 0 else ""


def split_values(values: list[str]) -> list[int]:
    seen: set[str] = set()
    result: list[int] = []
    for value in values:
        for item in str(value or "").replace(",", " ").split():
            nm = clean_nm(item)
            if nm and nm not in seen:
                seen.add(nm)
                result.append(int(nm))
    return result


def read_nm_ids(path: str) -> list[int]:
    if not path:
        return []
    source = Path(path)
    if not source.exists():
        raise FileNotFoundError(f"nmIDs file not found: {source}")
    text = source.read_text(encoding="utf-8-sig", errors="replace")
    return split_values(text.replace(";", " ").replace("\n", " ").split())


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
    preferred = ["run_id", "snapshot_ts", "source_name", "raw_hash", "token_owner", "token_env", "fetched_at", "batch_index", "nmID"]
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


def flatten_goods(data, base: dict) -> list[dict]:
    goods = (((data or {}).get("data") or {}).get("listGoods") or []) if isinstance(data, dict) else []
    rows = []
    for good in goods:
        sizes = good.get("sizes") or []
        common = {k: v for k, v in good.items() if k != "sizes"}
        if not sizes:
            row = {**base, **common}
            row["raw_hash"] = stable_hash({k: v for k, v in row.items() if k != "raw_hash"})
            rows.append(row)
        for size in sizes:
            row = {**base, **common, **{f"size_{k}": v for k, v in size.items()}}
            row["raw_hash"] = stable_hash({k: v for k, v in row.items() if k != "raw_hash"})
            rows.append(row)
    return rows


def read_upload_rows(path: str) -> list[dict]:
    if not path:
        raise SystemExit("--upload-csv is required for upload mode.")
    source = Path(path)
    if not source.exists():
        raise FileNotFoundError(f"Upload CSV not found: {source}")
    lines = source.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    if not lines:
        raise SystemExit(f"Upload CSV is empty: {source}")
    first = lines[0]
    delimiter = ";" if first.count(";") > first.count(",") else ","
    rows = []
    with source.open("r", newline="", encoding="utf-8-sig") as file:
        for row in csv.DictReader(file, delimiter=delimiter):
            nm = clean_nm(row.get("nmID") or row.get("nm_id") or row.get("nmId"))
            if not nm:
                continue
            item = {"nmID": int(nm)}
            if str(row.get("price") or "").strip():
                item["price"] = int(float(str(row["price"]).replace(",", ".")))
            if str(row.get("discount") or "").strip():
                item["discount"] = int(float(str(row["discount"]).replace(",", ".")))
            if len(item) > 1:
                rows.append(item)
    return rows


def main() -> None:
    args = parse_args()
    token_env, token = resolve_token(args)
    run_id = new_run_id("wb_prices_goods_filter")
    snapshot_ts = datetime.now().isoformat(timespec="seconds")
    fetched_at = datetime.now().isoformat(timespec="seconds")
    output_dir = Path(args.output_dir) if args.output_dir else Path("output") / "prices_goods_filter" / args.token_owner / f"run_{now_stamp()}"
    output_dir.mkdir(parents=True, exist_ok=True)

    if args.mode == "upload":
        payload = {"data": read_upload_rows(args.upload_csv)}
        if not args.apply:
            write_json(output_dir / "upload_task_dry_run.json", {"payload": payload, "note": "Dry-run only. Re-run with --apply to send to WB."})
            print(f"Dry-run upload rows: {len(payload['data'])}")
            return
        status, data, raw = post_json(UPLOAD_TASK_URL, token, payload)
        write_json(output_dir / "raw_upload_task.json", {"status": status, "data": data, "raw": raw})
        row = {
            "run_id": run_id,
            "snapshot_ts": snapshot_ts,
            "source_name": "prices.upload_task",
            "raw_hash": stable_hash({"status": status, "data": data}),
            "token_owner": args.token_owner,
            "token_env": token_env,
            "fetched_at": fetched_at,
            "status": status,
            "upload_id": ((data or {}).get("data") or {}).get("id") if isinstance(data, dict) else "",
            "alreadyExists": ((data or {}).get("data") or {}).get("alreadyExists") if isinstance(data, dict) else "",
            "error": (data or {}).get("error") if isinstance(data, dict) else "",
            "errorText": (data or {}).get("errorText") if isinstance(data, dict) else raw[:1000],
            "rows_requested": len(payload["data"]),
        }
        write_csv(output_dir / f"wb_prices_upload_task_{args.token_owner}_{now_stamp()}.csv", [row])
        return

    nm_ids = [*split_values(args.nm_id), *read_nm_ids(args.nm_ids_file)]
    nm_ids = list(dict.fromkeys(nm_ids))
    if not nm_ids:
        raise SystemExit("No nmIDs passed. Use --nm-id or --nm-ids-file.")
    effective_batch_size = max(1, min(args.batch_size, 1000))
    all_rows = []
    errors = []
    for batch_index in range(0, len(nm_ids), effective_batch_size):
        batch = nm_ids[batch_index : batch_index + effective_batch_size]
        page = batch_index // effective_batch_size + 1
        status, data, raw = post_json(GOODS_FILTER_URL, token, {"nmList": batch})
        if args.save_raw_pages:
            write_json(output_dir / "raw" / f"goods_filter_{page}.json", {"status": status, "data": data, "raw": raw})
        if status == 200 and isinstance(data, dict):
            base = {
                "run_id": run_id,
                "snapshot_ts": snapshot_ts,
                "source_name": "prices.goods_filter",
                "raw_hash": "",
                "token_owner": args.token_owner,
                "token_env": token_env,
                "fetched_at": datetime.now().isoformat(timespec="seconds"),
                "batch_index": page,
            }
            all_rows.extend(flatten_goods(data, base))
        else:
            errors.append({"endpoint": "prices.goods_filter", "status": status, "error": raw[:1000], "batch_index": page})
            if status == 429:
                time.sleep(args.retry_429_seconds)
        if args.sleep_seconds > 0:
            time.sleep(args.sleep_seconds)
    write_csv(output_dir / f"wb_prices_goods_filter_{args.token_owner}_{now_stamp()}.csv", all_rows)
    write_csv(output_dir / "wb_prices_goods_filter_errors.csv", errors)
    write_json(output_dir / "run_manifest.json", {"run_id": run_id, "snapshot_ts": snapshot_ts, "rows": len(all_rows), "errors": len(errors)})
    print(f"Rows: {len(all_rows)}")


if __name__ == "__main__":
    main()
