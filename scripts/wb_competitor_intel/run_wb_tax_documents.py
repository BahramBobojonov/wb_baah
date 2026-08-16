from __future__ import annotations

import argparse
import base64
import csv
import hashlib
import io
import json
import os
import re
import sys
import tempfile
import time
import uuid
import zipfile
from datetime import date, datetime
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from run_wb_finance_sales_reports import DEFAULT_ENV_FILE, load_env_file


DOCUMENTS_LIST_URL = "https://documents-api.wildberries.ru/api/v1/documents/list"
DOCUMENTS_DOWNLOAD_URL = "https://documents-api.wildberries.ru/api/v1/documents/download/all"
HTTP_TIMEOUT = 180
WB_PLATFORM_ROOT = Path(r"C:\Users\vivar\wb_baah\wb_platform")
if str(WB_PLATFORM_ROOT) not in sys.path:
    sys.path.insert(0, str(WB_PLATFORM_ROOT))

from wb_platform.apps.ingestion.upd_parser import (  # noqa: E402
    parse_redemption_excel,
    parse_redemption_zip,
    parse_weekly_sales_pdf,
    parse_weekly_sales_zip,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Fetch and parse WB tax-supporting weekly reports and redemption notices.")
    parser.add_argument("--token-owner", required=True)
    parser.add_argument("--token-env", default="")
    parser.add_argument("--env-file", default=str(DEFAULT_ENV_FILE))
    parser.add_argument("--date-from", required=True)
    parser.add_argument("--date-to", required=True)
    parser.add_argument("--output-dir", default="")
    parser.add_argument("--list-only", action="store_true")
    parser.add_argument("--retry-429-seconds", type=float, default=12.0)
    parser.add_argument("--max-retries", type=int, default=4)
    parser.add_argument("--save-documents", action="store_true")
    return parser.parse_args()


def stable_hash(value: object) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def request_json(
    url: str,
    token: str,
    *,
    method: str = "GET",
    payload: dict[str, object] | None = None,
    retry_429_seconds: float,
    max_retries: int,
) -> tuple[int, object | None, str]:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    retry = 0
    bearer = False
    while True:
        authorization = f"Bearer {token}" if bearer else token
        request = Request(
            url,
            data=data,
            headers={"Authorization": authorization, "Content-Type": "application/json", "Accept": "application/json"},
            method=method,
        )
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
                raise RuntimeError(f"Documents request failed after retries: {exc}") from exc
            time.sleep(min(60.0, 2.0**retry))
            continue
        if status in {401, 403} and not bearer:
            bearer = True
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
            return status, json.loads(raw) if raw else None, raw
        except json.JSONDecodeError:
            return status, None, raw


def write_csv(path: Path, rows: list[dict[str, object]]) -> None:
    preferred = [
        "token_owner", "token_env", "run_id", "snapshot_ts", "source_name", "raw_hash",
        "category", "serviceName", "extension", "fileName", "report_type", "report_number",
        "redemption_number", "date", "nmId", "article", "item_name", "quantity", "amount",
    ]
    fieldnames = list(preferred)
    seen = set(fieldnames)
    for row in rows:
        for key in row:
            if key not in seen:
                fieldnames.append(key)
                seen.add(key)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, delimiter=";", fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


def document_kind(document: dict[str, object]) -> str:
    text = " ".join(str(document.get(key) or "") for key in ("category", "serviceName", "fileName", "title")).casefold()
    if any(token in text for token in ("redeem", "выкуп", "redemption")):
        return "redemption_notification"
    if any(token in text for token in ("weekly", "еженед", "реализац", "sales report")):
        return "weekly_sales"
    return ""


def list_documents(token: str, args: argparse.Namespace) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    documents: list[dict[str, object]] = []
    errors: list[dict[str, object]] = []
    offset = 0
    limit = 50
    while True:
        query = urlencode({
            "locale": "ru", "beginTime": args.date_from, "endTime": args.date_to,
            "limit": limit, "offset": offset, "sort": "date", "order": "asc",
        })
        status, payload, raw = request_json(
            f"{DOCUMENTS_LIST_URL}?{query}", token,
            retry_429_seconds=args.retry_429_seconds, max_retries=args.max_retries,
        )
        if status != 200 or not isinstance(payload, dict):
            errors.append({"stage": "list", "status": status, "offset": offset, "body": raw[:1000]})
            break
        data = payload.get("data")
        page = data.get("documents") if isinstance(data, dict) else None
        if not isinstance(page, list):
            errors.append({"stage": "list_schema", "status": status, "offset": offset})
            break
        documents.extend(item for item in page if isinstance(item, dict))
        if len(page) < limit:
            break
        offset += limit
        time.sleep(1.2)
    return documents, errors


def parse_downloaded_document(
    item: dict[str, object],
    metadata: dict[str, object],
    kind: str,
    owner: str,
    save_dir: Path | None,
) -> list[dict[str, object]]:
    encoded = item.get("document")
    if not isinstance(encoded, str) or not encoded:
        return []
    content = base64.b64decode(encoded)
    file_name = str(item.get("fileName") or metadata.get("fileName") or metadata.get("serviceName") or "document")
    extension = str(item.get("extension") or metadata.get("extension") or Path(file_name).suffix.lstrip(".")).lower()
    if extension and not file_name.casefold().endswith(f".{extension.casefold()}"):
        file_name = f"{file_name}.{extension}"
    if save_dir is not None:
        save_dir.mkdir(parents=True, exist_ok=True)
        (save_dir / re.sub(r"[^0-9A-Za-zА-Яа-я._ -]+", "_", file_name)).write_bytes(content)

    if kind == "redemption_notification" and extension == "zip":
        return parse_redemption_zip(content, file_name, company=owner)
    if kind == "weekly_sales" and extension == "zip":
        return parse_weekly_sales_zip(content, file_name, company=owner)
    with tempfile.TemporaryDirectory(prefix="wb_tax_doc_") as tmp:
        path = Path(tmp) / file_name
        path.write_bytes(content)
        if kind == "redemption_notification" and extension in {"xlsx", "xls"}:
            return parse_redemption_excel(path)
        if kind == "weekly_sales" and extension == "pdf":
            return parse_weekly_sales_pdf(path)
    return []


def main() -> None:
    args = parse_args()
    loaded = load_env_file(Path(args.env_file))
    print(f"Loaded environment variable names: {len(loaded)}")
    token_env = args.token_env or f"WB_FINANCE_{args.token_owner.upper()}_TOKEN"
    token = os.getenv(token_env, "").strip()
    if not token:
        raise SystemExit(f"Token for owner '{args.token_owner}' not found in {token_env}.")
    date_from = date.fromisoformat(args.date_from)
    date_to = min(date.fromisoformat(args.date_to), date.today())
    if date_from > date_to:
        raise SystemExit("date-from must not be after date-to")

    run_id = f"wb_tax_documents_{datetime.now():%Y%m%d_%H%M%S}_{uuid.uuid4().hex[:8]}"
    snapshot_ts = datetime.now().isoformat(timespec="seconds")
    output_dir = Path(args.output_dir) if args.output_dir else Path("output") / "tax_documents" / args.token_owner / run_id
    output_dir.mkdir(parents=True, exist_ok=True)
    documents, errors = list_documents(token, args)
    selected: list[tuple[dict[str, object], str, str]] = []
    for item in documents:
        kind = document_kind(item)
        if not kind:
            continue
        extensions = item.get("extensions")
        values = extensions if isinstance(extensions, list) else [item.get("extension")]
        for extension in values:
            if str(extension or "").strip():
                selected.append((item, kind, str(extension).strip()))
    list_rows = []
    for item in documents:
        list_rows.append({
            "token_owner": args.token_owner, "token_env": token_env, "run_id": run_id,
            "snapshot_ts": snapshot_ts, "source_name": "documents.list",
            "raw_hash": stable_hash(item), "document_kind": document_kind(item), **item,
        })
    list_csv = output_dir / f"wb_tax_documents_list_{args.token_owner}_{date_from}_{date_to}.csv"
    write_csv(list_csv, list_rows)

    parsed_rows: list[dict[str, object]] = []
    if not args.list_only and selected:
        metadata_by_key = {
            (str(item.get("serviceName") or ""), extension): (item, kind)
            for item, kind, extension in selected
        }
        metadata_by_service = {
            str(item.get("serviceName") or ""): (item, kind)
            for item, kind, _extension in selected
        }
        for batch_index in range(0, len(selected), 50):
            batch = selected[batch_index : batch_index + 50]
            params = [{"extension": extension, "serviceName": item.get("serviceName")} for item, _kind, extension in batch]
            status, payload, raw = request_json(
                DOCUMENTS_DOWNLOAD_URL, token, method="POST", payload={"params": params},
                retry_429_seconds=max(305.0, args.retry_429_seconds), max_retries=args.max_retries,
            )
            data = payload.get("data") if isinstance(payload, dict) else None
            downloaded = data if isinstance(data, list) else [data] if isinstance(data, dict) else []
            if status != 200:
                errors.append({"stage": "download", "batch": batch_index // 50 + 1, "status": status, "body": raw[:1000]})
                continue
            for downloaded_item in downloaded:
                if not isinstance(downloaded_item, dict):
                    continue
                nested_items = [downloaded_item]
                outer_name = str(downloaded_item.get("fileName") or "")
                outer_document = downloaded_item.get("document")
                if outer_name.casefold() == "documents.zip" and isinstance(outer_document, str):
                    nested_items = []
                    with zipfile.ZipFile(io.BytesIO(base64.b64decode(outer_document))) as bundle:
                        for nested_name in bundle.namelist():
                            if nested_name.endswith("/"):
                                continue
                            nested_items.append({
                                "fileName": Path(nested_name).name,
                                "serviceName": Path(nested_name).stem,
                                "extension": Path(nested_name).suffix.lstrip("."),
                                "document": base64.b64encode(bundle.read(nested_name)).decode("ascii"),
                            })
                for document_item in nested_items:
                    key = (str(document_item.get("serviceName") or ""), str(document_item.get("extension") or ""))
                    metadata, kind = metadata_by_key.get(key, metadata_by_service.get(key[0], ({}, "")))
                    if not kind:
                        kind = document_kind(document_item)
                    try:
                        parsed = parse_downloaded_document(
                            document_item, metadata, kind, args.token_owner,
                            output_dir / "documents" if args.save_documents else None,
                        )
                    except Exception as exc:
                        errors.append({"stage": "parse", "serviceName": key[0], "extension": key[1], "error": str(exc)})
                        continue
                    for row in parsed:
                        enriched = {
                            "token_owner": args.token_owner, "token_env": token_env, "run_id": run_id,
                            "snapshot_ts": snapshot_ts, "source_name": "documents.download",
                            "raw_hash": stable_hash({"metadata": metadata, "row": row}),
                            "category": metadata.get("category"), "serviceName": metadata.get("serviceName") or key[0],
                            "extension": key[1], "fileName": document_item.get("fileName"),
                            **row,
                        }
                        parsed_rows.append(enriched)

    deduped = list({str(row["raw_hash"]): row for row in parsed_rows}.values())
    output_csv = output_dir / f"wb_tax_documents_{args.token_owner}_{date_from}_{date_to}.csv"
    write_csv(output_csv, deduped)
    manifest = {
        "status": "completed" if not errors else "partial", "run_id": run_id, "snapshot_ts": snapshot_ts,
        "token_owner": args.token_owner, "token_env": token_env, "date_from": date_from, "date_to": date_to,
        "documents_listed": len(documents), "documents_selected": len(selected),
        "selected_by_kind": {kind: sum(1 for _item, value, _ext in selected if value == kind) for kind in {value for _item, value, _ext in selected}},
        "rows": len(deduped), "list_csv": str(list_csv.resolve()), "output_csv": str(output_csv.resolve()),
        "errors": errors, "source_urls": [DOCUMENTS_LIST_URL, DOCUMENTS_DOWNLOAD_URL],
    }
    write_json(output_dir / "run_manifest.json", manifest)
    if errors:
        write_csv(output_dir / "errors.csv", errors)
        raise SystemExit(f"Tax documents collector finished partially for {args.token_owner}; see run_manifest.json")
    print(f"Completed tax documents: owner={args.token_owner}, listed={len(documents)}, selected={len(selected)}, rows={len(deduped)}")


if __name__ == "__main__":
    main()
