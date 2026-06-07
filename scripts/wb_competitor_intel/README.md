# WB Competitor Intel

Сборщик конкурентных данных Wildberries по поисковым запросам. Текущий рабочий режим: сохраняем результат в CSV/JSON на диск. Загрузку в PostgreSQL пока не используем.

## Data Product Roadmap

Проект дальше строится не как один парсер и не как одна модель, а как data product с тремя аналитическими направлениями:

- Ниша и матрица: что продавать, какие размеры, какие запросы, какие регионы и склады.
- Продажи и драйверы карточки: что влияет на продажи: цена, отзывы, позиция, фото, склад, остатки, реклама.
- Прибыль: какие SKU не просто продаются, а дают маржу после комиссии, логистики, рекламы, возвратов и себестоимости.

## Bronze Layer Contract

Bronze слой ничего не анализирует и не чистит. Его задача — сохранять историю как есть, но с техническими ключами, чтобы данные можно было связывать между запусками.

Каждый CSV-слой должен иметь:

- `run_id`: уникальный id запуска.
- `snapshot_ts`: точное время среза/импорта.
- `source_name`: источник внутри data product, например `public.serp_products`, `statistics.sales`, `query_frequency.wb_search_queries_excel`.
- `raw_hash`: SHA-256 хэш строки без технических Bronze-полей.

Для основного публичного WB-парсера эти поля автоматически добавляются во все CSV через общий `write_csv`. Для дополнительных слоев они добавляются в соответствующих импортёрах:

- `run_wb_finance_sales_reports.py`
- `run_wb_statistics_orders.py`
- `run_wb_statistics_sales.py`
- `run_wb_prices_goods_filter.py`
- `run_wb_promo_calendar.py`
- `run_wb_region_sale_report.py`
- `run_wb_adv_campaigns.py`
- `import_wb_search_queries_excel.py`
- `import_unit_costs_excel.py`

`run_manifest.json` также содержит `run_id` и `snapshot_ts`, чтобы любой CSV можно было связать с параметрами запуска.

Канонический Bronze-контур full pipeline:

```text
bronze/
  public_competitor/
    public/
      serp_products.csv
      query_totals.csv
      serp_summary.csv
      warehouse_distribution.csv
    cards/
      weekly/
        card_products.csv
        card_stocks.csv
        card_json_fields.csv
        seo_options.csv
        feedback_texts.csv

  input/
    search_queries.csv
    unit_costs.csv
    sku_map.csv
    manual_actions.csv

  official/
    orders/
    sales/
    finance/
    content/
    prices/
    ads/
    promo/
    region_sales/
```

`bronze/_staging/` может появляться как техническая зона импорта, но downstream-слои должны читать канонические ветки выше.

Обязательные бизнес-ключи, где применимо:

- `query`
- `dest`
- `page`
- `page_zone`
- `nm_id` / `nmId`
- `srid`
- `saleID`
- `token_owner`
- `period_grain`

## Что делает скрипт

`run_wb_competitor_intel.py` собирает несколько слоев данных:

- SERP: товары в выдаче, позиции, рекламный статус, цены, скидки, остатки, сроки доставки, склады.
- SERP summary: агрегаты по `query + dest`, включая общий объем выдачи `total_catalog`.
- Query totals: отдельный журнал количества найденных товаров по каждой странице и региону.
- Card detail: быстрые данные карточки из `/u-card`, включая варианты и остатки по складам.
- Card JSON: полный публичный `basket-XX/.../card.json` по `nm_id`.
- Dynamic JSON fields: все поля из `card.json`, включая новые и разные поля у разных карточек.
- SEO options: характеристики карточки из `options` и `grouped_options`.
- Tail exploration: выбор карточек не только из топа, но и из хвоста выдачи.
- Region coverage: Москва по зонам, Татарстан, Свердловская область через preset `regions_core`.

Дополнительные CSV-слои:

- WB search query analytics Excel: частотность пользовательских поисковых запросов за квартал.
- Unit cost Excel: твоя себестоимость изготовления продукции и справочные post-sale расходы.
- WB Finance API: реальные финансовые отчеты продаж.
- WB Statistics API orders: оперативные заказы.
- WB Statistics API sales: оперативные продажи и возвраты.
- WB Discounts and Prices API: официальные цены, скидки, WB Club price и B2B-пороги по `nmID`.
- WB Promotion Calendar API: список акций, детали акций и товары, доступные/участвующие в акции.
- WB Region Sale API: отчет продаж по странам, регионам, городам и федеральным округам.
- WB Advert API: рекламные кампании, затраты, fullstats и поисковые кластеры.

## Official prices and promo collectors

Получить официальные цены и скидки по списку WB-артикулов:

```powershell
python scripts\wb_competitor_intel\run_wb_prices_goods_filter.py `
  --token-owner friend `
  --nm-ids-file output\full_pipeline_runs\RUN_NAME\seller_nm_ids.txt `
  --output-dir output\prices_goods_filter\friend
```

Подготовить задачу изменения цен/скидок без отправки в WB:

```powershell
python scripts\wb_competitor_intel\run_wb_prices_goods_filter.py `
  --token-owner friend `
  --mode upload `
  --upload-csv scripts\wb_competitor_intel\input\price_upload.csv `
  --output-dir output\prices_upload\friend
```

Реальная отправка в WB требует явный флаг `--apply`.

Собрать календарь акций, детали и номенклатуры:

```powershell
python scripts\wb_competitor_intel\run_wb_promo_calendar.py `
  --token-owner friend `
  --start-date-time 2026-06-01T00:00:00Z `
  --end-date-time 2026-08-01T23:59:59Z `
  --all-promo `
  --fetch-details `
  --fetch-nomenclatures `
  --output-dir output\promo_calendar\friend
```

Собрать отчет продаж по регионам за период до 31 дня:

```powershell
python scripts\wb_competitor_intel\run_wb_region_sale_report.py `
  --token-owner friend `
  --date-from 2026-06-01 `
  --date-to 2026-06-30 `
  --output-dir output\region_sale_report\friend
```

Собрать рекламные кампании, затраты, fullstats и поисковые кластеры:

```powershell
python scripts\wb_competitor_intel\run_wb_adv_campaigns.py `
  --token-owner friend `
  --date-from 2026-06-01 `
  --date-to 2026-06-30 `
  --output-dir output\adv_campaigns\friend `
  --save-raw-pages
```

Для этого нужен токен WB категории `Продвижение`. Fullstats и upd режутся на периоды до 31 дня; fullstats запрашивается пачками до 50 кампаний, normquery stats — пачками до 100 пар `advert_id + nm_id`.

## 4-hour intraday control loop

Every 4 hours the scheduled intraday job now runs `run_intraday_control_pipeline.py` instead of only the public parser.

It collects:

- public `public_intraday`: `serp_products`, `query_totals`, `serp_summary`, `warehouse_distribution`;
- mandatory input: search queries, unit costs, SKU map, manual actions;
- official content cards list as the authoritative seller `nmID` catalog for downstream official calls;
- official orders and sales;
- official prices;
- official ads;
- official promo;
- Silver;
- Gold;
- Excel report `output/reports/daily_wb_control_YYYYMMDD.xlsx`.

Gold also writes control-quality outputs:

- `data_quality_report.csv`: rows, freshness, errors and status for key Bronze/Silver/Input/Gold sources.
- `mart_intraday_serp_change.csv`: first/latest/best/worst/average SERP position and price movement inside the day.
- `mart_query_coverage.csv`: how much raw Excel query demand is covered by selected parsing presets.

Decision marts include confidence flags where relevant: `data_confidence`, `profit_confidence`, `ad_confidence`, `impact_confidence`. The Excel report sheet `8_alerts` includes `severity`, `confidence`, `source_freshness_hours`, `recommended_action` and `reason`.

Manual run:

```powershell
python scripts\wb_competitor_intel\run_intraday_control_pipeline.py `
  --run-name intraday_control_manual `
  --curl-file C:\Users\vivar\Downloads\wb_curl.txt `
  --token-owner friend_tulle `
  --token-env WB_FRIEND_TULLE_TOKEN `
  --region regions_core `
  --pages 3 `
  --skip-search-report
```

By default this reads raw WB query Excel files from `input/`, runs preset discovery, writes `bronze/query_presets/selected_queries_for_pipeline.txt`, and only then starts `public_intraday`. `--queries-file` is only a debug override.

Weekly or bi-weekly remains for deep cards: `weekly_cards`, deep cards, `card.json`, `seo_options`, `feedback_texts`, `suggests`, `serp_filters`.

Finance detailed and region-sale are intentionally weekly, not every 4 hours. They run from `schedule/run_weekly.ps1` together with weekly cards. Finance uses a 90-day lookback by default; region-sale uses a 30-day lookback because WB limits that report to 31 days.

Monthly review remains for matrix review, query expansion, new SKU candidates and competitor refresh.

Intraday snapshots should not be collapsed away. Keep `run_id` and `snapshot_ts` for every 4-hour run; daily marts can use both latest snapshot and intraday aggregates such as average position, best/worst position and first-to-last delta.

## Обязательный input слой

Gold build считает `scripts/wb_competitor_intel/input` обязательным бизнес-слоем. Без него SERP остается просто позициями без веса спроса, себестоимости и контекста действий.

Обязательные файлы:

- `input/search_queries/*.xlsx` или `input/*.xlsx`: частотка WB.
- `input/sebestoimost.xlsx`: Excel себестоимости.
- `input/unit_costs_manual.csv`: нормализованная себестоимость по `sku_group`.
- `input/sku_map.csv`: связь `nm_id` с бизнес-группами SKU.
- `input/manual_actions.csv`: журнал ручных действий.

Gold каждый запуск пишет нормализованную копию в `gold/input/` и использует ее в витринах.

## Частотность поисковых запросов из Excel WB

Файлы со страницы WB “Поисковые запросы” складываем сюда:

```text
scripts/wb_competitor_intel/input/
```

Например:

```text
scripts/wb_competitor_intel/input/2-6-2026 Поисковые запросы на WB с 04-03-2026 по 01-06-2026.xlsx
scripts/wb_competitor_intel/input/2-6-2026 запросы_месяц с 03-05-2026 по 01-06-2026.xlsx
scripts/wb_competitor_intel/input/2-6-2026 запросы_неделя с 26-05-2026 по 01-06-2026.xlsx
scripts/wb_competitor_intel/input/2-6-2026 запросы_вчера с 01-06-2026 по 01-06-2026.xlsx
```

Импортёр:

```text
scripts/wb_competitor_intel/import_wb_search_queries_excel.py
```

Запуск для всех `.xlsx` из папки `input`:

```powershell
python scripts\wb_competitor_intel\import_wb_search_queries_excel.py
```

Запуск для конкретного файла:

```powershell
python scripts\wb_competitor_intel\import_wb_search_queries_excel.py `
  --xlsx-file "C:\Users\vivar\wb_baah\scripts\wb_competitor_intel\input\2-6-2026 Поисковые запросы на WB с 04-03-2026 по 01-06-2026.xlsx"
```

Выход:

```text
output/search_queries_excel/run_YYYYMMDD_HHMMSS/
  wb_search_queries.csv
  run_manifest.json
```

Скрипт читает лист `Детальная информация`. Период пытается взять из имени файла: `с 04-03-2026 по 01-06-2026` -> `2026-03-04..2026-06-01`.

Если в папке лежат несколько файлов за разные окна, они попадут в один CSV. Тип окна определяется из имени файла и длительности периода:

- `yesterday`: файл содержит `вчера` или период 1 день;
- `week`: файл содержит `неделя` или период около 7 дней;
- `month`: файл содержит `месяц` или период около 30 дней;
- `quarter`: файл содержит `Поисковые запросы на WB`/`квартал` или период около 90 дней;
- `custom`: все остальные окна.

Ключевые поля итогового CSV:

- `period_from`
- `period_to`
- `period_grain`
- `period_days`
- `search_query`
- `query_count`
- `query_count_prev`
- `query_count_delta`
- `query_count_delta_percent`
- `avg_queries_per_day`
- `avg_queries_per_day_prev`
- `avg_queries_per_day_delta`
- `avg_queries_per_day_delta_percent`
- `top_order_subject`

Этот слой нужен как внешний спрос: через него можно приоритизировать head/mid/tail запросы, выбирать запросы для intraday/weekly парсинга и добавлять частотность как признак модели.

## Себестоимость изготовления из Excel

Файл себестоимости лежит здесь:

```text
scripts/wb_competitor_intel/input/sebestoimost.xlsx
```

Импортёр:

```text
scripts/wb_competitor_intel/import_unit_costs_excel.py
```

Запуск:

```powershell
python scripts\wb_competitor_intel\import_unit_costs_excel.py
```

Выход:

```text
output/unit_costs/run_YYYYMMDD_HHMMSS/
  unit_cost_assumptions.csv
  run_manifest.json
