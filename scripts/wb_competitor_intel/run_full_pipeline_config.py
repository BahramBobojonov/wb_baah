from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import shutil
import subprocess
import sys
from datetime import date, datetime, timedelta
from pathlib import Path


# =============================================================================
# НАСТРОЙКИ ПОЛНОГО PIPELINE
# =============================================================================
#
# Перед запуском обычно нужно менять только два места:
# 1. QUERY_LIST — список поисковых запросов.
# 2. CONFIG — параметры сбора, пути, режимы и API.
#
# Скрипт запускает все слои данных:
# 1. Bronze: публичный парсинг WB по QUERY_LIST.
# 2. Bronze: импорт частотности запросов из Excel WB.
# 3. Bronze: импорт себестоимости из Excel.
# 4. Bronze analytics: витрина конкуренции по запросам из public SERP.
# 5. Bronze: официальный API продавца — finance detailed, orders, sales, sales funnel, search report, product search texts, product orders.
# 6. Bronze: прямой добор публичного card.json по nm_id из API продавца.
# 7. Silver: нормализованные таблицы.
# 8. Gold: аналитические витрины, niche scoring и feature store.
#
# Токены НЕ храним в этом файле. Перед запуском кладем токен в переменную окружения.
#
# Команды для терминала:
#
# 1. Проверочный запуск: только печатает команды, ничего не парсит.
#    python scripts\wb_competitor_intel\run_full_pipeline_config.py --dry-run --skip-official
#
# 2. Полный запуск с официальным API продавца.
#    $env:WB_FRIEND_TULLE_TOKEN="PUT_TOKEN_HERE"
#    python scripts\wb_competitor_intel\run_full_pipeline_config.py --run-name tulle_full_20260603
#
# 3. Запуск без API продавца: только public parsing + Excel + Silver + Gold.
#    python scripts\wb_competitor_intel\run_full_pipeline_config.py --run-name tulle_public_only --skip-official


QUERY_LIST = [
    # Список поисковых запросов WB, по которым будет собираться публичная выдача.
    # Один элемент списка = один query. Можно добавлять любые запросы.
    "тюль в гостиную",
    "тюль",
    "тюль в спальню",
    "тюль на кухню",
    "тюль на кухню короткая",
    "тюль на кухню короткая современная",
    "тюль 300х250",
    "тюль на кухню длинная",
    "тюль под лен",
    "тюль в гостиную 300х240 готовая на ленте",
    "тюль сетка",
    "тюль 300х240",
    "тюль короткая",
    "тюль для кухни",
    "тюль в гостиную 500х240 готовая на ленте",
    "тюль на кухню арка",
    "тюль вуаль",
    "тюль в спальню 300х250 готовая на ленте",
    "тюль лен",
    "тюль 300х240 готовая на ленте",
    "тюль на люверсах",
    "тюль в гостиную 300х240",
    "тюль короткая на кухню",
    "тюль в гостиную 400х250",
    "тюль в зал",
    "тюль в спальню 300*240",
    "тюль 400х250",
    "тюль для кухни короткая",
    "тюль белая",
    "тюль с вышивкой",
    "тюль в гостиную 600х250",
    "вуаль белая тюль",
    "тюль под лен 300х240",
    "тюль в детскую",
    "органза тюль",
    "тюль в гостиную 500х240",
    "тюль арка на кухню",
    "тюль в гостиную 500 240 готовая на ленте",
    "тюль в спальню 300х250",
    "тюль 500х250",
    "тюль на кухню 300*180",
    "тюль на балкон",
    "тюль с рисунком",
    "тюль вуаль белая",
    "тюль на кухню короткая арка",
    "тюль кружевная",
    "тюль для кухни короткая готовая",
    "тюль антикоготь",
    "шторы тюль",
    "тюль мрамор",
    "занавески в спальню тюль",
    "тюль в детскую для девочки",
    "тюль органза",
    "тюль в спальню 500х250",
    "тюль на кухню длинная современная",
    "тюль сетка 300х240",
    "тюль на кухню 200*180",
    "тюль в гостиную 300х250",
    "тюль в спальню 300*270",
    "тюль в зал готовая",
    "тюль короткая для спальни",
    "тюль 400х240",
    "тюль 300х250 в гостиную",
    "тюль в спальню 400х240",
    "тюль 200х240",
    "тюль 500х240",
    "тюль 300х260",
    "тюль на кухню короткая современная на ленте",
    "тюль плотная непрозрачная",
    "тюль на липучке",
    "тюль цветная",
    "тюль в кухню",
    "тюль арка",
    "тюль 300х230",
    "тюль в гостиную 400х250 готовая на ленте",
    "тюль на балкон короткая",
    "тюль для зала",
    "тюль для гостиной",
    "тюль под лен 300х250",
    "тюль 300х270",
    "тюль 200х250",
    "тюль в гостиную 600х250 готовая на ленте",
    "тюль дождик",
    "тюль бежевая",
    "тюль для кухни длинная",
    "тюль 600х250",
    "шторы тюль готовые",
    "тюль в детскую для мальчика",
    "тюль серая",
    "тюль под лен 500*250",
    "тюль на кухню 300*180 готовая на ленте",
    "тюль 250 на 250",
    "тюль жаккард",
    "тюль в спальню 300*230",
    "тюль под лен 300х260",
    "тюль 150 на 250",
    "тюль под лен 500*240",
    "тюль на кухню 300*160",
    "тюль 150 на 200",
    "тюль в гостиную 500х250"
]


