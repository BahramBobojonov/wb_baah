import argparse
import csv
import gzip
import hashlib
import json
import math
import os
import random
import re
import shutil
import statistics
import subprocess
import sys
import time
import uuid
from collections import Counter, defaultdict
from datetime import date, datetime
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, quote_plus, urlencode, urlsplit, urlunsplit
from urllib.request import Request, urlopen


SEARCH_URL = "https://www.wildberries.ru/__internal/u-search/exactmatch/ru/common/v18/search"
DEFAULT_PVZ_URL = "https://static-basket-01.wbbasket.ru/vol0/data/all-poo-fr-v12.json"
DEFAULT_STORES_URL = "https://static-basket-01.wbbasket.ru/vol0/data/stores-data.json"
SEARCH_TAGS_URL = "https://www.wildberries.ru/__internal/u-search-tags/search-tags/api/v3/query"
SUGGESTS_URL = "https://www.wildberries.ru/__internal/u-suggests/suggests/api/v9/hint"
SEARCH_BANNERS_URL = "https://www.wildberries.ru/__internal/banners/banners/search"
WEBSITE_BANNERS_URL = "https://banners-website.wildberries.ru/public/v2/banners"
CARD_DETAIL_URL = "https://www.wildberries.ru/__internal/u-card/cards/v4/detail"
SITE_PATH_URL = "https://www.wildberries.ru/__internal/site-path/for-product"
CARD_VARIANTS_URL = "https://www.wildberries.ru/__internal/meta/meta/ru/common/v5/search/cardVariants"
DUPLICATES_URL = "https://www.wildberries.ru/__internal/meta/duplicates/ru/common/v8/search"
WIBES_URL = "https://www.wildberries.ru/__internal/api-wibes/esearch/v1/nms"
SUPPLIER_URL = "https://suppliers-shipment-2.wildberries.ru/api/v1/suppliers/{supplier_id}"
QUESTIONS_URL = "https://questions.wildberries.ru/api/v1/questions"
IDENTICAL_URL = "https://identical-products.wildberries.ru/api/v1/identical"

OFFICES_URL = "https://marketplace-api.wildberries.ru/api/v3/offices"
PROMOTION_COUNT_URL = "https://advert-api.wildberries.ru/adv/v1/promotion/count"
TARIFFS_BOX_URL = "https://common-api.wildberries.ru/api/v1/tariffs/box"
CONTENT_CARDS_LIST_URL = "https://content-api.wildberries.ru/content/v2/get/cards/list"
PRICES_GOODS_URL = "https://discounts-prices-api.wildberries.ru/api/v2/list/goods/filter"

VIEW_FLAG_IS_ADVERT = 64
HTTP_TIMEOUT = 30
DEFAULT_MAX_BASKET = 100
BRONZE_RUN_ID = ""
BRONZE_SNAPSHOT_TS = ""
DEST_PRESETS = {
    "moscow_center": [
        {"label": "moscow_center", "dest": "-1257786", "latitude": "55.7558", "longitude": "37.6173"},
    ],
    "moscow_3_sectors": [
        {"label": "moscow_center", "dest": "-1257786", "latitude": "55.7558", "longitude": "37.6173"},
        {"label": "moscow_west", "dest": "123585705", "latitude": "55.7520", "longitude": "37.4500"},
        {"label": "moscow_east", "dest": "1259570974", "latitude": "55.7870", "longitude": "37.7800"},
    ],
    "moscow": [
        {"label": "moscow_center", "dest": "-1257786", "latitude": "55.7558", "longitude": "37.6173"},
        {"label": "moscow_west", "dest": "123585705", "latitude": "55.7520", "longitude": "37.4500"},
        {"label": "moscow_east", "dest": "1259570974", "latitude": "55.7870", "longitude": "37.7800"},
    ],
    "volga": [
        {"label": "tatarstan_kazan", "dest": "-2133462", "latitude": "55.7961", "longitude": "49.1064"},
    ],
    "ural": [
        {"label": "sverdlovsk_ekb", "dest": "-5818883", "latitude": "56.8380", "longitude": "60.5970"},
    ],
    "south": [
        {"label": "krasnodar_city", "dest": "12358082", "latitude": "45.0783", "longitude": "39.0380"},
    ],
    "regions_core": [
        {"label": "moscow_center", "dest": "-1257786", "latitude": "55.7558", "longitude": "37.6173"},
        {"label": "moscow_west", "dest": "123585705", "latitude": "55.7520", "longitude": "37.4500"},
        {"label": "moscow_east", "dest": "1259570974", "latitude": "55.7870", "longitude": "37.7800"},
        {"label": "tatarstan_kazan", "dest": "-2133462", "latitude": "55.7961", "longitude": "49.1064"},
        {"label": "sverdlovsk_ekb", "dest": "-5818883", "latitude": "56.8380", "longitude": "60.5970"},
        {"label": "krasnodar_city", "dest": "12358082", "latitude": "45.0783", "longitude": "39.0380"},
    ],
}
DEFAULT_SEED_DEST = {"label": "Москва seed", "dest": "-1257786", "latitude": "55.7558", "longitude": "37.6173"}
DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/148.0.0.0 Safari/537.36"
)
RU_STOPWORDS = {
    "без",
    "для",
    "или",
    "как",
    "над",
    "под",
    "при",
    "про",
    "что",
    "это",
    "есть",
    "очень",
    "товар",
    "товара",
    "товары",
    "хорошо",
    "плохо",
    "все",
    "всё",
    "еще",
    "ещё",
    "уже",
    "был",
    "была",
    "были",
    "будет",
}


def now_stamp() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S")


def safe_filename(text: str) -> str:
    text = str(text or "").strip().lower()
    text = re.sub(r"[^\w]+", "_", text, flags=re.UNICODE)
    text = re.sub(r"_+", "_", text)
    return text.strip("_") or "value"


def as_int(value, default: int = 0) -> int:
    try:
        if value is None or value == "":
            return default
        return int(value)
    except (TypeError, ValueError):
        return default


def as_float(value):
    try:
        if value is None or value == "":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def bool_text(value: bool) -> str:
    return "1" if value else "0"


def json_text(value) -> str:
    if value is None or value == "":
        return ""
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def stable_hash(value) -> str:
    blob = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def new_run_id(prefix: str = "wb_competitor_intel") -> str:
    return f"{prefix}_{now_stamp()}_{uuid.uuid4().hex[:8]}"


def source_name_from_path(path: Path) -> str:
    parts = list(path.with_suffix("").parts)
    for marker in ("public", "cards", "official"):
        if marker in parts:
            index = parts.index(marker)
            return ".".join(parts[index:])
    return path.with_suffix("").name


def bronze_row(row: dict, source_name: str) -> dict:
    payload = dict(row)
    payload.pop("run_id", None)
    payload.pop("snapshot_ts", None)
    payload.pop("source_name", None)
    payload.pop("raw_hash", None)
    return {
        "run_id": BRONZE_RUN_ID,
        "snapshot_ts": BRONZE_SNAPSHOT_TS,
        "source_name": source_name,
        "raw_hash": stable_hash(payload),
        **row,
    }


def flatten_value(value):
    if isinstance(value, (dict, list)):
        return json_text(value)
    return value


def list_join(values, limit: int = 20) -> str:
    result = []
    for value in values:
        if value is None or value == "":
            continue
        text = str(value)
        if text not in result:
            result.append(text)
        if len(result) >= limit:
            break
    return " | ".join(result)


def value_type(value) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int) and not isinstance(value, bool):
        return "int"
    if isinstance(value, float):
        return "float"
    if isinstance(value, str):
        return "str"
    if isinstance(value, list):
        return "list"
    if isinstance(value, dict):
        return "dict"
    return type(value).__name__


def iter_json_fields(value, prefix: str = ""):
    if isinstance(value, dict):
        if prefix:
            yield prefix, value
        for key, item in value.items():
            path = f"{prefix}.{key}" if prefix else str(key)
            yield from iter_json_fields(item, path)
    elif isinstance(value, list):
        if prefix:
            yield prefix, value
        for index, item in enumerate(value):
            path = f"{prefix}[{index}]" if prefix else f"[{index}]"
            yield from iter_json_fields(item, path)
    elif prefix:
        yield prefix, value


def json_field_rows(nm_id: int, card: dict | None, source_url: str) -> list[dict]:
    if not isinstance(card, dict):
        return [
            {
                "nm_id": nm_id,
                "source_url": source_url,
                "fetch_status": "not_found",
                "path": "",
                "value_type": "",
                "value": "",
            }
        ]
    rows = []
    for path, value in iter_json_fields(card):
        rows.append(
            {
                "nm_id": card.get("nm_id", nm_id),
                "imt_id": card.get("imt_id", ""),
                "source_url": source_url,
                "fetch_status": "ok",
                "path": path,
                "value_type": value_type(value),
                "value": json_text(value) if isinstance(value, (dict, list)) else value,
            }
        )
    return rows


def pct(part: int, total: int) -> float:
    if not total:
        return 0.0
    return round(part * 100 / total, 2)


def median(values):
    cleaned = [value for value in values if isinstance(value, (int, float))]
    if not cleaned:
        return ""
    return statistics.median(cleaned)


def top_counter_text(values, limit: int = 8) -> str:
    counter = Counter(value for value in values if value not in ("", None))
    return " | ".join(f"{name}:{count}" for name, count in counter.most_common(limit))


def write_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    source_name = source_name_from_path(path)
    rows = [bronze_row(row, source_name) for row in rows]
    fieldnames = []
    for row in rows:
        for key in row:
            if key not in fieldnames:
                fieldnames.append(key)

    with path.open("w", newline="", encoding="utf-8-sig") as file:
        if not fieldnames:
            file.write("")
            return
        writer = csv.DictWriter(file, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: flatten_value(row.get(key)) for key in fieldnames})


def write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def load_queries(args: argparse.Namespace) -> list[str]:
    queries = []
    for query in args.queries or []:
        query = query.strip()
        if query:
            queries.append(query)

    if args.queries_file:
        path = Path(args.queries_file)
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if "," in line and path.suffix.lower() == ".csv":
                line = line.split(",", 1)[0].strip()
            if line:
                queries.append(line)

    unique = []
    seen = set()
    for query in queries:
        key = query.lower()
        if key not in seen:
            seen.add(key)
            unique.append(query)
    return unique


def load_nm_ids(args: argparse.Namespace) -> list[str]:
    nm_ids = []
    for value in args.nm_id or []:
        nm_ids.extend(re.findall(r"\d+", str(value)))

    if args.nm_ids_file:
        path = Path(args.nm_ids_file)
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            nm_ids.extend(re.findall(r"\d+", line))

    unique = []
    seen = set()
    for nm_id in nm_ids:
        nm_id = str(as_int(nm_id, 0))
        if nm_id != "0" and nm_id not in seen:
            seen.add(nm_id)
            unique.append(nm_id)
    return unique


def clean_curl_text(text: str) -> str:
    return text.replace("^\r\n", " ").replace("^\n", " ").replace("^", "")


def extract_quoted_after(pattern: str, text: str) -> str | None:
    match = re.search(pattern, text, flags=re.IGNORECASE | re.DOTALL)
    if not match:
        return None
    return match.group(1)


def parse_cookie_header(cookie_header: str) -> dict[str, str]:
    cookies = {}
    for part in cookie_header.split(";"):
        if "=" not in part:
            continue
        name, value = part.split("=", 1)
        cookies[name.strip()] = value.strip()
    return cookies


def parse_curl_template(path: Path) -> tuple[str, dict[str, str], dict[str, str]]:
    text = clean_curl_text(path.read_text(encoding="utf-8", errors="replace"))
    url = extract_quoted_after(r"curl\s+\"([^\"]+)\"", text)
    if not url:
        url = extract_quoted_after(r"curl\s+'([^']+)'", text)
    if not url:
        raise RuntimeError(f"Could not find URL in curl file: {path}")

    headers = {}
    for header in re.findall(r"-H\s+\"([^\"]+)\"", text, flags=re.IGNORECASE | re.DOTALL):
        if ":" in header:
            name, value = header.split(":", 1)
            headers[name.strip().lower()] = value.strip()
    for header in re.findall(r"-H\s+'([^']+)'", text, flags=re.IGNORECASE | re.DOTALL):
        if ":" in header:
            name, value = header.split(":", 1)
            headers[name.strip().lower()] = value.strip()

    cookie_header = (
        extract_quoted_after(r"(?:-b|--cookie)\s+\"([^\"]+)\"", text)
        or extract_quoted_after(r"(?:-b|--cookie)\s+'([^']+)'", text)
        or headers.get("cookie", "")
        or ""
    )
    cookies = parse_cookie_header(cookie_header)
    headers.pop("cookie", None)
    return url, headers, cookies


def parse_template_dest(template_url: str) -> str:
    params = dict(parse_qsl(urlsplit(template_url).query, keep_blank_values=True))
    return params.get("dest", "")