```

Текущая структура файла:

- `Категория расходов`
- `Сумма,руб`
- `Процент`
- `Тип расхода`
- `Как считать`

В CSV добавляется поле `cost_scope`:

- `controllable_production`: расходы `до продажи`, то есть твоя управляемая производственная себестоимость;
- `marketplace_post_sale`: расходы `после продаж`, то есть комиссии, логистика WB, налоги, реклама, хранение и удержания.

Важно: для будущей модели “до продажи” — это то, что ты реально контролируешь при изготовлении продукции. Расходы “после продаж” пока храним как справочные предположения, но дальше будем заменять и уточнять их фактом из `statistics_orders`, `statistics_sales` и `finance detailed`.

## Нормализованные manual input CSV

`input/unit_costs_manual.csv`:

- `sku_group`
- `width_cm`
- `height_cm`
- `set_qty`
- `fabric_cost`
- `sewing_cost`
- `packaging_cost`
- `label_cost`
- `delivery_to_wb_cost`
- `cogs_total`

`input/sku_map.csv`:

- `nm_id`
- `vendor_code`
- `brand`
- `sku_group`
- `width_cm`
- `height_cm`
- `set_qty`
- `is_own_sku`
- `is_friend_sku`
- `is_focus_competitor`
- `launch_priority`

`input/manual_actions.csv`:

- `action_ts`
- `nm_id`
- `sku_group`
- `action_type`
- `old_value`
- `new_value`
- `cost_rub`
- `comment`

Рекомендуемые `action_type`: `price_change`, `ad_start`, `ad_pause`, `ad_budget_change`, `ad_bid_change`, `promo_join`, `promo_exit`, `stock_supply`, `warehouse_supply`, `seo_title_change`, `photo_change`, `description_change`, `new_sku_launch`.

## Главные режимы сбора

### Public intraday

Частый легкий сбор каждые 4 часа.

Собирает:

- `public/serp_products.csv`
- `public/query_totals.csv`
- `public/serp_summary.csv`
- `public/warehouse_distribution.csv`

Не собирает card-слои: `selected_top_cards`, `card_products`, `card_stocks`, `card_warehouse_distribution`, `card.json`, SEO, отзывы, related, questions, suppliers.

Флаг:

```powershell
--collection-profile public_intraday
```

Профиль автоматически включает:

- `--skip-serp-enrichment`
- `--skip-cards`
- `--feedback-limit 0`

### Intraday legacy

Старый профиль `intraday` оставлен для совместимости. Он по-прежнему собирает легкие `/u-card` CSV:

- `cards/selected_top_cards.csv`
- `cards/card_products.csv`
- `cards/card_stocks.csv`
- `cards/card_warehouse_distribution.csv`

### Weekly cards

Глубокий сбор раз в неделю по понедельникам.

Собирает:

- head pages: первые страницы выдачи;
- tail pages: доступный хвост выдачи;
- `top`, `tail`, `random_tail` карточки для deep parsing;
- дедупнутые `nm_id` перед `card.json`;
- полный `card.json`;
- все динамические поля из `card.json`;
- SEO-характеристики.

Флаг:

```powershell
--collection-profile weekly_cards
```

`weekly_cards` собирает `/u-card`, stocks, `card.json`, SEO и feedback CSV, но пропускает более медленные P3-слои: related, questions, suppliers, site paths.

## Реальные продажи по WB Finance API

Для слоя реальных продаж добавлен отдельный скрипт:

```text
scripts/wb_competitor_intel/run_wb_finance_sales_reports.py
```

Он забирает метод:

```text
https://finance-api.wildberries.ru/api/finance/v1/sales-reports/detailed
```

и сохраняет результат в CSV. Токены в код не записываются. Каждый токен задается через владельца и переменную окружения.

Пример для своего кабинета:

```powershell
$env:WB_FINANCE_SELF_TOKEN="вставь_токен"

python scripts\wb_competitor_intel\run_wb_finance_sales_reports.py `
  --token-owner self `
  --token-env WB_FINANCE_SELF_TOKEN `
  --date-from 2024-05-01 `
  --date-to 2026-06-02 `
  --period weekly
```

Пример для друга:

```powershell
$env:WB_FINANCE_FRIEND_TULLE_TOKEN="вставь_токен_друга"

python scripts\wb_competitor_intel\run_wb_finance_sales_reports.py `
  --token-owner friend_tulle `
  --token-env WB_FINANCE_FRIEND_TULLE_TOKEN `
  --date-from 2024-05-01 `
  --date-to 2026-06-02 `
  --period weekly
```

Можно хранить карту владельцев в CSV без токенов:

```text
scripts/wb_competitor_intel/examples/token_owners.example.csv
```

Скопируй его в локальный файл, который не попадет в git:

```powershell
Copy-Item `
  scripts\wb_competitor_intel\examples\token_owners.example.csv `
  scripts\wb_competitor_intel\token_owners.local.csv
```

Пример запуска через файл:

```powershell
python scripts\wb_competitor_intel\run_wb_finance_sales_reports.py `
  --token-owner friend_tulle `
  --tokens-file scripts\wb_competitor_intel\token_owners.local.csv `
  --date-from 2024-05-01 `
  --date-to 2026-06-02 `
  --period weekly
```

Выход:

```text
output/finance_sales_reports/<token_owner>/run_YYYYMMDD_HHMMSS/
  wb_sales_reports_detailed_<token_owner>_<date_from>_<date_to>.csv
  run_manifest.json
  raw/
```

В CSV добавляются служебные поля:

- `token_owner`
- `token_env`
- `request_date_from`
- `request_date_to`
- `request_period`
- `fetched_at`
- `page`

Так можно одновременно хранить свои данные и данные друга, не смешивая кабинеты.

Важно: сегодня 2026-06-02. Если указать `--date-to` позже сегодняшней даты, скрипт по умолчанию обрежет дату до сегодняшней. Чтобы разрешить будущую дату явно, добавь `--allow-future-date`.

## Быстрый ручной запуск

Из корня проекта:

Для полного 4-hour control loop используйте `run_intraday_control_pipeline.py` из раздела выше. Команда ниже запускает только низкоуровневый public parser без official/Silver/Gold/report и нужна для отладки публичной выдачи.

```powershell
cd C:\Users\vivar\wb_baah

python scripts\wb_competitor_intel\run_wb_competitor_intel.py `
  --queries-file scripts\wb_competitor_intel\examples\head_queries.txt `
  --curl-file "C:\Users\vivar\Downloads\devtools_curl_2026-06-02T08-37-45-698Z.txt" `
  --dest-preset regions_core `
  --collection-profile public_intraday `
  --pages 3 `
  --skip-official
```

Weekly cards вручную:

```powershell
python scripts\wb_competitor_intel\run_wb_competitor_intel.py `
  --queries-file scripts\wb_competitor_intel\examples\head_queries.txt `
  --curl-file "C:\Users\vivar\Downloads\devtools_curl_2026-06-02T08-37-45-698Z.txt" `
  --dest-preset regions_core `
  --collection-profile weekly_cards `
  --pages 3 `
  --tail-pages 1 `
  --tail-max-page 10 `
  --tail-probe-pages 30 `
  --top-n-cards 100 `
  --tail-n-cards 50 `
  --random-tail-n-cards 50 `
  --skip-official
```

## Расписание

Добавлены готовые PowerShell runner-скрипты:

- `schedule/run_intraday.ps1`
- `schedule/run_weekly.ps1`
- `schedule/install_windows_tasks.ps1`
- `schedule/crontab.example`

### Windows Task Scheduler

Установить задачи:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File C:\Users\vivar\wb_baah\scripts\wb_competitor_intel\schedule\install_windows_tasks.ps1
```

Будут созданы две задачи:

- `WB Competitor Intel Intraday`: каждые 4 часа.
- `WB Competitor Intel Weekly`: каждый понедельник в 03:00.

Проверить:

```powershell
schtasks /Query /TN "WB Competitor Intel Intraday" /V /FO LIST
schtasks /Query /TN "WB Competitor Intel Weekly" /V /FO LIST
```

Запустить вручную:

```powershell
schtasks /Run /TN "WB Competitor Intel Intraday"
schtasks /Run /TN "WB Competitor Intel Weekly"
```

Удалить:

```powershell
schtasks /Delete /TN "WB Competitor Intel Intraday" /F
schtasks /Delete /TN "WB Competitor Intel Weekly" /F
```

### Linux/macOS cron

Шаблон лежит в:

```text
scripts/wb_competitor_intel/schedule/crontab.example
```

Перед установкой нужно поправить `WB_REPO_ROOT` и пути к curl-файлу, если сервер не Windows. Затем:

```bash
crontab scripts/wb_competitor_intel/schedule/crontab.example
```

Расписание в шаблоне:

```cron
0 */4 * * * intraday
0 3 * * 1 weekly
```

## Куда пишутся результаты

Ручной запуск без `--output-dir` пишет в:

```text
outputs/run_YYYYMMDD_HHMMSS/
```

Запуски по расписанию пишут в:

```text
output/scheduled/intraday/run_YYYYMMDD_HHMMSS/
output/scheduled/weekly/run_YYYYMMDD_HHMMSS/
output/scheduled/search_queries_excel/run_YYYYMMDD_HHMMSS/
output/scheduled/unit_costs/run_YYYYMMDD_HHMMSS/
```

Последний лог scheduled-запуска:

```text
output/scheduled/intraday/latest_intraday.log
output/scheduled/weekly/latest_weekly.log
```

Внутри run-папки:

```text
public/
  serp_products.csv
  query_totals.csv
  serp_filters.csv
  search_tags.csv
  suggests.csv
  banners.csv
  serp_summary.csv
  warehouse_distribution.csv
  auto_warehouse_dests.csv
  auto_warehouse_dest_errors.csv

cards/
  selected_top_cards.csv
  selected_card_json_nms.csv
  card_products.csv
  card_stocks.csv
  card_warehouse_distribution.csv
  card_json_urls.csv
  seo_cards.csv
  seo_options.csv
  card_json_fields.csv
  feedbacks.csv
  feedback_texts.csv
  feedback_summary.csv
  suppliers.csv
  site_paths.csv
  questions.csv
  related.csv

official/
  wb_warehouses.csv
  promotion_count.csv
  tariffs_box.csv
  content_cards.csv
  prices_goods.csv
  official_api_errors.csv

raw/
  public/
  official/

