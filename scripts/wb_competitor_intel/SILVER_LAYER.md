# Silver Layer

Silver layer is the cleaned and normalized layer built from saved Bronze CSV files. Bronze keeps raw history; Silver creates stable tables for joins and models.

Current join-ready outputs include:

- `silver_query_frequency.csv`
- `silver_unit_costs.csv`
- `silver_sku_map.csv`
- `silver_manual_actions.csv`
- `silver_content_cards.csv`
- `silver_content_card_sizes.csv`
- `silver_content_card_skus.csv`
- `silver_content_card_tags.csv`
- `silver_content_card_characteristics.csv`
- `silver_serp_products.csv`
- `silver_ad_nm_day.csv`
- `silver_ad_query_day.csv`
- `silver_promo_sku_day.csv`
- `silver_price_sku_day.csv`
- `silver_region_sales_day.csv`

## dim_sku_identity

Builder:

```powershell
python scripts\wb_competitor_intel\build_silver_sku_identity.py `
  --bronze-dir output\bronze_full_20260602 `
  --output-dir output\silver_full_20260602\sku_identity
```

Output:

```text
output/silver_full_20260602/sku_identity/
  dim_sku_identity.csv
  run_manifest.json
```

Row level: one known identity/variant evidence row for `nm_id` plus any available WB variant id and seller API variant evidence.

Main fields:

- `nm_id`: main WB product id.
- `root`: root id from public SERP/card detail when available.
- `imt_id`: card family id from `card.json`; falls back to `root`.
- `chrt_id`: WB variant id from `card.json` / public option data.
- `option_id`: same WB variant id naming used by SERP/card stock endpoints.
- `vendor_code`: vendor code from public card JSON or WB finance report.
- `friend_sku`: seller article from friend seller API (`supplierArticle` / `vendorCode`).
- `friend_barcode`: seller barcode / sku from seller API (`barcode` / `sku`).
- `friend_tech_size`: seller API size field.
- `brand`: normalized brand evidence from public and seller sources.
- `supplier_id`: public WB supplier id when available.
- `supplier_name`: public supplier name when available.
- `subject_id`: public subject id when available.
- `subject_name`: subject/category name from public and seller sources.
- `subject_root_name`: root category name from public and seller sources.
- `product_name`: public card title and finance title evidence.
- `has_public_card_json`: public `card.json` or derived SEO source supports this `nm_id`.
- `has_public_serp`: public SERP source supports this `nm_id`.
- `has_card_detail`: public card detail/stock source supports this `nm_id`.
- `has_official_content`: WB Content API cards list supports this `nm_id`.
- `has_friend_finance`: finance detailed report supports this row.
- `has_friend_orders`: Statistics API orders support this row.
- `has_friend_sales`: Statistics API sales/returns support this row.
- `identity_confidence`: `high`, `medium`, or `low` join quality.
- `identity_notes`: explanation for incomplete joins.
- `source_names`, `source_files`: lineage back to Bronze.
- `first_seen_snapshot_ts`, `latest_snapshot_ts`: source snapshot bounds.
- `evidence_rows`: number of Bronze rows contributing evidence.
- `sku_group`, `width_cm`, `height_cm`, `set_qty`, `is_own_sku`, `is_friend_sku`, `is_focus_competitor`, `launch_priority`: manual business identity from `silver_sku_map.csv` when available.

## Silver Input Tables

These tables normalize mandatory Bronze input files for joins:

- `silver_query_frequency.csv`: grain `query + period_grain + period_to`; includes `avg_queries_per_day`, `query_trend`, `query_seasonality`, `top_order_subject`.
- `silver_unit_costs.csv`: normalized cost assumptions from `bronze/input/unit_costs.csv`.
- `silver_sku_map.csv`: grain `nm_id`; maps WB ids to business SKU groups, sizes, ownership and launch flags.
- `silver_manual_actions.csv`: grain `action_ts + nm_id + action_type`; includes `before_7d`, `after_3d`, `after_7d`, `after_14d` windows.

## Silver Content Tables

These tables normalize `POST /content/v2/get/cards/list` from `bronze/official/content/`.

- `silver_content_cards.csv`: grain `nm_id`; official seller card identity, title, description, subject, dimensions, wholesale flags and update timestamps.
- `silver_content_card_sizes.csv`: grain `nm_id + chrtID`; size-level official card data.
- `silver_content_card_skus.csv`: grain `nm_id + chrtID + sku`; barcode-level official card data.
- `silver_content_card_tags.csv`: grain `nm_id + tag_id`; seller card labels.
- `silver_content_card_characteristics.csv`: grain `nm_id + characteristic_id + characteristic_index`; official characteristics with JSON-preserved values.

## Friend Sales Linkage

Seller APIs expose real sales and orders by `nmId`, seller article, barcode, and sometimes `techSize`, but they do not reliably expose WB `imt_id` or `chrt_id`.

