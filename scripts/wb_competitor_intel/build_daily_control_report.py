from __future__ import annotations

import argparse
import json
from datetime import date, datetime
from pathlib import Path

import pandas as pd
from pandas.errors import EmptyDataError


REPORT_SHEETS = [
    ("1_search_control", "mart_query_sku_visibility.csv"),
    ("2_query_opportunity", "mart_query_opportunity.csv"),
    ("3_sku_control", "mart_daily_sku_control.csv"),
    ("4_ad_profitability", "mart_ad_profitability.csv"),
    ("5_promo_risks", "mart_promo_margin_guard.csv"),
]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build daily WB control Excel report from Gold/Silver marts.")
    parser.add_argument("--gold-dir", required=True)
    parser.add_argument("--silver-dir", default="")
    parser.add_argument("--bronze-dir", default="")
    parser.add_argument("--output-dir", default="output/reports")
    parser.add_argument("--report-date", default=date.today().isoformat())
    parser.add_argument("--top-rows", type=int, default=5000)
    return parser.parse_args()


def sniff_delimiter(path: Path) -> str:
    if not path.exists() or path.stat().st_size == 0:
        return ","
    first = path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    first_line = first[0] if first else ""
    return ";" if first_line.count(";") > first_line.count(",") else ","


def read_csv(path: Path) -> pd.DataFrame:
    if not path.exists() or path.stat().st_size == 0:
        return pd.DataFrame()
    try:
        return pd.read_csv(path, sep=sniff_delimiter(path), dtype=str, encoding="utf-8-sig", keep_default_na=False)
    except EmptyDataError:
        return pd.DataFrame()


def to_num(series, default=0.0) -> pd.Series:
    return pd.to_numeric(series, errors="coerce").fillna(default)


def first_existing(frame: pd.DataFrame, names: list[str], default="") -> pd.Series:
    for name in names:
        if name in frame.columns:
            return frame[name]
    return pd.Series(default, index=frame.index)


def latest_day(frame: pd.DataFrame, report_date: str) -> pd.DataFrame:
    if frame.empty or "wb_date" not in frame.columns:
        return frame
    same_day = frame[frame["wb_date"].astype(str).str[:10] == report_date].copy()
    return same_day if not same_day.empty else frame.copy()


def load_data_quality(gold_dir: Path, silver_dir: Path) -> pd.DataFrame:
    gold_quality = read_csv(gold_dir / "data_quality_report.csv")
    if not gold_quality.empty:
        return gold_quality
    rows = []
    for path in [gold_dir / name for _, name in REPORT_SHEETS]:
        if path.exists():
            rows.append({"file_name": path.name, "freshness_hours": "", "quality_status": "unknown"})
    if silver_dir:
        region = silver_dir / "silver_region_sales_day.csv"
        if region.exists():
            rows.append({"file_name": region.name, "freshness_hours": "", "quality_status": "unknown"})
    return pd.DataFrame(rows)


def freshness_for(quality: pd.DataFrame, file_name: str) -> str:
    if quality.empty or "file_name" not in quality.columns:
        return ""
    match = quality[quality["file_name"].astype(str) == file_name]
    if match.empty:
        return ""
    return match.iloc[-1].get("freshness_hours", "")


def trim(frame: pd.DataFrame, top_rows: int, sort_cols: list[str]) -> pd.DataFrame:
    if frame.empty:
        return frame
    cols = [col for col in sort_cols if col in frame.columns]
    out = frame.copy()
    for col in cols:
        out[col + "_sort"] = to_num(out[col], 0)
    if cols:
        out = out.sort_values([col + "_sort" for col in cols], ascending=[False] * len(cols))
        out = out.drop(columns=[col + "_sort" for col in cols])
    return out.head(top_rows)


def infer_bronze_dir(gold_dir: Path, explicit: str) -> Path:
    if explicit:
        return Path(explicit)
    manifest = gold_dir / "run_manifest.json"
    if manifest.exists():
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
            bronze = data.get("bronze_dir", "")
            if bronze:
                return Path(bronze)
        except Exception:
            return Path("")
    return Path("")