collection_errors.csv
run_manifest.json
```

`official/` inside the public parser is optional and is skipped when the run uses `--skip-official`. Real friend/self sales and seller analytics are collected by the separate official collectors: `run_wb_content_cards_list.py`, `run_wb_statistics_orders.py`, `run_wb_statistics_sales.py`, `run_wb_finance_sales_reports.py`, `run_wb_sales_funnel_products.py`, `run_wb_sales_funnel_history.py`, `run_wb_search_report.py`, `run_wb_search_report_product_texts.py`, `run_wb_search_report_product_orders.py`, `run_wb_prices_goods_filter.py`, `run_wb_promo_calendar.py`, `run_wb_region_sale_report.py`, and `run_wb_adv_campaigns.py`.

`run_wb_content_cards_list.py` calls `POST /content/v2/get/cards/list` once per pipeline run and writes `bronze/official/content/`. Downstream methods that require seller `nmID` values read `_work/seller_nm_ids.txt`, generated primarily from saved `wb_content_cards_*.csv`. They do not call Content API again inside the same run.

В intraday часть файлов будет пустой осознанно: например `serp_filters.csv`, `search_tags.csv`, `card_json_fields.csv`.

## Регионы

Доступные preset-ы:

```text
moscow_3_sectors = Москва 3 сектора: moscow_center, moscow_west, moscow_east
moscow           = короткий alias для moscow_3_sectors
volga            = Татарстан / Казань
ural             = Свердловская область / Екатеринбург
south            = Краснодар
regions_core     = Москва 3 сектора + Поволжье + Урал + Юг
```

Команда только для Москвы:

```powershell
python scripts\wb_competitor_intel\run_full_pipeline_config.py --run-name tulle_moscow --region moscow_3_sectors --skip-official
```

Preset:

```powershell
--dest-preset regions_core
```

Покрывает:

- `moscow_center`
- `moscow_west`
- `moscow_east`
- `tatarstan_kazan`
- `sverdlovsk_ekb`

Логика: Центр/Москва, Поволжье, Урал.

Можно добавить ручной `dest`:

```powershell
--dest "my_region=-1257786"
```

Или CSV:

```csv
label,dest,latitude,longitude
moscow_center,-1257786,55.7558,37.6173
```

## Что попадает в selected_top_cards.csv

Несмотря на старое имя, сейчас это не только топ.

Файл содержит карточки, выбранные для дальнейшего deep parsing. Важная колонка:

```text
selected_segment
```

Значения:

- `top`: карточка взята из head-страниц, сортировка по лучшей позиции.
- `tail`: карточка взята из найденной tail-страницы, сортировка от более глубокой позиции.
- `random_tail`: случайный стратифицированный sample из tail-страницы.
- `direct_nm_id`: карточка передана напрямую через `--nm-id` или `--nm-ids-file`.

Для `card.json` используется не этот файл напрямую, а:

```text
cards/selected_card_json_nms.csv
```

Он дедупнут по `nm_id`, чтобы один и тот же `card.json` не дергать много раз из-за разных регионов или запросов.

## Хвост выдачи

WB может показывать огромный `total_catalog`, например 56 489 товаров, но публичный endpoint не всегда отдает реальные страницы в глубине. Поэтому хвост ищется так:

1. Берем `total_catalog`.
2. Считаем оценку страниц.
3. Не идем бесконечно в `page=500`, а ограничиваемся `--tail-max-page`.
4. Пробуем страницы назад до `--tail-probe-pages`.
5. Как только нашли непустые tail-страницы, берем sample и выходим.

Практический дефолт сейчас:

```powershell
--tail-max-page 10
```

Потому что на тестах для запроса `тюль под лен комплект` глубокие страницы вроде 71-100 уже могли быть пустыми, а page 10 отдавал данные.

## Общий объем выдачи

Число вида `56 489 товаров найдено` сохраняется в:

```text
public/query_totals.csv
```

Ключевые поля:

- `query`
- `dest_label`
- `dest`
- `page`
- `page_zone`
- `total_catalog`
- `products_count`
- `estimated_pages_100`
- `normquery`
- `catalog_type`
- `catalog_value`

Также `total_catalog` есть в `public/serp_products.csv` и `public/serp_summary.csv`.

## Динамический парсинг card.json

`card.json` у разных карточек может иметь разные поля. Поэтому есть два слоя:

### cards/seo_cards.csv

Нормализованная карточка с основными полями.

### cards/card_json_fields.csv

Полностью динамический слой. Каждая строка = один путь в JSON.

Пример:

```text
nm_id,path,value_type,value
881233138,imt_id,int,2558541
881233138,options[0].name,str,Длина упаковки
881233138,selling.brand_name,str,LOTTA
881233138,grouped_options[2].options[3].value,str,0.2 кг
```

Если у другой карточки появится новое поле, оно попадет сюда автоматически без изменения кода.

## Основные CSV для модели

### Public intraday слой

Использовать для сигналов, которые меняются внутри дня:

- `public/serp_products.csv`
- `public/query_totals.csv`
- `public/serp_summary.csv`
- `public/warehouse_distribution.csv`

Сигналы:

- позиция;
- рекламный статус;
- `panelPromoId`;
- цена;
- скидка;
- `totalQuantity`;
- `time1/time2`;
- склад `wh`;
- региональный `dest`;
- скорость доставки.

### Weekly cards слой

Использовать для медленных SEO/ассортиментных признаков:

- `cards/seo_cards.csv`
- `cards/seo_options.csv`
- `cards/card_json_fields.csv`
- `cards/card_json_urls.csv`
- `cards/selected_top_cards.csv`
- `cards/card_products.csv`
- `cards/card_stocks.csv`
- `cards/card_warehouse_distribution.csv`
- `cards/feedback_summary.csv`
- `cards/feedback_texts.csv`
- `public/serp_filters.csv`
- `public/suggests.csv`
- `public/search_tags.csv`

Сигналы:

- характеристики;
- составы;
- комплектация;
- описание;
- предмет и категория;
- brand/supplier;
- tail/random-tail карточки;
- отличия победителей и проигрывающих карточек.

### Finance слой

Использовать для реальной экономики и обучения на продажах:

- `output/finance_sales_reports/<token_owner>/run_.../wb_sales_reports_detailed_*.csv`

Ключевая связка с публичными данными:

- `nm_id` или `nmid`;
- `subject_name`;
- `brand_name`;
- `supplier_article`;
- даты отчета/операций;
- финансовые поля отчета WB.

Этот слой нужен, чтобы модель видела не только публичную выдачу, но и фактические продажи, возвраты, комиссии, логистику, удержания и реальную денежную картину по SKU.

### Sales Funnel Products слой

Использовать для официальной статистики карточек из кабинета продавца:

- `output/sales_funnel_products/<token_owner>/run_.../wb_sales_funnel_products_*.csv`
- в full pipeline: `output/full_pipeline/<run>/bronze/friend_sales_funnel_products/wb_sales_funnel_products_*.csv`

Команда:

```powershell
python scripts\wb_competitor_intel\run_wb_sales_funnel_products.py `
  --token-owner friend_tulle `
  --token-env WB_FRIEND_TULLE_TOKEN `
  --date-from 2026-05-06 `
  --date-to 2026-06-05 `
  --limit 1000 `
  --sleep-seconds 21 `
  --output-dir output\sales_funnel_products\friend_tulle\run_manual `
  --save-raw-pages
