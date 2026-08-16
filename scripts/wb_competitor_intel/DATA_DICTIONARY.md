# WB Competitor Intel Data Dictionary

## Silver Layer Tables

The Silver layer is documented in `SILVER_LAYER.md`.

The Gold analytical marts and feature store are documented in `GOLD_LAYER.md`.

Current normalized Silver outputs:

- `output/silver_full_20260602/sku_identity/dim_sku_identity.csv`
- `output/silver_full_20260602/dim_time.csv`
- `output/silver_full_20260602/dim_query.csv`
- `output/silver_full_20260602/silver_query_frequency.csv`
- `output/silver_full_20260602/silver_unit_costs.csv`
- `output/silver_full_20260602/silver_sku_map.csv`
- `output/silver_full_20260602/silver_manual_actions.csv`
- `output/silver_full_20260602/silver_serp_products.csv`
- `output/silver_full_20260602/silver_sku_attributes.csv`
- `output/silver_full_20260602/silver_sku_review_snapshots.csv`
- `output/silver_full_20260602/silver_friend_sales_asof.csv`
- `output/silver_full_20260602/silver_friend_orders_asof.csv`
- `output/silver_full_20260602/silver_ad_nm_day.csv`
- `output/silver_full_20260602/silver_ad_query_day.csv`
- `output/silver_full_20260602/silver_promo_sku_day.csv`
- `output/silver_full_20260602/silver_price_sku_day.csv`
- `output/silver_full_20260602/silver_region_sales_day.csv`

Build command:

```powershell
python scripts\wb_competitor_intel\build_silver_layer.py `
  --bronze-dir output\bronze_full_20260602 `
  --output-dir output\silver_full_20260602
```

Словарь CSV/JSON, которые создает `run_wb_competitor_intel.py`.

## Bronze Technical Fields

Все новые CSV-слои должны иметь технические поля Bronze layer.

Поля:

- `run_id`: уникальный идентификатор запуска. Один запуск может породить много CSV, но `run_id` связывает их в один snapshot.
- `snapshot_ts`: время среза или импорта.
- `source_name`: имя источника/таблицы внутри data product.
- `raw_hash`: SHA-256 хэш полезной строки без технических Bronze-полей.

Зачем нужны:

- историзация запусков;
- дедупликация и контроль изменений;
- связь CSV с `run_manifest.json`;
- будущая загрузка в PostgreSQL или lakehouse без потери lineage;
- возможность строить Silver layer без догадок по папкам и именам файлов.

Примеры `source_name`:

- `public.serp_products`
- `public.query_totals`
- `cards.card_json_fields`
- `query_frequency.wb_search_queries_excel`
- `unit_costs.assumptions_excel`
- `finance.sales_reports_detailed`
- `statistics.orders`
- `statistics.sales`

## Canonical Bronze Contour

Full pipeline materializes Bronze into the following canonical contour:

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

All CSV files in this contour must carry the Bronze technical fields: `run_id`, `snapshot_ts`, `source_name`, `raw_hash`.

`bronze/_staging/` is a temporary import area for intermediate importer outputs and is not the canonical downstream contract.

## output/search_queries_excel/*/wb_search_queries.csv

Импорт Excel-файлов со страницы WB “Поисковые запросы”.

Источник:

```text
scripts/wb_competitor_intel/input/*.xlsx
```

Импортёр:

```text
scripts/wb_competitor_intel/import_wb_search_queries_excel.py
```

Уровень строки: один пользовательский поисковый запрос за выбранный период.

Поля:

- `source_file`: исходный Excel-файл.
- `source_sheet`: лист Excel, обычно `Детальная информация`.
- `source_row`: номер строки в исходном листе.
- `imported_at`: время импорта.
- `period_from`: начало периода, распознается из имени файла или задается вручную.
- `period_to`: конец периода.
- `period_grain`: тип окна спроса: `yesterday`, `day`, `week`, `month`, `quarter` или `custom`.
- `period_days`: длительность окна в днях, считается включительно.
- `search_query`: поисковый запрос пользователя.
- `query_count`: количество запросов за период.
- `query_count_prev`: количество запросов за предыдущий период.
- `query_count_delta`: абсолютное изменение к предыдущему периоду.
- `query_count_delta_percent`: процентное изменение к предыдущему периоду.
- `avg_queries_per_day`: среднее количество запросов в день.
- `avg_queries_per_day_prev`: среднее количество запросов в день за предыдущий период.
- `avg_queries_per_day_delta`: абсолютное изменение среднего дневного спроса.
- `avg_queries_per_day_delta_percent`: процентное изменение среднего дневного спроса.
- `top_order_subject`: предмет с наибольшим количеством заказов по запросу.

Использование:

- внешний спрос по запросам;
- приоритизация head/mid/tail запросов;
- вес запроса в модели;
- фильтрация нерелевантных запросов по `top_order_subject`;
- связь с `public/serp_products.csv` по `search_query = query`.
- сравнение спроса на одном запросе в разных окнах: вчера, неделя, месяц, квартал.

Ограничения:

- первый столбец в выгрузке WB может называться некорректно, например `ыы`; импортёр нормализует его в `search_query`.
- Excel-файлы из `input/` исключены из git, потому что это входные данные.
- если в `input/` лежит несколько `.xlsx`, импортёр объединяет их в один `wb_search_queries.csv`; различайте окна через `period_grain`.

## output/unit_costs/*/unit_cost_assumptions.csv

Импорт Excel-файла с себестоимостью изготовления продукции.

Источник:

```text
scripts/wb_competitor_intel/input/sebestoimost.xlsx
```

Импортёр:

```text
scripts/wb_competitor_intel/import_unit_costs_excel.py
```

## input/unit_costs_manual.csv

Mandatory manual input for normalized SKU-group COGS.

Required fields:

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

Gold copies this file to `gold/input/unit_costs_manual.csv` and uses it for `cogs_source=unit_costs_manual_sku_group` when `sku_map.csv` links a `nm_id` to `sku_group`.

## input/sku_map.csv

Mandatory manual input mapping WB `nm_id` to business SKU groups.

Required fields:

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

Gold copies this file to `gold/input/sku_map.csv` and enriches SKU-level Gold tables with these business columns.

## input/manual_actions.csv

Mandatory manual input for operational actions that can explain sales, ranking, stock and profitability changes.

Required fields:

- `action_ts`
- `nm_id`
- `sku_group`
- `action_type`
- `old_value`
- `new_value`
- `cost_rub`
- `comment`

Expected `action_type` values include `price_change`, `ad_start`, `ad_pause`, `ad_budget_change`, `ad_bid_change`, `promo_join`, `promo_exit`, `stock_supply`, `warehouse_supply`, `seo_title_change`, `photo_change`, `description_change`, `new_sku_launch`.

Gold copies this file to `gold/input/manual_actions.csv` and publishes `gold/fact_manual_actions.csv`.

Уровень строки: одна статья расхода.

Поля:

- `source_file`: исходный Excel-файл.
- `source_sheet`: лист Excel.
- `source_row`: номер строки в исходном листе.
- `imported_at`: время импорта.
- `product_group`: группа товара, по умолчанию `tulle_under_linen`.
- `cost_category`: статья расхода.
- `amount_rub`: сумма в рублях, если указана.
- `percent`: процент, если указан.
- `cost_timing`: исходный тип расхода из файла: `до продажи` или `после продаж`.
- `cost_scope`: нормализованный тип:
  - `controllable_production`: управляемые расходы до продажи;
  - `marketplace_post_sale`: расходы после продажи.
- `calculation_rule`: текстовое правило расчета.

Текущие статьи `controllable_production`:

- `Цена 1 метра`: 100 руб.
- `работа швеи за 1 готовую продукцию`: 120 руб.
- `упаковка 1 готовой продукции`: 25 руб.
- `доставка до склада вб`: 40 руб.
- `шторная лента за 1 м`: 8 руб.
- `зип пакет`: 7 руб.
- `прочее`: 20 руб.

Текущие статьи `marketplace_post_sale`:

- `Комиссия WB / кВВ`: 446 руб., 34% от цены продажи.
- `Логистика WB до клиента`: 122 руб., 10%, дальше лучше брать по факту из отчета.
- `Обратная логистика / невыкуп`: 65 руб.
- `Налог`: 89 руб., 6% от дохода, если УСН 6%.
- `Реклама`: 0 руб., по заказу или ДРР.
- `Хранение`: 0 руб., за штуку/день или факт из отчета.
- `Приёмка`: 0 руб.
- `Штрафы / удержания`: 0 руб.

Использование:

- управляемая производственная себестоимость SKU;
- вход для будущего расчета unit economics;
- отделение твоих расходов до продажи от WB/налогов/логистики после продажи.

Ограничения:

- расходы после продажи пока являются предположениями;
- для точной экономики их нужно заменить фактом из `statistics_sales`, `statistics_orders` и `finance detailed`;
- формула полной себестоимости готового изделия зависит от метража ткани и ленты, поэтому сам расчет SKU будет отдельным следующим слоем.

## run_manifest.json

Паспорт запуска.

Поля:

- `created_at`: дата и время запуска.
- `collection_profile`: `public_intraday`, `intraday`, `daily`, `weekly`, `weekly_cards`, `monthly`, `full`.
- `queries`: список запросов.
- `direct_nm_ids`: прямые `nm_id`, если запускали без SERP.
- `pages`: head-глубина выдачи.
- `tail_pages`: сколько tail-страниц пытались собрать.
- `tail_max_page`: максимальная страница, до которой разрешен tail-поиск.
- `tail_probe_pages`: сколько страниц назад можно пробовать.
- `top_n_cards`: сколько top-карточек на `query + dest`.
- `tail_n_cards`: сколько tail-карточек на `query + dest`.
- `random_tail_n_cards`: сколько случайных tail-карточек на `query + dest`.
- `random_seed`: seed random-tail.
- `skip_serp_enrichment`: были ли отключены filters/tags/suggests/banners.
- `card_json_only`: собирался только `card.json`.
- `card_detail_only`: собирался только `/u-card`.
- `dest_presets`: использованные presets.
- `public_rows`, `card_rows`, `official_rows`: количество строк по группам файлов.
- `errors_count`: количество ошибок в `collection_errors.csv`.

## public/serp_products.csv

Уровень строки: один товар в выдаче для `query + dest + page`.

Ключевые поля:

- `query`: поисковый запрос.
- `dest_label`, `dest`: регион/зона доставки.
- `page`: страница выдачи.
- `page_zone`: `head` или `tail`.
- `position_on_page`: позиция внутри страницы.
- `global_position`: сквозная позиция.
- `total_catalog`: количество товаров, которое WB вернул для запроса.
- `normquery`: нормализованный запрос WB.
- `catalog_type`, `catalog_value`: тип и значение каталога из metadata.
- `nm_id`: номенклатура/карточка.
- `root`: imt/root id.
- `name`: название.
- `brand`, `brandId`, `siteBrandId`: бренд.
- `supplier`, `supplierId`, `supplierRating`, `supplierFlags`: продавец.
- `subjectId`, `subjectParentId`, `entity`: предмет/категория.
- `matchId`: id для дублей/похожих.
- `pics`: число фото.
- `rating`, `reviewRating`, `nmReviewRating`: рейтинги.
- `feedbacks`, `nmFeedbacks`: отзывы.
- `price_rub`: текущая цена.
- `basic_price_rub`: базовая цена.
- `discount_percent`: скидка.
- `sizes_count`, `option_ids`, `colors`: варианты.
- `volume`, `weight`: габаритные proxy.
- `totalQuantity`: публичный остаток/количество.
- `time1`, `time2`: сроки доставки.
- `wh`: склад.
- `dtype`, `dist`: тип доставки/дистанция.
- `viewFlags`: битовая маска WB.
- `is_advert`: рекламный товар, считается через `viewFlags & 64`.
- `has_ad_log`: есть рекламный log.
- `panelPromoId`: промо-панель.
- `isNew`: новый товар.
- `wh_label`, `wh_name`, `wh_city`, `wh_address`, `wh_federalDistrict`: расшифровка склада.
- `wh_type`, `wh_isWb`, `wh_country`, `wh_source`: справочные признаки склада.

Использование:

- мониторинг позиций;
- рекламная доля;
- price/discount tracking;
- delivery/stock signals;
- региональное сравнение.

## public/query_totals.csv

Уровень строки: ответ WB по одной странице `query + dest + page`.

Ключевые поля:

- `query`
- `dest_label`
- `dest`
- `page`
- `page_zone`
- `total_catalog`: число найденных товаров.
- `products_count`: сколько товаров реально пришло на странице.
- `estimated_pages_100`: оценка страниц по 100 товаров.
- `normquery`
- `catalog_type`
- `catalog_value`

Использование:

- оценка размера ниши;
- проверка доступности tail-страниц;
- контроль изменений спроса/каталога.

## public/serp_summary.csv

Уровень строки: агрегат по `query + dest`.

Поля:

- `products_collected`
- `pages_collected`
- `total_catalog`
- `ad_count`
- `ad_share_percent`
- `first_ad_position`
- `median_price_rub`
- `min_price_rub`
- `max_price_rub`
- `median_feedbacks`
- `median_reviewRating`
- `median_time2`
- `weak_top20_count`
- `top_suppliers`
- `top_brands`
- `top_warehouses`
- `ad_suppliers`

Использование:

- быстрый score ниши;
- сравнение регионов;
- выбор запросов для deep parsing.

## public/serp_filters.csv

Уровень строки: один item внутри одного фильтра WB.

Поля:

- `query`, `dest_label`, `dest`
- `total_filters`
- `filter_index`
- `filter_key`
- `filter_name`
- `filter_type`
- `items_count`
- `item_index`
- `item_id`
- `item_name`
- `item_count`
- `minPriceU`, `maxPriceU`, `minTime`, `maxTime`
- `range_from`, `range_to`

Использование:

- какие характеристики WB считает фильтрами;
- сегменты спроса;
- SEO и матрица SKU.

## public/search_tags.csv

Уровень строки: один поисковый тег.

Поля:

- `query`, `dest_label`, `dest`
- `block_index`, `block_type`, `block_sa`
- `element_index`
- `idx`
- `st`
- `tag_query`
- `tag_text`

Использование:

- расширение семантики;
- long-tail идеи.

## public/suggests.csv

Уровень строки: одна подсказка WB.

Поля:

- `query`
- `meta_mtr`, `meta_mstr`, `meta_msdr`
- `block_index`, `block_type`
- `element_index`
- `suggest_text`
- `insert_text`
- `target`
- `sih`
- `logs_len`

Использование:

- спросовые формулировки;
- кластеризация запросов.

## public/banners.csv

Уровень строки: один баннер.

Поля:

- `endpoint_type`: `search_banners` или `website_banners`.
- `banner_context`
- `banner_presetId`
- `banner_index`
- `uid`
- `banner_type`
- `href`
- `src`
- `alt`
- `promoText`
- `cpm`
- `ordBannerMark`
- `adv_is_commercial`
- `adv_creative_type`
- `adv_target_link`

Использование:

- медийная конкуренция;
- промо-офферы;
- крупные рекламодатели.

## public/warehouse_distribution.csv

Уровень строки: один склад `wh` внутри `query + dest`.

Поля:

- `query`, `dest_label`, `dest`
- `wh`
- `wh_label`, `wh_name`, `wh_city`, `wh_address`
- `wh_type`, `wh_isWb`, `wh_country`, `wh_source`
- `products_count`
- `share_percent`
- `ad_count`
- `ad_share_percent`
- `min_position`
- `median_position`
- `nm_ids`
- `top_suppliers`

Использование:

- какие склады дают видимость;
- региональная логистика конкурентов.

## public/auto_warehouse_dests.csv

Уровень строки: один найденный `dest` по топовому складу.

Поля:

- `label`
- `dest`
- `latitude`, `longitude`
- `source_wh`
- `source_wh_label`, `source_wh_name`, `source_wh_city`, `source_wh_address`
- `products_count`
- `share_percent`
- `pvz_id`, `pvz_address`, `pvz_label`
- `pvz_count_for_dest`
- `match_distance_km`

Использование:

- автоматический выбор регионов по фактическим складам конкурентов.

## cards/selected_top_cards.csv

Уровень строки: выбранная карточка для deep parsing.

Старое имя файла сохранено, но теперь это не только топ.

Главное поле:

- `selected_segment`

Значения:

- `top`: карточка из head-страниц.
- `tail`: карточка из tail-страниц.
- `random_tail`: случайная карточка из tail.
- `direct_nm_id`: карточка передана напрямую.

Остальные поля наследуются из `public/serp_products.csv`.

Использование:

- учить модель не только на победителях, но и на проигрывающих карточках;
- контролировать состав deep parsing.

## cards/selected_card_json_nms.csv

Дедупнутый список карточек перед `card.json`.

Уровень строки: один уникальный `nm_id`.

Использование:

- контроль, какие `nm_id` реально пошли в `card.json`;
- экономия запросов, если один `nm_id` встретился в разных регионах/запросах.