def file_stats(frame: pd.DataFrame, field: str) -> dict:
    rows = len(frame)
    exists = field in frame.columns
    if not exists:
        return {"rows": rows, "field_exists": 0, "non_empty": 0, "zero_count": 0, "blank_count": rows}
    series = frame[field].fillna("").astype(str).str.strip()
    non_empty = int(series.ne("").sum())
    numeric = pd.to_numeric(series.str.replace(",", ".", regex=False), errors="coerce")
    return {
        "rows": rows,
        "field_exists": 1,
        "non_empty": non_empty,
        "zero_count": int((numeric == 0).sum()),
        "blank_count": int(series.eq("").sum()),
    }


def read_many(root: Path, patterns: list[str]) -> pd.DataFrame:
    if not root or not str(root) or not root.exists():
        return pd.DataFrame()
    frames = []
    for pattern in patterns:
        for path in root.rglob(pattern):
            frame = read_csv(path)
            if not frame.empty:
                frames.append(frame)
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def join_coverage(left: pd.DataFrame, right: pd.DataFrame, keys: list[str]) -> tuple[str, str]:
    keys = [key for key in keys if key in left.columns and key in right.columns]
    if not keys or left.empty or right.empty:
        return "", ""
    left_keys = left[keys].astype(str).drop_duplicates()
    right_keys = right[keys].astype(str).drop_duplicates()
    matched = left_keys.merge(right_keys, on=keys, how="inner")
    coverage = len(matched) / len(left_keys) if len(left_keys) else 0
    return f"{coverage:.4f}", f"{len(matched)}/{len(left_keys)}"


def field_lineage(sheet_name: str, file_name: str, field: str) -> str:
    price_fields = {
        "seller_price_rub": "official prices /api/v2/list/goods/filter size_price",
        "seller_discount_percent": "official prices /api/v2/list/goods/filter discount",
        "seller_discounted_price_rub": "official prices /api/v2/list/goods/filter size_discountedPrice",
        "wb_club_discount_percent": "official prices /api/v2/list/goods/filter clubDiscount",
        "wb_club_price_rub": "official prices /api/v2/list/goods/filter size_clubDiscountedPrice",
        "client_price_rub": "public SERP price_rub",
        "spp_discount_percent_est": "calculated: 1 - client_price_rub / seller_discounted_price_rub",
        "auto_promo_discount_percent_est": "calculated from official discount delta when price_change_source=inferred_wb_auto_promo",
        "price_change_source": "classified from official price deltas + promo calendar + manual_actions",
        "price_confidence": "rule-based confidence for price event source",
    }
    if field in price_fields:
        return price_fields[field]
    if file_name == "mart_query_sku_visibility.csv":
        return "Gold mart_query_sku_visibility from fact_sku_query_dest_day, based on silver_serp_products + query frequency + sku map"
    if file_name == "mart_query_opportunity.csv":
        return "Gold mart_query_opportunity from fact_query_day/fact_sku_query_dest_day + bronze query_totals + input query frequency"
    if file_name == "mart_daily_sku_control.csv":
        return "Gold mart_daily_sku_control from fact_sku_day + official prices/orders/sales/ads/promo + sku map"
    if file_name == "mart_ad_profitability.csv":
        return "Gold mart_ad_profitability from silver_ad_nm_day/fullstats + booster stats"
    if file_name == "mart_promo_margin_guard.csv":
        return "Gold mart_promo_margin_guard from silver_promo_sku_day + silver_price_sku_day + economics"
    if file_name == "silver_region_sales_day.csv":
        return "Report sheet from silver_region_sales_day built from official region-sale report"
    if file_name == "mart_action_impact.csv":
        return "Gold mart_action_impact from manual_actions joined to before/after SKU, profit, position and ads windows"
    return "Report/gold derived field"


def layer_config(sheet_name: str, file_name: str) -> dict:
    configs = {
        "mart_query_sku_visibility.csv": {
            "bronze_patterns": ["serp_products.csv"],
            "silver_files": ["silver_serp_products.csv", "silver_query_frequency.csv", "silver_sku_map_inferred.csv"],
            "join_keys": ["nm_id", "wb_date"],
            "bronze_to_silver_logic": "Parse public SERP, normalize timestamps to MSK, collapse duplicate product rows by snapshot/query/dest/nm_id.",
            "silver_to_gold_logic": "Join query demand and SKU map, calculate visibility/exposure/price bridge fields.",
        },
        "mart_query_opportunity.csv": {
            "bronze_patterns": ["serp_products.csv", "query_totals.csv"],
            "silver_files": ["silver_serp_products.csv", "silver_query_frequency.csv"],
            "join_keys": ["query", "wb_date"],
            "bronze_to_silver_logic": "Normalize SERP rows and imported query frequency; preserve total catalog from query_totals.",
            "silver_to_gold_logic": "Aggregate top20, top100, top300 and collected niche-all price, ads, feedback, delivery and demand metrics by query/dest.",
        },
        "mart_daily_sku_control.csv": {
            "bronze_patterns": ["serp_products.csv", "wb_supplier_orders_*.csv", "wb_sales_reports_detailed_*.csv", "wb_prices_goods_filter_*.csv", "wb_adv_*.csv", "wb_promo_*.csv"],
            "silver_files": ["silver_serp_products.csv", "silver_friend_orders_asof.csv", "silver_friend_sales_asof.csv", "silver_price_sku_day.csv", "silver_ad_nm_day.csv", "silver_promo_sku_day.csv", "silver_promo_calendar_day.csv"],
            "join_keys": ["nm_id", "wb_date"],
            "bronze_to_silver_logic": "Normalize public/official sources to SKU-day grains and MSK dates.",
            "silver_to_gold_logic": "Outer-join SKU day facts, economics, price, ads, promo and manual actions; calculate control metrics.",
        },
        "mart_ad_profitability.csv": {
            "bronze_patterns": ["wb_adv_fullstats_nm_*.csv", "wb_adv_upd_*.csv", "wb_adv_normquery_stats_*.csv"],
            "silver_files": ["silver_ad_nm_day.csv", "silver_ad_query_day.csv"],
            "join_keys": ["nm_id", "wb_date"],
            "bronze_to_silver_logic": "Flatten ad fullstats/upd/normquery responses to campaign/SKU/day and campaign/query/day grains.",
            "silver_to_gold_logic": "Aggregate ad metrics and classify action by spend, orders, DRR and position.",
        },
        "mart_promo_margin_guard.csv": {
            "bronze_patterns": ["serp_products.csv", "wb_promo_*.csv", "wb_prices_goods_filter_*.csv"],
            "silver_files": ["silver_promo_sku_day.csv", "silver_promo_calendar_day.csv", "silver_price_sku_day.csv"],
            "join_keys": ["nm_id", "wb_date"],
            "bronze_to_silver_logic": "Normalize public promo badges, official promo calendar/details and official prices.",
            "silver_to_gold_logic": "Join promo rows to official/client prices and economics; estimate promo margin risk.",
        },
        "silver_region_sales_day.csv": {
            "bronze_patterns": ["wb_region_sale_report_*.csv"],
            "silver_files": ["silver_region_sales_day.csv"],
            "join_keys": ["nm_id"],
            "bronze_to_silver_logic": "Flatten official region-sale report to SKU/region/day rows.",
            "silver_to_gold_logic": "Report consumes silver_region_sales_day directly.",
        },
        "mart_action_impact.csv": {
            "bronze_patterns": ["manual_actions.csv"],
            "silver_files": ["silver_manual_actions.csv", "silver_ad_nm_day.csv"],
            "join_keys": ["nm_id"],
            "bronze_to_silver_logic": "Normalize manual actions timestamps to MSK and derive action date.",
            "silver_to_gold_logic": "Join actions to before/after SKU, economics, SERP position and ads windows.",
        },
    }
    return configs.get(file_name, {"bronze_patterns": [], "silver_files": [], "join_keys": [], "bronze_to_silver_logic": "", "silver_to_gold_logic": ""})


def status_for(field: str, source_stats: dict, silver_stats: dict, gold_stats: dict, report_stats: dict, required_report_field: bool = True) -> str:
    if field == "status" and gold_stats["rows"] == 0 and report_stats["rows"] == 0:
        return "warn"
    if required_report_field and report_stats["field_exists"] == 0:
        return "error"
    if report_stats["rows"] > 0 and report_stats["field_exists"] and report_stats["non_empty"] == 0:
        if field.endswith("_confidence") or field in {"recommended_action", "price_change_source"}:
            return "warn"
        return "warn"
    if source_stats["rows"] > 0 and silver_stats["rows"] == 0:
        return "error"
    if silver_stats["rows"] > 0 and gold_stats["rows"] == 0:
        return "error"
    return "ok"