```

Ключевые поля:

- `nmId`, `title`, `vendorCode`, `brandName`, `subjectId`, `subjectName`;
- `selected_openCount`, `selected_cartCount`, `selected_orderCount`, `selected_buyoutCount`, `selected_cancelCount`;
- `selected_orderSum`, `selected_buyoutSum`, `selected_cancelSum`, `selected_avgPrice`;
- `selected_conversions_addToCartPercent`, `selected_conversions_cartToOrderPercent`, `selected_conversions_buyoutPercent`;
- `past_*` и `comparison_*` для сравнения с прошлым периодом.

По умолчанию фильтры `nmIds`, `brandNames`, `subjectIds`, `tagIds` пустые, поэтому метод возвращает все карточки продавца.

### Sales Funnel History слой

Использовать для дневной или недельной истории воронки по карточкам продавца:

- `output/sales_funnel_history/<token_owner>/run_.../wb_sales_funnel_products_history_*.csv`
- в full pipeline: `output/full_pipeline/<run>/bronze/friend_sales_funnel_history/wb_sales_funnel_products_history_*.csv`

Метод WB принимает максимум 20 `nmId` за запрос, поэтому collector сам режет список карточек на батчи. Период ограничен последней неделей, дефолт: последние 7 календарных дней.

Команда, если `nmId` нужно взять из выгрузки `sales_funnel_products`:

```powershell
python scripts\wb_competitor_intel\run_wb_sales_funnel_history.py `
  --token-owner friend_tulle `
  --token-env WB_FRIEND_TULLE_TOKEN `
  --source-products-dir output\sales_funnel_products\friend_tulle\run_manual `
  --date-from 2026-05-30 `
  --date-to 2026-06-05 `
  --aggregation-level day `
  --sleep-seconds 21 `
  --output-dir output\sales_funnel_history\friend_tulle\run_manual `
  --save-raw-pages
```

Команда, если есть свой файл `nmId`:

```powershell
python scripts\wb_competitor_intel\run_wb_sales_funnel_history.py `
  --token-owner friend_tulle `
  --token-env WB_FRIEND_TULLE_TOKEN `
  --nm-ids-file output\full_pipeline\<run>\_work\seller_nm_ids.txt `
  --date-from 2026-05-30 `
  --date-to 2026-06-05 `
  --aggregation-level day `
  --output-dir output\sales_funnel_history\friend_tulle\run_manual
```

Ключевые поля:

- `nmId`, `title`, `vendorCode`, `brandName`, `subjectId`, `subjectName`;
- `date`, `openCount`, `cartCount`, `orderCount`, `orderSum`;
- `buyoutCount`, `buyoutSum`, `buyoutPercent`;
- `addToCartConversion`, `cartToOrderConversion`, `addToWishlistCount`, `currency`;
- `batch`, `batch_nmIds`, `request_selected_start`, `request_selected_end`, `aggregationLevel`.

### Search Report слой

Использовать для официальной кабинетной аналитики по поисковым запросам WB: видимость, переходы из поиска, средние/медианные позиции, группы и товары в группах.

В full pipeline сохраняется сюда:

- `output/full_pipeline/<run>/bronze/friend_search_report/`

Standalone output:

- `output/search_report/<token_owner>/run_.../`

Метод пишет несколько CSV, потому что ответ WB вложенный:

- `wb_search_report_common_*.csv` — общая сводка отчёта;
- `wb_search_report_position_chart_*.csv` — график средней/медианной позиции;
- `wb_search_report_visibility_chart_*.csv` — видимость и переходы по дням/неделям/месяцам;
- `wb_search_report_groups_*.csv` — группы таблицы;
- `wb_search_report_group_items_*.csv` — товары внутри групп.

Команда:

```powershell
python scripts\wb_competitor_intel\run_wb_search_report.py `
  --token-owner friend_tulle `
  --token-env WB_FRIEND_TULLE_TOKEN `
  --date-from 2026-05-06 `
  --date-to 2026-06-05 `
  --position-cluster all `
  --order-field openCard `
  --order-mode desc `
  --limit 1000 `
  --sleep-seconds 21 `
  --output-dir output\search_report\friend_tulle\run_manual `
  --save-raw-pages
```

Ключевые параметры:

- `--position-cluster`: `all`, `firstHundred`, `secondHundred`, `below`;
- `--order-field`: `avgPosition`, `openCard`, `addToCart`, `openToCart`, `orders`, `cartToOrder`, `visibility`, `minPrice`, `maxPrice`;
- `--nm-id`, `--nm-ids-file`, `--subject-id`, `--brand-name`, `--tag-id` — опциональные фильтры;
- `--exclude-substituted-skus` и `--exclude-search-texts` можно использовать по отдельности, но WB не разрешает оба false одновременно.

### Product Search Texts слой

Использовать для официального топа поисковых запросов по конкретным карточкам продавца.

В full pipeline сохраняется сюда:

- `output/full_pipeline/<run>/bronze/friend_search_report_product_texts/`

Standalone output:

- `output/search_report_product_texts/<token_owner>/run_.../wb_search_report_product_search_texts_*.csv`

Строка CSV:

- `nmId + text + selected period`

Команда по файлу `nmId`:

```powershell
python scripts\wb_competitor_intel\run_wb_search_report_product_texts.py `
  --token-owner friend_tulle `
  --token-env WB_FRIEND_TULLE_TOKEN `
  --nm-ids-file output\full_pipeline\<run>\_work\seller_nm_ids.txt `
  --date-from 2026-05-06 `
  --date-to 2026-06-05 `
  --top-order-by openCard `
  --order-field openCard `
  --order-mode desc `
  --limit 30 `
  --sleep-seconds 21 `
  --output-dir output\search_report_product_texts\friend_tulle\run_manual `
  --save-raw-pages
```

Ключевые поля:

- `text`, `nmId`, `subjectName`, `brandName`, `vendorCode`, `name`;
- `frequency_current`, `frequency_dynamics`, `weekFrequency`;
- `avgPosition_current`, `medianPosition_current`, `visibility_current`;
- `openCard_current`, `addToCart_current`, `orders_current`;
- `openToCart_current`, `cartToOrder_current`;
- percentile-поля по переходам, корзине, заказам и конверсиям.