To fix this, the pipeline extracts all friend `nmId` values from:

- `finance.sales_reports_detailed`
- `statistics.orders`
- `statistics.sales`

Then it deep-parses public `card.json` directly by those `nm_id` values. This enriches real seller sales with:

- `imt_id`
- `chrt_id` / `option_id`, where available
- `vendor_code`
- `brand`
- `subject_id`
- card-level SEO identity

Current enrichment file:

```text
scripts/wb_competitor_intel/input/friend_tulle_nm_ids.txt
```

Current direct-card Bronze output:

```text
output/bronze_full_20260602/friend_public_cardjson/
```

## Current Run Quality

For the current Bronze snapshot:

- `dim_sku_identity.csv`: 4,201 rows.
- Friend-linked rows: 534.
- Friend-linked rows with `imt_id`: 534.
- Friend-linked rows with `chrt_id`: 407.
- High-confidence rows: 505.

Rows remain `medium` when they are public-only competitor/catalog identities or when the seller API evidence is linked by `nm_id` but lacks a direct variant-level seller barcode.

## Full Silver Build

Full builder:

```powershell
python scripts\wb_competitor_intel\build_silver_layer.py `
  --bronze-dir output\bronze_full_20260602 `
  --output-dir output\silver_full_20260602
```

Current output:

```text
output/silver_full_20260602/
  dim_time.csv
  dim_query.csv
  silver_serp_products.csv
  silver_sku_attributes.csv
  silver_sku_review_snapshots.csv
  silver_friend_sales_asof.csv
  silver_friend_orders_asof.csv
  sku_identity/dim_sku_identity.csv
  run_manifest.json
```

Current row counts:

- `sku_identity/dim_sku_identity.csv`: 5,485
- `dim_time.csv`: 213,830
- `dim_query.csv`: 31,950
- `silver_serp_products.csv`: 39,815
- `silver_sku_attributes.csv`: 21,780
- `silver_sku_review_snapshots.csv`: 500
- `silver_friend_sales_asof.csv`: 11,872
- `silver_friend_orders_asof.csv`: 13,412

## dim_time

Calendar/time dimension built from every useful timestamp found in Bronze:

- `snapshot_ts`
- `fetched_at`
- `date`
- `lastChangeDate`
- `orderDt`
- `saleDt`
- `rrDate`
- `dateFrom`
- `dateTo`

Fields:

- `source_ts`: original timestamp from Bronze.
- `snapshot_ts_utc`: normalized UTC timestamp.
- `snapshot_ts_msk`: normalized Moscow/WB timestamp.
- `wb_date`: WB business date in Moscow time.
- `hour_bucket`: `morning`, `day`, `evening`, `night`.
- `hour_msk`: Moscow hour.
- `week`: ISO week.
- `month`: calendar month.
- `quarter`: calendar quarter.
- `time_key`: UTC timestamp key.

Naive script timestamps are interpreted using `--local-timezone`, currently `Asia/Yekaterinburg`, then converted to Moscow and UTC.

## dim_query

Normalized query dimension.

Fields:

- `query`: raw query.
- `norm_query`: lowercase cleaned query.
- `query_cluster`: rule-based cluster.
- `intent`: `size`, `material`, `room`, or `general`.
- `has_size`: whether a size pattern was found.
- `width_from_query`, `height_from_query`: parsed dimensions from patterns like `300х250`, `300*250`, `300x250`.
- `material_token`: first detected material token.
- `room_token`: first detected room token.
- `commercial_score`: rule-based commercial strength score from 0 to 1.

The first version is rule-based on purpose. It is transparent and easy to improve once we inspect model errors.

## silver_serp_products

Cleaned SERP table. Grain:

```text
snapshot_ts + query + dest + nm_id
```

This is intentionally cleaner than raw `snapshot_ts + query + dest + page + global_position + nm_id`, because duplicate appearances of the same product are collapsed into one row.

Fields include:

- `best_position`: best observed position in the snapshot.
- `organic_position`: best non-ad position.
- `ad_position`: best ad position.
- `was_advert`: product appeared as ad in this snapshot.
- `was_organic`: product appeared organically in this snapshot.
- `price_snapshot_min`, `price_snapshot_avg`, `price_snapshot_max`: price range inside the snapshot.
- `price_daily_min`, `price_daily_avg`, `price_daily_max`: same-day aggregates by `wb_date + query + dest + nm_id`.
- `total_quantity_max`: max observed quantity signal.
- `delivery_time1_min`, `delivery_time2_min`: fastest observed delivery signals.
- `snapshot_quality`: `ok` or `degraded`, based on collection errors in the Bronze run.
- `avg_queries_per_day`, `query_frequency_period_grain`, `query_trend`, `query_seasonality`: demand context joined by normalized query.

Rows without `nm_id` are dropped.

## Silver Day Tables

- `silver_ad_nm_day.csv`: grain `nm_id + wb_date`; normalized official search report metrics plus Advert API fullstats by SKU/day.
- `silver_ad_query_day.csv`: grain `query + wb_date` or `nm_id + query + wb_date`; official query/search-text metrics plus Advert API normquery stats.
- `silver_promo_sku_day.csv`: grain `nm_id + wb_date`; official promotion calendar nomenclatures, public promo signals, plus manual promo actions.
- `silver_price_sku_day.csv`: grain `nm_id + wb_date`; public SERP/card price aggregates plus official Discounts and Prices API snapshots when available.
- `silver_region_sales_day.csv`: grain `nm_id + wb_date + regionName + oblastOkrugName + countryName + cityName`; official order/sales counts by region plus region-sale report aggregates. Region-sale rows keep `report_date_from` and `report_date_to` because the WB method can return a multi-day period aggregate.

## silver_sku_attributes

Normalized card/product attributes from `seo_cards`, `seo_options`, `card_products`, and cleaned SERP.

Feature groups:

- Size: `width`, `height`, `is_set`.
- Material: `material_tokens`.
- Color: `color_tokens`.
- Fastening: `fastening_tokens`.
- Room relevance: `room_tokens`.
- Content: `photo_count`, `description_len`, `options_count`, `characteristics_filled_score`.
- SEO: `title_has_size`, `title_has_material`, `keyword_coverage_score`.
- Social proof: `review_rating`, `feedbacks`.
- Logistics: `total_quantity`, `stock_qty_sum`, `delivery_time1`, `delivery_time2`, `best_serp_position`, `advert_seen`.

## silver_friend_sales_asof

As-of join table for real friend sales.

For every row from `statistics.sales`, the builder:

1. Normalizes sale timestamp to UTC and Moscow time.
2. Joins identity fields from `dim_sku_identity` by `nm_id`.
3. Looks for the latest `silver_serp_products` snapshot for the same `nm_id` where:

```text
serp_snapshot_ts <= sale_ts
```

4. If several rows exist in the latest snapshot, it chooses the row with the best `best_position`.

Fields:

- sale identity: `saleID`, `srid`, `sale_ts_utc`, `sale_ts_msk`, `wb_date`, `nm_id`, `imt_id`, `chrt_id`.
- seller identity: `friend_sku`, `friend_barcode`, `brand`, `subject_id`.
- sale values: `totalPrice`, `finishedPrice`, `priceWithDisc`, `forPay`, `regionName`, `warehouseName`.
- as-of SERP values: `asof_snapshot_ts_msk`, `asof_query`, `asof_dest`, `asof_best_position`, `asof_organic_position`, `asof_ad_position`, `asof_price_min`, `asof_total_quantity`.
- `asof_match_found`: 1 if a non-leaking historical snapshot exists.

## silver_friend_orders_asof

As-of join table for real friend orders.

Grain:

```text
order_id / srid + nm_id + order_ts
```

For every row from `statistics.orders`, the builder:

1. Normalizes order timestamp as WB/Moscow time.
2. Joins identity fields from `dim_sku_identity` by `nm_id`.
3. Looks for the latest `silver_serp_products` snapshot for the same `nm_id` where:

```text
serp_snapshot_ts <= order_ts
```

4. If several rows exist in the latest snapshot, it chooses the row with the best `best_position`.

Fields:

- order identity: `srid`, `gNumber`, `order_ts_utc`, `order_ts_msk`, `wb_date`, `nm_id`, `imt_id`, `chrt_id`.
- seller identity: `friend_sku`, `friend_barcode`, `brand`, `subject_id`.
- order values: `is_cancel`, `totalPrice`, `discountPercent`, `finishedPrice`, `priceWithDisc`, `regionName`, `oblastOkrugName`, `warehouseName`.
- as-of position features: `asof_snapshot_ts_msk`, `asof_query`, `asof_dest`, `asof_dest_label`, `asof_best_position`, `asof_organic_position`, `asof_ad_position`, `asof_snapshot_quality`.
- as-of SERP stock/price features: `asof_price_min`, `asof_total_quantity`.
- as-of card stock/price features: `asof_card_snapshot_ts_msk`, `asof_card_price_rub`, `asof_card_discount_percent`, `asof_card_total_quantity`, `asof_card_stock_qty_sum`, `asof_card_time2`, `asof_card_wh`.
- `asof_match_found`: 1 if a non-leaking historical SERP snapshot exists.
- `asof_card_match_found`: 1 if a non-leaking historical card snapshot exists.

This differs from `silver_friend_sales_asof`: orders are preliminary operational demand, while sales are confirmed sale/return events.

Current `asof_match_found` count is low because the public SERP/card snapshots started after most historical friend sales. This is expected and correct: the table refuses to attach future public data to past sales.