def build_data_checks(gold_dir: Path, silver_dir: Path, bronze_dir: Path, report_date: str, top_rows: int) -> pd.DataFrame:
    rows = []
    sheet_sources = REPORT_SHEETS + [
        ("6_region_replenishment", "silver_region_sales_day.csv"),
        ("7_action_impact", "mart_action_impact.csv"),
        ("8_alerts", "__alerts__"),
    ]
    alerts_frame = build_alerts(gold_dir, silver_dir, report_date)
    for sheet_name, file_name in sheet_sources:
        cfg = layer_config(sheet_name, file_name)
        if file_name == "__alerts__":
            gold_frame = pd.DataFrame()
            report_frame = alerts_frame
            source_frame = pd.DataFrame()
            silver_frame = pd.DataFrame()
            bronze_to_silver_logic = "Alerts are generated from Gold/Silver marts and data_quality_report."
            silver_to_gold_logic = "Rule-based alert checks over report-date marts."
        elif file_name.startswith("silver_"):
            gold_frame = read_csv(silver_dir / file_name) if silver_dir else pd.DataFrame()
            report_frame = latest_day(gold_frame, report_date)
            source_frame = read_many(bronze_dir, cfg["bronze_patterns"])
            silver_frame = gold_frame
            bronze_to_silver_logic = cfg["bronze_to_silver_logic"]
            silver_to_gold_logic = cfg["silver_to_gold_logic"]
        else:
            gold_frame = read_csv(gold_dir / file_name)
            report_frame = latest_day(gold_frame, report_date)
            source_frame = read_many(bronze_dir, cfg["bronze_patterns"])
            silver_frames = [read_csv(silver_dir / name) for name in cfg["silver_files"]] if silver_dir else []
            silver_frames = [frame for frame in silver_frames if not frame.empty]
            silver_frame = pd.concat(silver_frames, ignore_index=True, sort=False) if silver_frames else pd.DataFrame()
            bronze_to_silver_logic = cfg["bronze_to_silver_logic"]
            silver_to_gold_logic = cfg["silver_to_gold_logic"]
        report_frame = trim(report_frame, top_rows, ["exposure_score", "opportunity_score", "net_profit", "ad_spend", "profit_delta"])
        fields = list(report_frame.columns if not report_frame.empty else gold_frame.columns)
        if not fields:
            fields = ["status"]
        silver_join_coverage, silver_join_match = join_coverage(silver_frame, source_frame, cfg["join_keys"])
        gold_join_coverage, gold_join_match = join_coverage(gold_frame, silver_frame, cfg["join_keys"])
        for field in fields:
            source_stats = file_stats(source_frame, field)
            silver_stats = file_stats(silver_frame, field)
            gold_stats = file_stats(gold_frame, field)
            report_stats = file_stats(report_frame, field)
            rows.append({
                "report_sheet": sheet_name,
                "report_file": file_name,
                "field": field,
                "field_lineage": field_lineage(sheet_name, file_name, field),
                "bronze_sources": "|".join(cfg["bronze_patterns"]),
                "bronze_rows": source_stats["rows"],
                "bronze_field_exists": source_stats["field_exists"],
                "bronze_non_empty": source_stats["non_empty"],
                "bronze_zero_count": source_stats["zero_count"],
                "bronze_to_silver_logic": bronze_to_silver_logic,
                "silver_sources": "|".join(cfg["silver_files"]),
                "silver_rows": silver_stats["rows"],
                "silver_field_exists": silver_stats["field_exists"],
                "silver_non_empty": silver_stats["non_empty"],
                "silver_zero_count": silver_stats["zero_count"],
                "silver_join_keys": "|".join(cfg["join_keys"]),
                "silver_join_coverage": silver_join_coverage,
                "silver_join_match": silver_join_match,
                "silver_to_gold_logic": silver_to_gold_logic,
                "gold_rows": gold_stats["rows"],
                "gold_field_exists": gold_stats["field_exists"],
                "gold_non_empty": gold_stats["non_empty"],
                "gold_zero_count": gold_stats["zero_count"],
                "gold_join_coverage": gold_join_coverage,
                "gold_join_match": gold_join_match,
                "report_rows": report_stats["rows"],
                "report_field_exists": report_stats["field_exists"],
                "report_non_empty": report_stats["non_empty"],
                "report_zero_count": report_stats["zero_count"],
                "quality_status": status_for(field, source_stats, silver_stats, gold_stats, report_stats),
            })
    return pd.DataFrame(rows)


def build_alerts(gold_dir: Path, silver_dir: Path, report_date: str) -> pd.DataFrame:
    alerts: list[dict] = []
    quality = load_data_quality(gold_dir, silver_dir)

    visibility = latest_day(read_csv(gold_dir / "mart_query_sku_visibility.csv"), report_date)
    if not visibility.empty:
        visibility["query_frequency_num"] = to_num(first_existing(visibility, ["query_frequency"], 0), 0)
        visibility["best_position_num"] = to_num(first_existing(visibility, ["best_position"], 999), 999)
        important = visibility[(visibility["query_frequency_num"] >= 100) & (visibility["best_position_num"] > 50)]
        for _, row in important.head(200).iterrows():
            alerts.append(alert_row(
                "search_visibility",
                "high",
                row,
                "Own/friend SKU is outside top-50 on important query",
                "important query has high demand, but best observed position is worse than 50",
                freshness_for(quality, "mart_query_sku_visibility.csv"),
            ))
        ads = visibility[visibility["best_position_num"] <= 100].copy()
        if not ads.empty:
            ad_share = to_num(first_existing(ads, ["is_advert"], 0), 0).mean()
            if ad_share >= 0.45:
                alerts.append({
                    "alert_type": "serp_ads_pressure",
                    "severity": "medium",
                    "confidence": "medium",
                    "source_freshness_hours": freshness_for(quality, "mart_query_sku_visibility.csv"),
                    "recommended_action": "monitor_ads_pressure",
                    "reason": "advertising share on the first SERP page is above threshold",
                    "message": "Advertising share on the first SERP page is high",
                    "value": round(ad_share, 4),
                })

    sku = latest_day(read_csv(gold_dir / "mart_daily_sku_control.csv"), report_date)
    if not sku.empty:
        low_profit_price = sku[to_num(first_existing(sku, ["net_profit"], 0), 0) < 0]
        for _, row in low_profit_price.head(200).iterrows():
            alerts.append(alert_row("profit_negative", "high", row, "SKU has negative estimated/actual net profit", "net_profit is below zero", freshness_for(quality, "mart_daily_sku_control.csv")))
        stockout = sku[(to_num(first_existing(sku, ["days_of_stock"], 999), 999) <= 3) | (to_num(first_existing(sku, ["stockout_flag"], 0), 0) > 0)]
        for _, row in stockout.head(200).iterrows():
            alerts.append(alert_row("stock_risk", "high", row, "Stock is low or already out", "days_of_stock is at or below 3, or stockout_flag is set", freshness_for(quality, "mart_daily_sku_control.csv")))
        ad_no_orders = sku[(to_num(first_existing(sku, ["ad_spend"], 0), 0) > 0) & (to_num(first_existing(sku, ["ad_orders"], 0), 0) <= 0)]
        for _, row in ad_no_orders.head(200).iterrows():
            alerts.append(alert_row("ad_spend_no_orders", "high", row, "Ads spend budget with no ad orders", "ad_spend is positive while ad_orders is zero", freshness_for(quality, "mart_daily_sku_control.csv")))

    ads = latest_day(read_csv(gold_dir / "mart_ad_profitability.csv"), report_date)
    if not ads.empty:
        bad_ads = ads[ads.get("recommended_action", "").isin(["pause", "need_minus_phrases", "reduce_bid"])] if "recommended_action" in ads.columns else pd.DataFrame()
        for _, row in bad_ads.head(200).iterrows():
            alerts.append(alert_row("ad_profitability", "medium", row, "Ad campaign needs action", "ad mart recommended action is pause, need_minus_phrases, or reduce_bid", freshness_for(quality, "mart_ad_profitability.csv")))

    promo = latest_day(read_csv(gold_dir / "mart_promo_margin_guard.csv"), report_date)
    if not promo.empty:
        bad_promo = promo[promo.get("recommended_action", "").isin(["hard_stop", "avoid_or_exit"])] if "recommended_action" in promo.columns else pd.DataFrame()
        for _, row in bad_promo.head(200).iterrows():
            alerts.append(alert_row("promo_margin_risk", "high", row, "WB promo damages margin", "promo profit is negative or below target threshold", freshness_for(quality, "mart_promo_margin_guard.csv")))

    action = read_csv(gold_dir / "mart_action_impact.csv")
    if not action.empty and "impact_label" in action.columns:
        changed = action[action["impact_label"].isin(["positive", "negative"])]
        for _, row in changed.head(200).iterrows():
            alerts.append(alert_row("action_impact", "medium", row, "Manual action has measurable impact", "after-window metrics changed enough to label impact", freshness_for(quality, "mart_action_impact.csv")))

    region = latest_day(read_csv(silver_dir / "silver_region_sales_day.csv") if silver_dir else pd.DataFrame(), report_date)
    if not region.empty:
        demand = region[to_num(first_existing(region, ["region_sale_qty", "sales_qty", "orders_qty"], 0), 0) > 0]
        for _, row in demand.head(100).iterrows():
            alerts.append(alert_row("region_replenishment", "low", row, "Region has demand; check delivery and stock coverage", "region has observed sales demand", freshness_for(quality, "silver_region_sales_day.csv")))

    columns = [
        "alert_type", "severity", "confidence", "source_freshness_hours", "recommended_action", "reason", "message",
        "wb_date", "query", "dest_label", "nm_id", "sku_group", "advert_id", "promotion_id", "value",
    ]
    return pd.DataFrame(alerts, columns=columns) if alerts else pd.DataFrame(columns=columns)


