CREATE SCHEMA IF NOT EXISTS stg;
CREATE SCHEMA IF NOT EXISTS fct;

CREATE TABLE IF NOT EXISTS stg.decision_board
    (LIKE raw.decision_board INCLUDING DEFAULTS);
CREATE TABLE IF NOT EXISTS fct.decision_board
    (LIKE raw.decision_board INCLUDING DEFAULTS);
CREATE UNIQUE INDEX IF NOT EXISTS ux_fct_decision_board
    ON fct.decision_board(nm_id);

CREATE TABLE IF NOT EXISTS stg.sku_daily_long
    (LIKE raw.sku_daily_long INCLUDING DEFAULTS);
CREATE TABLE IF NOT EXISTS fct.sku_daily_long
    (LIKE raw.sku_daily_long INCLUDING DEFAULTS);
CREATE UNIQUE INDEX IF NOT EXISTS ux_fct_sku_daily_long
    ON fct.sku_daily_long(date, nm_id, metric);

CREATE TABLE IF NOT EXISTS stg.segment_daily_long
    (LIKE raw.segment_daily_long INCLUDING DEFAULTS);
CREATE TABLE IF NOT EXISTS fct.segment_daily_long
    (LIKE raw.segment_daily_long INCLUDING DEFAULTS);
CREATE UNIQUE INDEX IF NOT EXISTS ux_fct_segment_daily_long
    ON fct.segment_daily_long(date, material, complect, size, metric);

CREATE OR REPLACE VIEW analytics.decision_board AS
SELECT
    d.*,
    CASE
        WHEN stock <= 0 THEN 0
        WHEN signal = 'Нет видимости SERP' THEN 1
        WHEN signal = 'Цена выше рынка' THEN 2
        WHEN signal LIKE 'Слабый open%' THEN 3
        WHEN signal LIKE 'Слабый cart%' THEN 4
        WHEN signal = 'Ручная проверка' THEN 8
        ELSE 9
    END AS signal_priority,
    CASE
        WHEN stock <= 0 THEN 'P0'
        WHEN signal IN ('Нет видимости SERP', 'Цена выше рынка') THEN 'P1'
        WHEN signal LIKE 'Слабый%' THEN 'P2'
        ELSE 'P3'
    END AS priority,
    CASE
        WHEN market_median_price > 0
        THEN 1 + price_gap_to_market
    END AS price_index
FROM fct.decision_board d;

CREATE TABLE IF NOT EXISTS raw.all_cabinet_sku_daily (
    cabinet text NOT NULL,
    date date NOT NULL,
    nm_id text NOT NULL,
    vendor_code text,
    title text,
    brand text,
    product_rating double precision,
    feedback_rating double precision,
    material text,
    complect text,
    size text,
    width_cm double precision,
    height_cm double precision,
    opens double precision,
    carts double precision,
    orders double precision,
    order_sum double precision,
    buyouts double precision,
    buyout_sum double precision,
    cancels double precision,
    cancel_sum double precision,
    wishlist double precision,
    stock double precision,
    avg_price double precision,
    ad_views double precision,
    ad_clicks double precision,
    ad_spend double precision,
    ad_orders double precision,
    ad_revenue double precision,
    orders_qty double precision,
    sales_qty double precision,
    PRIMARY KEY (cabinet, date, nm_id)
);

CREATE TABLE IF NOT EXISTS raw.all_cabinet_sku_market (
    cabinet text NOT NULL,
    nm_id text NOT NULL,
    official_price double precision,
    official_discount_percent double precision,
    official_discounted_price double precision,
    club_discounted_price double precision,
    public_price double precision,
    public_basic_price double precision,
    spp_percent double precision,
    effective_public_price double precision,
    price_source text,
    market_avg_price double precision,
    market_median_price double precision,
    market_products_count double precision,
    market_sellers_count double precision,
    market_brands_count double precision,
    market_promoted_share double precision,
    price_confidence text,
    serp_query_count double precision,
    serp_visible_query_count double precision,
    avg_serp_position double precision,
    best_serp_position double precision,
    top10_query_count double precision,
    top50_query_count double precision,
    top100_query_count double precision,
    official_price_present boolean NOT NULL DEFAULT false,
    market_data_present boolean NOT NULL DEFAULT false,
    serp_source_present boolean NOT NULL DEFAULT false,
    PRIMARY KEY (cabinet, nm_id)
);

ALTER TABLE raw.all_cabinet_sku_market
    ADD COLUMN IF NOT EXISTS effective_public_price double precision;
ALTER TABLE raw.all_cabinet_sku_market
    ADD COLUMN IF NOT EXISTS price_source text;

CREATE TABLE IF NOT EXISTS raw.all_cabinet_spp_daily (
    date date NOT NULL,
    cabinet text NOT NULL,
    nm_id text NOT NULL,
    spp_percent double precision,
    official_discounted_price double precision,
    public_price double precision,
    spp_percent_prev_snapshot double precision,
    spp_delta_prev_snapshot double precision,
    spp_percent_7d_ago double precision,
    spp_delta_7d double precision,
    public_price_prev_snapshot double precision,
    public_price_delta_prev_snapshot double precision,
    source_snapshot_ts timestamp,
    PRIMARY KEY (date, cabinet, nm_id)
);

CREATE TABLE IF NOT EXISTS raw.all_price_daily (
    date date NOT NULL,
    cabinet text NOT NULL,
    nm_id text NOT NULL,
    vendor_code text,
    title text,
    brand text,
    material text,
    complect text,
    size text,
    official_discounted_price double precision,
    public_price double precision,
    effective_public_price double precision,
    spp_percent double precision,
    market_avg_price double precision,
    market_median_price double precision,
    market_products_count double precision,
    market_sellers_count double precision,
    market_brands_count double precision,
    price_gap_to_market double precision,
    price_source text,
    source_snapshot_ts timestamp,
    PRIMARY KEY (date, cabinet, nm_id)
);

CREATE TABLE IF NOT EXISTS raw.all_card_health (
    cabinet text NOT NULL,
    nm_id text NOT NULL,
    content_present boolean NOT NULL DEFAULT false,
    photos_count double precision,
    description_len double precision,
    characteristics_count double precision,
    dimensions_valid boolean,
    review_rating double precision,
    feedbacks double precision,
    content_score double precision,
    content_signal text,
    source_snapshot_ts timestamp,
    PRIMARY KEY (cabinet, nm_id)
);

CREATE TABLE IF NOT EXISTS raw.all_unit_economics (
    cabinet text NOT NULL,
    nm_id text NOT NULL,
    economics_present boolean NOT NULL DEFAULT false,
    cost_quality text NOT NULL,
    cost_price double precision,
    seller_discounted_price double precision,
    drr_assumption double precision,
    buyout_assumption double precision,
    fbs_profit_per_sale double precision,
    fbs_profit_after_buyout double precision,
    fbs_margin double precision,
    fbs_roi_on_cost double precision,
    fbs_break_even_drr double precision,
    fbs_required_discounted_price double precision,
    selected_warehouse text,
    source_fetched_at timestamp,
    PRIMARY KEY (cabinet, nm_id)
);

CREATE TABLE IF NOT EXISTS raw.all_serp_query_daily (
    date date NOT NULL,
    cabinet text NOT NULL,
    nm_id text NOT NULL,
    query text NOT NULL,
    dest_label text NOT NULL,
    avg_position double precision,
    best_position double precision,
    latest_position double precision,
    run_count double precision,
    visible_run_count double precision,
    presence_rate double precision,
    query_frequency double precision,
    PRIMARY KEY (date, cabinet, nm_id, query, dest_label)
);

CREATE TABLE IF NOT EXISTS raw.query_opportunity (
    date date NOT NULL,
    query text NOT NULL,
    dest_label text NOT NULL,
    query_frequency double precision,
    opportunity_score double precision,
    recommended_action text,
    avg_price_top20 double precision,
    median_price_top20 double precision,
    median_feedbacks_top20 double precision,
    ad_share_top20 double precision,
    weak_top20_count double precision,
    avg_delivery_time_top20 double precision,
    data_confidence text,
    PRIMARY KEY (date, query, dest_label)
);

CREATE TABLE IF NOT EXISTS raw.all_cabinet_load_audit (
    load_id bigserial PRIMARY KEY,
    loaded_at timestamptz NOT NULL DEFAULT now(),
    source_file text NOT NULL,
    daily_rows integer NOT NULL,
    sku_rows integer NOT NULL,
    spp_rows integer
);

ALTER TABLE raw.all_cabinet_load_audit
    ADD COLUMN IF NOT EXISTS spp_rows integer;

CREATE TABLE IF NOT EXISTS stg.all_cabinet_sku_daily
    (LIKE raw.all_cabinet_sku_daily INCLUDING DEFAULTS);
CREATE TABLE IF NOT EXISTS fct.all_cabinet_sku_daily
    (LIKE raw.all_cabinet_sku_daily INCLUDING DEFAULTS);
CREATE UNIQUE INDEX IF NOT EXISTS ux_fct_all_cabinet_sku_daily
    ON fct.all_cabinet_sku_daily(cabinet, date, nm_id);

CREATE TABLE IF NOT EXISTS stg.all_cabinet_sku_market
    (LIKE raw.all_cabinet_sku_market INCLUDING DEFAULTS);
CREATE TABLE IF NOT EXISTS fct.all_cabinet_sku_market
    (LIKE raw.all_cabinet_sku_market INCLUDING DEFAULTS);
CREATE UNIQUE INDEX IF NOT EXISTS ux_fct_all_cabinet_sku_market
    ON fct.all_cabinet_sku_market(cabinet, nm_id);

CREATE TABLE IF NOT EXISTS stg.all_cabinet_spp_daily
    (LIKE raw.all_cabinet_spp_daily INCLUDING DEFAULTS);
CREATE TABLE IF NOT EXISTS fct.all_cabinet_spp_daily
    (LIKE raw.all_cabinet_spp_daily INCLUDING DEFAULTS);
CREATE UNIQUE INDEX IF NOT EXISTS ux_fct_all_cabinet_spp_daily
    ON fct.all_cabinet_spp_daily(date, cabinet, nm_id);

CREATE TABLE IF NOT EXISTS stg.all_price_daily
    (LIKE raw.all_price_daily INCLUDING DEFAULTS);
CREATE TABLE IF NOT EXISTS fct.all_price_daily
    (LIKE raw.all_price_daily INCLUDING DEFAULTS);
CREATE UNIQUE INDEX IF NOT EXISTS ux_fct_all_price_daily
    ON fct.all_price_daily(date, cabinet, nm_id);

CREATE TABLE IF NOT EXISTS stg.all_card_health
    (LIKE raw.all_card_health INCLUDING DEFAULTS);
CREATE TABLE IF NOT EXISTS fct.all_card_health
    (LIKE raw.all_card_health INCLUDING DEFAULTS);
CREATE UNIQUE INDEX IF NOT EXISTS ux_fct_all_card_health
    ON fct.all_card_health(cabinet, nm_id);

CREATE TABLE IF NOT EXISTS stg.all_unit_economics
    (LIKE raw.all_unit_economics INCLUDING DEFAULTS);
CREATE TABLE IF NOT EXISTS fct.all_unit_economics
    (LIKE raw.all_unit_economics INCLUDING DEFAULTS);
CREATE UNIQUE INDEX IF NOT EXISTS ux_fct_all_unit_economics
    ON fct.all_unit_economics(cabinet, nm_id);

CREATE TABLE IF NOT EXISTS stg.all_serp_query_daily
    (LIKE raw.all_serp_query_daily INCLUDING DEFAULTS);
CREATE TABLE IF NOT EXISTS fct.all_serp_query_daily
    (LIKE raw.all_serp_query_daily INCLUDING DEFAULTS);
CREATE UNIQUE INDEX IF NOT EXISTS ux_fct_all_serp_query_daily
    ON fct.all_serp_query_daily(date, cabinet, nm_id, query, dest_label);

CREATE TABLE IF NOT EXISTS stg.query_opportunity
    (LIKE raw.query_opportunity INCLUDING DEFAULTS);
CREATE TABLE IF NOT EXISTS fct.query_opportunity
    (LIKE raw.query_opportunity INCLUDING DEFAULTS);
CREATE UNIQUE INDEX IF NOT EXISTS ux_fct_query_opportunity
    ON fct.query_opportunity(date, query, dest_label);

CREATE TABLE IF NOT EXISTS fct.load_audit
    (LIKE raw.load_audit INCLUDING DEFAULTS);
CREATE TABLE IF NOT EXISTS fct.all_cabinet_load_audit
    (LIKE raw.all_cabinet_load_audit INCLUDING DEFAULTS);

CREATE INDEX IF NOT EXISTS ix_all_sku_daily_date
    ON raw.all_cabinet_sku_daily(date);
CREATE INDEX IF NOT EXISTS ix_all_sku_daily_cabinet
    ON raw.all_cabinet_sku_daily(cabinet);
CREATE INDEX IF NOT EXISTS ix_all_sku_daily_segment
    ON raw.all_cabinet_sku_daily(material, complect, size);
CREATE INDEX IF NOT EXISTS ix_all_sku_daily_nm
    ON raw.all_cabinet_sku_daily(nm_id);
CREATE INDEX IF NOT EXISTS ix_all_spp_daily_date
    ON raw.all_cabinet_spp_daily(date);
CREATE INDEX IF NOT EXISTS ix_all_spp_daily_sku
    ON raw.all_cabinet_spp_daily(cabinet, nm_id);
CREATE INDEX IF NOT EXISTS ix_all_price_daily_date
    ON raw.all_price_daily(date);
CREATE INDEX IF NOT EXISTS ix_all_price_daily_sku
    ON raw.all_price_daily(cabinet, nm_id);
CREATE INDEX IF NOT EXISTS ix_all_card_health_signal
    ON raw.all_card_health(content_signal);
CREATE INDEX IF NOT EXISTS ix_all_unit_economics_quality
    ON raw.all_unit_economics(cost_quality);
CREATE INDEX IF NOT EXISTS ix_all_serp_query_daily_date
    ON raw.all_serp_query_daily(date);
CREATE INDEX IF NOT EXISTS ix_all_serp_query_daily_sku
    ON raw.all_serp_query_daily(cabinet, nm_id);
CREATE INDEX IF NOT EXISTS ix_all_serp_query_daily_query
    ON raw.all_serp_query_daily(query, dest_label);
CREATE INDEX IF NOT EXISTS ix_query_opportunity_query
    ON raw.query_opportunity(query, dest_label, date);
CREATE INDEX IF NOT EXISTS ix_fct_sku_daily_date ON fct.sku_daily_long(date);
CREATE INDEX IF NOT EXISTS ix_fct_sku_daily_metric ON fct.sku_daily_long(metric);
CREATE INDEX IF NOT EXISTS ix_fct_sku_daily_segment ON fct.sku_daily_long(material, complect, size);
CREATE INDEX IF NOT EXISTS ix_fct_segment_daily_date ON fct.segment_daily_long(date);
CREATE INDEX IF NOT EXISTS ix_fct_segment_daily_metric ON fct.segment_daily_long(metric);
CREATE INDEX IF NOT EXISTS ix_fct_all_sku_daily_date
    ON fct.all_cabinet_sku_daily(date);
CREATE INDEX IF NOT EXISTS ix_fct_all_sku_daily_cabinet
    ON fct.all_cabinet_sku_daily(cabinet);
CREATE INDEX IF NOT EXISTS ix_fct_all_sku_daily_segment
    ON fct.all_cabinet_sku_daily(material, complect, size);
CREATE INDEX IF NOT EXISTS ix_fct_all_sku_daily_nm
    ON fct.all_cabinet_sku_daily(nm_id);
CREATE INDEX IF NOT EXISTS ix_fct_all_spp_daily_date
    ON fct.all_cabinet_spp_daily(date);
CREATE INDEX IF NOT EXISTS ix_fct_all_spp_daily_sku
    ON fct.all_cabinet_spp_daily(cabinet, nm_id);
CREATE INDEX IF NOT EXISTS ix_fct_all_price_daily_date
    ON fct.all_price_daily(date);
CREATE INDEX IF NOT EXISTS ix_fct_all_price_daily_sku
    ON fct.all_price_daily(cabinet, nm_id);
CREATE INDEX IF NOT EXISTS ix_fct_all_card_health_signal
    ON fct.all_card_health(content_signal);
CREATE INDEX IF NOT EXISTS ix_fct_all_unit_economics_quality
    ON fct.all_unit_economics(cost_quality);
CREATE INDEX IF NOT EXISTS ix_fct_all_serp_query_daily_date
    ON fct.all_serp_query_daily(date);
CREATE INDEX IF NOT EXISTS ix_fct_all_serp_query_daily_sku
    ON fct.all_serp_query_daily(cabinet, nm_id);
CREATE INDEX IF NOT EXISTS ix_fct_all_serp_query_daily_query
    ON fct.all_serp_query_daily(query, dest_label);
CREATE INDEX IF NOT EXISTS ix_fct_query_opportunity_query
    ON fct.query_opportunity(query, dest_label, date);

CREATE OR REPLACE VIEW analytics.all_sku_daily AS
SELECT
    d.*,
    d.carts / nullif(d.opens, 0) AS open_to_cart,
    d.orders / nullif(d.carts, 0) AS cart_to_order,
    d.orders / nullif(d.opens, 0) AS open_to_order,
    d.ad_clicks / nullif(d.ad_views, 0) AS ad_ctr,
    d.ad_spend / nullif(d.ad_revenue, 0) AS drr,
    m.official_price,
    m.official_discount_percent,
    m.official_discounted_price,
    m.club_discounted_price,
    m.public_price,
    m.public_basic_price,
    m.spp_percent,
    m.effective_public_price,
    m.price_source,
    m.market_avg_price,
    m.market_median_price,
    m.market_products_count,
    m.market_sellers_count,
    m.market_brands_count,
    m.market_promoted_share,
    m.price_confidence,
    m.serp_query_count,
    m.serp_visible_query_count,
    m.avg_serp_position,
    m.best_serp_position,
    m.top10_query_count,
    m.top50_query_count,
    m.top100_query_count,
    m.official_price_present,
    m.market_data_present,
    m.serp_source_present
FROM fct.all_cabinet_sku_daily d
LEFT JOIN fct.all_cabinet_sku_market m
    USING (cabinet, nm_id);

CREATE OR REPLACE VIEW analytics.all_cabinet_daily AS
SELECT
    date,
    cabinet,
    count(DISTINCT nm_id) AS active_sku,
    sum(opens) AS opens,
    sum(carts) AS carts,
    sum(orders) AS orders,
    sum(order_sum) AS order_sum,
    sum(buyouts) AS buyouts,
    sum(buyout_sum) AS buyout_sum,
    sum(cancels) AS cancels,
    sum(cancel_sum) AS cancel_sum,
    sum(wishlist) AS wishlist,
    sum(stock) AS stock,
    sum(ad_views) AS ad_views,
    sum(ad_clicks) AS ad_clicks,
    sum(ad_spend) AS ad_spend,
    sum(ad_orders) AS ad_orders,
    sum(ad_revenue) AS ad_revenue,
    sum(orders_qty) AS orders_qty,
    sum(sales_qty) AS sales_qty,
    sum(carts) / nullif(sum(opens), 0) AS open_to_cart,
    sum(orders) / nullif(sum(carts), 0) AS cart_to_order,
    sum(orders) / nullif(sum(opens), 0) AS open_to_order,
    sum(ad_clicks) / nullif(sum(ad_views), 0) AS ad_ctr,
    sum(ad_spend) / nullif(sum(ad_revenue), 0) AS drr,
    sum(order_sum) / nullif(sum(orders), 0) AS avg_order_price
FROM fct.all_cabinet_sku_daily
GROUP BY date, cabinet;

CREATE OR REPLACE VIEW analytics.all_segment_daily AS
SELECT
    d.date,
    d.cabinet,
    coalesce(nullif(d.material, ''), 'unmapped') AS material,
    coalesce(nullif(d.complect, ''), 'unmapped') AS complect,
    coalesce(nullif(d.size, ''), 'unmapped') AS size,
    count(DISTINCT d.nm_id) AS active_sku,
    sum(d.opens) AS opens,
    sum(d.carts) AS carts,
    sum(d.orders) AS orders,
    sum(d.order_sum) AS order_sum,
    sum(d.stock) AS stock,
    sum(d.ad_spend) AS ad_spend,
    sum(d.ad_revenue) AS ad_revenue,
    sum(d.carts) / nullif(sum(d.opens), 0) AS open_to_cart,
    sum(d.orders) / nullif(sum(d.carts), 0) AS cart_to_order,
    sum(d.orders) / nullif(sum(d.opens), 0) AS open_to_order,
    sum(d.ad_spend) / nullif(sum(d.ad_revenue), 0) AS drr,
    sum(d.order_sum) / nullif(sum(d.orders), 0) AS avg_order_price,
    avg(m.official_discounted_price) AS official_discounted_avg,
    percentile_cont(0.5) WITHIN GROUP (
        ORDER BY m.official_discounted_price
    ) AS official_discounted_median,
    avg(m.public_price) AS public_price_avg,
    percentile_cont(0.5) WITHIN GROUP (
        ORDER BY m.public_price
    ) AS public_price_median,
    avg(m.effective_public_price) AS effective_public_price_avg,
    avg(m.market_avg_price) AS market_avg_price,
    avg(m.market_median_price) AS market_median_price,
    avg(m.avg_serp_position) AS avg_serp_position,
    sum(m.top10_query_count) AS top10_query_count,
    sum(m.top50_query_count) AS top50_query_count,
    sum(m.top100_query_count) AS top100_query_count
FROM fct.all_cabinet_sku_daily d
LEFT JOIN fct.all_cabinet_sku_market m
    USING (cabinet, nm_id)
GROUP BY
    d.date,
    d.cabinet,
    coalesce(nullif(d.material, ''), 'unmapped'),
    coalesce(nullif(d.complect, ''), 'unmapped'),
    coalesce(nullif(d.size, ''), 'unmapped');

CREATE OR REPLACE VIEW analytics.all_sku_portfolio AS
WITH aggregate_sku AS (
    SELECT
        cabinet,
        nm_id,
        max(vendor_code) AS vendor_code,
        max(title) AS title,
        max(brand) AS brand,
        max(material) AS material,
        max(complect) AS complect,
        max(size) AS size,
        max(width_cm) AS width_cm,
        max(height_cm) AS height_cm,
        count(DISTINCT date) AS active_days,
        sum(opens) AS opens,
        sum(carts) AS carts,
        sum(orders) AS orders,
        sum(order_sum) AS order_sum,
        sum(buyouts) AS buyouts,
        sum(buyout_sum) AS buyout_sum,
        sum(cancels) AS cancels,
        sum(cancel_sum) AS cancel_sum,
        sum(wishlist) AS wishlist,
        sum(ad_views) AS ad_views,
        sum(ad_clicks) AS ad_clicks,
        sum(ad_spend) AS ad_spend,
        sum(ad_orders) AS ad_orders,
        sum(ad_revenue) AS ad_revenue,
        sum(orders_qty) AS orders_qty,
        sum(sales_qty) AS sales_qty,
        sum(order_sum) / nullif(sum(orders), 0) AS avg_order_price,
        sum(carts) / nullif(sum(opens), 0) AS open_to_cart,
        sum(orders) / nullif(sum(carts), 0) AS cart_to_order,
        sum(orders) / nullif(sum(opens), 0) AS open_to_order,
        sum(ad_clicks) / nullif(sum(ad_views), 0) AS ad_ctr,
        sum(ad_spend) / nullif(sum(ad_revenue), 0) AS drr
    FROM fct.all_cabinet_sku_daily
    GROUP BY cabinet, nm_id
),
latest AS (
    SELECT DISTINCT ON (cabinet, nm_id)
        cabinet,
        nm_id,
        date AS latest_date,
        product_rating,
        feedback_rating,
        stock AS latest_stock,
        avg_price AS latest_avg_price
    FROM fct.all_cabinet_sku_daily
    ORDER BY cabinet, nm_id, date DESC
),
cabinet_benchmark AS (
    SELECT
        cabinet,
        sum(carts) / nullif(sum(opens), 0) AS bench_open_to_cart,
        sum(orders) / nullif(sum(carts), 0) AS bench_cart_to_order,
        sum(orders) / nullif(sum(opens), 0) AS bench_open_to_order
    FROM fct.all_cabinet_sku_daily
    GROUP BY cabinet
),
enriched AS (
    SELECT
        a.*,
        l.latest_date,
        l.product_rating,
        l.feedback_rating,
        l.latest_stock,
        l.latest_avg_price,
        b.bench_open_to_cart,
        b.bench_cart_to_order,
        b.bench_open_to_order,
        m.official_price,
        m.official_discount_percent,
        m.official_discounted_price,
        m.club_discounted_price,
        m.public_price,
        m.public_basic_price,
        m.spp_percent,
        m.effective_public_price,
        m.price_source,
        m.market_avg_price,
        m.market_median_price,
        m.market_products_count,
        m.market_sellers_count,
        m.market_brands_count,
        m.market_promoted_share,
        m.price_confidence,
        m.serp_query_count,
        m.serp_visible_query_count,
        m.avg_serp_position,
        m.best_serp_position,
        m.top10_query_count,
        m.top50_query_count,
        m.top100_query_count,
        m.official_price_present,
        m.market_data_present,
        m.serp_source_present,
        a.opens / nullif(a.active_days, 0) AS opens_day,
        a.orders / nullif(a.active_days, 0) AS orders_day,
        l.latest_stock / nullif(a.orders / nullif(a.active_days, 0), 0)
            AS days_of_stock,
        m.effective_public_price
            / nullif(m.market_median_price, 0) - 1 AS price_gap_to_market
    FROM aggregate_sku a
    JOIN latest l USING (cabinet, nm_id)
    JOIN cabinet_benchmark b USING (cabinet)
    LEFT JOIN fct.all_cabinet_sku_market m USING (cabinet, nm_id)
),
signalled AS (
    SELECT
        e.*,
        CASE
            WHEN latest_stock <= 0 THEN 'Нет остатков'
            WHEN ad_spend >= 100 AND orders = 0 THEN 'Реклама без заказов'
            WHEN ad_spend >= 100 AND drr > 0.20 THEN 'Высокий ДРР'
            WHEN NOT coalesce(serp_source_present, false) THEN 'Нет данных SERP'
            WHEN coalesce(serp_visible_query_count, 0) = 0
                THEN 'Нет видимости SERP'
            WHEN price_gap_to_market > 0.10 THEN 'Цена выше рынка'
            WHEN opens >= 20
                AND open_to_cart < bench_open_to_cart * 0.75
                THEN 'Слабый open->cart'
            WHEN carts >= 5
                AND cart_to_order < bench_cart_to_order * 0.75
                THEN 'Слабый cart->order'
            WHEN orders > 0 AND days_of_stock < 14 THEN 'Риск остатков'
            ELSE 'Нормально / ручная проверка'
        END AS signal
    FROM enriched e
)
SELECT
    s.*,
    CASE signal
        WHEN 'Нет остатков' THEN 0
        WHEN 'Риск остатков' THEN 1
        WHEN 'Реклама без заказов' THEN 2
        WHEN 'Высокий ДРР' THEN 3
        WHEN 'Нет данных SERP' THEN 4
        WHEN 'Нет видимости SERP' THEN 5
        WHEN 'Цена выше рынка' THEN 6
        WHEN 'Слабый open->cart' THEN 7
        WHEN 'Слабый cart->order' THEN 8
        ELSE 9
    END AS signal_priority,
    CASE
        WHEN signal IN ('Нет остатков', 'Риск остатков') THEN 'P0'
        WHEN signal IN (
            'Реклама без заказов',
            'Высокий ДРР',
            'Нет данных SERP',
            'Нет видимости SERP'
        ) THEN 'P1'
        WHEN signal IN (
            'Цена выше рынка',
            'Слабый open->cart',
            'Слабый cart->order'
        ) THEN 'P2'
        ELSE 'P3'
    END AS priority,
    CASE signal
        WHEN 'Нет остатков' THEN 'Пополнить или отключить трафик'
        WHEN 'Риск остатков' THEN 'Проверить поставку и темп продаж'
        WHEN 'Реклама без заказов' THEN 'Проверить кампании, запросы и карточку'
        WHEN 'Высокий ДРР' THEN 'Сократить дорогие кампании, проверить ставки'
        WHEN 'Нет данных SERP' THEN 'Добавить SKU в SERP-мониторинг'
        WHEN 'Нет видимости SERP' THEN 'Усилить индексацию и рекламу по запросам'
        WHEN 'Цена выше рынка' THEN 'Проверить или протестировать публичную цену'
        WHEN 'Слабый open->cart' THEN 'Улучшить первое фото, оффер и контент'
        WHEN 'Слабый cart->order' THEN 'Проверить цену, условия и доверие к карточке'
        ELSE 'Контроль динамики'
    END AS recommended_action
FROM signalled s;

CREATE OR REPLACE VIEW analytics.all_sku_control_daily AS
SELECT
    d.*,
    p.signal,
    p.signal_priority,
    p.priority,
    p.recommended_action
FROM analytics.all_sku_daily d
JOIN analytics.all_sku_portfolio p
    USING (cabinet, nm_id);

CREATE OR REPLACE VIEW analytics.all_spp_daily AS
SELECT
    s.date,
    s.cabinet,
    s.nm_id,
    p.vendor_code,
    p.title,
    p.brand,
    p.material,
    p.complect,
    p.size,
    p.signal,
    s.spp_percent,
    s.official_discounted_price,
    s.public_price,
    s.spp_percent_prev_snapshot,
    s.spp_delta_prev_snapshot,
    s.spp_percent_7d_ago,
    s.spp_delta_7d,
    s.public_price_prev_snapshot,
    s.public_price_delta_prev_snapshot,
    s.source_snapshot_ts,
    lag(s.spp_percent) OVER (
        PARTITION BY s.cabinet, s.nm_id
        ORDER BY s.date
    ) AS spp_percent_prev_day,
    s.spp_percent - lag(s.spp_percent) OVER (
        PARTITION BY s.cabinet, s.nm_id
        ORDER BY s.date
    ) AS spp_delta_prev_day,
    lag(s.public_price) OVER (
        PARTITION BY s.cabinet, s.nm_id
        ORDER BY s.date
    ) AS public_price_prev_day,
    s.public_price - lag(s.public_price) OVER (
        PARTITION BY s.cabinet, s.nm_id
        ORDER BY s.date
    ) AS public_price_delta_prev_day
FROM fct.all_cabinet_spp_daily s
JOIN analytics.all_sku_portfolio p
    USING (cabinet, nm_id);

CREATE OR REPLACE VIEW analytics.all_price_daily AS
SELECT
    pr.date,
    pr.cabinet,
    pr.nm_id,
    coalesce(pr.vendor_code, p.vendor_code) AS vendor_code,
    coalesce(pr.title, p.title) AS title,
    coalesce(pr.brand, p.brand) AS brand,
    coalesce(pr.material, p.material) AS material,
    coalesce(pr.complect, p.complect) AS complect,
    coalesce(pr.size, p.size) AS size,
    p.signal,
    pr.official_discounted_price,
    pr.public_price,
    pr.effective_public_price,
    pr.spp_percent,
    pr.market_avg_price,
    pr.market_median_price,
    pr.market_products_count,
    pr.market_sellers_count,
    pr.market_brands_count,
    pr.price_gap_to_market,
    pr.price_source,
    pr.source_snapshot_ts,
    lag(pr.effective_public_price) OVER (
        PARTITION BY pr.cabinet, pr.nm_id
        ORDER BY pr.date
    ) AS effective_public_price_prev_day,
    pr.effective_public_price - lag(pr.effective_public_price) OVER (
        PARTITION BY pr.cabinet, pr.nm_id
        ORDER BY pr.date
    ) AS effective_public_price_delta_prev_day,
    lag(pr.market_median_price) OVER (
        PARTITION BY pr.cabinet, pr.nm_id
        ORDER BY pr.date
    ) AS market_median_price_prev_day,
    pr.market_median_price - lag(pr.market_median_price) OVER (
        PARTITION BY pr.cabinet, pr.nm_id
        ORDER BY pr.date
    ) AS market_median_price_delta_prev_day,
    lag(pr.price_gap_to_market) OVER (
        PARTITION BY pr.cabinet, pr.nm_id
        ORDER BY pr.date
    ) AS price_gap_to_market_prev_day,
    pr.price_gap_to_market - lag(pr.price_gap_to_market) OVER (
        PARTITION BY pr.cabinet, pr.nm_id
        ORDER BY pr.date
    ) AS price_gap_to_market_delta_prev_day
FROM fct.all_price_daily pr
JOIN analytics.all_sku_portfolio p
    USING (cabinet, nm_id);

