# Gold Layer

Gold layer is the analytical mart layer built from Silver and Bronze CSV files. It is designed for business analysis and model training.

Full field-level documentation:

- `GOLD_FILES_DATA_DICTIONARY.md`: file grain, field descriptions, full lineage, and formulas for calculated metrics.

SERP first-page metrics use WB positions `1..100`. New outputs include `top100_*` aliases; older `top20_*` columns are kept only for backward compatibility.

Builder:

```powershell
python scripts\wb_competitor_intel\build_gold_layer.py `
  --silver-dir output\silver_full_20260602 `
  --bronze-dir output\bronze_full_20260602 `
  --input-dir scripts\wb_competitor_intel\input `
  --output-dir output\gold_full_20260602
```

Gold build treats `scripts/wb_competitor_intel/input` as a mandatory business input layer.

Required input files:

- `input/search_queries/*.xlsx` or `input/*.xlsx`: WB query frequency workbooks.
- `input/sebestoimost.xlsx`: cost assumption workbook.
- `input/unit_costs_manual.csv`: normalized SKU-group COGS.
- `input/sku_map.csv`: nm_id to business SKU group mapping.
- `input/manual_actions.csv`: price, ad, promo, stock, SEO, photo, description and launch action log.

Current output:

```text
output/gold_full_20260602/
  input/
    query_frequency.csv
    unit_cost_assumptions.csv
    unit_costs_manual.csv
    sku_map.csv
    manual_actions.csv
  fact_manual_actions.csv
  fact_query_day.csv
  fact_sku_query_dest_day.csv
  mart_intraday_serp_change.csv
  fact_sku_day.csv
  fact_friend_sales_day.csv
  fact_sku_economics_day.csv
  features_sku_day.csv
  mart_niche_query_score.csv
  mart_query_recommendations.csv
  mart_query_variant_recommendations.csv
  mart_query_coverage.csv
  mart_matrix_candidates.csv
  mart_sku_opportunity_score.csv
  mart_warehouse_score.csv
  mart_profit_score.csv
  mart_query_sku_visibility.csv
  mart_query_opportunity.csv
  mart_daily_sku_control.csv
  mart_ad_profitability.csv
  mart_promo_margin_guard.csv
  mart_action_impact.csv
  data_quality_report.csv
  mart_review_proxy_calibration.csv
  fact_review_sales_proxy_day.csv
  run_manifest.json
```

Current row counts:

- `fact_query_day.csv`: 31,526
- `fact_sku_query_dest_day.csv`: 39,815
- `fact_sku_day.csv`: 75,127
- `fact_friend_sales_day.csv`: 53,882
- `fact_sku_economics_day.csv`: 53,381
- `features_sku_day.csv`: 75,127
- `mart_niche_query_score.csv`: 31,526
- `mart_query_recommendations.csv`: 11,757
- `mart_query_variant_recommendations.csv`: 31,831
- `mart_review_proxy_calibration.csv`: 1
- `fact_review_sales_proxy_day.csv`: 0
- `mart_matrix_candidates.csv`: 196
- `mart_sku_opportunity_score.csv`: 75,127
- `mart_warehouse_score.csv`: 24
- `mart_profit_score.csv`: 75,127

## Public Niche vs Friend Labels

Gold has two different jobs, and they must not be mixed:

- Public niche analytics uses public SERP/card/query data across the whole niche and competitors.
- Friend seller analytics is a gold-label layer for real orders, sales, payout, and economics.

Friend-specific files:

- `fact_friend_sales_day.csv`
- `fact_sku_economics_day.csv`

Whole-niche/public files:

- `fact_query_day.csv`
- `fact_sku_query_dest_day.csv`
- `fact_sku_day.csv`
- `mart_niche_query_score.csv`
- `features_sku_day.csv` where public features are available

The current public SERP parse was run for top 30 quarterly queries. Therefore `mart_niche_query_score.csv` contains all demand queries from Excel, but only those top 30 parsed queries have full top-20 competition, price, ad, stock, and margin evidence. The rest are demand-only rows until we parse their SERPs.

## fact_query_day

Purpose: niche and assortment/matrix analysis.

Grain:

```text
query + wb_date
```

Fields:

- `query_frequency_day`: daily demand from WB query analytics.
- `query_frequency_week`: weekly demand.
- `query_frequency_month`: monthly demand.
- `query_frequency_quarter`: quarterly demand.
- `query_trend_7d`: latest 7-day trend signal, based on WB delta percent where available.
- `query_seasonality_index`: current daily demand divided by quarterly daily average.
- `query_cluster`: rule-based query cluster from `dim_query`.
- `intent`: `size`, `material`, `room`, or `general`.
- `avg_price_top20`: average price among top 20 SERP products.
- `median_feedbacks_top20`: median feedback count among top 20, competition strength proxy.
- `weak_top20_count`: weak cards among top 20.
- `ad_share_top20`: ad share among top 20.
- `top_suppliers_concentration`: share of the largest supplier among top 20.

Use cases:

- find hot queries;
- find weak competition;
- find size/material/room segments to cover;
- estimate how ad-heavy a niche is.

## fact_sku_query_dest_day

Purpose: SERP exposure and query-level SKU performance.

Grain:

```text
nm_id + query + dest + wb_date
```

Fields:

- `best_position`
- `organic_position`
- `ad_position`
- `is_advert`
- `price_rub`
- `discount_percent`
- `feedbacks`
- `review_rating`
- `total_quantity`
- `time2`
- `query_frequency`
- `position_weight`
- `region_coefficient`
- `exposure_score`

Exposure formula:

```text
exposure_score = query_frequency * position_weight * region_coefficient
```

Initial position weights are rule-based:

- position 1: about `1.0`
- position 5: about `0.45`
- position 10: about `0.2`
- position 30: about `0.03`
- after top 30: low residual visibility

These weights must be calibrated later on friend sales.

Demand join uses exact `query + date` when available. If SERP is newer than the latest query-frequency file, the builder uses the latest positive demand for that query, so exposure does not collapse to zero only because the demand file is one day behind.

## fact_sku_day

Purpose: main SKU daily mart for sales modeling and profit analysis.

Grain:

```text
nm_id + wb_date
```

Fields:

- Exposure and SERP: `exposure_proxy`, `best_position`, `ad_share`, `ad_flag`.
- Public price: `avg_price`, `min_price`, `price_change_flag`.
- Public stock/logistics: `stock_qty`, `stockout_flag`, `days_of_stock`, `avg_delivery_time`, `delivery_time2`.
- Public social proof: `feedbacks`, `new_feedbacks`, `rating`, `rating_delta`.
- Content quality: `photo_count`, `description_len`, `seo_score`.
- Exact friend labels, when available: `orders_qty`, `sales_qty`, `returns_qty`, `buyout_rate`, `revenue`, `wb_payout`.
- As-of operational demand labels: `orders_asof_matched_qty`, `orders_asof_unmatched_qty`.
- Proxies: `review_sales_proxy`, `new_reviews_lagged`, `stock_depletion_proxy`.

ML contract:

- Use this table as the daily SKU-level supervised-learning base.
- Friend labels are exact where official API data exists.
- Public competitor rows can contain exposure, price, content, stock, review, and logistics features without exact sales labels.
- `orders_asof_matched_qty` means the order happened after a public snapshot and can be safely joined without future leakage.
- `orders_asof_unmatched_qty` is still a real order count, but public position/card features were not available before that order timestamp.

`nm_id=0` finance rows are excluded from SKU marts because they are account-level operations, not products.

## fact_friend_sales_day

Purpose: gold-label real seller sales layer.

Grain:

```text
friend_sku + nm_id + wb_date
```

Fields:

- Order labels from `statistics.orders`:
  - `orders_qty`
  - `cancel_qty`
  - `orders_asof_matched_qty`
  - `orders_asof_unmatched_qty`
- Sale labels from `statistics.sales`:
  - `sales_qty`
  - `return_qty`
  - `revenue`
  - `wb_payout`
  - `buyout_rate`
- Finance components from detailed realization report:
  - `wb_commission`
  - `wb_logistics`
  - `wb_returns`
  - `storage`
  - `paid_acceptance`
  - `penalties`
  - `deductions`
  - `acquiring_fee`

This is the most valuable label layer. It should be used to calibrate exposure weights, buyout, revenue, and margin.

Important distinction:

- `orders_qty` is operational demand and updates faster.
- `sales_qty` is closer to confirmed sale behavior.
- `finance_*` fields are the strongest source for realized economics, but they arrive with reporting lag.
- As-of fields protect the model from leakage: public SERP/card evidence is attached only if it existed before the order or sale event.

## fact_sku_economics_day

Purpose: profit and unit economics.

Grain:

```text
nm_id + wb_date
```

Fields:

- Price/sales: `revenue`, `wb_payout`, `sales_qty`, `return_qty`.
- WB costs: `wb_commission`, `wb_logistics`, `storage`, `paid_acceptance`, `penalties`, `deductions`, `acquiring_fee`.
- Production costs:
  - `fabric_cost`
  - `sewing_cost`
  - `packaging_cost`
  - `fittings_cost`
  - `cogs`
  - `cogs_total`
- Returns: `return_losses`.
- Tax: `tax`.
- Ads: `ad_spend`, currently `0` until ad cabinet data is connected.
- Output:
  - `gross_profit`
  - `contribution_margin`
  - `net_profit`
- Quality flags:
  - `cost_data_quality`
  - `profit_basis`

Formula:

```text
net_profit = revenue
  - WB_commission
  - WB_logistics
  - storage
  - paid_acceptance
  - COGS
  - ad_spend
  - return_losses
  - tax
  - penalties
  - deductions
  - acquiring_fee
```

COGS is currently estimated from `unit_cost_assumptions.csv` and parsed SKU width.

Current `sebestoimost.xlsx` structure:

- `Статья`
- `₽ / шт`
- `% от цены`
- `Когда возникает`
- `Комментарий`

Current width-based COGS buckets:

- `Себестоимость 1,5 м`: 250
- `Себестоимость 2 м`: 300
- `Себестоимость 3 м`: 350
- `Себестоимость 4 м`: 500
- `Себестоимость 5 м`: 600
- `Себестоимость 6 м`: 700

The Gold builder maps parsed SKU width to the nearest bucket greater than or equal to the SKU width. For example, width `150` cm maps to `1,5 м`, width `300` cm maps to `3 м`, and width `500` cm maps to `5 м`.

The updated economics also uses post-sale assumptions from the same file:

- commission / WB withholding;
- WB logistics;
- reverse logistics / returns;
- WB ads;
- storage;
- acceptance;
- tax.

Where finance report facts exist, they remain the primary source for actual WB costs. Assumptions are used for estimated layers and as fallback/normalization inputs.

Current status:

- Profit scoring is ready for ranking and prioritization.
- Exact realized profit is not fully finished for every row.
- For friend or self SKU with finance detailed data, the result is closer to factual realized economics.
- For public competitor SKU, this is profit potential, not real competitor profit.
- Post-sale costs that are not present in finance detailed remain assumptions: commission, logistics, buyout/return loss, tax, ads, storage, acceptance, penalties.

## features_sku_day

Purpose: first feature store table for model training.

Grain:

```text
nm_id + wb_date
```

Feature examples:

- Position: `best_position_1d`, `avg_position_7d`, `position_delta_3d`.
- Exact demand labels: `orders_asof_matched_qty`, `orders_asof_unmatched_qty`.
- Query demand: `query_demand_1d`, `query_demand_7d`.
- Price: `price_delta_7d`.
- Reviews and review proxy: `feedbacks`, `new_reviews_lagged`, `review_sales_proxy`, `feedback_velocity_7d`, `rating_delta`.
- Stock: `stock_qty`, `stockout_flag`, `stock_days_left`.
- Logistics: `avg_delivery_time`.
- Content: `photo_count`, `seo_score`, `description_len`.
- Competition/ads: `weak_top20_count`, `ad_share`, `ad_share_7d`.
- Economics: `margin_per_unit`, `profit_per_order`, `net_profit`, `contribution_margin`.

Current limitations:

- ad spend is currently estimated from `sebestoimost.xlsx`; real ad cabinet spend is not connected yet;
- CPC, CPM, DRR, and break-even CPC are placeholders for the future ad layer;
- rolling 7-day features will become more meaningful after several days of public SERP snapshots.
- review proxy features require at least two public review snapshots per `nm_id`.

## mart_niche_query_score

Purpose: first scoring model for choosing niches, sizes, and launch matrix. This is not ML yet; it is transparent rule-based scoring.

Grain:

```text
query + wb_date
```

Fields:

- Demand:
  - `query_frequency_effective`
  - `query_frequency_day`
  - `query_frequency_week`
  - `query_frequency_month`
  - `query_frequency_quarter`
- Growth:
  - `query_trend_7d`
  - `query_seasonality_index`
- Competition:
  - `median_feedbacks_top20_public`
  - `avg_rating_top20`
  - `weak_top20_count_public`
  - `top_suppliers_concentration_public`
- Price and margin:
  - `median_price_top20`
  - `median_estimated_margin`
  - `median_estimated_margin_rate`
- Ads:
  - `ad_share_top20_public`
- Warehouse/fulfillment:
  - `avg_delivery_time_top20`
  - `stock_available_top20`
- Matrix:
  - `top_sizes`
  - `top_materials`
  - `top_colors`
- Score components:
  - `demand_score`
  - `trend_score`
  - `margin_score`
  - `competition_weakness_score`
  - `entry_accessibility_score`
  - `warehouse_feasibility_score`
  - `niche_score`
- Explanation:
  - `niche_summary`

Scoring formula:

```text
niche_score =
    demand_score
  * trend_score
  * margin_score
  * competition_weakness_score
  * entry_accessibility_score
  * warehouse_feasibility_score
  * 100
```

Top-20 logic:

- The builder first collapses repeated `nm_id` appearances across regions and pages.
- Then it keeps the best 20 products per `query + wb_date`.
- This avoids counting the same top product many times because it appeared in several `dest` regions.

Demand logic:

- If exact demand exists for `query + wb_date`, it is used.
- If SERP date is newer than the latest query-frequency file, the builder uses the latest positive demand for that query.
- This prevents public SERP rows from getting zero exposure or zero niche score only because the query-frequency Excel is one day behind.

Current example top segments from the first run include:

- `тюль на люверсах`
- `тюль на кухню арка`
- `тюль сетка`
- `тюль в гостиную 400х250`
- `тюль в гостиную 500х240 готовая на ленте`
- `тюль под лен`

## mart_query_recommendations

Grain:

```text
preset_group_key
```

This mart joins query preset discovery with parsed niche metrics. It is the main file for deciding which search directions to index, promote, or use for matrix planning.

Key fields:

- `preset_id`: numeric WB preset when available.
- `normquery_main`: canonical query used for heavy public parsing.
- `query_variants_count`: how many raw WB query variants were grouped into this preset.
- `query_count_sum`: summed demand from the quarter query-frequency Excel.
- `avg_queries_per_day_sum`: summed daily average demand across variants.
- `intent_type`: `general`, `material`, `size`, `room`, `material_size`, `room_size`, `material_room_size`, etc.
- `width_from_query`, `height_from_query`: parsed size when the query is dimensional.
- `material_token`, `room_token`, `mount_token`: parsed business tokens.
- `parsed_serp_evidence`: `1` if this preset/query already has SERP-derived competition metrics.
- `query_opportunity_score`: combined score from preset demand, intent specificity, and parsed niche score.
- `recommended_action`: concrete recommendation.
- `recommendation_reason`: short explanation.

Possible `recommended_action` values:

- `matrix_and_seo_priority`: dimensional query with enough evidence; use for assortment/size matrix and exact card SEO.
- `core_indexing_priority`: material query close to the product; strengthen title, attributes, description, and content.
- `promotion_candidate`: metrics and estimated margin allow promotion testing.
- `broad_growth_test`: broad high-frequency query where growth may be possible but should be tested carefully.
- `seo_background`: broad/heavy query; keep SEO coverage, but do not make it the main ad entry.
- `matrix_watch`: dimensional demand is useful for matrix planning even if competition is heavy.
- `parse_next`: high-demand preset without SERP metrics; add to the next heavy parse.
- `backlog`: keep as reserve.
- `monitor`: watch, but lower priority than other presets.

## mart_query_variant_recommendations

Grain:

```text
raw query from WB Excel
```

This file explains which raw query variants belong to each preset recommendation. Use it when you need to see that `тюль под лен`, `тюль под лён`, `под лен тюль`, and typo variants are one business group but still contribute separate demand.
## mart_matrix_candidates

Purpose: convert query and SERP intelligence into concrete assortment candidates.

Grain:

```text
category + query_cluster + width + height + color + komplektnost
```

Key fields:

- `category`: currently WB `subject_id` from parsed cards.
- `query_cluster`: normalized demand cluster such as general, room, size, or material segment.
- `width`, `height`: parsed SKU size, with query-size fallback when card size is unavailable.
- `color`: first parsed color token from card attributes.
- `komplektnost`: `set` or `single`.
- `demand_score`: whether there is enough demand in the query cluster.
- `competition_score`: entry difficulty; higher means harder competition.
- `margin_score`: estimated margin attractiveness from niche scoring.
- `stock_complexity`: how hard the candidate looks from stock, delivery, and size complexity.
- `matrix_score`: combined score used for launch priority.
- `launch_priority`: `A`, `B`, or `C`.

Priority logic:

- `A`: sew first. Demand and margin are strong enough, entry looks feasible, and size is known.
- `B`: test with a small batch.
- `C`: do not launch yet, or enrich data first.

Rows with unknown `width` or `height` are kept for demand exploration, but their `launch_priority` is forced to `C` because they are not production-ready matrix candidates.

## mart_sku_opportunity_score

Purpose: rank SKU-level opportunities for launch, scaling, or card improvement.

Grain:

```text
nm_id + wb_date
```

Main fields:

- `sku_opportunity_score`: normalized 0..1 SKU opportunity score.
- `sku_priority`: `A`, `B`, or `C`.
- `sku_recommendation`: `launch_or_scale`, `test_or_improve`, `improve_card_or_clone_weak_winner`, `parse_card_before_decision`, `add_cost_before_decision`, or `avoid_or_wait`.
- `demand_score`: demand/exposure signal.
- `profit_score`: joined score from `mart_profit_score`.
- `content_gap_score`: how much content can be improved.
- `card_data_quality_score`: whether deep-card fields are sufficient.
- `feedback_entry_score`: lower feedback barrier means easier entry.
- `availability_score`: stock and delivery signal.
- `position_score`: better SERP position means stronger observed SKU signal.

Rows with weak card data are capped and routed to `parse_card_before_decision`, so unknown cards do not become false A-priority candidates.

## mart_warehouse_score

Purpose: decide which destination/query-cluster combinations should be covered with stock first.

Grain:

```text
dest + dest_label + wb_date + query_cluster
```

Main fields:

- `warehouse_score`: normalized destination priority.
- `warehouse_priority`: `A`, `B`, or `C`.
- `warehouse_recommendation`: `ship_priority`, `test_stock`, or `low_priority`.
- `demand_score`: demand in the destination/query cluster.
- `delivery_gap_score`: opportunity from slow competitor delivery.
- `stock_gap_score`: opportunity from weak competitor stock availability.
- `ad_access_score`: inverse ad pressure.
- `demand_daily_est`, `avg_delivery_time`, `stock_available_share`, `ad_share`.

In a Moscow-only run this mart will naturally contain only Moscow destination rows. It becomes more useful when `regions_core` or several `--dest` values are parsed.

## mart_profit_score

Purpose: normalize SKU profitability into a comparable score.

Grain:

```text
nm_id + wb_date
```

Main fields:

- `profit_score`: normalized 0..1 profit attractiveness score.
- `profit_priority`: `A`, `B`, or `C`.
- `profit_basis`: `actual_friend_sales` or `estimated_public`.
- `cost_data_quality`: `actual_with_cogs`, `actual_without_cogs`, `estimated_with_cogs`, or `insufficient_cost_data`.
- `unit_price`, `unit_cogs`, `estimated_variable_cost_per_unit`.
- `contribution_margin_per_unit`, `net_profit_per_unit`, `margin_rate`.

Rows without production cost data are capped, so missing COGS cannot create false high-profit candidates.

Interpretation:

- This mart is a profit scoring layer.
- It is not a universal exact realized-profit model yet.
- `profit_basis=actual_friend_sales` plus finance detailed data is the closest-to-fact case.
- `profit_basis=estimated_public` should be read as public profit potential, because competitor COGS, ad spend, taxes, and operational losses are not known.
- `cost_data_quality` should be used as a filter before making production or launch decisions from the score.

## mart_review_proxy_calibration

Purpose: replace the fixed `1 review = 6 sales` assumption with calibrated review-to-sales ratios.

Grain:

```text
segment_type + segment_value + lag_days
```

Segments:

- `overall`: all observed SKUs.
- `sku`: individual `nm_id`.
- `price_bucket`: price bands.
- `rating_bucket`: rating bands.
- `period_month`: review snapshot month.
- `friend_brand=Comfort Base`: friend store validation segment when exact friend sales overlap with review snapshots.

Lag logic:

```text
sales_proxy = new_reviews_lagged * recommended_review_ratio
```

For each positive review delta, the builder checks exact friend sales in shifted windows for lag values `0, 3, 7, 14, 21, 30` days. This lets us test whether reviews appear several days after sales instead of assuming same-day causality.

Key fields:

- `new_reviews`: observed review growth between two public card snapshots.
- `sales_qty_lagged`: exact sales in the shifted lag window.
- `orders_qty_lagged`: exact orders in the shifted lag window.
- `calibrated_review_ratio`: exact sales divided by new reviews.
- `recommended_review_ratio`: calibrated ratio when enough evidence exists, otherwise fallback `6.0`.
- `validation_mae`: event-level absolute error under the recommended ratio.
- `calibration_status`: `ok`, `low_review_delta`, `insufficient_review_delta`, or `insufficient_review_snapshots`.

Current limitation: with only one public review snapshot per `nm_id`, there is no review delta yet. The mart will show `insufficient_review_snapshots` until the same SKUs are parsed again on a later day.

## fact_review_sales_proxy_day

Purpose: daily SKU-level proxy sales generated from calibrated review deltas.

Grain:

```text
nm_id + proxy_wb_date
```

Fields:

- `review_snapshot_date`: date where review growth was observed.
- `lag_days`: lag chosen from calibration.
- `new_reviews_lagged`: review delta.
- `calibrated_review_ratio`: ratio used for this SKU/date.
- `review_ratio_source`: which segment supplied the ratio.
- `review_sales_proxy`: final proxy sales estimate.

`fact_sku_day.csv` and `features_sku_day.csv` include `new_reviews_lagged` and `review_sales_proxy` so model training can use the calibrated proxy directly.

## Operational Decision Marts

These are business-facing control marts built from Gold facts plus official Ads, Promo and Price signals:

- `mart_query_sku_visibility.csv`: grain `wb_date + query + dest_label + nm_id`; main visibility view for own SKUs, competitors, paid top positions, organic entry points, weak SERP and price corridors.
- `mart_query_opportunity.csv`: grain `wb_date + query + dest`; ranks queries with `opportunity_score` and `recommended_action`: `seo_priority`, `ad_test`, `matrix_candidate`, `monitor`, `avoid`, `parse_deeper`.
- `mart_daily_sku_control.csv`: grain `wb_date + nm_id`; daily SKU control card with sales, profit, exposure, price, stock, ads, promo and latest manual action context.
- `mart_intraday_serp_change.csv`: grain `wb_date + query + dest + nm_id`; first/latest/best/worst/average position, price deltas, ad sightings and snapshot count inside the day.
- `mart_query_coverage.csv`: raw Excel query demand coverage by selected query preset; shows covered and lost demand before SERP parsing.
- `mart_ad_profitability.csv`: grain `wb_date + advert_id + nm_id`; ad spend, clicks, orders, DRR, estimated ad profit and action recommendation: `scale`, `keep`, `reduce_bid`, `pause`, `need_minus_phrases`.
- `mart_promo_margin_guard.csv`: grain `wb_date + nm_id + promotion_id`; compares current and promo profit to prevent unprofitable WB promo participation.
- `mart_action_impact.csv`: grain `action_id + nm_id`; MVP observational window comparison around manual actions: before 7d vs after 3/7/14d, labeled `positive`, `negative`, `neutral`, or `unclear`.
- `data_quality_report.csv`: source/file health report with row counts, last fetch time, freshness in hours, errors and status.

Decision marts expose confidence flags where relevant:

- `data_confidence`: whether the mart row has enough source evidence for operational use.
- `profit_confidence`: whether profit and margin fields have enough cost/revenue support.
- `ad_confidence`: whether ad metrics are backed by campaign statistics.
- `impact_confidence`: whether action-impact windows have enough observations and few obvious confounders.

`mart_action_impact.csv` is not causal inference. It is an MVP monitoring layer for seeing what changed after price, ad, promo, stock, SEO, photo or launch actions.