CONFIG = {
    # Имя запуска. По нему создается папка:
    # output/full_pipeline/<RUN_NAME>/
    # Меняй имя, если хочешь сохранить несколько прогонов отдельно.
    "RUN_NAME": "tulle_core_public_official_no_jam",

    # Путь к txt-файлу с curl из DevTools WB.
    # Нужен для публичного парсинга, потому что в нем cookies/headers WB.
    # Если WB начал отдавать 498/HTML вместо JSON, нужно обновить этот curl-файл.
    "CURL_FILE": r"C:\Users\vivar\Downloads\wb_curl.txt",

    # Пресет регионов/dest для публичной выдачи.
    # moscow_3_sectors = Москва 3 сектора: center, west, east.
    # moscow = короткий alias для тех же трех московских секторов.
    # regions_core = Москва 3 зоны + Татарстан/Казань + Екатеринбург + Краснодар.
    # Также доступны volga, ural, south.
    "DEST_PRESET": "regions_core",

    # Режим публичного парсинга:
    # intraday = легкий частый сбор: позиции, цены, остатки, доставка.
    # daily    = дневной сбор.
    # weekly   = глубокий недельный сбор: SERP + tail + card/json слои.
    # full     = самый широкий режим.
    "PUBLIC_COLLECTION_PROFILE": "full",

    # Сколько первых страниц выдачи WB парсить по каждому query + dest.
    # 3 страницы = примерно топ-300 товаров, если WB отдает по 100 товаров.
    "PUBLIC_PAGES": 3,

    # Сколько tail-страниц дополнительно брать из "хвоста" выдачи.
    # Это нужно, чтобы модель видела не только победителей из топа.
    "TAIL_PAGES": 1,

    # Максимальная страница, до которой разрешено искать хвост.
    # WB часто не отдает очень глубокие страницы, поэтому ставим разумный лимит.
    "TAIL_MAX_PAGE": 10,

    # Сколько страниц назад пробовать при поиске непустой tail-страницы.
    # Например, если page=10 пустая, скрипт пробует 9, 8, 7...
    "TAIL_PROBE_PAGES": 30,

    # Сколько карточек из топа по каждому query + dest отправлять на deep parsing.
    # Deep parsing собирает card.json/характеристики/SEO/детали карточки.
    "TOP_N_CARDS": 50,

    # Сколько карточек из tail-страниц по каждому query + dest отправлять на deep parsing.
    # Это слой "проигрывающих" карточек для борьбы с survivor bias.
    "TAIL_N_CARDS": 10,

    # Сколько случайных карточек из tail по каждому query + dest дополнительно брать.
    # Нужно для random exploration.
    "RANDOM_TAIL_N_CARDS": 10,

    # Общий потолок уникальных nm_id для deep card parsing за один запуск.
    # SERP при этом сохраняется полностью, но card.json/u-card/SEO собираются только по приоритетным карточкам.
    # 0 = без общего лимита. Для первого московского круга 300-700 обычно достаточно.
    "MAX_DEEP_CARDS": 500,

    # Seed для случайной выборки tail-карточек.
    # Если seed не менять, random sample воспроизводится одинаково.
    "RANDOM_SEED": 42,

    # Сколько отзывов тянуть на карточку.
    # 0 = отзывы не тянуть. Это экономит время и нагрузку.
    "FEEDBACK_LIMIT": -1,

    # True = для выбранных карточек собирать только публичный card.json.
    # False = использовать более широкий набор card-слоев согласно PUBLIC_COLLECTION_PROFILE.
    "CARD_JSON_ONLY": False,

    # Пауза между страницами SERP, секунды.
    # 0 быстрее, но если WB начнет ограничивать, увеличь до 0.5–2.
    "SLEEP_PAGES": 0,

    # Пауза между поисковыми запросами, секунды.
    # Полезно увеличивать при большом QUERY_LIST.
    "SLEEP_QUERIES": 0,

    # Пауза между deep parsing карточек, секунды.
    # Увеличивай, если card.json начинает часто падать/таймаутиться.
    "SLEEP_CARDS": 0,

    # Папка, где лежат Excel-файлы WB "Поисковые запросы".
    # Скрипт импортирует все подходящие .xlsx из этой папки.
    "QUERY_EXCEL_INPUT_DIR": r"C:\Users\vivar\wb_baah\scripts\wb_competitor_intel\input",

    # True = перед публичным парсингом сначала разобрать все сырые поисковые запросы из Excel
    # на WB search presets, сгруппировать варианты запросов и выбрать только нужные canonical-запросы.
    # Тогда public parser запускается не по QUERY_LIST, а по файлу:
    # bronze/query_presets/selected_queries_for_pipeline.txt
    "USE_QUERY_PRESET_DISCOVERY": True,

    # Конкретный Excel для discovery. Если оставить пустым, скрипт возьмет самый большой .xlsx с "WB" в имени
    # из QUERY_EXCEL_INPUT_DIR, то есть обычно квартальный файл.
    "PRESET_DISCOVERY_XLSX_FILE": "",

    # dest для легкого запроса WB resultset=filters при определении preset_id.
    # Пресет обычно не зависит от региона, поэтому достаточно одного московского dest.
    "PRESET_DISCOVERY_DEST": "-1257786",

    # Сколько параллельных запросов делать при discovery. Это легкие filters-запросы, не тяжелый SERP.
    "PRESET_DISCOVERY_WORKERS": 8,

    # Ограничение сырых запросов для тестов. 0 = читать все запросы из квартального файла.
    "PRESET_DISCOVERY_MAX_RAW_QUERIES": 0,

    # Минимальная суммарная частотность за квартал для попадания пресета в кандидаты.
    # Focus terms ниже попадут даже если частотность меньше.
    "PRESET_SELECTION_MIN_QUERY_COUNT": 50,

    # Максимум пресетов, которые пойдут в тяжелый public parsing.
    # Это главный регулятор нагрузки: 100-200 обычно достаточно для первого аналитического круга.
    "PRESET_SELECTION_MAX_PRESETS": 100,

    # Важные смысловые зоны, которые нужно сохранить даже если они не входят в общий топ.
    # Например, "тюль под лен" гарантирует, что материал/лен не потеряется из-за общих высокочастотных запросов.
    "PRESET_SELECTION_FOCUS_TERMS": ["тюль под лен", "тюль под лён", "под лен", "под лён"],

    # True = разрешить выбирать WB merger-группы без числового preset_id.
    # Это полезно для длинных гибридных запросов, но такие группы менее стабильны, чем preset=123.
    "PRESET_SELECTION_INCLUDE_MERGERS": True,

    # Файл себестоимости. Сейчас поддерживается структура:
    # Статья / ₽ за шт / % от цены / Когда возникает / Комментарий.
    "UNIT_COSTS_XLSX": r"C:\Users\vivar\wb_baah\scripts\wb_competitor_intel\input\sebestoimost.xlsx",

    # Включать ли официальный API продавца.
    # True = собирать finance detailed, orders, sales and seller analytics sales funnel.
    # False = пропустить кабинет продавца и строить только public/Excel слои.
    # Токен берется из переменной окружения, пример:
    #   $env:WB_FRIEND_TULLE_TOKEN="..."
    "RUN_OFFICIAL_API": True,

    # Человекочитаемое имя владельца токена.
    # Попадает в CSV как token_owner, чтобы различать свой кабинет и кабинет друга.
    "SELLER_TOKEN_OWNER": "friend_tulle",

    # Имя переменной окружения, где лежит WB API token.
    # Сам токен сюда не вставляем.
    "SELLER_TOKEN_ENV": "WB_FRIEND_TULLE_TOKEN",

    # Multi-account official API collection.
    # Public SERP is collected once, official methods are collected once per account.
    # token_owner is a seller account dimension in Silver/Gold, not the secret token itself.
    "SELLER_ACCOUNTS": [
        {"token_owner": "friend_tulle", "token_env": "WB_FRIEND_TULLE_TOKEN"},
        {"token_owner": "own_tulle", "token_env": "WB_OWN_TULLE_TOKEN"},
    ],

    # Начальная дата для finance detailed report.
    # Этот метод может отдавать длинную историю.
    "FINANCE_DATE_FROM": "2026-04-01",

    # Конечная дата для finance detailed report.
    # По умолчанию сегодня.
    "FINANCE_DATE_TO": date.today().isoformat(),

    # Период отчета finance detailed.
    # Обычно weekly удобнее для больших периодов.
    "FINANCE_PERIOD": "weekly",

    # Размер страницы API finance detailed.
    # WB разрешает большие страницы, здесь 100000 строк.
    "FINANCE_LIMIT": 100000,

    # Пауза между запросами finance API.
    # У WB лимит около 1 запроса в минуту, поэтому безопасно 61 сек.
    "FINANCE_SLEEP_SECONDS": 61,

    # Максимум страниц finance API.
    # 0 = без лимита, пока WB не вернет 204/no more data.
    "FINANCE_MAX_PAGES": 0,  # 0 = unlimited

    # Начальная дата для Statistics API orders/sales.
    # WB хранит orders/sales в этом методе примерно 90 дней.
    "STATISTICS_DATE_FROM": (date.today() - timedelta(days=90)).isoformat() + "T00:00:00",

    # flag для Statistics API:
    # 0 = выгрузка по lastChangeDate, подходит для инкрементального сбора.
    # 1 = выгрузка за конкретную дату заказа/продажи.
    "STATISTICS_FLAG": 0,

    # Пауза между запросами Statistics API.
    # Безопасно 61 сек из-за лимита WB.
    "STATISTICS_SLEEP_SECONDS": 61,

    # Максимум страниц Statistics API.
    # 0 = без лимита, пока WB не вернет пустой массив.
    "STATISTICS_MAX_PAGES": 0,  # 0 = unlimited

    # Seller analytics sales funnel products:
    # seller cards, opens, carts, orders, buyouts, cancels, stocks, conversions and past-period comparison.
    "SALES_FUNNEL_DATE_FROM": (date.today() - timedelta(days=30)).isoformat(),
    "SALES_FUNNEL_DATE_TO": date.today().isoformat(),
    "SALES_FUNNEL_LIMIT": 1000,
    "SALES_FUNNEL_SLEEP_SECONDS": 21,
    "SALES_FUNNEL_MAX_PAGES": 0,  # 0 = unlimited

    # Content API cards list:
    # authoritative seller card catalog for nmID/vendorCode/brand/title/dimensions/sizes/tags/characteristics.
    # Run once per pipeline run; downstream methods read nmIDs from the saved Bronze file, not by re-calling content API.
    "RUN_CONTENT_CARDS_API": True,
    "CONTENT_CARDS_LIMIT": 100,
    "CONTENT_CARDS_MAX_PAGES": 0,  # 0 = unlimited
    "CONTENT_CARDS_SLEEP_SECONDS": 0.7,

    # Seller analytics sales funnel history:
    # daily/weekly opens, carts, orders, buyouts and conversions for seller nmIds.
    # WB accepts only 1..20 nmIds per request and returns maximum the last week.
    "SALES_FUNNEL_HISTORY_DATE_FROM": (date.today() - timedelta(days=6)).isoformat(),
    "SALES_FUNNEL_HISTORY_DATE_TO": date.today().isoformat(),
    "SALES_FUNNEL_HISTORY_AGGREGATION": "day",  # day or week
    "SALES_FUNNEL_HISTORY_BATCH_SIZE": 20,
    "SALES_FUNNEL_HISTORY_MAX_NM_IDS": 0,  # 0 = all seller nmIds
    "SALES_FUNNEL_HISTORY_MAX_BATCHES": 0,  # 0 = unlimited
    "SALES_FUNNEL_HISTORY_SLEEP_SECONDS": 21,

    # Seller analytics search report:
    # cabinet data for WB search queries: visibility, search opens, positions, groups and group products.
    # Requires WB Jam subscription. If the token has no Jam subscription, run with --skip-search-report.
    "RUN_SEARCH_REPORT_API": False,
    "SEARCH_REPORT_DATE_FROM": (date.today() - timedelta(days=30)).isoformat(),
    "SEARCH_REPORT_DATE_TO": date.today().isoformat(),
    "SEARCH_REPORT_POSITION_CLUSTER": "all",  # all, firstHundred, secondHundred, below
    "SEARCH_REPORT_ORDER_FIELD": "openCard",
    "SEARCH_REPORT_ORDER_MODE": "desc",
    "SEARCH_REPORT_INCLUDE_SUBSTITUTED_SKUS": True,
    "SEARCH_REPORT_INCLUDE_SEARCH_TEXTS": True,
    "SEARCH_REPORT_LIMIT": 1000,
    "SEARCH_REPORT_SLEEP_SECONDS": 21,
    "SEARCH_REPORT_MAX_PAGES": 0,  # 0 = unlimited

    # Seller analytics product search texts:
    # top WB search queries for each seller nmId.
    "PRODUCT_SEARCH_TEXTS_DATE_FROM": (date.today() - timedelta(days=30)).isoformat(),
    "PRODUCT_SEARCH_TEXTS_DATE_TO": date.today().isoformat(),
    "PRODUCT_SEARCH_TEXTS_TOP_ORDER_BY": "openCard",
    "PRODUCT_SEARCH_TEXTS_ORDER_FIELD": "openCard",
    "PRODUCT_SEARCH_TEXTS_ORDER_MODE": "desc",
    "PRODUCT_SEARCH_TEXTS_INCLUDE_SUBSTITUTED_SKUS": True,
    "PRODUCT_SEARCH_TEXTS_INCLUDE_SEARCH_TEXTS": True,
    "PRODUCT_SEARCH_TEXTS_LIMIT": 30,  # standard tariff max 30, advanced tariff max 100
    "PRODUCT_SEARCH_TEXTS_BATCH_SIZE": 50,
    "PRODUCT_SEARCH_TEXTS_MAX_NM_IDS": 0,  # 0 = all seller nmIds
    "PRODUCT_SEARCH_TEXTS_MAX_BATCHES": 0,  # 0 = unlimited
    "PRODUCT_SEARCH_TEXTS_SLEEP_SECONDS": 21,

    # Seller analytics product orders by search text:
    # daily orders and product positions for each nmId/search query pair. Max period is 7 days.
    "PRODUCT_ORDERS_DATE_FROM": (date.today() - timedelta(days=6)).isoformat(),
    "PRODUCT_ORDERS_DATE_TO": date.today().isoformat(),
    "PRODUCT_ORDERS_MAX_NM_IDS": 0,  # 0 = all nmIds from product search texts output
    "PRODUCT_ORDERS_MAX_REQUESTS": 0,  # 0 = unlimited
    "PRODUCT_ORDERS_MAX_SEARCH_TEXTS_PER_NM": 30,  # standard tariff max 30, advanced tariff max 100
    "PRODUCT_ORDERS_SLEEP_SECONDS": 21,

    # Advert API campaigns and stats:
    # promotion/count, upd, fullstats and normquery stats. Fullstats max period is 31 days.
    "RUN_ADV_API": True,
    "ADV_DATE_FROM": (date.today() - timedelta(days=30)).isoformat(),
    "ADV_DATE_TO": date.today().isoformat(),
    "ADV_MAX_CAMPAIGNS": 0,
    "ADV_FULLSTATS_BATCH_SIZE": 50,
    "ADV_NORMQUERY_BATCH_SIZE": 100,
    "ADV_SLEEP_FULLSTATS_SECONDS": 21,
    "ADV_SLEEP_NORMQUERY_SECONDS": 6.5,

    # Prices and discounts API:
    "RUN_PRICES_API": True,
    "PRICES_BATCH_SIZE": 1000,
    "PRICES_SLEEP_SECONDS": 0.7,

    # Promotion calendar API:
    "RUN_PROMO_API": True,
    "PROMO_START_DATE_TIME": datetime.combine(date.today(), datetime.min.time()).isoformat(timespec="seconds") + "Z",
    "PROMO_END_DATE_TIME": datetime.combine(date.today() + timedelta(days=60), datetime.max.time()).replace(microsecond=0).isoformat(timespec="seconds") + "Z",
    "PROMO_ALL_PROMO": True,
    "PROMO_FETCH_DETAILS": True,
    "PROMO_FETCH_NOMENCLATURES": True,
    "PROMO_LIMIT": 1000,
    "PROMO_MAX_PAGES": 0,
    "PROMO_SLEEP_SECONDS": 0.7,

    # Seller analytics region-sale report:
    # sales grouped by country/region/city for the selected period. Max period is 31 days.
    "RUN_REGION_SALE_API": True,
    "REGION_SALE_DATE_FROM": (date.today() - timedelta(days=30)).isoformat(),
    "REGION_SALE_DATE_TO": date.today().isoformat(),
    "REGION_SALE_SLEEP_SECONDS": 10.5,

    # Query competition mart from public SERP:
    # demand, top-100 competitors, price corridor, reviews, rating, ads, and Comfort Base position.
    "BUILD_QUERY_COMPETITION_MART": True,
    "QUERY_COMPETITION_FRIEND_NAME": "Comfort Base",
    "QUERY_COMPETITION_TOP_N": 100,
    "QUERY_COMPETITION_HISTORY_ROOTS": [
        r"C:\Users\vivar\wb_baah\output\scheduled\intraday",
    ],

    # True = после official API собрать публичный card.json по всем nm_id продавца.
    # Это важно, чтобы продажи друга связать не только с nm_id,
    # но и с imt_id/chrt_id/характеристиками карточки.
    "PARSE_SELLER_NM_CARD_JSON": True,

    # Локальная таймзона компьютера/скрипта для timestamp без timezone.
    # WB-бизнес-даты дальше нормализуются к Москве.
    "LOCAL_TIMEZONE": "Asia/Yekaterinburg",
}


