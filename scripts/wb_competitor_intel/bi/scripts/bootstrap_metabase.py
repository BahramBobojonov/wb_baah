from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any


BI_ROOT = Path(__file__).resolve().parents[1]
ENV_PATH = BI_ROOT / ".env"
BASE_URL = os.getenv("METABASE_URL", "http://127.0.0.1:3000").rstrip("/")
COLLECTION_NAME = "WB Operational Control"
LEGACY_MOJIBAKE_RE = re.compile(
    r"(?:\u0420[\u0400-\u040f\u0450-\u045f\u00a0-\u00bf\u2010-\u203f]"
    r"|\u0421[\u0080-\u00bf\u2010-\u203f]"
    r"|\u0432\u0402|\u0412\u00b7)"
)


def load_env(path: Path) -> dict[str, str]:
    result: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        result[key.strip()] = value.strip()
    return result


ENV = load_env(ENV_PATH)
SESSION_ID: str | None = None


def repair_legacy_mojibake(value: str) -> str:
    """Recover labels saved when UTF-8 text was decoded as Windows-1251.

    The function is intentionally used only as a compatibility bridge for
    existing Metabase objects. New payloads are always emitted as UTF-8 by
    ``api`` via ``json.dumps(..., ensure_ascii=False).encode('utf-8')``.
    """
    if not value or (
        not LEGACY_MOJIBAKE_RE.search(value) and "\x98" not in value
    ):
        return value
    placeholder = "__WB_CYRILLIC_I__"
    candidate = value.replace("Р\x98", placeholder)
    try:
        return candidate.encode("cp1251").decode("utf-8").replace(placeholder, "И")
    except UnicodeError:
        return value


def assert_source_utf8_integrity() -> None:
    """Fail before writing Metabase objects if source labels are mojibake."""
    source = Path(__file__).read_text(encoding="utf-8-sig")
    if LEGACY_MOJIBAKE_RE.search(source):
        raise RuntimeError(
            "bootstrap_metabase.py contains mojibake. Restore UTF-8 text "
            "before updating Metabase objects."
        )


def api(
    method: str,
    path: str,
    payload: Any | None = None,
    *,
    session: bool = True,
    timeout: int = 60,
) -> Any:
    url = BASE_URL + path
    data = None
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    if session and SESSION_ID:
        headers["X-Metabase-Session"] = SESSION_ID
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read()
            if not body:
                return None
            return json.loads(body.decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"{method} {path} -> HTTP {exc.code}: {body}") from exc


def wait_for_health() -> None:
    deadline = time.time() + 600
    while time.time() < deadline:
        try:
            health = api("GET", "/api/health", session=False, timeout=5)
            if health.get("status") == "ok":
                return
        except Exception:
            pass
        time.sleep(5)
    raise TimeoutError("Metabase did not become healthy")


def setup_or_login() -> None:
    global SESSION_ID
    properties = api("GET", "/api/session/properties", session=False)
    token = properties.get("setup-token")
    if token:
        payload = {
            "token": token,
            "user": {
                "email": ENV["MB_ADMIN_EMAIL"],
                "first_name": "WB",
                "last_name": "Owner",
                "password": ENV["MB_ADMIN_PASSWORD"],
                "site_name": ENV.get("MB_SITE_NAME", "WB Operational Control"),
            },
            "prefs": {
                "site_name": ENV.get("MB_SITE_NAME", "WB Operational Control"),
                "site_locale": "ru",
                "allow_tracking": False,
            },
        }
        setup_result = api("POST", "/api/setup", payload, session=False)
        SESSION_ID = setup_result.get("id") or setup_result.get("session_id")
    if not SESSION_ID:
        login = api(
            "POST",
            "/api/session",
            {
                "username": ENV["MB_ADMIN_EMAIL"],
                "password": ENV["MB_ADMIN_PASSWORD"],
            },
            session=False,
        )
        SESSION_ID = login["id"]


def ensure_database() -> int:
    databases = api("GET", "/api/database")
    rows = databases.get("data", databases if isinstance(databases, list) else [])
    for database in rows:
        if database.get("name") == "WB Analytics":
            return int(database["id"])
    payload = {
        "engine": "postgres",
        "name": "WB Analytics",
        "details": {
            "host": "postgres",
            "port": 5432,
            "dbname": "wb_analytics",
            "user": ENV["POSTGRES_USER"],
            "password": ENV["POSTGRES_PASSWORD"],
            "ssl": False,
            "tunnel-enabled": False,
            "schema-filters-type": "inclusion",
            "schema-filters-patterns": "analytics",
        },
        "is_full_sync": True,
        "is_on_demand": False,
        "auto_run_queries": True,
    }
    created = api("POST", "/api/database", payload, timeout=120)
    database_id = int(created["id"])
    try:
        api("POST", f"/api/database/{database_id}/sync_schema", {}, timeout=120)
    except RuntimeError:
        pass
    return database_id


def sync_database(database_id: int) -> None:
    try:
        api(
            "POST",
            f"/api/database/{database_id}/sync_schema",
            {},
            timeout=120,
        )
    except RuntimeError:
        pass
    deadline = time.time() + 180
    while time.time() < deadline:
        metadata = api(
            "GET",
            f"/api/database/{database_id}/metadata",
            timeout=120,
        )
        tables = {
            (table.get("schema"), table.get("name")): table
            for table in metadata.get("tables", [])
        }
        control = tables.get(("analytics", "all_sku_control_daily"))
        spp = tables.get(("analytics", "all_spp_daily"))
        extended = tables.get(("analytics", "all_sku_extended"))
        serp_movers = tables.get(("analytics", "all_serp_query_movers"))
        price_daily = tables.get(("analytics", "all_price_daily"))
        finance_reports = tables.get(("analytics", "finance_report_factoids"))
        finance_orders = tables.get(("analytics", "finance_orders_period"))
        if (
            control and spp and extended and serp_movers and price_daily
            and finance_reports and finance_orders
        ):
            control_fields = {
                field.get("name") for field in control.get("fields", [])
            }
            spp_fields = {
                field.get("name") for field in spp.get("fields", [])
            }
            extended_fields = {
                field.get("name") for field in extended.get("fields", [])
            }
            serp_mover_fields = {
                field.get("name") for field in serp_movers.get("fields", [])
            }
            price_fields = {
                field.get("name") for field in price_daily.get("fields", [])
            }
            finance_report_fields = {
                field.get("name") for field in finance_reports.get("fields", [])
            }
            finance_order_fields = {
                field.get("name") for field in finance_orders.get("fields", [])
            }
            if {
                "date",
                "cabinet",
                "material",
                "complect",
                "size",
                "nm_id",
                "vendor_code",
                "signal",
            }.issubset(control_fields) and {
                "date",
                "cabinet",
                "material",
                "complect",
                "size",
                "nm_id",
                "vendor_code",
                "signal",
            }.issubset(spp_fields) and {
                "cabinet",
                "nm_id",
                "vendor_code",
                "content_score",
                "cost_quality",
                "estimated_missed_orders",
            }.issubset(extended_fields) and {
                "date",
                "cabinet",
                "material",
                "complect",
                "size",
                "nm_id",
                "vendor_code",
                "signal",
                "query",
                "position_improvement",
            }.issubset(serp_mover_fields) and {
                "date",
                "cabinet",
                "material",
                "complect",
                "size",
                "nm_id",
                "vendor_code",
                "signal",
                "effective_public_price",
                "market_median_price",
                "price_gap_to_market",
            }.issubset(price_fields) and {
                "date", "cabinet", "report_type", "realization_before_spp",
            }.issubset(finance_report_fields) and {
                "date", "cabinet", "orders_qty",
            }.issubset(finance_order_fields):
                return
        time.sleep(5)
    raise TimeoutError("Metabase did not sync all-cabinet analytics metadata")


def ensure_collection() -> int:
    collections = api("GET", "/api/collection")
    for collection in collections:
        if collection.get("name") == COLLECTION_NAME and not collection.get("archived"):
            return int(collection["id"])
    created = api(
        "POST",
        "/api/collection",
        {
            "name": COLLECTION_NAME,
            "description": "Оперативный контроль трех кабинетов WB: воронка, товары, сегменты, цена, SERP и реклама.",
            "color": "#7A1FA2",
            "parent_id": None,
        },
    )
    return int(created["id"])


ROLLING_OWNER = """
date >= (SELECT max(date) - INTERVAL '14 days' FROM analytics.owner_daily)
""".strip()
ROLLING_SKU = """
date >= (SELECT max(date) - INTERVAL '14 days' FROM analytics.sku_daily)
""".strip()
ROLLING_SEGMENT = """
date >= (SELECT max(date) - INTERVAL '14 days' FROM analytics.segment_daily)
""".strip()

SKU_FILTER_WHERE = f"""
{ROLLING_SKU}
AND {{{{date_filter}}}}
AND {{{{material_filter}}}}
AND {{{{complect_filter}}}}
AND {{{{size_filter}}}}
AND {{{{sku_filter}}}}
AND {{{{vendor_filter}}}}
""".strip()
KPI_SKU_FILTER_WHERE = """
{{date_filter}}
AND {{material_filter}}
AND {{complect_filter}}
AND {{size_filter}}
AND {{sku_filter}}
AND {{vendor_filter}}
""".strip()
SEGMENT_FILTER_WHERE = f"""
{ROLLING_SEGMENT}
AND {{{{date_filter}}}}
AND {{{{material_filter}}}}
AND {{{{complect_filter}}}}
AND {{{{size_filter}}}}
""".strip()
OWNER_FILTER_WHERE = f"""
{ROLLING_OWNER}
AND {{{{date_filter}}}}
""".strip()
DECISION_FILTER_WHERE = """
{{material_filter}}
AND {{complect_filter}}
AND {{size_filter}}
AND {{sku_filter}}
AND {{vendor_filter}}
AND {{signal_filter}}
""".strip()
ACTION_FILTER_WHERE = DECISION_FILTER_WHERE
ROLLING_ALL = """
date >= (
    SELECT max(date) - INTERVAL '14 days'
    FROM analytics.all_sku_control_daily
)
""".strip()
PORTFOLIO_FILTER_WHERE = f"""
{ROLLING_ALL}
AND {{{{date_filter}}}}
AND {{{{cabinet_filter}}}}
AND {{{{material_filter}}}}
AND {{{{complect_filter}}}}
AND {{{{size_filter}}}}
AND {{{{sku_filter}}}}
AND {{{{vendor_filter}}}}
AND {{{{signal_filter}}}}
""".strip()
KPI_PORTFOLIO_FILTER_WHERE = """
{{date_filter}}
AND {{cabinet_filter}}
AND {{material_filter}}
AND {{complect_filter}}
AND {{size_filter}}
AND {{sku_filter}}
AND {{vendor_filter}}
AND {{signal_filter}}
""".strip()
CROSS_CABINET_FILTER_WHERE = """
{{date_filter}}
AND {{material_filter}}
AND {{complect_filter}}
AND {{size_filter}}
AND {{sku_filter}}
AND {{vendor_filter}}
AND {{signal_filter}}
""".strip()
THIRD_ALL_FILTER_WHERE = f"""
cabinet = 'Кабинет 3'
AND {CROSS_CABINET_FILTER_WHERE}
""".strip()
SPP_FILTER_WHERE = """
{{date_filter}}
AND {{material_filter}}
AND {{complect_filter}}
AND {{size_filter}}
AND {{sku_filter}}
AND {{vendor_filter}}
AND {{signal_filter}}
""".strip()
PORTFOLIO_SPP_FILTER_WHERE = """
{{date_filter}}
AND {{cabinet_filter}}
AND {{material_filter}}
AND {{complect_filter}}
AND {{size_filter}}
AND {{sku_filter}}
AND {{vendor_filter}}
AND {{signal_filter}}
""".strip()
PRICE_FILTER_WHERE = """
cabinet = 'Кабинет 3'
AND {{date_filter}}
AND {{material_filter}}
AND {{complect_filter}}
AND {{size_filter}}
AND {{sku_filter}}
AND {{vendor_filter}}
AND {{signal_filter}}
""".strip()
PORTFOLIO_PRICE_FILTER_WHERE = """
{{date_filter}}
AND {{cabinet_filter}}
AND {{material_filter}}
AND {{complect_filter}}
AND {{size_filter}}
AND {{sku_filter}}
AND {{vendor_filter}}
AND {{signal_filter}}
""".strip()
THIRD_SERP_FILTER_WHERE = """
cabinet = 'Кабинет 3'
AND {{date_filter}}
AND {{material_filter}}
AND {{complect_filter}}
AND {{size_filter}}
AND {{sku_filter}}
AND {{vendor_filter}}
AND {{signal_filter}}
""".strip()
PORTFOLIO_SERP_FILTER_WHERE = """
{{date_filter}}
AND {{cabinet_filter}}
AND {{material_filter}}
AND {{complect_filter}}
AND {{size_filter}}
AND {{sku_filter}}
AND {{vendor_filter}}
AND {{signal_filter}}
""".strip()

FILTER_SOURCES = {
    "owner_daily": ["period"],
    "sku_daily": [
        "period",
        "material",
        "complect",
        "size",
        "sku",
        "vendor",
    ],
    "segment_daily": ["period", "material", "complect", "size"],
    "decision_board": [
        "material",
        "complect",
        "size",
        "sku",
        "vendor",
        "signal",
    ],
    "action_queue": [
        "material",
        "complect",
        "size",
        "sku",
        "vendor",
        "signal",
    ],
    "all_spp_daily": [
        "period",
        "material",
        "complect",
        "size",
        "sku",
        "vendor",
        "signal",
    ],
    "all_price_daily": [
        "period",
        "material",
        "complect",
        "size",
        "sku",
        "vendor",
        "signal",
    ],
    "all_sku_control_daily": [
        "period",
        "material",
        "complect",
        "size",
        "sku",
        "vendor",
        "signal",
    ],
    "all_serp_query_movers": [
        "period",
        "material",
        "complect",
        "size",
        "sku",
        "vendor",
        "signal",
    ],
}
FILTER_FIELDS = {
    "period": "date",
    "cabinet": "cabinet",
    "material": "material",
    "complect": "complect",
    "size": "size",
    "sku": "nm_id",
    "vendor": "vendor_code",
    "signal": "signal",
    "report_type": "report_type",
}
FILTER_TAGS = {
    "period": "date_filter",
    "cabinet": "cabinet_filter",
    "material": "material_filter",
    "complect": "complect_filter",
    "size": "size_filter",
    "sku": "sku_filter",
    "vendor": "vendor_filter",
    "signal": "signal_filter",
    "report_type": "report_type_filter",
}
GRANULARITY_PARAMETER = {
    "id": "granularity",
    "name": "Гранулярность",
    "slug": "granularity",
    "type": "string/=",
    "sectionId": "string",
    "required": True,
    "default": ["День"],
    "values_query_type": "list",
    "values_source_type": "static-list",
    "values_source_config": {
        "values": [
            ["День", "День"],
            ["Неделя", "Неделя"],
            ["Месяц", "Месяц"],
        ]
    },
    "isMultiSelect": False,
}
DASHBOARD_PARAMETERS = [
    GRANULARITY_PARAMETER,
    {
        "id": "period",
        "name": "Период",
        "slug": "period",
        "type": "date/all-options",
        "sectionId": "date",
    },
    {
        "id": "material",
        "name": "Материал",
        "slug": "material",
        "type": "string/=",
        "sectionId": "string",
        "values_query_type": "list",
        "isMultiSelect": True,
    },
    {
        "id": "complect",
        "name": "Комплектность",
        "slug": "complect",
        "type": "string/=",
        "sectionId": "string",
        "values_query_type": "list",
        "isMultiSelect": True,
    },
    {
        "id": "size",
        "name": "Размер",
        "slug": "size",
        "type": "string/=",
        "sectionId": "string",
        "values_query_type": "list",
        "isMultiSelect": True,
    },
    {
        "id": "sku",
        "name": "SKU / nm_id",
        "slug": "sku",
        "type": "string/=",
        "sectionId": "string",
        "values_query_type": "search",
        "isMultiSelect": True,
    },
    {
        "id": "vendor",
        "name": "Vendor code",
        "slug": "vendor",
        "type": "string/=",
        "sectionId": "string",
        "values_query_type": "search",
        "isMultiSelect": True,
    },
    {
        "id": "signal",
        "name": "Сигнал",
        "slug": "signal",
        "type": "string/=",
        "sectionId": "string",
        "values_query_type": "list",
        "isMultiSelect": True,
    },
]

PORTFOLIO_FILTER_SOURCES = {
    "all_sku_control_daily": [
        "period",
        "cabinet",
        "material",
        "complect",
        "size",
        "sku",
        "vendor",
        "signal",
    ],
    "all_spp_daily": [
        "period",
        "cabinet",
        "material",
        "complect",
        "size",
        "sku",
        "vendor",
        "signal",
    ],
    "all_price_daily": [
        "period",
        "cabinet",
        "material",
        "complect",
        "size",
        "sku",
        "vendor",
        "signal",
    ],
    "all_serp_query_movers": [
        "period",
        "cabinet",
        "material",
        "complect",
        "size",
        "sku",
        "vendor",
        "signal",
    ],
}

PORTFOLIO_DASHBOARD_PARAMETERS = [
    GRANULARITY_PARAMETER,
    {
        "id": "period",
        "name": "Период",
        "slug": "period",
        "type": "date/all-options",
        "sectionId": "date",
    },
    {
        "id": "cabinet",
        "name": "Кабинет",
        "slug": "cabinet",
        "type": "string/=",
        "sectionId": "string",
        "values_query_type": "list",
        "isMultiSelect": True,
    },
    {
        "id": "material",
        "name": "Материал",
        "slug": "material",
        "type": "string/=",
        "sectionId": "string",
        "values_query_type": "list",
        "isMultiSelect": True,
    },
    {
        "id": "complect",
        "name": "Комплектность",
        "slug": "complect",
        "type": "string/=",
        "sectionId": "string",
        "values_query_type": "list",
        "isMultiSelect": True,
    },
    {
        "id": "size",
        "name": "Размер",
        "slug": "size",
        "type": "string/=",
        "sectionId": "string",
        "values_query_type": "list",
        "isMultiSelect": True,
    },
    {
        "id": "sku",
        "name": "SKU / nm_id",
        "slug": "sku",
        "type": "string/=",
        "sectionId": "string",
        "values_query_type": "search",
        "isMultiSelect": True,
    },
    {
        "id": "vendor",
        "name": "Vendor code",
        "slug": "vendor",
        "type": "string/=",
        "sectionId": "string",
        "values_query_type": "search",
        "isMultiSelect": True,
    },
    {
        "id": "signal",
        "name": "Сигнал",
        "slug": "signal",
        "type": "string/=",
        "sectionId": "string",
        "values_query_type": "list",
        "isMultiSelect": True,
    },
]

FILTER_SCOPES = {
    "third": {
        "sources": FILTER_SOURCES,
        "parameters": DASHBOARD_PARAMETERS,
    },
    "portfolio": {
        "sources": PORTFOLIO_FILTER_SOURCES,
        "parameters": PORTFOLIO_DASHBOARD_PARAMETERS,
    },
    "finance": {
        "sources": {
            "finance_report_factoids": ["period", "cabinet", "report_type"],
            "finance_orders_period": ["period", "cabinet"],
        },
        "parameters": [
            {
                "id": "period", "name": "Период", "slug": "period",
                "type": "date/all-options", "sectionId": "date",
            },
            {
                "id": "cabinet", "name": "Кабинет", "slug": "cabinet",
                "type": "string/=", "sectionId": "string",
                "values_query_type": "list", "isMultiSelect": True,
            },
            {
                "id": "report_type", "name": "Тип отчёта", "slug": "report_type",
                "type": "string/=", "sectionId": "string",
                "values_query_type": "list", "isMultiSelect": True,
            },
        ],
    },
}

FINANCE_DASHBOARD_PARAMETERS = FILTER_SCOPES["finance"]["parameters"]
FINANCE_REPORT_FILTER_WHERE = (
    "{{date_filter}} AND {{cabinet_filter}} AND {{report_type_filter}}"
)
FINANCE_ORDERS_FILTER_WHERE = "{{date_filter}} AND {{cabinet_filter}}"


def definition_filter_config(
    definition: dict[str, Any],
) -> tuple[dict[str, list[str]], list[dict[str, Any]]]:
    scope = definition.get("filter_scope", "third")
    config = FILTER_SCOPES[scope]
    return config["sources"], config["parameters"]


def percent_settings(*columns: str, decimals: int = 2) -> dict[str, Any]:
    return {
        "column_settings": {
            json.dumps(["name", column], ensure_ascii=False, separators=(",", ":")): {
                "number_style": "percent",
                "decimals": decimals,
            }
            for column in columns
        }
    }


def number_settings(*columns: str, decimals: int = 1) -> dict[str, Any]:
    return {
        "column_settings": {
            json.dumps(["name", column], ensure_ascii=False, separators=(",", ":")): {
                "decimals": decimals,
            }
            for column in columns
        }
    }


def currency_settings(*columns: str) -> dict[str, Any]:
    return {
        "scalar.compact_primary_number": False,
        "compact_number": False,
        "column_settings": {
            json.dumps(["name", column], ensure_ascii=False, separators=(",", ":")): {
                "number_style": "currency",
                "currency": "RUB",
                "currency_style": "symbol",
                "currency_in_header": False,
                "compact_number": False,
                "decimals": 0,
            }
            for column in columns
        }
    }