## cards/card_products.csv

Уровень строки: товар/вариант из `/u-card`.

Ключевые поля:

- `query`, `dest_label`, `dest`
- `nm_id`
- `root`
- `name`
- `brand`
- `supplierId`
- `subjectId`
- `price_rub`
- `basic_price_rub`
- `discount_percent`
- `reviewRating`
- `feedbacks`
- `totalQuantity`
- `time1`, `time2`
- `wh`
- `dtype`
- `dist`

Использование:

- intraday price/stock/delivery tracking;
- сверка SERP и карточки.

## cards/card_stocks.csv

Уровень строки: один stock внутри size из `/u-card`.

Поля:

- `query`, `dest_label`, `dest`
- `nm_id`
- `size_name`
- `orig_name`
- `option_id`
- `wh`
- `qty`
- `time1`
- `time2`
- `priority`
- складские поля `wh_*`

Использование:

- наличие по складам;
- региональная доступность;
- stockout risk.

## cards/card_warehouse_distribution.csv

Агрегат по складам из `card_stocks.csv`.

Использование:

- где лежит товар;
- какие склады дают быстрые сроки.

## cards/card_json_urls.csv

Уровень строки: попытка получить `card.json` по одному `nm_id`.

Поля:

- `query`
- `dest_label`, `dest`
- `nm_id`
- `expected_url_from_nm_id`
- `source_url`
- `url_source`: `formula` или `fallback_basket`.
- `fetch_status`: `ok` или `not_found`.

Использование:

- диагностика basket-host;
- контроль успешности card.json parsing.

## cards/seo_cards.csv

Нормализованные основные поля из `card.json`.

Ключевые поля:

- `nm_id`
- `imt_id`
- `imt_name`
- `slug`
- `subj_name`
- `subj_root_name`
- `vendor_code`
- `description`
- `contents`
- `brand_name`
- `supplier_id`
- `subject_id`
- `subject_root_id`
- `photo_count`
- `has_video`
- `colors`
- `full_colors`
- `update_date`
- `create_date`

Использование:

- SEO карточки;
- описание и категория;
- бренд/поставщик;
- media richness.

## cards/seo_options.csv

Характеристики из `card.json`.

Уровень строки: одна характеристика.

Поля:

- `nm_id`
- `imt_id`
- `source_url`
- `group_name`
- `option_index`
- `name`
- `value`
- `charc_type`
- `source_section`: `options` или `grouped_options`.

Использование:

- сравнение характеристик победителей/проигравших;
- поиск обязательных SEO-полей;
- матрица признаков модели.

## cards/card_json_fields.csv

Полностью динамический слой `card.json`.

Уровень строки: один JSON path.

Поля:

- `nm_id`
- `imt_id`
- `source_url`
- `fetch_status`
- `path`
- `value_type`
- `value`

Примеры `path`:

- `imt_id`
- `options[0].name`
- `options[0].value`
- `selling.brand_name`
- `media.photo_count`
- `grouped_options[2].options[3].value`

Использование:

- ловить все поля без ручного описания схемы;
- анализировать разные структуры карточек;
- строить future-proof feature extraction.

## cards/feedback_summary.csv

Агрегат по отзывам для `imt_id`.

Использование:

- динамика отзывов/рейтинга;
- pain signals.

## cards/feedbacks.csv

Полные строки отзывов, если `feedback_limit > 0`.

В intraday обычно пусто.

## cards/feedback_texts.csv

Simple flat raw-text export for UTP and customer-wish analysis.

Row grain:

```text
one feedback text row
```

Main fields:

- `requested_nm_id`: nm_id that was passed to the parser.
- `feedback_nm_id` / `nm_id`: nm_id of the exact product variant from the feedback row.
- `imt_id`: WB card family id used by the feedback endpoint.
- `product_title`: title from `card.json`, useful for product and size context.
- `createdDate`
- `productValuation`
- `color`
- `size`
- `matchingSize`
- `pros`
- `cons`
- `text`
- `full_text`: `pros + cons + text`, kept as raw review wording without NLP scoring.
- `has_photo`
- `has_video`
- `answer_text`
- `feedback_id`

`--feedback-limit -1` writes all feedback rows returned by the WB endpoint. `--feedback-limit 0` writes summary only where available.

## cards/questions.csv

Количество вопросов по карточке.

## cards/suppliers.csv

Данные поставщика, если endpoint доступен.

## cards/site_paths.csv

Путь категории/сайта для карточки.

## cards/related.csv

Сводки по похожим/дублям/вариантам/Wibes.

## official/*.csv

Official WB API files collected inside the public parser only when an API token is provided and `--skip-official` is not set.

In the main public CSV pipeline, official API calls may be disabled with `--skip-official`. This is normal for public-only collection.

Separate official collectors are still part of the data product and are used for factual friend/self sales and economics when token environment variables are provided:

- `run_wb_finance_sales_reports.py` writes `output/finance_sales_reports/*/wb_sales_reports_detailed_*.csv`.
- `run_wb_content_cards_list.py` writes `output/content_cards/*/wb_content_cards_*.csv`, `wb_content_card_sizes_*.csv`, `wb_content_card_skus_*.csv`, `wb_content_card_tags_*.csv`, and `wb_content_card_characteristics_*.csv`.
- `run_wb_statistics_orders.py` writes `output/statistics_orders/*/wb_supplier_orders_*.csv`.
- `run_wb_statistics_sales.py` writes `output/statistics_sales/*/wb_supplier_sales_*.csv`.
- `run_wb_sales_funnel_products.py` writes `output/sales_funnel_products/*/wb_sales_funnel_products_*.csv`.
- `run_wb_sales_funnel_history.py` writes `output/sales_funnel_history/*/wb_sales_funnel_products_history_*.csv`.
- `run_wb_search_report.py` writes `output/search_report/*/wb_search_report_*.csv`.
- `run_wb_search_report_product_texts.py` writes `output/search_report_product_texts/*/wb_search_report_product_search_texts_*.csv`.
- `run_wb_search_report_product_orders.py` writes `output/search_report_product_orders/*/wb_search_report_product_orders_*.csv`.
- `run_wb_prices_goods_filter.py` writes `output/prices_goods_filter/*/wb_prices_goods_filter_*.csv` and, only with `--apply`, `wb_prices_upload_task_*.csv`.
- `run_wb_promo_calendar.py` writes `output/promo_calendar/*/wb_promo_promotions_*.csv`, `wb_promo_details_*.csv`, and `wb_promo_nomenclatures_*.csv`.
- `run_wb_region_sale_report.py` writes `output/region_sale_report/*/wb_region_sale_report_*.csv`.
- `run_wb_adv_campaigns.py` writes `output/adv_campaigns/*/wb_adv_promotion_count_*.csv`, `wb_adv_upd_*.csv`, `wb_adv_fullstats_nm_*.csv`, `wb_adv_fullstats_booster_*.csv`, and `wb_adv_normquery_stats_*.csv`.

These collector outputs are optional for pure public niche analytics, but required for real sales labels, as-of validation, buyout analysis, and closer-to-fact unit economics.

`run_wb_content_cards_list.py` is the primary source of seller `nmID` values. The pipeline calls it once per run, stores the result in Bronze, then generates `_work/seller_nm_ids.txt` from saved files for downstream official methods such as prices and sales funnel history.

## output/content_cards/*/wb_content_cards_*.csv

Official WB Content API seller card catalog:

```text
POST https://content-api.wildberries.ru/content/v2/get/cards/list
```

Grain: one seller card per `nmID`.

Core fields:

- `nmID`, `imtID`, `nmUUID`
- `subjectID`, `subjectName`
- `vendorCode`, `brand`, `title`, `description`
- `needKiz`, `kizMarked`
- `video`
- `wholesale_enabled`, `wholesale_quantum`
- `dimension_length`, `dimension_width`, `dimension_height`, `dimension_weightBrutto`, `dimension_isValid`
- `photos_count`, `sizes_count`, `characteristics_count`, `tags_count`
- `createdAt`, `updatedAt`
- `raw_card_json`

Nested blocks are normalized into separate Bronze/Silver tables:

- `wb_content_card_photos_*.csv`
- `wb_content_card_sizes_*.csv`
- `wb_content_card_skus_*.csv`
- `wb_content_card_tags_*.csv`
- `wb_content_card_characteristics_*.csv`

## output/prices_goods_filter/*/wb_prices_goods_filter_*.csv

Official WB Discounts and Prices API snapshot by WB article:

```text
POST https://discounts-prices-api.wildberries.ru/api/v2/list/goods/filter
```

Row grain:

```text
one nmID + sizeID per fetch
```

Service fields:

- `token_owner`
- `token_env`
- `fetched_at`
- `batch_index`
- `batch_size`
- `nmID`
- `vendorCode`
- `currencyIsoCode4217`
- `discount`
- `clubDiscount`
- `editableSizePrice`
- `isBadTurnover`
- `wholesaleDiscountThreshold`
- `sizeID`
- `size_price`
- `size_discountedPrice`
- `size_clubDiscountedPrice`
- `size_techSizeName`

The same script also supports `POST /api/v2/upload/task` for setting prices and discounts. This path is guarded: without `--apply`, the script writes only `upload_task_dry_run.json`; with `--apply`, it writes `wb_prices_upload_task_*.csv` with the upload task id and duplication flag.

## output/promo_calendar/*/wb_promo_*.csv

Official WB promotion calendar snapshots:

```text
GET https://dp-calendar-api.wildberries.ru/api/v1/calendar/promotions
GET https://dp-calendar-api.wildberries.ru/api/v1/calendar/promotions/details
GET https://dp-calendar-api.wildberries.ru/api/v1/calendar/promotions/nomenclatures
```

Promotion list grain:

```text
one promotion id per fetch
```

Promotion details grain:

```text
one promotion id per fetch
```

Promotion nomenclature grain:

```text
one promotion id + nmID + inAction state per fetch
```

Important fields:

- `promotion_id`
- `name`
- `startDateTime`
- `endDateTime`
- `type`
- `description`
- `participationPercentage`
- `inPromoActionLeftovers`
- `inPromoActionTotal`
- `notInPromoActionLeftovers`
- `notInPromoActionTotal`
- `nmID`
- `inAction`
- `price`
- `planPrice`
- `discount`
- `planDiscount`

## output/region_sale_report/*/wb_region_sale_report_*.csv

Official WB seller analytics region-sale report:

```text
GET https://seller-analytics-api.wildberries.ru/api/v1/analytics/region-sale
```

Row grain:

```text
one nmID + country + region + city + federal district for requested period
```

The method returns an aggregate for the requested period, up to 31 days. Bronze keeps the period fields so Silver can avoid treating a multi-day report as a single-day fact.

Service fields:

- `token_owner`
- `token_env`
- `fetched_at`
- `request_date_from`
- `request_date_to`

Report fields:

- `cityName`
- `countryName`
- `foName`
- `nmID`
- `regionName`
- `sa`
- `saleInvoiceCostPrice`
- `saleInvoiceCostPricePerc`
- `saleItemInvoiceQty`

## output/adv_campaigns/*/wb_adv_*.csv

Official WB Advert API collector for promotion data:

```text
GET  https://advert-api.wildberries.ru/adv/v1/promotion/count
GET  https://advert-api.wildberries.ru/adv/v1/upd
GET  https://advert-api.wildberries.ru/adv/v3/fullstats
POST https://advert-api.wildberries.ru/adv/v0/normquery/stats
```

`wb_adv_promotion_count_*.csv` grain:

```text
one advert campaign inside type/status group
```

Important fields:

- `advertId`
- `campaign_type`
- `campaign_status`
- `campaign_count`
- `all_count`
- campaign list fields returned by WB, such as change time.

`wb_adv_upd_*.csv` grain:

```text
one actual cost document / campaign charge
```

Important fields:

- `updNum`
- `updTime`
- `updSum`
- `advertId`
- `campName`
- `advertType`
- `paymentType`
- `advertStatus`

`wb_adv_fullstats_nm_*.csv` grain:

```text
one advert campaign + day + platform + nmId
```

The parser follows the nested WB response structure `campaign -> days -> apps -> nms` and keeps campaign/day/app/nm metrics with prefixes:

- `campaign_*`
- `day_*`
- `app_*`
- `nm_*`

`wb_adv_fullstats_booster_*.csv` grain:

```text
one advert campaign + date + nm booster position row
```

Important fields:

- `advertId`
- `date`
- `nm`
- `avg_position`

`wb_adv_normquery_stats_*.csv` grain:

```text
one advert campaign + nm_id + norm_query for requested period
```

Important fields:

- `advert_id`
- `nm_id`
- `norm_query`
- `views`
- `clicks`
- `atbs`
- `orders`
- `ctr`
- `cpc`
- `cpm`
- `avg_pos`
- `shks`
- `spend`

## output/sales_funnel_products/*/wb_sales_funnel_products_*.csv

Seller analytics product-card statistics from WB official API:

```text
POST https://seller-analytics-api.wildberries.ru/api/analytics/v3/sales-funnel/products
```

Row grain:

```text
one seller card / nmId for selected period
```

The collector sends empty `brandNames`, `subjectIds`, `tagIds`, and `nmIds` by default, so WB returns all seller cards. Pagination uses `limit` and `offset`.

Service fields:

- `token_owner`
- `token_env`
- `request_selected_start`
- `request_selected_end`
- `request_past_start`
- `request_past_end`
- `request_order_field`
- `request_order_mode`
- `fetched_at`
- `page`
- `offset`
- `limit`

Product fields:

- `nmId`
- `title`
- `vendorCode`
- `brandName`
- `subjectId`
- `subjectName`
- `tags`
- `productRating`
- `feedbackRating`
- stock fields such as `stocks_*` when returned by WB.

Selected-period metrics:

- `selected_openCount`
- `selected_cartCount`
- `selected_orderCount`
- `selected_orderSum`
- `selected_buyoutCount`
- `selected_buyoutSum`
- `selected_cancelCount`
- `selected_cancelSum`
- `selected_avgPrice`
- `selected_avgOrdersCountPerDay`
- `selected_shareOrderPercent`
- `selected_addToWishlist`
- `selected_timeToReady_*`
- `selected_localizationPercent`
- `selected_wbClub_*`
- `selected_conversions_addToCartPercent`
- `selected_conversions_cartToOrderPercent`
- `selected_conversions_buyoutPercent`

Past-period and comparison fields use the same structure with `past_` and `comparison_` prefixes.

Use cases:

- get all friend seller cards from official cabinet data;
- monitor real card funnel: opens, carts, orders, buyouts, cancels;
- calibrate public exposure and SERP proxies against seller-side funnel metrics;
- enrich seller `nmId` list for public `card.json` parsing even when orders/sales are sparse.

## output/sales_funnel_history/*/wb_sales_funnel_products_history_*.csv

Daily or weekly seller analytics product-card history from WB official API:

```text
POST https://seller-analytics-api.wildberries.ru/api/analytics/v3/sales-funnel/products/history
```

Row grain:

```text
one seller card / nmId / history date
```

Important API limits:

- `nmIds`: 1..20 per request, the collector batches automatically.
- period: maximum last week; default is today minus 6 days through today.
- rate limit: usually 3 requests/minute, default sleep is 21 seconds.

The full pipeline first collects `friend_sales_funnel_products`, extracts seller `nmId` values, then requests history batches.

Output locations:

- standalone: `output/sales_funnel_history/<token_owner>/run_.../wb_sales_funnel_products_history_*.csv`
- full pipeline: `output/full_pipeline/<run>/bronze/friend_sales_funnel_history/wb_sales_funnel_products_history_*.csv`

Service fields:

- `token_owner`
- `token_env`
- `run_id`
- `snapshot_ts`
- `source_name`
- `request_selected_start`
- `request_selected_end`
- `aggregationLevel`
- `skipDeletedNm`
- `fetched_at`
- `batch`
- `batch_size`
- `batch_nmIds`
- `raw_hash`

Product fields:

- `nmId`
- `title`
- `vendorCode`
- `brandName`
- `subjectId`
- `subjectName`

History metrics:

- `date`
- `openCount`
- `cartCount`
- `orderCount`
- `orderSum`
- `buyoutCount`
- `buyoutSum`
- `buyoutPercent`
- `addToCartConversion`
- `cartToOrderConversion`
- `addToWishlistCount`
- `currency`

Use cases:

- measure real daily seller-side funnel by card;
- compare public SERP exposure against real opens/carts/orders;
- calibrate conversion assumptions and review/sales proxies;
- separate same-day orders from final buyouts, cancellations and returns signals.

## output/search_report/*/wb_search_report_*.csv

Seller analytics search report main page from WB official API:

```text
POST https://seller-analytics-api.wildberries.ru/api/v2/search-report/report
```

The response is nested, so the collector writes several CSV files:

- `wb_search_report_common_<date_from>_<date_to>.csv`
- `wb_search_report_position_chart_<date_from>_<date_to>.csv`
- `wb_search_report_visibility_chart_<date_from>_<date_to>.csv`
- `wb_search_report_groups_<date_from>_<date_to>.csv`
- `wb_search_report_group_items_<date_from>_<date_to>.csv`

Full pipeline location:

```text
output/full_pipeline/<run>/bronze/friend_search_report/
```

Request controls:

- `currentPeriod`: selected analysis period, max 365 days back.
- `pastPeriod`: previous comparison period, generated by default.
- `nmIds`, `subjectIds`, `brandNames`, `tagIds`: optional filters.
- `positionCluster`: `all`, `firstHundred`, `secondHundred`, `below`.
- `orderBy.field`: `avgPosition`, `openCard`, `addToCart`, `openToCart`, `orders`, `cartToOrder`, `visibility`, `minPrice`, `maxPrice`.
- `includeSubstitutedSKUs` and `includeSearchTexts`: both cannot be false.
- `limit`/`offset`: pagination over report groups.

Common row grain:

```text
one report request / current period / filter set
```

Common fields include flattened `commonInfo_*` values:

- `commonInfo_supplierRating_*`
- `commonInfo_advertisedProducts_*`
- `commonInfo_totalProducts`
- `commonInfo_positionInfo_*`
- `commonInfo_visibilityInfo_*`

Position chart grain:

```text
one report chart date
```

Fields:

- `dt`
- `average`
- `median`
- `clusters_firstHundred`
- `clusters_secondHundred`
- `clusters_below`

Visibility chart grain:

```text
one report chart date / grain
```

Fields:

- `grain`: `day`, `week`, `month`
- `dt`
- `visibility`
- `open`

Groups grain:

```text
one search report table group
```

Typical fields:

- `subjectName`
- `subjectId`
- `brandName`
- `tagName`
- `tagId`
- `currency`
- `items_count`
- `metrics_*`

Group items grain:

```text
one product inside a search report table group
```

Typical fields:

- `group_subjectName`
- `group_subjectId`
- `group_brandName`
- `group_tagName`
- `group_tagId`
- product fields returned by WB such as `nmId`, `title`, `vendorCode`, `brandName`, `subjectId`, `subjectName`;
- product metric fields returned by WB, flattened dynamically.

Use cases:

- get official cabinet-side search visibility for friend/self cards;
- compare public SERP parsing with seller-side search opens and visibility;
- estimate which own cards already receive search demand but lose conversion;
- enrich SKU opportunity and warehouse decisions with official search-performance signals.

## output/search_report_product_texts/*/wb_search_report_product_search_texts_*.csv

Seller analytics top search texts by product from WB official API:

```text
POST https://seller-analytics-api.wildberries.ru/api/v2/search-report/product/search-texts
```

Row grain:

```text
one seller card / nmId / search text / selected period
```

Full pipeline location:

```text
output/full_pipeline/<run>/bronze/friend_search_report_product_texts/
```

Important API limits:

- `nmIds`: maximum 50 per request, the collector batches automatically.
- `limit`: maximum 30 on standard tariff, maximum 100 on advanced/premium tariffs.
- rate limit: usually 3 requests/minute, default sleep is 21 seconds.

Request controls:

- `currentPeriod`: selected period, max 365 days back.
- `pastPeriod`: previous comparison period, generated by default.
- `nmIds`: required seller cards.
- `topOrderBy`: `openCard`, `addToCart`, `openToCart`, `orders`, `cartToOrder`.
- `orderBy.field`: `avgPosition`, `openCard`, `addToCart`, `openToCart`, `orders`, `cartToOrder`, `visibility`.
- `includeSubstitutedSKUs` and `includeSearchTexts`: both cannot be false.

Service fields:

- `token_owner`
- `token_env`
- `run_id`
- `snapshot_ts`
- `source_name`
- `request_current_start`
- `request_current_end`
- `request_past_start`
- `request_past_end`
- `topOrderBy`
- `orderBy_field`
- `orderBy_mode`
- `includeSubstitutedSKUs`
- `includeSearchTexts`
- `batch`
- `batch_nmIds`
- `raw_hash`

Product and query fields:

- `text`: search query text.
- `nmId`: WB article.
- `subjectName`
- `brandName`
- `vendorCode`
- `name`: product name.
- `isCardRated`
- `rating`
- `feedbackRating`
- `currency`

Search metrics:

- `price_minPrice`
- `price_maxPrice`
- `frequency_current`
- `frequency_dynamics`
- `weekFrequency`
- `medianPosition_current`
- `medianPosition_dynamics`
- `avgPosition_current`
- `avgPosition_dynamics`
- `openCard_current`
- `openCard_dynamics`
- `openCard_percentile`
- `addToCart_current`
- `addToCart_dynamics`
- `addToCart_percentile`
- `openToCart_current`
- `openToCart_dynamics`
- `openToCart_percentile`
- `orders_current`
- `orders_dynamics`
- `orders_percentile`
- `cartToOrder_current`
- `cartToOrder_dynamics`
- `cartToOrder_percentile`
- `visibility_current`
- `visibility_dynamics`

Use cases:

- see exact WB queries that bring traffic/orders to friend/self cards;
- identify query gaps for SEO, naming, attributes and promotion;
- validate public query preset selection against seller-side search texts;
- build recommendations by SKU: which queries to index/promote for each card.

## output/search_report_product_orders/*/wb_search_report_product_orders_*.csv

Seller analytics orders and positions by product search text from WB official API:

```text
POST https://seller-analytics-api.wildberries.ru/api/v2/search-report/product/orders
```

The collector writes two CSV files:

- `wb_search_report_product_orders_total_<date_from>_<date_to>.csv`
- `wb_search_report_product_orders_items_<date_from>_<date_to>.csv`

Full pipeline location:

```text
output/full_pipeline/<run>/bronze/friend_search_report_product_orders/
```

Important API limits:

- one `nmId` per request;
- `searchTexts`: 1..30 on standard tariff, up to 100 on advanced/premium tariffs;
- `period`: maximum 7 days;
- report can be requested up to 365 days back;
- rate limit: usually 3 requests/minute, default sleep is 21 seconds.

The full pipeline uses `friend_search_report_product_texts` as the source of `nmId + text` pairs.

Total row grain:

```text
one seller card / nmId / date / requested search text set
```

Items row grain:

```text
one seller card / nmId / search text / date
```

Service fields:

- `token_owner`
- `token_env`
- `run_id`
- `snapshot_ts`
- `source_name`
- `request_period_start`
- `request_period_end`
- `fetched_at`
- `request_index`
- `nmId`
- `searchTexts_count`
- `searchTexts`
- `raw_hash`

Metric fields:

- `text`: search query, only in items file.
- `frequency`: query frequency, only in items file.
- `dt`: metric date.
- `avgPosition`: average product position in search results.
- `orders`: orders from search for that product/query/date.

Use cases:

- build SKU/query/day labels from official seller data;
- calibrate public SERP positions against real seller-side positions;
- identify queries that bring orders but have weak position;
- prioritize SEO and promotion by query for each product.

## output/finance_sales_reports/*/wb_sales_reports_detailed_*.csv

Реальные продажи/финансовые отчеты из WB Finance API:

```text
POST https://finance-api.wildberries.ru/api/finance/v1/sales-reports/detailed
```

Уровень строки: одна строка детального финансового отчета WB.

Служебные поля, которые добавляет наш сборщик:

- `token_owner`: владелец токена, например `self` или `friend_tulle`.
- `token_env`: имя переменной окружения с токеном.
- `request_date_from`: дата начала запроса.
- `request_date_to`: дата конца запроса.
- `request_period`: `daily` или `weekly`.
- `fetched_at`: время запуска сбора.
- `page`: номер страницы пагинации по `rrdId`.

Поля WB могут отличаться по версии API, но обычно важны:

- `rrdId` или `rrd_id`: курсор/уникальный id строки отчета.
- `realizationreport_id` / `realization_report_id`: id отчета реализации.
- `date_from`, `date_to`, `create_dt`, `rr_dt`: даты отчета/операции.
- `nm_id` / `nmid`: номенклатура, ключ для связи с публичными SERP/card данными.
- `subject_name`: предмет.
- `brand_name`: бренд.
- `sa_name` / `supplier_article`: артикул продавца.
- `ts_name` / `tech_size`: размер.
- `barcode`: баркод.
- `doc_type_name`: тип документа/операции.
- `quantity`: количество.
- `retail_price`, `retail_amount`: розничная цена/сумма.
- `sale_percent`, `commission_percent`: скидка и комиссия.
- `retail_price_withdisc_rub`: цена со скидкой.
- `delivery_amount`, `return_amount`, `delivery_rub`: доставка/возвраты/логистика.
- `ppvz_for_pay`, `ppvz_reward`, `acquiring_fee`: выплаты и комиссии.
- `paid_storage`, `deduction`, `penalty`, `paid_acceptance`: удержания.

