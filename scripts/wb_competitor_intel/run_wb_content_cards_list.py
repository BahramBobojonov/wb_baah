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
from urllib.parse import urlencode
from urllib.request import Request, urlopen


CARDS_LIST_URL = "https://content-api.wildberries.ru/content/v2/get/cards/list"
HTTP_TIMEOUT = 120


def now_stamp() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S")


def stable_hash(value) -> str:
    blob = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def new_run_id(prefix: str) -> str:
    return f"{prefix}_{now_stamp()}_{uuid.uuid4().hex[:8]}"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Fetch seller WB content cards from /content/v2/get/cards/list.")
    parser.add_argument("--token-owner", required=True)
    parser.add_argument("--token-env", default="")
    parser.add_argument("--tokens-file", default="")
    parser.add_argument("--locale", default="ru", choices=["ru", "en", "zh"])
    parser.add_argument("--limit", type=int, default=100)
    parser.add_argument("--max-pages", type=int, default=0)
    parser.add_argument("--sleep-seconds", type=float, default=0.7)
    parser.add_argument("--retry-429-seconds", type=float, default=60.0)
    parser.add_argument("--cursor-updated-at", default="")
    parser.add_argument("--cursor-nm-id", default="")
    parser.add_argument("--output-dir", default="", help="Default: output/content_cards/<owner>/run_<stamp>.")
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
        token_env = f"WB_CONTENT_{args.token_owner.upper()}_TOKEN"
    token = os.getenv(token_env, "").strip()
    if not token:
        raise SystemExit(f"Token for owner '{args.token_owner}' not found. Set {token_env} or pass --token-env.")
    return token_env, token