# =============================================================================
# RUNNER
# =============================================================================


REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = Path(__file__).resolve().parent


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Запуск полного WB pipeline из конфига в этом файле.")
    parser.add_argument("--run-name", default="", help="Переопределить CONFIG['RUN_NAME'] без редактирования файла.")
    parser.add_argument("--skip-public", action="store_true", help="Пропустить публичный парсинг WB.")
    parser.add_argument("--skip-official", action="store_true", help="Пропустить официальный API продавца.")
    parser.add_argument("--skip-search-report", action="store_true", help="Пропустить Jam-only методы Search Report API.")
    parser.add_argument("--skip-seller-card-json", action="store_true", help="Пропустить добор card.json по nm_id продавца.")
    parser.add_argument("--skip-silver", action="store_true", help="Пропустить сборку Silver layer.")
    parser.add_argument("--skip-gold", action="store_true", help="Пропустить сборку Gold layer.")
    parser.add_argument("--region", default="", help="Переопределить CONFIG['DEST_PRESET']: moscow_3_sectors, moscow, regions_core, volga, ural, south.")
    parser.add_argument("--dry-run", action="store_true", help="Только напечатать команды, не выполнять их.")
    return parser.parse_args()


def run_command(command: list[str], dry_run: bool = False) -> None:
    printable = " ".join(f'"{part}"' if " " in str(part) else str(part) for part in command)
    print("=" * 100)
    print(printable)
    if dry_run:
        return
    subprocess.run(command, cwd=REPO_ROOT, check=True)