def alert_row(alert_type: str, severity: str, row: pd.Series, message: str, reason: str, source_freshness_hours: str | float = "") -> dict:
    confidence = row.get("impact_confidence", row.get("profit_confidence", row.get("ad_confidence", row.get("data_confidence", "medium"))))
    return {
        "alert_type": alert_type,
        "severity": severity,
        "confidence": confidence,
        "source_freshness_hours": source_freshness_hours,
        "message": message,
        "reason": reason,
        "wb_date": row.get("wb_date", ""),
        "query": row.get("query", ""),
        "dest_label": row.get("dest_label", ""),
        "nm_id": row.get("nm_id", ""),
        "sku_group": row.get("sku_group", ""),
        "advert_id": row.get("advert_id", ""),
        "promotion_id": row.get("promotion_id", ""),
        "recommended_action": row.get("recommended_action", ""),
        "value": row.get("opportunity_score", row.get("net_profit", row.get("ad_drr", row.get("profit_promo", "")))),
    }


def region_replenishment_sheet(silver_dir: Path, report_date: str, top_rows: int) -> pd.DataFrame:
    if not silver_dir:
        return pd.DataFrame()
    frame = latest_day(read_csv(silver_dir / "silver_region_sales_day.csv"), report_date)
    if frame.empty:
        return frame
    return trim(frame, top_rows, ["region_sale_qty", "sales_qty", "orders_qty"])


def write_sheet(writer: pd.ExcelWriter, sheet_name: str, frame: pd.DataFrame) -> None:
    out = frame.copy()
    if out.empty:
        out = pd.DataFrame([{"status": "no data"}])
    out.to_excel(writer, sheet_name=sheet_name, index=False)
    worksheet = writer.sheets[sheet_name]
    for idx, col in enumerate(out.columns, start=1):
        width = min(max(len(str(col)) + 2, 12), 42)
        worksheet.column_dimensions[worksheet.cell(row=1, column=idx).column_letter].width = width
    worksheet.freeze_panes = "A2"


def main() -> None:
    args = parse_args()
    gold_dir = Path(args.gold_dir)
    silver_dir = Path(args.silver_dir) if args.silver_dir else Path("")
    bronze_dir = infer_bronze_dir(gold_dir, args.bronze_dir)
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    report_stamp = args.report_date.replace("-", "")
    output_path = output_dir / f"daily_wb_control_{report_stamp}.xlsx"

    with pd.ExcelWriter(output_path, engine="openpyxl") as writer:
        for sheet_name, file_name in REPORT_SHEETS:
            frame = latest_day(read_csv(gold_dir / file_name), args.report_date)
            sort_cols = ["exposure_score", "opportunity_score", "net_profit", "ad_spend", "profit_delta"]
            write_sheet(writer, sheet_name, trim(frame, args.top_rows, sort_cols))
        write_sheet(writer, "6_region_replenishment", region_replenishment_sheet(silver_dir, args.report_date, args.top_rows))
        write_sheet(writer, "7_action_impact", trim(read_csv(gold_dir / "mart_action_impact.csv"), args.top_rows, ["orders_delta_pct", "net_profit_delta_pct"]))
        write_sheet(writer, "8_alerts", build_alerts(gold_dir, silver_dir, args.report_date))
        write_sheet(writer, "9_data_checks", build_data_checks(gold_dir, silver_dir, bronze_dir, args.report_date, args.top_rows))

    print(f"Daily report: {output_path.resolve()}")


if __name__ == "__main__":
    main()