CREATE OR REPLACE VIEW analytics.all_sku_extended AS
WITH peer_segment_benchmark AS (
    SELECT
        coalesce(nullif(material, ''), 'unmapped') AS material,
        coalesce(nullif(complect, ''), 'unmapped') AS complect,
        coalesce(nullif(size, ''), 'unmapped') AS size,
        sum(carts) / nullif(sum(opens), 0) AS peer_open_to_cart,
        sum(orders) / nullif(sum(carts), 0) AS peer_cart_to_order,
        sum(orders) / nullif(sum(opens), 0) AS peer_open_to_order
    FROM fct.all_cabinet_sku_daily
    WHERE cabinet IN ('Кабинет 1', 'Кабинет 2')
    GROUP BY
        coalesce(nullif(material, ''), 'unmapped'),
        coalesce(nullif(complect, ''), 'unmapped'),
        coalesce(nullif(size, ''), 'unmapped')
)
SELECT
    p.*,
    p.wishlist / nullif(p.opens, 0) * 100 AS wishlist_per_100_opens,
    p.order_sum / nullif(p.opens, 0) * 100 AS revenue_per_100_opens,
    p.ad_spend / nullif(p.ad_clicks, 0) AS ad_cpc,
    p.ad_spend / nullif(p.ad_orders, 0) AS ad_cpo,
    p.ad_orders / nullif(p.ad_clicks, 0) AS ad_click_to_order,
    p.ad_orders / nullif(p.orders, 0) AS ad_order_share,
    p.latest_stock > 0 AND p.orders = 0 AS dead_stock_no_orders,
    b.peer_open_to_cart,
    b.peer_cart_to_order,
    b.peer_open_to_order,
    CASE
        WHEN p.cabinet = 'Кабинет 3'
            AND p.opens >= 20
            AND b.peer_open_to_order IS NOT NULL
        THEN greatest(p.opens * b.peer_open_to_order - p.orders, 0)
    END AS estimated_missed_orders,
    CASE
        WHEN p.cabinet <> 'Кабинет 3' THEN NULL
        WHEN p.opens >= 20
            AND b.peer_open_to_cart IS NOT NULL
            AND p.open_to_cart < b.peer_open_to_cart * 0.75
        THEN 'Карточка / open→cart'
        WHEN p.carts >= 5
            AND b.peer_cart_to_order IS NOT NULL
            AND p.cart_to_order < b.peer_cart_to_order * 0.75
        THEN 'Оформление / cart→order'
        WHEN p.opens >= 20
            AND b.peer_open_to_order IS NOT NULL
            AND p.open_to_order < b.peer_open_to_order * 0.75
        THEN 'Смешанная потеря'
        ELSE 'Нет доказанного разрыва'
    END AS missed_order_stage,
    c.content_present,
    c.photos_count,
    c.description_len,
    c.characteristics_count,
    c.dimensions_valid,
    c.review_rating,
    c.feedbacks AS content_feedbacks,
    c.content_score,
    c.content_signal,
    c.source_snapshot_ts AS content_snapshot_ts,
    e.economics_present,
    e.cost_quality,
    e.cost_price,
    e.seller_discounted_price,
    e.drr_assumption,
    e.buyout_assumption,
    e.fbs_profit_per_sale,
    e.fbs_profit_after_buyout,
    e.fbs_margin,
    e.fbs_roi_on_cost,
    e.fbs_break_even_drr,
    e.fbs_required_discounted_price,
    e.selected_warehouse,
    e.source_fetched_at AS economics_fetched_at
FROM analytics.all_sku_portfolio p
LEFT JOIN peer_segment_benchmark b
    ON b.material = coalesce(nullif(p.material, ''), 'unmapped')
    AND b.complect = coalesce(nullif(p.complect, ''), 'unmapped')
    AND b.size = coalesce(nullif(p.size, ''), 'unmapped')
LEFT JOIN fct.all_card_health c
    USING (cabinet, nm_id)
LEFT JOIN fct.all_unit_economics e
    USING (cabinet, nm_id);

CREATE OR REPLACE VIEW analytics.all_serp_query_daily AS
SELECT
    s.date,
    s.cabinet,
    s.nm_id,
    p.vendor_code,
    p.title,
    p.brand,
    p.material,
    p.complect,
    p.size,
    p.signal,
    s.query,
    s.dest_label,
    s.avg_position,
    s.best_position,
    s.latest_position,
    s.run_count,
    s.visible_run_count,
    s.presence_rate,
    coalesce(s.query_frequency, q.query_frequency) AS query_frequency,
    q.opportunity_score,
    q.recommended_action AS query_recommended_action,
    q.avg_price_top20,
    q.median_price_top20,
    q.median_feedbacks_top20,
    q.ad_share_top20,
    q.weak_top20_count,
    q.avg_delivery_time_top20,
    q.data_confidence,
    CASE
        WHEN s.avg_position <= 10 THEN 'TOP 10'
        WHEN s.avg_position <= 50 THEN '11–50'
        WHEN s.avg_position <= 100 THEN '51–100'
        WHEN s.avg_position <= 200 THEN '101–200'
        WHEN s.avg_position IS NOT NULL THEN '201+'
        ELSE 'Не виден'
    END AS position_zone
FROM fct.all_serp_query_daily s
JOIN analytics.all_sku_portfolio p
    USING (cabinet, nm_id)
LEFT JOIN fct.query_opportunity q
    USING (date, query, dest_label);

CREATE OR REPLACE VIEW analytics.all_serp_query_movers AS
WITH positions AS (
    SELECT
        s.*,
        coalesce(s.avg_position, 301) AS effective_position,
        lag(coalesce(s.avg_position, 301)) OVER (
            PARTITION BY s.cabinet, s.nm_id, s.query, s.dest_label
            ORDER BY s.date
        ) AS previous_effective_position
    FROM analytics.all_serp_query_daily s
)
SELECT
    p.*,
    p.previous_effective_position - p.effective_position AS position_improvement,
    CASE
        WHEN p.previous_effective_position IS NULL THEN 'Нет базы сравнения'
        WHEN p.previous_effective_position > 300 AND p.effective_position <= 300
            THEN 'Появился в выдаче'
        WHEN p.previous_effective_position <= 300 AND p.effective_position > 300
            THEN 'Пропал из выдачи'
        WHEN p.previous_effective_position - p.effective_position >= 10
            THEN 'Рост ≥10 позиций'
        WHEN p.previous_effective_position - p.effective_position <= -10
            THEN 'Падение ≥10 позиций'
        ELSE 'Без существенного изменения'
    END AS movement_signal
FROM positions p;