def ensure_token(config: dict) -> None:
    if not config["RUN_OFFICIAL_API"]:
        return
    token_env = config["SELLER_TOKEN_ENV"]
    if not os.getenv(token_env, "").strip():
        raise SystemExit(
            f"Official API is enabled, but env var {token_env} is empty. "
            f"Set it first or run with --skip-official."
        )


def write_queries_file(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    cleaned = [query.strip() for query in QUERY_LIST if query.strip()]
    if not cleaned:
        raise SystemExit("QUERY_LIST is empty. Add queries at the top of this file.")
    path.write_text("\n".join(cleaned) + "\n", encoding="utf-8")


def count_query_file(path: Path) -> int:
    if not path.exists():
        return 0
    return sum(1 for line in path.read_text(encoding="utf-8", errors="replace").splitlines() if line.strip())


def run_query_preset_discovery(config: dict, bronze_dir: Path, dry_run: bool) -> Path:
    output_dir = bronze_dir / "query_presets"
    command = [
        sys.executable,
        str(SCRIPT_DIR / "discover_query_presets.py"),
        "--input-dir",
        config["QUERY_EXCEL_INPUT_DIR"],
        "--curl-file",
        config["CURL_FILE"],
        "--output-dir",
        str(output_dir),
        "--dest",
        config["PRESET_DISCOVERY_DEST"],
        "--workers",
        str(config["PRESET_DISCOVERY_WORKERS"]),
        "--max-raw-queries",
        str(config["PRESET_DISCOVERY_MAX_RAW_QUERIES"]),
        "--min-query-count",
        str(config["PRESET_SELECTION_MIN_QUERY_COUNT"]),
        "--max-selected-presets",
        str(config["PRESET_SELECTION_MAX_PRESETS"]),
    ]
    if config.get("PRESET_DISCOVERY_XLSX_FILE"):
        command.extend(["--xlsx-file", config["PRESET_DISCOVERY_XLSX_FILE"]])
    if config.get("PRESET_SELECTION_INCLUDE_MERGERS"):
        command.append("--include-mergers")
    for term in config.get("PRESET_SELECTION_FOCUS_TERMS", []):
        command.extend(["--focus-term", term])
    run_command(command, dry_run)
    return output_dir / "selected_queries_for_pipeline.txt"


def csv_delimiter(path: Path) -> str:
    if not path.exists() or path.stat().st_size == 0:
        return ","
    first_line = path.read_text(encoding="utf-8-sig", errors="replace").splitlines()[0]
    return ";" if first_line.count(";") > first_line.count(",") else ","


def stable_hash(value) -> str:
    blob = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def read_csv_rows(path: Path) -> list[dict]:
    if not path.exists() or path.stat().st_size == 0:
        return []
    delimiter = csv_delimiter(path)
    with path.open("r", newline="", encoding="utf-8-sig") as file:
        return list(csv.DictReader(file, delimiter=delimiter))


def write_csv_rows(path: Path, rows: list[dict], fieldnames: list[str] | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if fieldnames is None:
        fieldnames = []
        seen = set()
        for row in rows:
            for key in row:
                if key not in seen:
                    seen.add(key)
                    fieldnames.append(key)
    with path.open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.DictWriter(file, fieldnames=fieldnames, delimiter=";")
        writer.writeheader()
        writer.writerows(rows)


def bronze_row(row: dict, run_id: str, snapshot_ts: str, source_name: str) -> dict:
    payload = dict(row)
    payload.pop("run_id", None)
    payload.pop("snapshot_ts", None)
    payload.pop("source_name", None)
    payload.pop("raw_hash", None)
    return {
        "run_id": run_id,
        "snapshot_ts": snapshot_ts,
        "source_name": source_name,
        "raw_hash": stable_hash(payload),
        **payload,
    }


def materialize_input_csv(source_path: Path, dest_path: Path, source_name: str, run_id: str, snapshot_ts: str, required_columns: list[str]) -> int:
    if not source_path.exists():
        raise SystemExit(f"Mandatory input CSV is missing: {source_path}")
    rows = read_csv_rows(source_path)
    if rows:
        missing = [col for col in required_columns if col not in rows[0]]
        if missing:
            raise SystemExit(f"Input CSV {source_path} is missing columns: {', '.join(missing)}")
    else:
        missing = []
        if source_path.exists():
            header = source_path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
            if header:
                columns = header[0].split(csv_delimiter(source_path))
                missing = [col for col in required_columns if col not in columns]
        if missing:
            raise SystemExit(f"Input CSV {source_path} is missing columns: {', '.join(missing)}")
    contracted = [bronze_row(row, run_id, snapshot_ts, source_name) for row in rows]
    write_csv_rows(dest_path, contracted, ["run_id", "snapshot_ts", "source_name", "raw_hash", *required_columns])
    return len(contracted)


def materialize_input_layer(config: dict, bronze_dir: Path, run_id: str, snapshot_ts: str, dry_run: bool) -> None:
    input_dir = bronze_dir / "input"
    if dry_run:
        print("=" * 100)
        print(f"Would materialize mandatory input layer into {input_dir}")
        return
    input_dir.mkdir(parents=True, exist_ok=True)

    query_source = bronze_dir / "_staging" / "query_frequency" / "wb_search_queries.csv"
    unit_cost_source = bronze_dir / "_staging" / "unit_costs" / "unit_cost_assumptions.csv"
    if not query_source.exists():
        raise SystemExit(f"Missing staged query frequency CSV: {query_source}")
    if not unit_cost_source.exists():
        raise SystemExit(f"Missing staged unit costs CSV: {unit_cost_source}")
    shutil.copy2(query_source, input_dir / "search_queries.csv")
    shutil.copy2(unit_cost_source, input_dir / "unit_costs.csv")

    manual_root = Path(config["QUERY_EXCEL_INPUT_DIR"])
    materialize_input_csv(
        manual_root / "sku_map.csv",
        input_dir / "sku_map.csv",
        "input.sku_map",
        run_id,
        snapshot_ts,
        ["nm_id", "vendor_code", "brand", "sku_group", "width_cm", "height_cm", "set_qty", "is_own_sku", "is_friend_sku", "is_focus_competitor", "launch_priority"],
    )
    materialize_input_csv(
        manual_root / "manual_actions.csv",
        input_dir / "manual_actions.csv",
        "input.manual_actions",
        run_id,
        snapshot_ts,
        ["action_ts", "nm_id", "sku_group", "action_type", "old_value", "new_value", "cost_rub", "comment"],
    )


def organize_public_competitor(bronze_dir: Path, dry_run: bool) -> None:
    public_dir = bronze_dir / "public_competitor" / "public"
    cards_dir = bronze_dir / "public_competitor" / "cards"
    weekly_dir = cards_dir / "weekly"
    if dry_run:
        print("=" * 100)
        print(f"Would organize public competitor cards into {weekly_dir}")
        return
    keep_public = {"serp_products.csv", "query_totals.csv", "serp_summary.csv", "warehouse_distribution.csv"}
    if public_dir.exists():
        for path in public_dir.glob("*.csv"):
            if path.name not in keep_public:
                path.unlink()
    if not cards_dir.exists():
        return
    weekly_dir.mkdir(parents=True, exist_ok=True)
    for path in list(cards_dir.glob("*.csv")):
        shutil.move(str(path), str(weekly_dir / path.name))


def ensure_bronze_contour_dirs(bronze_dir: Path, dry_run: bool) -> None:
    dirs = [
        bronze_dir / "public_competitor" / "public",
        bronze_dir / "public_competitor" / "cards" / "weekly",
        bronze_dir / "input",
        bronze_dir / "official" / "orders",
        bronze_dir / "official" / "sales",
        bronze_dir / "official" / "finance",
        bronze_dir / "official" / "prices",
        bronze_dir / "official" / "content",
        bronze_dir / "official" / "ads",
        bronze_dir / "official" / "promo",
        bronze_dir / "official" / "region_sales",
    ]
    if dry_run:
        print("=" * 100)
        print("Would ensure Bronze contour directories:")
        for path in dirs:
            print(f"  {path}")
        return
    for path in dirs:
        path.mkdir(parents=True, exist_ok=True)


def extract_seller_nm_ids(bronze_dir: Path, output_file: Path) -> int:
    source_patterns = [
        "official/content/wb_content_cards_*.csv",
        "official/finance/wb_sales_reports_detailed_*.csv",
        "official/orders/wb_supplier_orders_*.csv",
        "official/sales/wb_supplier_sales_*.csv",
        "official/prices/wb_sales_funnel_products_*.csv",
        "official/region_sales/wb_sales_funnel_products_history_*.csv",
        "official/ads/wb_search_report_group_items_*.csv",
        "official/ads/wb_search_report_product_search_texts_*.csv",
        "official/ads/wb_search_report_product_orders_items_*.csv",
    ]
    ids: set[str] = set()
    for pattern in source_patterns:
        for path in bronze_dir.glob(pattern):
            delimiter = csv_delimiter(path)
            with path.open("r", newline="", encoding="utf-8-sig") as file:
                reader = csv.DictReader(file, delimiter=delimiter)
                for row in reader:
                    nm = str(row.get("nmID") or row.get("nmId") or row.get("nm_id") or "").strip()
                    if nm and nm != "0":
                        ids.add(nm.removesuffix(".0"))
    output_file.parent.mkdir(parents=True, exist_ok=True)
    output_file.write_text("\n".join(sorted(ids, key=lambda item: int(item))) + ("\n" if ids else ""), encoding="utf-8")
    return len(ids)


def main() -> None:
    args = parse_args()
    config = dict(CONFIG)
    if args.run_name:
        config["RUN_NAME"] = args.run_name
    if args.region:
        config["DEST_PRESET"] = args.region
    if args.skip_official:
        config["RUN_OFFICIAL_API"] = False
    if args.skip_search_report:
        config["RUN_SEARCH_REPORT_API"] = False
    ensure_token(config)

    run_root = REPO_ROOT / "output" / "full_pipeline" / config["RUN_NAME"]
    bronze_dir = run_root / "bronze"
    silver_dir = run_root / "silver"
    gold_dir = run_root / "gold"
    work_dir = run_root / "_work"
    queries_file = work_dir / "queries.txt"
    seller_nm_ids_file = work_dir / "seller_nm_ids.txt"
    bronze_run_id = f"bronze_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
    bronze_snapshot_ts = datetime.now().isoformat(timespec="seconds")
    ensure_bronze_contour_dirs(bronze_dir, args.dry_run)

    query_source = "QUERY_LIST"
    if config.get("USE_QUERY_PRESET_DISCOVERY") and not args.skip_public:
        queries_file = run_query_preset_discovery(config, bronze_dir, args.dry_run)
        query_source = "query_preset_discovery"
    else:
        write_queries_file(queries_file)

    print(f"Run root: {run_root}")
    print(f"Query source: {query_source}")
    if args.dry_run and query_source == "query_preset_discovery":
        print(f"Queries file: {queries_file}")
    else:
        print(f"Queries: {count_query_file(queries_file)}")

    if not args.skip_public:
        public_cmd = [
            sys.executable,
            str(SCRIPT_DIR / "run_wb_competitor_intel.py"),
            "--queries-file",
            str(queries_file),
            "--curl-file",
            config["CURL_FILE"],
            "--dest-preset",
            config["DEST_PRESET"],
            "--collection-profile",
            config["PUBLIC_COLLECTION_PROFILE"],
            "--pages",
            str(config["PUBLIC_PAGES"]),
            "--tail-pages",
            str(config["TAIL_PAGES"]),
            "--tail-max-page",
            str(config["TAIL_MAX_PAGE"]),
            "--tail-probe-pages",
            str(config["TAIL_PROBE_PAGES"]),
            "--top-n-cards",
            str(config["TOP_N_CARDS"]),
            "--tail-n-cards",
            str(config["TAIL_N_CARDS"]),
            "--random-tail-n-cards",
            str(config["RANDOM_TAIL_N_CARDS"]),
            "--max-deep-cards",
            str(config["MAX_DEEP_CARDS"]),
            "--random-seed",
            str(config["RANDOM_SEED"]),
            "--feedback-limit",
            str(config["FEEDBACK_LIMIT"]),
            "--output-dir",
            str(bronze_dir / "public_competitor"),
            "--skip-official",
            "--sleep-pages",
            str(config["SLEEP_PAGES"]),
            "--sleep-queries",
            str(config["SLEEP_QUERIES"]),
            "--sleep-cards",
            str(config["SLEEP_CARDS"]),
        ]
        if config["CARD_JSON_ONLY"]:
            public_cmd.append("--card-json-only")
        run_command(public_cmd, args.dry_run)
        organize_public_competitor(bronze_dir, args.dry_run)

    run_command(
        [
            sys.executable,
            str(SCRIPT_DIR / "import_wb_search_queries_excel.py"),
            "--input-dir",
            config["QUERY_EXCEL_INPUT_DIR"],
            "--output-dir",
            str(bronze_dir / "_staging" / "query_frequency"),
        ],
        args.dry_run,
    )

    run_command(
        [
            sys.executable,
            str(SCRIPT_DIR / "import_unit_costs_excel.py"),
            "--xlsx-file",
            config["UNIT_COSTS_XLSX"],
            "--output-dir",
            str(bronze_dir / "_staging" / "unit_costs"),
        ],
        args.dry_run,
    )
    materialize_input_layer(config, bronze_dir, bronze_run_id, bronze_snapshot_ts, args.dry_run)

    if config["BUILD_QUERY_COMPETITION_MART"] and not args.skip_public:
        query_competition_cmd = [
            sys.executable,
            str(SCRIPT_DIR / "build_query_competition_mart.py"),
            "--bronze-dir",
            str(bronze_dir),
            "--query-frequency-csv",
            str(bronze_dir / "input" / "search_queries.csv"),
            "--friend-name",
            config["QUERY_COMPETITION_FRIEND_NAME"],
            "--top-n",
            str(config["QUERY_COMPETITION_TOP_N"]),
            "--output-dir",
            str(bronze_dir / "query_competition_mart"),
        ]
        for history_root in config["QUERY_COMPETITION_HISTORY_ROOTS"]:
            query_competition_cmd.extend(["--history-root", history_root])
        query_competition_cmd.extend(["--history-root", str(bronze_dir)])
        run_command(query_competition_cmd, args.dry_run)

    if config["RUN_OFFICIAL_API"]:
        token_owner = config["SELLER_TOKEN_OWNER"]
        token_env = config["SELLER_TOKEN_ENV"]
        if config["RUN_CONTENT_CARDS_API"]:
            run_command(
                [
                    sys.executable,
                    str(SCRIPT_DIR / "run_wb_content_cards_list.py"),
                    "--token-owner",
                    token_owner,
                    "--token-env",
                    token_env,
                    "--limit",
                    str(config["CONTENT_CARDS_LIMIT"]),
                    "--max-pages",
                    str(config["CONTENT_CARDS_MAX_PAGES"]),
                    "--sleep-seconds",
                    str(config["CONTENT_CARDS_SLEEP_SECONDS"]),
                    "--output-dir",
                    str(bronze_dir / "official" / "content"),
                    "--save-raw-pages",
                ],
                args.dry_run,
            )
        run_command(
            [
                sys.executable,
                str(SCRIPT_DIR / "run_wb_finance_sales_reports.py"),
                "--token-owner",
                token_owner,
                "--token-env",
                token_env,
                "--date-from",
                config["FINANCE_DATE_FROM"],
                "--date-to",
                config["FINANCE_DATE_TO"],
                "--period",
                config["FINANCE_PERIOD"],
                "--limit",
                str(config["FINANCE_LIMIT"]),
                "--sleep-seconds",
                str(config["FINANCE_SLEEP_SECONDS"]),
                "--max-pages",
                str(config["FINANCE_MAX_PAGES"]),
                "--output-dir",
                str(bronze_dir / "official" / "finance"),
                "--save-raw-pages",
            ],
            args.dry_run,
        )
        run_command(
            [
                sys.executable,
                str(SCRIPT_DIR / "run_wb_statistics_orders.py"),
                "--token-owner",
                token_owner,
                "--token-env",
                token_env,
                "--date-from",
                config["STATISTICS_DATE_FROM"],
                "--flag",
                str(config["STATISTICS_FLAG"]),
                "--sleep-seconds",
                str(config["STATISTICS_SLEEP_SECONDS"]),
                "--max-pages",
                str(config["STATISTICS_MAX_PAGES"]),
                "--output-dir",
                str(bronze_dir / "official" / "orders"),
                "--save-raw-pages",
            ],
            args.dry_run,
        )
        run_command(
            [
                sys.executable,
                str(SCRIPT_DIR / "run_wb_statistics_sales.py"),
                "--token-owner",
                token_owner,
                "--token-env",
                token_env,
                "--date-from",
                config["STATISTICS_DATE_FROM"],
                "--flag",
                str(config["STATISTICS_FLAG"]),
                "--sleep-seconds",
                str(config["STATISTICS_SLEEP_SECONDS"]),
                "--max-pages",
                str(config["STATISTICS_MAX_PAGES"]),
                "--output-dir",
                str(bronze_dir / "official" / "sales"),
                "--save-raw-pages",
            ],
            args.dry_run,
        )
        run_command(
            [
                sys.executable,
                str(SCRIPT_DIR / "run_wb_sales_funnel_products.py"),
                "--token-owner",
                token_owner,
                "--token-env",
                token_env,
                "--date-from",
                config["SALES_FUNNEL_DATE_FROM"],
                "--date-to",
                config["SALES_FUNNEL_DATE_TO"],
                "--limit",
                str(config["SALES_FUNNEL_LIMIT"]),
                "--sleep-seconds",
                str(config["SALES_FUNNEL_SLEEP_SECONDS"]),
                "--max-pages",
                str(config["SALES_FUNNEL_MAX_PAGES"]),
                "--output-dir",
                str(bronze_dir / "official" / "prices"),
                "--save-raw-pages",
            ],
            args.dry_run,
        )
        if args.dry_run:
            print("=" * 100)
            print(f"Would extract seller nm_ids into {seller_nm_ids_file}")
        else:
            count = extract_seller_nm_ids(bronze_dir, seller_nm_ids_file)
            print(f"Seller nm_id count for sales funnel history: {count}")
        if config["RUN_PRICES_API"]:
            run_command(
                [
                    sys.executable,
                    str(SCRIPT_DIR / "run_wb_prices_goods_filter.py"),
                    "--token-owner",
                    token_owner,
                    "--token-env",
                    token_env,
                    "--nm-ids-file",
                    str(seller_nm_ids_file),
                    "--batch-size",
                    str(config["PRICES_BATCH_SIZE"]),
                    "--sleep-seconds",
                    str(config["PRICES_SLEEP_SECONDS"]),
                    "--output-dir",
                    str(bronze_dir / "official" / "prices"),
                    "--save-raw-pages",
                ],
                args.dry_run,
            )
        if config["RUN_PROMO_API"]:
            promo_cmd = [
                sys.executable,
                str(SCRIPT_DIR / "run_wb_promo_calendar.py"),
                "--token-owner",
                token_owner,
                "--token-env",
                token_env,
                "--start-date-time",
                config["PROMO_START_DATE_TIME"],
                "--end-date-time",
                config["PROMO_END_DATE_TIME"],
                "--limit",
                str(config["PROMO_LIMIT"]),
                "--max-pages",
                str(config["PROMO_MAX_PAGES"]),
                "--sleep-seconds",
                str(config["PROMO_SLEEP_SECONDS"]),
                "--output-dir",
                str(bronze_dir / "official" / "promo"),
                "--save-raw-pages",
            ]
            if config["PROMO_ALL_PROMO"]:
                promo_cmd.append("--all-promo")
            if config["PROMO_FETCH_DETAILS"]:
                promo_cmd.append("--fetch-details")
            if config["PROMO_FETCH_NOMENCLATURES"]:
                promo_cmd.append("--fetch-nomenclatures")
            run_command(promo_cmd, args.dry_run)
        if config["RUN_REGION_SALE_API"]:
            run_command(
                [
                    sys.executable,
                    str(SCRIPT_DIR / "run_wb_region_sale_report.py"),
                    "--token-owner",
                    token_owner,
                    "--token-env",
                    token_env,
                    "--date-from",
                    config["REGION_SALE_DATE_FROM"],
                    "--date-to",
                    config["REGION_SALE_DATE_TO"],
                    "--sleep-seconds",
                    str(config["REGION_SALE_SLEEP_SECONDS"]),
                    "--output-dir",
                    str(bronze_dir / "official" / "region_sales"),
                    "--save-raw-pages",
                ],
                args.dry_run,
            )
        run_command(
            [
                sys.executable,
                str(SCRIPT_DIR / "run_wb_sales_funnel_history.py"),
                "--token-owner",
                token_owner,
                "--token-env",
                token_env,
                "--nm-ids-file",
                str(seller_nm_ids_file),
                "--date-from",
                config["SALES_FUNNEL_HISTORY_DATE_FROM"],
                "--date-to",
                config["SALES_FUNNEL_HISTORY_DATE_TO"],
                "--aggregation-level",
                config["SALES_FUNNEL_HISTORY_AGGREGATION"],
                "--batch-size",
                str(config["SALES_FUNNEL_HISTORY_BATCH_SIZE"]),
                "--max-nm-ids",
                str(config["SALES_FUNNEL_HISTORY_MAX_NM_IDS"]),
                "--max-batches",
                str(config["SALES_FUNNEL_HISTORY_MAX_BATCHES"]),
                "--sleep-seconds",
                str(config["SALES_FUNNEL_HISTORY_SLEEP_SECONDS"]),
                "--output-dir",
                str(bronze_dir / "official" / "region_sales"),
                "--save-raw-pages",
            ],
            args.dry_run,
        )
        if config["RUN_ADV_API"]:
            run_command(
                [
                    sys.executable,
                    str(SCRIPT_DIR / "run_wb_adv_campaigns.py"),
                    "--token-owner",
                    token_owner,
                    "--token-env",
                    token_env,
                    "--date-from",
                    config["ADV_DATE_FROM"],
                    "--date-to",
                    config["ADV_DATE_TO"],
                    "--max-campaigns",
                    str(config["ADV_MAX_CAMPAIGNS"]),
                    "--fullstats-batch-size",
                    str(config["ADV_FULLSTATS_BATCH_SIZE"]),
                    "--normquery-batch-size",
                    str(config["ADV_NORMQUERY_BATCH_SIZE"]),
                    "--sleep-fullstats-seconds",
                    str(config["ADV_SLEEP_FULLSTATS_SECONDS"]),
                    "--sleep-normquery-seconds",
                    str(config["ADV_SLEEP_NORMQUERY_SECONDS"]),
                    "--output-dir",
                    str(bronze_dir / "official" / "ads"),
                    "--save-raw-pages",
                ],
                args.dry_run,
            )
        if config["RUN_SEARCH_REPORT_API"]:
            search_report_cmd = [
                sys.executable,
                str(SCRIPT_DIR / "run_wb_search_report.py"),
                "--token-owner",
                token_owner,
                "--token-env",
                token_env,
                "--date-from",
                config["SEARCH_REPORT_DATE_FROM"],
                "--date-to",
                config["SEARCH_REPORT_DATE_TO"],
                "--position-cluster",
                config["SEARCH_REPORT_POSITION_CLUSTER"],
                "--order-field",
                config["SEARCH_REPORT_ORDER_FIELD"],
                "--order-mode",
                config["SEARCH_REPORT_ORDER_MODE"],
                "--limit",
                str(config["SEARCH_REPORT_LIMIT"]),
                "--sleep-seconds",
                str(config["SEARCH_REPORT_SLEEP_SECONDS"]),
                "--max-pages",
                str(config["SEARCH_REPORT_MAX_PAGES"]),
                "--output-dir",
                str(bronze_dir / "official" / "ads"),
                "--save-raw-pages",
            ]
            if not config["SEARCH_REPORT_INCLUDE_SUBSTITUTED_SKUS"]:
                search_report_cmd.append("--exclude-substituted-skus")
            if not config["SEARCH_REPORT_INCLUDE_SEARCH_TEXTS"]:
                search_report_cmd.append("--exclude-search-texts")
            run_command(search_report_cmd, args.dry_run)
            product_texts_cmd = [
                sys.executable,
                str(SCRIPT_DIR / "run_wb_search_report_product_texts.py"),
                "--token-owner",
                token_owner,
                "--token-env",
                token_env,
                "--nm-ids-file",
                str(seller_nm_ids_file),
                "--date-from",
                config["PRODUCT_SEARCH_TEXTS_DATE_FROM"],
                "--date-to",
                config["PRODUCT_SEARCH_TEXTS_DATE_TO"],
                "--top-order-by",
                config["PRODUCT_SEARCH_TEXTS_TOP_ORDER_BY"],
                "--order-field",
                config["PRODUCT_SEARCH_TEXTS_ORDER_FIELD"],
                "--order-mode",
                config["PRODUCT_SEARCH_TEXTS_ORDER_MODE"],
                "--limit",
                str(config["PRODUCT_SEARCH_TEXTS_LIMIT"]),
                "--batch-size",
                str(config["PRODUCT_SEARCH_TEXTS_BATCH_SIZE"]),
                "--max-nm-ids",
                str(config["PRODUCT_SEARCH_TEXTS_MAX_NM_IDS"]),
                "--max-batches",
                str(config["PRODUCT_SEARCH_TEXTS_MAX_BATCHES"]),
                "--sleep-seconds",
                str(config["PRODUCT_SEARCH_TEXTS_SLEEP_SECONDS"]),
                "--output-dir",
                str(bronze_dir / "official" / "ads"),
                "--save-raw-pages",
            ]
            if not config["PRODUCT_SEARCH_TEXTS_INCLUDE_SUBSTITUTED_SKUS"]:
                product_texts_cmd.append("--exclude-substituted-skus")
            if not config["PRODUCT_SEARCH_TEXTS_INCLUDE_SEARCH_TEXTS"]:
                product_texts_cmd.append("--exclude-search-texts")
            run_command(product_texts_cmd, args.dry_run)
            run_command(
                [
                    sys.executable,
                    str(SCRIPT_DIR / "run_wb_search_report_product_orders.py"),
                    "--token-owner",
                    token_owner,
                    "--token-env",
                    token_env,
                    "--source-product-texts-dir",
                    str(bronze_dir / "official" / "ads"),
                    "--date-from",
                    config["PRODUCT_ORDERS_DATE_FROM"],
                    "--date-to",
                    config["PRODUCT_ORDERS_DATE_TO"],
                    "--max-nm-ids",
                    str(config["PRODUCT_ORDERS_MAX_NM_IDS"]),
                    "--max-requests",
                    str(config["PRODUCT_ORDERS_MAX_REQUESTS"]),
                    "--max-search-texts-per-nm",
                    str(config["PRODUCT_ORDERS_MAX_SEARCH_TEXTS_PER_NM"]),
                    "--sleep-seconds",
                    str(config["PRODUCT_ORDERS_SLEEP_SECONDS"]),
                    "--output-dir",
                    str(bronze_dir / "official" / "ads"),
                    "--save-raw-pages",
                ],
                args.dry_run,
            )
        else:
            print("=" * 100)
            print("Skipping Search Report API collectors because RUN_SEARCH_REPORT_API=False.")

    if config["PARSE_SELLER_NM_CARD_JSON"] and config["RUN_OFFICIAL_API"] and not args.skip_seller_card_json:
        if args.dry_run:
            print("=" * 100)
            print(f"Would extract seller nm_ids into {seller_nm_ids_file}")
        else:
            count = extract_seller_nm_ids(bronze_dir, seller_nm_ids_file)
            print(f"Seller nm_id count: {count}")
        run_command(
            [
                sys.executable,
                str(SCRIPT_DIR / "run_wb_competitor_intel.py"),
                "--nm-ids-file",
                str(seller_nm_ids_file),
                "--curl-file",
                config["CURL_FILE"],
                "--card-json-only",
                "--skip-official",
                "--output-dir",
                str(bronze_dir / "seller_public_cardjson"),
                "--sleep-cards",
                str(config["SLEEP_CARDS"]),
            ],
            args.dry_run,
        )

    if not args.skip_silver:
        run_command(
            [
                sys.executable,
                str(SCRIPT_DIR / "build_silver_layer.py"),
                "--bronze-dir",
                str(bronze_dir),
                "--output-dir",
                str(silver_dir),
                "--local-timezone",
                config["LOCAL_TIMEZONE"],
            ],
            args.dry_run,
        )

    if not args.skip_gold:
        run_command(
            [
                sys.executable,
                str(SCRIPT_DIR / "build_gold_layer.py"),
                "--silver-dir",
                str(silver_dir),
                "--bronze-dir",
                str(bronze_dir),
                "--input-dir",
                config["QUERY_EXCEL_INPUT_DIR"],
                "--output-dir",
                str(gold_dir),
            ],
            args.dry_run,
        )

    print("=" * 100)
    print("Pipeline complete.")
    print(f"Bronze: {bronze_dir}")
    print(f"Silver: {silver_dir}")
    print(f"Gold:   {gold_dir}")


if __name__ == "__main__":
    main()