Ограничения WB:

- максимум 50 `nmId` за запрос, collector батчит автоматически;
- `--limit 30` для стандартного тарифа, до `100` для продвинутого/премиального;
- `includeSubstitutedSKUs` и `includeSearchTexts` не могут быть оба false.

### Product Orders By Search Text слой

Использовать для официальных заказов и позиций товара по конкретным поисковым запросам. Это дневная связка:

- `nmId + search text + date`

В full pipeline сохраняется сюда:

- `output/full_pipeline/<run>/bronze/friend_search_report_product_orders/`

Метод пишет два CSV:

- `wb_search_report_product_orders_total_*.csv` — итог по карточке за дату;
- `wb_search_report_product_orders_items_*.csv` — позиция и заказы по каждому запросу за дату.

Команда по результату `Product Search Texts`:

```powershell
python scripts\wb_competitor_intel\run_wb_search_report_product_orders.py `
  --token-owner friend_tulle `
  --token-env WB_FRIEND_TULLE_TOKEN `
  --source-product-texts-dir output\full_pipeline\<run>\bronze\friend_search_report_product_texts `
  --date-from 2026-05-30 `
  --date-to 2026-06-05 `
  --max-search-texts-per-nm 30 `
  --sleep-seconds 21 `
  --output-dir output\search_report_product_orders\friend_tulle\run_manual `
  --save-raw-pages
```

Ключевые поля:

- `nmId`, `text`, `frequency`, `dt`;
- `avgPosition` — средняя позиция товара в поиске по запросу;
- `orders` — сколько заказали из поиска;
- `searchTexts` — полный набор запросов, отправленный в запросе к WB.

Ограничения WB:

- один `nmId` за запрос;
- период максимум 7 дней;
- `searchTexts`: до 30 для стандартного тарифа, до 100 для продвинутого/премиального;
- можно запрашивать данные максимум за последние 365 дней.

### Search Query Demand слой

Использовать для внешнего спроса:

- `output/search_queries_excel/run_.../wb_search_queries.csv`

Ключевая связка с публичными данными:

- `search_query` из Excel соответствует `query` в публичном SERP;
- `query_count` и `avg_queries_per_day` задают вес запроса;
- `period_grain` позволяет сравнивать вчера/неделю/месяц/квартал отдельно;
- `query_count_delta_percent` показывает рост/падение спроса к предыдущему периоду;
- `top_order_subject` помогает отфильтровать нерелевантные запросы по предмету.

Практическое использование:

- head-запросы: верхние 10-20% по `query_count`;
- mid-запросы: следующий слой;
- tail-запросы: низкочастотные и исследовательские;
- weekly random exploration можно стратифицировать по частотности.

### Unit Cost слой

Использовать для производственной себестоимости:

- `output/unit_costs/run_.../unit_cost_assumptions.csv`
- `output/scheduled/unit_costs/run_.../unit_cost_assumptions.csv`

Ключевые поля:

- `product_group`
- `cost_category`
- `amount_rub`
- `percent`
- `cost_timing`
- `cost_scope`
- `calculation_rule`

Практическое использование:

- считать управляемую себестоимость до продажи;
- отделять производственные затраты от расходов WB после продажи;
- использовать `marketplace_post_sale` только как временные предположения до фактического расчета по продажам.

### Orders слой

Использовать для оперативных сигналов спроса:

- `output/statistics_orders/<token_owner>/run_.../wb_supplier_orders_*.csv`

Ключевая связка с публичными данными:

- `nmId`;
- `srid`;
- `date`;
- `lastChangeDate`;
- `supplierArticle`;
- `brand`;
- `subject`;
- `warehouseName`;
- `regionName`;
- `totalPrice`;
- `discountPercent`;
- `spp`;
- `finishedPrice`;
- `priceWithDisc`;
- `isCancel`;
- `cancelDate`.

Этот слой полезен для near-real-time мониторинга заказов, отмен и регионального спроса, но для финальной экономики его нужно сверять с finance detailed.

### Sales слой

Использовать для оперативных продаж и возвратов:

- `output/statistics_sales/<token_owner>/run_.../wb_supplier_sales_*.csv`

Ключевая связка с публичными данными:

- `nmId`;
- `saleID`;
- `srid`;
- `date`;
- `lastChangeDate`;
- `supplierArticle`;
- `brand`;
- `subject`;
- `warehouseName`;
- `regionName`;
- `totalPrice`;
- `discountPercent`;
- `spp`;
- `paymentSaleAmount`;
- `forPay`;
- `finishedPrice`;
- `priceWithDisc`.

Этот слой полезен, чтобы видеть продажи/возвраты быстрее, чем финальный отчет реализации. Для денежных расчетов используем finance detailed как источник истины.

## Оперативные заказы по WB Statistics API

Для предварительного мониторинга заказов добавлен отдельный скрипт:

```text
scripts/wb_competitor_intel/run_wb_statistics_orders.py
```

Он забирает метод:

```text
GET https://statistics-api.wildberries.ru/api/v1/supplier/orders
```

Особенности метода:

- данные обновляются примерно раз в 30 минут;
- хранение заказов в API: 90 дней с момента оформления;
- 1 строка = 1 заказ = 1 сборочное задание = 1 единица товара;
- основной ключ заказа: `srid`;
- отчет предварительный, для финальной экономики лучше использовать finance detailed;
- пагинация идет через `lastChangeDate`: следующий запрос берет `dateFrom` из последней строки предыдущего ответа;
- лимит зависит от типа токена, часто 1 запрос в минуту.

Пример для друга:

```powershell
$env:WB_STATISTICS_FRIEND_TULLE_TOKEN="вставь_токен_друга"

python scripts\wb_competitor_intel\run_wb_statistics_orders.py `
  --token-owner friend_tulle `
  --token-env WB_STATISTICS_FRIEND_TULLE_TOKEN `
  --date-from 2026-03-04T00:00:00 `
  --flag 0
```

Пример для своего кабинета:

```powershell
$env:WB_STATISTICS_SELF_TOKEN="мой_токен"

