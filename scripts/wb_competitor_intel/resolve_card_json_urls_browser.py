import argparse
import csv
import json
import re
import time
from datetime import datetime
from pathlib import Path

import requests
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright


CARD_JSON_URL_RE = re.compile(
    r"https?://basket-\d{2}\.wbbasket\.ru/vol\d+/part\d+/(\d+)/info/ru/card\.json(?:\?[^\"'\s]*)?",
    re.I,
)

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/148.0.0.0 Safari/537.36"
)

SKIPPED_CURL_HEADERS = {
    "accept-encoding",
    "connection",
    "content-length",
    "cookie",
    "host",
}


def timestamp() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S")


def safe_int_text(value) -> str:
    text = str(value or "").strip()
    return text if re.fullmatch(r"\d{5,12}", text) else ""


def read_nm_ids_from_file(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    lines = [line for line in text.splitlines() if line.strip()]
    if not lines:
        return []

    # CSV from our collector has nm_id; prefer that over arbitrary numbers.
    if "," in lines[0] or ";" in lines[0] or "\t" in lines[0]:
        sample = "\n".join(lines[:5])
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
        reader = csv.DictReader(lines, dialect=dialect)
        field_map = {field.lower(): field for field in (reader.fieldnames or [])}
        nm_field = field_map.get("nm_id") or field_map.get("nmid") or field_map.get("nm")
        if nm_field:
            return [safe_int_text(row.get(nm_field)) for row in reader if safe_int_text(row.get(nm_field))]

    # Plain txt or unknown CSV: use one id per line first, then fallback regex.
    direct = [safe_int_text(line) for line in lines]
    direct = [item for item in direct if item]
    if direct:
        return direct
    return re.findall(r"\b\d{5,12}\b", text)


def unique_keep_order(values: list[str]) -> list[str]:
    seen = set()
    result = []
    for value in values:
        text = safe_int_text(value)
        if text and text not in seen:
            seen.add(text)
            result.append(text)
    return result


def product_url(nm_id: str) -> str:
    return f"https://www.wildberries.ru/catalog/{nm_id}/detail.aspx?targetUrl=MI"


def windows_quote(value: str) -> str:
    return f'"{str(value).replace(chr(34), chr(92) + chr(34))}"'


def useful_headers(headers: dict) -> list[tuple[str, str]]:
    result = []
    for name, value in headers.items():
        lower = str(name).lower()
        if lower.startswith(":") or lower in SKIPPED_CURL_HEADERS:
            continue
        result.append((str(name), str(value)))
    return result


def build_windows_curl(url: str, headers: dict) -> str:
    lines = [f"curl {windows_quote(url)} ^"]
    useful = useful_headers(headers)
    if not any(name.lower() == "user-agent" for name, _value in useful):
        useful.append(("User-Agent", DEFAULT_USER_AGENT))
    for index, (name, value) in enumerate(useful):
        suffix = " ^" if index < len(useful) - 1 else ""
        lines.append(f"  -H {windows_quote(f'{name}: {value}')}{suffix}")
    return "\n".join(lines) + "\n"


def fetch_card_json(url: str, referer: str) -> tuple[int, dict | None, str]:
    headers = {
        "Accept": "application/json,*/*",
        "Referer": referer,
        "User-Agent": DEFAULT_USER_AGENT,
    }
    response = requests.get(url, headers=headers, timeout=(5, 20))
    text = response.text
    if not text.strip().startswith("{"):
        return response.status_code, None, text[:500]
    try:
        return response.status_code, response.json(), ""
    except json.JSONDecodeError as exc:
        return response.status_code, None, str(exc)


def resolve_cards(args: argparse.Namespace) -> None:
    nm_ids = list(args.nm_ids)
    for file_name in args.nm_file:
        nm_ids.extend(read_nm_ids_from_file(Path(file_name)))
    nm_ids = unique_keep_order(nm_ids)
    if args.limit:
        nm_ids = nm_ids[: args.limit]
    if not nm_ids:
        raise SystemExit("No nm_id values passed. Use positional nm_id or --nm-file selected_top_cards.csv")

    output_dir = Path(args.output_dir or Path("outputs") / f"card_json_browser_{timestamp()}").resolve()
    raw_dir = output_dir / "raw_card_json"
    curl_dir = output_dir / "card_curls"
    raw_dir.mkdir(parents=True, exist_ok=True)
    curl_dir.mkdir(parents=True, exist_ok=True)

    captured_by_nm: dict[str, list[dict]] = {}

    with sync_playwright() as playwright:
        if args.cdp_url:
            browser = playwright.chromium.connect_over_cdp(args.cdp_url)
            context = browser.contexts[0] if browser.contexts else browser.new_context()
            page = context.pages[0] if context.pages else context.new_page()
        elif args.user_data_dir:
            context = playwright.chromium.launch_persistent_context(
                user_data_dir=args.user_data_dir,
                channel=args.channel,
                headless=args.headless,
                viewport={"width": 1400, "height": 1000},
                locale="ru-RU",
            )
            browser = None
            page = context.pages[0] if context.pages else context.new_page()
        else:
            browser = playwright.chromium.launch(channel=args.channel, headless=args.headless)
            context = browser.new_context(
                viewport={"width": 1400, "height": 1000},
                locale="ru-RU",
                user_agent=DEFAULT_USER_AGENT,
            )
            page = context.new_page()

        def on_request(request):
            match = CARD_JSON_URL_RE.search(request.url)
            if not match:
                return
            nm_id = match.group(1)
            captured_by_nm.setdefault(nm_id, []).append(
                {
                    "url": request.url.split("?")[0],
                    "method": request.method,
                    "headers": request.headers,
                    "captured_at": datetime.now().isoformat(timespec="seconds"),
                }
            )

        page.on("request", on_request)

        rows = []
        for index, nm_id in enumerate(nm_ids, start=1):
            detail_url = product_url(nm_id)
            print(f"{index}/{len(nm_ids)} open nm={nm_id} {detail_url}", flush=True)
            captured_by_nm[nm_id] = []
            error = ""

            try:
                page.goto(detail_url, wait_until="domcontentloaded", timeout=args.goto_timeout * 1000)
                try:
                    page.wait_for_load_state("networkidle", timeout=5000)
                except Exception:
                    pass
                if args.scroll:
                    for y in (350, 900, 0):
                        try:
                            page.evaluate("(y) => window.scrollTo(0, y)", y)
                            page.wait_for_timeout(500)
                        except Exception:
                            pass
            except PlaywrightTimeoutError as exc:
                error = f"goto_timeout: {exc}"
            except Exception as exc:
                error = f"goto_error: {type(exc).__name__}: {str(exc)[:300]}"

            deadline = time.time() + args.wait_seconds
            while time.time() < deadline and not captured_by_nm.get(nm_id):
                page.wait_for_timeout(250)

            captured = (captured_by_nm.get(nm_id) or [{}])[0]
            card_url = captured.get("url", "")
            curl_file = ""
            raw_json_file = ""
            status = 0
            data = None
            fetch_error = ""

            if card_url:
                curl_file = str((curl_dir / f"wb_card_{nm_id}_curl.txt").resolve())
                Path(curl_file).write_text(build_windows_curl(card_url, captured.get("headers") or {}), encoding="utf-8")
                try:
                    status, data, fetch_error = fetch_card_json(card_url, detail_url)
                except Exception as exc:
                    fetch_error = f"{type(exc).__name__}: {str(exc)[:300]}"
                if isinstance(data, dict):
                    raw_json_file = str((raw_dir / f"card_{nm_id}.json").resolve())
                    Path(raw_json_file).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            elif not error:
                error = "card_json_request_not_seen"

            row = {
                "nm_id": nm_id,
                "product_url": detail_url,
                "browser_url": page.url,
                "page_title": page.title()[:200],
                "card_json_url": card_url,
                "captured_at": captured.get("captured_at", ""),
                "curl_file": curl_file,
                "raw_json_file": raw_json_file,
                "json_status": status,
                "json_ok": isinstance(data, dict),
                "nm_id_in_json": data.get("nm_id", "") if isinstance(data, dict) else "",
                "nm_match": str(data.get("nm_id", "")) == str(nm_id) if isinstance(data, dict) else False,
                "imt_id": data.get("imt_id", "") if isinstance(data, dict) else "",
                "description_len": len(str(data.get("description") or "")) if isinstance(data, dict) else 0,
                "options_count": len(data.get("options") or []) if isinstance(data, dict) else 0,
                "grouped_options_count": len(data.get("grouped_options") or []) if isinstance(data, dict) else 0,
                "error": error or fetch_error,
            }
            rows.append(row)
            print(
                f"  card_url={'yes' if card_url else 'no'} json_ok={row['json_ok']} nm_match={row['nm_match']} status={status}",
                flush=True,
            )
            if args.sleep_between > 0 and index < len(nm_ids):
                page.wait_for_timeout(int(args.sleep_between * 1000))

        if args.cdp_url:
            browser.close()
        else:
            context.close()
            if browser:
                browser.close()

    csv_path = output_dir / "card_json_urls.csv"
    fields = [
        "nm_id",
        "product_url",
        "browser_url",
        "page_title",
        "card_json_url",
        "captured_at",
        "curl_file",
        "raw_json_file",
        "json_status",
        "json_ok",
        "nm_id_in_json",
        "nm_match",
        "imt_id",
        "description_len",
        "options_count",
        "grouped_options_count",
        "error",
    ]
    with csv_path.open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.DictWriter(file, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)

    missing = [row["nm_id"] for row in rows if not row["card_json_url"] or not row["nm_match"]]
    (output_dir / "missing_nm_ids.txt").write_text("\n".join(missing) + ("\n" if missing else ""), encoding="utf-8")

    ok_count = sum(1 for row in rows if row["json_ok"] and row["nm_match"])
    print("=" * 80)
    print(f"Done: {ok_count}/{len(rows)} card JSON files resolved")
    print(f"CSV: {csv_path}")
    print(f"Curl dir: {curl_dir}")
    print(f"Raw JSON dir: {raw_dir}")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Open WB product pages in Chrome and capture real basket card.json URLs.")
    parser.add_argument("nm_ids", nargs="*", help="WB nm_id values.")
    parser.add_argument("--nm-file", action="append", default=[], help="TXT/CSV file with nm_id values. Can be repeated.")
    parser.add_argument("--output-dir", default="", help="Output directory.")
    parser.add_argument("--limit", type=int, default=0, help="Limit nm_id count.")
    parser.add_argument("--headless", action="store_true", help="Run Chrome headless.")
    parser.add_argument("--channel", default="chrome", help="Playwright browser channel, usually chrome or msedge.")
    parser.add_argument("--user-data-dir", default="", help="Chrome profile directory for persistent context.")
    parser.add_argument("--cdp-url", default="", help="Attach to already running Chrome, e.g. http://127.0.0.1:9222")
    parser.add_argument("--goto-timeout", type=int, default=30, help="Page navigation timeout in seconds.")
    parser.add_argument("--wait-seconds", type=int, default=15, help="How long to wait for card.json request per product.")
    parser.add_argument("--sleep-between", type=float, default=1.0, help="Pause between products in seconds.")
    parser.add_argument("--no-scroll", dest="scroll", action="store_false", help="Do not scroll product page after opening.")
    parser.set_defaults(scroll=True)
    return parser.parse_args()


if __name__ == "__main__":
    resolve_cards(parse_args())