def percentage_points_settings(*columns: str) -> dict[str, Any]:
    """Format SQL values already converted from ratios to percentage points."""
    return {
        "column_settings": {
            json.dumps(["name", column], ensure_ascii=False, separators=(",", ":")): {
                "decimals": 2,
                "suffix": "%",
            }
            for column in columns
        }
    }


def finance_card_definitions() -> list[dict[str, Any]]:
    definitions: list[dict[str, Any]] = []
    row = 0
    slot = 0

    def add(
        title: str,
        expression: str,
        *,
        kind: str = "money",
        source: str = "finance_report_factoids",
        where: str = FINANCE_REPORT_FILTER_WHERE,
        description: str | None = None,
    ) -> None:
        nonlocal row, slot
        col = (slot % 4) * 6
        row = (slot // 4) * 5
        common = {
            "dashboard": "Finance Factoids",
            "filter_scope": "finance",
            "filter_source": source,
            "display": "scalar",
            "uses_granularity": False,
            "description": description or (
                "Источник: Сводная по отчётам. Финансовый итог не строится "
                "из товарной аллокации."
            ),
        }
        result_alias = (
            "Сумма" if kind == "money"
            else "Процент" if kind == "percent"
            else "Значение"
        )
        sql_expression = expression
        settings = (
            currency_settings(result_alias) if kind == "money"
            else percent_settings(result_alias, decimals=2) if kind == "percent"
            else number_settings(result_alias, decimals=0)
        )
        definitions.append({
            **common,
            "name": f"Finance factoid | {title}",
            "display_name": title,
            "sql": f'SELECT {sql_expression} AS "{result_alias}" FROM analytics.{source} WHERE {where}',
            "settings": settings,
            "layout": (col, row, 6, 3 if kind == "money" else 5),
        })
        if kind == "money" and source == "finance_report_factoids":
            share_title = f"% от реализации · {title}"
            share_alias = "Доля"
            definitions.append({
                **common,
                "name": f"Finance factoid share | {title}",
                "display_name": share_title,
                "sql": (
                    f'SELECT {expression} / nullif(sum(realization_before_spp), 0) '
                    f'AS "{share_alias}" FROM analytics.finance_report_factoids '
                    f'WHERE {FINANCE_REPORT_FILTER_WHERE}'
                ),
                "settings": percent_settings(share_alias, decimals=2),
                "layout": (col, row + 3, 6, 2),
            })
        slot += 1

    add("Чистая прибыль", "sum(net_profit)")
    add(
        "Маржинальность",
        "sum(net_profit) / nullif(sum(realization_before_spp), 0)",
        kind="percent",
    )
    add("Продажи", "sum(sales_amount)")
    add("Реализация", "sum(realization_before_spp)")
    add("К перечислению", "sum(to_transfer)")
    add("Продажи, шт", "sum(sales_qty)", kind="count")
    add(
        "Заказы", "sum(orders_qty)", kind="count", source="finance_orders_period",
        where=FINANCE_ORDERS_FILTER_WHERE,
        description=(
            "Источник: Orders API / BI SKU Period. Фильтр «Тип отчёта» намеренно "
            "не применяется: точной связи заказа с report_type нет."
        ),
    )
    add(
        "Заказы, сумма", "sum(orders_amount)", source="finance_orders_period",
        where=FINANCE_ORDERS_FILTER_WHERE,
        description=(
            "Источник: Orders API / BI SKU Period. Фильтр «Тип отчёта» намеренно "
            "не применяется: точной связи заказа с report_type нет."
        ),
    )

    for title, field in [
        ("Итоговое вознаграждение WB", "wb_reward_total"),
        ("Фактическая комиссия", "actual_commission"),
        ("Номинальная комиссия", "nominal_commission"),
        ("Эквайринг", "acquiring"),
        ("Логистика", "logistics"),
        ("Реклама", "advertising"),
    ]:
        add(title, f"sum({field})")
    add(
        "ДРР", "sum(advertising) / nullif(sum(realization_before_spp), 0)",
        kind="percent",
        description="ДРР TrueStats: реклама / реализация до СПП. Доли не усредняются.",
    )
    for title, field in [
        ("Хранение", "storage"),
        ("Платная приёмка", "paid_acceptance"),
        ("Прочие удержания", "other_deductions"),
        ("Штрафы", "penalties"),
        ("Себестоимость продаж", "cost_of_goods_sold"),
        ("Налоги", "taxes"),
        ("Налоговая база", "tax_base"),
        ("Внешние расходы", "external_expenses"),
    ]:
        add(title, f"sum({field})")
    for title, field in [
        ("Скидка маркетплейса", "marketplace_discount"),
        ("Компенсация с баллами", "loyalty_compensation_points"),
        ("Компенсация без баллов", "compensation_without_points"),
        ("Изменение комиссии программы лояльности", "loyalty_commission_change"),
    ]:
        add(title, f"sum({field})")
    return definitions


def scalar_sql(
    expression: str,
    alias: str,
    source: str = "analytics.sku_daily",
    where: str = SKU_FILTER_WHERE,
) -> str:
    return f'SELECT {expression} AS "{alias}" FROM {source} WHERE {where}'


def smartscalar_settings(
    alias: str,
    *,
    percent: bool = False,
    decimals: int = 1,
) -> dict[str, Any]:
    settings: dict[str, Any] = {
        "scalar.comparisons": [
            {
                "id": f"{alias}-previous-period",
                "type": "previousPeriod",
                "label": "К прошлому периоду",
            },
        ],
        "scalar.switch_positive_negative": False,
    }
    if percent:
        settings.update(percent_settings(alias, decimals=decimals))
    return settings


def period_bucket_sql(date_expression: str = "date") -> str:
    return f"""
date_trunc(
  CASE {{{{granularity}}}}
    WHEN 'Неделя' THEN 'week'
    WHEN 'Месяц' THEN 'month'
    ELSE 'day'
  END,
  {date_expression}
)::date
""".strip()


def definition_uses_granularity(definition: dict[str, Any]) -> bool:
    return bool(
        definition.get(
            "uses_granularity",
            definition["display"] in {"line", "smartscalar"},
        )
    )


def comparable_period_ctes(source: str, where: str) -> str:
    bucket = period_bucket_sql()
    cutoff_bucket = period_bucket_sql("c.max_date")
    return f"""
WITH periodized AS (
  SELECT *, {bucket} AS period_start
  FROM {source}
  WHERE {where}
),
cutoff AS (
  SELECT max(date) AS max_date
  FROM periodized
),
comparable AS (
  SELECT p.*
  FROM periodized p
  CROSS JOIN cutoff c
  WHERE p.date - p.period_start
        <= c.max_date - {cutoff_bucket}
)
""".strip()


def traffic_productivity_detail_sql(where: str) -> str:
    """Period-to-SKU detail behind the traffic/ad productivity summary."""
    return f"""
{comparable_period_ctes("analytics.all_sku_control_daily", where)}
SELECT
    period_start AS "Период",
    cabinet AS "Кабинет",
    max(vendor_code) AS "Vendor code",
    max(brand) AS "Brand",
    nm_id AS "nm_id",
    max(title) AS "Товар",
    sum(opens) AS "Opens",
    sum(orders) AS "Orders",
    sum(order_sum) / nullif(sum(opens), 0) * 100 AS "Revenue / 100 opens",
    sum(order_sum) / nullif(sum(orders), 0) AS "AOV",
    sum(wishlist) / nullif(sum(opens), 0) * 100 AS "Wishlist / 100 opens",
    sum(ad_clicks) / nullif(sum(ad_views), 0) AS "CTR",
    sum(ad_spend) / nullif(sum(ad_clicks), 0) AS "CPC",
    sum(ad_spend) / nullif(sum(ad_orders), 0) AS "CPO",
    sum(ad_orders) / nullif(sum(orders), 0) AS "Ad order share",
    sum(ad_spend) / nullif(sum(ad_revenue), 0) AS "DRR"
FROM comparable
GROUP BY period_start, cabinet, nm_id
ORDER BY period_start DESC, cabinet, sum(orders) DESC, sum(opens) DESC
LIMIT 1000
""".strip()


def daily_kpi_sql(
    expression: str,
    alias: str,
    *,
    source: str = "analytics.sku_daily",
    where: str = KPI_SKU_FILTER_WHERE,
) -> str:
    ctes = comparable_period_ctes(source, where)
    return f"""
{ctes}
SELECT period_start AS "Date", {expression} AS "{alias}"
FROM comparable
GROUP BY period_start
ORDER BY period_start
""".strip()


def latest_snapshot_kpi_sql(
    expression: str,
    alias: str,
    *,
    source: str = "analytics.sku_daily",
    where: str = KPI_SKU_FILTER_WHERE,
) -> str:
    ctes = comparable_period_ctes(source, where)
    return f"""
{ctes},
latest AS (
  SELECT period_start, max(date) AS latest_date
  FROM comparable
  GROUP BY period_start
)
SELECT f.period_start AS "Date", {expression} AS "{alias}"
FROM comparable f
JOIN latest l
  ON l.period_start = f.period_start
 AND l.latest_date = f.date
GROUP BY f.period_start
ORDER BY f.period_start
""".strip()


def card_definitions() -> list[dict[str, Any]]:
    return [
        {
            "dashboard": "01 Owner Pulse",
            "name": "KPI | Opens 3",
            "display": "smartscalar",
            "sql": daily_kpi_sql("sum(opens)", "Opens"),
            "settings": smartscalar_settings("Opens"),
            "filter_source": "sku_daily",
            "layout": (0, 0, 6, 4),
        },
        {
            "dashboard": "01 Owner Pulse",
            "name": "KPI | Orders 3",
            "display": "smartscalar",
            "sql": daily_kpi_sql("sum(orders)", "Orders"),
            "settings": smartscalar_settings("Orders"),
            "filter_source": "sku_daily",
            "layout": (6, 0, 6, 4),
        },
        {
            "dashboard": "01 Owner Pulse",
            "name": "KPI | Order sum 3",
            "display": "smartscalar",
            "sql": daily_kpi_sql(
                "sum(order_sum)",
                "Order sum",
                source="analytics.all_sku_control_daily",
                where=THIRD_ALL_FILTER_WHERE,
            ),
            "settings": smartscalar_settings("Order sum"),
            "filter_source": "all_sku_control_daily",
            "layout": (12, 0, 6, 4),
        },
        {
            "dashboard": "01 Owner Pulse",
            "name": "KPI | Open to cart 3",
            "display": "smartscalar",
            "sql": daily_kpi_sql(
                "sum(carts) / nullif(sum(opens), 0)",
                "Open to cart",
            ),
            "settings": smartscalar_settings(
                "Open to cart", percent=True, decimals=1
            ),
            "filter_source": "sku_daily",
            "layout": (0, 4, 6, 4),
        },
        {
            "dashboard": "01 Owner Pulse",
            "name": "KPI | Open to order 3",
            "display": "smartscalar",
            "sql": daily_kpi_sql(
                "sum(orders) / nullif(sum(opens), 0)",
                "Open to order",
            ),
            "settings": smartscalar_settings(
                "Open to order", percent=True, decimals=1
            ),
            "filter_source": "sku_daily",
            "layout": (18, 0, 6, 4),
        },
        {
            "dashboard": "01 Owner Pulse",
            "name": "KPI | DRR 3",
            "display": "smartscalar",
            "sql": daily_kpi_sql(
                "sum(ad_spend) / nullif(sum(ad_revenue), 0)",
                "DRR",
            ),
            "settings": smartscalar_settings("DRR", percent=True, decimals=1),
            "filter_source": "sku_daily",
            "layout": (6, 4, 6, 4),
        },
        {
            "dashboard": "01 Owner Pulse",
            "name": "KPI | Ad spend 3",
            "display": "smartscalar",
            "sql": daily_kpi_sql("sum(ad_spend)", "Ad spend"),
            "settings": smartscalar_settings("Ad spend"),
            "filter_source": "sku_daily",
            "layout": (12, 4, 6, 4),
        },
        {
            "dashboard": "01 Owner Pulse",
            "name": "KPI | Stock 3",
            "display": "smartscalar",
            "sql": latest_snapshot_kpi_sql("sum(stock)", "Stock"),
            "settings": smartscalar_settings("Stock"),
            "filter_source": "sku_daily",
            "layout": (18, 4, 6, 4),
        },
        {
            "dashboard": "01 Owner Pulse",
            "name": "Trend | Opens 3 daily",
            "display_name": "Trend | Opens 3 by period",
            "display": "line",
            "sql": f"""
{comparable_period_ctes("analytics.sku_daily", SKU_FILTER_WHERE)}
SELECT period_start AS "Date", sum(opens) AS "Opens"
FROM comparable
GROUP BY period_start
ORDER BY period_start
""",
            "settings": {"graph.dimensions": ["Date"], "graph.metrics": ["Opens"]},
            "filter_source": "sku_daily",
            "layout": (0, 8, 12, 7),
        },
        {
            "dashboard": "01 Owner Pulse",
            "name": "Trend | Orders by cabinets",
            "display": "line",
            "sql": f"""
{comparable_period_ctes("analytics.segment_daily", SEGMENT_FILTER_WHERE)}
SELECT period_start AS "Date",
       sum(cabinet_1_orders) AS "Cabinet 1",
       sum(cabinet_2_orders) AS "Cabinet 2",
       sum(cabinet_3_orders) AS "Cabinet 3"
FROM comparable
GROUP BY period_start
ORDER BY period_start
""",
            "settings": {"graph.dimensions": ["Date"], "graph.metrics": ["Cabinet 1", "Cabinet 2", "Cabinet 3"]},
            "filter_source": "segment_daily",
            "layout": (12, 8, 12, 7),
        },
        {
            "dashboard": "01 Owner Pulse",
            "name": "Signals | SKU count",
            "display": "bar",
            "sql": """
SELECT signal AS "Signal", count(*) AS "SKU"
FROM analytics.decision_board
WHERE {DECISION_FILTER_WHERE}
GROUP BY signal
ORDER BY min(signal_priority), count(*) DESC
""".format(DECISION_FILTER_WHERE=DECISION_FILTER_WHERE),
            "settings": {"graph.dimensions": ["Signal"], "graph.metrics": ["SKU"]},
            "filter_source": "decision_board",
            "layout": (0, 15, 8, 7),
        },
        {
            "dashboard": "01 Owner Pulse",
            "name": "Action queue | Top priority",
            "display": "table",
            "sql": """
SELECT priority AS "Priority", nm_id AS "nm_id", vendor_code AS "Vendor code",
       material AS "Material", complect AS "Set", size AS "Size",
       opens AS "Opens", orders AS "Orders",
       open_to_order AS "O->O",
       price_gap_to_market AS "Price gap",
       round(avg_serp_position::numeric, 0) AS "SERP pos",
       signal AS "Signal", recommended_action AS "Action"
FROM analytics.action_queue
WHERE {ACTION_FILTER_WHERE}
ORDER BY signal_priority, opens DESC NULLS LAST
LIMIT 25
""".format(ACTION_FILTER_WHERE=ACTION_FILTER_WHERE),
            "settings": percent_settings("O->O", "Price gap"),
            "filter_source": "action_queue",
            "layout": (8, 15, 16, 9),
        },
        {
            "dashboard": "02 Funnel Health",
            "name": "Funnel | Opens carts orders",
            "display": "bar",
            "sql": f"""
WITH x AS (
  SELECT sum(opens) opens,
         sum(carts) carts,
         sum(orders) orders
  FROM analytics.sku_daily
  WHERE {SKU_FILTER_WHERE}
)
SELECT stage AS "Stage", value AS "Value"
FROM x
CROSS JOIN LATERAL (
  VALUES ('1 Opens', opens), ('2 Carts', carts), ('3 Orders', orders)
) s(stage, value)
ORDER BY stage
""",
            "settings": {"graph.dimensions": ["Stage"], "graph.metrics": ["Value"]},
            "filter_source": "sku_daily",
            "layout": (0, 0, 8, 7),
        },
        {
            "dashboard": "02 Funnel Health",
            "name": "Funnel | Conversion by cabinets",
            "display": "bar",
            "sql": f"""
WITH x AS (
  SELECT
    sum(cabinet_1_opens) o1, sum(cabinet_1_carts) c1, sum(cabinet_1_orders) r1,
    sum(cabinet_2_opens) o2, sum(cabinet_2_carts) c2, sum(cabinet_2_orders) r2,
    sum(cabinet_3_opens) o3, sum(cabinet_3_carts) c3, sum(cabinet_3_orders) r3
  FROM analytics.segment_daily
  WHERE {SEGMENT_FILTER_WHERE}
)
SELECT cabinet AS "Cabinet",
       open_to_cart AS "Open to cart",
       cart_to_order AS "Cart to order",
       open_to_order AS "Open to order"
FROM x
CROSS JOIN LATERAL (
  VALUES
    ('Cabinet 1', c1/nullif(o1,0), r1/nullif(c1,0), r1/nullif(o1,0)),
    ('Cabinet 2', c2/nullif(o2,0), r2/nullif(c2,0), r2/nullif(o2,0)),
    ('Cabinet 3', c3/nullif(o3,0), r3/nullif(c3,0), r3/nullif(o3,0))
) c(cabinet, open_to_cart, cart_to_order, open_to_order)
""",
            "settings": {
                **{"graph.dimensions": ["Cabinet"], "graph.metrics": ["Open to cart", "Cart to order", "Open to order"]},
                **percent_settings("Open to cart", "Cart to order", "Open to order"),
            },
            "filter_source": "segment_daily",
            "layout": (8, 0, 16, 7),
        },
        {
            "dashboard": "02 Funnel Health",
            "name": "Funnel | Daily conversion 3",
            "display_name": "Funnel | Conversion 3 by period",
            "display": "line",
            "sql": f"""
{comparable_period_ctes("analytics.sku_daily", SKU_FILTER_WHERE)}
SELECT period_start AS "Date",
       sum(carts)/nullif(sum(opens),0) AS "Open to cart",
       sum(orders)/nullif(sum(carts),0) AS "Cart to order",
       sum(orders)/nullif(sum(opens),0) AS "Open to order"
FROM comparable
GROUP BY period_start
ORDER BY period_start
""",
            "settings": {
                **{"graph.dimensions": ["Date"], "graph.metrics": ["Open to cart", "Cart to order", "Open to order"]},
                **percent_settings("Open to cart", "Cart to order", "Open to order"),
            },
            "filter_source": "sku_daily",
            "layout": (0, 7, 12, 7),
        },
        {
            "dashboard": "02 Funnel Health",
            "name": "Funnel | Weak SKU",
            "display": "table",
            "sql": f"""
WITH aggregate_sku AS (
  SELECT nm_id, max(vendor_code) AS vendor_code, max(size) AS size,
         sum(opens) AS opens, sum(carts) AS carts, sum(orders) AS orders
  FROM analytics.sku_daily
  WHERE {SKU_FILTER_WHERE}
  GROUP BY nm_id
)
SELECT aggregate_sku.nm_id AS "nm_id",
       aggregate_sku.vendor_code AS "Vendor code",
       aggregate_sku.size AS "Size",
       aggregate_sku.opens AS "Opens",
       aggregate_sku.carts AS "Carts",
       aggregate_sku.orders AS "Orders",
       aggregate_sku.carts/nullif(aggregate_sku.opens,0) AS "O->C",
       aggregate_sku.orders/nullif(aggregate_sku.carts,0) AS "C->O",
       aggregate_sku.orders/nullif(aggregate_sku.opens,0) AS "O->O",
       analytics.decision_board.signal AS "Signal"
FROM aggregate_sku
LEFT JOIN analytics.decision_board USING (nm_id)
WHERE aggregate_sku.opens >= 10
ORDER BY aggregate_sku.orders/nullif(aggregate_sku.opens,0) NULLS FIRST,
         aggregate_sku.opens DESC
LIMIT 25
""",
            "settings": percent_settings("O->C", "C->O", "O->O"),
            "filter_source": "sku_daily",
            "layout": (12, 7, 12, 9),
        },
        {
            "dashboard": "03 Cabinet Comparison",
            "name": "Cabinets | Summary",
            "display": "table",
            "sql": f"""
WITH x AS (
  SELECT
    count(DISTINCT date) days,
    sum(cabinet_1_opens) o1, sum(cabinet_1_carts) c1, sum(cabinet_1_orders) r1,
    sum(cabinet_2_opens) o2, sum(cabinet_2_carts) c2, sum(cabinet_2_orders) r2,
    sum(cabinet_3_opens) o3, sum(cabinet_3_carts) c3, sum(cabinet_3_orders) r3,
    sum(cabinet_1_ad_spend) s1, sum(cabinet_1_ad_revenue) a1,
    sum(cabinet_2_ad_spend) s2, sum(cabinet_2_ad_revenue) a2,
    sum(cabinet_3_ad_spend) s3, sum(cabinet_3_ad_revenue) a3
  FROM analytics.segment_daily
  WHERE {SEGMENT_FILTER_WHERE}
)
SELECT cabinet AS "Cabinet", opens/days AS "Opens/day", orders/days AS "Orders/day",
       open_to_cart AS "Open to cart", cart_to_order AS "Cart to order",
       open_to_order AS "Open to order", drr AS "DRR"
FROM x
CROSS JOIN LATERAL (
 VALUES
 ('Cabinet 1', o1, r1, c1/nullif(o1,0), r1/nullif(c1,0), r1/nullif(o1,0), s1/nullif(a1,0)),
 ('Cabinet 2', o2, r2, c2/nullif(o2,0), r2/nullif(c2,0), r2/nullif(o2,0), s2/nullif(a2,0)),
 ('Cabinet 3', o3, r3, c3/nullif(o3,0), r3/nullif(c3,0), r3/nullif(o3,0), s3/nullif(a3,0))
) c(cabinet, opens, orders, open_to_cart, cart_to_order, open_to_order, drr)
""",
            "settings": percent_settings(
                "Open to cart", "Cart to order", "Open to order", "DRR"
            ),
            "filter_source": "segment_daily",
            "layout": (0, 0, 24, 5),
        },
        {
            "dashboard": "03 Cabinet Comparison",
            "name": "Cabinets | Opens index 100",
            "display": "line",
            "sql": f"""
{comparable_period_ctes("analytics.segment_daily", SEGMENT_FILTER_WHERE)},
daily AS (
  SELECT period_start,
         sum(cabinet_1_opens) AS cabinet_1_opens,
         sum(cabinet_2_opens) AS cabinet_2_opens,
         sum(cabinet_3_opens) AS cabinet_3_opens
  FROM comparable
  GROUP BY period_start
)
SELECT period_start AS "Date",
       100*cabinet_1_opens/nullif(first_value(cabinet_1_opens) OVER (ORDER BY period_start),0) AS "Cabinet 1",
       100*cabinet_2_opens/nullif(first_value(cabinet_2_opens) OVER (ORDER BY period_start),0) AS "Cabinet 2",
       100*cabinet_3_opens/nullif(first_value(cabinet_3_opens) OVER (ORDER BY period_start),0) AS "Cabinet 3"
FROM daily
ORDER BY period_start
""",
            "settings": {"graph.dimensions": ["Date"], "graph.metrics": ["Cabinet 1", "Cabinet 2", "Cabinet 3"]},
            "filter_source": "segment_daily",
            "layout": (0, 5, 12, 7),
        },
        {
            "dashboard": "03 Cabinet Comparison",
            "name": "Cabinets | Orders daily",
            "display_name": "Cabinets | Orders by period",
            "display": "line",
            "sql": f"""
{comparable_period_ctes("analytics.segment_daily", SEGMENT_FILTER_WHERE)}
SELECT period_start AS "Date",
       sum(cabinet_1_orders) AS "Cabinet 1",
       sum(cabinet_2_orders) AS "Cabinet 2",
       sum(cabinet_3_orders) AS "Cabinet 3"
FROM comparable
GROUP BY period_start
ORDER BY period_start
""",
            "settings": {"graph.dimensions": ["Date"], "graph.metrics": ["Cabinet 1", "Cabinet 2", "Cabinet 3"]},
            "filter_source": "segment_daily",
            "layout": (12, 5, 12, 7),
        },
        {
            "dashboard": "03 Cabinet Comparison",
            "name": "Cabinets | Segment gaps",
            "display": "table",
            "sql": f"""
SELECT material AS "Material", complect AS "Set", size AS "Size",
       sum(cabinet_1_opens) AS "Opens 1", sum(cabinet_2_opens) AS "Opens 2", sum(cabinet_3_opens) AS "Opens 3",
       sum(cabinet_1_orders)/nullif(sum(cabinet_1_opens),0) AS "O->O 1",
       sum(cabinet_2_orders)/nullif(sum(cabinet_2_opens),0) AS "O->O 2",
       sum(cabinet_3_orders)/nullif(sum(cabinet_3_opens),0) AS "O->O 3"
FROM analytics.segment_daily
WHERE {SEGMENT_FILTER_WHERE}
GROUP BY material, complect, size
ORDER BY sum(cabinet_3_opens) DESC
""",
            "settings": percent_settings("O->O 1", "O->O 2", "O->O 3"),
            "filter_source": "segment_daily",
            "layout": (0, 12, 24, 9),
        },
        {
            "dashboard": "04 SKU Cockpit",
            "name": "SKU | Action queue",
            "display": "table",
            "sql": """
SELECT priority AS "Priority", nm_id AS "nm_id", vendor_code AS "Vendor code",
       title AS "Title", material AS "Material", complect AS "Set", size AS "Size",
       opens AS "Opens", orders AS "Orders",
       open_to_cart AS "Open to cart", cart_to_order AS "Cart to order",
       open_to_order AS "Open to order", drr AS "DRR", stock AS "Stock",
       official_discounted_price AS "Official discounted",
       serp_public_price AS "Own public SERP price",
       market_median_price AS "Market median", price_gap_to_market AS "Price gap",
       avg_serp_position AS "SERP position", signal AS "Signal",
       recommended_action AS "Action"
FROM analytics.action_queue
WHERE {ACTION_FILTER_WHERE}
""".format(ACTION_FILTER_WHERE=ACTION_FILTER_WHERE),
            "settings": percent_settings(
                "Open to cart",
                "Cart to order",
                "Open to order",
                "DRR",
                "Price gap",
            ),
            "filter_source": "action_queue",
            "layout": (0, 0, 24, 10),
        },
        {
            "dashboard": "04 SKU Cockpit",
            "name": "SKU | Top traffic daily",
            "display_name": "SKU | Top traffic by period",
            "display": "line",
            "sql": f"""
{comparable_period_ctes("analytics.sku_daily", SKU_FILTER_WHERE)},
top_sku AS (
  SELECT nm_id
  FROM comparable
  GROUP BY nm_id
  ORDER BY sum(opens) DESC
  LIMIT 5
)
SELECT s.period_start AS "Date",
       s.nm_id AS "SKU", sum(s.opens) AS "Opens"
FROM comparable s
JOIN top_sku t USING (nm_id)
GROUP BY s.period_start, s.nm_id
ORDER BY s.period_start, s.nm_id
""",
            "settings": {"graph.dimensions": ["Date", "SKU"], "graph.metrics": ["Opens"]},
            "filter_source": "sku_daily",
            "layout": (0, 10, 12, 7),
        },
        {
            "dashboard": "04 SKU Cockpit",
            "name": "SKU | Price SERP conversion",
            "display": "table",
            "sql": """
SELECT nm_id AS "nm_id", vendor_code AS "Vendor code", size AS "Size",
       official_discounted_price AS "Official discounted",
       serp_public_price AS "Own public SERP price",
       market_median_price AS "Market median",
       price_gap_to_market AS "Price gap",
       avg_serp_position AS "SERP position",
       top10_query_count AS "Top10", top50_query_count AS "Top50",
       opens AS "Opens", open_to_order AS "Open to order", signal AS "Signal"
FROM analytics.decision_board
WHERE {DECISION_FILTER_WHERE}
ORDER BY opens DESC
""".format(DECISION_FILTER_WHERE=DECISION_FILTER_WHERE),
            "settings": percent_settings("Price gap", "Open to order"),
            "filter_source": "decision_board",
            "layout": (12, 10, 12, 7),
        },
        {
            "dashboard": "04 SKU Cockpit",
            "name": "SKU | Stock control",
            "display": "table",
            "sql": """
SELECT nm_id AS "nm_id", vendor_code AS "Vendor code", material AS "Material",
       complect AS "Set", size AS "Size", stock AS "Stock",
       orders_day AS "Orders/day",
       stock/nullif(orders_day,0) AS "Stock proxy days",
       signal AS "Signal"
FROM analytics.decision_board
WHERE {DECISION_FILTER_WHERE}
ORDER BY stock ASC NULLS FIRST, orders_day DESC
""".format(DECISION_FILTER_WHERE=DECISION_FILTER_WHERE),
            "settings": {},
            "filter_source": "decision_board",
            "layout": (0, 17, 24, 7),
        },
        {
            "dashboard": "05 Segment Control",
            "name": "Segments | Performance",
            "display": "table",
            "sql": f"""
SELECT material AS "Material", complect AS "Set", size AS "Size",
       sum(cabinet_3_opens) AS "Opens 3",
       sum(cabinet_3_orders) AS "Orders 3",
       sum(cabinet_3_orders)/nullif(sum(cabinet_3_opens),0) AS "O->O 3",
       sum(cabinet_1_orders)/nullif(sum(cabinet_1_opens),0) AS "O->O 1",
       sum(cabinet_2_orders)/nullif(sum(cabinet_2_opens),0) AS "O->O 2",
       sum(cabinet_3_ad_spend)/nullif(sum(cabinet_3_ad_revenue),0) AS "DRR 3"
FROM analytics.segment_daily
WHERE {SEGMENT_FILTER_WHERE}
GROUP BY material, complect, size
ORDER BY sum(cabinet_3_orders) DESC, sum(cabinet_3_opens) DESC
""",
            "settings": percent_settings("O->O 3", "O->O 1", "O->O 2", "DRR 3"),
            "filter_source": "segment_daily",
            "layout": (0, 0, 15, 10),
        },
        {
            "dashboard": "05 Segment Control",
            "name": "Segments | Orders",
            "display": "bar",
            "sql": f"""
SELECT material || ' | ' || complect || ' | ' || size AS "Segment",
       sum(cabinet_3_orders) AS "Orders"
FROM analytics.segment_daily
WHERE {SEGMENT_FILTER_WHERE}
GROUP BY material, complect, size
ORDER BY "Orders" DESC
LIMIT 15
""",
            "settings": {"graph.dimensions": ["Segment"], "graph.metrics": ["Orders"]},
            "filter_source": "segment_daily",
            "layout": (15, 0, 9, 10),
        },
        {
            "dashboard": "05 Segment Control",
            "name": "Segments | Market benchmark",
            "display": "table",
            "sql": f"""
WITH filtered AS (
  SELECT *
  FROM analytics.segment_daily
  WHERE {SEGMENT_FILTER_WHERE}
)
SELECT material AS "Material", complect AS "Set", size AS "Size",
       cabinet_3_official_price AS "Cabinet 3 price",
       market_avg_price AS "Market avg",
       market_median_price AS "Market median",
       market_feedbacks_avg AS "Feedbacks avg",
       market_feedbacks_median AS "Feedbacks median",
       market_rating_avg AS "Rating",
       market_cards_count AS "Cards",
       market_queries_count AS "Queries"
FROM filtered
WHERE date = (SELECT max(date) FROM filtered)
ORDER BY material, complect, size
""",
            "settings": {},
            "filter_source": "segment_daily",
            "layout": (0, 10, 24, 9),
        },
        {
            "dashboard": "06 Price & Market",
            "name": "Price | Median gap",
            "display": "scalar",
            "sql": """
SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY price_gap_to_market) AS "Median price gap"
FROM analytics.decision_board
WHERE {DECISION_FILTER_WHERE}
  AND price_gap_to_market IS NOT NULL
""".format(DECISION_FILTER_WHERE=DECISION_FILTER_WHERE),
            "settings": percent_settings("Median price gap", decimals=0),
            "filter_source": "decision_board",
            "layout": (0, 0, 6, 3),
        },
        {
            "dashboard": "06 Price & Market",
            "name": "Price | Above market count",
            "display": "scalar",
            "sql": """
SELECT count(*) AS "SKU above market >10%"
FROM analytics.decision_board
WHERE {DECISION_FILTER_WHERE}
  AND price_gap_to_market > 0.10
""".format(DECISION_FILTER_WHERE=DECISION_FILTER_WHERE),
            "settings": {},
            "filter_source": "decision_board",
            "layout": (6, 0, 6, 3),
        },
        {
            "dashboard": "06 Price & Market",
            "name": "Price | Distribution",
            "display": "bar",
            "sql": """
SELECT price_band AS "Price band", count(*) AS "SKU"
FROM (
  SELECT CASE
    WHEN price_gap_to_market <= 0 THEN '1 At/below market'
    WHEN price_gap_to_market <= 0.10 THEN '2 +0-10%'
    WHEN price_gap_to_market <= 0.30 THEN '3 +10-30%'
    WHEN price_gap_to_market <= 0.60 THEN '4 +30-60%'
    ELSE '5 >60%'
  END price_band
  FROM analytics.decision_board
  WHERE {DECISION_FILTER_WHERE}
    AND price_gap_to_market IS NOT NULL
) x
GROUP BY price_band
ORDER BY price_band
""".format(DECISION_FILTER_WHERE=DECISION_FILTER_WHERE),
            "settings": {"graph.dimensions": ["Price band"], "graph.metrics": ["SKU"]},
            "filter_source": "decision_board",
            "layout": (12, 0, 12, 7),
        },
        {
            "dashboard": "06 Price & Market",
            "name": "Price | Conversion candidates",
            "display": "table",
            "sql": """
SELECT nm_id AS "nm_id", vendor_code AS "Vendor code", size AS "Size",
       official_discounted_price AS "Official discounted",
       serp_public_price AS "Own public SERP price",
       market_median_price AS "Market median",
       price_gap_to_market AS "Price gap",
       opens AS "Opens", orders AS "Orders",
       open_to_cart AS "Open to cart", open_to_order AS "Open to order",
       avg_serp_position AS "SERP position", recommended_action AS "Action"
FROM analytics.decision_board
WHERE {DECISION_FILTER_WHERE}
  AND price_gap_to_market IS NOT NULL
ORDER BY
  (price_gap_to_market > 0.10 AND open_to_order < bench_2_open_to_order) DESC,
  opens DESC
""".format(DECISION_FILTER_WHERE=DECISION_FILTER_WHERE),
            "settings": percent_settings("Price gap", "Open to cart", "Open to order"),
            "filter_source": "decision_board",
            "layout": (0, 7, 24, 10),
        },
        {
            "dashboard": "07 SERP & Ads",
            "name": "SERP | Visible SKU",
            "display": "scalar",
            "sql": """
SELECT count(*) AS "Visible SKU"
FROM analytics.decision_board
WHERE {DECISION_FILTER_WHERE}
  AND material <> 'unmapped' AND avg_serp_position IS NOT NULL
""".format(DECISION_FILTER_WHERE=DECISION_FILTER_WHERE),
            "settings": {},
            "filter_source": "decision_board",
            "layout": (0, 0, 6, 3),
        },
        {
            "dashboard": "07 SERP & Ads",
            "name": "Price | SERP vs market trend cabinet 3",
            "display": "line",
            "sql": f"""
{comparable_period_ctes("analytics.all_price_daily", PRICE_FILTER_WHERE + " AND effective_public_price IS NOT NULL")}
SELECT
    period_start AS "Date",
    avg(effective_public_price) AS "Own SERP public price",
    avg(market_avg_price) AS "Market avg price",
    percentile_cont(0.5) WITHIN GROUP (ORDER BY market_median_price)
        AS "Market median price"
FROM comparable
GROUP BY period_start
ORDER BY period_start
""",
            "settings": {
                "graph.dimensions": ["Date"],
                "graph.metrics": [
                    "Own SERP public price",
                    "Market avg price",
                    "Market median price",
                ],
            },
            "filter_source": "all_price_daily",
            "layout": (0, 43, 12, 8),
        },
        {
            "dashboard": "07 SERP & Ads",
            "name": "Price | Gap trend cabinet 3",
            "display": "line",
            "sql": f"""
{comparable_period_ctes("analytics.all_price_daily", PRICE_FILTER_WHERE + " AND price_gap_to_market IS NOT NULL")}
SELECT
    period_start AS "Date",
    avg(price_gap_to_market) AS "Average gap to market median",
    percentile_cont(0.5) WITHIN GROUP (ORDER BY price_gap_to_market)
        AS "Median gap to market median"
FROM comparable
GROUP BY period_start
ORDER BY period_start
""",
            "settings": {
                **{
                    "graph.dimensions": ["Date"],
                    "graph.metrics": [
                        "Average gap to market median",
                        "Median gap to market median",
                    ],
                },
                **percent_settings(
                    "Average gap to market median",
                    "Median gap to market median",
                ),
            },
            "filter_source": "all_price_daily",
            "layout": (12, 43, 12, 8),
        },
        {
            "dashboard": "07 SERP & Ads",
            "name": "Price | SKU price drilldown cabinet 3",
            "display": "table",
            "sql": f"""
WITH filtered AS (
    SELECT *
    FROM analytics.all_price_daily
    WHERE {PRICE_FILTER_WHERE}
),
latest AS (
    SELECT max(date) AS date FROM filtered
)
SELECT
    date AS "Date",
    nm_id AS "SKU",
    vendor_code AS "Vendor code",
    brand AS "Brand",
    material AS "Material",
    complect AS "Complect",
    size AS "Size",
    official_discounted_price AS "Official discounted",
    effective_public_price AS "Own SERP public price",
    market_avg_price AS "Market avg",
    market_median_price AS "Market median",
    price_gap_to_market AS "Gap to market median",
    spp_percent / 100.0 AS "Observed SPP",
    signal AS "Signal"
FROM filtered
WHERE date = (SELECT date FROM latest)
ORDER BY abs(price_gap_to_market) DESC NULLS LAST, effective_public_price DESC NULLS LAST
LIMIT 100
""",
            "settings": percent_settings("Gap to market median", "Observed SPP"),
            "filter_source": "all_price_daily",
            "layout": (0, 51, 24, 10),
        },
        {
            "dashboard": "07 SERP & Ads",
            "name": "SERP | Top10 SKU",
            "display": "scalar",
            "sql": """
SELECT count(*) AS "SKU in Top10"
FROM analytics.decision_board
WHERE {DECISION_FILTER_WHERE}
  AND material <> 'unmapped' AND top10_query_count > 0
""".format(DECISION_FILTER_WHERE=DECISION_FILTER_WHERE),
            "settings": {},
            "filter_source": "decision_board",
            "layout": (6, 0, 6, 3),
        },
        {
            "dashboard": "07 SERP & Ads",
            "name": "SERP | Visibility funnel",
            "display": "bar",
            "sql": """
WITH x AS (
 SELECT count(*) FILTER (WHERE material <> 'unmapped') comparable,
        count(*) FILTER (WHERE material <> 'unmapped' AND avg_serp_position IS NOT NULL) visible,
        count(*) FILTER (WHERE material <> 'unmapped' AND top100_query_count > 0) top100,
        count(*) FILTER (WHERE material <> 'unmapped' AND top50_query_count > 0) top50,
        count(*) FILTER (WHERE material <> 'unmapped' AND top10_query_count > 0) top10
 FROM analytics.decision_board
 WHERE {DECISION_FILTER_WHERE}
)
SELECT stage AS "Stage", value AS "SKU"
FROM x
CROSS JOIN LATERAL (
 VALUES ('1 Comparable', comparable), ('2 Top-200', visible),
        ('3 Top-100', top100), ('4 Top-50', top50), ('5 Top-10', top10)
) s(stage, value)
ORDER BY stage
""".format(DECISION_FILTER_WHERE=DECISION_FILTER_WHERE),
            "settings": {"graph.dimensions": ["Stage"], "graph.metrics": ["SKU"]},
            "filter_source": "decision_board",
            "layout": (12, 0, 12, 7),
        },
        {
            "dashboard": "07 SERP & Ads",
            "name": "Ads | Spend revenue opens",
            "display": "line",
            "sql": f"""
{comparable_period_ctes("analytics.sku_daily", SKU_FILTER_WHERE)}
SELECT period_start AS "Date", sum(ad_spend) AS "Ad spend",
       sum(ad_revenue) AS "Ad revenue", sum(opens) AS "Opens"
FROM comparable
GROUP BY period_start
ORDER BY period_start
""",
            "settings": {"graph.dimensions": ["Date"], "graph.metrics": ["Ad spend", "Ad revenue", "Opens"]},
            "filter_source": "sku_daily",
            "layout": (0, 7, 12, 7),
        },
        {
            "dashboard": "07 SERP & Ads",
            "name": "SERP | SKU control",
            "display": "table",
            "sql": """
SELECT nm_id AS "nm_id", vendor_code AS "Vendor code", size AS "Size",
       avg_serp_position AS "Avg position",
       top10_query_count AS "Top10", top50_query_count AS "Top50",
       top100_query_count AS "Top100", opens AS "Opens",
       ad_spend AS "Ad spend", ad_revenue AS "Ad revenue", drr AS "DRR",
       open_to_order AS "Open to order", signal AS "Signal"
FROM analytics.decision_board
WHERE {DECISION_FILTER_WHERE}
  AND material <> 'unmapped'
ORDER BY avg_serp_position NULLS LAST, opens DESC
""".format(DECISION_FILTER_WHERE=DECISION_FILTER_WHERE),
            "settings": percent_settings("DRR", "Open to order"),
            "filter_source": "decision_board",
            "layout": (12, 7, 12, 9),
        },
        {
            "dashboard": "07 SERP & Ads",
            "name": "SPP | Dynamics cabinet 3",
            "display": "line",
            "sql": f"""
{comparable_period_ctes("analytics.all_spp_daily", "cabinet = 'Кабинет 3' AND " + SPP_FILTER_WHERE + " AND spp_percent IS NOT NULL")}
SELECT
    period_start AS "Date",
    avg(spp_percent) / 100.0 AS "Average SPP",
    percentile_cont(0.5) WITHIN GROUP (
        ORDER BY spp_percent
    ) / 100.0 AS "Median SPP"
FROM comparable
GROUP BY period_start
ORDER BY period_start
""",
            "settings": {
                **{
                    "graph.dimensions": ["Date"],
                    "graph.metrics": ["Average SPP", "Median SPP"],
                },
                **percent_settings("Average SPP", "Median SPP"),
            },
            "filter_source": "all_spp_daily",
            "layout": (0, 16, 12, 7),
        },
        {
            "dashboard": "07 SERP & Ads",
            "name": "SPP | SKU cabinet 3",
            "display": "table",
            "sql": f"""
WITH filtered AS (
    SELECT *
    FROM analytics.all_spp_daily
    WHERE cabinet = 'Кабинет 3'
      AND {SPP_FILTER_WHERE}
),
latest AS (
    SELECT max(date) AS date FROM filtered
)
SELECT
    nm_id AS "nm_id",
    vendor_code AS "Vendor code",
    material AS "Material",
    complect AS "Complect",
    size AS "Size",
    official_discounted_price AS "Official discounted",
    public_price AS "Own public SERP price",
    spp_percent / 100.0 AS "SPP",
    spp_delta_prev_day AS "SPP DoD, pp",
    signal AS "Signal"
FROM filtered
WHERE date = (SELECT date FROM latest)
ORDER BY spp_percent DESC NULLS LAST, nm_id
""",
            "settings": percent_settings("SPP"),
            "filter_source": "all_spp_daily",
            "layout": (12, 16, 12, 9),
        },
    ]


def portfolio_scalar(expression: str, alias: str) -> str:
    return f"""
SELECT {expression} AS "{alias}"
FROM analytics.all_sku_control_daily
WHERE {PORTFOLIO_FILTER_WHERE}
""".strip()


def portfolio_daily_kpi_sql(expression: str, alias: str) -> str:
    return daily_kpi_sql(
        expression,
        alias,
        source="analytics.all_sku_control_daily",
        where=KPI_PORTFOLIO_FILTER_WHERE,
    )


def portfolio_latest_snapshot_kpi_sql(expression: str, alias: str) -> str:
    return latest_snapshot_kpi_sql(
        expression,
        alias,
        source="analytics.all_sku_control_daily",
        where=KPI_PORTFOLIO_FILTER_WHERE,
    )


def portfolio_card_definitions() -> list[dict[str, Any]]:
    common = {
        "filter_scope": "portfolio",
        "filter_source": "all_sku_control_daily",
    }
    return [
        {
            **common,
            "dashboard": "P1 Portfolio Pulse",
            "name": "Portfolio | KPI SKU",
            "display": "smartscalar",
            "sql": portfolio_daily_kpi_sql(
                "count(DISTINCT (cabinet, nm_id))",
                "SKU",
            ),
            "settings": smartscalar_settings("SKU"),
            "layout": (0, 0, 6, 4),
        },
        {
            **common,
            "dashboard": "P1 Portfolio Pulse",
            "name": "Portfolio | KPI Opens",
            "display": "smartscalar",
            "sql": portfolio_daily_kpi_sql("sum(opens)", "Opens"),
            "settings": smartscalar_settings("Opens"),
            "layout": (6, 0, 6, 4),
        },
        {
            **common,
            "dashboard": "P1 Portfolio Pulse",
            "name": "Portfolio | KPI Orders",
            "display": "smartscalar",
            "sql": portfolio_daily_kpi_sql("sum(orders)", "Orders"),
            "settings": smartscalar_settings("Orders"),
            "layout": (12, 0, 6, 4),
        },
        {
            **common,
            "dashboard": "P1 Portfolio Pulse",
            "name": "Portfolio | KPI Order sum",
            "display": "smartscalar",
            "sql": portfolio_daily_kpi_sql("sum(order_sum)", "Order sum"),
            "settings": smartscalar_settings("Order sum"),
            "layout": (18, 0, 6, 4),
        },
        {
            **common,
            "dashboard": "P1 Portfolio Pulse",
            "name": "Portfolio | KPI Open to order",
            "display": "smartscalar",
            "sql": portfolio_daily_kpi_sql(
                "sum(orders) / nullif(sum(opens), 0)",
                "Open to order",
            ),
            "settings": smartscalar_settings(
                "Open to order", percent=True, decimals=1
            ),
            "layout": (0, 4, 6, 4),
        },
        {
            **common,
            "dashboard": "P1 Portfolio Pulse",
            "name": "Portfolio | KPI Ad spend",
            "display": "smartscalar",
            "sql": portfolio_daily_kpi_sql("sum(ad_spend)", "Ad spend"),
            "settings": smartscalar_settings("Ad spend"),
            "layout": (6, 4, 6, 4),
        },
        {
            **common,
            "dashboard": "P1 Portfolio Pulse",
            "name": "Portfolio | KPI DRR",
            "display": "smartscalar",
            "sql": portfolio_daily_kpi_sql(
                "sum(ad_spend) / nullif(sum(ad_revenue), 0)",
                "DRR",
            ),
            "settings": smartscalar_settings("DRR", percent=True, decimals=1),
            "layout": (12, 4, 6, 4),
        },
        {
            **common,
            "dashboard": "P1 Portfolio Pulse",
            "name": "Portfolio | KPI Stock",
            "display": "smartscalar",
            "sql": portfolio_latest_snapshot_kpi_sql("sum(stock)", "Stock"),
            "settings": smartscalar_settings("Stock"),
            "layout": (18, 4, 6, 4),
        },
        {
            **common,
            "dashboard": "P1 Portfolio Pulse",
            "name": "Portfolio | Cabinet summary",
            "display": "table",
            "sql": f"""
WITH filtered AS (
    SELECT *
    FROM analytics.all_sku_control_daily
    WHERE {PORTFOLIO_FILTER_WHERE}
),
aggregate_cabinet AS (
    SELECT
        cabinet,
        count(DISTINCT nm_id) AS sku,
        count(DISTINCT date) AS days,
        sum(opens) AS opens,
        sum(carts) AS carts,
        sum(orders) AS orders,
        sum(order_sum) AS order_sum,
        sum(ad_spend) AS ad_spend,
        sum(ad_revenue) AS ad_revenue
    FROM filtered
    GROUP BY cabinet
),
latest AS (
    SELECT cabinet, sum(stock) AS stock
    FROM (
        SELECT DISTINCT ON (cabinet, nm_id)
            cabinet, nm_id, stock
        FROM filtered
        ORDER BY cabinet, nm_id, date DESC
    ) x
    GROUP BY cabinet
)
SELECT
    a.cabinet AS "Cabinet",
    a.sku AS "SKU",
    a.opens / nullif(a.days, 0) AS "Opens/day",
    a.orders / nullif(a.days, 0) AS "Orders/day",
    a.carts / nullif(a.opens, 0) AS "Open to cart",
    a.orders / nullif(a.carts, 0) AS "Cart to order",
    a.orders / nullif(a.opens, 0) AS "Open to order",
    a.order_sum AS "Order sum",
    a.ad_spend AS "Ad spend",
    a.ad_spend / nullif(a.ad_revenue, 0) AS "DRR",
    l.stock AS "Stock"
FROM aggregate_cabinet a
LEFT JOIN latest l USING (cabinet)
ORDER BY a.cabinet
""",
            "settings": percent_settings(
                "Open to cart",
                "Cart to order",
                "Open to order",
                "DRR",
            ),
            "layout": (0, 8, 24, 5),
        },
        {
            **common,
            "dashboard": "P1 Portfolio Pulse",
            "name": "Portfolio | Daily orders by cabinet",
            "display_name": "Portfolio | Orders by cabinet and period",
            "display": "line",
            "sql": f"""
{comparable_period_ctes("analytics.all_sku_control_daily", PORTFOLIO_FILTER_WHERE)}
SELECT period_start AS "Date", cabinet AS "Cabinet", sum(orders) AS "Orders"
FROM comparable
GROUP BY period_start, cabinet
ORDER BY period_start, cabinet
""",
            "settings": {
                "graph.dimensions": ["Date", "Cabinet"],
                "graph.metrics": ["Orders"],
            },
            "layout": (0, 13, 12, 7),
        },
        {
            **common,
            "dashboard": "P1 Portfolio Pulse",
            "name": "Portfolio | Daily opens by cabinet",
            "display_name": "Portfolio | Opens by cabinet and period",
            "display": "line",
            "sql": f"""
{comparable_period_ctes("analytics.all_sku_control_daily", PORTFOLIO_FILTER_WHERE)}
SELECT period_start AS "Date", cabinet AS "Cabinet", sum(opens) AS "Opens"
FROM comparable
GROUP BY period_start, cabinet
ORDER BY period_start, cabinet
""",
            "settings": {
                "graph.dimensions": ["Date", "Cabinet"],
                "graph.metrics": ["Opens"],
            },
            "layout": (12, 13, 12, 7),
        },
        {
            **common,
            "dashboard": "P1 Portfolio Pulse",
            "name": "Portfolio | Signal count",
            "display": "bar",
            "sql": f"""
WITH sku AS (
    SELECT cabinet, nm_id, max(signal) AS signal,
           max(signal_priority) AS signal_priority
    FROM analytics.all_sku_control_daily
    WHERE {PORTFOLIO_FILTER_WHERE}
    GROUP BY cabinet, nm_id
)
SELECT signal AS "Signal", cabinet AS "Cabinet", count(*) AS "SKU"
FROM sku
GROUP BY signal, cabinet
ORDER BY min(signal_priority), signal, cabinet
""",
            "settings": {
                "graph.dimensions": ["Signal", "Cabinet"],
                "graph.metrics": ["SKU"],
            },
            "layout": (0, 20, 8, 8),
        },
        {
            **common,
            "dashboard": "P1 Portfolio Pulse",
            "name": "Portfolio | Action queue",
            "display": "table",
            "sql": f"""
WITH filtered AS (
    SELECT *
    FROM analytics.all_sku_control_daily
    WHERE {PORTFOLIO_FILTER_WHERE}
),
aggregate_sku AS (
    SELECT
        cabinet,
        nm_id,
        max(vendor_code) AS vendor_code,
        max(material) AS material,
        max(complect) AS complect,
        max(size) AS size,
        sum(opens) AS opens,
        sum(orders) AS orders,
        sum(ad_spend) AS ad_spend,
        sum(ad_revenue) AS ad_revenue,
        sum(carts) / nullif(sum(opens), 0) AS open_to_cart,
        sum(orders) / nullif(sum(carts), 0) AS cart_to_order,
        sum(orders) / nullif(sum(opens), 0) AS open_to_order,
        sum(ad_spend) / nullif(sum(ad_revenue), 0) AS drr,
        max(effective_public_price
            / nullif(market_median_price, 0) - 1) AS price_gap,
        max(avg_serp_position) AS avg_serp_position,
        max(signal) AS signal,
        max(signal_priority) AS signal_priority,
        max(priority) AS priority,
        max(recommended_action) AS recommended_action
    FROM filtered
    GROUP BY cabinet, nm_id
),
latest AS (
    SELECT DISTINCT ON (cabinet, nm_id)
        cabinet, nm_id, stock
    FROM filtered
    ORDER BY cabinet, nm_id, date DESC
)
SELECT
    a.priority AS "Priority",
    a.cabinet AS "Cabinet",
    a.nm_id AS "nm_id",
    a.vendor_code AS "Vendor code",
    a.material AS "Material",
    a.complect AS "Complect",
    a.size AS "Size",
    a.opens AS "Opens",
    a.orders AS "Orders",
    a.open_to_cart AS "O->C",
    a.cart_to_order AS "C->O",
    a.open_to_order AS "O->O",
    a.price_gap AS "Price gap",
    round(a.avg_serp_position::numeric, 0) AS "SERP pos",
    a.drr AS "DRR",
    l.stock AS "Stock",
    a.signal AS "Signal",
    a.recommended_action AS "Action"
FROM aggregate_sku a
LEFT JOIN latest l USING (cabinet, nm_id)
ORDER BY a.signal_priority, a.opens DESC
LIMIT 40
""",
            "settings": percent_settings(
                "O->C",
                "C->O",
                "O->O",
                "Price gap",
                "DRR",
            ),
            "layout": (8, 20, 16, 10),
        },
        {
            **common,
            "dashboard": "P2 All Products",
            "name": "Portfolio | All product metrics",
            "display": "table",
            "sql": f"""
WITH filtered AS (
    SELECT *
    FROM analytics.all_sku_control_daily
    WHERE {PORTFOLIO_FILTER_WHERE}
),
aggregate_sku AS (
    SELECT
        cabinet,
        nm_id,
        max(vendor_code) AS vendor_code,
        max(title) AS title,
        max(brand) AS brand,
        max(material) AS material,
        max(complect) AS complect,
        max(size) AS size,
        sum(opens) AS opens,
        sum(carts) AS carts,
        sum(orders) AS orders,
        sum(order_sum) AS order_sum,
        sum(orders_qty) AS orders_qty,
        sum(sales_qty) AS sales_qty,
        sum(carts) / nullif(sum(opens), 0) AS open_to_cart,
        sum(orders) / nullif(sum(carts), 0) AS cart_to_order,
        sum(orders) / nullif(sum(opens), 0) AS open_to_order,
        sum(ad_spend) AS ad_spend,
        sum(ad_revenue) AS ad_revenue,
        sum(ad_spend) / nullif(sum(ad_revenue), 0) AS drr,
        max(official_discounted_price) AS official_discounted_price,
        max(public_price) AS public_price,
        max(effective_public_price) AS effective_public_price,
        max(price_source) AS price_source,
        max(market_median_price) AS market_median_price,
        max(effective_public_price
            / nullif(market_median_price, 0) - 1) AS price_gap,
        max(avg_serp_position) AS avg_serp_position,
        max(top10_query_count) AS top10,
        max(top50_query_count) AS top50,
        max(top100_query_count) AS top100,
        max(signal) AS signal,
        max(recommended_action) AS recommended_action
    FROM filtered
    GROUP BY cabinet, nm_id
),
latest AS (
    SELECT DISTINCT ON (cabinet, nm_id)
        cabinet, nm_id, stock, product_rating, feedback_rating, avg_price
    FROM filtered
    ORDER BY cabinet, nm_id, date DESC
)
SELECT
    a.cabinet AS "Cabinet",
    a.nm_id AS "nm_id",
    a.vendor_code AS "Vendor code",
    a.title AS "Title",
    a.brand AS "Brand",
    a.material AS "Material",
    a.complect AS "Complect",
    a.size AS "Size",
    a.opens AS "Opens",
    a.carts AS "Carts",
    a.orders AS "Orders",
    a.orders_qty AS "Orders qty",
    a.sales_qty AS "Sales qty",
    a.open_to_cart AS "O->C",
    a.cart_to_order AS "C->O",
    a.open_to_order AS "O->O",
    a.order_sum AS "Order sum",
    l.stock AS "Stock",
    l.product_rating AS "Product rating",
    l.feedback_rating AS "Feedback rating",
    l.avg_price AS "Avg price",
    a.official_discounted_price AS "Official discounted",
    a.public_price AS "Public price",
    a.effective_public_price AS "Effective public price",
    a.price_source AS "Price source",
    a.market_median_price AS "Market median",
    a.price_gap AS "Price gap",
    a.avg_serp_position AS "SERP position",
    a.top10 AS "Top10",
    a.top50 AS "Top50",
    a.top100 AS "Top100",
    a.ad_spend AS "Ad spend",
    a.ad_revenue AS "Ad revenue",
    a.drr AS "DRR",
    a.signal AS "Signal",
    a.recommended_action AS "Action"
FROM aggregate_sku a
JOIN latest l USING (cabinet, nm_id)
ORDER BY a.cabinet, a.orders DESC, a.opens DESC
""",
            "settings": percent_settings(
                "O->C",
                "C->O",
                "O->O",
                "Price gap",
                "DRR",
            ),
            "layout": (0, 0, 24, 12),
        },
        {
            **common,
            "dashboard": "P2 All Products",
            "name": "Portfolio | Top products by orders",
            "display": "table",
            "sql": f"""
SELECT
    cabinet AS "Cabinet",
    nm_id AS "nm_id",
    max(vendor_code) AS "Vendor code",
    max(material) AS "Material",
    max(complect) AS "Complect",
    max(size) AS "Size",
    sum(opens) AS "Opens",
    sum(orders) AS "Orders",
    sum(order_sum) AS "Order sum",
    sum(orders) / nullif(sum(opens), 0) AS "Open to order"
FROM analytics.all_sku_control_daily
WHERE {PORTFOLIO_FILTER_WHERE}
GROUP BY cabinet, nm_id
ORDER BY sum(orders) DESC, sum(order_sum) DESC
LIMIT 30
""",
            "settings": percent_settings("Open to order"),
            "layout": (0, 12, 12, 9),
        },
        {
            **common,
            "dashboard": "P2 All Products",
            "name": "Portfolio | Weak funnel products",
            "display": "table",
            "sql": f"""
SELECT
    cabinet AS "Cabinet",
    nm_id AS "nm_id",
    max(vendor_code) AS "Vendor code",
    max(material) AS "Material",
    max(complect) AS "Complect",
    max(size) AS "Size",
    sum(opens) AS "Opens",
    sum(carts) AS "Carts",
    sum(orders) AS "Orders",
    sum(carts) / nullif(sum(opens), 0) AS "O->C",
    sum(orders) / nullif(sum(carts), 0) AS "C->O",
    sum(orders) / nullif(sum(opens), 0) AS "O->O",
    max(signal) AS "Signal"
FROM analytics.all_sku_control_daily
WHERE {PORTFOLIO_FILTER_WHERE}
GROUP BY cabinet, nm_id
HAVING sum(opens) >= 20
ORDER BY sum(orders) / nullif(sum(opens), 0) NULLS FIRST,
         sum(opens) DESC
LIMIT 30
""",
            "settings": percent_settings("O->C", "C->O", "O->O"),
            "layout": (12, 12, 12, 9),
        },
        {
            **common,
            "dashboard": "P2 All Products",
            "name": "Portfolio | Stock risk products",
            "display": "table",
            "sql": f"""
WITH filtered AS (
    SELECT *
    FROM analytics.all_sku_control_daily
    WHERE {PORTFOLIO_FILTER_WHERE}
),
aggregate_sku AS (
    SELECT cabinet, nm_id,
           max(vendor_code) AS vendor_code,
           max(size) AS size,
           count(DISTINCT date) AS active_days,
           sum(orders) AS orders
    FROM filtered
    GROUP BY cabinet, nm_id
),
latest AS (
    SELECT DISTINCT ON (cabinet, nm_id)
        cabinet, nm_id, stock
    FROM filtered
    ORDER BY cabinet, nm_id, date DESC
)
SELECT
    a.cabinet AS "Cabinet",
    a.nm_id AS "nm_id",
    a.vendor_code AS "Vendor code",
    a.size AS "Size",
    l.stock AS "Stock",
    a.orders AS "Orders",
    a.orders / nullif(a.active_days, 0) AS "Orders/day",
    l.stock / nullif(a.orders / nullif(a.active_days, 0), 0)
        AS "Days of stock"
FROM aggregate_sku a
JOIN latest l USING (cabinet, nm_id)
WHERE l.stock <= 0
   OR (
       a.orders > 0
       AND l.stock / nullif(a.orders / nullif(a.active_days, 0), 0) < 30
   )
ORDER BY l.stock <= 0 DESC, "Days of stock" NULLS FIRST
LIMIT 40
""",
            "settings": {},
            "layout": (0, 21, 12, 9),
        },
        {
            **common,
            "dashboard": "P2 All Products",
            "name": "Portfolio | Ads without orders",
            "display": "table",
            "sql": f"""
SELECT
    cabinet AS "Cabinet",
    nm_id AS "nm_id",
    max(vendor_code) AS "Vendor code",
    max(material) AS "Material",
    max(complect) AS "Complect",
    max(size) AS "Size",
    sum(ad_spend) AS "Ad spend",
    sum(ad_views) AS "Ad views",
    sum(ad_clicks) AS "Ad clicks",
    sum(orders) AS "Orders",
    sum(opens) AS "Opens",
    sum(ad_clicks) / nullif(sum(ad_views), 0) AS "CTR"
FROM analytics.all_sku_control_daily
WHERE {PORTFOLIO_FILTER_WHERE}
GROUP BY cabinet, nm_id
HAVING sum(ad_spend) >= 100 AND sum(orders) = 0
ORDER BY sum(ad_spend) DESC
LIMIT 40
""",
            "settings": percent_settings("CTR"),
            "layout": (12, 21, 12, 9),
        },
        {
            **common,
            "dashboard": "P3 Segments",
            "name": "Portfolio | Segment comparison",
            "display": "table",
            "sql": f"""
SELECT
    cabinet AS "Cabinet",
    material AS "Material",
    complect AS "Complect",
    size AS "Size",
    count(DISTINCT nm_id) AS "SKU",
    sum(opens) AS "Opens",
    sum(orders) AS "Orders",
    sum(order_sum) AS "Order sum",
    sum(carts) / nullif(sum(opens), 0) AS "O->C",
    sum(orders) / nullif(sum(carts), 0) AS "C->O",
    sum(orders) / nullif(sum(opens), 0) AS "O->O",
    sum(ad_spend) AS "Ad spend",
    sum(ad_spend) / nullif(sum(ad_revenue), 0) AS "DRR",
    avg(official_discounted_price) AS "Official avg",
    avg(public_price) AS "Public avg",
    avg(market_median_price) AS "Market median",
    avg(avg_serp_position) AS "SERP position"
FROM analytics.all_sku_control_daily
WHERE {PORTFOLIO_FILTER_WHERE}
GROUP BY cabinet, material, complect, size
ORDER BY sum(orders) DESC, sum(opens) DESC
""",
            "settings": percent_settings("O->C", "C->O", "O->O", "DRR"),
            "layout": (0, 0, 24, 11),
        },
        {
            **common,
            "dashboard": "P3 Segments",
            "name": "Portfolio | Orders by material and cabinet",
            "display": "bar",
            "sql": f"""
SELECT
    material AS "Material",
    cabinet AS "Cabinet",
    sum(orders) AS "Orders"
FROM analytics.all_sku_control_daily
WHERE {PORTFOLIO_FILTER_WHERE}
GROUP BY material, cabinet
ORDER BY sum(orders) DESC
""",
            "settings": {
                "graph.dimensions": ["Material", "Cabinet"],
                "graph.metrics": ["Orders"],
            },
            "layout": (0, 11, 12, 8),
        },
        {
            **common,
            "dashboard": "P3 Segments",
            "name": "Portfolio | Conversion by complect",
            "display": "bar",
            "sql": f"""
SELECT
    complect AS "Complect",
    cabinet AS "Cabinet",
    sum(carts) / nullif(sum(opens), 0) AS "Open to cart",
    sum(orders) / nullif(sum(opens), 0) AS "Open to order"
FROM analytics.all_sku_control_daily
WHERE {PORTFOLIO_FILTER_WHERE}
GROUP BY complect, cabinet
ORDER BY complect, cabinet
""",
            "settings": {
                **{
                    "graph.dimensions": ["Complect", "Cabinet"],
                    "graph.metrics": ["Open to cart", "Open to order"],
                },
                **percent_settings("Open to cart", "Open to order"),
            },
            "layout": (12, 11, 12, 8),
        },
        {
            **common,
            "dashboard": "P3 Segments",
            "name": "Portfolio | Daily orders by complect",
            "display_name": "Portfolio | Orders by complect and period",
            "display": "line",
            "sql": f"""
{comparable_period_ctes("analytics.all_sku_control_daily", PORTFOLIO_FILTER_WHERE)}
SELECT period_start AS "Date", complect AS "Complect", sum(orders) AS "Orders"
FROM comparable
GROUP BY period_start, complect
ORDER BY period_start, complect
""",
            "settings": {
                "graph.dimensions": ["Date", "Complect"],
                "graph.metrics": ["Orders"],
            },
            "layout": (0, 19, 12, 8),
        },
        {
            **common,
            "dashboard": "P3 Segments",
            "name": "Portfolio | Size performance",
            "display": "table",
            "sql": f"""
SELECT
    size AS "Size",
    cabinet AS "Cabinet",
    count(DISTINCT nm_id) AS "SKU",
    sum(opens) AS "Opens",
    sum(orders) AS "Orders",
    sum(orders) / nullif(sum(opens), 0) AS "Open to order",
    sum(order_sum) AS "Order sum",
    avg(effective_public_price) AS "Effective public price",
    avg(market_median_price) AS "Market median"
FROM analytics.all_sku_control_daily
WHERE {PORTFOLIO_FILTER_WHERE}
GROUP BY size, cabinet
ORDER BY sum(orders) DESC
LIMIT 50
""",
            "settings": percent_settings("Open to order"),
            "layout": (12, 19, 12, 8),
        },
        {
            **common,
            "dashboard": "P4 Price SERP Ads",
            "name": "Portfolio | Official price coverage",
            "display": "scalar",
            "sql": portfolio_scalar(
                "count(DISTINCT (cabinet, nm_id)) "
                "FILTER (WHERE official_price_present)::double precision "
                "/ nullif(count(DISTINCT (cabinet, nm_id)), 0)",
                "Official price coverage",
            ),
            "settings": percent_settings("Official price coverage", decimals=1),
            "layout": (0, 0, 6, 3),
        },
        {
            **common,
            "dashboard": "P4 Price SERP Ads",
            "name": "Portfolio | Market data coverage",
            "display": "scalar",
            "sql": portfolio_scalar(
                "count(DISTINCT (cabinet, nm_id)) "
                "FILTER (WHERE market_data_present)::double precision "
                "/ nullif(count(DISTINCT (cabinet, nm_id)), 0)",
                "Market data coverage",
            ),
            "settings": percent_settings("Market data coverage", decimals=1),
            "layout": (6, 0, 6, 3),
        },
        {
            **common,
            "dashboard": "P4 Price SERP Ads",
            "name": "Portfolio | SERP visible coverage",
            "display": "scalar",
            "sql": portfolio_scalar(
                "count(DISTINCT (cabinet, nm_id)) "
                "FILTER (WHERE serp_visible_query_count > 0)::double precision "
                "/ nullif(count(DISTINCT (cabinet, nm_id)), 0)",
                "SERP visible coverage",
            ),
            "settings": percent_settings("SERP visible coverage", decimals=1),
            "layout": (12, 0, 6, 3),
        },
        {
            **common,
            "dashboard": "P4 Price SERP Ads",
            "name": "Portfolio | Top10 coverage",
            "display": "scalar",
            "sql": portfolio_scalar(
                "count(DISTINCT (cabinet, nm_id)) "
                "FILTER (WHERE top10_query_count > 0)::double precision "
                "/ nullif(count(DISTINCT (cabinet, nm_id)), 0)",
                "Top10 coverage",
            ),
            "settings": percent_settings("Top10 coverage", decimals=1),
            "layout": (18, 0, 6, 3),
        },
        {
            **common,
            "dashboard": "P4 Price SERP Ads",
            "name": "Portfolio | Price bands by cabinet",
            "display": "bar",
            "sql": f"""
WITH sku AS (
    SELECT DISTINCT
        cabinet,
        nm_id,
        effective_public_price
            / nullif(market_median_price, 0) - 1 AS price_gap
    FROM analytics.all_sku_control_daily
    WHERE {PORTFOLIO_FILTER_WHERE}
),
banded AS (
    SELECT
        cabinet,
        CASE
            WHEN price_gap <= 0 THEN '1 На уровне/ниже'
            WHEN price_gap <= 0.10 THEN '2 Выше до 10%'
            WHEN price_gap <= 0.30 THEN '3 Выше 10-30%'
            WHEN price_gap <= 0.60 THEN '4 Выше 30-60%'
            ELSE '5 Выше 60%'
        END AS price_band
    FROM sku
    WHERE price_gap IS NOT NULL
)
SELECT price_band AS "Price band", cabinet AS "Cabinet", count(*) AS "SKU"
FROM banded
GROUP BY price_band, cabinet
ORDER BY price_band, cabinet
""",
            "settings": {
                "graph.dimensions": ["Price band", "Cabinet"],
                "graph.metrics": ["SKU"],
            },
            "layout": (0, 3, 12, 8),
        },
        {
            **common,
            "dashboard": "P4 Price SERP Ads",
            "name": "Portfolio | SERP coverage by cabinet",
            "display": "table",
            "sql": f"""
WITH sku AS (
    SELECT DISTINCT
        cabinet,
        nm_id,
        official_price_present,
        market_data_present,
        serp_source_present,
        serp_visible_query_count,
        top10_query_count,
        top50_query_count,
        top100_query_count
    FROM analytics.all_sku_control_daily
    WHERE {PORTFOLIO_FILTER_WHERE}
)
SELECT
    cabinet AS "Cabinet",
    count(*) AS "SKU",
    count(*) FILTER (WHERE official_price_present) AS "Official price",
    count(*) FILTER (WHERE market_data_present) AS "Market data",
    count(*) FILTER (WHERE serp_source_present) AS "SERP source",
    count(*) FILTER (WHERE serp_visible_query_count > 0) AS "Visible",
    count(*) FILTER (WHERE top100_query_count > 0) AS "Top100",
    count(*) FILTER (WHERE top50_query_count > 0) AS "Top50",
    count(*) FILTER (WHERE top10_query_count > 0) AS "Top10"
FROM sku
GROUP BY cabinet
ORDER BY cabinet
""",
            "settings": {},
            "layout": (12, 3, 12, 8),
        },
        {
            **common,
            "dashboard": "P4 Price SERP Ads",
            "name": "Portfolio | Price conversion candidates",
            "display": "table",
            "sql": f"""
SELECT
    cabinet AS "Cabinet",
    nm_id AS "nm_id",
    max(vendor_code) AS "Vendor code",
    max(material) AS "Material",
    max(complect) AS "Complect",
    max(size) AS "Size",
    max(official_discounted_price) AS "Official discounted",
    max(public_price) AS "Public price",
    max(effective_public_price) AS "Effective public price",
    max(price_source) AS "Price source",
    max(market_median_price) AS "Market median",
    max(effective_public_price
        / nullif(market_median_price, 0) - 1) AS "Price gap",
    sum(opens) AS "Opens",
    sum(orders) AS "Orders",
    sum(carts) / nullif(sum(opens), 0) AS "Open to cart",
    sum(orders) / nullif(sum(opens), 0) AS "Open to order",
    max(avg_serp_position) AS "SERP position",
    max(signal) AS "Signal"
FROM analytics.all_sku_control_daily
WHERE {PORTFOLIO_FILTER_WHERE}
GROUP BY cabinet, nm_id
HAVING max(market_median_price) IS NOT NULL
ORDER BY "Price gap" DESC NULLS LAST, sum(opens) DESC
LIMIT 60
""",
            "settings": percent_settings(
                "Price gap",
                "Open to cart",
                "Open to order",
            ),
            "layout": (0, 11, 24, 10),
        },
        {
            **common,
            "dashboard": "P4 Price SERP Ads",
            "name": "Portfolio | Daily ads by cabinet",
            "display_name": "Portfolio | Ads by cabinet and period",
            "display": "line",
            "sql": f"""
{comparable_period_ctes("analytics.all_sku_control_daily", PORTFOLIO_FILTER_WHERE)}
SELECT
    period_start AS "Date",
    cabinet AS "Cabinet",
    sum(ad_spend) AS "Ad spend",
    sum(ad_revenue) AS "Ad revenue"
FROM comparable
GROUP BY period_start, cabinet
ORDER BY period_start, cabinet
""",
            "settings": {
                "graph.dimensions": ["Date", "Cabinet"],
                "graph.metrics": ["Ad spend", "Ad revenue"],
            },
            "layout": (0, 21, 12, 8),
        },
        {
            **common,
            "dashboard": "P4 Price SERP Ads",
            "name": "Portfolio | Ads efficiency by cabinet",
            "display": "table",
            "sql": f"""
SELECT
    cabinet AS "Cabinet",
    sum(ad_views) AS "Ad views",
    sum(ad_clicks) AS "Ad clicks",
    sum(ad_clicks) / nullif(sum(ad_views), 0) AS "CTR",
    sum(ad_spend) AS "Ad spend",
    sum(ad_revenue) AS "Ad revenue",
    sum(ad_orders) AS "Ad orders",
    sum(ad_spend) / nullif(sum(ad_revenue), 0) AS "DRR",
    sum(orders) AS "All orders",
    sum(ad_orders) / nullif(sum(orders), 0) AS "Ad order share"
FROM analytics.all_sku_control_daily
WHERE {PORTFOLIO_FILTER_WHERE}
GROUP BY cabinet
ORDER BY cabinet
""",
            "settings": percent_settings("CTR", "DRR", "Ad order share"),
            "layout": (12, 21, 12, 8),
        },
        {
            "filter_scope": "portfolio",
            "filter_source": "all_price_daily",
            "dashboard": "P4 Price SERP Ads",
            "name": "Portfolio | SERP price vs market by cabinet",
            "display": "line",
            "sql": f"""
{comparable_period_ctes("analytics.all_price_daily", PORTFOLIO_PRICE_FILTER_WHERE)}
,
own_price AS (
    SELECT
        period_start,
        cabinet,
        avg(effective_public_price) AS price
    FROM comparable
    WHERE effective_public_price IS NOT NULL
    GROUP BY period_start, cabinet
),
market_price AS (
    SELECT
        period_start,
        avg(market_avg_price) FILTER (WHERE market_avg_price IS NOT NULL)
            AS market_avg_price,
        percentile_cont(0.5) WITHIN GROUP (ORDER BY market_median_price)
            FILTER (WHERE market_median_price IS NOT NULL)
            AS market_median_price
    FROM comparable
    GROUP BY period_start
),
series AS (
    SELECT
        period_start,
        cabinet || ' — own average SERP price' AS series,
        price
    FROM own_price
    UNION ALL
    SELECT
        period_start,
        'SERP market average price' AS series,
        market_avg_price AS price
    FROM market_price
    UNION ALL
    SELECT
        period_start,
        'SERP market median price' AS series,
        market_median_price AS price
    FROM market_price
)
SELECT
    period_start AS "Date",
    series AS "Series",
    price AS "Price"
FROM series
WHERE price IS NOT NULL
ORDER BY period_start, series
""",
            "settings": {
                "graph.dimensions": ["Date", "Series"],
                "graph.metrics": ["Price"],
            },
            "layout": (0, 48, 24, 8),
        },
        {
            "filter_scope": "portfolio",
            "filter_source": "all_price_daily",
            "dashboard": "P4 Price SERP Ads",
            "name": "Portfolio | Price gap to market by cabinet",
            "display": "line",
            "sql": f"""
{comparable_period_ctes("analytics.all_price_daily", PORTFOLIO_PRICE_FILTER_WHERE + " AND price_gap_to_market IS NOT NULL")}
,
aggregated AS (
    SELECT
        period_start,
        cabinet,
        avg(price_gap_to_market) AS average_gap_to_market_median,
        percentile_cont(0.5) WITHIN GROUP (ORDER BY price_gap_to_market)
            AS median_gap_to_market_median
    FROM comparable
    GROUP BY period_start, cabinet
),
series AS (
    SELECT
        period_start,
        cabinet || ' — average gap to market median' AS series,
        average_gap_to_market_median AS gap
    FROM aggregated
    UNION ALL
    SELECT
        period_start,
        cabinet || ' — median gap to market median' AS series,
        median_gap_to_market_median AS gap
    FROM aggregated
)
SELECT
    period_start AS "Date",
    series AS "Series",
    gap AS "Price gap to market median"
FROM series
WHERE gap IS NOT NULL
ORDER BY period_start, series
""",
            "settings": {
                **{
                    "graph.dimensions": ["Date", "Series"],
                    "graph.metrics": ["Price gap to market median"],
                },
                **percent_settings("Price gap to market median"),
            },
            "layout": (0, 56, 24, 8),
        },
        {
            "filter_scope": "portfolio",
            "filter_source": "all_price_daily",
            "dashboard": "P4 Price SERP Ads",
            "name": "Portfolio | SKU price dynamics drilldown",
            "display": "table",
            "sql": f"""
WITH filtered AS (
    SELECT *
    FROM analytics.all_price_daily
    WHERE {PORTFOLIO_PRICE_FILTER_WHERE}
),
latest AS (
    SELECT max(date) AS date FROM filtered
)
SELECT
    date AS "Date",
    cabinet AS "Cabinet",
    nm_id AS "SKU",
    vendor_code AS "Vendor code",
    brand AS "Brand",
    material AS "Material",
    complect AS "Complect",
    size AS "Size",
    effective_public_price AS "Own SERP public price",
    market_avg_price AS "Market avg",
    market_median_price AS "Market median",
    price_gap_to_market AS "Gap to market median",
    effective_public_price_delta_prev_day AS "Own price DoD",
    market_median_price_delta_prev_day AS "Market median DoD",
    spp_percent / 100.0 AS "Observed SPP",
    signal AS "Signal"
FROM filtered
WHERE date = (SELECT date FROM latest)
ORDER BY abs(price_gap_to_market) DESC NULLS LAST, cabinet, nm_id
LIMIT 150
""",
            "settings": percent_settings("Gap to market median", "Observed SPP"),
            "layout": (0, 64, 24, 10),
        },
        {
            "filter_scope": "portfolio",
            "filter_source": "all_spp_daily",
            "dashboard": "P5 SPP",
            "name": "SPP | Current by cabinet",
            "display": "table",
            "sql": f"""
WITH filtered AS (
    SELECT *
    FROM analytics.all_spp_daily
    WHERE {PORTFOLIO_SPP_FILTER_WHERE}
),
latest AS (
    SELECT max(date) AS date FROM filtered
)
SELECT
    cabinet AS "Cabinet",
    count(DISTINCT nm_id) AS "SKU with SPP",
    avg(spp_percent) / 100.0 AS "Average SPP",
    percentile_cont(0.5) WITHIN GROUP (ORDER BY spp_percent) / 100.0
        AS "Median SPP",
    min(spp_percent) / 100.0 AS "Min SPP",
    max(spp_percent) / 100.0 AS "Max SPP",
    avg(spp_delta_prev_day) AS "Average DoD, pp"
FROM filtered
WHERE date = (SELECT date FROM latest)
  AND spp_percent IS NOT NULL
GROUP BY cabinet
ORDER BY cabinet
""",
            "settings": percent_settings(
                "Average SPP", "Median SPP", "Min SPP", "Max SPP"
            ),
            "layout": (0, 0, 12, 6),
        },
        {
            "filter_scope": "portfolio",
            "filter_source": "all_spp_daily",
            "dashboard": "P5 SPP",
            "name": "SPP | Public price impact by cabinet",
            "display": "table",
            "sql": f"""
WITH filtered AS (
    SELECT *
    FROM analytics.all_spp_daily
    WHERE {PORTFOLIO_SPP_FILTER_WHERE}
),
latest AS (
    SELECT max(date) AS date FROM filtered
)
SELECT
    cabinet AS "Cabinet",
    count(DISTINCT nm_id) FILTER (WHERE public_price IS NOT NULL)
        AS "SKU with public price",
    avg(official_discounted_price) AS "Average seller price",
    avg(public_price) AS "Average public price",
    1 - avg(public_price) / nullif(avg(official_discounted_price), 0)
        AS "Average public discount",
    avg(public_price_delta_prev_day) AS "Public price DoD",
    avg(spp_percent) / 100.0 AS "Average SPP"
FROM filtered
WHERE date = (SELECT date FROM latest)
GROUP BY cabinet
ORDER BY cabinet
""",
            "settings": percent_settings(
                "Average public discount", "Average SPP"
            ),
            "layout": (12, 0, 12, 6),
        },
        {
            "filter_scope": "portfolio",
            "filter_source": "all_spp_daily",
            "dashboard": "P5 SPP",
            "name": "Portfolio | SPP dynamics by cabinet",
            "display": "line",
            "sql": f"""
{comparable_period_ctes("analytics.all_spp_daily", PORTFOLIO_SPP_FILTER_WHERE + " AND spp_percent IS NOT NULL")}
SELECT
    period_start AS "Date",
    cabinet AS "Cabinet",
    avg(spp_percent) / 100.0 AS "Average SPP"
FROM comparable
GROUP BY period_start, cabinet
ORDER BY period_start, cabinet
""",
            "settings": {
                **{
                    "graph.dimensions": ["Date", "Cabinet"],
                    "graph.metrics": ["Average SPP"],
                },
                **percent_settings("Average SPP"),
            },
            "layout": (0, 6, 24, 8),
        },
        {
            "filter_scope": "portfolio",
            "filter_source": "all_spp_daily",
            "dashboard": "P5 SPP",
            "name": "Portfolio | SPP SKU control",
            "display": "table",
            "sql": f"""
WITH filtered AS (
    SELECT *
    FROM analytics.all_spp_daily
    WHERE {PORTFOLIO_SPP_FILTER_WHERE}
),
latest AS (
    SELECT max(date) AS date FROM filtered
)
SELECT
    cabinet AS "Cabinet",
    nm_id AS "nm_id",
    vendor_code AS "Vendor code",
    material AS "Material",
    complect AS "Complect",
    size AS "Size",
    official_discounted_price AS "Official discounted",
    public_price AS "Own public SERP price",
    spp_percent / 100.0 AS "SPP",
    spp_delta_prev_day AS "SPP DoD, pp",
    public_price_delta_prev_day AS "Public price DoD",
    signal AS "Signal"
FROM filtered
WHERE date = (SELECT date FROM latest)
ORDER BY cabinet, spp_percent DESC NULLS LAST, nm_id
""",
            "settings": percent_settings("SPP"),
            "layout": (0, 14, 24, 10),
        },
    ]


def third_insight_card_definitions() -> list[dict[str, Any]]:
    return [
        {
            "dashboard": "02 Funnel Health",
            "name": "Funnel | Estimated missed orders",
            "display": "table",
            "sql": f"""
WITH filtered AS (
    SELECT *
    FROM analytics.all_sku_control_daily
    WHERE {THIRD_ALL_FILTER_WHERE}
),
period_sku AS (
    SELECT
        nm_id,
        max(vendor_code) AS vendor_code,
        max(title) AS title,
        max(material) AS material,
        max(complect) AS complect,
        max(size) AS size,
        sum(opens) AS opens,
        sum(carts) AS carts,
        sum(orders) AS orders
    FROM filtered
    GROUP BY nm_id
)
SELECT
    p.nm_id AS "SKU",
    p.vendor_code AS "Vendor code",
    p.title AS "Title",
    p.opens AS "Opens",
    p.carts / nullif(p.opens, 0) AS "O→C",
    e.peer_open_to_cart AS "Peer O→C",
    p.orders / nullif(p.carts, 0) AS "C→O",
    e.peer_cart_to_order AS "Peer C→O",
    p.orders / nullif(p.opens, 0) AS "O→O",
    e.peer_open_to_order AS "Peer O→O",
    greatest(p.opens * e.peer_open_to_order - p.orders, 0)
        AS "Estimated missed orders",
    CASE
        WHEN p.opens >= 20
            AND p.carts / nullif(p.opens, 0) < e.peer_open_to_cart * 0.75
        THEN 'Карточка / open→cart'
        WHEN p.carts >= 5
            AND p.orders / nullif(p.carts, 0) < e.peer_cart_to_order * 0.75
        THEN 'Оформление / cart→order'
        ELSE 'Смешанная потеря'
    END AS "Root stage"
FROM period_sku p
JOIN analytics.all_sku_extended e
    ON e.cabinet = 'Кабинет 3' AND e.nm_id = p.nm_id
WHERE p.opens >= 20
  AND e.peer_open_to_order IS NOT NULL
  AND p.orders / nullif(p.opens, 0) < e.peer_open_to_order * 0.75
ORDER BY "Estimated missed orders" DESC
LIMIT 30
""",
            "settings": percent_settings(
                "O→C", "Peer O→C", "C→O", "Peer C→O", "O→O", "Peer O→O"
            ),
            "filter_source": "all_sku_control_daily",
            "layout": (0, 16, 24, 10),
        },
        {
            "dashboard": "03 Cabinet Comparison",
            "name": "Cabinets | Traffic and ad productivity",
            "display": "table",
            "uses_granularity": True,
            "sql": f"""
{comparable_period_ctes("analytics.all_sku_control_daily", CROSS_CABINET_FILTER_WHERE)}
SELECT
    period_start AS "Период",
    cabinet AS "Cabinet",
    sum(order_sum) / nullif(sum(opens), 0) * 100 AS "Revenue / 100 opens",
    sum(order_sum) / nullif(sum(orders), 0) AS "AOV",
    sum(wishlist) / nullif(sum(opens), 0) * 100 AS "Wishlist / 100 opens",
    sum(ad_clicks) / nullif(sum(ad_views), 0) AS "CTR",
    sum(ad_spend) / nullif(sum(ad_clicks), 0) AS "CPC",
    sum(ad_spend) / nullif(sum(ad_orders), 0) AS "CPO",
    sum(ad_orders) / nullif(sum(orders), 0) AS "Ad order share",
    sum(ad_spend) / nullif(sum(ad_revenue), 0) AS "DRR"
FROM comparable
GROUP BY period_start, cabinet
ORDER BY period_start DESC, cabinet
""",
            "settings": percent_settings("CTR", "Ad order share", "DRR"),
            "filter_source": "all_sku_control_daily",
            "layout": (0, 21, 24, 7),
        },
        {
            "dashboard": "03 Cabinet Comparison",
            "name": "Cabinets | Traffic and ad productivity detail",
            "display_name": "Кабинет 3 | Детализация трафика и рекламы до SKU",
            "display": "table",
            "uses_granularity": True,
            "sql": traffic_productivity_detail_sql(THIRD_ALL_FILTER_WHERE),
            "settings": percent_settings("CTR", "Ad order share", "DRR"),
            "filter_source": "all_sku_control_daily",
            "layout": (0, 28, 24, 11),
        },
        {
            "dashboard": "04 SKU Cockpit",
            "name": "SKU | Dead stock without orders",
            "display": "table",
            "sql": f"""
WITH filtered AS (
    SELECT *
    FROM analytics.all_sku_control_daily
    WHERE {THIRD_ALL_FILTER_WHERE}
),
period_sku AS (
    SELECT
        nm_id,
        max(vendor_code) AS vendor_code,
        max(title) AS title,
        sum(opens) AS opens,
        sum(orders) AS orders,
        sum(ad_spend) AS ad_spend
    FROM filtered
    GROUP BY nm_id
),
latest AS (
    SELECT DISTINCT ON (nm_id) nm_id, date, stock
    FROM filtered
    ORDER BY nm_id, date DESC
)
SELECT
    p.nm_id AS "SKU",
    p.vendor_code AS "Vendor code",
    p.title AS "Title",
    l.stock AS "Latest stock",
    p.opens AS "Opens",
    p.orders AS "Orders",
    p.ad_spend AS "Ad spend",
    e.avg_serp_position AS "SERP avg pos",
    e.content_score AS "Content score"
FROM period_sku p
JOIN latest l USING (nm_id)
JOIN analytics.all_sku_extended e
    ON e.cabinet = 'Кабинет 3' AND e.nm_id = p.nm_id
WHERE l.stock > 0 AND p.orders = 0
ORDER BY l.stock DESC, p.ad_spend DESC
LIMIT 50
""",
            "settings": {},
            "filter_source": "all_sku_control_daily",
            "layout": (0, 24, 12, 9),
        },
        {
            "dashboard": "04 SKU Cockpit",
            "name": "SKU | Card content health",
            "display": "table",
            "sql": f"""
WITH selected AS (
    SELECT DISTINCT nm_id
    FROM analytics.sku_daily
    WHERE {SKU_FILTER_WHERE}
)
SELECT
    e.nm_id AS "SKU",
    e.vendor_code AS "Vendor code",
    e.title AS "Title",
    e.content_score AS "Content score",
    e.photos_count AS "Photos",
    e.description_len AS "Description chars",
    e.characteristics_count AS "Characteristics",
    e.review_rating AS "Rating",
    e.content_feedbacks AS "Feedbacks",
    e.content_signal AS "Content signal"
FROM selected s
JOIN analytics.all_sku_extended e
    ON e.cabinet = 'Кабинет 3' AND e.nm_id = s.nm_id
WHERE NOT coalesce(e.content_present, false)
   OR coalesce(e.content_score, 0) < 85
ORDER BY e.content_present, e.content_score NULLS FIRST, e.content_feedbacks
LIMIT 50
""",
            "settings": {},
            "filter_source": "sku_daily",
            "layout": (12, 24, 12, 9),
        },
        {
            "dashboard": "04 SKU Cockpit",
            "name": "Economics | Margin guard cabinet 3",
            "display": "table",
            "sql": f"""
WITH filtered AS (
    SELECT *
    FROM analytics.all_sku_control_daily
    WHERE {THIRD_ALL_FILTER_WHERE}
),
period_sku AS (
    SELECT
        nm_id,
        sum(orders) AS orders,
        sum(order_sum) AS order_sum,
        sum(ad_spend) AS ad_spend,
        sum(ad_revenue) AS ad_revenue
    FROM filtered
    GROUP BY nm_id
)
SELECT
    e.nm_id AS "SKU",
    e.vendor_code AS "Vendor code",
    e.cost_price AS "Cost",
    e.seller_discounted_price AS "Seller price",
    e.public_price AS "Public SERP price",
    e.fbs_profit_per_sale AS "FBS profit / sale",
    e.fbs_margin AS "FBS margin",
    e.fbs_break_even_drr AS "Break-even DRR",
    p.ad_spend / nullif(p.ad_revenue, 0) AS "Period DRR",
    p.orders AS "Orders"
FROM period_sku p
JOIN analytics.all_sku_extended e
    ON e.cabinet = 'Кабинет 3' AND e.nm_id = p.nm_id
WHERE e.cost_quality = 'valid'
ORDER BY e.fbs_margin, p.orders DESC
LIMIT 50
""",
            "settings": percent_settings(
                "FBS margin", "Break-even DRR", "Period DRR"
            ),
            "filter_source": "all_sku_control_daily",
            "layout": (0, 33, 12, 9),
        },
        {
            "dashboard": "04 SKU Cockpit",
            "name": "Ads | SKU diagnostics cabinet 3",
            "display": "table",
            "sql": f"""
WITH filtered AS (
    SELECT *
    FROM analytics.all_sku_control_daily
    WHERE {THIRD_ALL_FILTER_WHERE}
),
period_sku AS (
    SELECT
        nm_id,
        max(vendor_code) AS vendor_code,
        max(title) AS title,
        sum(orders) AS orders,
        sum(ad_views) AS ad_views,
        sum(ad_clicks) AS ad_clicks,
        sum(ad_spend) AS ad_spend,
        sum(ad_orders) AS ad_orders,
        sum(ad_revenue) AS ad_revenue
    FROM filtered
    GROUP BY nm_id
)
SELECT
    nm_id AS "SKU",
    vendor_code AS "Vendor code",
    title AS "Title",
    ad_spend AS "Ad spend",
    ad_clicks / nullif(ad_views, 0) AS "CTR",
    ad_spend / nullif(ad_clicks, 0) AS "CPC",
    ad_spend / nullif(ad_orders, 0) AS "CPO",
    ad_orders / nullif(ad_clicks, 0) AS "Click→ad order",
    ad_spend / nullif(ad_revenue, 0) AS "DRR",
    ad_orders / nullif(orders, 0) AS "Ad order share",
    CASE
        WHEN ad_spend >= 100 AND ad_orders = 0 THEN 'Стоп-потери: расход без ad-заказов'
        WHEN ad_views >= 1000 AND ad_clicks / nullif(ad_views, 0) < 0.02
            THEN 'Слабый CTR: запрос / креатив'
        WHEN ad_clicks >= 20 AND ad_orders / nullif(ad_clicks, 0) < 0.03
            THEN 'Слабая post-click конверсия'
        WHEN ad_spend / nullif(ad_revenue, 0) > 0.20 THEN 'ДРР выше 20%'
        ELSE 'Контроль'
    END AS "Ad diagnosis"
FROM period_sku
WHERE ad_spend > 0
ORDER BY
    CASE WHEN ad_spend >= 100 AND ad_orders = 0 THEN 0 ELSE 1 END,
    ad_spend DESC
LIMIT 50
""",
            "settings": percent_settings(
                "CTR", "Click→ad order", "DRR", "Ad order share"
            ),
            "filter_source": "all_sku_control_daily",
            "layout": (12, 33, 12, 9),
        },
        {
            "dashboard": "07 SERP & Ads",
            "name": "SERP | Query movers DoD",
            "display": "table",
            "sql": f"""
WITH filtered AS (
    SELECT *
    FROM analytics.all_serp_query_movers
    WHERE {THIRD_SERP_FILTER_WHERE}
),
latest AS (
    SELECT max(date) AS date FROM filtered
)
SELECT
    nm_id AS "SKU",
    vendor_code AS "Vendor code",
    query AS "Query",
    query_frequency AS "Frequency",
    previous_effective_position AS "Previous pos",
    effective_position AS "Current pos",
    position_improvement AS "Change (+ = growth)",
    presence_rate AS "Run presence",
    movement_signal AS "Movement"
FROM filtered
WHERE date = (SELECT date FROM latest)
  AND previous_effective_position IS NOT NULL
  AND (
      abs(position_improvement) >= 10
      OR movement_signal IN ('Появился в выдаче', 'Пропал из выдачи')
  )
ORDER BY query_frequency DESC NULLS LAST, abs(position_improvement) DESC
LIMIT 50
""",
            "settings": percent_settings("Run presence"),
            "filter_source": "all_serp_query_movers",
            "layout": (0, 25, 12, 10),
        },
        {
            "dashboard": "07 SERP & Ads",
            "name": "SERP | Attack zone opportunities",
            "display": "table",
            "sql": f"""
WITH filtered AS (
    SELECT *
    FROM analytics.all_serp_query_movers
    WHERE {THIRD_SERP_FILTER_WHERE}
),
latest AS (
    SELECT max(date) AS date FROM filtered
)
SELECT
    nm_id AS "SKU",
    vendor_code AS "Vendor code",
    query AS "Query",
    query_frequency AS "Frequency",
    avg_position AS "Avg position",
    best_position AS "Best position",
    presence_rate AS "Run presence",
    opportunity_score AS "Market opportunity",
    ad_share_top20 AS "Top20 ad share",
    median_feedbacks_top20 AS "Top20 median feedbacks",
    query_recommended_action AS "Query action"
FROM filtered
WHERE date = (SELECT date FROM latest)
  AND avg_position > 10
  AND avg_position <= 200
  AND coalesce(query_frequency, 0) > 0
ORDER BY query_frequency DESC, avg_position
LIMIT 50
""",
            "settings": percent_settings("Run presence", "Top20 ad share"),
            "filter_source": "all_serp_query_movers",
            "layout": (12, 25, 12, 10),
        },
    ]


def portfolio_insight_card_definitions() -> list[dict[str, Any]]:
    common = {
        "filter_scope": "portfolio",
        "filter_source": "all_sku_control_daily",
    }
    serp_common = {
        "filter_scope": "portfolio",
        "filter_source": "all_serp_query_movers",
    }
    return [
        {
            **common,
            "dashboard": "P1 Portfolio Pulse",
            "name": "Portfolio | Traffic and ad productivity",
            "display": "table",
            "uses_granularity": True,
            "sql": f"""
{comparable_period_ctes("analytics.all_sku_control_daily", KPI_PORTFOLIO_FILTER_WHERE)}
SELECT
    period_start AS "Период",
    cabinet AS "Cabinet",
    sum(order_sum) / nullif(sum(opens), 0) * 100 AS "Revenue / 100 opens",
    sum(order_sum) / nullif(sum(orders), 0) AS "AOV",
    sum(wishlist) / nullif(sum(opens), 0) * 100 AS "Wishlist / 100 opens",
    sum(ad_clicks) / nullif(sum(ad_views), 0) AS "CTR",
    sum(ad_spend) / nullif(sum(ad_clicks), 0) AS "CPC",
    sum(ad_spend) / nullif(sum(ad_orders), 0) AS "CPO",
    sum(ad_orders) / nullif(sum(orders), 0) AS "Ad order share",
    sum(ad_spend) / nullif(sum(ad_revenue), 0) AS "DRR"
FROM comparable
GROUP BY period_start, cabinet
ORDER BY period_start DESC, cabinet
""",
            "settings": percent_settings("CTR", "Ad order share", "DRR"),
            "layout": (0, 30, 24, 7),
        },
        {
            **common,
            "dashboard": "P1 Portfolio Pulse",
            "name": "Portfolio | Traffic and ad productivity detail",
            "display_name": "Портфель | Детализация трафика и рекламы до SKU",
            "display": "table",
            "uses_granularity": True,
            "sql": traffic_productivity_detail_sql(KPI_PORTFOLIO_FILTER_WHERE),
            "settings": percent_settings("CTR", "Ad order share", "DRR"),
            "layout": (0, 37, 24, 11),
        },
        {
            **common,
            "dashboard": "P2 All Products",
            "name": "Portfolio | Dead stock without orders",
            "display": "table",
            "sql": f"""
WITH filtered AS (
    SELECT *
    FROM analytics.all_sku_control_daily
    WHERE {PORTFOLIO_FILTER_WHERE}
),
period_sku AS (
    SELECT
        cabinet,
        nm_id,
        max(vendor_code) AS vendor_code,
        max(title) AS title,
        sum(opens) AS opens,
        sum(orders) AS orders,
        sum(ad_spend) AS ad_spend
    FROM filtered
    GROUP BY cabinet, nm_id
),
latest AS (
    SELECT DISTINCT ON (cabinet, nm_id) cabinet, nm_id, stock
    FROM filtered
    ORDER BY cabinet, nm_id, date DESC
)
SELECT
    p.cabinet AS "Cabinet",
    p.nm_id AS "SKU",
    p.vendor_code AS "Vendor code",
    p.title AS "Title",
    l.stock AS "Latest stock",
    p.opens AS "Opens",
    p.orders AS "Orders",
    p.ad_spend AS "Ad spend",
    e.content_score AS "Content score"
FROM period_sku p
JOIN latest l USING (cabinet, nm_id)
JOIN analytics.all_sku_extended e USING (cabinet, nm_id)
WHERE l.stock > 0 AND p.orders = 0
ORDER BY l.stock DESC, p.ad_spend DESC
LIMIT 100
""",
            "settings": {},
            "layout": (0, 30, 12, 9),
        },
        {
            **common,
            "dashboard": "P2 All Products",
            "name": "Portfolio | Card content health",
            "display": "table",
            "sql": f"""
WITH selected AS (
    SELECT DISTINCT cabinet, nm_id
    FROM analytics.all_sku_control_daily
    WHERE {PORTFOLIO_FILTER_WHERE}
)
SELECT
    e.cabinet AS "Cabinet",
    e.nm_id AS "SKU",
    e.vendor_code AS "Vendor code",
    e.content_score AS "Content score",
    e.photos_count AS "Photos",
    e.description_len AS "Description chars",
    e.characteristics_count AS "Characteristics",
    e.review_rating AS "Rating",
    e.content_feedbacks AS "Feedbacks",
    e.content_signal AS "Content signal"
FROM selected s
JOIN analytics.all_sku_extended e USING (cabinet, nm_id)
WHERE NOT coalesce(e.content_present, false)
   OR coalesce(e.content_score, 0) < 85
ORDER BY e.content_present, e.content_score NULLS FIRST, e.content_feedbacks
LIMIT 100
""",
            "settings": {},
            "layout": (12, 30, 12, 9),
        },
        {
            **common,
            "dashboard": "P2 All Products",
            "name": "Portfolio | Margin guard valid costs",
            "display": "table",
            "sql": f"""
WITH filtered AS (
    SELECT *
    FROM analytics.all_sku_control_daily
    WHERE {PORTFOLIO_FILTER_WHERE}
),
period_sku AS (
    SELECT
        cabinet,
        nm_id,
        sum(orders) AS orders,
        sum(ad_spend) AS ad_spend,
        sum(ad_revenue) AS ad_revenue
    FROM filtered
    GROUP BY cabinet, nm_id
)
SELECT
    e.cabinet AS "Cabinet",
    e.nm_id AS "SKU",
    e.vendor_code AS "Vendor code",
    e.cost_price AS "Cost",
    e.seller_discounted_price AS "Seller price",
    e.public_price AS "Public SERP price",
    e.fbs_profit_per_sale AS "FBS profit / sale",
    e.fbs_margin AS "FBS margin",
    e.fbs_break_even_drr AS "Break-even DRR",
    p.ad_spend / nullif(p.ad_revenue, 0) AS "Period DRR",
    p.orders AS "Orders"
FROM period_sku p
JOIN analytics.all_sku_extended e USING (cabinet, nm_id)
WHERE e.cost_quality = 'valid'
ORDER BY e.fbs_margin, p.orders DESC
LIMIT 100
""",
            "settings": percent_settings(
                "FBS margin", "Break-even DRR", "Period DRR"
            ),
            "layout": (0, 39, 12, 9),
        },
        {
            **common,
            "dashboard": "P2 All Products",
            "name": "Portfolio | Ads SKU diagnostics",
            "display": "table",
            "sql": f"""
WITH filtered AS (
    SELECT *
    FROM analytics.all_sku_control_daily
    WHERE {PORTFOLIO_FILTER_WHERE}
),
period_sku AS (
    SELECT
        cabinet,
        nm_id,
        max(vendor_code) AS vendor_code,
        sum(orders) AS orders,
        sum(ad_views) AS ad_views,
        sum(ad_clicks) AS ad_clicks,
        sum(ad_spend) AS ad_spend,
        sum(ad_orders) AS ad_orders,
        sum(ad_revenue) AS ad_revenue
    FROM filtered
    GROUP BY cabinet, nm_id
)
SELECT
    cabinet AS "Cabinet",
    nm_id AS "SKU",
    vendor_code AS "Vendor code",
    ad_spend AS "Ad spend",
    ad_clicks / nullif(ad_views, 0) AS "CTR",
    ad_spend / nullif(ad_clicks, 0) AS "CPC",
    ad_spend / nullif(ad_orders, 0) AS "CPO",
    ad_orders / nullif(ad_clicks, 0) AS "Click→ad order",
    ad_spend / nullif(ad_revenue, 0) AS "DRR",
    ad_orders / nullif(orders, 0) AS "Ad order share",
    CASE
        WHEN ad_spend >= 100 AND ad_orders = 0 THEN 'Стоп-потери: расход без ad-заказов'
        WHEN ad_views >= 1000 AND ad_clicks / nullif(ad_views, 0) < 0.02
            THEN 'Слабый CTR: запрос / креатив'
        WHEN ad_clicks >= 20 AND ad_orders / nullif(ad_clicks, 0) < 0.03
            THEN 'Слабая post-click конверсия'
        WHEN ad_spend / nullif(ad_revenue, 0) > 0.20 THEN 'ДРР выше 20%'
        ELSE 'Контроль'
    END AS "Ad diagnosis"
FROM period_sku
WHERE ad_spend > 0
ORDER BY
    CASE WHEN ad_spend >= 100 AND ad_orders = 0 THEN 0 ELSE 1 END,
    ad_spend DESC
LIMIT 100
""",
            "settings": percent_settings(
                "CTR", "Click→ad order", "DRR", "Ad order share"
            ),
            "layout": (12, 39, 12, 9),
        },
        {
            **serp_common,
            "dashboard": "P4 Price SERP Ads",
            "name": "Portfolio | SERP query movers DoD",
            "display": "table",
            "sql": f"""
WITH filtered AS (
    SELECT *
    FROM analytics.all_serp_query_movers
    WHERE {PORTFOLIO_SERP_FILTER_WHERE}
),
latest AS (
    SELECT max(date) AS date FROM filtered
)
SELECT
    cabinet AS "Cabinet",
    nm_id AS "SKU",
    vendor_code AS "Vendor code",
    query AS "Query",
    query_frequency AS "Frequency",
    previous_effective_position AS "Previous pos",
    effective_position AS "Current pos",
    position_improvement AS "Change (+ = growth)",
    presence_rate AS "Run presence",
    movement_signal AS "Movement"
FROM filtered
WHERE date = (SELECT date FROM latest)
  AND previous_effective_position IS NOT NULL
  AND (
      abs(position_improvement) >= 10
      OR movement_signal IN ('Появился в выдаче', 'Пропал из выдачи')
  )
ORDER BY query_frequency DESC NULLS LAST, abs(position_improvement) DESC
LIMIT 100
""",
            "settings": percent_settings("Run presence"),
            "layout": (0, 38, 12, 10),
        },
        {
            **serp_common,
            "dashboard": "P4 Price SERP Ads",
            "name": "Portfolio | SERP attack opportunities",
            "display": "table",
            "sql": f"""
WITH filtered AS (
    SELECT *
    FROM analytics.all_serp_query_movers
    WHERE {PORTFOLIO_SERP_FILTER_WHERE}
),
latest AS (
    SELECT max(date) AS date FROM filtered
)
SELECT
    cabinet AS "Cabinet",
    nm_id AS "SKU",
    vendor_code AS "Vendor code",
    query AS "Query",
    query_frequency AS "Frequency",
    avg_position AS "Avg position",
    best_position AS "Best position",
    presence_rate AS "Run presence",
    opportunity_score AS "Market opportunity",
    ad_share_top20 AS "Top20 ad share",
    median_feedbacks_top20 AS "Top20 median feedbacks",
    query_recommended_action AS "Query action"
FROM filtered
WHERE date = (SELECT date FROM latest)
  AND avg_position > 10
  AND avg_position <= 200
  AND coalesce(query_frequency, 0) > 0
ORDER BY query_frequency DESC, avg_position
LIMIT 100
""",
            "settings": percent_settings("Run presence", "Top20 ad share"),
            "layout": (12, 38, 12, 10),
        },
    ]


def funnel_trend_card_definitions(
    *,
    dashboard: str,
    name_prefix: str,
    display_prefix: str,
    where: str,
    portfolio: bool,
) -> list[dict[str, Any]]:
    cabinet_select = ', cabinet AS "Кабинет"' if portfolio else ""
    cabinet_group = ", cabinet" if portfolio else ""
    dimensions = ["Date", "Кабинет"] if portfolio else ["Date"]
    common: dict[str, Any] = {
        "dashboard": dashboard,
        "display": "line",
        "uses_granularity": True,
        "filter_source": "all_sku_control_daily",
    }
    if portfolio:
        common["filter_scope"] = "portfolio"

    metrics = [
        (
            "Funnel opens trend",
            f"{display_prefix} | 1. Трафик (opens)",
            "sum(opens)",
            "Opens",
            False,
            (0, 8, 12, 7),
        ),
        (
            "Funnel open cart trend",
            f"{display_prefix} | 2. Конверсия open→cart",
            "sum(carts) / nullif(sum(opens), 0)",
            "Open→cart",
            True,
            (12, 8, 12, 7),
        ),
        (
            "Funnel cart order trend",
            f"{display_prefix} | 3. Конверсия cart→order",
            "sum(orders) / nullif(sum(carts), 0)",
            "Cart→order",
            True,
            (0, 15, 12, 7),
        ),
        (
            "Funnel orders trend",
            f"{display_prefix} | 4. Заказы",
            "sum(orders)",
            "Orders",
            False,
            (12, 15, 12, 7),
        ),
    ]
    definitions: list[dict[str, Any]] = []
    for internal_name, display_name, expression, alias, is_percent, layout in metrics:
        settings = (
            percent_settings(alias, decimals=1)
            if is_percent
            else number_settings(alias, decimals=0)
        )
        settings.update(
            {
                "graph.dimensions": dimensions,
                "graph.metrics": [alias],
            }
        )
        definitions.append(
            {
                **common,
                "name": f"{name_prefix} | {internal_name}",
                "display_name": display_name,
                "sql": f"""
{comparable_period_ctes("analytics.all_sku_control_daily", where)}
SELECT
    period_start AS "Date"{cabinet_select},
    {expression} AS "{alias}"
FROM comparable
GROUP BY period_start{cabinet_group}
ORDER BY period_start{cabinet_group}
""",
                "settings": settings,
                "layout": layout,
            }
        )
    return definitions


def orders_driver_sku_detail_sql(where: str) -> str:
    """SKU-level explanation behind the aggregate orders-driver bridge."""
    return f"""
{comparable_period_ctes("analytics.all_sku_control_daily", where)},
period_sku AS (
    SELECT
        period_start,
        cabinet,
        nm_id,
        max(vendor_code) AS vendor_code,
        max(brand) AS brand,
        max(title) AS title,
        sum(opens)::numeric AS opens,
        sum(carts)::numeric AS carts,
        sum(orders)::numeric AS orders
    FROM comparable
    GROUP BY period_start, cabinet, nm_id
),
periods AS (
    SELECT
        period_start,
        dense_rank() OVER (ORDER BY period_start DESC) AS period_rank
    FROM (SELECT DISTINCT period_start FROM period_sku) AS available
),
ranked AS (
    SELECT sku.*, periods.period_rank
    FROM period_sku AS sku
    JOIN periods USING (period_start)
    WHERE periods.period_rank <= 2
),
bounds AS (
    SELECT
        max(period_start) FILTER (WHERE period_rank = 2) AS previous_period,
        max(period_start) FILTER (WHERE period_rank = 1) AS current_period
    FROM periods
    WHERE period_rank <= 2
),
pivoted AS (
    SELECT
        cabinet,
        nm_id,
        max(vendor_code) AS vendor_code,
        max(brand) AS brand,
        max(title) AS title,
        coalesce(max(opens) FILTER (WHERE period_rank = 2), 0) AS previous_opens,
        coalesce(max(carts) FILTER (WHERE period_rank = 2), 0) AS previous_carts,
        coalesce(max(orders) FILTER (WHERE period_rank = 2), 0) AS previous_orders,
        coalesce(max(opens) FILTER (WHERE period_rank = 1), 0) AS current_opens,
        coalesce(max(carts) FILTER (WHERE period_rank = 1), 0) AS current_carts,
        coalesce(max(orders) FILTER (WHERE period_rank = 1), 0) AS current_orders
    FROM ranked
    GROUP BY cabinet, nm_id
),
base_effects AS (
    SELECT
        p.*,
        b.previous_period,
        b.current_period,
        coalesce(
            (current_opens - previous_opens)
                * previous_orders / nullif(previous_opens, 0),
            0
        ) AS traffic_effect,
        coalesce(
            current_opens
                * (
                    current_carts / nullif(current_opens, 0)
                    - previous_carts / nullif(previous_opens, 0)
                )
                * previous_orders / nullif(previous_carts, 0),
            0
        ) AS open_cart_effect
    FROM pivoted AS p
    CROSS JOIN bounds AS b
    WHERE b.previous_period IS NOT NULL
      AND b.current_period IS NOT NULL
),
effects AS (
    SELECT
        *,
        current_orders - previous_orders
            - traffic_effect - open_cart_effect AS cart_order_effect
    FROM base_effects
)
SELECT
    previous_period AS "Предыдущий период",
    current_period AS "Текущий период",
    cabinet AS "Кабинет",
    vendor_code AS "Vendor code",
    brand AS "Brand",
    nm_id AS "nm_id",
    title AS "Товар",
    previous_opens AS "Opens пред.",
    current_opens AS "Opens тек.",
    current_opens - previous_opens AS "Δ Opens",
    previous_carts / nullif(previous_opens, 0) AS "O→C пред.",
    current_carts / nullif(current_opens, 0) AS "O→C тек.",
    current_carts / nullif(current_opens, 0)
        - previous_carts / nullif(previous_opens, 0) AS "Δ O→C, п.п.",
    previous_orders / nullif(previous_carts, 0) AS "C→O пред.",
    current_orders / nullif(current_carts, 0) AS "C→O тек.",
    current_orders / nullif(current_carts, 0)
        - previous_orders / nullif(previous_carts, 0) AS "Δ C→O, п.п.",
    previous_orders AS "Orders пред.",
    current_orders AS "Orders тек.",
    current_orders - previous_orders AS "Δ Orders",
    traffic_effect AS "Вклад трафика",
    open_cart_effect AS "Вклад open→cart",
    cart_order_effect AS "Вклад cart→order"
FROM effects
ORDER BY abs(current_orders - previous_orders) DESC,
         abs(traffic_effect) + abs(open_cart_effect) + abs(cart_order_effect) DESC
LIMIT 200
""".strip()


def third_growth_card_definitions() -> list[dict[str, Any]]:
    definitions = [
        {
            "dashboard": "08 Growth Control",
            "name": "Growth | Orders driver bridge 3",
            "display_name": "Рост | Почему изменились заказы",
            "display": "bar",
            "uses_granularity": True,
            "sql": f"""
{comparable_period_ctes("analytics.all_sku_control_daily", THIRD_ALL_FILTER_WHERE)},
period_totals AS (
    SELECT
        period_start,
        sum(opens)::numeric AS opens,
        sum(carts)::numeric AS carts,
        sum(orders)::numeric AS orders
    FROM comparable
    GROUP BY period_start
),
ranked AS (
    SELECT
        *,
        dense_rank() OVER (ORDER BY period_start DESC) AS period_rank
    FROM period_totals
),
pivoted AS (
    SELECT
        max(opens) FILTER (WHERE period_rank = 2) AS previous_opens,
        max(carts) FILTER (WHERE period_rank = 2) AS previous_carts,
        max(orders) FILTER (WHERE period_rank = 2) AS previous_orders,
        max(opens) FILTER (WHERE period_rank = 1) AS current_opens,
        max(carts) FILTER (WHERE period_rank = 1) AS current_carts,
        max(orders) FILTER (WHERE period_rank = 1) AS current_orders
    FROM ranked
    WHERE period_rank <= 2
),
base_effects AS (
    SELECT
        *,
        coalesce(
            (current_opens - previous_opens)
                * previous_orders / nullif(previous_opens, 0),
            0
        ) AS traffic_effect,
        coalesce(
            current_opens
                * (
                    current_carts / nullif(current_opens, 0)
                    - previous_carts / nullif(previous_opens, 0)
                )
                * previous_orders / nullif(previous_carts, 0),
            0
        ) AS open_cart_effect
    FROM pivoted
),
effects AS (
    SELECT
        *,
        current_orders - previous_orders
            - traffic_effect - open_cart_effect AS cart_order_effect
    FROM base_effects
)
SELECT
    driver AS "Драйвер",
    value AS "Вклад в заказы"
FROM effects
CROSS JOIN LATERAL (
    VALUES
        ('1 Трафик / opens', traffic_effect),
        ('2 Конверсия open→cart', open_cart_effect),
        ('3 Конверсия cart→order', cart_order_effect),
        ('4 Итого Δ заказов', current_orders - previous_orders)
) AS drivers(driver, value)
WHERE previous_orders IS NOT NULL
  AND current_orders IS NOT NULL
ORDER BY driver
""",
            "settings": {
                **number_settings("Вклад в заказы", decimals=1),
                "graph.dimensions": ["Драйвер"],
                "graph.metrics": ["Вклад в заказы"],
                "graph.show_values": True,
            },
            "filter_source": "all_sku_control_daily",
            "layout": (0, 0, 24, 8),
        },
        {
            "dashboard": "08 Growth Control",
            "name": "Growth | Ads DRR trend 3",
            "display_name": "Реклама | ДРР в динамике",
            "display": "line",
            "sql": f"""
{comparable_period_ctes("analytics.all_sku_control_daily", THIRD_ALL_FILTER_WHERE)}
SELECT
    period_start AS "Date",
    sum(ad_spend) / nullif(sum(ad_revenue), 0) AS "ДРР"
FROM comparable
GROUP BY period_start
ORDER BY period_start
""",
            "settings": {
                **percent_settings("ДРР", decimals=1),
                "graph.dimensions": ["Date"],
                "graph.metrics": ["ДРР"],
            },
            "filter_source": "all_sku_control_daily",
            "layout": (0, 22, 12, 7),
        },
        {
            "dashboard": "08 Growth Control",
            "name": "Growth | Ads CPO trend 3",
            "display_name": "Реклама | CPO в динамике",
            "display": "line",
            "sql": f"""
{comparable_period_ctes("analytics.all_sku_control_daily", THIRD_ALL_FILTER_WHERE)}
SELECT
    period_start AS "Date",
    sum(ad_spend) / nullif(sum(ad_orders), 0) AS "CPO, ₽"
FROM comparable
GROUP BY period_start
ORDER BY period_start
""",
            "settings": {
                **number_settings("CPO, ₽", decimals=0),
                "graph.dimensions": ["Date"],
                "graph.metrics": ["CPO, ₽"],
            },
            "filter_source": "all_sku_control_daily",
            "layout": (12, 22, 12, 7),
        },
        {
            "dashboard": "08 Growth Control",
            "name": "Growth | Orders driver SKU detail 3",
            "display_name": "Рост | Какие SKU изменили заказы",
            "display": "table",
            "uses_granularity": True,
            "sql": orders_driver_sku_detail_sql(THIRD_ALL_FILTER_WHERE),
            "settings": percent_settings(
                "O→C пред.",
                "O→C тек.",
                "Δ O→C, п.п.",
                "C→O пред.",
                "C→O тек.",
                "Δ C→O, п.п.",
            ),
            "filter_source": "all_sku_control_daily",
            "layout": (0, 29, 24, 12),
        },
    ]
    definitions.extend(
        funnel_trend_card_definitions(
            dashboard="08 Growth Control",
            name_prefix="Growth",
            display_prefix="Рост",
            where=THIRD_ALL_FILTER_WHERE,
            portfolio=False,
        )
    )
    return definitions


def portfolio_growth_card_definitions() -> list[dict[str, Any]]:
    common = {
        "filter_source": "all_sku_control_daily",
        "filter_scope": "portfolio",
    }
    definitions = [
        {
            **common,
            "dashboard": "P6 Growth Control",
            "name": "Portfolio | Orders driver bridge",
            "display_name": "Портфель | Почему изменились заказы",
            "display": "bar",
            "uses_granularity": True,
            "sql": f"""
{comparable_period_ctes("analytics.all_sku_control_daily", KPI_PORTFOLIO_FILTER_WHERE)},
period_totals AS (
    SELECT
        period_start,
        cabinet,
        sum(opens)::numeric AS opens,
        sum(carts)::numeric AS carts,
        sum(orders)::numeric AS orders
    FROM comparable
    GROUP BY period_start, cabinet
),
periods AS (
    SELECT
        period_start,
        dense_rank() OVER (ORDER BY period_start DESC) AS period_rank
    FROM (SELECT DISTINCT period_start FROM period_totals) AS available
),
ranked AS (
    SELECT totals.*, periods.period_rank
    FROM period_totals AS totals
    JOIN periods USING (period_start)
    WHERE periods.period_rank <= 2
),
pivoted AS (
    SELECT
        cabinet,
        max(opens) FILTER (WHERE period_rank = 2) AS previous_opens,
        max(carts) FILTER (WHERE period_rank = 2) AS previous_carts,
        max(orders) FILTER (WHERE period_rank = 2) AS previous_orders,
        max(opens) FILTER (WHERE period_rank = 1) AS current_opens,
        max(carts) FILTER (WHERE period_rank = 1) AS current_carts,
        max(orders) FILTER (WHERE period_rank = 1) AS current_orders
    FROM ranked
    GROUP BY cabinet
),
base_effects AS (
    SELECT
        *,
        coalesce(
            (current_opens - previous_opens)
                * previous_orders / nullif(previous_opens, 0),
            0
        ) AS traffic_effect,
        coalesce(
            current_opens
                * (
                    current_carts / nullif(current_opens, 0)
                    - previous_carts / nullif(previous_opens, 0)
                )
                * previous_orders / nullif(previous_carts, 0),
            0
        ) AS open_cart_effect
    FROM pivoted
),
effects AS (
    SELECT
        *,
        current_orders - previous_orders
            - traffic_effect - open_cart_effect AS cart_order_effect
    FROM base_effects
)
SELECT
    driver AS "Драйвер",
    cabinet AS "Кабинет",
    value AS "Вклад в заказы"
FROM effects
CROSS JOIN LATERAL (
    VALUES
        ('1 Трафик / opens', traffic_effect),
        ('2 Конверсия open→cart', open_cart_effect),
        ('3 Конверсия cart→order', cart_order_effect),
        ('4 Итого Δ заказов', current_orders - previous_orders)
) AS drivers(driver, value)
WHERE previous_orders IS NOT NULL
  AND current_orders IS NOT NULL
ORDER BY driver, cabinet
""",
            "settings": {
                **number_settings("Вклад в заказы", decimals=1),
                "graph.dimensions": ["Драйвер", "Кабинет"],
                "graph.metrics": ["Вклад в заказы"],
                "graph.show_values": True,
            },
            "layout": (0, 0, 24, 8),
        },
        {
            **common,
            "dashboard": "P6 Growth Control",
            "name": "Portfolio | Ads DRR trend",
            "display_name": "Портфель | ДРР по кабинетам",
            "display": "line",
            "sql": f"""
{comparable_period_ctes("analytics.all_sku_control_daily", KPI_PORTFOLIO_FILTER_WHERE)}
SELECT
    period_start AS "Date",
    cabinet AS "Кабинет",
    sum(ad_spend) / nullif(sum(ad_revenue), 0) AS "ДРР"
FROM comparable
GROUP BY period_start, cabinet
ORDER BY period_start, cabinet
""",
            "settings": {
                **percent_settings("ДРР", decimals=1),
                "graph.dimensions": ["Date", "Кабинет"],
                "graph.metrics": ["ДРР"],
            },
            "layout": (0, 22, 12, 7),
        },
        {
            **common,
            "dashboard": "P6 Growth Control",
            "name": "Portfolio | Ads CPO trend",
            "display_name": "Портфель | CPO по кабинетам",
            "display": "line",
            "sql": f"""
{comparable_period_ctes("analytics.all_sku_control_daily", KPI_PORTFOLIO_FILTER_WHERE)}
SELECT
    period_start AS "Date",
    cabinet AS "Кабинет",
    sum(ad_spend) / nullif(sum(ad_orders), 0) AS "CPO, ₽"
FROM comparable
GROUP BY period_start, cabinet
ORDER BY period_start, cabinet
""",
            "settings": {
                **number_settings("CPO, ₽", decimals=0),
                "graph.dimensions": ["Date", "Кабинет"],
                "graph.metrics": ["CPO, ₽"],
            },
            "layout": (12, 22, 12, 7),
        },
        {
            **common,
            "dashboard": "P6 Growth Control",
            "name": "Portfolio | Orders driver SKU detail",
            "display_name": "Портфель | Какие SKU изменили заказы",
            "display": "table",
            "uses_granularity": True,
            "sql": orders_driver_sku_detail_sql(KPI_PORTFOLIO_FILTER_WHERE),
            "settings": percent_settings(
                "O→C пред.",
                "O→C тек.",
                "Δ O→C, п.п.",
                "C→O пред.",
                "C→O тек.",
                "Δ C→O, п.п.",
            ),
            "layout": (0, 29, 24, 12),
        },
    ]
    definitions.extend(
        funnel_trend_card_definitions(
            dashboard="P6 Growth Control",
            name_prefix="Portfolio",
            display_prefix="Портфель",
            where=KPI_PORTFOLIO_FILTER_WHERE,
            portfolio=True,
        )
    )
    return definitions


LEGACY_DASHBOARD_DESCRIPTIONS = {
    "01 Owner Pulse": "Ежедневный пульс: KPI, динамика, сигналы и очередь действий по SKU.",
    "02 Funnel Health": "Диагностика уровня потери: трафик, карточка, покупка и итоговая конверсия.",
    "03 Cabinet Comparison": "Сравнение трех кабинетов только по сопоставимым сегментам.",
    "04 SKU Cockpit": "Рабочий стол товара: воронка, цена, SERP, реклама, остатки и действие.",
    "05 Segment Control": "Material x complect x size: системные проблемы и рыночные бенчмарки.",
    "06 Price & Market": "Цена относительно рынка и кандидаты на ценовые тесты.",
    "07 SERP & Ads": "Видимость, top10/top50/top100 и связь рекламы с трафиком.",
}

CONTROL_CENTER_NAME = "WB Control Center - кабинет 3"
CONTROL_CENTER_DESCRIPTION = (
    "Единый рабочий дашборд владельца: ежедневный контроль, сравнение кабинетов, "
    "товары и сегменты, цена, SERP и реклама."
)

TAB_CONFIGURATION = [
    {
        "name": "Рост и эффективность",
        "groups": [("08 Growth Control", 0)],
    },
    {
        "name": "Контроль",
        "groups": [("01 Owner Pulse", 0), ("02 Funnel Health", 25)],
    },
    {
        "name": "Кабинеты",
        "groups": [("03 Cabinet Comparison", 0)],
    },
    {
        "name": "Товары и сегменты",
        "groups": [("04 SKU Cockpit", 0), ("05 Segment Control", 43)],
    },
    {
        "name": "Цена, SERP и реклама",
        "groups": [("06 Price & Market", 0), ("07 SERP & Ads", 18)],
    },
]

PORTFOLIO_DASHBOARD_NAME = "WB Portfolio Control - все кабинеты"
PORTFOLIO_DASHBOARD_DESCRIPTION = (
    "Все товары трех кабинетов без привязки к кабинету 3: ежедневная динамика, "
    "полная воронка, сегменты, остатки, цена, SERP и эффективность рекламы."
)
FINANCE_DASHBOARD_NAME = "WB Финансы — фактоиды"
FINANCE_DASHBOARD_DESCRIPTION = (
    "Финансовый итог периода в формате TrueStats: только компактные фактоиды, "
    "без графиков и таблиц. Доли расходов считаются от реализации до СПП."
)
PORTFOLIO_TAB_CONFIGURATION = [
    {
        "name": "Рост и эффективность",
        "groups": [("P6 Growth Control", 0)],
    },
    {
        "name": "Общий контроль",
        "groups": [("P1 Portfolio Pulse", 0)],
    },
    {
        "name": "Все товары",
        "groups": [("P2 All Products", 0)],
    },
    {
        "name": "Сегменты",
        "groups": [("P3 Segments", 0)],
    },
    {
        "name": "Цена, SERP и реклама",
        "groups": [("P4 Price SERP Ads", 0)],
    },
    {
        "name": "SPP",
        "groups": [("P5 SPP", 0)],
    },
]


def existing_cards(collection_id: int) -> dict[str, dict[str, Any]]:
    try:
        cards = api("GET", "/api/card?f=all")
    except RuntimeError:
        return {}
    result: dict[str, dict[str, Any]] = {}
    for card in cards:
        if card.get("collection_id") != collection_id or card.get("archived"):
            continue
        raw_name = str(card.get("name") or "")
        name = repair_legacy_mojibake(raw_name)
        # Prefer an already-correct object over a recoverable legacy duplicate.
        if name not in result or raw_name == name:
            result[name] = card
    return result


def analytics_field_ids(database_id: int) -> dict[str, dict[str, int]]:
    metadata = api(
        "GET",
        f"/api/database/{database_id}/metadata",
        timeout=120,
    )
    required_fields: dict[str, set[str]] = {}
    for config in FILTER_SCOPES.values():
        for source, filter_ids in config["sources"].items():
            required_fields.setdefault(source, set()).update(
                FILTER_FIELDS[filter_id] for filter_id in filter_ids
            )
    result: dict[str, dict[str, int]] = {}
    for table in metadata.get("tables", []):
        source = table.get("name")
        if table.get("schema") != "analytics" or source not in required_fields:
            continue
        result[source] = {
            field["name"]: int(field["id"])
            for field in table.get("fields", [])
            if field.get("name") in required_fields[source]
        }

    missing = {
        source: sorted(fields - set(result.get(source, {})))
        for source, fields in required_fields.items()
        if fields - set(result.get(source, {}))
    }
    if missing:
        raise RuntimeError(f"Metabase metadata is missing filter fields: {missing}")
    return result


def card_template_tags(
    definition: dict[str, Any],
    field_ids: dict[str, dict[str, int]],
) -> dict[str, dict[str, Any]]:
    source = definition.get("filter_source")
    filter_sources, dashboard_parameters = definition_filter_config(definition)
    tags: dict[str, dict[str, Any]] = {}
    for filter_id in filter_sources.get(source, []):
        tag_name = FILTER_TAGS[filter_id]
        field_name = FILTER_FIELDS[filter_id]
        parameter = next(
            item for item in dashboard_parameters if item["id"] == filter_id
        )
        tags[tag_name] = {
            "id": tag_name,
            "name": tag_name,
            "display-name": parameter["name"],
            "type": "dimension",
            "dimension": ["field", field_ids[source][field_name], None],
            "widget-type": (
                "date/all-options" if filter_id == "period" else "category"
            ),
            "required": False,
        }
    if definition_uses_granularity(definition):
        tags["granularity"] = {
            "id": "granularity",
            "name": "granularity",
            "display-name": GRANULARITY_PARAMETER["name"],
            "type": "text",
            "required": True,
            "default": "День",
        }
    return tags


def ensure_card(
    definition: dict[str, Any],
    database_id: int,
    collection_id: int,
    known: dict[str, Any],
    field_ids: dict[str, dict[str, int]],
) -> int:
    display_name = definition.get("display_name", definition["name"])
    legacy_display_name = definition["name"]
    if definition["display"] == "smartscalar":
        if display_name.startswith("Portfolio | KPI "):
            display_name = "Portfolio | " + display_name.removeprefix(
                "Portfolio | KPI "
            )
        elif display_name.startswith("KPI | "):
            display_name = display_name.removeprefix("KPI | ")
        legacy_display_name = f"{display_name} · DoD / WoW / MoM"
        display_name = f"{display_name} · к прошлому периоду"
    payload = {
        "name": display_name,
        "description": definition.get(
            "description",
            f"{definition['dashboard']} | выбранная гранулярность и период",
        ),
        "display": definition["display"],
        "dataset_query": {
            "database": database_id,
            "type": "native",
            "native": {
                "query": definition["sql"].strip(),
                "template-tags": card_template_tags(definition, field_ids),
            },
        },
        "visualization_settings": definition.get("settings", {}),
        "collection_id": collection_id,
        "result_metadata": None,
        "parameter_mappings": [],
        "cache_ttl": None,
    }
    existing = (
        known.get(display_name)
        or known.get(legacy_display_name)
        or known.get(definition["name"])
    )
    if existing:
        card_id = int(existing["id"])
        api("PUT", f"/api/card/{card_id}", payload)
        return card_id
    created = api("POST", "/api/card", payload)
    return int(created["id"])


def parameter_mappings(
    definition: dict[str, Any],
    card_id: int,
) -> list[dict[str, Any]]:
    source = definition.get("filter_source")
    filter_sources, _ = definition_filter_config(definition)
    mappings = [
        {
            "parameter_id": filter_id,
            "card_id": card_id,
            "target": [
                "dimension",
                ["template-tag", FILTER_TAGS[filter_id]],
            ],
        }
        for filter_id in filter_sources.get(source, [])
    ]
    if definition_uses_granularity(definition):
        mappings.append(
            {
                "parameter_id": "granularity",
                "card_id": card_id,
                "target": [
                    "variable",
                    ["template-tag", "granularity"],
                ],
            }
        )
    return mappings


def existing_dashboards(collection_id: int) -> dict[str, dict[str, Any]]:
    dashboards = api("GET", "/api/dashboard")
    result: dict[str, dict[str, Any]] = {}
    for dashboard in dashboards:
        if dashboard.get("collection_id") != collection_id or dashboard.get("archived"):
            continue
        raw_name = str(dashboard.get("name") or "")
        if raw_name.startswith("WB Control Center - "):
            name = CONTROL_CENTER_NAME
        elif raw_name.startswith("WB Portfolio Control - "):
            name = PORTFOLIO_DASHBOARD_NAME
        else:
            name = repair_legacy_mojibake(raw_name)
        # Keep the oldest stable dashboard URL when a prior broken bootstrap
        # created a duplicate with a new ID.
        if name not in result or int(dashboard["id"]) < int(result[name]["id"]):
            result[name] = dashboard
    return result


def ensure_dashboard(name: str, collection_id: int, known: dict[str, Any]) -> int:
    if name in known:
        return int(known[name]["id"])
    created = api(
        "POST",
        "/api/dashboard",
        {
            "name": name,
            "description": (
                CONTROL_CENTER_DESCRIPTION
                if name == CONTROL_CENTER_NAME
                else (
                    PORTFOLIO_DASHBOARD_DESCRIPTION
                    if name == PORTFOLIO_DASHBOARD_NAME
                    else (
                        FINANCE_DASHBOARD_DESCRIPTION
                        if name == FINANCE_DASHBOARD_NAME
                        else LEGACY_DASHBOARD_DESCRIPTIONS.get(name)
                    )
                )
            ),
            "collection_id": collection_id,
            "parameters": [],
        },
    )
    return int(created["id"])


def update_dashboard_layout(
    dashboard_id: int,
    definitions: list[dict[str, Any]],
    card_ids: dict[str, int],
    parameters: list[dict[str, Any]] | None = None,
    width: str = "fixed",
) -> None:
    dashboard = api("GET", f"/api/dashboard/{dashboard_id}")
    existing_by_card_id = {
        int(dashcard["card"]["id"]): dashcard
        for dashcard in dashboard.get("dashcards", [])
        if dashcard.get("card")
    }
    dashcards = []
    next_temporary_id = -1
    for definition in definitions:
        card_id = card_ids[definition["name"]]
        col, row, size_x, size_y = definition["layout"]
        existing = existing_by_card_id.get(card_id)
        dashcard_id = int(existing["id"]) if existing else next_temporary_id
        if not existing:
            next_temporary_id -= 1
        dashcards.append(
            {
                "id": dashcard_id,
                "card_id": card_id,
                "col": col,
                "row": row,
                "size_x": size_x,
                "size_y": size_y,
                "parameter_mappings": parameter_mappings(definition, card_id),
                "inline_parameters": [],
                "series": [],
            }
        )
    api(
        "PUT",
        f"/api/dashboard/{dashboard_id}",
        {
            "dashcards": dashcards,
            "tabs": dashboard.get("tabs", []),
            "parameters": parameters or DASHBOARD_PARAMETERS,
            "width": width,
            "auto_apply_filters": True,
        },
    )


def update_control_center(
    dashboard_id: int,
    definitions: list[dict[str, Any]],
    card_ids: dict[str, int],
) -> None:
    dashboard = api("GET", f"/api/dashboard/{dashboard_id}")
    existing_tabs = {
        repair_legacy_mojibake(str(tab.get("name") or "")): tab
        for tab in dashboard.get("tabs", [])
    }
    tab_payload = []
    temporary_tab_id = -1
    tab_ids: dict[str, int] = {}
    for tab_config in TAB_CONFIGURATION:
        name = tab_config["name"]
        if name in existing_tabs:
            tab_id = int(existing_tabs[name]["id"])
        else:
            tab_id = temporary_tab_id
            temporary_tab_id -= 1
        tab_ids[name] = tab_id
        tab_payload.append({"id": tab_id, "name": name})

    existing_by_card_id = {
        int(dashcard["card"]["id"]): dashcard
        for dashcard in dashboard.get("dashcards", [])
        if dashcard.get("card")
    }
    dashcards = []
    next_temporary_dashcard_id = -1
    definitions_by_group: dict[str, list[dict[str, Any]]] = {}
    for definition in definitions:
        definitions_by_group.setdefault(definition["dashboard"], []).append(definition)

    for tab_config in TAB_CONFIGURATION:
        tab_id = tab_ids[tab_config["name"]]
        for group_name, row_offset in tab_config["groups"]:
            for definition in definitions_by_group.get(group_name, []):
                card_id = card_ids[definition["name"]]
                col, row, size_x, size_y = definition["layout"]
                existing = existing_by_card_id.get(card_id)
                dashcard_id = (
                    int(existing["id"])
                    if existing
                    else next_temporary_dashcard_id
                )
                if not existing:
                    next_temporary_dashcard_id -= 1
                dashcards.append(
                    {
                        "id": dashcard_id,
                        "card_id": card_id,
                        "dashboard_tab_id": tab_id,
                        "col": col,
                        "row": row + row_offset,
                        "size_x": size_x,
                        "size_y": size_y,
                        "parameter_mappings": parameter_mappings(
                            definition, card_id
                        ),
                        "inline_parameters": [],
                        "series": [],
                    }
                )

    api(
        "PUT",
        f"/api/dashboard/{dashboard_id}",
        {
            "name": CONTROL_CENTER_NAME,
            "description": CONTROL_CENTER_DESCRIPTION,
            "dashcards": dashcards,
            "tabs": tab_payload,
            "parameters": DASHBOARD_PARAMETERS,
            "width": "fixed",
            "auto_apply_filters": True,
        },
    )


def update_portfolio_dashboard(
    dashboard_id: int,
    definitions: list[dict[str, Any]],
    card_ids: dict[str, int],
) -> None:
    dashboard = api("GET", f"/api/dashboard/{dashboard_id}")
    existing_tabs = {
        repair_legacy_mojibake(str(tab.get("name") or "")): tab
        for tab in dashboard.get("tabs", [])
    }
    tab_payload = []
    temporary_tab_id = -1
    tab_ids: dict[str, int] = {}
    for tab_config in PORTFOLIO_TAB_CONFIGURATION:
        name = tab_config["name"]
        if name in existing_tabs:
            tab_id = int(existing_tabs[name]["id"])
        else:
            tab_id = temporary_tab_id
            temporary_tab_id -= 1
        tab_ids[name] = tab_id
        tab_payload.append({"id": tab_id, "name": name})

    existing_by_card_id = {
        int(dashcard["card"]["id"]): dashcard
        for dashcard in dashboard.get("dashcards", [])
        if dashcard.get("card")
    }
    dashcards = []
    next_temporary_dashcard_id = -1
    definitions_by_group: dict[str, list[dict[str, Any]]] = {}
    for definition in definitions:
        definitions_by_group.setdefault(definition["dashboard"], []).append(definition)

    for tab_config in PORTFOLIO_TAB_CONFIGURATION:
        tab_id = tab_ids[tab_config["name"]]
        for group_name, row_offset in tab_config["groups"]:
            for definition in definitions_by_group.get(group_name, []):
                card_id = card_ids[definition["name"]]
                col, row, size_x, size_y = definition["layout"]
                existing = existing_by_card_id.get(card_id)
                dashcard_id = (
                    int(existing["id"])
                    if existing
                    else next_temporary_dashcard_id
                )
                if not existing:
                    next_temporary_dashcard_id -= 1
                dashcards.append(
                    {
                        "id": dashcard_id,
                        "card_id": card_id,
                        "dashboard_tab_id": tab_id,
                        "col": col,
                        "row": row + row_offset,
                        "size_x": size_x,
                        "size_y": size_y,
                        "parameter_mappings": parameter_mappings(
                            definition, card_id
                        ),
                        "inline_parameters": [],
                        "series": [],
                    }
                )

    api(
        "PUT",
        f"/api/dashboard/{dashboard_id}",
        {
            "name": PORTFOLIO_DASHBOARD_NAME,
            "description": PORTFOLIO_DASHBOARD_DESCRIPTION,
            "dashcards": dashcards,
            "tabs": tab_payload,
            "parameters": PORTFOLIO_DASHBOARD_PARAMETERS,
            "width": "fixed",
            "auto_apply_filters": True,
        },
    )


def set_custom_homepage(dashboard_id: int) -> None:
    api("PUT", "/api/setting/custom-homepage", {"value": True})
    api(
        "PUT",
        "/api/setting/custom-homepage-dashboard",
        {"value": dashboard_id},
    )


def archive_legacy_dashboards(
    collection_id: int,
    dashboards: dict[str, dict[str, Any]],
) -> None:
    for name in LEGACY_DASHBOARD_DESCRIPTIONS:
        dashboard = dashboards.get(name)
        if not dashboard:
            continue
        api(
            "PUT",
            f"/api/dashboard/{dashboard['id']}",
            {"archived": True, "collection_id": collection_id},
        )
        print(f"Legacy dashboard archived: {name}")


def archive_duplicate_dashboard_variants(
    collection_id: int,
    *,
    control_center_id: int,
    portfolio_id: int,
) -> None:
    """Archive duplicate dashboards created by the legacy mojibake bootstrap.

    They are recoverable in Metabase's archive; the oldest dashboard IDs remain
    active so existing bookmarks such as /dashboard/10 and /dashboard/11 work.
    """
    for dashboard in api("GET", "/api/dashboard"):
        if dashboard.get("collection_id") != collection_id or dashboard.get("archived"):
            continue
        dashboard_id = int(dashboard["id"])
        name = str(dashboard.get("name") or "")
        is_control_duplicate = (
            name.startswith("WB Control Center - ")
            and dashboard_id != control_center_id
        )
        is_portfolio_duplicate = (
            name.startswith("WB Portfolio Control - ")
            and dashboard_id != portfolio_id
        )
        if not (is_control_duplicate or is_portfolio_duplicate):
            continue
        api(
            "PUT",
            f"/api/dashboard/{dashboard_id}",
            {"archived": True, "collection_id": collection_id},
        )
        print(f"Duplicate dashboard archived: {name} (id={dashboard_id})")


def archive_unused_mojibake_cards(collection_id: int) -> None:
    """Archive obsolete broken-name cards not used by active dashboards."""
    used_card_ids: set[int] = set()
    for dashboard in api("GET", "/api/dashboard"):
        if dashboard.get("collection_id") != collection_id or dashboard.get("archived"):
            continue
        dashboard_detail = api("GET", f"/api/dashboard/{int(dashboard['id'])}")
        used_card_ids.update(
            int(dashcard["card"]["id"])
            for dashcard in dashboard_detail.get("dashcards", [])
            if dashcard.get("card")
        )

    for card in api("GET", "/api/card?f=all"):
        if card.get("collection_id") != collection_id or card.get("archived"):
            continue
        card_id = int(card["id"])
        name = str(card.get("name") or "")
        if card_id in used_card_ids or not LEGACY_MOJIBAKE_RE.search(name):
            continue
        api(
            "PUT",
            f"/api/card/{card_id}",
            {"archived": True, "collection_id": collection_id},
        )
        print(f"Legacy mojibake card archived: {name} (id={card_id})")


def bootstrap() -> None:
    assert_source_utf8_integrity()
    wait_for_health()
    setup_or_login()
    database_id = ensure_database()
    collection_id = ensure_collection()
    sync_database(database_id)

    field_ids = analytics_field_ids(database_id)
    third_definitions = (
        card_definitions()
        + third_insight_card_definitions()
        + third_growth_card_definitions()
    )
    portfolio_definitions = (
        portfolio_card_definitions()
        + portfolio_insight_card_definitions()
        + portfolio_growth_card_definitions()
    )
    finance_definitions = finance_card_definitions()
    definitions = third_definitions + portfolio_definitions + finance_definitions
    known_cards = existing_cards(collection_id)
    card_ids: dict[str, int] = {}
    for definition in definitions:
        card_ids[definition["name"]] = ensure_card(
            definition,
            database_id,
            collection_id,
            known_cards,
            field_ids,
        )
        print(f"Card ready: {definition['name']}")

    known_dashboards = existing_dashboards(collection_id)
    control_center_id = ensure_dashboard(
        CONTROL_CENTER_NAME, collection_id, known_dashboards
    )
    update_control_center(control_center_id, third_definitions, card_ids)
    portfolio_dashboard_id = ensure_dashboard(
        PORTFOLIO_DASHBOARD_NAME, collection_id, known_dashboards
    )
    update_portfolio_dashboard(
        portfolio_dashboard_id,
        portfolio_definitions,
        card_ids,
    )
    finance_dashboard_id = ensure_dashboard(
        FINANCE_DASHBOARD_NAME, collection_id, known_dashboards
    )
    update_dashboard_layout(
        finance_dashboard_id,
        finance_definitions,
        card_ids,
        FINANCE_DASHBOARD_PARAMETERS,
        "full",
    )
    set_custom_homepage(control_center_id)
    print(f"Dashboard ready: {CONTROL_CENTER_NAME} (id={control_center_id})")
    print(
        f"Dashboard ready: {PORTFOLIO_DASHBOARD_NAME} "
        f"(id={portfolio_dashboard_id})"
    )
    print(f"Dashboard ready: {FINANCE_DASHBOARD_NAME} (id={finance_dashboard_id})")
    archive_legacy_dashboards(collection_id, known_dashboards)
    archive_duplicate_dashboard_variants(
        collection_id,
        control_center_id=control_center_id,
        portfolio_id=portfolio_dashboard_id,
    )
    archive_unused_mojibake_cards(collection_id)

    print(
        json.dumps(
            {
                "url": BASE_URL,
                "database_id": database_id,
                "collection_id": collection_id,
                "dashboard": {
                    "name": CONTROL_CENTER_NAME,
                    "id": control_center_id,
                    "tabs": [tab["name"] for tab in TAB_CONFIGURATION],
                },
                "portfolio_dashboard": {
                    "name": PORTFOLIO_DASHBOARD_NAME,
                    "id": portfolio_dashboard_id,
                    "tabs": [
                        tab["name"]
                        for tab in PORTFOLIO_TAB_CONFIGURATION
                    ],
                },
                "finance_dashboard": {
                    "name": FINANCE_DASHBOARD_NAME,
                    "id": finance_dashboard_id,
                    "tabs": [],
                },
                "cards": len(card_ids),
            },
            ensure_ascii=False,
            indent=2,
        )
    )


def bootstrap_finance_dashboard() -> None:
    """Idempotently update only the finance factoid cards and dashboard."""
    assert_source_utf8_integrity()
    wait_for_health()
    setup_or_login()
    database_id = ensure_database()
    collection_id = ensure_collection()
    sync_database(database_id)
    field_ids = analytics_field_ids(database_id)
    definitions = finance_card_definitions()
    known_cards = existing_cards(collection_id)
    card_ids = {
        definition["name"]: ensure_card(
            definition,
            database_id,
            collection_id,
            known_cards,
            field_ids,
        )
        for definition in definitions
    }
    dashboard_id = ensure_dashboard(
        FINANCE_DASHBOARD_NAME,
        collection_id,
        existing_dashboards(collection_id),
    )
    update_dashboard_layout(
        dashboard_id,
        definitions,
        card_ids,
        FINANCE_DASHBOARD_PARAMETERS,
        "full",
    )
    print(json.dumps({
        "dashboard": FINANCE_DASHBOARD_NAME,
        "dashboard_id": dashboard_id,
        "cards": len(card_ids),
    }, ensure_ascii=False))


if __name__ == "__main__":
    try:
        if "--finance-only" in sys.argv[1:]:
            bootstrap_finance_dashboard()
        else:
            bootstrap()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise

