# Gold Files Data Dictionary

Документ описывает CSV-файлы Gold-слоя, их зерно, поля, происхождение данных и правила расчета метрик.

Актуальный билдер: `build_gold_layer.py`.

Типовая команда:

```powershell
python build_gold_layer.py `
  --silver-dir <silver_dir> `
  --bronze-dir <bronze_dir> `
  --input-dir scripts\wb_competitor_intel\input `
  --output-dir <gold_dir>
```

## Как Читать Lineage

Обозначения:

- `Bronze public`: сырые публичные парсинги WB SERP, query totals, warehouse distribution.
- `Bronze official`: сырые выгрузки официального API WB: orders, sales, prices, ads, promo, region sales, content.
- `Bronze input`: нормализованные input-файлы, скопированные/подготовленные для запуска.
- `Silver`: очищенные таблицы `silver_*.csv` и dimensions.
- `Gold`: предыдущие Gold-факты, которые используются для построения следующих витрин.
- `input`: ручные бизнес-файлы из `scripts/wb_competitor_intel/input`.

Важно:

- Gold не должен напрямую заменять исходники. Он фиксирует бизнесовую интерпретацию данных.
- Если поле перенесено без изменения, в lineage указана исходная таблица.
- Если поле расчетное, указана формула или правило.
- `0` не всегда означает отсутствие данных. Для числовых метрик это может быть реальный ноль или fallback, если источник не дал значение. Для оценки доверия смотри `*_confidence`.

## Общие Поля

Эти поля повторяются во многих файлах.

| Поле | Описание | Lineage / логика |
|---|---|---|
| `wb_date` | Дата WB-среза или дата события в формате `YYYY-MM-DD`. | Из `Silver` date-полей: `wb_date`, `date`, `dt`, `request_date_to`; нормализуется через pandas datetime. |
| `snapshot_ts_utc` | Время публичного SERP-снимка в UTC. | `Silver silver_serp_products.snapshot_ts_utc` из Bronze public SERP. |
| `snapshot_ts_msk` | Время публичного SERP-снимка в московском времени. | `Silver silver_serp_products.snapshot_ts_msk`. |
| `query` | Оригинальный поисковый запрос. | `Silver silver_serp_products.query` или `silver_query_frequency.query`. |
| `norm_query` | Нормализованный запрос для join. | `Silver dim_query.norm_query` / `silver_serp_products.norm_query`; lowercase, trim, нормализация пробелов и символов размеров. |
| `dest` | Технический регион/назначение выдачи. | `Silver silver_serp_products.dest` из Bronze public SERP. |
| `dest_label` | Человекочитаемый регион/назначение. | `Silver silver_serp_products.dest_label`. |
| `nm_id` | Артикул WB. | Из public SERP, official API или input `sku_map`; приводится к строковому ID. |
| `vendor_code` | Артикул продавца. | `input/sku_map.csv`; fallback из official content/prices, если есть. |
| `brand` | Бренд карточки. | Public SERP / official content / `sku_map`; в Gold приоритет у `sku_map`, затем inferred/public. |
| `supplier` | Поставщик в публичной выдаче. | `Silver silver_serp_products.supplier`. |
| `supplier_id` | ID поставщика из публичной выдачи. | `Silver silver_serp_products.supplier_id`. |
| `sku_group` | Бизнес-группа SKU: например `300x240 одиночка`. | `input/sku_map.csv`; fallback `silver_sku_map_inferred.csv`, построенный из названия SERP/карточки и размеров. |
| `sku_size` | Размер в нормализованном виде: `300x240`. | `input/sku_map.csv` или inferred из `silver_sku_attributes`. |
| `width_cm` | Ширина/длина изделия в см. | `input/sku_map.csv`; fallback парсинг из названия SERP/official content. |
| `height_cm` | Высота изделия в см. | `input/sku_map.csv`; fallback парсинг из названия SERP/official content. |
| `set_qty` | Комплектность: 1 для одиночки, 2+ для комплекта. | `input/sku_map.csv`; fallback rule-based inference по тексту названия. |
| `is_own_sku` | Признак своего SKU. | `input/sku_map.csv`; fallback 0 для inferred competitor rows. |
| `is_friend_sku` | Признак SKU друга/кабинета, который анализируем. | `input/sku_map.csv`; fallback по official data, если SKU есть в official API. |
| `is_focus_competitor` | Признак важного конкурента. | `input/sku_map.csv`; fallback из inferred map. |
| `is_competitor_focus` | Алиас/расширение флага focus competitor. | `input/sku_map.csv` или `silver_sku_map_inferred.csv`. |
| `launch_priority` | Приоритет запуска/работы с SKU. | `input/sku_map.csv`. |
| `inference_confidence` | Доверие к inferred SKU-map. | `silver_sku_map_inferred.csv`; обычно `high/medium/low` по качеству распознавания размера/группы. |
| `sku_map_source` | Источник SKU mapping. | `manual` для input, `inferred_serp` для автосправочника из SERP. |
| `data_confidence` | Доверие к строке данных. | Расчет через `confidence_from_score`: набор проверок источников/ключевых метрик переводится в `low/medium/high`. |
| `profit_confidence` | Доверие к прибыли. | Зависит от наличия COGS, revenue, net profit, plan/current price. |
| `ad_confidence` | Доверие к рекламным метрикам. | Зависит от наличия spend/clicks/orders/revenue. |
| `impact_confidence` | Доверие к оценке эффекта ручного действия. | Зависит от наличия данных до/после действия и отсутствия сильных confounders. |

## Общие SERP-Метрики

Первая страница выдачи WB в этом проекте считается как `best_position <= 100`.
Новые витрины должны использовать поля `top100_*`. Старые поля `top20_*` оставлены как legacy aliases для совместимости старых Excel/отчетов, но их расчет теперь также основан на первой странице `top-100`.

| Поле | Описание | Lineage / логика |
|---|---|---|
| `best_position` | Лучшая позиция SKU в выдаче внутри зерна. | `Silver silver_serp_products.best_position`; Bronze SERP схлопывается по `snapshot_ts + query + dest + nm_id`. |
| `organic_position` | Лучшая органическая позиция. | `Silver silver_serp_products.organic_position`; учитываются строки без рекламного признака. |
| `ad_position` | Лучшая рекламная позиция. | `Silver silver_serp_products.ad_position`; учитываются строки с рекламным признаком. |
| `is_advert` | Был ли SKU замечен как рекламный. | `Silver was_advert` -> Gold `is_advert`; обычно max/flag по группе. |
| `price_rub` | Цена в публичном SERP. | `Silver price_snapshot_avg` -> Gold `price_rub`. |
| `discount_percent` | Максимальная скидка в публичном/official price snapshot. | `Silver discount_percent_max`; в SKU-control может fallback на official discount. |
| `feedbacks` | Количество отзывов. | `Silver silver_serp_products.feedbacks`; fallback из `silver_sku_attributes`. |
| `review_rating` / `rating` | Рейтинг карточки. | `Silver silver_serp_products.review_rating`; в mart visibility переименован в `rating`. |
| `total_quantity` | Остаток/доступное количество из публичных данных. | `Silver total_quantity_max`. |
| `time2` / `delivery_time2` | Время доставки/логистики из public SERP. | `Silver delivery_time2_min`; в mart visibility переименован в `delivery_time2`. |
| `wh_label` | Склад/warehouse label из выдачи. | `Silver wh_label`. |
| `query_frequency` | Эффективная дневная частотность запроса. | Из `fact_query_day`: day, иначе week/7, иначе month/30, иначе quarter/90, иначе latest positive по `norm_query`. |
| `position_weight` | Вес позиции в выдаче. | Rule-based функция `position_weight(best_position)`: чем выше позиция, тем больше вес. |
| `region_coefficient` | Коэффициент региона. | `dest_label` -> `REGION_COEFFICIENTS`; если регион неизвестен, 1.0. |
| `exposure_score` | Оценка видимости. | `query_frequency * position_weight * region_coefficient`, округляется до 4 знаков. |

