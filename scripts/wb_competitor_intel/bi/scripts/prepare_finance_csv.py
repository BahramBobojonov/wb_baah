from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd


REPORT_SHEET = "Сводная по отчётам"
ORDERS_SHEET = "BI SKU Period"
REPORT_COLUMN_MAP = {
    "cabinet": "cabinet", "reportId": "report_id", "reportType": "report_type",
    "dateFrom": "date_from", "dateTo": "date_to", "createDate": "create_date",
    "currency": "currency", "financeListStatus": "finance_list_status",
    "documentStatus": "document_status", "Продажи": "sales_qty",
    "Реализация": "sales_amount", "Реализация до СПП": "realization_before_spp",
    "К перечислению: поле forPay": "to_transfer", "Логистика": "logistics",
    "Реклама": "advertising", "Хранение": "storage",
    "Платная приёмка": "paid_acceptance", "Прочие удержания": "other_deductions",
    "Штрафы": "penalties",
    "Итоговое вознаграждение Wildberries": "wb_reward_total",
    "Фактическая комиссия": "actual_commission",
    "Номинальная комиссия": "nominal_commission", "Эквайринг": "acquiring",
    "Скидка маркетплейса": "marketplace_discount",
    "Компенсация с баллами": "loyalty_compensation_points",
    "Компенсация без баллов": "compensation_without_points",
    "Изменение комиссии программы лояльности": "loyalty_commission_change",
    "Себестоимость продаж": "cost_of_goods_sold", "Налоги": "taxes",
    "Налоговая база": "tax_base",
    "Чистая прибыль по доступным данным": "net_profit",
    "Строк продаж без себестоимости": "missing_cost_rows",
    "Внешние расходы сверх модели": "external_expenses",
}
REPORT_TEXT_COLUMNS = {
    "cabinet", "report_id", "report_type", "currency",
    "finance_list_status", "document_status",
}
REPORT_DATE_COLUMNS = {"date_from", "date_to", "create_date"}
REPORT_COLUMNS = list(REPORT_COLUMN_MAP.values()) + ["source_snapshot_ts"]
ORDERS_REQUIRED_COLUMNS = {"cabinet", "Заказы", "Заказы, сумма"}
ORDERS_COLUMNS = [
    "cabinet", "date_from", "date_to", "orders_qty", "orders_amount",
    "source_snapshot_ts",
]


def _assert_columns(frame: pd.DataFrame, required: set[str], *, sheet: str) -> None:
    missing = sorted(required - set(frame.columns))
    if missing:
        raise ValueError(f"{sheet}: missing required columns: {missing}")


def _clean_identifier(value: Any) -> str:
    if pd.isna(value):
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _snapshot_timestamp(workbook: Path) -> str:
    return datetime.fromtimestamp(workbook.stat().st_mtime, tz=timezone.utc).isoformat()


def read_finance_reports(workbook: Path) -> pd.DataFrame:
    source = pd.read_excel(workbook, sheet_name=REPORT_SHEET)
    _assert_columns(source, set(REPORT_COLUMN_MAP), sheet=REPORT_SHEET)
    result = source[list(REPORT_COLUMN_MAP)].rename(columns=REPORT_COLUMN_MAP).copy()
    for column in REPORT_TEXT_COLUMNS:
        result[column] = result[column].map(_clean_identifier)
    for column in REPORT_DATE_COLUMNS:
        result[column] = pd.to_datetime(result[column], errors="raise").dt.date
    for column in set(result.columns) - REPORT_TEXT_COLUMNS - REPORT_DATE_COLUMNS:
        result[column] = pd.to_numeric(result[column], errors="coerce")
    if (result["cabinet"] == "").any() or (result["report_id"] == "").any():
        raise ValueError(f"{REPORT_SHEET}: cabinet and reportId must be populated")
    duplicate_mask = result.duplicated(["cabinet", "report_id"], keep=False)
    if duplicate_mask.any():
        duplicate_keys = result.loc[duplicate_mask, ["cabinet", "report_id"]]
        raise ValueError(
            f"{REPORT_SHEET}: duplicate cabinet × reportId keys: "
            f"{duplicate_keys.to_dict(orient='records')}"
        )
    result["source_snapshot_ts"] = _snapshot_timestamp(workbook)
    return result[REPORT_COLUMNS].sort_values(
        ["date_from", "cabinet", "report_type", "report_id"]
    )


def read_finance_orders(workbook: Path, reports: pd.DataFrame) -> pd.DataFrame:
    source = pd.read_excel(workbook, sheet_name=ORDERS_SHEET)
    _assert_columns(source, ORDERS_REQUIRED_COLUMNS, sheet=ORDERS_SHEET)
    source = source.copy()
    source["cabinet"] = source["cabinet"].map(_clean_identifier)
    source["Заказы"] = pd.to_numeric(source["Заказы"], errors="coerce")
    source["Заказы, сумма"] = pd.to_numeric(source["Заказы, сумма"], errors="coerce")
    period = reports.groupby("cabinet", as_index=False).agg(
        date_from=("date_from", "min"), date_to=("date_to", "max")
    )
    orders = source.groupby("cabinet", as_index=False, dropna=False).agg(
        orders_qty=("Заказы", "sum"), orders_amount=("Заказы, сумма", "sum")
    ).merge(period, how="left", on="cabinet", validate="one_to_one")
    missing_period = orders["date_from"].isna() | orders["date_to"].isna()
    if missing_period.any():
        cabinets = sorted(orders.loc[missing_period, "cabinet"].unique())
        raise ValueError(f"{ORDERS_SHEET}: no report period found for cabinets: {cabinets}")
    orders["source_snapshot_ts"] = _snapshot_timestamp(workbook)
    return orders[ORDERS_COLUMNS].sort_values(["date_from", "cabinet"])


def prepare_finance_csv(workbook: Path, output_dir: Path) -> dict[str, Any]:
    workbook, output_dir = workbook.resolve(), output_dir.resolve()
    if not workbook.exists():
        raise FileNotFoundError(workbook)
    output_dir.mkdir(parents=True, exist_ok=True)
    reports = read_finance_reports(workbook)
    orders = read_finance_orders(workbook, reports)
    if reports.empty or orders.empty:
        raise ValueError("finance workbook produced an empty required export")
    reports.to_csv(
        output_dir / "finance_report_factoids.csv", index=False, encoding="utf-8",
        lineterminator="\n", na_rep="",
    )
    orders.to_csv(
        output_dir / "finance_orders_period.csv", index=False, encoding="utf-8",
        lineterminator="\n", na_rep="",
    )
    diagnostics = {
        "finance_workbook": str(workbook),
        "finance_workbook_mtime_utc": _snapshot_timestamp(workbook),
        "finance_report_rows": int(len(reports)),
        "finance_orders_rows": int(len(orders)),
        "finance_cabinets": sorted(reports["cabinet"].unique().tolist()),
        "finance_min_date": min(reports["date_from"]).isoformat(),
        "finance_max_date": max(reports["date_to"]).isoformat(),
    }
    (output_dir / "finance_sources.json").write_text(
        json.dumps(diagnostics, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return diagnostics


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Prepare strict BI CSV files from a WB finance workbook"
    )
    parser.add_argument("--workbook", type=Path, required=True)
    parser.add_argument(
        "--output-dir", type=Path,
        default=Path(__file__).resolve().parents[1] / "runtime",
    )
    args = parser.parse_args()
    result = prepare_finance_csv(args.workbook, args.output_dir)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