CREATE OR REPLACE VIEW analytics.all_data_coverage AS
SELECT
    cabinet,
    count(*) AS sku_count,
    count(*) FILTER (WHERE official_price_present) AS official_price_sku,
    count(*) FILTER (WHERE market_data_present) AS market_data_sku,
    count(*) FILTER (WHERE serp_source_present) AS serp_source_sku,
    count(*) FILTER (WHERE serp_visible_query_count > 0) AS serp_visible_sku,
    count(*) FILTER (WHERE top10_query_count > 0) AS top10_sku,
    count(*) FILTER (WHERE material IS NULL OR material = '') AS material_missing_sku,
    count(*) FILTER (WHERE size IS NULL OR size = '') AS size_missing_sku
FROM analytics.all_sku_portfolio
GROUP BY cabinet;

CREATE OR REPLACE VIEW analytics.all_data_freshness AS
SELECT
    (SELECT min(date) FROM fct.all_cabinet_sku_daily) AS min_date,
    (SELECT max(date) FROM fct.all_cabinet_sku_daily) AS max_date,
    (SELECT max(loaded_at) FROM fct.all_cabinet_load_audit) AS last_loaded_at,
    (SELECT count(*) FROM fct.all_cabinet_sku_daily) AS daily_rows,
    (SELECT count(*) FROM fct.all_cabinet_sku_market) AS sku_rows,
    (SELECT count(DISTINCT nm_id) FROM fct.all_cabinet_sku_daily) AS unique_sku,
    (SELECT count(*) FROM fct.all_cabinet_spp_daily) AS spp_rows,
    (SELECT min(date) FROM fct.all_cabinet_spp_daily) AS min_spp_date,
    (SELECT max(date) FROM fct.all_cabinet_spp_daily) AS max_spp_date,
    (SELECT count(*) FROM fct.all_card_health) AS card_health_rows,
    (SELECT count(*) FROM fct.all_unit_economics) AS unit_economics_rows,
    (SELECT count(*) FROM fct.all_serp_query_daily) AS serp_query_daily_rows,
    (SELECT min(date) FROM fct.all_serp_query_daily) AS min_serp_query_date,
    (SELECT max(date) FROM fct.all_serp_query_daily) AS max_serp_query_date,
    (SELECT count(*) FROM fct.query_opportunity) AS query_opportunity_rows,
    (SELECT count(*) FROM fct.all_price_daily) AS price_rows,
    (SELECT min(date) FROM fct.all_price_daily) AS min_price_date,
    (SELECT max(date) FROM fct.all_price_daily) AS max_price_date;

CREATE TABLE IF NOT EXISTS raw.finance_report_factoids (
    cabinet text NOT NULL,
    report_id text NOT NULL,
    report_type text NOT NULL,
    date_from date NOT NULL,
    date_to date NOT NULL,
    create_date date,
    currency text,
    finance_list_status text,
    document_status text,
    sales_qty double precision,
    sales_amount double precision,
    realization_before_spp double precision,
    to_transfer double precision,
    logistics double precision,
    advertising double precision,
    storage double precision,
    paid_acceptance double precision,
    other_deductions double precision,
    penalties double precision,
    wb_reward_total double precision,
    actual_commission double precision,
    nominal_commission double precision,
    acquiring double precision,
    marketplace_discount double precision,
    loyalty_compensation_points double precision,
    compensation_without_points double precision,
    loyalty_commission_change double precision,
    cost_of_goods_sold double precision,
    taxes double precision,
    tax_base double precision,
    net_profit double precision,
    missing_cost_rows double precision,
    external_expenses double precision,
    source_snapshot_ts timestamptz,
    PRIMARY KEY (cabinet, report_id)
);

CREATE TABLE IF NOT EXISTS stg.finance_report_factoids
    (LIKE raw.finance_report_factoids INCLUDING ALL);
CREATE TABLE IF NOT EXISTS fct.finance_report_factoids
    (LIKE raw.finance_report_factoids INCLUDING ALL);
CREATE UNIQUE INDEX IF NOT EXISTS ux_fct_finance_report_factoids
    ON fct.finance_report_factoids(cabinet, report_id);

CREATE TABLE IF NOT EXISTS raw.finance_orders_period (
    cabinet text NOT NULL,
    date_from date NOT NULL,
    date_to date NOT NULL,
    orders_qty double precision,
    orders_amount double precision,
    source_snapshot_ts timestamptz,
    PRIMARY KEY (cabinet, date_from, date_to)
);

CREATE TABLE IF NOT EXISTS stg.finance_orders_period
    (LIKE raw.finance_orders_period INCLUDING ALL);
CREATE TABLE IF NOT EXISTS fct.finance_orders_period
    (LIKE raw.finance_orders_period INCLUDING ALL);
CREATE UNIQUE INDEX IF NOT EXISTS ux_fct_finance_orders_period
    ON fct.finance_orders_period(cabinet, date_from, date_to);

CREATE OR REPLACE VIEW analytics.finance_report_factoids AS
SELECT date_from AS date, f.*
FROM fct.finance_report_factoids f;

CREATE OR REPLACE VIEW analytics.finance_orders_period AS
SELECT date_from AS date, f.*
FROM fct.finance_orders_period f;

CREATE OR REPLACE VIEW analytics.finance_data_freshness AS
SELECT
    (SELECT min(date_from) FROM fct.finance_report_factoids) AS min_date,
    (SELECT max(date_to) FROM fct.finance_report_factoids) AS max_date,
    (SELECT max(source_snapshot_ts) FROM fct.finance_report_factoids) AS last_snapshot_at,
    (SELECT count(*) FROM fct.finance_report_factoids) AS report_rows,
    (SELECT count(*) FROM fct.finance_orders_period) AS orders_period_rows,
    (SELECT count(DISTINCT cabinet) FROM fct.finance_report_factoids) AS cabinets;