Использование:

- связать публичные признаки карточки с реальной продажей;
- обучать модель на фактической экономике SKU;
- сравнивать свой кабинет и кабинет друга через `token_owner`;
- считать unit economics, возвраты, комиссии, логистику и прибыльность.

## output/statistics_orders/*/wb_supplier_orders_*.csv

Оперативные заказы из WB Statistics API:

```text
GET https://statistics-api.wildberries.ru/api/v1/supplier/orders
```

Уровень строки: один заказ / одно сборочное задание / одна единица товара.

Служебные поля, которые добавляет наш сборщик:

- `token_owner`: владелец токена, например `self` или `friend_tulle`.
- `token_env`: имя переменной окружения с токеном.
- `request_date_from`: стартовое значение `dateFrom`.
- `request_flag`: `0` или `1`.
- `fetched_at`: время запуска сбора.
- `page`: номер страницы пагинации.

Поля WB:

- `date`: дата и время заказа.
- `lastChangeDate`: дата обновления информации в сервисе, cursor для следующего запроса при `flag=0`.
- `warehouseName`: склад отгрузки.
- `warehouseType`: `Склад WB` или `Склад продавца`.
- `countryName`: страна.
- `oblastOkrugName`: округ.
- `regionName`: регион.
- `supplierArticle`: артикул продавца.
- `nmId`: артикул WB, ключ для связи с публичными SERP/card данными.
- `barcode`: баркод.
- `category`: категория.
- `subject`: предмет.
- `brand`: бренд.
- `techSize`: размер товара.
- `incomeID`: номер поставки.
- `isSupply`: договор поставки.
- `isRealization`: договор реализации.
- `totalPrice`: цена без скидок.
- `discountPercent`: скидка продавца.
- `spp`: скидка WB.
- `finishedPrice`: цена с учетом всех скидок, кроме WB Кошелька.
- `priceWithDisc`: цена со скидкой продавца.
- `isCancel`: отменен ли заказ.
- `cancelDate`: дата отмены или `0001-01-01T00:00:00`.
- `sticker`: ID стикера.
- `gNumber`: ID корзины покупателя.
- `srid`: уникальный ID заказа.

Использование:

- оперативный мониторинг спроса;
- отмены заказов;
- региональный спрос;
- связь заказов с публичными позициями и карточными признаками по `nmId`;
- сравнение своего кабинета и кабинета друга через `token_owner`.

Ограничения:

- API хранит заказы только 90 дней.
- Данные предварительные и могут не включать заказы без подтвержденной оплаты.
- Для финальной экономики и продаж используйте finance detailed.

## output/statistics_sales/*/wb_supplier_sales_*.csv

Оперативные продажи и возвраты из WB Statistics API:

```text
GET https://statistics-api.wildberries.ru/api/v1/supplier/sales
```

Уровень строки: одна продажа или один возврат.

Служебные поля, которые добавляет наш сборщик:

- `token_owner`: владелец токена, например `self` или `friend_tulle`.
- `token_env`: имя переменной окружения с токеном.
- `request_date_from`: стартовое значение `dateFrom`.
- `request_flag`: `0` или `1`.
- `fetched_at`: время запуска сбора.
- `page`: номер страницы пагинации.

Поля WB:

- `date`: дата и время продажи.
- `lastChangeDate`: дата обновления информации в сервисе, cursor для следующего запроса при `flag=0`.
- `warehouseName`: склад отгрузки.
- `warehouseType`: `Склад WB` или `Склад продавца`.
- `countryName`: страна.
- `oblastOkrugName`: округ.
- `regionName`: регион.
- `supplierArticle`: артикул продавца.
- `nmId`: артикул WB, ключ для связи с публичными SERP/card данными.
- `barcode`: баркод.
- `category`: категория.
- `subject`: предмет.
- `brand`: бренд.
- `techSize`: размер товара.
- `incomeID`: номер поставки.
- `isSupply`: договор поставки.
- `isRealization`: договор реализации.
- `totalPrice`: цена без скидок.
- `discountPercent`: скидка продавца.
- `spp`: скидка WB.
- `paymentSaleAmount`: скидка за оплату WB Кошельком.
- `forPay`: к перечислению продавцу, предварительное значение.
- `finishedPrice`: фактическая цена с учетом скидок.
- `priceWithDisc`: цена со скидкой продавца.
- `saleID`: уникальный ID продажи/возврата. `S...` = продажа, `R...` = возврат.
- `sticker`: ID стикера.
- `gNumber`: ID корзины покупателя.
- `srid`: уникальный ID заказа.

Использование:

- оперативный мониторинг продаж;
- возвраты;
- связь продаж с публичными позициями и карточными признаками по `nmId`;
- сравнение своего кабинета и кабинета друга через `token_owner`;
- предварительная оценка конверсии из заказов в продажи.

Ограничения:

- API хранит данные только 90 дней.
- Данные предварительные.
- `finishedPrice`, `priceWithDisc`, `forPay` могут временно быть 0 и обновляться до 24 часов.
- Для точных финансовых расчетов используйте finance detailed.

## collection_errors.csv

Все ошибки сбора.

Типичные случаи:

- устаревший curl/cookies;
- `498` от WB;
- endpoint вернул HTML вместо JSON;
- supplier endpoint недоступен;
- tail page пустая;
- официальный API без токена или scope.

## raw/

Исходные JSON-ответы.

Использование:

- перепарсить новые поля без повторного запроса WB;
- отладить API-ответ;
- проверить, почему CSV получился пустым.

## query_presets/query_preset_map.csv

Bronze-карта сырых поисковых запросов WB к search preset.

Уровень строки:

```text
raw query from WB query-frequency Excel
```

Основные поля:

- `query`: исходный запрос из Excel WB.
- `query_count`: частотность за период Excel.
- `avg_queries_per_day`: средняя частотность в день.
- `preset_group_key`: стабильный ключ группы, `preset::<preset_id>` или fallback для `merger`.
- `preset_id`: числовой WB preset, если endpoint вернул `catalog_value=preset=...`.
- `normquery`: нормализованный запрос WB из metadata.
- `catalog_type`: тип результата WB, обычно `preset` или `merger`.
- `catalog_value`: значение каталога WB.
- `total_catalog`: сколько товаров WB нашел по этому запросу.
- `status`: HTTP status lightweight filters-запроса.

## query_presets/preset_groups.csv

Bronze-агрегат по preset-группе.

Уровень строки:

```text
preset_group_key
```

Основные поля:

- `normquery_main`: canonical query, который можно использовать для тяжелого SERP/card parsing.
- `query_variants_count`: сколько сырых query-вариантов входит в группу.
- `query_count_sum`: суммарная частотность всех вариантов.
- `avg_queries_per_day_sum`: суммарная дневная частотность всех вариантов.
- `intent_type`: тип интента: `general`, `material`, `size`, `room`, `material_size`, `room_size`, `material_room_size`, `mounting`, `other`.
- `width_from_query`, `height_from_query`: размер из запроса, если найден.
- `material_token`, `room_token`, `mount_token`: извлеченные смысловые токены.
- `preparse_score`: предварительный score до тяжелого SERP parsing.
- `queries`: все query-варианты внутри группы.

## query_presets/selected_presets.csv

Пресеты, выбранные для тяжелого public parsing.

Дополнительные поля:

- `selected_rank`: порядок запуска.
- `selection_reason`: почему пресет выбран, например `focus_term`, `top_intent:size`, `top_overall`.

## gold/fact_sku_day.csv

Main daily SKU mart for sales modeling, public niche analytics, and profit analysis.

Row grain:

```text
nm_id + wb_date
```

Main field groups:

- Exposure/SERP: `exposure_proxy`, `best_position`, `ad_share`, `ad_flag`.
- Public price: `avg_price`, `min_price`, `price_change_flag`.
- Public stock/logistics: `stock_qty`, `stockout_flag`, `days_of_stock`, `avg_delivery_time`, `delivery_time2`.
- Public reviews: `feedbacks`, `new_feedbacks`, `rating`, `rating_delta`.
- Content: `photo_count`, `description_len`, `seo_score`.
- Exact friend labels when available: `orders_qty`, `sales_qty`, `returns_qty`, `buyout_rate`, `revenue`, `wb_payout`.
- As-of operational demand labels: `orders_asof_matched_qty`, `orders_asof_unmatched_qty`.
- Proxies: `review_sales_proxy`, `new_reviews_lagged`, `stock_depletion_proxy`.