## Общие Экономические Метрики

| Поле | Описание | Lineage / логика |
|---|---|---|
| `orders_qty` | Заказы, шт. | `fact_friend_sales_day` из official orders/as-of orders. |
| `sales_qty` | Продажи/выкупы, шт. | `fact_friend_sales_day` из official sales. |
| `return_qty` / `returns_qty` | Возвраты, шт. | `fact_friend_sales_day` из official sales/returns. |
| `revenue` | Выручка. | Official sales/orders aggregation, нормализованная в `fact_friend_sales_day`. |
| `wb_payout` | К перечислению WB. | Official sales/finance fields, нормализованные в `fact_friend_sales_day`. |
| `buyout_rate` | Доля выкупа. | `sales_qty / orders_qty`, если orders > 0, иначе fallback denominator 1. |
| `cogs` | Себестоимость единицы. | `unit_costs_manual.csv` / `sebestoimost.xlsx`; fallback estimated COGS по SKU attributes. |
| `cogs_total` | Себестоимость проданных единиц. | `cogs * sales_qty`. |
| `wb_commission` | Комиссия WB. | Actual official finance если есть, иначе assumption из unit-cost workbook. |
| `wb_logistics` | Логистика WB. | Actual official finance если есть, иначе assumption. |
| `storage` | Хранение. | Actual finance если есть, иначе assumption. |
| `paid_acceptance` | Платная приемка. | Actual finance если есть, иначе assumption. |
| `ad_spend` | Рекламные расходы. | Для economics сейчас assumption; для ads marts из official ads `nm_sum`. |
| `tax` | Налог. | Assumption из unit-cost workbook. |
| `return_losses` | Потери на обратной логистике/возвратах. | `return_qty * assumption`, fallback на assumption column. |
| `gross_profit` | Валовая прибыль. | `revenue - wb_commission - wb_logistics - cogs_total`. |
| `contribution_margin` | Маржинальная прибыль после операционных расходов. | `gross_profit - storage - paid_acceptance - ad_spend - return_losses`. |
| `net_profit` | Чистая прибыль. | `contribution_margin - tax - penalties - deductions - acquiring_fee`. |
| `profit_per_order` | Прибыль на заказ. | `net_profit / orders_qty`, denominator 1 если orders = 0. |

## data_quality_report.csv

Назначение: контроль свежести и наполненности источников.

Зерно: `source_name + file_path`.

| Поле | Описание | Lineage / логика |
|---|---|---|
| `source_name` | Имя источника/слоя. | Список источников в `build_data_quality_report`. |
| `file_path` | Полный путь к проверяемому файлу. | Gold/Silver/Bronze/input path. |
| `file_name` | Имя файла. | Из `Path.name`. |
| `required_flag` | Обязательный ли источник для контура. | Конфигурация quality report. |
| `rows` | Количество строк. | Чтение CSV и `len(df)`. |
| `last_fetched_at` | Последнее время изменения/получения. | File mtime или timestamp из данных, если доступен. |
| `freshness_hours` | Возраст данных в часах. | `now - last_fetched_at`. |
| `errors` | Ошибки источника. | Error files/manifests или признак отсутствия обязательного файла. |
| `quality_status` | Итоговый статус качества. | Rule-based: ok/warn/error по rows, freshness, errors, required flag. |

## input/sku_map_combined.csv

Назначение: итоговый справочник SKU identity, который используется всеми Gold-витринами.

Зерно: `nm_id`.

| Поле | Описание | Lineage / логика |
|---|---|---|
| `nm_id` | Артикул WB. | Primary key из manual `input/sku_map.csv`; fallback из `silver_sku_map_inferred.csv`. |
| `vendor_code` | Артикул продавца. | Manual `sku_map`; fallback official content/prices, если был доступен. |
| `brand` | Бренд. | Manual `sku_map` имеет приоритет; fallback inferred/public SERP/official content. |
| `sku_group` | Бизнес-группа SKU. | Manual `sku_map`; fallback inferred из названия SERP/card: размер + комплектность. |
| `sku_size`, `width_cm`, `height_cm`, `set_qty` | Нормализованный размер и комплектность. | Manual values; fallback regex/parser из `silver_sku_attributes` и public SERP product name. |
| `is_own_sku`, `is_friend_sku`, `is_focus_competitor`, `is_competitor_focus` | Бизнес-флаги. | Manual flags; fallback inferred flags, обычно competitor focus для public competitor rows. |
| `launch_priority` | Приоритет запуска/работы. | Manual `sku_map`. |
| `inference_confidence` | Доверие к inferred mapping. | `silver_sku_map_inferred.csv`. |
| `sku_map_source` | Источник строки. | `manual`, если строка пришла из `input/sku_map.csv`; `inferred_serp`, если создана из public SERP. |

## fact_manual_actions.csv

Назначение: нормализованный журнал ручных действий.

Зерно: одна строка из `input/manual_actions.csv`.

| Поле | Описание | Lineage / логика |
|---|---|---|
| `action_ts` | Время действия. | `input/manual_actions.csv.action_ts`. |
| `nm_id` | Артикул WB. | `input/manual_actions.csv.nm_id`. |
| `sku_group` | Бизнес-группа SKU. | `input/manual_actions.csv.sku_group`. |
| `action_type` | Тип действия: price/ad/promo/stock/seo/photo/etc. | `input/manual_actions.csv.action_type`. |
| `old_value` | Старое значение. | `input/manual_actions.csv.old_value`. |
| `new_value` | Новое значение. | `input/manual_actions.csv.new_value`. |
| `cost_rub` | Стоимость действия. | `input/manual_actions.csv.cost_rub`. |
| `comment` | Комментарий. | `input/manual_actions.csv.comment`. |

## fact_query_day.csv

Назначение: дневной факт по запросу: спрос, SERP-конкуренция, интент.

Зерно: `norm_query + query + wb_date`.

| Поле | Описание | Lineage / логика |
|---|---|---|
| `norm_query`, `query`, `wb_date` | Ключ запроса и дата. | `silver_query_frequency` + `silver_serp_products`. |
| `avg_price_top20` | Средняя цена top-20. | Из `silver_serp_products.price_snapshot_avg` по позициям `best_position <= 20`, group by query/date. |
| `median_feedbacks_top20` | Медиана отзывов top-20. | `silver_sku_attributes.feedbacks` / SERP feedbacks, median по top-20. |
| `weak_top20_count` | Количество слабых карточек top-20. | `feedbacks < 50 OR photo_count < 5 OR keyword_coverage_score < 0.35`. |
| `ad_share_top20` | Доля рекламы в top-20. | Mean `was_advert` среди top-20. |
| `top_suppliers_concentration` | Доля крупнейшего поставщика в top-20. | `max(count(supplier_id)) / count(non-empty supplier_id)`. |
| `month`, `quarter`, `week`, `yesterday`, `day` | Сырые частотности по периодам. | `silver_query_frequency.query_count` pivot по `period_grain`. |
| `query_frequency_day` | Дневная частотность. | `period_grain=day/yesterday` из WB Excel/API frequency. |
| `query_frequency_week` | Недельная частотность. | `period_grain=week`. |
| `query_frequency_month` | Месячная частотность. | `period_grain=month`. |
| `query_frequency_quarter` | Квартальная частотность. | `period_grain=quarter`. |
| `query_trend_7d` | Тренд спроса. | Средний/последний `query_count_delta_percent` из query frequency. |
| `query_seasonality_index` | Индекс сезонности. | `max(day, yesterday) / quarter_avg_day`; если quarter=0, то 0. |
| `query_freq` | Текст запроса из частотки. | `silver_query_frequency.query`. |
| `top_order_subject` | Предмет WB с наибольшими заказами по запросу. | `silver_query_frequency.top_order_subject`. |
| `query_cluster` | Кластер запроса. | `dim_query.query_cluster`. |
| `intent` | Интент: size/material/room/general. | `dim_query.intent`. |
| `has_size` | Есть ли размер в запросе. | `dim_query.has_size`. |
| `width_from_query`, `height_from_query` | Размер, извлеченный из текста запроса. | `dim_query` regex parser. |
| `material_token` | Материал из запроса. | `dim_query.material_token`. |
| `room_token` | Комната/сценарий из запроса. | `dim_query.room_token`. |
| `commercial_score` | Коммерческая насыщенность запроса. | `dim_query.commercial_score`, rule-based tokens. |

## fact_sku_query_dest_day.csv

Назначение: базовый факт видимости SKU по запросу и региону. Это основной источник для query/SKU visibility.

Зерно: `nm_id + query + dest + wb_date + snapshot_ts`.

| Поле | Описание | Lineage / логика |
|---|---|---|
| `nm_id`, `query`, `norm_query`, `dest`, `dest_label`, `snapshot_ts_utc`, `snapshot_ts_msk`, `wb_date` | Ключи и время наблюдения. | `silver_serp_products`. |
| `best_position`, `organic_position`, `ad_position`, `is_advert`, `price_rub`, `discount_percent`, `feedbacks`, `review_rating`, `total_quantity`, `time2`, `brand`, `supplier`, `supplier_id`, `wh_label` | SERP/card snapshot metrics. | См. "Общие SERP-Метрики"; прямой перенос/rename из `silver_serp_products`. |
| `query_frequency` | Эффективная дневная частотность. | Join `fact_query_day` по `norm_query + wb_date`; fallback latest positive by `norm_query`. |
| `position_weight` | Вес позиции. | `position_weight(best_position)`. |
| `region_coefficient` | Региональный коэффициент. | `dest_label -> REGION_COEFFICIENTS`; default 1.0. |
| `exposure_score` | Видимость. | `query_frequency * position_weight * region_coefficient`. |
| `vendor_code`, `manual_brand`, `sku_group`, `width_cm`, `height_cm`, `set_qty`, `is_own_sku`, `is_friend_sku`, `is_focus_competitor`, `launch_priority`, `sku_size`, `is_competitor_focus`, `inference_confidence`, `sku_map_source` | SKU identity/business mapping. | `input/sku_map.csv` + fallback `silver_sku_map_inferred.csv`; combined table written to `gold/input/sku_map_combined.csv`. |

## mart_intraday_serp_change.csv

Назначение: изменение выдачи внутри дня.

Зерно: `wb_date + query + dest + nm_id`.

| Поле | Описание | Lineage / логика |
|---|---|---|
| `wb_date`, `query`, `dest`, `nm_id`, `dest_label`, `sku_group`, `sku_size`, `width_cm`, `height_cm`, `set_qty` | Ключи и размерный контекст. | `fact_sku_query_dest_day` + `sku_map_combined`. |
| `first_snapshot_ts` | Первый snapshot внутри группы. | Sort by `snapshot_ts_msk`, first. |
| `latest_snapshot_ts` | Последний snapshot внутри группы. | Sort by `snapshot_ts_msk`, last. |
| `first_position` | Позиция в первом snapshot. | First `best_position`. |
| `latest_position` | Позиция в последнем snapshot. | Last `best_position`. |
| `best_position` | Лучшая позиция за день. | Min `best_position`. |
| `worst_position` | Худшая позиция за день. | Max `best_position`. |
| `avg_position` | Средняя позиция за день. | Mean `best_position`. |
| `first_price` | Цена в первом snapshot. | First `price_rub`. |
| `latest_price` | Цена в последнем snapshot. | Last `price_rub`. |
| `avg_price` | Средняя цена за день. | Mean `price_rub`. |
| `ad_seen_count` | Сколько раз SKU был рекламным. | Sum `is_advert`. |
| `snapshot_count` | Количество уникальных snapshot. | Nunique `snapshot_ts_msk`. |
| `position_delta` | Изменение позиции. | `latest_position - first_position`; отрицательное значение означает улучшение позиции. |
| `price_delta` | Изменение цены. | `latest_price - first_price`. |
| `data_confidence` | Доверие. | Score: до 65% за количество snapshot (cap 4), 35% за валидную позицию. |

## fact_friend_sales_day.csv

Назначение: реальные продажи/заказы по кабинету друга/своему кабинету.

Зерно: `friend_sku + nm_id + wb_date`.

| Поле | Описание | Lineage / логика |
|---|---|---|
| `friend_sku` | Артикул продавца или внутренний SKU. | Official orders/sales vendor fields. |
| `nm_id`, `wb_date` | SKU и дата. | Official orders/sales. |
| `orders_qty` | Количество заказов. | Official orders aggregation. |
| `cancel_qty` | Количество отмен. | Official orders/sales status fields, если доступны. |
| `orders_asof_matched_qty` | Заказы, которые можно связать с предшествующим public snapshot. | `silver_friend_orders_asof`. |
| `orders_asof_unmatched_qty` | Реальные заказы без подходящего snapshot. | `silver_friend_orders_asof`. |
| `sales_qty` | Выкупы/продажи. | Official sales aggregation. |
| `return_qty` | Возвраты. | Official sales/returns fields. |
| `revenue` | Выручка. | Official sales price/revenue fields. |
| `wb_payout` | К перечислению WB. | Official sales payout fields. |
| `buyout_rate` | Выкуп. | `sales_qty / orders_qty`. |

## mart_review_proxy_calibration.csv

Назначение: калибровка прокси продаж через новые отзывы.

Зерно: `segment_type + segment_value + lag_days`.

| Поле | Описание | Lineage / логика |
|---|---|---|
| `segment_type` | Тип сегмента калибровки. | Обычно общий сегмент или SKU/category segment. |
| `segment_value` | Значение сегмента. | Из SKU/category attributes. |
| `lag_days` | Лаг между продажей и отзывом. | Rule/config in calibration builder. |
| `calibration_status` | Статус калибровки. | Enough/insufficient events. |
| `sku_count` | Количество SKU в сегменте. | Count distinct nm_id. |
| `review_delta_events` | Количество событий прироста отзывов. | Из review snapshots. |
| `new_reviews` | Новые отзывы. | Delta feedbacks по snapshots. |
| `sales_qty_lagged` | Продажи с учетом лага. | `fact_friend_sales_day.sales_qty` shifted/windowed. |
| `orders_qty_lagged` | Заказы с учетом лага. | `fact_friend_sales_day.orders_qty` shifted/windowed. |
| `calibrated_review_ratio` | Сколько продаж приходится на 1 новый отзыв. | `sales_qty_lagged / new_reviews`, если достаточно данных. |
| `recommended_review_ratio` | Рекомендованный fallback ratio. | Calibrated ratio или default assumption. |
| `validation_mae` | Ошибка валидации. | MAE между proxy и факт продаж, если есть validation sample. |
| `notes` | Комментарии. | Builder diagnostics. |

## fact_review_sales_proxy_day.csv

Назначение: дневная прокси-оценка продаж по отзывам.

Зерно: `nm_id + proxy_wb_date`.

| Поле | Описание | Lineage / логика |
|---|---|---|
| `nm_id` | Артикул WB. | Review snapshots. |
| `proxy_wb_date` | Дата, на которую относится proxy. | Review snapshot date минус/плюс lag. |
| `review_snapshot_date` | Дата snapshot отзывов. | `silver_sku_review_snapshots`. |
| `lag_days` | Лаг отзывов. | Из calibration. |
| `new_reviews_lagged` | Новые отзывы с учетом лага. | Delta feedbacks shifted. |
| `calibrated_review_ratio` | Коэффициент продаж на отзыв. | `mart_review_proxy_calibration`. |
| `review_ratio_source` | Источник коэффициента. | calibrated/default/insufficient. |
| `review_sales_proxy` | Прокси продаж. | `new_reviews_lagged * calibrated_review_ratio`. |

## fact_sku_day.csv

Назначение: дневной факт по SKU, совмещает public visibility, stock, social proof и official labels.

Зерно: `nm_id + wb_date`.

| Поле | Описание | Lineage / логика |
|---|---|---|
| `nm_id`, `wb_date` | Ключи. | `fact_sku_query_dest_day` + `fact_friend_sales_day`. |
| `exposure_proxy` | Суммарная public visibility. | Sum/aggregate `fact_sku_query_dest_day.exposure_score` по SKU/date. |
| `avg_price` | Средняя public price. | Mean `fact_sku_query_dest_day.price_rub`. |
| `min_price` | Минимальная public price. | Min `price_rub`. |
| `best_position` | Лучшая позиция SKU за день. | Min `best_position`. |
| `ad_share` | Доля рекламных появлений. | Mean `is_advert`. |
| `stock_qty` | Остаток. | Aggregate `total_quantity`. |
| `avg_delivery_time` | Среднее время доставки. | Mean `time2`. |
| `orders_qty`, `sales_qty`, `returns_qty`, `orders_asof_matched_qty`, `orders_asof_unmatched_qty`, `buyout_rate`, `revenue`, `wb_payout` | Official labels. | `fact_friend_sales_day`, left join by `nm_id + wb_date`. |
| `stockout_flag` | Нет остатка. | `stock_qty <= 0`. |
| `days_of_stock` | Дней остатка. | `stock_qty / orders_qty`, denominator 1 если orders=0. |
| `review_sales_proxy`, `new_reviews_lagged` | Прокси продаж по отзывам. | `fact_review_sales_proxy_day`. |
| `stock_depletion_proxy` | Прокси спроса по снижению остатков. | Delta stock; положительное снижение трактуется как proxy. |
| `price_change_flag` | Было изменение цены. | Diff public/official price по `nm_id`; 1 если цена изменилась. |
| `feedbacks`, `rating`, `new_feedbacks`, `rating_delta` | Социальное доказательство и его динамика. | Aggregation/delta из SERP/card attributes by SKU/date. |
| `photo_count`, `description_len`, `seo_score` | Качество карточки. | `silver_sku_attributes` / content/card JSON when available. |
| `delivery_time2` | Доставка из public SERP. | `fact_sku_query_dest_day.time2`. |
| `ad_flag` | Было рекламное появление. | Max `is_advert`. |
| SKU identity fields | Бизнес-маппинг. | См. "Общие Поля". |

## fact_sku_economics_day.csv

Назначение: дневная экономика SKU.

Зерно: `nm_id + wb_date`.

| Поле | Описание | Lineage / логика |
|---|---|---|
| `nm_id`, `wb_date`, `orders_qty`, `cancel_qty`, `sales_qty`, `return_qty`, `revenue`, `wb_payout`, `buyout_rate` | Базовые official sales/order метрики. | `fact_friend_sales_day`, group by `nm_id + wb_date`. |
| `width`, `width_cm`, `height_cm`, `set_qty`, SKU identity fields | Размеры и бизнес-группа. | `input/sku_map.csv` + `silver_sku_map_inferred.csv`. |
| `cogs`, `fabric_cost`, `sewing_cost`, `packaging_cost`, `fittings_cost`, `cogs_source` | Себестоимость. | `unit_costs_manual.csv`, `sebestoimost.xlsx`, fallback estimate by SKU attributes. |
| `wb_commission`, `wb_logistics`, `storage`, `paid_acceptance`, `penalties`, `deductions`, `acquiring_fee` | Actual/assumption расходы. | Official finance если есть; иначе assumptions из unit-cost workbook. |
| `*_assumption` | Расчетная оценка расходов. | `cost_assumption_series(unit_costs, category, revenue)`. |
| `cogs_total` | Суммарная себестоимость. | `cogs * sales_qty`. |
| `return_losses` | Потери возвратов. | `return_qty * reverse_logistics_assumption`; fallback assumption. |
| `tax` | Налог. | Tax assumption. |
| `ad_spend` | Рекламный расход для экономики. | В economics сейчас assumption; фактическая реклама есть в ads marts. |
| `gross_profit` | Валовая прибыль. | `revenue - wb_commission - wb_logistics - cogs_total`. |
| `contribution_margin` | Маржинальная прибыль. | `gross_profit - storage - paid_acceptance - ad_spend - return_losses`. |
| `net_profit` | Чистая прибыль. | `contribution_margin - tax - penalties - deductions - acquiring_fee`. |

## features_sku_day.csv

Назначение: feature table для моделей и scoring.

Зерно: `nm_id + wb_date`.

| Поле | Описание | Lineage / логика |
|---|---|---|
| `best_position_1d` | Лучшая позиция за день. | `fact_sku_day.best_position`. |
| `avg_position_7d` | Средняя позиция за 7 дней. | Rolling mean по SKU. |
| `position_delta_3d` | Изменение позиции за 3 дня. | Delta/rolling сравнение позиции. |
| `orders_asof_matched_qty`, `orders_asof_unmatched_qty` | As-of заказы. | `fact_sku_day`. |
| `query_demand_1d` | Спрос по запросам за день. | Sum `fact_sku_query_dest_day.query_frequency` по SKU/date. |
| `query_demand_7d` | 7-дневный спрос. | Rolling sum/mean по SKU. |
| `price_delta_7d` | Изменение цены за 7 дней. | Rolling diff price. |
| `feedbacks`, `new_reviews_lagged`, `review_sales_proxy`, `feedback_velocity_7d`, `rating_delta` | Review/social features. | `fact_sku_day` + rolling calculations. |
| `stock_qty`, `stockout_flag`, `stock_days_left`, `avg_delivery_time` | Stock/logistics features. | `fact_sku_day`. |
| `photo_count`, `seo_score`, `description_len` | Content features. | `fact_sku_day`. |
| `weak_top20_count`, `ad_share`, `ad_share_7d` | Competition/ad features. | `fact_query_day`, `fact_sku_day`, rolling ads share. |
| `margin_per_unit`, `profit_per_order`, `net_profit`, `contribution_margin` | Profit features. | `fact_sku_economics_day`. |

## mart_niche_query_score.csv

Назначение: оценка ниш/запросов для выбора, где атаковать.

Зерно: `norm_query + query + wb_date`.

| Поле | Описание | Lineage / логика |
|---|---|---|
| Базовые поля из `fact_query_day` | Спрос, интент, top-20 метрики. | Прямой перенос из `fact_query_day`. |
| `top20_products` | Количество SKU в top-20. | Count distinct `nm_id` among top-20. |
| `median_price_top20`, `avg_price_top20_public` | Price top-20. | Median/mean `price_rub` among top-20. |
| `median_feedbacks_top20_public` | Median feedbacks top-20. | Median `feedbacks`. |
| `avg_rating_top20` | Средний рейтинг top-20. | Mean `review_rating`. |
| `ad_share_top20_public` | Доля рекламы top-20. | Mean `is_advert`. |
| `weak_top20_count_public` | Слабые карточки top-20. | `feedbacks < 50 OR photo_count < 5 OR keyword_coverage_score < 0.35 OR delivery_time > 48`. |
| `avg_delivery_time_top20` | Средняя доставка top-20. | Mean `time2`. |
| `stock_available_top20` | Сколько top-20 SKU имеют остаток. | Count `total_quantity > 0`. |
| `median_cogs`, `median_estimated_variable_cost`, `median_estimated_margin`, `median_estimated_margin_rate` | Экономика top-20. | Join estimated COGS + unit cost assumptions; margin = price - variable cost. |
| `top_sizes`, `top_materials`, `top_colors` | Частые размеры/материалы/цвета. | Top values from SKU attributes among top-20. |
| `top_suppliers_concentration_public` | Концентрация поставщика. | Largest supplier share among top-20. |
| `query_frequency_latest_positive`, `query_frequency_effective` | Эффективный спрос. | Exact day/week/month/quarter fallback; latest positive fallback. |
| `demand_score` | Score спроса. | `scale_01(query_frequency_effective)`. |
| `trend_score` | Score тренда. | `trend clipped -50..50` + seasonality score, weights 0.7/0.3. |
| `margin_score` | Score маржи. | `median_estimated_margin_rate clipped 0..0.8 / 0.8`. |
| `competition_weakness_score` | Насколько конкуренция слабая. | `feedback_weakness*0.45 + weak_cards*0.35 + concentration_access*0.2`. |
| `entry_accessibility_score` | Насколько легко войти. | `ad_access*0.5 + concentration_access*0.3 + weak_cards*0.2`. |
| `warehouse_feasibility_score` | Насколько реально закрыть склад/доставку. | `stock_score*0.45 + delivery_score*0.55`. |
| `niche_score` | Итоговый score ниши. | Product of clipped component scores * 100. |
| `niche_summary` | Текстовое резюме. | Rule-based текст по demand/competition/margin. |

## mart_query_recommendations.csv

Назначение: рекомендации по preset/query groups.

Зерно: `preset_group_key + preset_id`.

| Поле | Описание | Lineage / логика |
|---|---|---|
| `preset_group_key`, `preset_id`, `normquery_main`, `query`, `wb_date` | Ключ preset-группы и основной запрос. | Bronze query preset files + `mart_niche_query_score`. |
| `recommended_action` | Рекомендация. | Rule-based: SEO/ad/matrix/monitor/avoid/parse. |
| `recommendation_reason` | Причина рекомендации. | Text assembled from scores and evidence. |
| `query_opportunity_score` | Итоговый opportunity score preset. | Weighted score from demand, niche score, parsed SERP evidence. |
| `parsed_serp_evidence` | Есть ли SERP evidence. | Признак наличия public parsed SERP. |
| Intent/size/material/room/mount/commercial fields | Классификация запроса. | Query parser/preset metadata. |
| `query_variants_count`, `query_count_sum`, `avg_queries_per_day_sum` | Суммарный спрос группы. | Sum/count по raw query variants inside preset. |
| `query_frequency_effective_preset` | Effective preset demand. | `avg_queries_per_day_sum`, scaled/rounded. |
| `top_query`, `top_query_count`, `total_catalog_top_query` | Главный запрос группы. | Max frequency/catalog from preset query variants. |
| top-20 competition fields | Цена, отзывы, слабые карточки, реклама, концентрация, доставка, остаток. | From `mart_niche_query_score` / public SERP top-20 metrics. |
| score fields | `demand_score`, `trend_score`, `margin_score`, `competition_weakness_score`, `entry_accessibility_score`, `warehouse_feasibility_score`, `niche_score`. | From `mart_niche_query_score`, aggregated to preset. |
| `top_sizes`, `top_materials`, `top_colors`, `queries` | Состав группы. | Aggregated top tokens and query list. |

## mart_query_variant_recommendations.csv

Назначение: рекомендации по отдельным вариантам запросов внутри preset.

Зерно: `query + preset_group_key + preset_id`.

| Поле | Описание | Lineage / логика |
|---|---|---|
| `query`, `query_count`, `avg_queries_per_day` | Вариант запроса и спрос. | Bronze query preset/raw Excel frequency. |
| `preset_group_key`, `preset_id`, `normquery`, `normquery_main` | Связь с preset. | Query preset files. |
| `catalog_type`, `catalog_value`, `total_catalog` | Каталог/предмет WB. | Query totals / preset metadata. |
| `recommended_action`, `recommendation_reason`, `query_opportunity_score`, `intent_type`, `query_frequency_effective_preset`, `niche_score` | Рекомендации и scores. | Наследуются из `mart_query_recommendations` / `mart_niche_query_score`. |

## mart_query_coverage.csv

Назначение: контроль покрытия спроса парсингом и preset selection.

Зерно: `query + preset_group_key/preset_id`.

| Поле | Описание | Lineage / логика |
|---|---|---|
| `query`, `norm_query`, `period_grain`, `top_order_subject` | Raw query identity. | Input WB Excel/query frequency. |
| `raw_query_count`, `raw_avg_queries_per_day` | Сырой спрос из Excel. | Query frequency import. |
| `preset_group_key`, `preset_id`, `normquery`, `catalog_type`, `catalog_value`, `total_catalog` | Preset/catalog mapping. | Bronze query preset artifacts and query totals. |
| `selected_flag`, `selected_query` | Был ли запрос выбран в public parse. | Selected top preset/query list. |
| `covered_query_count`, `lost_query_count` | Покрытый/потерянный спрос count. | If selected then covered else lost. |
| `covered_avg_queries_per_day`, `lost_avg_queries_per_day` | Покрытый/потерянный дневной спрос. | Split raw avg demand by selected flag. |
| `coverage_ratio_total` | Доля покрытого спроса. | `covered_avg_queries_per_day / raw_avg_queries_per_day`, aggregated where needed. |
| `coverage_status` | Статус покрытия. | Rule-based: covered/partial/lost/no_demand. |
| `data_confidence` | Доверие. | Наличие raw demand + preset mapping + selected evidence. |

## mart_matrix_candidates.csv

Назначение: кандидаты для товарной матрицы.

Зерно: `category + query_cluster + width + height + color + komplektnost`.

| Поле | Описание | Lineage / логика |
|---|---|---|
| `category`, `query_cluster`, `width`, `height`, `color`, `komplektnost` | Кандидатная группа. | Parsed query/SKU attributes from `silver_sku_attributes`, `fact_sku_query_dest_day`, `mart_niche_query_score`. |
| `launch_priority` | Приоритет запуска. | Rule-based from matrix score thresholds. |
| `matrix_score` | Итоговый score кандидата. | Weighted combination of demand, competition, margin, stock complexity. |
| `demand_score` | Спрос. | From query/niche demand score. |
| `competition_score` | Слабость конкуренции. | From weak top-20, feedbacks, concentration, ad share. |
| `margin_score` | Потенциал маржи. | From estimated margins. |
| `stock_complexity` | Сложность остатков/складов. | Based on stock availability and delivery. |
| `demand_daily_est` | Оценка дневного спроса. | Sum effective query demand. |
| `parsed_query_count`, `candidate_sku_count`, `serp_rows` | Объем evidence. | Counts from fact tables. |
| `avg_price`, `median_price`, `median_feedbacks`, `ad_share_top20`, `ad_share_serp`, `top_suppliers_concentration` | Конкурентная среда. | Aggregations from SERP/top-20. |
| `stock_available_top20`, `avg_delivery_time_top20`, `stock_qty_max`, `avg_delivery_time` | Stock/logistics. | SERP aggregations. |
| `top_queries`, `sample_nm_ids`, `sample_materials`, `top_materials`, `top_colors_from_query` | Примеры evidence. | Top/list aggregations. |
| `launch_reason` | Объяснение. | Rule-based текст по score components. |

## mart_warehouse_score.csv

Назначение: оценка регионов/складов.

Зерно: `dest + dest_label + wb_date + query_cluster`.

| Поле | Описание | Lineage / логика |
|---|---|---|
| `dest`, `dest_label`, `wb_date`, `query_cluster` | Ключ региона и кластера. | `fact_sku_query_dest_day` + latest niche cluster. |
| `warehouse_priority` | Приоритет склада/региона. | Rule-based by `warehouse_score`. |
| `warehouse_score` | Итоговый score. | Weighted demand, delivery gap, stock gap, ad access. |
| `warehouse_recommendation` | Рекомендация. | Rule-based text/action. |
| `demand_score` | Спрос региона. | `scale_01(demand_daily_est)`. |
| `delivery_gap_score` | Проблема доставки. | Higher when delivery time worse. |
| `stock_gap_score` | Проблема остатков. | Higher when stock availability lower. |
| `ad_access_score` | Доступность через рекламу. | Based on ad share. |
| `demand_daily_est`, `parsed_query_count`, `sku_count`, `serp_rows` | Evidence volume. | Aggregations from `fact_sku_query_dest_day`. |
| `exposure_score_sum`, `best_position_median`, `avg_delivery_time`, `stock_available_share`, `avg_stock_qty`, `ad_share` | SERP/stock/logistics metrics. | Aggregations by region/cluster/date. |
| `top_queries`, `sample_nm_ids` | Примеры. | Top/list aggregations. |

## mart_sku_opportunity_score.csv

Назначение: приоритет SKU для роста/контроля.

Зерно: `nm_id + wb_date`.

| Поле | Описание | Lineage / логика |
|---|---|---|
| `sku_priority` | Приоритет SKU. | Rule-based by `sku_opportunity_score`. |
| `sku_opportunity_score` | Итоговый score. | Weighted demand, profit, content gap, card quality, feedback entry, availability, position. |
| `sku_recommendation`, `sku_basis` | Рекомендация и объяснение. | Rule-based from score components. |
| `product_name`, `subject_id`, `width`, `height`, `is_set`, `material_tokens`, `color_tokens` | Product attributes. | `silver_sku_attributes`. |
| `demand_score`, `query_demand`, `exposure_sum`, `best_query_position`, `query_count`, `top_queries`, `dest_coverage` | Query visibility/opportunity. | Aggregated from `fact_sku_query_dest_day`. |
| `profit_score`, `contribution_margin_per_unit`, `margin_rate`, `profit_priority`, `profit_basis`, `cost_data_quality` | Profit potential. | `mart_profit_score`. |
| `content_gap_score`, `card_data_quality_score`, `photo_count_effective`, `seo_score_effective` | Card/content quality. | `silver_sku_attributes` and rule-based scoring. |
| `feedback_entry_score`, `feedbacks_effective` | Social proof opportunity. | Lower feedbacks -> higher entry score. |
| `availability_score`, `stock_qty`, `avg_delivery_time` | Stock/logistics. | `fact_sku_day`. |
| `position_score` | Position opportunity. | Based on best query position. |

## mart_profit_score.csv

Назначение: ранжирование SKU по прибыльности.

Зерно: `nm_id + wb_date`.

| Поле | Описание | Lineage / логика |
|---|---|---|
| SKU identity fields | Бизнес-маппинг. | `sku_map_combined`. |
| `profit_priority` | A/B/C приоритет. | A если score >= 0.70 и margin_rate >= 0.25; B если score >= 0.50 и margin positive; иначе C. |
| `profit_score` | Итоговая прибыльность. | `scale_01(contribution_margin_per_unit)*0.45 + scale_01(net_profit_per_unit)*0.25 + margin_rate_score*0.30`. |
| `profit_basis` | Основание расчета. | `actual_friend_sales`, если есть actual sales, иначе `estimated_public`. |
| `cost_data_quality` | Качество себестоимости. | `actual_with_cogs`, `estimated_with_cogs`, `actual_without_cogs`, `insufficient_cost_data`. |
| `unit_price` | Цена единицы. | `avg_price` из public, fallback `revenue_effective / sales_qty_effective`. |
| `unit_cogs` | Себестоимость единицы. | Actual COGS if present, else estimated COGS. |
| `estimated_variable_cost_per_unit` | Оценка переменных расходов. | `unit_cogs + commission + logistics + storage + acceptance + ad + tax + return`. |
| `estimated_contribution_margin_per_unit` | Оценочная маржа. | `unit_price - estimated_variable_cost_per_unit`. |
| `contribution_margin_per_unit` | Маржа на единицу. | Actual contribution margin / sales if actual exists, else estimated. |
| `net_profit_per_unit` | Чистая прибыль на единицу. | Actual net profit / sales if actual exists, else estimated contribution margin. |
| `margin_rate` | Доля маржи. | `contribution_margin_per_unit / unit_price`, clipped -1..1. |
| `sales_qty_effective`, `revenue_effective` | Effective фактические или public values. | Actual official if available, otherwise fact SKU/public. |
| `actual_contribution_margin`, `actual_net_profit` | Фактические значения. | `fact_sku_economics_day`. |
| `cogs_source` | Источник COGS. | Manual/unit-cost/inferred source. |

## mart_query_sku_visibility.csv

Назначение: витрина номер один по видимости карточек в запросах.

Зерно: `wb_date + query + dest + nm_id`.

| Поле | Описание | Lineage / логика |
|---|---|---|
| `wb_date`, `query`, `dest`, `dest_label`, `nm_id` | Ключи. | `fact_sku_query_dest_day`. |
| `brand`, `supplier`, `sku_group`, `sku_size`, `width_cm`, `height_cm`, `set_qty` | Кто и что показывается. | `fact_sku_query_dest_day` + `sku_map_combined`. |
| `query_frequency`, `best_position`, `organic_position`, `ad_position`, `is_advert`, `price_rub`, `discount_percent`, `feedbacks`, `rating`, `total_quantity`, `delivery_time2`, `wh_label`, `position_weight`, `region_coefficient`, `exposure_score` | SERP visibility metrics. | From `fact_sku_query_dest_day`; `time2 -> delivery_time2`, `review_rating -> rating`. |
| `is_own_sku`, `is_friend_sku`, `is_focus_competitor`, `is_competitor_focus` | Ownership/focus flags. | `sku_map_combined`. |
| `data_confidence` | Доверие. | Score: query frequency 35%, valid position 35%, price 15%, stock field 15%. |

## mart_query_opportunity.csv

Назначение: какие запросы атаковать SEO/рекламой/матрицей.

Зерно: `wb_date + query + dest`.

| Поле | Описание | Lineage / логика |
|---|---|---|
| `wb_date`, `query`, `dest`, `dest_label` | Ключи. | `fact_query_day`; `dest/dest_label` добавляются, если доступны. |
| `query_frequency` | Дневной спрос. | day, иначе week/7. |
| `total_catalog` | Размер каталога/частотный proxy. | `total_catalog`, `query_total`, fallback `query_frequency_quarter`. |
| `avg_price_top20`, `median_price_top20`, `median_feedbacks_top20`, `ad_share_top20`, `weak_top20_count`, `top_suppliers_concentration` | Competition metrics. | `fact_query_day`; median delivery from `fact_sku_query_dest_day` top-20. |
| `avg_delivery_time_top20` | Доставка top-20. | Mean `time2/delivery_time2` among positions <= 20. |
| `opportunity_score` | Итоговый score. | `scale_01(query_frequency)*0.35 + scale_01(weak_top20_count)*0.25 + (1-ad_share)*0.20 + (1-concentration)*0.20`. |
| `recommended_action` | Рекомендация. | `seo_priority` if score >= 0.70 and ad_share < 0.35; `ad_test` if score >= 0.55 and ad_share >= 0.35; `matrix_candidate` if score >= 0.50 and weak>=5 and price>0; `avoid` if score<0.20; `parse_deeper` if demand<=0; else `monitor`. |
| `data_confidence` | Доверие. | Score: query_frequency 40%, total_catalog 20%, avg_price 20%, ad_share present 20%. |

## mart_daily_sku_control.csv

Назначение: ежедневная карточка управления SKU.

Зерно: `wb_date + nm_id`.

| Поле | Описание | Lineage / логика |
|---|---|---|
| SKU identity fields | Бизнесовая идентичность SKU. | `fact_sku_day` enriched from `sku_map_combined`. |
| `orders_qty`, `sales_qty`, `returns_qty`, `buyout_rate`, `revenue`, `wb_payout`, `net_profit`, `profit_per_order` | Продажи и прибыль. | `fact_sku_day` + `fact_sku_economics_day`; formulas см. "Общие Экономические Метрики". |
| `query_exposure_score` | Суммарная видимость SKU. | Sum `fact_sku_query_dest_day.exposure_score` by SKU/date. |
| `best_position` | Лучшая позиция SKU. | `fact_sku_day.best_position`. |
| `avg_position_top_queries` | Средняя позиция по parsed queries. | Mean `fact_sku_query_dest_day.best_position`. |
| `ad_share` | Доля рекламных появлений. | Mean `fact_sku_query_dest_day.is_advert`. |
| `organic_visibility_score` | Органическая видимость. | Share of rows where `organic_position <= 20`. |
| `official_price` | Цена из official price API. | `silver_price_sku_day.price_official`. |
| `public_price` | Цена из public SERP. | `silver_price_sku_day.price_serp_avg`, fallback `fact_sku_day.avg_price`. |
| `discount_percent` | Скидка. | `discount_official`, fallback `discount_percent_max`. |
| `price_change_flag` | Изменение official price. | Diff `official_price` by `nm_id`; 1 if changed. |
| `stock_qty`, `stockout_flag`, `days_of_stock`, `avg_delivery_time` | Остатки/доставка. | `fact_sku_day`; `stockout_flag = stock_qty <= 0`; `days_of_stock = stock_qty / orders_qty`. |
| `ad_spend`, `ad_orders`, `ad_drr` | Реклама. | `silver_ad_nm_day`: `nm_sum`, `nm_orders`; `ad_drr = ad_spend / revenue`. |
| `promo_active_flag` | Есть активная promo signal. | `silver_promo_sku_day`, grouped max. |
| `promo_margin_risk_flag` | Риск маржи в промо. | `promo_active_flag=1 AND net_profit < 120`. |
| `last_action_type`, `last_action_days_ago` | Последнее ручное действие. | `input/manual_actions.csv`; latest by `action_ts`. |
| `data_confidence`, `profit_confidence`, `ad_confidence` | Confidence flags. | Rule-based confidence scoring from price/exposure/stock, profit/cogs/revenue, ads/revenue. |