def post_json(url: str, token: str, payload: dict, params: list[tuple[str, object]]) -> tuple[int, object | None, str]:
    query = f"?{urlencode(params, doseq=True)}" if params else ""
    request = Request(
        f"{url}{query}",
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
    preferred = [
        "run_id",
        "snapshot_ts",
        "source_name",
        "raw_hash",
        "token_owner",
        "token_env",
        "fetched_at",
        "page",
        "nmID",
        "imtID",
        "nmUUID",
        "vendorCode",
        "brand",
        "title",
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


def json_cell(value) -> str:
    if value in (None, ""):
        return ""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def base_card_row(base: dict, card: dict, page: int, fetched_at: str) -> dict:
    dimensions = card.get("dimensions") or {}
    wholesale = card.get("wholesale") or {}
    row = {
        **base,
        "source_name": "content.cards",
        "raw_hash": "",
        "fetched_at": fetched_at,
        "page": page,
        "nmID": card.get("nmID"),
        "imtID": card.get("imtID"),
        "nmUUID": card.get("nmUUID"),
        "subjectID": card.get("subjectID"),
        "subjectName": card.get("subjectName"),
        "vendorCode": card.get("vendorCode"),
        "brand": card.get("brand"),
        "title": card.get("title"),
        "description": card.get("description"),
        "needKiz": card.get("needKiz"),
        "kizMarked": card.get("kizMarked"),
        "video": card.get("video"),
        "createdAt": card.get("createdAt"),
        "updatedAt": card.get("updatedAt"),
        "wholesale_enabled": wholesale.get("enabled"),
        "wholesale_quantum": wholesale.get("quantum"),
        "dimension_length": dimensions.get("length"),
        "dimension_width": dimensions.get("width"),
        "dimension_height": dimensions.get("height"),
        "dimension_weightBrutto": dimensions.get("weightBrutto"),
        "dimension_isValid": dimensions.get("isValid"),
        "photos_count": len(card.get("photos") or []),
        "sizes_count": len(card.get("sizes") or []),
        "characteristics_count": len(card.get("characteristics") or []),
        "tags_count": len(card.get("tags") or []),
        "raw_card_json": json_cell(card),
    }
    return row_with_hash(row)


def flatten_cards(cards: list[dict], base: dict, page: int, fetched_at: str) -> dict[str, list[dict]]:
    out = {
        "cards": [],
        "photos": [],
        "sizes": [],
        "skus": [],
        "tags": [],
        "characteristics": [],
    }
    for card in cards:
        nm_id = card.get("nmID")
        out["cards"].append(base_card_row(base, card, page, fetched_at))
        for index, photo in enumerate(card.get("photos") or [], start=1):
            row = {
                **base,
                "source_name": "content.card_photos",
                "raw_hash": "",
                "fetched_at": fetched_at,
                "page": page,
                "nmID": nm_id,
                "photo_index": index,
            }
            if isinstance(photo, dict):
                row.update({f"photo_{key}": value for key, value in photo.items()})
            else:
                row["photo_value"] = photo
            out["photos"].append(row_with_hash(row))
        for size_index, size in enumerate(card.get("sizes") or [], start=1):
            size_row = {
                **base,
                "source_name": "content.card_sizes",
                "raw_hash": "",
                "fetched_at": fetched_at,
                "page": page,
                "nmID": nm_id,
                "size_index": size_index,
                "chrtID": size.get("chrtID") if isinstance(size, dict) else "",
                "techSize": size.get("techSize") if isinstance(size, dict) else "",
                "wbSize": size.get("wbSize") if isinstance(size, dict) else "",
                "skus_count": len((size or {}).get("skus") or []) if isinstance(size, dict) else 0,
            }
            out["sizes"].append(row_with_hash(size_row))
            if isinstance(size, dict):
                for sku_index, sku in enumerate(size.get("skus") or [], start=1):
                    sku_row = {
                        **base,
                        "source_name": "content.card_skus",
                        "raw_hash": "",
                        "fetched_at": fetched_at,
                        "page": page,
                        "nmID": nm_id,
                        "size_index": size_index,
                        "chrtID": size.get("chrtID"),
                        "sku_index": sku_index,
                        "sku": sku,
                    }
                    out["skus"].append(row_with_hash(sku_row))
        for tag_index, tag in enumerate(card.get("tags") or [], start=1):
            row = {
                **base,
                "source_name": "content.card_tags",
                "raw_hash": "",
                "fetched_at": fetched_at,
                "page": page,
                "nmID": nm_id,
                "tag_index": tag_index,
                "tag_id": tag.get("id") if isinstance(tag, dict) else "",
                "tag_name": tag.get("name") if isinstance(tag, dict) else "",
                "tag_color": tag.get("color") if isinstance(tag, dict) else "",
                "tag_raw_json": json_cell(tag),
            }
            out["tags"].append(row_with_hash(row))
        for char_index, char in enumerate(card.get("characteristics") or [], start=1):
            row = {
                **base,
                "source_name": "content.card_characteristics",
                "raw_hash": "",
                "fetched_at": fetched_at,
                "page": page,
                "nmID": nm_id,
                "characteristic_index": char_index,
                "characteristic_id": char.get("id") if isinstance(char, dict) else "",
                "characteristic_name": char.get("name") if isinstance(char, dict) else "",
                "characteristic_value": json_cell(char.get("value")) if isinstance(char, dict) else json_cell(char),
                "characteristic_raw_json": json_cell(char),
            }
            out["characteristics"].append(row_with_hash(row))
    return out


def main() -> None:
    args = parse_args()
    token_env, token = resolve_token(args)
    run_id = new_run_id("wb_content_cards")
    snapshot_ts = datetime.now().isoformat(timespec="seconds")
    output_dir = Path(args.output_dir) if args.output_dir else Path("output") / "content_cards" / args.token_owner / f"run_{now_stamp()}"
    output_dir.mkdir(parents=True, exist_ok=True)
    base = {"run_id": run_id, "snapshot_ts": snapshot_ts, "token_owner": args.token_owner, "token_env": token_env}
    limit = max(1, min(args.limit, 100))
    cursor: dict[str, object] = {"limit": limit}
    if args.cursor_updated_at:
        cursor["updatedAt"] = args.cursor_updated_at
    if str(args.cursor_nm_id).strip().isdigit():
        cursor["nmID"] = int(str(args.cursor_nm_id).strip())

    all_rows = {key: [] for key in ["cards", "photos", "sizes", "skus", "tags", "characteristics"]}
    errors = []
    pages = 0
    last_cursor = {}
    while True:
        pages += 1
        payload = {"settings": {"sort": {"ascending": True}, "cursor": cursor, "filter": {"withPhoto": -1}}}
        status, data, raw = post_json(CARDS_LIST_URL, token, payload, [("locale", args.locale)])
        if args.save_raw_pages:
            write_json(output_dir / "raw" / f"cards_list_{pages}.json", {"status": status, "payload": payload, "data": data, "raw": raw})
        if status != 200 or not isinstance(data, dict):
            errors.append({"endpoint": "content.cards_list", "status": status, "error": raw[:1000], "page": pages})
            if status == 429:
                time.sleep(args.retry_429_seconds)
            break
        cards = data.get("cards") or []
        fetched_at = datetime.now().isoformat(timespec="seconds")
        flattened = flatten_cards(cards, base, pages, fetched_at)
        for key, rows in flattened.items():
            all_rows[key].extend(rows)
        response_cursor = data.get("cursor") or {}
        last_cursor = response_cursor
        total = int(response_cursor.get("total") or len(cards) or 0)
        if total < limit:
            break
        if args.max_pages and pages >= args.max_pages:
            break
        next_updated_at = response_cursor.get("updatedAt")
        next_nm_id = response_cursor.get("nmID")
        if not next_updated_at or not next_nm_id:
            break
        cursor = {"limit": limit, "updatedAt": next_updated_at, "nmID": next_nm_id}
        if args.sleep_seconds > 0:
            time.sleep(args.sleep_seconds)

    stamp = now_stamp()
    write_csv(output_dir / f"wb_content_cards_{args.token_owner}_{stamp}.csv", all_rows["cards"])
    write_csv(output_dir / f"wb_content_card_photos_{args.token_owner}_{stamp}.csv", all_rows["photos"])
    write_csv(output_dir / f"wb_content_card_sizes_{args.token_owner}_{stamp}.csv", all_rows["sizes"])
    write_csv(output_dir / f"wb_content_card_skus_{args.token_owner}_{stamp}.csv", all_rows["skus"])
    write_csv(output_dir / f"wb_content_card_tags_{args.token_owner}_{stamp}.csv", all_rows["tags"])
    write_csv(output_dir / f"wb_content_card_characteristics_{args.token_owner}_{stamp}.csv", all_rows["characteristics"])
    write_csv(output_dir / "wb_content_cards_errors.csv", errors)
    write_json(
        output_dir / "run_manifest.json",
        {
            "run_id": run_id,
            "snapshot_ts": snapshot_ts,
            "pages": pages,
            "rows": {key: len(rows) for key, rows in all_rows.items()},
            "errors": len(errors),
            "last_cursor": last_cursor,
        },
    )
    print(f"Rows: cards={len(all_rows['cards'])} sizes={len(all_rows['sizes'])} skus={len(all_rows['skus'])} characteristics={len(all_rows['characteristics'])} errors={len(errors)}")


if __name__ == "__main__":
    main()