ML usage:

- Public competitor rows can be used as feature-only examples for niche and opportunity analysis.
- Friend rows with official API data are label rows for supervised calibration.
- `orders_asof_matched_qty` is safe for position/card feature learning because the public snapshot existed before the order.
- `orders_asof_unmatched_qty` is still real demand, but public features were not available before that timestamp.

## gold/fact_friend_sales_day.csv

Gold-label daily sales layer for the friend seller account.

Row grain:

```text
friend_sku + nm_id + wb_date
```

Main fields:

- Orders from `statistics.orders`: `orders_qty`, `cancel_qty`, `orders_asof_matched_qty`, `orders_asof_unmatched_qty`.
- Sales from `statistics.sales`: `sales_qty`, `return_qty`, `revenue`, `wb_payout`, `buyout_rate`.
- Finance detailed components: `finance_rows`, `finance_revenue`, `finance_wb_payout`, `wb_commission`, `wb_logistics`, `wb_returns`, `storage`, `paid_acceptance`, `penalties`, `deductions`, `acquiring_fee`.

Use this table to calibrate exposure weights, buyout, sales conversion, payout, and unit economics. Orders are faster operational demand; sales and finance detailed are stronger factual economic labels but arrive with reporting lag.

## gold/fact_sku_economics_day.csv

Daily SKU economics mart.

Row grain:

```text
nm_id + wb_date
```

Main fields:

- Price/sales: `revenue`, `wb_payout`, `sales_qty`, `return_qty`.
- WB costs: `wb_commission`, `wb_logistics`, `storage`, `paid_acceptance`, `penalties`, `deductions`, `acquiring_fee`.
- Production costs: `fabric_cost`, `sewing_cost`, `packaging_cost`, `fittings_cost`, `cogs`, `cogs_total`.
- Assumed/fallback costs: `return_losses`, `tax`, `ad_spend`.
- Outputs: `gross_profit`, `contribution_margin`, `net_profit`.

Interpretation:

- For friend/self SKU with finance detailed rows, this is closer to realized factual economics.
- For public competitor SKU, this is estimated profit potential.
- Post-sale costs not present in finance detailed are still assumptions until replaced by exact data: commission, logistics, buyout/return loss, tax, ads, storage, acceptance, penalties.

## gold/features_sku_day.csv

First SKU-level feature store for model training.

Row grain:

```text
nm_id + wb_date
```

Feature groups:

- Position: `best_position_1d`, `avg_position_7d`, `position_delta_3d`.
- Exact demand labels: `orders_asof_matched_qty`, `orders_asof_unmatched_qty`.
- Query demand: `query_demand_1d`, `query_demand_7d`.
- Price: `price_delta_7d`.
- Reviews and review proxy: `feedbacks`, `new_reviews_lagged`, `review_sales_proxy`, `feedback_velocity_7d`, `rating_delta`.
- Stock/logistics: `stock_qty`, `stockout_flag`, `stock_days_left`, `avg_delivery_time`.
- Content: `photo_count`, `seo_score`, `description_len`.
- Competition/ads: `weak_top20_count`, `ad_share`, `ad_share_7d`.
- Economics: `margin_per_unit`, `profit_per_order`, `net_profit`, `contribution_margin`.

Current limitations:

- Rolling 7-day features become meaningful only after several days of public snapshots.
- Review proxy needs at least two public review snapshots per `nm_id`.
- CPC, CPM, DRR, and break-even CPC are future ad-cabinet features.

## gold/mart_query_recommendations.csv

Gold-витрина рекомендаций по query/preset.

Уровень строки:

```text
preset_group_key
```

Основные поля:

- `recommended_action`: что делать с направлением запроса.
- `recommendation_reason`: объяснение рекомендации.
- `query_opportunity_score`: итоговый opportunity score.
- `parsed_serp_evidence`: есть ли уже SERP-метрики по этому canonical query.
- `query_frequency_effective_preset`: суммарная дневная частотность всех вариантов пресета.
- `niche_score`: score из `mart_niche_query_score`, если SERP уже был собран.
- `avg_price_top20`, `median_feedbacks_top20_public`, `ad_share_top20_public`, `weak_top20_count_public`: метрики конкуренции в выдаче.
- `top_sizes`, `top_materials`, `top_colors`: признаки топа выдачи.

## gold/mart_query_variant_recommendations.csv

Gold-расшифровка рекомендаций на уровне сырых query-вариантов.

Использование:

- увидеть, какие исходные запросы из Excel входят в один preset;
- сохранить спрос по каждому raw query;
- не терять размерные и typo-варианты при том, что тяжелый parsing идет по одному `normquery_main`.
## gold/mart_matrix_candidates.csv

Gold mart for assortment matrix decisions.

Row grain:

```text
category + query_cluster + width + height + color + komplektnost
```

Main fields:

- `category`: WB subject/category identifier from parsed cards.
- `query_cluster`: normalized demand cluster from `dim_query` / `mart_niche_query_score`.
- `width`, `height`: production size candidate.
- `color`: first parsed color token from card attributes.
- `komplektnost`: `set` or `single`.
- `demand_score`: 0..1 demand attractiveness.
- `competition_score`: 0..1 entry difficulty. Higher means harder competition.
- `margin_score`: 0..1 estimated margin attractiveness.
- `stock_complexity`: 0..1 stock/logistics complexity. Higher means harder to maintain.
- `matrix_score`: combined score for assortment launch decision.
- `launch_priority`: `A`, `B`, or `C`.
- `demand_daily_est`: estimated daily demand represented by parsed query evidence.
- `parsed_query_count`: how many parsed query clusters support this matrix candidate.
- `candidate_sku_count`: how many unique `nm_id` from SERP/card data match this candidate.
- `top_queries`: sample supporting queries.
- `sample_nm_ids`: sample products observed in SERP/card data.

Priority meaning:

- `A`: sew first.
- `B`: test with a small batch.
- `C`: do not launch yet, or enrich data first.

Rows with unknown width or height are retained for research but forced to `launch_priority=C`, because they are not production-ready candidates.

## gold/mart_sku_opportunity_score.csv

SKU-level launch/scale/improve scoring.

Row grain:

```text
nm_id + wb_date
```

Main fields:

- `sku_opportunity_score`: final 0..1 opportunity score.
- `sku_priority`: `A`, `B`, or `C`.
- `sku_recommendation`: recommended action for the SKU.
- `sku_basis`: `friend_actual_sales` or `public_or_estimated`.
- `demand_score`: demand/exposure component.
- `profit_score`: joined profitability component.
- `content_gap_score`: improvement opportunity in content.
- `card_data_quality_score`: whether parsed card data is sufficient.
- `feedback_entry_score`: entry/ease component based on feedback barrier.
- `availability_score`: stock and delivery component.
- `position_score`: SERP strength component.
- `top_queries`: supporting queries.
- `dest_coverage`: observed destination labels.

Important caps:

- weak card data forces `parse_card_before_decision`;
- insufficient cost data prevents false A-priority SKU opportunities.

## gold/mart_warehouse_score.csv

Destination/query-cluster stock allocation scoring.

Row grain:

```text
dest + dest_label + wb_date + query_cluster
```

Main fields:

- `warehouse_score`: final 0..1 destination priority.
- `warehouse_priority`: `A`, `B`, or `C`.
- `warehouse_recommendation`: `ship_priority`, `test_stock`, or `low_priority`.
- `demand_score`: demand component.
- `delivery_gap_score`: opportunity from slow competitor delivery.
- `stock_gap_score`: opportunity from weak competitor stock availability.
- `ad_access_score`: inverse advertising pressure.
- `demand_daily_est`: estimated daily demand.
- `avg_delivery_time`: average observed delivery time.
- `stock_available_share`: share of observed SKU rows with stock.
- `ad_share`: advertising share.

## gold/mart_profit_score.csv

Normalized SKU profitability scoring.

Row grain:

```text
nm_id + wb_date
```

Main fields:

- `profit_score`: final 0..1 profit attractiveness score.
- `profit_priority`: `A`, `B`, or `C`.
- `profit_basis`: `actual_friend_sales` or `estimated_public`.
- `cost_data_quality`: quality of cost/profit inputs.
- `unit_price`: observed or inferred unit price.
- `unit_cogs`: estimated production cost per unit.
- `estimated_variable_cost_per_unit`: COGS plus estimated WB/ad/tax costs.
- `contribution_margin_per_unit`: actual if available, otherwise estimated.
- `net_profit_per_unit`: actual if available, otherwise estimated contribution.
- `margin_rate`: contribution margin divided by unit price.