## mart_ad_profitability.csv

Назначение: прибыльность рекламы по кампании и SKU.

Зерно: `wb_date + advert_id + nm_id`.

| Поле | Описание | Lineage / логика |
|---|---|---|
| `wb_date`, `advert_id`, `nm_id` | Ключи. | Primary: `silver_ad_nm_day`; fallback Bronze official `wb_adv_fullstats_nm_*.csv`. |
| `brand`, `sku_group`, `sku_size`, `width_cm`, `height_cm`, `set_qty`, ownership flags | Размерный и бизнес-контекст SKU. | `sku_map_combined`: manual `sku_map.csv` + fallback `silver_sku_map_inferred.csv`. |
| `views` | Показы. | Sum `silver_ad_nm_day.nm_views`. |
| `clicks` | Клики. | Sum `silver_ad_nm_day.nm_clicks`. |
| `ctr` | CTR. | Mean `silver_ad_nm_day.nm_ctr`. |
| `cpc` | CPC. | Mean `silver_ad_nm_day.nm_cpc`. |
| `ad_spend` | Расход. | Sum `silver_ad_nm_day.nm_sum`. |
| `ad_orders` | Заказы с рекламы. | Sum `silver_ad_nm_day.nm_orders`. |
| `ad_revenue` | Revenue с рекламы. | Sum `silver_ad_nm_day.nm_sum_price`. |
| `cpm` | CPM. | `ad_spend / views * 1000`, denominator 1 если views=0. |
| `ad_drr` | ДРР рекламы. | `ad_spend / ad_revenue`, denominator 1 если revenue=0. |
| `ad_profit_est` | Оценка рекламной прибыли. | `ad_revenue - ad_spend`. |
| `avg_ad_position` | Средняя рекламная позиция. | Bronze official booster stats `avg_position`, grouped by date/campaign/SKU. |
| `recommended_action` | Рекомендация. | `scale` if `ad_drr<0.12 & ad_orders>0`; `reduce_bid` if `ad_drr>0.35 & ad_orders>0`; `pause` if `clicks>20 & ad_orders<=0`; `need_minus_phrases` if `clicks>20 & ctr<1`; else `keep`. |
| `data_confidence` | Доверие к строке. | Score from views/clicks/spend/revenue presence. |
| `ad_confidence` | Доверие к ad conclusions. | Score from spend>0, clicks>0, orders/revenue fields. |

## mart_promo_margin_guard.csv

Назначение: защита маржи в WB-акциях.

Зерно: `wb_date + nm_id + promotion_id`.

| Поле | Описание | Lineage / логика |
|---|---|---|
| `wb_date`, `nm_id`, `promotion_id` | Ключи. | `silver_promo_sku_day`; `promotion_id` fallback from `panelPromoId`. |
| `brand`, `sku_group`, `sku_size`, `width_cm`, `height_cm`, `set_qty`, ownership flags | Размерный и бизнес-контекст SKU. | `sku_map_combined`: manual `sku_map.csv` + fallback `silver_sku_map_inferred.csv`. |
| `current_price` | Текущая official/promo price. | `silver_price_sku_day.price_official`, fallback promo price. |
| `public_price` | Public SERP price. | `silver_price_sku_day.price_serp_avg` / card avg. |
| `plan_price` | Плановая цена в акции. | Expected `promo_plan_price`; сейчас 0, если не подключены official promo nomenclatures. |
| `plan_discount` | Плановая скидка. | Expected `promo_plan_discount`; сейчас 0 без promo nomenclatures. |
| `cogs`, `commission_est`, `logistics_est`, `tax_est`, `ad_cost_est` | Расходы. | Join `fact_sku_economics_day` by `nm_id + wb_date`. |
| `profit_current` | Прибыль по текущей цене. | `current_price - cogs - commission_est - logistics_est - tax_est - ad_cost_est`. |
| `profit_promo` | Прибыль по плановой цене акции. | `plan_price - cogs - commission_est - logistics_est - tax_est - ad_cost_est`. |
| `profit_delta` | Разница прибыли. | `profit_promo - profit_current`. |
| `margin_risk_flag` | Флаг риска. | `profit_promo < 120`. |
| `recommended_action` | Рекомендация. | `hard_stop` if `profit_promo<0`; `avoid_or_exit` if `0<=profit_promo<120`; `can_test` if `profit_promo>=120`; default `test`. |
| `data_confidence` | Доверие к данным акции. | Score from plan_price/current_price/cogs/promotion_id. |
| `profit_confidence` | Доверие к расчету прибыли. | Score from cogs, commission, logistics, tax, plan_price. |

## mart_action_impact.csv

Назначение: оценка эффекта ручных действий.

Зерно: `action_id + nm_id`.

Если `manual_actions.csv` пустой, файл будет пустым.

| Поле | Описание | Lineage / логика |
|---|---|---|
| `action_id` | ID действия. | `manual_1`, `manual_2`, ... по порядку строк input. |
| `nm_id`, `sku_group`, `action_ts`, `action_type` | Действие и SKU. | `input/manual_actions.csv`. |
| `orders_before_7d` | Заказы за 7 дней до действия. | Sum `fact_sku_day.orders_qty` from action_ts-7 to action_ts-1. |
| `orders_after_3d`, `orders_after_7d`, `orders_after_14d` | Заказы после действия. | Sum `orders_qty` from action date to +3/+7/+14 days. |
| `orders_delta_pct` | Изменение заказов. | `(orders_after_7d - orders_before_7d) / orders_before_7d * 100`; 0 если before=0. |
| `net_profit_before_7d`, `net_profit_after_7d` | Прибыль до/после. | Sum `fact_sku_economics_day.net_profit` in before/after windows. |
| `net_profit_delta_pct` | Изменение прибыли. | `(after - before) / abs(before) * 100`; 0 если before=0. |
| `position_before_7d`, `position_after_7d` | Средняя позиция до/после. | Mean `fact_sku_query_dest_day.best_position` in windows. |
| `position_delta` | Изменение позиции. | `position_after_7d - position_before_7d`. |
| `ad_spend_before_7d`, `ad_spend_after_7d` | Реклама до/после. | Sum `silver_ad_nm_day.nm_sum`. |
| `stockout_before`, `stockout_after` | Был ли stockout. | Mean `fact_sku_day.stockout_flag` > 0. |
| `impact_label` | Итог эффекта. | `positive` if orders +15% and profit не упал; `negative` if orders -15% или profit < 80% before; `neutral` if были orders; else `unclear`. |
| `data_confidence`, `impact_confidence` | Доверие. | Score from before/after orders, profit, position, stockout, ad spend stability. |