python scripts\wb_competitor_intel\run_wb_statistics_orders.py `
  --token-owner self `
  --token-env WB_STATISTICS_SELF_TOKEN `
  --date-from 2026-03-04T00:00:00 `
  --flag 0
```

Если `--date-from` не передать, скрипт возьмет последние 90 дней.

Выход:

```text
output/statistics_orders/<token_owner>/run_YYYYMMDD_HHMMSS/
  wb_supplier_orders_<token_owner>_<date_from>.csv
  run_manifest.json
  raw/
```

В CSV добавляются служебные поля:

- `token_owner`
- `token_env`
- `request_date_from`
- `request_flag`
- `fetched_at`
- `page`

По умолчанию финальный CSV дедупится по `srid`, оставляя самую свежую строку по `lastChangeDate`. Если нужно сохранить все сырые повторы пагинации, добавь `--keep-duplicates`.

## Оперативные продажи и возвраты по WB Statistics API

Для предварительного мониторинга продаж/возвратов добавлен отдельный скрипт:

```text
scripts/wb_competitor_intel/run_wb_statistics_sales.py
```

Он забирает метод:

```text
GET https://statistics-api.wildberries.ru/api/v1/supplier/sales
```

Особенности метода:

- данные обновляются примерно раз в 30 минут;
- хранение данных в API: 90 дней;
- 1 строка = 1 продажа или возврат;
- основной ключ продажи/возврата: `saleID`, дополнительно полезен `srid`;
- `saleID` с `S...` означает продажу, `R...` означает возврат;
- `finishedPrice`, `priceWithDisc`, `forPay` могут временно быть 0, WB обновляет их асинхронно до 24 часов;
- для точной экономики все равно используем finance detailed;
- пагинация идет через `lastChangeDate`;
- лимит часто 1 запрос в минуту.

Пример для друга:

```powershell
$env:WB_STATISTICS_FRIEND_TULLE_TOKEN="вставь_токен_друга"

python scripts\wb_competitor_intel\run_wb_statistics_sales.py `
  --token-owner friend_tulle `
  --token-env WB_STATISTICS_FRIEND_TULLE_TOKEN `
  --date-from 2026-03-04T00:00:00 `
  --flag 0
```

Пример для своего кабинета:

```powershell
$env:WB_STATISTICS_SELF_TOKEN="мой_токен"

python scripts\wb_competitor_intel\run_wb_statistics_sales.py `
  --token-owner self `
  --token-env WB_STATISTICS_SELF_TOKEN `
  --date-from 2026-03-04T00:00:00 `
  --flag 0
```

Если `--date-from` не передать, скрипт возьмет последние 90 дней.

Выход:

```text
output/statistics_sales/<token_owner>/run_YYYYMMDD_HHMMSS/
  wb_supplier_sales_<token_owner>_<date_from>.csv
  run_manifest.json
  raw/
```

В CSV добавляются служебные поля:

- `token_owner`
- `token_env`
- `request_date_from`
- `request_flag`
- `fetched_at`
- `page`

По умолчанию финальный CSV дедупится по паре `saleID + srid`, оставляя самую свежую строку по `lastChangeDate`. Если нужно сохранить все сырые повторы пагинации, добавь `--keep-duplicates`.

## Важные ограничения

- Curl-файл с cookies WB устаревает. Если пошли `498` или HTML вместо JSON, нужно обновить curl из DevTools.
- `dest` не равен складу. Это зона доставки/регион WB.
- `total_catalog` может быть большим, но deep pages могут не отдаваться публичным endpoint.
- CSV-first режим сейчас основной. PostgreSQL loader не включен в расписание.
- `raw/` может занимать много места: там лежат исходные JSON-ответы для перепарсинга без повторного дергания WB.

## Preset discovery и отбор запросов для полного pipeline

Перед тяжелым public parsing теперь можно включить слой `query_presets`. Он решает проблему дублей WB-пресетов:

```text
сырой запрос из Excel -> preset_id / merger -> normquery_main -> selected_queries_for_pipeline.txt
```

Основной запуск:

```powershell
python scripts\wb_competitor_intel\run_full_pipeline_config.py --run-name tulle_preset_run --skip-official
```

Если в `CONFIG["USE_QUERY_PRESET_DISCOVERY"] = True`, pipeline сначала запускает:

```text
scripts/wb_competitor_intel/discover_query_presets.py
```

Выход Bronze:

```text
output/full_pipeline/<RUN_NAME>/bronze/query_presets/
  query_preset_map.csv
  preset_groups.csv
  preset_groups_multi_query.csv
  selected_presets.csv
  selected_queries_for_pipeline.txt
  run_manifest.json
```

Что важно:

- `query_preset_map.csv`: каждый сырой запрос из квартального Excel и его `preset_id`, `normquery`, `catalog_value`, `total_catalog`.
- `preset_groups.csv`: агрегат по пресету, сумма спроса всех query-вариантов, интент, размер, материал, комната.
- `selected_presets.csv`: какие пресеты выбраны для тяжелого SERP/card parsing и почему.
- `selected_queries_for_pipeline.txt`: именно этот файл идет в `run_wb_competitor_intel.py`; там лежат `normquery_main`, а не сырые дубли.

Главные настройки в `run_full_pipeline_config.py`:

- `PRESET_SELECTION_MAX_PRESETS`: сколько пресетов максимум парсить тяжело.
- `PRESET_SELECTION_MIN_QUERY_COUNT`: минимальный квартальный спрос для кандидата.
- `PRESET_SELECTION_FOCUS_TERMS`: важные темы, которые не теряем даже вне общего топа, например `тюль под лен`.
- `PRESET_SELECTION_INCLUDE_MERGERS`: брать ли WB `merger`-группы без числового `preset_id`.

После Gold build появляются дополнительные рекомендации:

```text
output/full_pipeline/<RUN_NAME>/gold/
  mart_query_recommendations.csv
  mart_query_variant_recommendations.csv
  mart_query_coverage.csv
```

`mart_query_recommendations.csv` — основной файл для решений: какие запросы брать в SEO, какие использовать для матрицы размеров, какие тестировать рекламой, какие держать в наблюдении.

`mart_query_variant_recommendations.csv` — расшифровка по исходным query-вариантам из WB Excel: какие сырые запросы входят в выбранный/найденный пресет.