Rows without production COGS are capped so missing cost data cannot create false high-profit candidates.

Interpretation:

- This is profit scoring, not a complete realized-profit model for every SKU.
- Friend/self SKU with finance detailed data are the closest-to-fact rows.
- Public competitor SKU should be read as profit potential, because their real COGS, ad spend, taxes, and operational losses are unknown.
- Always inspect `cost_data_quality` before using `profit_score` for launch or production decisions.

## gold/mart_query_sku_visibility.csv

Main visibility mart. Grain: `wb_date + query + dest_label + nm_id`.

Key fields: `query_frequency`, `best_position`, `organic_position`, `ad_position`, `is_advert`, `price_rub`, `discount_percent`, `feedbacks`, `rating`, `total_quantity`, `delivery_time2`, `position_weight`, `region_coefficient`, `exposure_score`, `is_own_sku`, `is_friend_sku`, `is_focus_competitor`, `data_confidence`.

Use it to answer which queries show own/friend/focus competitor SKUs, where the top is paid, where organic entry is possible, and where SERP quality is weak.

## gold/mart_query_opportunity.csv

Query attack-priority mart. Grain: `wb_date + query + dest`.

Key fields: `query_frequency`, `total_catalog`, `avg_price_top20`, `median_price_top20`, `median_feedbacks_top20`, `ad_share_top20`, `weak_top20_count`, `top_suppliers_concentration`, `avg_delivery_time_top20`, `opportunity_score`, `recommended_action`.

Recommended actions: `seo_priority`, `ad_test`, `matrix_candidate`, `monitor`, `avoid`, `parse_deeper`.

## gold/mart_intraday_serp_change.csv

Intraday SERP movement mart. Grain: `wb_date + query + dest + nm_id`.

Key fields: `first_snapshot_ts`, `latest_snapshot_ts`, `first_position`, `latest_position`, `best_position`, `worst_position`, `avg_position`, `first_price`, `latest_price`, `avg_price`, `ad_seen_count`, `snapshot_count`, `position_delta`, `price_delta`, `data_confidence`.

Use it to see what changed inside the day when `public_intraday` runs every 4 hours.

## gold/mart_query_coverage.csv

Query preset coverage mart. Grain: raw Excel query.

Key fields: `query`, `norm_query`, `raw_query_count`, `raw_avg_queries_per_day`, `preset_group_key`, `normquery_main`, `selected_query`, `selected_flag`, `covered_query_count`, `lost_query_count`, `covered_avg_queries_per_day`, `lost_avg_queries_per_day`, `coverage_ratio_total`, `coverage_status`, `data_confidence`.

Use it to verify how much external demand from WB Excel frequency input is represented by selected SERP parsing presets.

## gold/mart_daily_sku_control.csv

Daily SKU control card. Grain: `wb_date + nm_id`.

Combines sales, profit, SERP visibility, official/public price, stock, ad spend, promo state and latest manual action. Use it for daily SKU decisions. Includes `data_confidence`, `profit_confidence` and `ad_confidence`.

## gold/mart_ad_profitability.csv

Ad profitability mart. Grain: `wb_date + advert_id + nm_id`.

Key fields: `views`, `clicks`, `ctr`, `cpc`, `cpm`, `ad_spend`, `ad_orders`, `ad_revenue`, `ad_drr`, `ad_profit_est`, `avg_ad_position`, `recommended_action`, `data_confidence`, `ad_confidence`.

Recommended actions: `scale`, `keep`, `reduce_bid`, `pause`, `need_minus_phrases`.

## gold/mart_promo_margin_guard.csv

WB promo margin guard. Grain: `wb_date + nm_id + promotion_id`.

Compares `profit_current` and `profit_promo` using plan price, COGS and cost estimates. `recommended_action` is `hard_stop`, `avoid_or_exit`, or `can_test`. Includes `data_confidence` and `profit_confidence`.

## gold/mart_action_impact.csv

Manual action impact MVP. Grain: `action_id + nm_id`.

Compares 7 days before an action with 3, 7 and 14 days after it. `impact_label` is `positive`, `negative`, `neutral`, or `unclear`. Includes `data_confidence` and `impact_confidence`. This is observational monitoring, not strict causality.

## gold/data_quality_report.csv

Source health report. Grain: source/file.

Fields: `source_name`, `file_path`, `file_name`, `required_flag`, `rows`, `last_fetched_at`, `freshness_hours`, `errors`, `quality_status`.

Use it to understand whether a Gold build is based on fresh enough and complete enough Bronze/Silver/Input data before trusting alerts.

## silver/silver_sku_review_snapshots.csv

Time-aware public review snapshot layer.

Row grain:

```text
nm_id + review_snapshot_ts
```

Main fields:

- `review_snapshot_ts_utc`
- `review_snapshot_ts_msk`
- `wb_date`
- `nm_id`
- `feedbacks`: total reviews/feedbacks at snapshot time.
- `review_rating`: rating at snapshot time.
- `price_rub`
- `product_name`
- `brand`
- `supplier_id`
- `subject_id`
- `width`
- `height`

This layer is intentionally not collapsed to one row per `nm_id`, because review calibration needs deltas across multiple public snapshots.

## silver/silver_friend_orders_asof.csv

As-of joined operational orders from the friend seller account.

Row grain:

```text
order_id / srid + nm_id + order_ts
```

Main fields:

- `srid`: unique WB order id.
- `gNumber`: basket/order group id.
- `order_ts_utc`
- `order_ts_msk`
- `wb_date`
- `nm_id`
- `imt_id`
- `chrt_id`
- `friend_sku`
- `friend_barcode`
- `brand`
- `subject_id`
- `is_cancel`: cancellation flag.
- `totalPrice`
- `discountPercent`
- `finishedPrice`
- `priceWithDisc`
- `regionName`
- `oblastOkrugName`
- `warehouseName`
- `asof_match_found`: 1 if a non-leaking SERP snapshot exists before the order.
- `asof_snapshot_ts_msk`
- `asof_query`
- `asof_dest`
- `asof_dest_label`
- `asof_best_position`
- `asof_organic_position`
- `asof_ad_position`
- `asof_price_min`
- `asof_total_quantity`
- `asof_snapshot_quality`
- `asof_card_match_found`: 1 if a non-leaking card snapshot exists before the order.
- `asof_card_snapshot_ts_msk`
- `asof_card_price_rub`
- `asof_card_discount_percent`
- `asof_card_total_quantity`
- `asof_card_stock_qty_sum`
- `asof_card_time2`
- `asof_card_wh`

This table is different from `silver_friend_sales_asof`: orders are preliminary operational demand, while sales are confirmed sale/return events.

## gold/mart_review_proxy_calibration.csv

Calibration mart for review-to-sales proxy.

Row grain:

```text
segment_type + segment_value + lag_days
```

Main fields:

- `segment_type`: `overall`, `sku`, `price_bucket`, `rating_bucket`, `period_month`, or `friend_brand`.
- `segment_value`: concrete segment value, for example `Comfort Base`.
- `lag_days`: tested lag between exact sales and observed review growth.
- `calibration_status`: `ok`, `low_review_delta`, `insufficient_review_delta`, or `insufficient_review_snapshots`.
- `new_reviews`: review growth between public snapshots.
- `sales_qty_lagged`: exact friend sales in the shifted lag window.
- `orders_qty_lagged`: exact friend orders in the shifted lag window.
- `calibrated_review_ratio`: `sales_qty_lagged / new_reviews`.
- `recommended_review_ratio`: ratio used for proxy generation. Falls back to `6.0` when evidence is weak.
- `validation_mae`: absolute validation error across review-delta events.

Comfort Base is treated as a special `friend_brand` segment when exact friend orders/sales overlap with parsed review snapshots.

## gold/fact_review_sales_proxy_day.csv

Daily review-based sales proxy.

Row grain:

```text
nm_id + proxy_wb_date
```

Main fields:

- `review_snapshot_date`: date where new review growth was observed.
- `lag_days`: selected lag from calibration.
- `new_reviews_lagged`: review delta.
- `calibrated_review_ratio`: selected review-to-sales ratio.
- `review_ratio_source`: segment that supplied the ratio.
- `review_sales_proxy`: `new_reviews_lagged * calibrated_review_ratio`.

`fact_sku_day.csv` and `features_sku_day.csv` include this proxy as `review_sales_proxy`.