def load_dests(args: argparse.Namespace, template_url: str) -> list[dict]:
    dests = []
    for preset_name in args.dest_preset or []:
        preset = DEST_PRESETS.get(preset_name)
        if not preset:
            raise RuntimeError(f"Unknown --dest-preset {preset_name!r}. Available: {', '.join(sorted(DEST_PRESETS))}")
        dests.extend(dict(item) for item in preset)

    for raw in args.dest or []:
        label, dest = (raw.split("=", 1) if "=" in raw else (raw, raw))
        dests.append({"label": label.strip(), "dest": dest.strip(), "latitude": "", "longitude": ""})

    if args.dest_file:
        path = Path(args.dest_file)
        with path.open("r", encoding="utf-8-sig", newline="") as file:
            sample = file.read(2048)
            file.seek(0)
            try:
                dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
            except csv.Error:
                dialect = csv.excel
            reader = csv.DictReader(file, dialect=dialect)
            for row in reader:
                normalized = {str(key or "").strip().lower(): str(value or "").strip() for key, value in row.items()}
                dest = normalized.get("dest") or normalized.get("dest_id") or normalized.get("value")
                if not dest:
                    continue
                dests.append(
                    {
                        "label": normalized.get("label") or normalized.get("name") or normalized.get("city") or dest,
                        "dest": dest,
                        "latitude": normalized.get("latitude") or normalized.get("lat") or "",
                        "longitude": normalized.get("longitude") or normalized.get("lon") or normalized.get("lng") or "",
                    }
                )

    if not dests:
        template_dest = parse_template_dest(template_url)
        if not template_dest:
            print("No dest found in arguments or curl file. Using Moscow seed dest for warehouse discovery.")
            dests.append(dict(DEFAULT_SEED_DEST))
        else:
            dests.append({"label": "template", "dest": template_dest, "latitude": "", "longitude": ""})

    unique = []
    seen = set()
    for item in dests:
        key = item["dest"]
        if key not in seen:
            seen.add(key)
            unique.append(item)
    return unique


def default_pvz_file() -> Path:
    local_cache = Path(__file__).resolve().parent.parent / "wb_search_auto_cookies" / "output" / "all-poo-fr-v12.json"
    if local_cache.exists():
        return local_cache
    return Path("all-poo-fr-v12.json")


def default_stores_file() -> Path:
    local_cache = Path(__file__).resolve().parent.parent / "wb_search_auto_cookies" / "output" / "stores-data.json"
    if local_cache.exists():
        return local_cache
    return Path("stores-data.json")


def load_pvz_data(path: Path, url: str) -> object:
    if path.exists():
        print(f"Reading PVZ cache: {path}")
        return json.loads(path.read_text(encoding="utf-8"))
    print(f"Downloading PVZ data: {url}")
    data = http_json(url)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return data


def load_static_json_cache(path: Path, url: str, label: str) -> object:
    if path.exists():
        print(f"Reading {label} cache: {path}")
        return json.loads(path.read_text(encoding="utf-8"))
    print(f"Downloading {label}: {url}")
    data = http_json(url)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return data


def iter_pvz_items(data: object):
    if isinstance(data, list):
        for country_block in data:
            if not isinstance(country_block, dict):
                continue
            country = country_block.get("country", "")
            for item in country_block.get("items") or []:
                if isinstance(item, dict):
                    row = dict(item)
                    row["_country"] = country
                    yield row
    elif isinstance(data, dict):
        for item in data.get("items") or []:
            if isinstance(item, dict):
                yield dict(item)


def pvz_lat_lon(item: dict) -> tuple[float | None, float | None]:
    coords = item.get("coordinates") or []
    if len(coords) < 2:
        return None, None
    lat = as_float(coords[0])
    lon = as_float(coords[1])
    return lat, lon


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    radius = 6371.0
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * radius * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def pvz_label(item: dict) -> str:
    address = str(item.get("address") or "").strip()
    pvz_id = str(item.get("id") or "").strip()
    return f"{address} [{pvz_id}]".strip()


def warehouse_lat_lon(warehouse: dict) -> tuple[float | None, float | None]:
    return as_float(warehouse.get("latitude")), as_float(warehouse.get("longitude"))


def warehouse_text_needles(warehouse: dict) -> list[str]:
    raw_values = [
        warehouse.get("city", ""),
        warehouse.get("address", ""),
        warehouse.get("name", ""),
        clean_store_location_name(warehouse.get("name", "")),
    ]
    needles = []
    stopwords = {"wb", "склад", "продавца", "сц", "ск", "обл", "область", "ru"}
    for value in raw_values:
        text = str(value or "").strip().lower()
        if len(text) >= 4 and text not in needles:
            needles.append(text)
        for token in re.findall(r"[0-9a-zа-яё-]{4,}", text, flags=re.IGNORECASE):
            token = token.lower().strip("-")
            if token and token not in stopwords and token not in needles:
                needles.append(token)
    return sorted(needles, key=len, reverse=True)


def find_nearest_pvz(warehouse: dict, pvz_items: list[dict]) -> tuple[dict | None, float | str]:
    wh_lat, wh_lon = warehouse_lat_lon(warehouse)
    if wh_lat is not None and wh_lon is not None:
        candidates = []
        for item in pvz_items:
            lat, lon = pvz_lat_lon(item)
            if lat is None or lon is None:
                continue
            candidates.append((haversine_km(wh_lat, wh_lon, lat, lon), item))
        if candidates:
            distance, item = min(candidates, key=lambda value: value[0])
            return item, round(distance, 3)

    for needle in warehouse_text_needles(warehouse):
        for item in pvz_items:
            if needle and needle in str(item.get("address") or "").lower():
                return item, f"text_match:{needle}"

    return None, ""


def build_auto_dests_from_top_warehouses(
    serp_rows: list[dict],
    warehouse_lookup: dict[str, dict],
    pvz_items: list[dict],
    top_n: int,
) -> tuple[list[dict], list[dict]]:
    wh_counter = Counter(str(row.get("wh") or "").strip() for row in serp_rows if str(row.get("wh") or "").strip())
    total = sum(wh_counter.values())
    pvz_dest_counts = Counter(str(item.get("dest") or "") for item in pvz_items if item.get("dest") not in (None, ""))
    auto_dests = []
    errors = []
    seen_dest = set()

    for wh, products_count in wh_counter.most_common(top_n):
        warehouse = warehouse_lookup.get(wh)
        if not warehouse:
            errors.append(
                {
                    "wh": wh,
                    "products_count": products_count,
                    "share_percent": pct(products_count, total),
                    "reason": "warehouse_lookup_missing",
                    "hint": "Pass WB token with offices access or --warehouses-csv.",
                }
            )
            continue

        pvz_item, distance = find_nearest_pvz(warehouse, pvz_items)
        if not pvz_item or not pvz_item.get("dest"):
            errors.append(
                {
                    "wh": wh,
                    "wh_label": warehouse_label(warehouse_lookup, wh),
                    "products_count": products_count,
                    "share_percent": pct(products_count, total),
                    "reason": "pvz_dest_not_found",
                }
            )
            continue

        dest = str(pvz_item.get("dest"))
        lat, lon = pvz_lat_lon(pvz_item)
        row = {
            "label": f"wh_{wh}_{warehouse.get('city') or warehouse.get('name') or dest}",
            "dest": dest,
            "latitude": "" if lat is None else lat,
            "longitude": "" if lon is None else lon,
            "source_wh": wh,
            "source_wh_label": warehouse_label(warehouse_lookup, wh),
            "source_wh_name": warehouse.get("name", ""),
            "source_wh_city": warehouse.get("city", ""),
            "source_wh_address": warehouse.get("address", ""),
            "products_count": products_count,
            "share_percent": pct(products_count, total),
            "pvz_id": pvz_item.get("id", ""),
            "pvz_address": pvz_item.get("address", ""),
            "pvz_label": pvz_label(pvz_item),
            "pvz_count_for_dest": pvz_dest_counts.get(dest, ""),
            "match_distance_km": distance,
        }
        if dest in seen_dest:
            errors.append({**row, "reason": "duplicate_dest_skipped"})
            continue
        seen_dest.add(dest)
        auto_dests.append(row)

    return auto_dests, errors


def merge_public_rows(base: dict[str, list[dict]], extra: dict[str, list[dict]]) -> None:
    for key, rows in extra.items():
        base.setdefault(key, []).extend(rows)


def curl_binary() -> str:
    for candidate in ("curl.exe", "curl"):
        found = shutil.which(candidate)
        if found:
            return found
    raise RuntimeError("curl is not found in PATH.")


class PublicClient:
    def __init__(self, curl_url: str, curl_headers: dict[str, str], cookies: dict[str, str], raw_dir: Path):
        self.curl_url = curl_url
        self.curl_headers = curl_headers
        self.cookies = cookies
        self.raw_dir = raw_dir
        self.curl = curl_binary()

    def wbauid(self) -> str:
        return self.cookies.get("_wbauid") or str(random.randint(10**17, 10**18 - 1))

    def cookie_header(self) -> str:
        return "; ".join(f"{name}={value}" for name, value in self.cookies.items())

    def headers(self, query: str = "") -> dict[str, str]:
        headers = dict(self.curl_headers)
        headers.setdefault("accept", "*/*")
        headers.setdefault("accept-language", "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7")
        headers.setdefault("x-requested-with", "XMLHttpRequest")
        headers.setdefault("x-userid", "0")
        headers.setdefault("x-spa-version", "14.11.7")
        headers.setdefault("user-agent", DEFAULT_USER_AGENT)
        if query:
            headers["referer"] = f"https://www.wildberries.ru/catalog/0/search.aspx?search={quote_plus(query)}"
            headers["x-queryid"] = f"qid{self.wbauid()}{time.strftime('%Y%m%d%H%M%S')}"
        headers.pop("cookie", None)
        headers.pop("accept-encoding", None)
        return headers

    def run(self, url: str, query: str = "", raw_name: str = "") -> tuple[int, object | None, str]:
        command = [
            self.curl,
            "-4",
            "-L",
            "--silent",
            "--show-error",
            "--connect-timeout",
            "20",
            "--max-time",
            "70",
            "--write-out",
            "\n__HTTP_STATUS__:%{http_code}",
            url,
            "-b",
            self.cookie_header(),
        ]
        for name, value in self.headers(query=query).items():
            command.extend(["-H", f"{name}: {value}"])

        try:
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=100,
            )
        except subprocess.TimeoutExpired as exc:
            return 0, None, f"curl timeout after {exc.timeout}s"
        output = result.stdout
        marker = "\n__HTTP_STATUS__:"
        if marker not in output:
            error_text = result.stderr or output or f"curl failed without HTTP marker, returncode={result.returncode}"
            return 0, None, error_text
        body, status_text = output.rsplit(marker, 1)
        status = as_int(status_text.strip(), 0)

        data = None
        text = body.strip()
        if text.startswith(("{", "[")):
            try:
                data = json.loads(text)
            except json.JSONDecodeError:
                data = None
        if raw_name:
            raw_path = self.raw_dir / f"{raw_name}.json"
            payload = {
                "url": url,
                "status": status,
                "curl_returncode": result.returncode,
                "curl_stderr": result.stderr,
                "parsed_json": data,
                "body_preview": "" if data is not None else text[:2000],
            }
            write_json(raw_path, payload)
        return status, data, body or result.stderr


def build_search_url(template_url: str, query: str, page: int, dest: str, resultset: str = "catalog") -> str:
    parts = urlsplit(template_url)
    if "/__internal/u-search/" not in parts.path:
        parts = urlsplit(SEARCH_URL)
    params = dict(parse_qsl(parts.query, keep_blank_values=True))
    params.setdefault("ab_testing", "false")
    params.setdefault("appType", "64")
    params.setdefault("autoselectFilters", "false")
    params.setdefault("curr", "rub")
    params.setdefault("hide_dtype", "15")
    params.setdefault("hide_vflags", "4294967296")
    params.setdefault("inheritFilters", "false")
    params.setdefault("lang", "ru")
    params.setdefault("locale", "ru")
    params.setdefault("scale", "4")
    params.setdefault("spp", "30")
    params.setdefault("sort", "popular")
    params.setdefault("suppressSpellcheck", "false")
    params["query"] = query
    params["page"] = str(page)
    params["dest"] = dest
    params["resultset"] = resultset
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(params), parts.fragment))


def build_url(base: str, params: dict) -> str:
    parts = urlsplit(base)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(params), parts.fragment))


def http_json(url: str, headers: dict | None = None, method: str = "GET", payload=None):
    body = None
    request_headers = {
        "User-Agent": DEFAULT_USER_AGENT,
        "Accept": "application/json,*/*",
        "Accept-Encoding": "gzip, deflate",
    }
    if headers:
        request_headers.update(headers)
    if payload is not None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request_headers["Content-Type"] = "application/json"
    request = Request(url, data=body, headers=request_headers, method=method)
    with urlopen(request, timeout=HTTP_TIMEOUT) as response:
        raw = response.read()
        if response.getheader("content-encoding") == "gzip":
            raw = gzip.decompress(raw)
        return json.loads(raw.decode("utf-8", errors="replace"))


def extract_products(data) -> list[dict]:
    if not isinstance(data, dict):
        return []
    products = data.get("data", {}).get("products") or data.get("products") or data.get("data", {}).get("cards") or []
    return [item for item in products if isinstance(item, dict)]


def search_total(data) -> str:
    if not isinstance(data, dict):
        return ""
    if data.get("total") is not None:
        return data.get("total")
    if isinstance(data.get("data"), dict):
        return data["data"].get("total", "")
    return ""


def search_metadata(data) -> dict:
    if not isinstance(data, dict):
        return {}
    metadata = data.get("metadata") or data.get("data", {}).get("metadata") or {}
    return metadata if isinstance(metadata, dict) else {}


def product_nm_id(product: dict) -> str:
    for key in ("id", "nmId", "nm_id", "root"):
        value = product.get(key)
        if value is not None and value != "":
            return str(value)
    return ""


def product_view_flags(product: dict) -> int:
    return as_int(product.get("viewFlags"), 0)


def product_is_advert(product: dict) -> bool:
    return bool(product_view_flags(product) & VIEW_FLAG_IS_ADVERT)


def price_from_product(product: dict, key: str):
    values = []
    for size in product.get("sizes") or []:
        if isinstance(size, dict):
            value = (size.get("price") or {}).get(key)
            if isinstance(value, (int, float)):
                values.append(value / 100)
    return min(values) if values else None


def discount_percent(product: dict):
    basic = price_from_product(product, "basic")
    price = price_from_product(product, "product")
    if not basic or not price:
        return None
    return round((basic - price) * 100 / basic, 2)


def product_option_ids(product: dict) -> str:
    return list_join((size.get("optionId") for size in product.get("sizes") or [] if isinstance(size, dict)), limit=30)


def product_colors(product: dict) -> str:
    return list_join((color.get("name") for color in product.get("colors") or [] if isinstance(color, dict)), limit=20)


def normalize_warehouse_row(row: dict) -> dict:
    source = dict(row)
    for key, value in row.items():
        source.setdefault(str(key).lower(), value)
    aliases = {
        "id": ("id", "ID", "officeId", "office_id", "warehouseId", "warehouseID", "warehouse_id", "wh", "whId", "wh_id"),
        "name": ("name", "officeName", "warehouseName", "warehouse_name", "office_name", "wh_name"),
        "city": ("city", "officeCity", "warehouseCity", "warehouse_city", "office_city", "wh_city"),
        "address": ("address", "fullAddress", "officeAddress", "warehouseAddress", "warehouse_address", "office_address", "wh_address"),
        "federalDistrict": ("federalDistrict", "federal_district", "district", "wh_federalDistrict"),
        "cargoType": ("cargoType", "cargo_type", "wh_cargoType"),
        "deliveryType": ("deliveryType", "delivery_type", "wh_deliveryType"),
        "longitude": ("longitude", "lon", "lng"),
        "latitude": ("latitude", "lat"),
    }
    normalized = {}
    for target, keys in aliases.items():
        normalized[target] = ""
        for key in keys:
            value = source.get(key, source.get(str(key).lower()))
            if value not in (None, ""):
                normalized[target] = str(value)
                break
    for key in ("type", "transit", "import", "isWb", "country", "workingHours"):
        value = source.get(key, source.get(str(key).lower()))
        normalized[key] = "" if value in (None, "") else str(value)
    return normalized


def clean_store_location_name(name: str) -> str:
    text = str(name or "")
    text = re.sub(r"\b(WB|Wildberries)\b", " ", text, flags=re.IGNORECASE)
    text = re.sub(r"(?i)\b(?:склад|продавца|сц|ск|обл|область|республика)\b", " ", text)
    text = re.sub(r"[^0-9A-Za-zА-Яа-яЁё -]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip(" -")
    return text


def store_city_guess(name: str) -> str:
    cleaned = clean_store_location_name(name)
    parts = [part for part in re.split(r"\s+", cleaned) if len(part) >= 3]
    if not parts:
        return cleaned
    return " ".join(parts[:2])


def rows_from_stores_data(data) -> list[dict]:
    rows = []
    source = data if isinstance(data, list) else (data or {}).get("items", []) if isinstance(data, dict) else []
    for item in source:
        if not isinstance(item, dict):
            continue
        row = normalize_warehouse_row(item)
        row["city"] = row.get("city") or store_city_guess(row.get("name", ""))
        row["address"] = row.get("address") or row.get("name", "")
        row["source"] = "stores-data"
        rows.append(row)
    return rows


def merge_warehouse_lookup(base: dict[str, dict], rows: list[dict], *, overwrite: bool = False) -> None:
    for row in rows:
        warehouse_id = str(row.get("id") or "").strip()
        if not warehouse_id:
            continue
        if overwrite or warehouse_id not in base:
            base[warehouse_id] = row
            continue
        existing = base[warehouse_id]
        for key, value in row.items():
            if existing.get(key) in (None, "") and value not in (None, ""):
                existing[key] = value


def warehouse_label(lookup: dict[str, dict], warehouse_id) -> str:
    warehouse_id = str(warehouse_id or "").strip()
    if not warehouse_id:
        return ""
    item = lookup.get(warehouse_id)
    if not item:
        return warehouse_id
    name = item.get("name") or warehouse_id
    city = item.get("city") or ""
    if city and city.lower() not in name.lower():
        return f"{name} ({city}, id {warehouse_id})"
    return f"{name} (id {warehouse_id})"


def add_warehouse_fields(row: dict, lookup: dict[str, dict], source_key: str = "wh", prefix: str = "wh") -> None:
    warehouse_id = str(row.get(source_key) or "").strip()
    item = lookup.get(warehouse_id, {}) if warehouse_id else {}
    row[f"{prefix}_label"] = warehouse_label(lookup, warehouse_id)
    row[f"{prefix}_name"] = item.get("name", "")
    row[f"{prefix}_city"] = item.get("city", "")
    row[f"{prefix}_address"] = item.get("address", "")
    row[f"{prefix}_federalDistrict"] = item.get("federalDistrict", "")
    row[f"{prefix}_type"] = item.get("type", "")
    row[f"{prefix}_isWb"] = item.get("isWb", "")
    row[f"{prefix}_country"] = item.get("country", "")
    row[f"{prefix}_source"] = item.get("source", "")


def product_row(query: str, dest_label: str, dest: str, page: int, position: int, product: dict, total: str, metadata: dict, warehouse_lookup: dict) -> dict:
    price = price_from_product(product, "product")
    basic_price = price_from_product(product, "basic")
    row = {
        "query": query,
        "dest_label": dest_label,
        "dest": dest,
        "page": page,
        "position_on_page": position,
        "global_position": (page - 1) * 100 + position,
        "total_catalog": total,
        "normquery": metadata.get("normquery", ""),
        "catalog_type": metadata.get("catalog_type", ""),
        "catalog_value": metadata.get("catalog_value", ""),
        "presetId": (product.get("meta") or {}).get("presetId", metadata.get("presetId", "")),
        "nm_id": product_nm_id(product),
        "root": product.get("root", ""),
        "kindId": product.get("kindId", ""),
        "name": product.get("name", ""),
        "brand": product.get("brand", ""),
        "brandId": product.get("brandId", ""),
        "siteBrandId": product.get("siteBrandId", ""),
        "supplier": product.get("supplier", ""),
        "supplierId": product.get("supplierId", ""),
        "supplierRating": product.get("supplierRating", ""),
        "supplierFlags": product.get("supplierFlags", ""),
        "subjectId": product.get("subjectId", ""),
        "subjectParentId": product.get("subjectParentId", ""),
        "entity": product.get("entity", ""),
        "matchId": product.get("matchId", ""),
        "pics": product.get("pics", ""),
        "rating": product.get("rating", ""),
        "reviewRating": product.get("reviewRating", ""),
        "nmReviewRating": product.get("nmReviewRating", ""),
        "feedbacks": product.get("feedbacks", ""),
        "nmFeedbacks": product.get("nmFeedbacks", ""),
        "price_rub": price,
        "basic_price_rub": basic_price,
        "discount_percent": discount_percent(product),
        "sizes_count": len(product.get("sizes") or []),
        "option_ids": product_option_ids(product),
        "colors": product_colors(product),
        "volume": product.get("volume", ""),
        "weight": product.get("weight", ""),
        "totalQuantity": product.get("totalQuantity", ""),
        "time1": product.get("time1", ""),
        "time2": product.get("time2", ""),
        "wh": product.get("wh", ""),
        "dtype": product.get("dtype", ""),
        "dist": product.get("dist", ""),
        "viewFlags": product_view_flags(product),
        "is_advert": bool_text(product_is_advert(product)),
        "has_ad_log": bool_text(bool(product.get("logs") or product.get("log"))),
        "panelPromoId": product.get("panelPromoId", ""),
        "isNew": bool_text(bool(product.get("isNew"))),
    }
    add_warehouse_fields(row, warehouse_lookup, source_key="wh", prefix="wh")
    return row


def parse_filters(query: str, dest_item: dict, data, total_filters: str = "") -> list[dict]:
    if not isinstance(data, dict):
        return []
    payload = data.get("data") or data
    filters = payload.get("filters") or []
    total_filters = payload.get("total", total_filters)
    rows = []
    for filter_index, item_filter in enumerate(filters, start=1):
        if not isinstance(item_filter, dict):
            continue
        common = {
            "query": query,
            "dest_label": dest_item["label"],
            "dest": dest_item["dest"],
            "total_filters": total_filters,
            "filter_index": filter_index,
            "filter_key": item_filter.get("key", ""),
            "filter_name": item_filter.get("name", ""),
            "filter_type": item_filter.get("type", ""),
            "items_count": len(item_filter.get("items") or []),
            "minPriceU": item_filter.get("minPriceU", ""),
            "maxPriceU": item_filter.get("maxPriceU", ""),
            "minTime": item_filter.get("minTime", ""),
            "maxTime": item_filter.get("maxTime", ""),
            "range_from": item_filter.get("from", ""),
            "range_to": item_filter.get("to", ""),
        }
        items = item_filter.get("items") or []
        if not items:
            rows.append({**common, "item_index": "", "item_id": "", "item_name": "", "item_count": ""})
            continue
        for item_index, filter_item in enumerate(items, start=1):
            if isinstance(filter_item, dict):
                rows.append(
                    {
                        **common,
                        "item_index": item_index,
                        "item_id": filter_item.get("id", ""),
                        "item_name": filter_item.get("name", ""),
                        "item_count": filter_item.get("count", ""),
                    }
                )
    return rows


def parse_search_tags(query: str, dest_item: dict, data) -> list[dict]:
    rows = []
    if not isinstance(data, list):
        return rows
    for block_index, block in enumerate(data, start=1):
        if not isinstance(block, dict):
            continue
        for element_index, element in enumerate(block.get("el") or [], start=1):
            if isinstance(element, dict):
                rows.append(
                    {
                        "query": query,
                        "dest_label": dest_item["label"],
                        "dest": dest_item["dest"],
                        "block_index": block_index,
                        "block_type": block.get("t", ""),
                        "block_sa": block.get("sa", ""),
                        "element_index": element_index,
                        "idx": element.get("idx", ""),
                        "st": element.get("st", ""),
                        "tag_query": element.get("q", ""),
                        "tag_text": element.get("txt", ""),
                    }
                )
    return rows


def parse_suggests(query: str, dest_item: dict, data) -> list[dict]:
    rows = []
    if not isinstance(data, dict):
        return rows
    mt = data.get("mt") or {}
    blocks = data.get("bl") or []
    if not blocks:
        return [
            {
                "query": query,
                "dest_label": dest_item["label"],
                "dest": dest_item["dest"],
                "meta_mtr": mt.get("mtr", ""),
                "meta_mstr": mt.get("mstr", ""),
                "meta_msdr": mt.get("msdr", ""),
                "block_index": "",
                "block_type": "",
                "element_index": "",
                "suggest_text": "",
                "insert_text": "",
                "target": "",
                "sih": "",
                "logs_len": len(str(mt.get("logs") or "")),
            }
        ]
    for block_index, block in enumerate(blocks, start=1):
        if not isinstance(block, dict):
            continue
        for element_index, element in enumerate(block.get("el") or [], start=1):
            if isinstance(element, dict):
                rows.append(
                    {
                        "query": query,
                        "dest_label": dest_item["label"],
                        "dest": dest_item["dest"],
                        "meta_mtr": mt.get("mtr", ""),
                        "meta_mstr": mt.get("mstr", ""),
                        "meta_msdr": mt.get("msdr", ""),
                        "block_index": block_index,
                        "block_type": block.get("t", ""),
                        "element_index": element_index,
                        "suggest_text": element.get("txt", ""),
                        "insert_text": element.get("in", ""),
                        "target": element.get("q", ""),
                        "sih": bool_text(bool(element.get("sih"))),
                        "logs_len": len(str(element.get("logs") or "")),
                    }
                )
    return rows


def parse_banners(query: str, dest_item: dict, endpoint_type: str, data) -> list[dict]:
    rows = []
    if endpoint_type == "search_banners" and isinstance(data, dict):
        metadata = data.get("metadata") or {}
        banners = (data.get("data") or {}).get("banners") or []
        context = metadata.get("context", "")
        preset = metadata.get("presetId", "")
    elif endpoint_type == "website_banners" and isinstance(data, list):
        banners = data
        context = ""
        preset = ""
    else:
        return rows
    for banner_index, banner in enumerate(banners, start=1):
        if not isinstance(banner, dict):
            continue
        adv_params = {}
        if isinstance(banner.get("advParams"), str) and banner.get("advParams", "").strip().startswith("{"):
            try:
                adv_params = json.loads(banner["advParams"])
            except json.JSONDecodeError:
                adv_params = {}
        rows.append(
            {
                "query": query,
                "dest_label": dest_item["label"],
                "dest": dest_item["dest"],
                "endpoint_type": endpoint_type,
                "banner_context": context,
                "banner_presetId": preset,
                "banner_index": banner_index,
                "uid": banner.get("UID", banner.get("uid", "")),
                "banner_type": banner.get("Type", banner.get("bannerType", banner.get("type", ""))),
                "href": banner.get("Href", banner.get("href", "")),
                "src": banner.get("Src", banner.get("src", "")),
                "alt": banner.get("Alt", banner.get("alt", "")),
                "promoText": banner.get("promoText", ""),
                "cpm": banner.get("cpm", ""),
                "ordBannerMark": banner.get("OrdBannerMark", banner.get("ordBannerMark", "")),
                "adv_is_commercial": adv_params.get("is_commercial", ""),
                "adv_creative_type": adv_params.get("creative_type", ""),
                "adv_target_link": adv_params.get("target_link", ""),
                "adv_encrypted_rate_len": len(str(adv_params.get("encrypted_rate") or "")),
            }
        )
    return rows


def stock_rows(product: dict) -> list[dict]:
    rows = []
    for size in product.get("sizes") or []:
        if not isinstance(size, dict):
            continue
        for stock in size.get("stocks") or []:
            if not isinstance(stock, dict):
                continue
            rows.append(
                {
                    "optionId": size.get("optionId", ""),
                    "wh": stock.get("wh", ""),
                    "dtype": stock.get("dtype", ""),
                    "dist": stock.get("dist", ""),
                    "qty": stock.get("qty", ""),
                    "priority": stock.get("priority", ""),
                    "time1": stock.get("time1", ""),
                    "time2": stock.get("time2", ""),
                }
            )
    return rows


def parse_dimensions(text: str) -> tuple[str, str]:
    match = re.search(r"(\d{2,4})\s*[xх*×]\s*(\d{2,4})", text or "", flags=re.IGNORECASE)
    if not match:
        return "", ""
    return match.group(1), match.group(2)


def card_product_rows(query: str, dest_item: dict, requested_nm: str, data, warehouse_lookup: dict) -> tuple[list[dict], list[dict]]:
    products = extract_products(data)
    product_rows = []
    stocks = []
    for product in products:
        width, height = parse_dimensions(product.get("name", ""))
        stock_list = stock_rows(product)
        row = {
            "query": query,
            "dest_label": dest_item["label"],
            "dest": dest_item["dest"],
            "requested_nm": requested_nm,
            "nm_id": product.get("id", ""),
            "root": product.get("root", ""),
            "kindId": product.get("kindId", ""),
            "name": product.get("name", ""),
            "width": width,
            "height": height,
            "brand": product.get("brand", ""),
            "brandId": product.get("brandId", ""),
            "siteBrandId": product.get("siteBrandId", ""),
            "supplier": product.get("supplier", ""),
            "supplierId": product.get("supplierId", ""),
            "supplierRating": product.get("supplierRating", ""),
            "subjectId": product.get("subjectId", ""),
            "subjectParentId": product.get("subjectParentId", ""),
            "entity": product.get("entity", ""),
            "matchId": product.get("matchId", ""),
            "pics": product.get("pics", ""),
            "reviewRating": product.get("reviewRating", ""),
            "feedbacks": product.get("feedbacks", ""),
            "price_rub": price_from_product(product, "product"),
            "basic_price_rub": price_from_product(product, "basic"),
            "discount_percent": discount_percent(product),
            "sizes_count": len(product.get("sizes") or []),
            "stocks_count": len(stock_list),
            "stock_qty_sum": sum(as_int(item.get("qty"), 0) for item in stock_list),
            "stock_whs": list_join((item.get("wh") for item in stock_list), limit=50),
            "totalQuantity": product.get("totalQuantity", ""),
            "time1": product.get("time1", ""),
            "time2": product.get("time2", ""),
            "wh": product.get("wh", ""),
            "dtype": product.get("dtype", ""),
            "dist": product.get("dist", ""),
            "volume": product.get("volume", ""),
            "weight": product.get("weight", ""),
            "colors": product_colors(product),
            "viewFlags": product_view_flags(product),
            "is_advert": bool_text(product_is_advert(product)),
            "panelPromoId": product.get("panelPromoId", ""),
            "promotions": list_join(product.get("promotions") or [], limit=100),
        }
        add_warehouse_fields(row, warehouse_lookup, source_key="wh", prefix="wh")
        product_rows.append(row)
        for stock_index, stock in enumerate(stock_list, start=1):
            stock_row = {
                "query": query,
                "dest_label": dest_item["label"],
                "dest": dest_item["dest"],
                "requested_nm": requested_nm,
                "nm_id": product.get("id", ""),
                "root": product.get("root", ""),
                "name": product.get("name", ""),
                "stock_index": stock_index,
                **stock,
            }
            add_warehouse_fields(stock_row, warehouse_lookup, source_key="wh", prefix="warehouse")
            stocks.append(stock_row)
    return product_rows, stocks


def basket_host_by_vol(vol: int) -> str:
    ranges = [
        (143, 1),
        (287, 2),
        (431, 3),
        (719, 4),
        (1007, 5),
        (1061, 6),
        (1115, 7),
        (1169, 8),
        (1313, 9),
        (1601, 10),
        (1655, 11),
        (1919, 12),
        (2045, 13),
        (2189, 14),
        (2405, 15),
        (2621, 16),
        (2837, 17),
        (3053, 18),
        (3269, 19),
        (3485, 20),
        (3701, 21),
        (3917, 22),
        (4133, 23),
        (4349, 24),
        (4565, 25),
        (4877, 26),
        (5189, 27),
        (5501, 28),
        (5813, 29),
        (6125, 30),
        (6437, 31),
        (6749, 32),
        (7061, 33),
        (7373, 34),
        (7685, 35),
        (7997, 36),
        (8309, 37),
        (8621, 38),
        (8933, 39),
        (9245, 40),
        (10493, 41),
        (11741, 42),
        (12989, 43),
        (14237, 44),
        (15485, 45),
        (99999, 46),
    ]
    for max_vol, basket in ranges:
        if vol <= max_vol:
            return f"basket-{basket:02d}.wbbasket.ru"
    return "basket-46.wbbasket.ru"


def card_json_url(nm_id: int, host: str | None = None) -> str:
    vol = nm_id // 100000
    part = nm_id // 1000
    host = host or basket_host_by_vol(vol)
    return f"https://{host}/vol{vol}/part{part}/{nm_id}/info/ru/card.json"


def fetch_card_json(nm_id: int, max_basket: int = DEFAULT_MAX_BASKET):
    first_url = card_json_url(nm_id)
    try:
        return first_url, http_json(first_url)
    except Exception:
        pass
    for basket in range(1, max_basket + 1):
        url = card_json_url(nm_id, host=f"basket-{basket:02d}.wbbasket.ru")
        if url == first_url:
            continue
        try:
            return url, http_json(url)
        except Exception:
            continue
    return first_url, None


def option_rows_from_card(card: dict, source_url: str) -> list[dict]:
    rows = []
    nm_id = card.get("nm_id", "")
    imt_id = card.get("imt_id", "")
    grouped = card.get("grouped_options") or []
    if grouped:
        for group_index, group in enumerate(grouped, start=1):
            if not isinstance(group, dict):
                continue
            for option_index, option in enumerate(group.get("options") or [], start=1):
                if isinstance(option, dict):
                    rows.append(
                        {
                            "nm_id": nm_id,
                            "imt_id": imt_id,
                            "source_url": source_url,
                            "group_index": group_index,
                            "group_name": group.get("group_name", ""),
                            "option_index": option_index,
                            "option_name": option.get("name", ""),
                            "option_value": option.get("value", ""),
                            "is_variable": bool_text(bool(option.get("is_variable"))),
                            "charc_type": option.get("charc_type", ""),
                            "variable_values": list_join(option.get("variable_values") or [], limit=80),
                        }
                    )
        return rows
    for option_index, option in enumerate(card.get("options") or [], start=1):
        if isinstance(option, dict):
            rows.append(
                {
                    "nm_id": nm_id,
                    "imt_id": imt_id,
                    "source_url": source_url,
                    "group_index": "",
                    "group_name": "",
                    "option_index": option_index,
                    "option_name": option.get("name", ""),
                    "option_value": option.get("value", ""),
                    "is_variable": bool_text(bool(option.get("is_variable"))),
                    "charc_type": option.get("charc_type", ""),
                    "variable_values": list_join(option.get("variable_values") or [], limit=80),
                }
            )
    return rows


def seo_rows(nm_id: int, card: dict | None, source_url: str) -> tuple[dict, list[dict]]:
    if not isinstance(card, dict):
        return {"nm_id": nm_id, "source_url": source_url, "fetch_status": "not_found"}, []
    description = str(card.get("description") or "")
    options = card.get("options") or []
    grouped = card.get("grouped_options") or []
    row = {
        "nm_id": card.get("nm_id", nm_id),
        "imt_id": card.get("imt_id", ""),
        "source_url": source_url,
        "fetch_status": "ok",
        "imt_name": card.get("imt_name", ""),
        "slug": card.get("slug", ""),
        "subj_name": card.get("subj_name", ""),
        "subj_root_name": card.get("subj_root_name", ""),
        "vendor_code": card.get("vendor_code", ""),
        "description": description,
        "description_len": len(description),
        "contents": card.get("contents", ""),
        "nm_colors_names": card.get("nm_colors_names", ""),
        "brand_name": (card.get("selling") or {}).get("brand_name", ""),
        "supplier_id": (card.get("selling") or {}).get("supplier_id", ""),
        "photo_count": (card.get("media") or {}).get("photo_count", ""),
        "subject_id": (card.get("data") or {}).get("subject_id", ""),
        "subject_root_id": (card.get("data") or {}).get("subject_root_id", ""),
        "chrt_ids": list_join((card.get("data") or {}).get("chrt_ids") or [], limit=80),
        "colors_nm_ids": list_join(card.get("colors") or [], limit=100),
        "options_count": len(options),
        "grouped_options_count": len(grouped),
        "create_date": card.get("create_date", ""),
        "update_date": card.get("update_date", ""),
    }
    return row, option_rows_from_card(card, source_url)


def fetch_feedbacks(imt_id: int):
    urls = [
        f"https://feedbacks1.wb.ru/feedbacks/v2/{imt_id}",
        f"https://feedbacks2.wb.ru/feedbacks/v2/{imt_id}",
        f"https://feedbacks1.wb.ru/feedbacks/v1/{imt_id}",
        f"https://feedbacks2.wb.ru/feedbacks/v1/{imt_id}",
    ]
    for url in urls:
        try:
            data = http_json(url)
        except Exception:
            continue
        if isinstance(data, dict):
            return url, data
    return urls[0], None


def feedback_text(feedback: dict) -> str:
    parts = [feedback.get("pros", ""), feedback.get("cons", ""), feedback.get("text", "")]
    return " ".join(str(part).strip() for part in parts if part)


def tokenize_ru(text: str) -> list[str]:
    tokens = re.findall(r"[a-zA-Zа-яА-ЯёЁ]{3,}", text.lower())
    return [token for token in tokens if token not in RU_STOPWORDS]


def counter_text(counter: Counter, limit: int = 30) -> str:
    return " | ".join(f"{word}:{count}" for word, count in counter.most_common(limit))


def parse_feedback_data(
    imt_id: int,
    source_url: str,
    data: dict | None,
    limit: int,
    requested_nm_id: str = "",
    product_title: str = "",
    query: str = "",
    dest_label: str = "",
) -> tuple[list[dict], dict]:
    if not isinstance(data, dict):
        return [], {
            "requested_nm_id": requested_nm_id,
            "imt_id": imt_id,
            "product_title": product_title,
            "source_url": source_url,
            "fetch_status": "not_found",
        }
    feedbacks = data.get("feedbacks") or []
    selected_feedbacks = feedbacks if limit < 0 else feedbacks[:limit]
    rows = []
    positive_terms = Counter()
    negative_terms = Counter()
    neutral_terms = Counter()
    valuation_values = []
    positive_count = 0
    negative_count = 0
    with_answer = 0
    for feedback_index, feedback in enumerate(selected_feedbacks, start=1):
        if not isinstance(feedback, dict):
            continue
        valuation = as_int(feedback.get("productValuation") or feedback.get("valuation"), 0)
        text = feedback_text(feedback)
        if valuation:
            valuation_values.append(valuation)
        if valuation >= 4:
            positive_count += 1
            positive_terms.update(tokenize_ru(text))
        elif valuation and valuation <= 3:
            negative_count += 1
            negative_terms.update(tokenize_ru(text))
        else:
            neutral_terms.update(tokenize_ru(text))
        answer = feedback.get("answer") or {}
        if answer:
            with_answer += 1
        rows.append(
            {
                "requested_nm_id": requested_nm_id,
                "feedback_nm_id": feedback.get("nmId", feedback.get("nmID", "")),
                "imt_id": imt_id,
                "product_title": product_title,
                "query": query,
                "dest_label": dest_label,
                "source_url": source_url,
                "feedback_index": feedback_index,
                "id": feedback.get("id", ""),
                "nm_id": feedback.get("nmId", feedback.get("nmID", "")),
                "createdDate": feedback.get("createdDate", ""),
                "productValuation": valuation,
                "color": feedback.get("color", ""),
                "size": feedback.get("size", ""),
                "matchingSize": feedback.get("matchingSize", ""),
                "pros": feedback.get("pros", ""),
                "cons": feedback.get("cons", ""),
                "text": feedback.get("text", ""),
                "full_text": text,
                "text_len": len(text),
                "has_text": bool_text(bool(text)),
                "has_photo": bool_text(bool(feedback.get("photoLinks") or feedback.get("photos"))),
                "has_video": bool_text(bool(feedback.get("video") or feedback.get("videos"))),
                "answer_text": answer.get("text", "") if isinstance(answer, dict) else "",
            }
        )
    summary = {
        "requested_nm_id": requested_nm_id,
        "imt_id": imt_id,
        "product_title": product_title,
        "query": query,
        "dest_label": dest_label,
        "source_url": source_url,
        "fetch_status": "ok",
        "valuation": data.get("valuation", ""),
        "feedbackCount": data.get("feedbackCount", ""),
        "feedbackCountWithText": data.get("feedbackCountWithText", ""),
        "feedbackCountWithPhoto": data.get("feedbackCountWithPhoto", ""),
        "feedbackCountWithVideo": data.get("feedbackCountWithVideo", ""),
        "parsed_feedbacks_count": len(rows),
        "avg_parsed_valuation": round(sum(valuation_values) / len(valuation_values), 2) if valuation_values else "",
        "positive_feedbacks_count": positive_count,
        "negative_feedbacks_count": negative_count,
        "with_answer_count": with_answer,
        "valuationDistribution": json_text(data.get("valuationDistribution")),
        "valuationDistributionPercent": json_text(data.get("valuationDistributionPercent")),
        "matchingSizePercentages": json_text(data.get("matchingSizePercentages")),
        "top_positive_terms": counter_text(positive_terms),
        "top_negative_terms": counter_text(negative_terms),
        "top_neutral_terms": counter_text(neutral_terms),
    }
    return rows, summary


def feedback_text_rows(feedback_rows: list[dict]) -> list[dict]:
    rows = []
    for row in feedback_rows:
        rows.append(
            {
                "requested_nm_id": row.get("requested_nm_id", ""),
                "feedback_nm_id": row.get("feedback_nm_id") or row.get("nm_id", ""),
                "nm_id": row.get("nm_id", ""),
                "imt_id": row.get("imt_id", ""),
                "product_title": row.get("product_title", ""),
                "createdDate": row.get("createdDate", ""),
                "productValuation": row.get("productValuation", ""),
                "color": row.get("color", ""),
                "size": row.get("size", ""),
                "matchingSize": row.get("matchingSize", ""),
                "pros": row.get("pros", ""),
                "cons": row.get("cons", ""),
                "text": row.get("text", ""),
                "full_text": row.get("full_text", ""),
                "has_text": row.get("has_text", ""),
                "has_photo": row.get("has_photo", ""),
                "has_video": row.get("has_video", ""),
                "answer_text": row.get("answer_text", ""),
                "feedback_id": row.get("id", ""),
                "query": row.get("query", ""),
                "dest_label": row.get("dest_label", ""),
                "source_url": row.get("source_url", ""),
            }
        )
    return rows


def parse_supplier(supplier_id: str, data) -> dict:
    if not isinstance(data, dict):
        return {"supplierId": supplier_id, "fetch_status": "not_found"}
    return {
        "supplierId": data.get("id", supplier_id),
        "fetch_status": "ok",
        "rating": data.get("rating", ""),
        "valuation": data.get("valuation", ""),
        "valuationToHundredths": data.get("valuationToHundredths", ""),
        "feedbacksCount": data.get("feedbacksCount", ""),
        "registrationDate": data.get("registrationDate", ""),
        "saleItemQuantity": data.get("saleItemQuantity", ""),
        "deliveryDuration": data.get("deliveryDuration", ""),
        "suppRatio": data.get("suppRatio", ""),
        "ratioMarkSupp": data.get("ratioMarkSupp", ""),
        "isPremium": bool_text(bool(data.get("isPremium"))),
        "supplierLoyaltyProgramLevel": data.get("supplierLoyaltyProgramLevel", ""),
        "hasLogo": bool_text(bool(data.get("hasLogo"))),
        "hasBanner": bool_text(bool(data.get("hasBanner"))),
        "activityTypes": json_text(data.get("activityTypes")),
    }


def parse_site_path(nm_id: str, data) -> list[dict]:
    rows = []
    if not isinstance(data, dict):
        return rows
    for index, item in enumerate(data.get("sitePath") or [], start=1):
        if isinstance(item, dict):
            rows.append(
                {
                    "nm_id": nm_id,
                    "path_index": index,
                    "category_id": item.get("id", ""),
                    "category_name": item.get("name", ""),
                    "pageUrl": item.get("pageUrl", ""),
                    "rawQuery": item.get("rawQuery", ""),
                    "brandAndSubjectUrl": data.get("brandAndSubjectUrl", ""),
                }
            )
    return rows


def related_summary(endpoint_type: str, nm_id: str, data) -> dict:
    total = ""
    count = 0
    item_ids = []
    if isinstance(data, dict):
        if isinstance(data.get("pagination"), dict):
            total = data["pagination"].get("total", "")
        products = data.get("products") or data.get("items") or data.get("data") or []
        if isinstance(products, list):
            count = len(products)
            for item in products[:50]:
                if isinstance(item, dict):
                    item_ids.append(item.get("id") or item.get("nmId") or item.get("nmID"))
    elif isinstance(data, list):
        count = len(data)
        for item in data[:50]:
            if isinstance(item, dict):
                item_ids.append(item.get("id") or item.get("nmId") or item.get("nmID"))
    return {
        "endpoint_type": endpoint_type,
        "nm_id": nm_id,
        "total": total,
        "count": count,
        "sample_nm_ids": list_join(item_ids, limit=50),
    }


def build_serp_summary(rows: list[dict]) -> list[dict]:
    groups = defaultdict(list)
    for row in rows:
        groups[(row.get("query", ""), row.get("dest_label", ""), row.get("dest", ""))].append(row)
    result = []
    for (query, dest_label, dest), items in sorted(groups.items()):
        prices = [as_float(row.get("price_rub")) for row in items if as_float(row.get("price_rub")) is not None]
        feedbacks = [as_float(row.get("feedbacks")) for row in items if as_float(row.get("feedbacks")) is not None]
        ratings = [as_float(row.get("reviewRating")) for row in items if as_float(row.get("reviewRating")) is not None]
        time2_values = [as_float(row.get("time2")) for row in items if as_float(row.get("time2")) is not None]
        ad_count = sum(1 for row in items if row.get("is_advert") == "1")
        first_page = [row for row in items if as_int(row.get("global_position"), 9999) <= 100]
        weak_first_page = [row for row in first_page if as_int(row.get("feedbacks"), 0) < 200]
        result.append(
            {
                "query": query,
                "dest_label": dest_label,
                "dest": dest,
                "products_collected": len(items),
                "pages_collected": len(set(row.get("page") for row in items)),
                "total_catalog": max([as_int(row.get("total_catalog"), 0) for row in items] or [0]),
                "ad_count": ad_count,
                "ad_share_percent": pct(ad_count, len(items)),
                "first_ad_position": min([as_int(row.get("global_position"), 0) for row in items if row.get("is_advert") == "1"] or [""]),
                "median_price_rub": round(median(prices), 2) if prices else "",
                "min_price_rub": min(prices) if prices else "",
                "max_price_rub": max(prices) if prices else "",
                "median_feedbacks": round(median(feedbacks), 2) if feedbacks else "",
                "median_reviewRating": round(median(ratings), 2) if ratings else "",
                "median_time2": round(median(time2_values), 2) if time2_values else "",
                "weak_top20_count": len(weak_first_page),
                "top_suppliers": top_counter_text((row.get("supplier") for row in items), limit=10),
                "top_brands": top_counter_text((row.get("brand") for row in items), limit=10),
                "top_warehouses": top_counter_text((row.get("wh_label") or row.get("wh") for row in items), limit=10),
                "ad_suppliers": top_counter_text((row.get("supplier") for row in items if row.get("is_advert") == "1"), limit=10),
            }
        )
    return result


def build_warehouse_distribution(rows: list[dict]) -> list[dict]:
    groups = defaultdict(list)
    totals = Counter()
    for row in rows:
        wh = str(row.get("wh") or "").strip()
        if not wh:
            continue
        key = (row.get("query", ""), row.get("dest_label", ""), row.get("dest", ""), wh)
        groups[key].append(row)
        totals[key[:3]] += 1
    result = []
    for (query, dest_label, dest, wh), items in sorted(groups.items(), key=lambda item: (item[0][0], item[0][1], -len(item[1]))):
        positions = [as_int(row.get("global_position"), 0) for row in items if as_int(row.get("global_position"), 0)]
        ad_count = sum(1 for row in items if row.get("is_advert") == "1")
        first = items[0]
        result.append(
            {
                "query": query,
                "dest_label": dest_label,
                "dest": dest,
                "wh": wh,
                "wh_label": first.get("wh_label") or wh,
                "wh_name": first.get("wh_name", ""),
                "wh_city": first.get("wh_city", ""),
                "wh_address": first.get("wh_address", ""),
                "wh_type": first.get("wh_type", ""),
                "wh_isWb": first.get("wh_isWb", ""),
                "wh_country": first.get("wh_country", ""),
                "wh_source": first.get("wh_source", ""),
                "products_count": len(items),
                "share_percent": pct(len(items), totals[(query, dest_label, dest)]),
                "ad_count": ad_count,
                "ad_share_percent": pct(ad_count, len(items)),
                "min_position": min(positions) if positions else "",
                "median_position": round(median(positions), 2) if positions else "",
                "nm_ids": list_join((row.get("nm_id") for row in items), limit=80),
                "top_suppliers": top_counter_text((row.get("supplier") for row in items), limit=10),
            }
        )
    return result


def build_card_warehouse_distribution(stocks: list[dict]) -> list[dict]:
    groups = defaultdict(list)
    total_qty = sum(as_int(row.get("qty"), 0) for row in stocks)
    for row in stocks:
        wh = str(row.get("wh") or "").strip()
        if wh:
            groups[wh].append(row)
    result = []
    for wh, items in sorted(groups.items(), key=lambda item: (-sum(as_int(row.get("qty"), 0) for row in item[1]), as_int(item[0], 0))):
        qty_sum = sum(as_int(row.get("qty"), 0) for row in items)
        time2_values = [as_float(row.get("time2")) for row in items if as_float(row.get("time2")) is not None]
        first = items[0]
        result.append(
            {
                "wh": wh,
                "warehouse_label": first.get("warehouse_label") or wh,
                "warehouse_name": first.get("warehouse_name", ""),
                "warehouse_city": first.get("warehouse_city", ""),
                "warehouse_address": first.get("warehouse_address", ""),
                "warehouse_type": first.get("warehouse_type", ""),
                "warehouse_isWb": first.get("warehouse_isWb", ""),
                "warehouse_country": first.get("warehouse_country", ""),
                "warehouse_source": first.get("warehouse_source", ""),
                "stock_rows_count": len(items),
                "qty_sum": qty_sum,
                "qty_share_percent": pct(qty_sum, total_qty),
                "variants_count": len(set(row.get("nm_id") for row in items if row.get("nm_id"))),
                "min_time2": min(time2_values) if time2_values else "",
                "median_time2": median(time2_values),
                "max_time2": max(time2_values) if time2_values else "",
                "nm_ids": list_join((row.get("nm_id") for row in items), limit=100),
            }
        )
    return result


def official_request(token: str, url: str, method: str = "GET", payload=None, params: dict | None = None):
    if params:
        url = build_url(url, params)
    return http_json(url, headers={"Authorization": token}, method=method, payload=payload)


def rows_from_offices(data) -> list[dict]:
    if isinstance(data, list):
        source = data
    elif isinstance(data, dict):
        source = data.get("offices") or data.get("warehouses") or data.get("data") or data.get("result") or data.get("items") or []
    else:
        source = []
    return [normalize_warehouse_row(row) for row in source if isinstance(row, dict)]


def rows_from_tariffs_box(data) -> list[dict]:
    rows = []
    payload = ((data or {}).get("response") or {}).get("data") or {}
    for item in payload.get("warehouseList") or []:
        if isinstance(item, dict):
            row = dict(item)
            row["dtNextBox"] = payload.get("dtNextBox", "")
            row["dtTillMax"] = payload.get("dtTillMax", "")
            rows.append(row)
    return rows


def rows_from_content_cards(data) -> list[dict]:
    cards = ((data or {}).get("cards") or (data or {}).get("data", {}).get("cards") or [])
    rows = []
    for card in cards:
        if isinstance(card, dict):
            rows.append(
                {
                    "nmID": card.get("nmID", ""),
                    "imtID": card.get("imtID", ""),
                    "vendorCode": card.get("vendorCode", ""),
                    "subjectName": card.get("subjectName", ""),
                    "brand": card.get("brand", ""),
                    "title": card.get("title", ""),
                    "description": card.get("description", ""),
                    "photos_count": len(card.get("photos") or []),
                    "sizes_count": len(card.get("sizes") or []),
                    "characteristics": json_text(card.get("characteristics")),
                    "createdAt": card.get("createdAt", ""),
                    "updatedAt": card.get("updatedAt", ""),
                }
            )
    return rows


def rows_from_prices_goods(data) -> list[dict]:
    goods = ((data or {}).get("data") or {}).get("listGoods") or (data or {}).get("listGoods") or []
    rows = []
    for item in goods:
        if isinstance(item, dict):
            row = dict(item)
            row["sizes"] = json_text(item.get("sizes"))
            rows.append(row)
    return rows


def run_official_api(token: str, output_dir: Path, api_errors: list[dict]) -> dict[str, list[dict]]:
    result = {}
    if not token:
        return result

    endpoints = [
        ("wb_warehouses", OFFICES_URL, "GET", None, None, rows_from_offices),
        ("promotion_count", PROMOTION_COUNT_URL, "GET", None, None, lambda data: [{"raw": json_text(data)}]),
        ("tariffs_box", TARIFFS_BOX_URL, "GET", None, {"date": date.today().isoformat()}, rows_from_tariffs_box),
        (
            "content_cards",
            CONTENT_CARDS_LIST_URL,
            "POST",
            {"settings": {"cursor": {"limit": 100}, "filter": {"withPhoto": -1}}},
            None,
            rows_from_content_cards,
        ),
        ("prices_goods", PRICES_GOODS_URL, "GET", None, {"limit": "1000"}, rows_from_prices_goods),
    ]
    for name, url, method, payload, params, parser in endpoints:
        try:
            data = official_request(token, url, method=method, payload=payload, params=params)
            write_json(output_dir / "raw" / "official" / f"{name}.json", data)
            rows = parser(data)
            write_csv(output_dir / "official" / f"{name}.csv", rows)
            result[name] = rows
            print(f"official {name}: ok rows={len(rows)}")
        except Exception as exc:
            api_errors.append({"endpoint": name, "url": url, "error": str(exc)[:1200]})
            print(f"official {name}: failed ({str(exc)[:140]})")
    return result


def collect_public(args: argparse.Namespace, client: PublicClient, queries: list[str], dests: list[dict], output_dir: Path, warehouse_lookup: dict[str, dict], api_errors: list[dict]) -> dict[str, list[dict]]:
    serp_rows = []
    query_total_rows = []
    filter_rows = []
    tag_rows = []
    suggest_rows = []
    banner_rows = []

    for query_index, query in enumerate(queries, start=1):
        print("=" * 80)
        print(f"query {query_index}/{len(queries)}: {query}")
        for dest_item in dests:
            dest_label = dest_item["label"]
            dest = dest_item["dest"]
            print(f"dest={dest_label} ({dest})")
            fetched_pages = set()
            first_total = 0

            def fetch_catalog_page(page: int, page_zone: str) -> bool:
                url = build_search_url(client.curl_url, query=query, page=page, dest=dest, resultset="catalog")
                raw_name = f"search_catalog_{safe_filename(query)}_{safe_filename(dest_label)}_p{page}"
                status, data, body = client.run(url, query=query, raw_name=raw_name)
                print(f"  catalog page={page} status={status}")
                if status != 200 or not isinstance(data, dict):
                    api_errors.append({"endpoint": "public_search_catalog", "query": query, "dest": dest, "page": page, "status": status, "error": str(body)[:1000]})
                    return False
                products = extract_products(data)
                total = search_total(data)
                metadata = search_metadata(data)
                total_int = as_int(total, 0)
                query_total_rows.append(
                    {
                        "query": query,
                        "dest_label": dest_label,
                        "dest": dest,
                        "page": page,
                        "page_zone": page_zone,
                        "total_catalog": total,
                        "products_count": len(products),
                        "estimated_pages_100": math.ceil(total_int / 100) if total_int else "",
                        "normquery": metadata.get("normquery", ""),
                        "catalog_type": metadata.get("catalog_type", ""),
                        "catalog_value": metadata.get("catalog_value", ""),
                    }
                )
                for position, product in enumerate(products, start=1):
                    row = product_row(query, dest_label, dest, page, position, product, total, metadata, warehouse_lookup)
                    row["page_zone"] = page_zone
                    serp_rows.append(row)
                fetched_pages.add(page)
                return bool(products)

            for page in range(1, args.pages + 1):
                if not fetch_catalog_page(page, "head"):
                    break
                if page == 1:
                    first_total = as_int(query_total_rows[-1].get("total_catalog"), 0)
                if page < args.pages and args.sleep_pages > 0:
                    time.sleep(random.uniform(args.sleep_pages * 0.6, args.sleep_pages * 1.4))

            if args.tail_pages > 0:
                if not first_total:
                    matching_totals = [
                        as_int(row.get("total_catalog"), 0)
                        for row in query_total_rows
                        if row.get("query") == query and row.get("dest") == dest
                    ]
                    first_total = max(matching_totals or [0])
                total_pages = math.ceil(first_total / 100) if first_total else 0
                tail_cursor = min(total_pages, max(1, args.tail_max_page)) if total_pages else 0
                tail_pages_collected = 0
                tail_pages_probed = 0
                for page in range(tail_cursor, 0, -1):
                    if tail_pages_collected >= args.tail_pages or tail_pages_probed >= args.tail_probe_pages:
                        break
                    if page in fetched_pages:
                        continue
                    tail_pages_probed += 1
                    has_products = fetch_catalog_page(page, "tail")
                    if has_products:
                        tail_pages_collected += 1
                    if tail_pages_collected < args.tail_pages and args.sleep_pages > 0:
                        time.sleep(random.uniform(args.sleep_pages * 0.6, args.sleep_pages * 1.4))

            if not args.skip_serp_enrichment:
                filter_url = build_search_url(client.curl_url, query=query, page=1, dest=dest, resultset="filters")
                status, data, body = client.run(filter_url, query=query, raw_name=f"search_filters_{safe_filename(query)}_{safe_filename(dest_label)}")
                if status == 200:
                    filter_rows.extend(parse_filters(query, dest_item, data))
                else:
                    api_errors.append({"endpoint": "public_search_filters", "query": query, "dest": dest, "status": status, "error": str(body)[:1000]})

                tags_url = build_url(SEARCH_TAGS_URL, {"query": query, "dest": dest, "lang": "ru", "locale": "ru", "appType": "1"})
                status, data, body = client.run(tags_url, query=query, raw_name=f"search_tags_{safe_filename(query)}_{safe_filename(dest_label)}")
                if status == 200:
                    tag_rows.extend(parse_search_tags(query, dest_item, data))

                suggests_url = build_url(
                    SUGGESTS_URL,
                    {"ab_testing": "false", "gender": "common", "locale": "ru", "lang": "ru", "appType": "1", "h1": "", "query": query},
                )
                status, data, body = client.run(suggests_url, query=query, raw_name=f"suggests_{safe_filename(query)}_{safe_filename(dest_label)}")
                if status == 200:
                    suggest_rows.extend(parse_suggests(query, dest_item, data))

                if dest_item.get("latitude") and dest_item.get("longitude"):
                    banner_params = {
                        "urltype": "null",
                        "apptype": "1",
                        "displaytype": "3",
                        "longitude": dest_item["longitude"],
                        "latitude": dest_item["latitude"],
                        "country": "1",
                        "culture": "ru",
                        "dest": dest,
                        "ab_testing": "false",
                        "scale": "4",
                        "query": query,
                    }
                    status, data, body = client.run(build_url(SEARCH_BANNERS_URL, banner_params), query=query, raw_name=f"search_banners_{safe_filename(query)}_{safe_filename(dest_label)}")
                    if status == 200:
                        banner_rows.extend(parse_banners(query, dest_item, "search_banners", data))
                    status, data, body = client.run(build_url(WEBSITE_BANNERS_URL, {key: value for key, value in banner_params.items() if key not in {"query", "urltype"}} | {"urltype": "0"}), query=query, raw_name=f"website_banners_{safe_filename(query)}_{safe_filename(dest_label)}")
                    if status == 200:
                        banner_rows.extend(parse_banners(query, dest_item, "website_banners", data))

            if query_index < len(queries) and args.sleep_queries > 0:
                time.sleep(random.uniform(args.sleep_queries * 0.6, args.sleep_queries * 1.4))

    result = {
        "serp_products": serp_rows,
        "query_totals": query_total_rows,
        "serp_filters": filter_rows,
        "search_tags": tag_rows,
        "suggests": suggest_rows,
        "banners": banner_rows,
    }
    return result


def top_serp_items(serp_rows: list[dict], top_n: int) -> list[dict]:
    groups = defaultdict(list)
    for row in sorted(serp_rows, key=lambda item: as_int(item.get("global_position"), 999999)):
        groups[(row.get("query", ""), row.get("dest_label", ""), row.get("dest", ""))].append(row)

    selected = []
    seen = set()
    for rows in groups.values():
        count = 0
        for row in rows:
            nm = str(row.get("nm_id") or "")
            key = (row.get("query", ""), row.get("dest", ""), nm)
            if not nm or key in seen:
                continue
            seen.add(key)
            selected.append(row)
            count += 1
            if count >= top_n:
                break
    return selected


def segment_serp_items(serp_rows: list[dict], segment: str, limit: int, *, random_sample: bool = False, seed: int | None = None) -> list[dict]:
    groups = defaultdict(list)
    rows = [row for row in serp_rows if row.get("page_zone") == segment]
    if random_sample:
        rng = random.Random(seed)
        rng.shuffle(rows)
    else:
        reverse = segment == "tail"
        rows = sorted(rows, key=lambda item: as_int(item.get("global_position"), 0), reverse=reverse)
    for row in rows:
        groups[(row.get("query", ""), row.get("dest_label", ""), row.get("dest", ""))].append(row)

    selected = []
    seen = set()
    for rows in groups.values():
        count = 0
        for row in rows:
            nm = str(row.get("nm_id") or "")
            key = (row.get("query", ""), row.get("dest", ""), nm)
            if not nm or key in seen:
                continue
            seen.add(key)
            copied = dict(row)
            copied["selected_segment"] = f"random_{segment}" if random_sample else segment
            selected.append(copied)
            count += 1
            if count >= limit:
                break
    return selected


def tail_serp_items(serp_rows: list[dict], tail_n: int) -> list[dict]:
    return segment_serp_items(serp_rows, "tail", tail_n)


def random_tail_serp_items(serp_rows: list[dict], random_tail_n: int, seed: int | None = None) -> list[dict]:
    return segment_serp_items(serp_rows, "tail", random_tail_n, random_sample=True, seed=seed)


def select_serp_items(serp_rows: list[dict], top_n: int, tail_n: int, random_tail_n: int = 0, seed: int | None = None) -> list[dict]:
    selected = []
    seen = set()

    def append_unique(rows: list[dict]) -> None:
        for row in rows:
            nm = str(row.get("nm_id") or "")
            key = (row.get("query", ""), row.get("dest", ""), nm)
            if not nm or key in seen:
                continue
            seen.add(key)
            selected.append(row)

    if top_n > 0:
        top_rows = []
        for row in top_serp_items(serp_rows, top_n):
            copied = dict(row)
            copied["selected_segment"] = copied.get("selected_segment") or "top"
            top_rows.append(copied)
        append_unique(top_rows)
    if tail_n > 0:
        append_unique(tail_serp_items(serp_rows, tail_n))
    if random_tail_n > 0:
        append_unique(random_tail_serp_items(serp_rows, random_tail_n, seed=seed))
    return selected


def unique_card_json_items(selected: list[dict]) -> list[dict]:
    def priority(row: dict) -> tuple[int, int]:
        segment = str(row.get("selected_segment") or "")
        segment_rank = {
            "direct_nm_id": 0,
            "top": 1,
            "head": 1,
            "tail": 2,
            "random_tail": 3,
        }.get(segment, 4)
        return segment_rank, as_int(row.get("global_position"), 999999)

    unique = []
    seen = set()
    for row in sorted(selected, key=priority):
        nm = str(row.get("nm_id") or "").strip()
        if not nm or nm in seen:
            continue
        seen.add(nm)
        unique.append(row)
    return unique


def direct_nm_items(nm_ids: list[str], dests: list[dict]) -> list[dict]:
    if not nm_ids:
        return []
    dest_item = dests[0] if dests else dict(DEFAULT_SEED_DEST)
    return [
        {
            "query": "direct_nm_id",
            "dest_label": dest_item.get("label", "direct"),
            "dest": dest_item.get("dest", DEFAULT_SEED_DEST["dest"]),
            "page": "",
            "position_on_page": index,
            "global_position": index,
            "nm_id": nm_id,
            "selected_segment": "direct_nm_id",
        }
        for index, nm_id in enumerate(nm_ids, start=1)
    ]


def collect_cards(args: argparse.Namespace, client: PublicClient, selected: list[dict], output_dir: Path, warehouse_lookup: dict[str, dict], api_errors: list[dict]) -> dict[str, list[dict]]:
    card_products = []
    card_stocks = []
    card_json_urls = []
    seo_cards = []
    seo_options = []
    card_json_fields = []
    feedbacks = []
    feedback_summary = []
    suppliers = []
    site_paths = []
    questions = []
    related = []
    seen_supplier = set()
    seen_seo_nm = set()
    seen_feedback_imt = set()
    skip_p3_enrichment = getattr(args, "skip_card_p3_enrichment", False)

    for index, source_row in enumerate(selected, start=1):
        query = source_row.get("query", "")
        dest_item = {"label": source_row.get("dest_label", ""), "dest": source_row.get("dest", "")}
        nm_id = str(source_row.get("nm_id") or "")
        if not nm_id:
            continue
        print(f"deep card {index}/{len(selected)} nm={nm_id} query='{query}' dest={dest_item['label']}")

        if args.card_json_only:
            nm_int = as_int(nm_id, 0)
            if nm_int and nm_int not in seen_seo_nm:
                seen_seo_nm.add(nm_int)
                expected_url = card_json_url(nm_int)
                url, card = fetch_card_json(nm_int, max_basket=max(1, args.max_basket))
                card_json_urls.append(
                    {
                        "query": query,
                        "dest_label": dest_item["label"],
                        "dest": dest_item["dest"],
                        "nm_id": nm_id,
                        "expected_url_from_nm_id": expected_url,
                        "source_url": url,
                        "url_source": "formula" if url == expected_url else "fallback_basket",
                        "fetch_status": "ok" if isinstance(card, dict) else "not_found",
                    }
                )
                write_json(output_dir / "raw" / "public" / f"seo_card_{nm_id}.json", {"url": url, "data": card})
                seo_row, option_rows = seo_rows(nm_int, card, url)
                seo_cards.append(seo_row)
                seo_options.extend(option_rows)
                card_json_fields.extend(json_field_rows(nm_int, card, url))
                imt_id = as_int((card or {}).get("imt_id") if isinstance(card, dict) else 0, 0)
                product_title = (card or {}).get("imt_name", "") if isinstance(card, dict) else ""
                if not product_title:
                    product_title = source_row.get("name", "")
                if imt_id and imt_id not in seen_feedback_imt:
                    seen_feedback_imt.add(imt_id)
                    feedback_url, feedback_data = fetch_feedbacks(imt_id)
                    write_json(output_dir / "raw" / "public" / f"feedbacks_{imt_id}.json", {"url": feedback_url, "data": feedback_data})
                    feedback_rows, summary_row = parse_feedback_data(
                        imt_id,
                        feedback_url,
                        feedback_data,
                        limit=args.feedback_limit,
                        requested_nm_id=nm_id,
                        product_title=product_title,
                        query=query,
                        dest_label=dest_item["label"],
                    )
                    feedbacks.extend(feedback_rows)
                    feedback_summary.append(summary_row)
            if args.sleep_cards > 0:
                time.sleep(random.uniform(args.sleep_cards * 0.6, args.sleep_cards * 1.4))
            continue

        card_url = build_url(
            CARD_DETAIL_URL,
            {
                "appType": "1",
                "curr": "rub",
                "dest": dest_item["dest"],
                "spp": "30",
                "hide_vflags": "4294967296",
                "hide_dtype": "15",
                "lang": "ru",
                "ab_testing": "false",
                "nm": nm_id,
            },
        )
        status, data, body = client.run(card_url, query=query, raw_name=f"card_detail_{nm_id}_{safe_filename(dest_item['label'])}")
        if status == 200 and isinstance(data, dict):
            rows, stocks = card_product_rows(query, dest_item, nm_id, data, warehouse_lookup)
            card_products.extend(rows)
            card_stocks.extend(stocks)
        else:
            api_errors.append({"endpoint": "public_card_detail", "nm_id": nm_id, "status": status, "error": str(body)[:1000]})

        if args.card_detail_only:
            if args.sleep_cards > 0:
                time.sleep(random.uniform(args.sleep_cards * 0.6, args.sleep_cards * 1.4))
            continue

        subject = source_row.get("subjectId", "")
        kind = source_row.get("kindId", "")
        brand = source_row.get("siteBrandId") or source_row.get("brandId", "")
        if not skip_p3_enrichment and subject and brand:
            status, data, body = client.run(
                build_url(SITE_PATH_URL, {"subject": subject, "kind": kind or "0", "brand": brand, "locale": "ru", "lang": "ru"}),
                query=query,
                raw_name=f"site_path_{nm_id}",
            )
            if status == 200:
                site_paths.extend(parse_site_path(nm_id, data))

        supplier_id = str(source_row.get("supplierId") or "")
        if not skip_p3_enrichment and supplier_id and supplier_id not in seen_supplier:
            seen_supplier.add(supplier_id)
            supplier_url = build_url(SUPPLIER_URL.format(supplier_id=supplier_id), {"curr": "RUB"})
            status, data, body = client.run(supplier_url, query=query, raw_name=f"supplier_{supplier_id}")
            if status == 200 and isinstance(data, dict):
                suppliers.append(parse_supplier(supplier_id, data))
            else:
                api_errors.append({"endpoint": "supplier", "supplierId": supplier_id, "status": status, "error": str(body)[:1000]})

        root = as_int(source_row.get("root"), 0)
        if not skip_p3_enrichment and root:
            try:
                data = http_json(build_url(QUESTIONS_URL, {"imtId": root, "onlyCount": "true"}))
                write_json(output_dir / "raw" / "public" / f"questions_{root}.json", data)
                questions.append({"nm_id": nm_id, "imt_id": root, "questions_count": data.get("count", "") if isinstance(data, dict) else "", "fetch_status": "ok"})
            except Exception as exc:
                api_errors.append({"endpoint": "questions", "imt_id": root, "error": str(exc)[:1000]})

        nm_int = as_int(nm_id, 0)
        if nm_int and nm_int not in seen_seo_nm:
            seen_seo_nm.add(nm_int)
            expected_url = card_json_url(nm_int)
            url, card = fetch_card_json(nm_int, max_basket=max(1, args.max_basket))
            card_json_urls.append(
                {
                    "query": query,
                    "dest_label": dest_item["label"],
                    "dest": dest_item["dest"],
                    "nm_id": nm_id,
                    "expected_url_from_nm_id": expected_url,
                    "source_url": url,
                    "url_source": "formula" if url == expected_url else "fallback_basket",
                    "fetch_status": "ok" if isinstance(card, dict) else "not_found",
                }
            )
            write_json(output_dir / "raw" / "public" / f"seo_card_{nm_id}.json", {"url": url, "data": card})
            seo_row, option_rows = seo_rows(nm_int, card, url)
            seo_cards.append(seo_row)
            seo_options.extend(option_rows)
            card_json_fields.extend(json_field_rows(nm_int, card, url))
            imt_id = as_int((card or {}).get("imt_id") if isinstance(card, dict) else root, 0)
            product_title = (card or {}).get("imt_name", "") if isinstance(card, dict) else ""
            if not product_title:
                product_title = source_row.get("name", "")
            if imt_id and imt_id not in seen_feedback_imt:
                seen_feedback_imt.add(imt_id)
                feedback_url, feedback_data = fetch_feedbacks(imt_id)
                write_json(output_dir / "raw" / "public" / f"feedbacks_{imt_id}.json", {"url": feedback_url, "data": feedback_data})
                feedback_rows, summary_row = parse_feedback_data(
                    imt_id,
                    feedback_url,
                    feedback_data,
                    limit=args.feedback_limit,
                    requested_nm_id=nm_id,
                    product_title=product_title,
                    query=query,
                    dest_label=dest_item["label"],
                )
                feedbacks.extend(feedback_rows)
                feedback_summary.append(summary_row)

        if not skip_p3_enrichment and root:
            status, data, body = client.run(build_url(CARD_VARIANTS_URL, {"nmid": nm_id, "imtid": root, "dest": dest_item["dest"]}), query=query, raw_name=f"card_variants_{nm_id}")
            if status == 200:
                related.append(related_summary("card_variants", nm_id, data))

        match_id = source_row.get("matchId", "")
        if not skip_p3_enrichment and match_id:
            duplicate_params = {
                "appType": "1",
                "curr": "rub",
                "dest": dest_item["dest"],
                "spp": "30",
                "hide_vflags": "4294967296",
                "hide_dtype": "15",
                "ab_testing": "false",
                "lang": "ru",
                "locale": "ru",
                "match_id": match_id,
                "anchor_id": nm_id,
                "anchor_root": root,
                "anchor_supplier_id": supplier_id,
            }
            status, data, body = client.run(build_url(DUPLICATES_URL, duplicate_params), query=query, raw_name=f"duplicates_{nm_id}")
            if status == 200:
                related.append(related_summary("duplicates", nm_id, data))

        if not skip_p3_enrichment:
            try:
                data = http_json(build_url(IDENTICAL_URL, {"nmID": nm_id}))
                write_json(output_dir / "raw" / "public" / f"identical_{nm_id}.json", data)
                related.append(related_summary("identical", nm_id, data))
            except Exception:
                pass

        if args.sleep_cards > 0:
            time.sleep(random.uniform(args.sleep_cards * 0.6, args.sleep_cards * 1.4))

    if not skip_p3_enrichment and not args.card_json_only and not args.card_detail_only:
        # Wibes works better as a batch.
        nm_ids = [str(row.get("nm_id")) for row in selected if row.get("nm_id")]
        for chunk_index in range(0, len(nm_ids), 100):
            chunk = nm_ids[chunk_index : chunk_index + 100]
            if not chunk:
                continue
            status, data, body = client.run(build_url(WIBES_URL, {"ids": ",".join(chunk)}), query="", raw_name=f"wibes_{chunk_index // 100 + 1}")
            if status == 200:
                related.append(related_summary("wibes", ",".join(chunk[:5]), data))

    return {
        "card_products": card_products,
        "card_stocks": card_stocks,
        "card_json_urls": card_json_urls,
        "seo_cards": seo_cards,
        "seo_options": seo_options,
        "card_json_fields": card_json_fields,
        "feedbacks": feedbacks,
        "feedback_summary": feedback_summary,
        "suppliers": suppliers,
        "site_paths": site_paths,
        "questions": questions,
        "related": related,
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="WB full-cycle competitor data collector by search queries.")
    parser.add_argument("queries", nargs="*", help="Search queries. You can also use --queries-file.")
    parser.add_argument("--queries-file", default="", help="TXT/CSV file with one query per line.")
    parser.add_argument("--nm-id", action="append", default=[], help="Parse product card by nm_id/nmid directly. Can be repeated or contain comma/space-separated ids.")
    parser.add_argument("--nm-ids-file", default="", help="TXT/CSV file with nm_id/nmid values for direct product-card parsing.")
    parser.add_argument("--curl-file", default="", help="DevTools curl file with WB cookies/headers.")
    parser.add_argument("--dest-preset", action="append", default=[], help=f"Named dest preset. Available: {', '.join(sorted(DEST_PRESETS))}.")
    parser.add_argument("--dest", action="append", default=[], help="Destination as label=dest or dest. Can be repeated.")
    parser.add_argument("--dest-file", default="", help="CSV with dest,label,latitude,longitude columns.")
    parser.add_argument(
        "--auto-dest-from-top-warehouses",
        action="store_true",
        help="First collect seed SERP, then map top wh warehouses to PVZ dests and collect these dests too.",
    )
    parser.add_argument("--top-warehouse-dests", type=int, default=7, help="How many top wh warehouses to convert to regional dests.")
    parser.add_argument("--pvz-file", default=str(default_pvz_file()), help="PVZ JSON cache path for wh -> dest mapping.")
    parser.add_argument("--pvz-url", default=DEFAULT_PVZ_URL, help="PVZ JSON URL if --pvz-file is missing.")
    parser.add_argument("--stores-file", default=str(default_stores_file()), help="WB public stores-data JSON cache path for wh lookup.")
    parser.add_argument("--stores-url", default=DEFAULT_STORES_URL, help="WB public stores-data JSON URL if --stores-file is missing.")
    parser.add_argument("--skip-stores-data", action="store_true", help="Do not load public stores-data warehouse lookup.")
    parser.add_argument("--pages", type=int, default=1, help="SERP pages per query/dest.")
    parser.add_argument(
        "--collection-profile",
        choices=["public_intraday", "intraday", "daily", "weekly", "weekly_cards", "monthly", "full"],
        default="full",
        help="Operational collection profile. Flags can still narrow or widen the run.",
    )
    parser.add_argument("--tail-pages", type=int, default=0, help="Also fetch this many last SERP pages by total_catalog for loser/tail samples.")
    parser.add_argument("--tail-max-page", type=int, default=10, help="Deepest SERP page to try for tail sampling; WB may return empty pages after its public cap.")
    parser.add_argument("--tail-probe-pages", type=int, default=30, help="How many pages to probe backwards while searching for non-empty tail pages.")
    parser.add_argument("--top-n-cards", type=int, default=20, help="Deep card parsing count per query/dest.")
    parser.add_argument("--tail-n-cards", type=int, default=0, help="Deep card parsing count from fetched tail pages per query/dest.")
    parser.add_argument("--random-tail-n-cards", type=int, default=0, help="Random deep card sample from fetched tail pages per query/dest.")
    parser.add_argument("--max-deep-cards", type=int, default=0, help="Global cap for unique nm_id deep card parsing. 0 means unlimited.")
    parser.add_argument("--random-seed", type=int, default=42, help="Seed for random tail sampling.")
    parser.add_argument("--max-basket", type=int, default=DEFAULT_MAX_BASKET, help="Max basket-NN host to probe for public card.json fallback.")
    parser.add_argument("--feedback-limit", type=int, default=300, help="Max feedback rows per imt_id. Use -1 for all rows returned by WB; 0 writes summary only.")
    parser.add_argument("--output-dir", default="", help="Output directory. Default: outputs/run_<timestamp>.")
    parser.add_argument("--wb-token", default="", help="WB API token. Prefer --wb-token-env.")
    parser.add_argument("--wb-token-env", default="WB_API_TOKEN", help="Environment variable with WB API token.")
    parser.add_argument("--warehouses-csv", default="", help="Existing warehouse lookup CSV/JSON.")
    parser.add_argument("--skip-public", action="store_true", help="Skip public WB parsing.")
    parser.add_argument("--skip-official", action="store_true", help="Skip official WB API calls.")
    parser.add_argument("--skip-cards", action="store_true", help="Skip deep card parsing.")
    parser.add_argument("--skip-card-p3-enrichment", action="store_true", help="Skip slower P3 card enrichment: suppliers, questions, related and site paths.")
    parser.add_argument("--card-json-only", action="store_true", help="For deep card parsing, fetch only public basket card.json and derived CSVs.")
    parser.add_argument("--card-detail-only", action="store_true", help="For deep card parsing, fetch only /u-card detail, products and stocks.")
    parser.add_argument("--skip-serp-enrichment", action="store_true", help="Skip filters, search tags, suggests and banners; keep SERP/catalog only.")
    parser.add_argument("--sleep-pages", type=float, default=6.0)
    parser.add_argument("--sleep-queries", type=float, default=15.0)
    parser.add_argument("--sleep-cards", type=float, default=1.0)
    return parser.parse_args()


def apply_collection_profile(args: argparse.Namespace) -> None:
    if args.collection_profile == "public_intraday":
        args.skip_serp_enrichment = True
        args.skip_cards = True
        args.top_n_cards = 0
        args.tail_n_cards = 0
        args.random_tail_n_cards = 0
        args.feedback_limit = 0
    elif args.collection_profile == "intraday":
        args.skip_serp_enrichment = True
        args.card_detail_only = True
        args.feedback_limit = 0
    elif args.collection_profile == "daily":
        args.feedback_limit = 0
    elif args.collection_profile == "weekly":
        if args.tail_pages <= 0:
            args.tail_pages = 1
        if args.tail_n_cards <= 0:
            args.tail_n_cards = 20
        if args.random_tail_n_cards <= 0:
            args.random_tail_n_cards = 20
    elif args.collection_profile == "weekly_cards":
        args.skip_card_p3_enrichment = True
        if args.tail_pages <= 0:
            args.tail_pages = 1
        if args.tail_n_cards <= 0:
            args.tail_n_cards = 20
        if args.random_tail_n_cards <= 0:
            args.random_tail_n_cards = 20
    elif args.collection_profile == "monthly":
        if args.tail_pages <= 0:
            args.tail_pages = 1

    if args.card_json_only and args.card_detail_only:
        raise SystemExit("--card-json-only and --card-detail-only cannot be used together.")


def load_warehouse_lookup(path: str) -> dict[str, dict]:
    if not path:
        return {}
    source = Path(path)
    if not source.exists():
        raise FileNotFoundError(f"Warehouse lookup not found: {source}")
    if source.suffix.lower() == ".json":
        data = json.loads(source.read_text(encoding="utf-8-sig"))
        rows = rows_from_offices(data)
    else:
        with source.open("r", newline="", encoding="utf-8-sig") as file:
            rows = [normalize_warehouse_row(row) for row in csv.DictReader(file)]
    return {str(row.get("id")): row for row in rows if row.get("id")}


def main() -> None:
    global BRONZE_RUN_ID, BRONZE_SNAPSHOT_TS
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    args = parse_args()
    apply_collection_profile(args)
    BRONZE_RUN_ID = new_run_id()
    BRONZE_SNAPSHOT_TS = datetime.now().isoformat(timespec="seconds")
    queries = load_queries(args)
    direct_nm_ids = load_nm_ids(args)
    if not queries and not direct_nm_ids and not args.skip_public:
        raise SystemExit("No queries or nm_ids provided. Use positional queries, --queries-file, --nm-id, or --nm-ids-file.")

    output_dir = Path(args.output_dir) if args.output_dir else Path("outputs") / f"run_{now_stamp()}"
    output_dir.mkdir(parents=True, exist_ok=True)
    api_errors = []
    token = args.wb_token.strip() or os.getenv(args.wb_token_env, "").strip()

    warehouse_lookup = load_warehouse_lookup(args.warehouses_csv) if args.warehouses_csv else {}
    stores_rows = []
    if not args.skip_stores_data and not args.skip_public:
        try:
            stores_data = load_static_json_cache(Path(args.stores_file), args.stores_url, "stores-data")
            stores_rows = rows_from_stores_data(stores_data)
            merge_warehouse_lookup(warehouse_lookup, stores_rows)
            print(f"stores-data warehouses loaded: {len(stores_rows)}")
        except Exception as exc:
            api_errors.append({"endpoint": "stores_data", "url": args.stores_url, "error": str(exc)[:1200]})
            print(f"stores-data failed ({str(exc)[:140]})")

    official_rows = {}
    if token and not args.skip_official:
        official_rows = run_official_api(token, output_dir, api_errors)
        if official_rows.get("wb_warehouses"):
            merge_warehouse_lookup(warehouse_lookup, official_rows["wb_warehouses"], overwrite=True)
    elif not token and not args.skip_official:
        api_errors.append({"endpoint": "official_api", "error": f"No token found in --wb-token or env {args.wb_token_env}."})

    public_rows = {}
    card_rows = {}
    auto_dests = []
    auto_dest_errors = []
    if not args.skip_public:
        if not args.curl_file:
            raise SystemExit("--curl-file is required for public WB parsing. Use --skip-public to run official API only.")
        curl_url, curl_headers, cookies = parse_curl_template(Path(args.curl_file))
        if queries and "/__internal/u-search/" not in urlsplit(curl_url).path:
            print(
                "WARNING: curl file was not copied from WB search API. "
                "Best source is DevTools Network request /__internal/u-search/.../search; "
                "homepage/product-page curl may still return WB antibot 498."
            )
        dests = load_dests(args, curl_url)
        client = PublicClient(curl_url, curl_headers, cookies, output_dir / "raw" / "public")
        if queries:
            public_rows = collect_public(args, client, queries, dests, output_dir, warehouse_lookup, api_errors)
        else:
            public_rows = {"serp_products": [], "query_totals": [], "serp_filters": [], "search_tags": [], "suggests": [], "banners": []}

        if args.auto_dest_from_top_warehouses:
            print("=" * 80)
            print("Auto-dest discovery from top SERP warehouses")
            pvz_items = []
            if warehouse_lookup:
                try:
                    pvz_data = load_pvz_data(Path(args.pvz_file), args.pvz_url)
                    pvz_items = list(iter_pvz_items(pvz_data))
                    print(f"PVZ items loaded: {len(pvz_items)}")
                except Exception as exc:
                    auto_dest_errors.append({"reason": "pvz_load_failed", "error": str(exc)[:1200]})
                    api_errors.append({"endpoint": "auto_dest_from_top_warehouses", "error": str(exc)[:1200]})
            else:
                print("Warehouse lookup is empty. Cannot map wh ids to regions.")

            auto_dests, auto_dest_errors_more = build_auto_dests_from_top_warehouses(
                public_rows["serp_products"],
                warehouse_lookup,
                pvz_items,
                args.top_warehouse_dests,
            )
            auto_dest_errors.extend(auto_dest_errors_more)
            write_csv(output_dir / "public" / "auto_warehouse_dests.csv", auto_dests)
            write_csv(output_dir / "public" / "auto_warehouse_dest_errors.csv", auto_dest_errors)

            existing_dest_values = {str(item.get("dest") or "") for item in dests}
            additional_dests = [item for item in auto_dests if str(item.get("dest") or "") not in existing_dest_values]
            if additional_dests:
                print(f"Collecting additional auto-dests: {len(additional_dests)}")
                extra_rows = collect_public(args, client, queries, additional_dests, output_dir, warehouse_lookup, api_errors)
                merge_public_rows(public_rows, extra_rows)
            else:
                print("No additional auto-dests to collect.")

        write_csv(output_dir / "public" / "serp_products.csv", public_rows["serp_products"])
        write_csv(output_dir / "public" / "query_totals.csv", public_rows["query_totals"])
        if args.collection_profile != "public_intraday":
            write_csv(output_dir / "public" / "serp_filters.csv", public_rows["serp_filters"])
            write_csv(output_dir / "public" / "search_tags.csv", public_rows["search_tags"])
            write_csv(output_dir / "public" / "suggests.csv", public_rows["suggests"])
            write_csv(output_dir / "public" / "banners.csv", public_rows["banners"])
        write_csv(output_dir / "public" / "serp_summary.csv", build_serp_summary(public_rows["serp_products"]))
        write_csv(output_dir / "public" / "warehouse_distribution.csv", build_warehouse_distribution(public_rows["serp_products"]))

        if not args.skip_cards and (args.top_n_cards > 0 or args.tail_n_cards > 0 or args.random_tail_n_cards > 0 or direct_nm_ids):
            selected = select_serp_items(public_rows["serp_products"], args.top_n_cards, args.tail_n_cards, args.random_tail_n_cards, seed=args.random_seed)
            selected.extend(direct_nm_items(direct_nm_ids, dests))
            selected_for_card_json = unique_card_json_items(selected)
            deep_candidates_count = len(selected_for_card_json)
            if args.max_deep_cards and args.max_deep_cards > 0:
                selected_for_card_json = selected_for_card_json[: args.max_deep_cards]
            write_csv(output_dir / "cards" / "selected_top_cards.csv", selected)
            write_csv(output_dir / "cards" / "selected_card_json_nms.csv", selected_for_card_json)
            if args.max_deep_cards and args.max_deep_cards > 0:
                print(
                    f"Deep card queue: {len(selected_for_card_json)} unique nm_id "
                    f"from {len(selected)} selected SERP rows; capped from {deep_candidates_count}"
                )
            else:
                print(f"Deep card queue: {len(selected_for_card_json)} unique nm_id from {len(selected)} selected SERP rows")
            card_rows = collect_cards(args, client, selected_for_card_json, output_dir, warehouse_lookup, api_errors)
            write_csv(output_dir / "cards" / "card_products.csv", card_rows["card_products"])
            write_csv(output_dir / "cards" / "card_stocks.csv", card_rows["card_stocks"])
            write_csv(output_dir / "cards" / "card_warehouse_distribution.csv", build_card_warehouse_distribution(card_rows["card_stocks"]))
            write_csv(output_dir / "cards" / "card_json_urls.csv", card_rows["card_json_urls"])
            write_csv(output_dir / "cards" / "seo_cards.csv", card_rows["seo_cards"])
            write_csv(output_dir / "cards" / "seo_options.csv", card_rows["seo_options"])
            write_csv(output_dir / "cards" / "card_json_fields.csv", card_rows["card_json_fields"])
            write_csv(output_dir / "cards" / "feedbacks.csv", card_rows["feedbacks"])
            write_csv(output_dir / "cards" / "feedback_texts.csv", feedback_text_rows(card_rows["feedbacks"]))
            write_csv(output_dir / "cards" / "feedback_summary.csv", card_rows["feedback_summary"])
            write_csv(output_dir / "cards" / "suppliers.csv", card_rows["suppliers"])
            write_csv(output_dir / "cards" / "site_paths.csv", card_rows["site_paths"])
            write_csv(output_dir / "cards" / "questions.csv", card_rows["questions"])
            write_csv(output_dir / "cards" / "related.csv", card_rows["related"])

    official_endpoint_names = {"official_api", "wb_warehouses", "promotion_count", "tariffs_box", "content_cards", "prices_goods"}
    official_errors = [row for row in api_errors if row.get("endpoint") in official_endpoint_names]
    write_csv(output_dir / "collection_errors.csv", api_errors)
    write_csv(output_dir / "official" / "official_api_errors.csv", official_errors)
    manifest = {
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "run_id": BRONZE_RUN_ID,
        "snapshot_ts": BRONZE_SNAPSHOT_TS,
        "collection_profile": args.collection_profile,
        "queries": queries,
        "direct_nm_ids": direct_nm_ids,
        "pages": args.pages,
        "tail_pages": args.tail_pages,
        "tail_max_page": args.tail_max_page,
        "tail_probe_pages": args.tail_probe_pages,
        "top_n_cards": args.top_n_cards,
        "tail_n_cards": args.tail_n_cards,
        "random_tail_n_cards": args.random_tail_n_cards,
        "random_seed": args.random_seed,
        "skip_serp_enrichment": args.skip_serp_enrichment,
        "skip_cards": args.skip_cards,
        "skip_card_p3_enrichment": args.skip_card_p3_enrichment,
        "card_json_only": args.card_json_only,
        "card_detail_only": args.card_detail_only,
        "dest_presets": args.dest_preset,
        "public_rows": {key: len(value) for key, value in public_rows.items()},
        "card_rows": {key: len(value) for key, value in card_rows.items()},
        "official_rows": {key: len(value) for key, value in official_rows.items()},
        "stores_data_rows": len(stores_rows),
        "auto_dests_count": len(auto_dests),
        "auto_dest_errors_count": len(auto_dest_errors),
        "errors_count": len(api_errors),
    }
    write_json(output_dir / "run_manifest.json", manifest)

    print("=" * 80)
    print(f"Done: {output_dir.resolve()}")
    print(f"SERP rows: {len(public_rows.get('serp_products', []))}")
    print(f"Card rows: {len(card_rows.get('card_products', []))}")
    print(f"Errors: {len(api_errors)}")


if __name__ == "__main__":
    main()
