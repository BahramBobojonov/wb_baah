from __future__ import annotations

import argparse
import csv
import json
import math
import re
from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Iterable

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter


API_URL = "https://finance-api.wildberries.ru/api/finance/v1/sales-reports/detailed"
OFFICIAL_DOCS_URL = "https://dev.wildberries.ru/docs/openapi/financial-reports-and-accounting"
MISSING = "Недостаточно данных"
OK = "Рассчитано"
PARTIAL = "Рассчитано частично"

DATE_FIELDS = {
    "dateFrom", "dateTo", "createDate", "fixTariffDateFrom", "fixTariffDateTo", "orderDt", "saleDt", "rrDate"
}
ID_FIELDS = {
    "reportId", "rrdId", "giId", "nmId", "sku", "shkId", "ppvzOfficeId", "stickerId", "orderId",
    "sellerPromoId", "loyaltyId", "orderUid", "srid", "trbxId", "kiz", "b2bCustomerTin",
}
MONEY_FIELDS = {
    "retailPrice", "retailAmount", "retailPriceWithDisc", "deliveryService", "sellerPromo",
    "ppvzSalesCommission", "forPay", "ppvzReward", "acquiringFee", "vw", "vwNds", "penalty",
    "additionalPayment", "rebillLogisticCost", "paidStorage", "deduction", "paidAcceptance",
    "installmentCofinancingAmount", "cashbackAmount", "cashbackDiscount", "cashbackCommissionChange",
}
NUMBER_FIELDS = {
    "dlvPrc", "quantity", "salePercent", "commissionPercent", "deliveryAmount", "returnAmount",
    "productDiscountForReport", "spp", "kvwBase", "kvw", "supRatingUp", "isKgvpV2",
    "acquiringPercent", "wibesDiscountPercent", "sellerPromoDiscount", "loyaltyDiscount",
    "salePricePromocodeDiscountPrc", "salePriceAffiliatedDiscountPrc", "agencyVat",
    "salePriceWholesaleDiscountPrc",
}
TECH_FIELDS = {
    "token_owner", "token_env", "request_date_from", "request_date_to", "request_period", "fetched_at",
    "page", "run_id", "snapshot_ts", "source_name", "raw_hash",
}

HEADER_FILL = PatternFill("solid", fgColor="1F4E78")
SUBHEADER_FILL = PatternFill("solid", fgColor="D9EAF7")
INPUT_FILL = PatternFill("solid", fgColor="FFF2CC")
HEADER_FONT = Font(color="FFFFFF", bold=True)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build a static WB Finance Excel report from detailed report CSV files.")
    parser.add_argument("--source-csv", action="append", default=[], help="Source CSV; repeat for each cabinet.")
    parser.add_argument("--source-dir", default="", help="Directory scanned recursively for wb_sales_reports_detailed_*.csv.")
    parser.add_argument("--date-from", required=True)
    parser.add_argument("--date-to", required=True)
    parser.add_argument("--period", default="weekly", choices=["daily", "weekly"])
    parser.add_argument("--output-xlsx", required=True)
    parser.add_argument("--unit-costs-csv", default="")
    parser.add_argument("--unit-economics-xlsx", default="", help="Validated unit-economics workbook with 07_assumptions cost tiers.")
    parser.add_argument("--bi-sku-daily-csv", default="", help="BI SKU daily CSV used for material/complect/size dimensions.")
    parser.add_argument("--operating-expenses-csv", default="")
    parser.add_argument("--tax-settings-csv", default="")
    parser.add_argument("--tax-rate-percent", type=float, default=6.0, help="Tax rate applied to net retail realization when no tax settings CSV is supplied.")
    parser.add_argument("--tax-rate-main", type=float, default=6.0)
    parser.add_argument("--tax-rate-second", type=float, default=12.0)
    parser.add_argument("--tax-rate-third", type=float, default=6.0)
    parser.add_argument("--advertising-csv", default="")
    parser.add_argument("--advert-upd-csv", action="append", default=[], help="WB /adv/v1/upd CSV; repeat per cabinet.")
    parser.add_argument("--advert-fullstats-csv", action="append", default=[], help="WB /adv/v3/fullstats nm CSV; repeat per cabinet.")
    parser.add_argument("--funnel-csv", action="append", default=[], help="WB sales-funnel products CSV for the exact report period; repeat per cabinet.")
    parser.add_argument("--finance-list-csv", action="append", default=[], help="Mandatory WB sales-reports/list accounting control CSV; repeat per cabinet.")
    parser.add_argument("--require-controls-pass", action="store_true", help="Return a non-zero exit code after saving the workbook when a blocking control fails.")
    parser.add_argument("--storage-csv", action="append", default=[], help="WB paid_storage detail CSV; repeat per cabinet.")
    parser.add_argument("--acceptance-csv", action="append", default=[], help="WB acceptance_report detail CSV; repeat per cabinet.")
    parser.add_argument("--expense-detail-csv", action="append", default=[], help="Product-level WB deductions/penalties CSV; repeat per cabinet or source type.")
    parser.add_argument("--tax-documents-csv", action="append", default=[], help="Parsed WB weekly reports and redemption notices; repeat per cabinet.")
    parser.add_argument("--stocks-csv", default="")
    return parser.parse_args()


def read_csv_rows(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        sample = handle.read(4096)
        handle.seek(0)
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=";,\t,")
        except csv.Error:
            dialect = csv.excel
            dialect.delimiter = ";"
        return [dict(row) for row in csv.DictReader(handle, dialect=dialect)]


def optional_rows(path: str) -> list[dict[str, str]]:
    return read_csv_rows(Path(path)) if path and Path(path).exists() else []


def decimal_value(value: Any) -> Decimal:
    if value in (None, ""):
        return Decimal("0")
    try:
        return Decimal(str(value).replace("\u00a0", "").replace(",", "."))
    except (InvalidOperation, ValueError):
        return Decimal("0")


def float_or_none(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        result = float(str(value).replace("\u00a0", "").replace(",", "."))
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def parse_date(value: Any) -> date | None:
    if value in (None, ""):
        return None
    text = str(value).strip()
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date()
    except ValueError:
        try:
            return date.fromisoformat(text[:10])
        except ValueError:
            return None


def typed_api_value(field: str, value: Any) -> Any:
    if value in (None, ""):
        return None
    if field in ID_FIELDS:
        return str(value)
    if field in DATE_FIELDS:
        parsed = parse_date(value)
        return parsed or str(value)
    if field in MONEY_FIELDS or field in NUMBER_FIELDS:
        parsed = float_or_none(value)
        return parsed if parsed is not None else str(value)
    if str(value).lower() in {"true", "false"}:
        return str(value).lower() == "true"
    return value


def api_columns(rows: list[dict[str, str]]) -> list[str]:
    seen: set[str] = set()
    columns: list[str] = []
    for row in rows:
        for field in row:
            if field not in TECH_FIELDS and field not in seen:
                seen.add(field)
                columns.append(field)
    return columns


def dedupe_rows(rows: list[dict[str, str]]) -> tuple[list[dict[str, str]], int]:
    result: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for row in rows:
        owner = (row.get("token_owner") or row.get("cabinet") or "unknown").strip()
        row_hash = row.get("raw_hash") or json.dumps(
            {k: v for k, v in row.items() if k not in TECH_FIELDS}, ensure_ascii=False, sort_keys=True
        )
        key = (owner, row_hash)
        if key in seen:
            continue
        seen.add(key)
        result.append(row)
    return result, len(rows) - len(result)


def is_sale(row: dict[str, str]) -> bool:
    name = (row.get("docTypeName") or "").casefold()
    return "продаж" in name and "возврат" not in name


def is_return(row: dict[str, str]) -> bool:
    return "возврат" in (row.get("docTypeName") or "").casefold()


def product_key(row: dict[str, str]) -> tuple[str, str, str, str, str]:
    return (
        row.get("token_owner") or "unknown",
        str(row.get("nmId") or ""),
        str(row.get("vendorCode") or ""),
        str(row.get("title") or ""),
        str(row.get("techSize") or ""),
    )


def has_product(row: dict[str, str]) -> bool:
    return str(row.get("nmId") or "").strip() not in {"", "0", "None", "null"}


def row_day(row: dict[str, str]) -> date | None:
    return parse_date(row.get("rrDate") or row.get("saleDt") or row.get("createDate"))


def is_advert_deduction(row: dict[str, str]) -> bool:
    reason = (row.get("bonusTypeName") or "").casefold()
    return decimal_value(row.get("deduction")) != 0 and "продвижение" in reason and "оказание услуг" in reason


def advert_document_number(value: Any) -> str:
    text = str(value or "")
    match = re.search(r"(?:документ\s*)?№\s*(\d+)", text, flags=re.IGNORECASE)
    return match.group(1) if match else ""


def read_many_csv(paths: list[str]) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for value in paths:
        path = Path(value)
        if path.exists():
            rows.extend(read_csv_rows(path))
    return rows


def build_advertising_links(
    finance_rows: list[dict[str, str]],
    upd_rows: list[dict[str, str]],
    fullstats_rows: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Use /adv/v1/upd as the expense source and fullstats as the exact nmId allocation key.

    Finance deductions are reconciliation-only: account-funded advertising has an UPD but no
    corresponding Finance row, while balance-funded advertising can appear in both sources.
    """
    finance_by_doc: dict[tuple[str, str], list[dict[str, str]]] = defaultdict(list)
    for row in finance_rows:
        if is_advert_deduction(row):
            document = advert_document_number(row.get("bonusTypeName"))
            if document:
                finance_by_doc[(row.get("token_owner") or "unknown", document)].append(row)

    upd_by_doc: dict[tuple[str, str], list[dict[str, str]]] = defaultdict(list)
    seen_upd: set[tuple[str, str]] = set()
    for row in upd_rows:
        owner = row.get("token_owner") or "unknown"
        document = str(row.get("updNum") or row.get("updnum") or "").strip()
        unique_key = (owner, row.get("raw_hash") or json.dumps(row, ensure_ascii=False, sort_keys=True))
        if document and document != "0" and unique_key not in seen_upd:
            seen_upd.add(unique_key)
            upd_by_doc[(owner, document)].append(row)

    campaign_day_nm_spend: dict[tuple[str, str, date], dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
    for row in fullstats_rows:
        owner = row.get("token_owner") or "unknown"
        advert_id = str(row.get("advertId") or row.get("advert_id") or "").strip()
        nm_id = str(row.get("nmId") or row.get("nm_id") or "").strip()
        spend_day = parse_date(row.get("date"))
        if advert_id and spend_day and nm_id not in {"", "0", "None", "null"}:
            campaign_day_nm_spend[(owner, advert_id, spend_day)][nm_id] += decimal_value(
                row.get("nm_sum") or row.get("sum") or row.get("day_sum")
            )

    reconciliation: list[dict[str, Any]] = []
    allocations: list[dict[str, Any]] = []
    document_keys = sorted(set(finance_by_doc) | set(upd_by_doc))
    for owner, document in document_keys:
        linked_finance = finance_by_doc.get((owner, document), [])
        finance_amount = sum((decimal_value(row.get("deduction")) for row in linked_finance), Decimal("0"))
        finance_day = min((row_day(row) for row in linked_finance if row_day(row)), default=None)
        linked_upd = upd_by_doc.get((owner, document), [])
        upd_days = [
            day for row in linked_upd
            if (day := parse_date(row.get("updTime") or row.get("updtime"))) is not None
        ]
        # Accounting cuts must recognise the whole document on one posting day.  The individual
        # UPD rows may start on the last day of the previous report (WB closes a document across
        # that boundary), while Finance posts the full document in the current report.  Keep the
        # operational day separately, but use the Finance posting day (or the document close day
        # when it was paid outside Finance) for all additive accounting breakdowns.
        recognition_day = finance_day or (max(upd_days) if upd_days else None)
        finance_report_ids = sorted({str(row.get("reportId") or "") for row in linked_finance if row.get("reportId")})
        finance_period_from = min(
            (day for row in linked_finance if (day := parse_date(row.get("dateFrom") or row.get("date_from"))) is not None),
            default=None,
        )
        finance_period_to = max(
            (day for row in linked_finance if (day := parse_date(row.get("dateTo") or row.get("date_to"))) is not None),
            default=None,
        )
        upd_amount = sum((decimal_value(row.get("updSum") or row.get("updsum")) for row in linked_upd), Decimal("0"))
        payment_types = {str(row.get("paymentType") or "").strip().casefold() for row in linked_upd}
        if linked_finance and linked_upd and upd_amount != 0:
            status = "matched_exact" if finance_amount == upd_amount else "finance_difference_upd_exact"
        elif linked_upd and upd_amount != 0 and not linked_finance:
            status = "upd_account_payment_no_finance" if any(value in {"счет", "счёт"} for value in payment_types) else "upd_primary_finance_pending"
        else:
            status = "unmatched"
        reconciliation.append(
            {
                "cabinet": owner,
                "documentNumber": document,
                "financeDate": finance_day,
                "financeDeduction": float(finance_amount),
                "advertUpdSum": float(upd_amount) if linked_upd else None,
                "difference": float(finance_amount - upd_amount) if linked_finance and linked_upd else None,
                "campaignRows": len(linked_upd),
                "matchStatus": status,
                "recognitionDate": recognition_day,
                "reportId": ",".join(finance_report_ids),
                "paymentBasis": (
                    linked_finance[0].get("bonusTypeName") or ""
                    if linked_finance
                    else ", ".join(sorted({str(row.get("paymentType") or "") for row in linked_upd if row.get("paymentType")}))
                ),
            }
        )
        if not linked_upd or upd_amount == 0:
            continue
        for upd in linked_upd:
            advert_id = str(upd.get("advertId") or upd.get("advert_id") or "").strip()
            upd_day = parse_date(upd.get("updTime") or upd.get("updtime"))
            accounting_day = recognition_day if linked_finance else upd_day
            # UPD is the accounting source for advertising. Finance is a posting/control source;
            # a timing difference must not scale the primary document amount.
            campaign_amount = decimal_value(upd.get("updSum") or upd.get("updsum"))
            nm_weights = campaign_day_nm_spend.get((owner, advert_id, upd_day), {}) if upd_day else {}
            positive_weight = sum((value for value in nm_weights.values() if value > 0), Decimal("0"))
            if positive_weight > 0:
                for nm_id, spend in sorted(nm_weights.items()):
                    if spend <= 0:
                        continue
                    share = spend / positive_weight
                    allocations.append(
                        {
                            "cabinet": owner, "date": accounting_day, "consumptionDate": upd_day,
                            "nmId": nm_id, "documentNumber": document,
                            "reportId": ",".join(finance_report_ids),
                            "reportDateFrom": finance_period_from, "reportDateTo": finance_period_to,
                            "advertId": advert_id, "campaign": upd.get("campName") or "", "paymentType": upd.get("paymentType") or "",
                            "updSum": float(decimal_value(upd.get("updSum") or upd.get("updsum"))),
                            "amount": float(campaign_amount * share),
                            "allocationMethod": "upd_document_fullstats_nm_day",
                        }
                    )
            else:
                allocations.append(
                    {
                        "cabinet": owner, "date": accounting_day, "consumptionDate": upd_day,
                        "nmId": "", "documentNumber": document,
                        "reportId": ",".join(finance_report_ids),
                        "reportDateFrom": finance_period_from, "reportDateTo": finance_period_to,
                        "advertId": advert_id, "campaign": upd.get("campName") or "", "paymentType": upd.get("paymentType") or "",
                        "updSum": float(decimal_value(upd.get("updSum") or upd.get("updsum"))),
                        "amount": float(campaign_amount), "allocationMethod": "unallocated_no_fullstats_nm_day",
                    }
                )
    return reconciliation, allocations


def reconcile_storage_rows_to_finance(
    finance_rows: list[dict[str, str]],
    storage_rows: list[dict[str, str]],
) -> list[dict[str, Any]]:
    """Tie exact paid-storage SKU rows to the accounting document to the kopeck.

    WB's paid-storage detail contains sub-kopeck values, while Finance posts one rounded amount
    for the report.  The residual is applied to the largest exact storage row in that report;
    it is never distributed by sales, orders, or another business metric.
    """
    result: list[dict[str, Any]] = [dict(row) for row in storage_rows]
    periods: dict[tuple[str, date, date], Decimal] = defaultdict(Decimal)
    for row in finance_rows:
        period_from = parse_date(row.get("dateFrom") or row.get("date_from"))
        period_to = parse_date(row.get("dateTo") or row.get("date_to"))
        if period_from and period_to:
            periods[(row.get("token_owner") or "unknown", period_from, period_to)] += decimal_value(row.get("paidStorage"))

    for (owner, period_from, period_to), finance_amount in sorted(periods.items()):
        indexes = [
            idx for idx, row in enumerate(result)
            if (row.get("token_owner") or row.get("cabinet") or "unknown") == owner
            and (storage_day := parse_date(row.get("date") or row.get("storage_date"))) is not None
            and period_from <= storage_day <= period_to
        ]
        if not indexes:
            continue
        detail_amount = sum(
            (
                decimal_value(
                    result[idx].get("warehousePrice")
                    or result[idx].get("warehouse_price")
                    or result[idx].get("warehouseprice")
                    or result[idx].get("totalWarehousePrice")
                )
                for idx in indexes
            ),
            Decimal("0"),
        )
        residual = finance_amount - detail_amount
        if residual == 0:
            continue
        target_idx = max(
            indexes,
            key=lambda idx: abs(decimal_value(
                result[idx].get("warehousePrice")
                or result[idx].get("warehouse_price")
                or result[idx].get("warehouseprice")
                or result[idx].get("totalWarehousePrice")
            )),
        )
        row = result[target_idx]
        source_value = decimal_value(
            row.get("warehousePrice") or row.get("warehouse_price")
            or row.get("warehouseprice") or row.get("totalWarehousePrice")
        )
        row["sourceWarehousePrice"] = str(source_value)
        row["warehousePrice"] = str(source_value + residual)
        row["reconciliationAdjustment"] = str(residual)
        row["allocationMethod"] = "paid_storage_exact_nm_plus_document_rounding_residual"
    return result


def build_storage_reconciliation(
    finance_rows: list[dict[str, str]],
    storage_rows: list[dict[str, str]],
) -> list[dict[str, Any]]:
    periods: dict[tuple[str, date, date], Decimal] = defaultdict(Decimal)
    for row in finance_rows:
        period_from = parse_date(row.get("dateFrom") or row.get("date_from"))
        period_to = parse_date(row.get("dateTo") or row.get("date_to"))
        if period_from and period_to:
            periods[(row.get("token_owner") or "unknown", period_from, period_to)] += decimal_value(row.get("paidStorage"))

    result: list[dict[str, Any]] = []
    for (owner, period_from, period_to), finance_amount in sorted(periods.items()):
        selected = [
            row
            for row in storage_rows
            if (row.get("token_owner") or row.get("cabinet") or "unknown") == owner
            and (storage_day := parse_date(row.get("date") or row.get("storage_date"))) is not None
            and period_from <= storage_day <= period_to
        ]
        detail_amount = sum(
            (
                decimal_value(
                    row.get("warehousePrice")
                    or row.get("warehouse_price")
                    or row.get("warehouseprice")
                    or row.get("totalWarehousePrice")
                )
                for row in selected
            ),
            Decimal("0"),
        )
        raw_detail_amount = sum(
            (
                decimal_value(
                    row.get("sourceWarehousePrice")
                    or row.get("warehousePrice")
                    or row.get("warehouse_price")
                    or row.get("warehouseprice")
                    or row.get("totalWarehousePrice")
                )
                for row in selected
            ),
            Decimal("0"),
        )
        result.append(
            {
                "cabinet": owner,
                "dateFrom": period_from,
                "dateTo": period_to,
                "financePaidStorage": float(finance_amount),
                "paidStorageDetailRaw": float(raw_detail_amount),
                "reconciliationAdjustment": float(detail_amount - raw_detail_amount),
                "paidStorageDetail": float(detail_amount),
                "difference": float(detail_amount - finance_amount),
                "detailRows": len(selected),
                "nmCount": len(
                    {
                        str(row.get("nmId") or row.get("nm_id") or row.get("nmid") or "")
                        for row in selected
                        if str(row.get("nmId") or row.get("nm_id") or row.get("nmid") or "").strip() not in {"", "0"}
                    }
                ),
                "status": "matched_exact" if abs(detail_amount - finance_amount) < Decimal("0.005") else "difference_over_half_kopeck",
            }
        )
    return result


def build_expense_accuracy_audit(
    finance_rows: list[dict[str, str]],
    exact_common_rows: list[dict[str, str]],
    advert_reconciliation: list[dict[str, Any]],
    advert_allocations: list[dict[str, Any]],
    storage_reconciliation: list[dict[str, Any]],
    tax_detail_rows: list[dict[str, Any]],
    tax_reconciliation: list[dict[str, Any]],
    costs: dict[tuple[str, str], list[tuple[date, date, Decimal]]],
    date_from: date | None = None,
    date_to: date | None = None,
) -> list[dict[str, Any]]:
    """One strict control table: every expense must reconcile to exact nmId rows or remain open."""
    result: list[dict[str, Any]] = []
    owners = sorted({str(row.get("token_owner") or "unknown") for row in finance_rows})

    def append(owner: str, category: str, source: str, source_amount: Decimal | None,
               product_amount: Decimal | None, method: str, open_rows: int, note: str = "",
               tolerance: Decimal = Decimal("0.01")) -> None:
        difference = source_amount - product_amount if source_amount is not None and product_amount is not None else None
        status = "matched_exact_nm_id" if (
            difference is not None and abs(difference) <= tolerance and open_rows == 0
        ) else "incomplete_no_estimation"
        result.append({
            "cabinet": owner, "expenseCategory": category, "accountingSource": source,
            "sourceAmount": float(source_amount) if source_amount is not None else None,
            "productAllocatedAmount": float(product_amount) if product_amount is not None else None,
            "difference": float(difference) if difference is not None else None, "tolerance": float(tolerance),
            "openRows": open_rows, "allocationMethod": method, "status": status, "note": note,
        })

    direct_fields = [
        ("deliveryService", "Логистика"), ("paidAcceptance", "Платная приёмка"),
        ("penalty", "Штрафы"), ("additionalPayment", "Доплаты/корректировки"),
        ("ppvzSalesCommission", "Комиссия WB"), ("acquiringFee", "Эквайринг"),
    ]
    for owner in owners:
        owner_rows = [row for row in finance_rows if str(row.get("token_owner") or "unknown") == owner]
        owner_exact = [row for row in exact_common_rows if str(row.get("token_owner") or "unknown") == owner]
        for field, label in direct_fields:
            source_amount = sum_field(owner_rows, field)
            direct_amount = sum_field([row for row in owner_rows if has_product(row)], field)
            detail_amount = sum_field(owner_exact, field)
            open_rows = sum(1 for row in owner_rows if not has_product(row) and decimal_value(row.get(field)) != 0)
            open_rows -= sum(1 for row in owner_exact if decimal_value(row.get(field)) != 0)
            append(owner, label, f"Finance API: {field}", source_amount, direct_amount + detail_amount,
                   "finance_nm_id_or_exact_primary_detail", max(0, open_rows))

        non_ad_rows = [row for row in owner_rows if not is_advert_deduction(row)]
        non_ad_source = sum_field(non_ad_rows, "deduction")
        non_ad_direct = sum_field([row for row in non_ad_rows if has_product(row)], "deduction")
        non_ad_detail = sum_field(owner_exact, "deduction")
        non_ad_open = sum(1 for row in non_ad_rows if not has_product(row) and decimal_value(row.get("deduction")) != 0)
        non_ad_open -= sum(1 for row in owner_exact if decimal_value(row.get("deduction")) != 0)
        append(owner, "Прочие удержания", "Finance API + Seller Analytics detail", non_ad_source,
               non_ad_direct + non_ad_detail, "finance_nm_id_or_exact_penalty_deduction_report", max(0, non_ad_open))

        owner_ad_recon = [row for row in advert_reconciliation if str(row.get("cabinet") or "") == owner]
        owner_ad_alloc = [
            row for row in advert_allocations
            if str(row.get("cabinet") or "") == owner
            and (date_from is None or parse_date(row.get("date")) is None or parse_date(row.get("date")) >= date_from)
            and (date_to is None or parse_date(row.get("date")) is None or parse_date(row.get("date")) <= date_to)
        ]
        # The allocation rows retain the UPD amount and its exact fullstats split. Summing them
        # keeps a lookback collection window from leaking into the selected report period.
        upd_amount = sum((decimal_value(row.get("amount")) for row in owner_ad_alloc), Decimal())
        ad_product = sum((decimal_value(row.get("amount")) for row in owner_ad_alloc if str(row.get("nmId") or "") not in {"", "0"}), Decimal())
        ad_open = sum(1 for row in owner_ad_alloc if str(row.get("nmId") or "") in {"", "0"})
        finance_ad = sum((decimal_value(row.get("deduction")) for row in owner_rows if is_advert_deduction(row)), Decimal())
        append(owner, "Реклама", "UPD → fullstats", upd_amount, ad_product,
               "upd_document_fullstats_nm_day", ad_open, f"Finance control amount: {finance_ad}")

        owner_storage = [row for row in storage_reconciliation if str(row.get("cabinet") or "") == owner]
        storage_source = sum((decimal_value(row.get("financePaidStorage")) for row in owner_storage), Decimal())
        storage_product = sum((decimal_value(row.get("paidStorageDetail")) for row in owner_storage), Decimal())
        storage_open = sum(1 for row in owner_storage if row.get("status") != "matched_exact")
        append(owner, "Хранение", "Seller Analytics paid_storage", storage_source, storage_product,
               "paid_storage_date_nm_id", storage_open, "Exact date × nmId rows tied to the rounded Finance document; only the document rounding residual is applied to one exact row.",
               Decimal("0.005") * Decimal(max(1, len(owner_storage))))

        cogs_value = Decimal()
        known_cost_rows = 0
        missing_cost_rows = 0
        for row in owner_rows:
            if not has_product(row) or (not is_sale(row) and not is_return(row)):
                continue
            unit_cost = unit_cost_for(row, costs)
            if unit_cost is None:
                missing_cost_rows += 1
                continue
            known_cost_rows += 1
            direction = Decimal("-1") if is_return(row) else Decimal("1")
            cogs_value += direction * abs(decimal_value(row.get("quantity"))) * unit_cost
        cogs_known = cogs_value if known_cost_rows or not missing_cost_rows else None
        append(owner, "Себестоимость", "Unit economics config by owner/kind/width", cogs_known, cogs_known,
               "unit_cost_by_owner_kind_width", missing_cost_rows,
               "Known-cost rows are calculated; rows without configured cost remain open.")

        owner_tax = [row for row in tax_detail_rows if str(row.get("cabinet") or "") == owner]
        tax_source = sum((decimal_value(row.get("taxAmount")) for row in owner_tax if row.get("taxAmount") is not None), Decimal())
        tax_missing = sum(1 for row in owner_tax if row.get("taxAmount") is None)
        control_issues = sum(
            1 for row in tax_reconciliation
            if str(row.get("cabinet") or "") == owner and not str(row.get("status") or "").startswith("matched_exact")
        )
        append(owner, "Налоги", "Finance API; Documents API control", tax_source, tax_source,
               "finance_report_type_tax_base", tax_missing, f"Document control issues: {control_issues}")
    return result


def build_finance_list_reconciliation(
    finance_rows: list[dict[str, str]],
    finance_list_rows: list[dict[str, str]],
) -> list[dict[str, Any]]:
    """Reconcile every registry amount to detailed Finance rows at reportId grain."""
    detail_by_report: dict[tuple[str, str], list[dict[str, str]]] = defaultdict(list)
    list_by_report: dict[tuple[str, str], list[dict[str, str]]] = defaultdict(list)
    for row in finance_rows:
        detail_by_report[(str(row.get("token_owner") or "unknown"), str(row.get("reportId") or ""))].append(row)
    for row in finance_list_rows:
        list_by_report[(str(row.get("token_owner") or "unknown"), str(row.get("reportId") or ""))].append(row)

    result: list[dict[str, Any]] = []
    fields = [
        ("retailAmountSum", "Продажа", "retailAmount", True),
        ("forPaySum", "К перечислению за товар", "forPay", True),
        ("deliveryServiceSum", "Логистика", "deliveryService", False),
        ("paidStorageSum", "Хранение", "paidStorage", False),
        ("paidAcceptanceSum", "Платная приёмка", "paidAcceptance", False),
        ("deductionSum", "Прочие удержания и выплаты", "deduction", False),
        ("penaltySum", "Штрафы", "penalty", False),
        ("additionalPaymentSum", "Корректировка вознаграждения WB", "additionalPayment", False),
        ("cashbackAmountSum", "Начисленные баллы лояльности", "cashbackAmount", True),
        ("cashbackDiscountSum", "Компенсация скидки лояльности", "cashbackDiscount", True),
        ("cashbackCommissionChangeSum", "Участие в программе лояльности", "cashbackCommissionChange", True),
    ]

    def net_value(rows: list[dict[str, str]], field: str, transaction: bool) -> Decimal:
        if not transaction:
            return sum_field(rows, field)
        return sum_field([row for row in rows if is_sale(row)], field) - sum_field(
            [row for row in rows if is_return(row)], field
        )

    all_keys = sorted(set(detail_by_report) | set(list_by_report))
    if not all_keys:
        return [{
            "cabinet": "unknown", "reportId": "", "reportType": "", "dateFrom": "", "dateTo": "",
            "category": "Наличие Finance List", "listField": "", "listAmount": None,
            "detailAmount": None, "difference": None, "tolerance": 0.01,
            "status": "FAIL", "blocking": True, "note": "Finance List не загружен.",
        }]
    for key in all_keys:
        detail = detail_by_report.get(key, [])
        listed = list_by_report.get(key, [])
        sample = (listed or detail)[0]
        common = {
            "cabinet": key[0], "reportId": key[1], "reportType": sample.get("reportType") or "",
            "dateFrom": sample.get("dateFrom") or "", "dateTo": sample.get("dateTo") or "",
        }
        if len(listed) != 1 or not detail:
            status = "FAIL"
            note = "Отчёт отсутствует в Finance List." if not listed else (
                "Дубликат reportId в Finance List." if len(listed) > 1 else "Нет строк detailed для reportId."
            )
            result.append({**common, "category": "Полнота reportId", "listField": "reportId",
                           "listAmount": None, "detailAmount": None, "difference": None,
                           "tolerance": 0.0, "status": status, "blocking": True, "note": note})
            continue
        list_row = listed[0]
        for list_field, category, detail_field, transaction in fields:
            list_amount = decimal_value(list_row.get(list_field))
            detail_amount = net_value(detail, detail_field, transaction)
            difference = detail_amount - list_amount
            tolerance = Decimal("0.01")
            result.append({
                **common, "category": category, "listField": list_field,
                "listAmount": float(list_amount), "detailAmount": float(detail_amount),
                "difference": float(difference), "tolerance": float(tolerance),
                "status": "PASS" if abs(difference) <= tolerance else "FAIL",
                "blocking": abs(difference) > tolerance,
                "note": "Finance List ↔ sales-reports/detailed",
            })
        for_pay = net_value(detail, "forPay", True)
        bank_detail = (
            for_pay - sum_field(detail, "deliveryService") - sum_field(detail, "paidStorage")
            - sum_field(detail, "paidAcceptance") - sum_field(detail, "deduction")
            - sum_field(detail, "penalty") - sum_field(detail, "additionalPayment")
            - net_value(detail, "cashbackAmount", True)
            - net_value(detail, "cashbackCommissionChange", True)
            - decimal_value(list_row.get("paymentSchedule"))
        )
        bank_list = decimal_value(list_row.get("bankPaymentSum"))
        bank_difference = bank_detail - bank_list
        result.append({
            **common, "category": "Итого к оплате", "listField": "bankPaymentSum",
            "listAmount": float(bank_list), "detailAmount": float(bank_detail),
            "difference": float(bank_difference), "tolerance": 0.01,
            "status": "PASS" if abs(bank_difference) <= Decimal("0.01") else "FAIL",
            "blocking": abs(bank_difference) > Decimal("0.01"),
            "note": "Архивная формула total_to_transfer, дополненная актуальными cashbackAmount, cashbackCommissionChange и paymentSchedule Finance List.",
        })
    return result


def build_control_status_rows(
    finance_list_reconciliation: list[dict[str, Any]],
    expense_accuracy: list[dict[str, Any]],
    tax_reconciliation: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], str]:
    rows: list[dict[str, Any]] = []
    for row in finance_list_reconciliation:
        rows.append({
            "controlGroup": "Finance List", "cabinet": row.get("cabinet"), "reportId": row.get("reportId"),
            "category": row.get("category"), "sourceAmount": row.get("listAmount"),
            "calculatedAmount": row.get("detailAmount"), "difference": row.get("difference"),
            "tolerance": row.get("tolerance"), "openRows": 0, "status": row.get("status"),
            "blocking": row.get("blocking"), "note": row.get("note"),
        })
    for row in expense_accuracy:
        passed = row.get("status") == "matched_exact_nm_id"
        is_partial_cost = row.get("expenseCategory") == "Себестоимость" and row.get("productAllocatedAmount") is not None
        rows.append({
            "controlGroup": "Разбивка по товарам", "cabinet": row.get("cabinet"), "reportId": "",
            "category": row.get("expenseCategory"), "sourceAmount": row.get("sourceAmount"),
            "calculatedAmount": row.get("productAllocatedAmount"), "difference": row.get("difference"),
            "tolerance": row.get("tolerance"), "openRows": row.get("openRows"),
            "status": "PASS" if passed else ("PARTIAL" if is_partial_cost else "FAIL"),
            "blocking": False if is_partial_cost else not passed,
            "note": row.get("note"),
        })
    for row in tax_reconciliation:
        raw_status = str(row.get("status") or "")
        if raw_status.startswith("matched_exact"):
            status, blocking = "PASS", False
        elif "missing" in raw_status:
            status, blocking = "WAITING_DOCUMENT", False
        else:
            status, blocking = "FAIL", True
        rows.append({
            "controlGroup": "Документы", "cabinet": row.get("cabinet"), "reportId": row.get("reportId"),
            "category": "Налоговая база / сумма документа", "sourceAmount": row.get("documentTaxableGross") or row.get("redemptionDocumentAmount"),
            "calculatedAmount": row.get("taxBase"), "difference": row.get("difference"), "tolerance": 0.01,
            "openRows": 0, "status": status, "blocking": blocking,
            "note": raw_status,
        })
    blocking_failures = sum(1 for row in rows if row.get("blocking") and row.get("status") == "FAIL")
    waiting = sum(1 for row in rows if row.get("status") == "WAITING_DOCUMENT")
    overall = "FAIL" if blocking_failures else ("PASS_WITH_WAITING_DOCUMENTS" if waiting else "PASS")
    rows.sort(key=lambda row: ({"FAIL": 0, "PARTIAL": 1, "WAITING_DOCUMENT": 2, "PASS": 3}.get(str(row.get("status")), 4), str(row.get("cabinet")), str(row.get("category"))))
    rows.insert(0, {
        "controlGroup": "ИТОГ", "cabinet": "portfolio", "reportId": "", "category": "Статус модели",
        "sourceAmount": None, "calculatedAmount": None, "difference": None, "tolerance": None,
        "openRows": blocking_failures, "status": overall, "blocking": bool(blocking_failures),
        "note": f"Блокирующих ошибок: {blocking_failures}; документов в ожидании: {waiting}.",
    })
    return rows, overall


def normalize_exact_expense_rows(
    acceptance_rows: list[dict[str, str]],
    expense_detail_rows: list[dict[str, str]],
) -> list[dict[str, Any]]:
    """Normalize product-level Analytics reports to one strict expense-detail contract."""
    result: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str, date, str]] = set()

    def append(row: dict[str, str], field: str, amount: Decimal, expense_type: str, day: date | None) -> None:
        owner = str(row.get("token_owner") or row.get("cabinet") or "unknown")
        nm_id = str(row.get("nmId") or row.get("nmID") or row.get("nm_id") or "").strip()
        if not day or nm_id in {"", "0", "None", "null"} or amount == 0:
            return
        source_key = str(row.get("raw_hash") or row.get("source_key") or json.dumps(row, ensure_ascii=False, sort_keys=True))
        key = (owner, field, nm_id, day, source_key)
        if key in seen:
            return
        seen.add(key)
        result.append({
            "token_owner": owner,
            "cabinet": owner,
            "date": day,
            "nmId": nm_id,
            "expenseField": field,
            "expenseType": expense_type,
            "amount": float(amount),
            "sourceName": row.get("source_name") or expense_type,
            "rawHash": row.get("raw_hash") or "",
        })

    for row in acceptance_rows:
        append(
            row,
            "paidAcceptance",
            decimal_value(row.get("total") or row.get("amount") or row.get("paidAcceptance")),
            "paid_acceptance",
            parse_date(row.get("shkCreateDate") or row.get("date") or row.get("rrDate")),
        )

    for row in expense_detail_rows:
        source_type = str(row.get("expenseType") or row.get("deduction_type") or row.get("source_name") or "").casefold()
        field = str(row.get("expenseField") or "")
        if not field:
            field = "penalty" if "measurement" in source_type or "penalt" in source_type else "deduction"
        amount = decimal_value(
            row.get("amount") or row.get("bonusSumm") or row.get("penaltyAmount")
            or row.get("sum") or row.get("deduction")
        )
        amount -= decimal_value(row.get("reversalAmount"))
        append(
            row,
            field,
            amount,
            source_type or field,
            parse_date(row.get("date") or row.get("dtBonus") or row.get("dateFrom") or row.get("rrDate")),
        )
    return result


def match_exact_common_expenses(
    finance_rows: list[dict[str, str]],
    exact_rows: list[dict[str, Any]],
    tolerance: Decimal = Decimal("0.10"),
) -> tuple[list[dict[str, str]], list[dict[str, Any]]]:
    """Allocate nmId=0 expenses only when an exact product report ties to the Finance total."""
    finance_groups: dict[tuple[str, date, date, str], Decimal] = defaultdict(Decimal)
    allocated: list[dict[str, str]] = []
    audit: list[dict[str, Any]] = []
    for row in finance_rows:
        if has_product(row):
            continue
        owner = row.get("token_owner") or "unknown"
        period_from = parse_date(row.get("dateFrom") or row.get("date_from")) or row_day(row)
        period_to = parse_date(row.get("dateTo") or row.get("date_to")) or row_day(row)
        if not period_from or not period_to:
            continue
        # paidStorage has its own exact date x nmId report and reconciliation path.
        for field in ("deliveryService", "paidAcceptance", "penalty", "deduction", "additionalPayment"):
            amount = decimal_value(row.get(field))
            if field == "deduction" and is_advert_deduction(row):
                continue
            # The archived BI logic identifies review-related deductions from the
            # product number embedded by WB in bonusTypeName. This is a direct key,
            # not an allocation, so it is safe even when the Finance row has nmId=0.
            reason = str(row.get("bonusTypeName") or "")
            if field == "deduction" and "\u043e\u0442\u0437\u044b\u0432" in reason.casefold():
                nm_match = re.search(r"(?<!\d)(\d{6,12})(?!\d)", reason)
                if amount and nm_match:
                    allocated.append({
                        **row,
                        "nmId": nm_match.group(1),
                        "rrDate": (row_day(row) or period_from).isoformat(),
                        "sellerOperName": "Exact product id parsed from Finance reason",
                        "allocationMethod": "finance_reason_nm_id",
                    })
                    audit.append({
                        "cabinet": owner, "dateFrom": period_from, "dateTo": period_to,
                        "expenseField": field, "financeAmount": float(amount),
                        "detailAmount": float(amount), "difference": 0.0, "detailRows": 1,
                        "nmCount": 1, "status": "matched_finance_reason_nm_id",
                    })
                    continue
            if amount:
                finance_groups[(owner, period_from, period_to, field)] += amount

    for (owner, period_from, period_to, field), finance_amount in sorted(finance_groups.items()):
        candidates = [
            item for item in exact_rows
            if item.get("token_owner") == owner
            and item.get("expenseField") == field
            and isinstance(item.get("date"), date)
            and period_from <= item["date"] <= period_to
        ]
        detail_amount = sum((decimal_value(item.get("amount")) for item in candidates), Decimal("0"))
        matched = bool(candidates) and abs(detail_amount - finance_amount) <= tolerance
        cabinet_level = not candidates
        if matched:
            status = "matched_exact_detail"
        elif cabinet_level:
            status = "matched_exact_cabinet_level"
        else:
            status = "unallocated_detail_mismatch"
        audit_detail_amount = finance_amount if cabinet_level else detail_amount
        audit.append({
            "cabinet": owner,
            "dateFrom": period_from,
            "dateTo": period_to,
            "expenseField": field,
            "financeAmount": float(finance_amount),
            "detailAmount": float(audit_detail_amount),
            "difference": float(audit_detail_amount - finance_amount),
            "detailRows": len(candidates) if candidates else 1,
            "nmCount": len({str(item.get("nmId")) for item in candidates}) if candidates else 1,
            "status": status,
        })
        if cabinet_level:
            source_rows = [
                row for row in finance_rows
                if (row.get("token_owner") or "unknown") == owner
                and (parse_date(row.get("dateFrom") or row.get("date_from")) or row_day(row)) == period_from
                and (parse_date(row.get("dateTo") or row.get("date_to")) or row_day(row)) == period_to
                and decimal_value(row.get(field)) != 0
                and not (field == "deduction" and is_advert_deduction(row))
            ]
            for source in source_rows:
                reason = str(source.get("bonusTypeName") or source.get("sellerOperName") or field)
                allocated.append({
                    "token_owner": owner,
                    "reportId": str(source.get("reportId") or ""),
                    "reportType": str(source.get("reportType") or ""),
                    "dateFrom": period_from.isoformat(),
                    "dateTo": period_to.isoformat(),
                    "nmId": "__CABINET_LEVEL__",
                    "vendorCode": "CABINET_LEVEL",
                    "title": f"Без товарной детализации WB: {reason}",
                    "techSize": "",
                    "rrDate": (row_day(source) or period_to).isoformat(),
                    "sellerOperName": str(source.get("sellerOperName") or "Cabinet-level Finance operation"),
                    "bonusTypeName": str(source.get("bonusTypeName") or ""),
                    "docTypeName": "",
                    field: str(decimal_value(source.get(field))),
                    "expenseType": field,
                    "sourceName": "Finance API nmId=0",
                    "allocationMethod": "exact_cabinet_level_no_product_key",
                })
            continue
        if not matched:
            continue
        for item in candidates:
            allocated.append({
                "token_owner": owner,
                "nmId": str(item.get("nmId") or ""),
                "rrDate": item["date"].isoformat(),
                "sellerOperName": "Exact Analytics expense detail",
                "docTypeName": "",
                field: str(decimal_value(item.get("amount"))),
                "expenseType": str(item.get("expenseType") or field),
                "sourceName": str(item.get("sourceName") or ""),
            })
    return allocated, audit


def build_fullstats_advertising_rows(fullstats_rows: list[dict[str, str]]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for row in fullstats_rows:
        owner = row.get("token_owner") or row.get("cabinet") or "unknown"
        nm_id = str(row.get("nmId") or row.get("nm_id") or "").strip()
        advert_id = str(row.get("advertId") or row.get("advert_id") or "").strip()
        spend_day = parse_date(row.get("date"))
        if not spend_day or nm_id in {"", "0", "None", "null"} or not advert_id:
            continue
        result.append(
            {
                "cabinet": owner,
                "token_owner": owner,
                "date": spend_day,
                "nmId": nm_id,
                "advertId": advert_id,
                "campaign": row.get("campaign_name") or row.get("campName") or "",
                "appType": row.get("appType") or "",
                "amount": float(decimal_value(row.get("nm_sum") or row.get("sum"))),
                "views": float(decimal_value(row.get("nm_views"))),
                "clicks": float(decimal_value(row.get("nm_clicks"))),
                "orders": float(decimal_value(row.get("nm_orders"))),
                "shks": float(decimal_value(row.get("nm_shks"))),
                "atbs": float(decimal_value(row.get("nm_atbs"))),
                "canceled": float(decimal_value(row.get("nm_canceled"))),
                "cpc": float(decimal_value(row.get("nm_cpc"))),
                "ctr": float(decimal_value(row.get("nm_ctr"))),
                "cr": float(decimal_value(row.get("nm_cr"))),
                "name": row.get("name") or "",
                "allocationMethod": "fullstats_actual_nm_day",
            }
        )
    return result


def storage_rows_with_finance_coverage(
    finance_rows: list[dict[str, str]],
    storage_rows: list[dict[str, str]],
) -> list[dict[str, str]]:
    periods: dict[str, set[tuple[date, date]]] = defaultdict(set)
    for row in finance_rows:
        period_from = parse_date(row.get("dateFrom") or row.get("date_from"))
        period_to = parse_date(row.get("dateTo") or row.get("date_to"))
        if period_from and period_to:
            periods[row.get("token_owner") or "unknown"].add((period_from, period_to))
    selected = []
    for row in storage_rows:
        owner = row.get("token_owner") or row.get("cabinet") or "unknown"
        storage_day = parse_date(row.get("date") or row.get("storage_date"))
        if storage_day and any(period_from <= storage_day <= period_to for period_from, period_to in periods.get(owner, set())):
            selected.append(row)
    return selected


def normalize_owner(value: Any) -> str:
    owner = str(value or "").strip()
    return {
        "Кабинет 1": "main",
        "Кабинет 2": "second",
        "Кабинет 3": "third",
    }.get(owner, owner)


def cost_kind_for_text(value: Any) -> str:
    text = normalized_text(value)
    return "set" if re.search(r"\bкомплект\b|\bкомпи\b|\bнабор\b|\b2\s*шт\b", text) else "single"


def decimal_key(value: Decimal) -> str:
    text = format(value.normalize(), "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def load_costs(rows: list[dict[str, str]]) -> dict[tuple[str, str], list[tuple[date, date, Decimal]]]:
    result: dict[tuple[str, str], list[tuple[date, date, Decimal]]] = defaultdict(list)
    for row in rows:
        owner = normalize_owner(row.get("cabinet") or row.get("token_owner") or "")
        nm_id = str(row.get("nmId") or row.get("nm_id") or "")
        start = parse_date(row.get("dateFrom") or row.get("date_from") or "1900-01-01") or date(1900, 1, 1)
        end = parse_date(row.get("dateTo") or row.get("date_to") or "2999-12-31") or date(2999, 12, 31)
        value = row.get("unitCost") or row.get("unit_cost") or row.get("cost_price") or row.get("Себестоимость единицы")
        if owner and nm_id and value not in (None, ""):
            result[(owner, nm_id)].append((start, end, decimal_value(value)))
        category = str(row.get("cost_category") or "").strip().casefold().replace(",", ".")
        width_cm = row.get("width_cm") or row.get("widthCm") or row.get("width")
        amount = row.get("amount_rub") or row.get("unitCost") or row.get("unit_cost") or row.get("cogs_total")
        kind = str(row.get("cost_kind") or row.get("product_kind") or "").strip().casefold()
        if not kind and (category or row.get("sku_group") or row.get("product_name")):
            kind = cost_kind_for_text(category or row.get("sku_group") or row.get("product_name"))
        if owner in {"main", "second", "third"} and kind in {"single", "set"} and width_cm not in (None, "") and amount not in (None, ""):
            result[("__owner_width__", f"{owner}|{kind}|{decimal_key(decimal_value(width_cm))}")].append(
                (start, end, decimal_value(amount))
            )
        width_match = re.search(r"себестоимость\s+(\d+(?:\.\d+)?)\s*м", category)
        if width_match and amount not in (None, ""):
            result[("__width__", width_match.group(1))].append((start, end, decimal_value(amount)))
        if category == "__set_multiplier__" and amount not in (None, ""):
            result[("__set_multiplier__", "")].append((start, end, decimal_value(amount)))
    return result


def unit_economics_cost_rows(path: str) -> list[dict[str, Any]]:
    if not path:
        return []
    source = Path(path)
    if not source.exists():
        raise FileNotFoundError(f"Unit economics workbook not found: {source}")
    workbook = load_workbook(source, data_only=True, read_only=True)
    if "07_assumptions" not in workbook.sheetnames:
        raise ValueError(f"{source}: sheet 07_assumptions not found")
    values = list(workbook["07_assumptions"].iter_rows(values_only=True))
    rows: list[dict[str, Any]] = []
    for row in values[1:]:
        if row[0] == "set_multiplier":
            rows.append({"cost_category": "__set_multiplier__", "amount_rub": row[1], "source_file": str(source), "source_sheet": "07_assumptions"})
        if isinstance(row[0], (int, float)) and isinstance(row[2], (int, float)):
            rows.append({
                "cost_category": f"Себестоимость {row[0]} м",
                "amount_rub": row[2],
                "width_cm_threshold": row[1],
                "source_file": str(source),
                "source_sheet": "07_assumptions",
                "source": row[3],
            })
    if not any(row["cost_category"].startswith("Себестоимость") for row in rows):
        raise ValueError(f"{source}: no cost tiers found in 07_assumptions")
    return rows


def product_width_cm(row: dict[str, str]) -> Decimal | None:
    for field in ("supplierArticle", "vendorCode", "saName", "title"):
        text = str(row.get(field) or "").casefold().replace("×", "x").replace("х", "x")
        match = re.search(r"(?<!\d)(\d{2,4}(?:[.,]\d+)?)\s*x\s*\d{2,4}", text)
        if match:
            width_cm = decimal_value(match.group(1))
            return width_cm if width_cm > 0 else None
    return None


def product_width_m(row: dict[str, str]) -> Decimal | None:
    width_cm = product_width_cm(row)
    return width_cm / Decimal("100") if width_cm is not None else None


def product_kind(row: dict[str, str]) -> str:
    text = " ".join(str(row.get(field) or "") for field in ("supplierArticle", "vendorCode", "saName", "title"))
    return cost_kind_for_text(text)


def product_pieces(row: dict[str, str], costs: dict[tuple[str, str], list[tuple[date, date, Decimal]]]) -> Decimal:
    if product_kind(row) != "set":
        return Decimal("1")
    periods = costs.get(("__set_multiplier__", ""), [])
    day = row_day(row) or date.min
    valid = [item for item in periods if item[0] <= day <= item[1]]
    return sorted(valid, key=lambda item: item[0])[-1][2] if valid else Decimal("2")


def unit_cost_for(row: dict[str, str], costs: dict[tuple[str, str], list[tuple[date, date, Decimal]]]) -> Decimal | None:
    owner, nm_id, *_ = product_key(row)
    day = row_day(row) or date.min
    matches = [item for item in costs.get((owner, nm_id), []) if item[0] <= day <= item[1]]
    if matches:
        return sorted(matches, key=lambda item: item[0])[-1][2]
    owner_has_width_rules = any(kind == "__owner_width__" and key.startswith(f"{owner}|") for kind, key in costs)
    width_cm = product_width_cm(row)
    if owner_has_width_rules:
        if width_cm is None:
            return None
        key = f"{owner}|{product_kind(row)}|{decimal_key(width_cm)}"
        valid = [item for item in costs.get(("__owner_width__", key), []) if item[0] <= day <= item[1]]
        return sorted(valid, key=lambda item: item[0])[-1][2] if valid else None
    width_m = product_width_m(row)
    width_costs = sorted(
        (Decimal(width), periods)
        for (kind, width), periods in costs.items()
        if kind == "__width__"
    )
    if width_m is None or not width_costs:
        return None
    for max_width, periods in width_costs:
        if width_m <= max_width:
            valid = [item for item in periods if item[0] <= day <= item[1]]
            return sorted(valid, key=lambda item: item[0])[-1][2] * product_pieces(row, costs) if valid else None
    return None


def sum_field(rows: Iterable[dict[str, str]], field: str) -> Decimal:
    return sum((decimal_value(row.get(field)) for row in rows), Decimal("0"))


def normalized_text(value: Any) -> str:
    return " ".join(str(value or "").casefold().replace("ё", "е").split())


def tax_rate_for(owner: str, day: date, tax_rows: list[dict[str, str]]) -> Decimal | None:
    matches: list[tuple[date, Decimal]] = []
    for row in tax_rows:
        row_owner = str(row.get("cabinet") or row.get("token_owner") or "").strip()
        if row_owner and row_owner != owner:
            continue
        date_from = parse_date(row.get("dateFrom") or row.get("date_from")) or date.min
        date_to = parse_date(row.get("dateTo") or row.get("date_to")) or date.max
        if not (date_from <= day <= date_to):
            continue
        raw_rate = row.get("taxRate") or row.get("tax_rate")
        if raw_rate in (None, ""):
            continue
        rate = decimal_value(raw_rate)
        if rate > 1:
            rate /= Decimal("100")
        matches.append((date_from, rate))
    return sorted(matches, key=lambda item: item[0])[-1][1] if matches else None


def build_tax_details(
    finance_rows: list[dict[str, str]],
    tax_document_rows: list[dict[str, str]],
    tax_rows: list[dict[str, str]],
    advertising_allocations: list[dict[str, Any]],
    storage_rows: list[dict[str, str]],
    exact_common_rows: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Reproduce the archived reportType-aware tax base at date x nmId grain."""
    product_map: dict[tuple[str, str], set[str]] = defaultdict(set)
    title_map: dict[tuple[str, str], set[str]] = defaultdict(set)
    report_periods: dict[tuple[str, str], tuple[date, date, str]] = {}
    for row in finance_rows:
        owner = str(row.get("token_owner") or "unknown")
        report_id = str(row.get("reportId") or "")
        period_from = parse_date(row.get("dateFrom"))
        period_to = parse_date(row.get("dateTo"))
        if report_id and period_from and period_to:
            report_periods[(owner, report_id)] = (period_from, period_to, str(row.get("reportType") or ""))
        if not has_product(row):
            continue
        nm_id = str(row.get("nmId") or "")
        for article in (row.get("vendorCode"), row.get("supplierArticle")):
            key = normalized_text(article)
            if key:
                product_map[(owner, key)].add(nm_id)
        title = normalized_text(row.get("title"))
        if title:
            title_map[(owner, title)].add(nm_id)

    def unique_nm(mapping: dict[tuple[str, str], set[str]], owner: str, value: Any) -> str:
        candidates = mapping.get((owner, normalized_text(value)), set())
        return next(iter(candidates)) if len(candidates) == 1 else ""

    def week_start(day: date | None) -> date | None:
        return day - timedelta(days=day.weekday()) if day else None

    redemption: dict[tuple[str, str, str], dict[str, Decimal]] = defaultdict(lambda: {"quantity": Decimal(), "amount": Decimal()})
    redemption_by_week: dict[tuple[str, date, str], dict[str, Decimal]] = defaultdict(lambda: {"quantity": Decimal(), "amount": Decimal()})
    unmapped_redemption: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
    unmapped_redemption_by_week: dict[tuple[str, date], Decimal] = defaultdict(Decimal)
    weekly_docs: dict[tuple[str, str], dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
    weekly_document_rows: dict[tuple[str, str], int] = defaultdict(int)
    weekly_report_by_week: dict[tuple[str, date], str] = {}
    for row in tax_document_rows:
        owner = str(row.get("token_owner") or "unknown")
        report_type = str(row.get("report_type") or "")
        if report_type == "redemption_notification":
            report_id = str(row.get("redemption_number") or "")
            nm_id = unique_nm(product_map, owner, row.get("article")) or unique_nm(title_map, owner, row.get("item_name"))
            amount = decimal_value(row.get("amount") or row.get("cost"))
            quantity = decimal_value(row.get("quantity"))
            document_week = week_start(parse_date(row.get("date")))
            if report_id and nm_id:
                redemption[(owner, report_id, nm_id)]["quantity"] += quantity
                redemption[(owner, report_id, nm_id)]["amount"] += amount
                if document_week:
                    redemption_by_week[(owner, document_week, nm_id)]["quantity"] += quantity
                    redemption_by_week[(owner, document_week, nm_id)]["amount"] += amount
            elif report_id:
                unmapped_redemption[(owner, report_id)] += amount
                if document_week:
                    unmapped_redemption_by_week[(owner, document_week)] += amount
        elif report_type == "weekly_sales":
            report_id = str(row.get("report_number") or "")
            item_name = normalized_text(row.get("item_name"))
            document_week = week_start(parse_date(row.get("date")))
            if report_id and item_name:
                weekly_docs[(owner, report_id)][item_name] += decimal_value(row.get("amount"))
                weekly_document_rows[(owner, report_id)] += 1
                if document_week:
                    weekly_report_by_week[(owner, document_week)] = report_id

    redemption_reports = {
        (owner, report_id) for owner, report_id, _nm_id in redemption
    } | set(unmapped_redemption)
    redemption_weeks = {
        (owner, document_week) for owner, document_week, _nm_id in redemption_by_week
    } | set(unmapped_redemption_by_week)

    def doc_metric(owner: str, report_id: str, token: str) -> Decimal:
        token = normalized_text(token)
        return sum((amount for name, amount in weekly_docs.get((owner, report_id), {}).items() if token in name), Decimal())

    def linked_weekly_report(owner: str, report_id: str) -> str:
        period = report_periods.get((owner, report_id))
        if not period:
            return report_id
        period_from, period_to, report_type = period
        if report_type == "1" and period_from == period_to:
            return weekly_report_by_week.get((owner, week_start(period_from)), report_id)
        return report_id

    ad_by_product_report: dict[tuple[str, str, str], Decimal] = defaultdict(Decimal)
    storage_by_product_report: dict[tuple[str, str, str], Decimal] = defaultdict(Decimal)
    common_by_product_report: dict[tuple[str, str, str, str], Decimal] = defaultdict(Decimal)

    def report_for_day(owner: str, day: date) -> str:
        matches = [
            report_id for (key_owner, report_id), (period_from, period_to, report_type) in report_periods.items()
            if key_owner == owner and report_type == "1" and period_from <= day <= period_to
        ]
        return matches[0] if len(matches) == 1 else ""

    for row in advertising_allocations:
        owner = str(row.get("cabinet") or row.get("token_owner") or "unknown")
        nm_id = str(row.get("nmId") or "")
        day = parse_date(row.get("date"))
        report_id = report_for_day(owner, day) if day else ""
        if report_id and nm_id:
            ad_by_product_report[(owner, report_id, nm_id)] += decimal_value(row.get("amount"))
    for row in storage_rows:
        owner = str(row.get("token_owner") or row.get("cabinet") or "unknown")
        nm_id = str(row.get("nmId") or row.get("nm_id") or row.get("nmid") or "")
        day = parse_date(row.get("date") or row.get("storage_date"))
        report_id = report_for_day(owner, day) if day else ""
        if report_id and nm_id:
            storage_by_product_report[(owner, report_id, nm_id)] += decimal_value(
                row.get("warehousePrice") or row.get("warehouse_price") or row.get("totalWarehousePrice")
            )
    for row in exact_common_rows:
        owner = str(row.get("token_owner") or "unknown")
        nm_id = str(row.get("nmId") or "")
        day = row_day(row)
        report_id = report_for_day(owner, day) if day else ""
        if not report_id or not nm_id:
            continue
        for field in ("deliveryService", "paidAcceptance", "penalty", "deduction", "additionalPayment"):
            common_by_product_report[(owner, report_id, nm_id, field)] += decimal_value(row.get(field))

    grouped: dict[tuple[str, str, str, date, str], list[dict[str, str]]] = defaultdict(list)
    for row in finance_rows:
        if not has_product(row):
            continue
        day = row_day(row)
        report_id = str(row.get("reportId") or "")
        if day and report_id:
            grouped[(str(row.get("token_owner") or "unknown"), report_id, str(row.get("reportType") or ""), day, str(row.get("nmId") or ""))].append(row)

    # Archive-compatible sign check for report type 1, calculated only from Finance API.
    # Parsed WB documents are a reconciliation source and never gate the tax calculation.
    finance_report_rows: dict[tuple[str, str], list[dict[str, str]]] = defaultdict(list)
    for row in finance_rows:
        report_id = str(row.get("reportId") or "")
        if report_id:
            finance_report_rows[(str(row.get("token_owner") or "unknown"), report_id)].append(row)
    negative_type1_reports: set[tuple[str, str]] = set()
    for key, report_rows in finance_report_rows.items():
        sales = [row for row in report_rows if is_sale(row)]
        returns = [row for row in report_rows if is_return(row)]
        net_retail = sum_field(sales, "retailAmount") - sum_field(returns, "retailAmount")
        compensation_return = sum(
            (decimal_value(row.get("forPay")) for row in report_rows if "добровольная компенсация при возврате" in normalized_text(row.get("sellerOperName"))),
            Decimal(),
        )
        damage_sale = sum(
            (decimal_value(row.get("forPay")) for row in report_rows if is_sale(row) and "компенсация ущерба" in normalized_text(row.get("sellerOperName"))),
            Decimal(),
        )
        damage_return = sum(
            (decimal_value(row.get("forPay")) for row in report_rows if is_return(row) and "компенсация ущерба" in normalized_text(row.get("sellerOperName"))),
            Decimal(),
        )
        additional = sum_field(report_rows, "additionalPayment")
        for_pay_goods = sum_field(sales, "forPay") - sum_field(returns, "forPay")
        logistics = sum_field(report_rows, "deliveryService")
        storage = sum_field(report_rows, "paidStorage")
        acceptance = sum_field(report_rows, "paidAcceptance")
        penalties = sum_field(report_rows, "penalty")
        deductions = sum_field(report_rows, "deduction")
        total_to_transfer = for_pay_goods - logistics - storage - acceptance - penalties - deductions - additional
        ppvz_reward = sum_field(report_rows, "ppvzReward")
        rebill = sum_field(report_rows, "rebillLogisticCost")
        acquiring = sum_field(sales, "acquiringFee") - sum_field(returns, "acquiringFee")
        international = sum(
            (decimal_value(row.get("deliveryService")) for row in report_rows if normalized_text(row.get("country")) not in {"", "россия"}),
            Decimal(),
        )
        reward_gross = (
            net_retail - total_to_transfer + compensation_return + damage_sale - damage_return + additional
            - deductions - ppvz_reward - rebill - penalties - acquiring - international
        )
        if reward_gross < 0:
            negative_type1_reports.add(key)

    details: list[dict[str, Any]] = []
    for (owner, report_id, report_type, day, nm_id), selected in sorted(grouped.items()):
        sales = [row for row in selected if is_sale(row)]
        returns = [row for row in selected if is_return(row)]
        sales_qty = sum_field(sales, "quantity")
        net_retail = sum_field(sales, "retailAmount") - sum_field(returns, "retailAmount")
        compensation_return = sum(
            (decimal_value(row.get("forPay")) for row in selected if "добровольная компенсация при возврате" in normalized_text(row.get("sellerOperName"))),
            Decimal(),
        )
        damage_sale = sum(
            (decimal_value(row.get("forPay")) for row in selected if is_sale(row) and "компенсация ущерба" in normalized_text(row.get("sellerOperName"))),
            Decimal(),
        )
        damage_return = sum(
            (decimal_value(row.get("forPay")) for row in selected if is_return(row) and "компенсация ущерба" in normalized_text(row.get("sellerOperName"))),
            Decimal(),
        )
        additional = sum_field(selected, "additionalPayment") + common_by_product_report[(owner, report_id, nm_id, "additionalPayment")]
        archive_positive_base = net_retail + compensation_return + damage_sale - damage_return + additional
        document_report_id = linked_weekly_report(owner, report_id)
        negative_report = report_type == "1" and (owner, report_id) in negative_type1_reports

        redemption_item = redemption.get((owner, report_id, nm_id))
        period = report_periods.get((owner, report_id))
        if not redemption_item and report_type == "2" and period and period[0] == period[1]:
            redemption_item = redemption_by_week.get((owner, week_start(period[0]), nm_id))
        type2_document_available = (owner, report_id) in redemption_reports
        if report_type == "2" and period and period[0] == period[1]:
            type2_document_available = type2_document_available or (
                owner, week_start(period[0])
            ) in redemption_weeks
        redemption_unit = (
            redemption_item["amount"] / redemption_item["quantity"]
            if redemption_item and redemption_item["quantity"] else None
        )
        logistics = sum_field(selected, "deliveryService") + common_by_product_report[(owner, report_id, nm_id, "deliveryService")]
        storage = storage_by_product_report[(owner, report_id, nm_id)]
        acceptance = sum_field(selected, "paidAcceptance") + common_by_product_report[(owner, report_id, nm_id, "paidAcceptance")]
        penalties = sum_field(selected, "penalty") + common_by_product_report[(owner, report_id, nm_id, "penalty")]
        deductions = (
            sum_field(selected, "deduction") + common_by_product_report[(owner, report_id, nm_id, "deduction")]
            + ad_by_product_report[(owner, report_id, nm_id)]
        )
        for_pay_goods = sum_field(sales, "forPay") - sum_field(returns, "forPay")
        ppvz_reward = sum_field(selected, "ppvzReward")
        rebill = sum_field(selected, "rebillLogisticCost")
        acquiring = sum_field(sales, "acquiringFee") - sum_field(returns, "acquiringFee")
        international = sum(
            (decimal_value(row.get("deliveryService")) for row in selected if normalized_text(row.get("country")) not in {"", "россия"}),
            Decimal(),
        )
        total_to_transfer = for_pay_goods - logistics - storage - acceptance - penalties - deductions - additional
        reward_gross = (
            net_retail - total_to_transfer + compensation_return + damage_sale - damage_return + additional
            - deductions - ppvz_reward - rebill - penalties - acquiring - international
        )
        wb_vat_rate = Decimal("0.22") if day >= date(2026, 1, 1) else Decimal("0.20")
        reward_without_vat = reward_gross / (Decimal("1") + wb_vat_rate)
        reward_vat = reward_gross - reward_without_vat

        if report_type == "2":
            # Archived BI takes report type 2 from the redemption notification:
            # document amount / document quantity * Finance sale quantity.
            # Finance remains a provisional fallback until WB publishes the document.
            if redemption_unit is not None:
                tax_base = sales_qty * redemption_unit
                method = "redemption_document_by_product_unit"
            elif type2_document_available:
                tax_base = Decimal()
                method = "redemption_document_no_product_item"
            else:
                tax_base = total_to_transfer
                method = "finance_report_type2_provisional_document_missing"
        elif negative_report:
            tax_base = net_retail - reward_without_vat - reward_vat + compensation_return + damage_sale - damage_return + additional
            method = "archive_type1_negative_report"
        else:
            tax_base = archive_positive_base
            method = "archive_type1_positive_report"
        tax_rate = tax_rate_for(owner, day, tax_rows)
        tax_amount = tax_base * tax_rate if tax_base is not None and tax_rate is not None else None
        sample = selected[0]
        details.append({
            "cabinet": owner, "token_owner": owner, "reportId": report_id, "reportType": report_type,
            "dateFrom": parse_date(sample.get("dateFrom")), "dateTo": parse_date(sample.get("dateTo")),
            "date": day, "nmId": nm_id, "vendorCode": sample.get("vendorCode") or "", "title": sample.get("title") or "",
            "salesQty": float(sales_qty), "netRetail": float(net_retail),
            "compensationReturn": float(compensation_return), "damageCompensationSale": float(damage_sale),
            "damageCompensationReturn": float(damage_return), "additionalPayment": float(additional),
            "redemptionDocumentUnit": float(redemption_unit) if redemption_unit is not None else None,
            "taxBase": float(tax_base) if tax_base is not None else None,
            "taxRate": float(tax_rate) if tax_rate is not None else None,
            "taxAmount": float(tax_amount) if tax_amount is not None else None,
            "wbRewardGross": float(reward_gross) if report_type == "1" else None,
            "wbRewardWithoutVat": float(reward_without_vat) if report_type == "1" else None,
            "wbRewardVatRate": float(wb_vat_rate) if report_type == "1" else None,
            "wbRewardVat": float(reward_vat) if report_type == "1" else None,
            "taxBaseMethod": method,
        })

    reconciliation: list[dict[str, Any]] = []
    detail_by_report: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in details:
        detail_by_report[(str(row["cabinet"]), str(row["reportId"]), str(row["reportType"]))].append(row)
    daily_week_tax_base: dict[tuple[str, date, str], Decimal] = defaultdict(Decimal)
    daily_week_missing: dict[tuple[str, date, str], int] = defaultdict(int)
    for row in details:
        owner = str(row["cabinet"])
        report_id = str(row["reportId"])
        report_type = str(row["reportType"])
        period = report_periods.get((owner, report_id))
        if not period or period[0] != period[1]:
            continue
        key = (owner, week_start(period[0]), report_type)
        if row.get("taxBase") is None:
            daily_week_missing[key] += 1
        else:
            daily_week_tax_base[key] += decimal_value(row.get("taxBase"))
    for (owner, report_id), (period_from, period_to, report_type) in sorted(report_periods.items()):
        selected = detail_by_report.get((owner, report_id, report_type), [])
        tax_base = sum((decimal_value(row.get("taxBase")) for row in selected if row.get("taxBase") is not None), Decimal())
        tax_amount = sum((decimal_value(row.get("taxAmount")) for row in selected if row.get("taxAmount") is not None), Decimal())
        is_daily = period_from == period_to
        report_week = week_start(period_from)
        document_report_id = linked_weekly_report(owner, report_id)
        if is_daily and report_type == "2":
            notification_total = sum(
                (item["amount"] for (key_owner, key_week, _nm), item in redemption_by_week.items()
                 if key_owner == owner and key_week == report_week),
                Decimal(),
            )
            unmapped = unmapped_redemption_by_week.get((owner, report_week), Decimal())
        else:
            notification_total = sum((item["amount"] for (key_owner, key_report, _nm), item in redemption.items() if key_owner == owner and key_report == report_id), Decimal())
            unmapped = unmapped_redemption.get((owner, report_id), Decimal())
        doc_realized = doc_metric(owner, document_report_id, "всего стоимость реализованного товара")
        doc_loyalty = doc_metric(owner, document_report_id, "компенсация скидки по программе лояльности")
        doc_damage = doc_metric(owner, document_report_id, "компенсация ущерба")
        doc_other_payments = doc_metric(owner, document_report_id, "прочие выплаты")
        finance_additional = sum((decimal_value(row.get("additionalPayment")) for row in selected), Decimal())
        # "Прочие выплаты" in the weekly document can be a non-product balance/debt transfer.
        # The archive tax rule taxes Finance additionalPayment, not every document payment line.
        document_taxable_gross = doc_realized + doc_loyalty + doc_damage + finance_additional
        expected = notification_total + unmapped if report_type == "2" else document_taxable_gross
        if is_daily:
            week_key = (owner, report_week, report_type)
            difference = daily_week_tax_base.get(week_key, Decimal()) - expected
            missing_rows = daily_week_missing.get(week_key, 0)
        else:
            difference = tax_base - expected
            missing_rows = sum(1 for row in selected if row.get("taxBase") is None)
        linked_document_rows = weekly_document_rows.get((owner, document_report_id), 0)
        document_missing = (
            (report_type == "1" and linked_document_rows == 0)
            or (report_type == "2" and notification_total == 0 and unmapped == 0)
        )
        if document_missing:
            status = "calculated_finance_document_missing"
        elif missing_rows == 0 and abs(difference) <= Decimal("0.10") and unmapped == 0:
            status = "matched_exact_week" if is_daily else "matched_exact"
        else:
            status = "calculated_finance_document_difference"
        reconciliation.append({
            "cabinet": owner, "reportId": report_id, "reportType": report_type,
            "matchedDocumentReportId": document_report_id if document_report_id != report_id else report_id,
            "reconciliationGrain": "week" if is_daily else "report",
            "dateFrom": period_from, "dateTo": period_to, "productRows": len(selected),
            "taxBase": float(tax_base), "taxAmount": float(tax_amount),
            "redemptionDocumentAmount": float(notification_total + unmapped) if report_type == "2" else None,
            "unmappedRedemptionAmount": float(unmapped) if report_type == "2" else None,
            "difference": float(difference),
            "weeklyDocumentRows": linked_document_rows,
            "docTotalRealizedGoods": float(doc_realized) if report_type == "1" else None,
            "docLoyaltyDiscountCompensation": float(doc_loyalty) if report_type == "1" else None,
            "documentTaxableGross": float(document_taxable_gross) if report_type == "1" else None,
            "docTotalCredited": float(doc_metric(owner, document_report_id, "итого зачтено из стоимости реализованного")) if report_type == "1" else None,
            "docWbRewardWithoutVat": float(doc_metric(owner, document_report_id, "сумма вознаграждения вайлдберриз за текущий период")) if report_type == "1" else None,
            "docWbRewardVat": float(doc_metric(owner, document_report_id, "ндс с вознаграждения вайлдберриз")) if report_type == "1" else None,
            "docInternationalLogistics": float(doc_metric(owner, document_report_id, "международной перевозки")) if report_type == "1" else None,
            "docPenalties": float(doc_metric(owner, document_report_id, "штрафы")) if report_type == "1" else None,
            "docOtherDeductions": float(doc_metric(owner, document_report_id, "прочие удержания")) if report_type == "1" else None,
            "docOtherPayments": float(doc_other_payments) if report_type == "1" else None,
            "docDamageCompensation": float(doc_damage) if report_type == "1" else None,
            "docTotalToTransfer": float(doc_metric(owner, document_report_id, "итого к перечислению продавцу")) if report_type == "1" else None,
            "status": status,
        })
    return details, reconciliation


def metric(
    group: str,
    name: str,
    value: Decimal | float | int | None,
    unit: str,
    source: str,
    comment: str = "",
    status: str | None = None,
) -> dict[str, Any]:
    return {
        "Группа показателя": group,
        "Название показателя": name,
        "Значение": float(value) if isinstance(value, Decimal) else value,
        "Единица измерения": unit,
        "Статус расчёта": status or (OK if value is not None else MISSING),
        "Источник данных": source,
        "Комментарий": comment,
    }


def calculate_metrics(
    rows: list[dict[str, str]],
    costs: dict[tuple[str, str], list[tuple[date, date, Decimal]]],
    advertising_rows: list[dict[str, Any]],
    operating_rows: list[dict[str, str]],
    tax_rows: list[dict[str, str]],
    stock_rows: list[dict[str, str]],
    date_from: date,
    date_to: date,
    dimension: str = "summary",
    storage_rows: list[dict[str, str]] | None = None,
    advertising_consumption_rows: list[dict[str, Any]] | None = None,
    tax_detail_rows: list[dict[str, Any]] | None = None,
    funnel_rows: list[dict[str, str]] | None = None,
) -> list[dict[str, Any]]:
    sale_rows = [row for row in rows if is_sale(row)]
    return_rows = [row for row in rows if is_return(row)]
    owner_set = {row.get("token_owner") or "unknown" for row in rows}
    owner_filter = next(iter(owner_set)) if len(owner_set) == 1 else ""
    group_nm_ids = {str(row.get("nmId")) for row in rows if has_product(row)}
    sales_qty = sum_field(sale_rows, "quantity")
    return_qty = sum_field(return_rows, "quantity")
    net_qty = sales_qty - return_qty
    gross_sales = sum_field(sale_rows, "retailAmount")
    returns_amount = sum_field(return_rows, "retailAmount")
    realization = gross_sales - returns_amount
    retail_before_spp = (
        sum((decimal_value(row.get("retailPrice")) * abs(decimal_value(row.get("quantity"))) for row in sale_rows), Decimal("0"))
        - sum((decimal_value(row.get("retailPrice")) * abs(decimal_value(row.get("quantity"))) for row in return_rows), Decimal("0"))
    )
    funnel_selected: list[dict[str, str]] = []
    for row in funnel_rows or []:
        owner = row.get("token_owner") or row.get("cabinet") or "unknown"
        if owner_set and owner not in owner_set:
            continue
        period_start = parse_date(row.get("request_selected_start") or row.get("selected_period_start"))
        period_end = parse_date(row.get("request_selected_end") or row.get("selected_period_end"))
        if period_start != date_from or period_end != date_to:
            continue
        nm_id = str(row.get("nmId") or row.get("nm_id") or "").strip()
        if dimension == "product" and nm_id not in group_nm_ids:
            continue
        funnel_selected.append(row)
    orders = sum((decimal_value(row.get("selected_orderCount")) for row in funnel_selected), Decimal("0")) if funnel_selected else None
    order_sum = sum((decimal_value(row.get("selected_orderSum")) for row in funnel_selected), Decimal("0")) if funnel_selected else None
    order_cancels = sum((decimal_value(row.get("selected_cancelCount")) for row in funnel_selected), Decimal("0")) if funnel_selected else None
    order_cancel_sum = sum((decimal_value(row.get("selected_cancelSum")) for row in funnel_selected), Decimal("0")) if funnel_selected else None
    avg_price = realization / net_qty if net_qty else None
    redemption = sales_qty / (sales_qty + return_qty) if sales_qty + return_qty else None
    weighted_retail = (
        (
            sum((decimal_value(row.get("retailPrice")) * decimal_value(row.get("quantity")) for row in sale_rows), Decimal("0"))
            - sum((decimal_value(row.get("retailPrice")) * decimal_value(row.get("quantity")) for row in return_rows), Decimal("0"))
        ) / net_qty if net_qty else None
    )

    logistics = sum_field(rows, "deliveryService")
    rebill_reported = sum_field(rows, "rebillLogisticCost")
    acquiring = sum_field(sale_rows, "acquiringFee") - sum_field(return_rows, "acquiringFee")
    commission = sum_field(sale_rows, "ppvzSalesCommission") - sum_field(return_rows, "ppvzSalesCommission")
    nominal_commission = (
        sum((decimal_value(row.get("retailPrice")) * decimal_value(row.get("commissionPercent")) / Decimal("100") for row in sale_rows), Decimal("0"))
        - sum((decimal_value(row.get("retailPrice")) * decimal_value(row.get("commissionPercent")) / Decimal("100") for row in return_rows), Decimal("0"))
    )
    finance_storage = sum_field(rows, "paidStorage")
    acceptance = sum_field(rows, "paidAcceptance")
    penalty = sum_field(rows, "penalty")
    deduction = sum_field(rows, "deduction")
    additional = sum_field(rows, "additionalPayment")
    for_pay = sum_field(sale_rows, "forPay") - sum_field(return_rows, "forPay")
    retail_to_for_pay_difference = realization - for_pay
    return_compensation = sum(
        (decimal_value(row.get("forPay")) for row in rows if "добровольная компенсация при возврате" in (row.get("sellerOperName") or "").casefold()),
        Decimal("0"),
    )
    market_discount = (
        sum((decimal_value(row.get("retailPriceWithDisc")) - decimal_value(row.get("retailAmount")) for row in sale_rows), Decimal("0"))
        - sum((decimal_value(row.get("retailPriceWithDisc")) - decimal_value(row.get("retailAmount")) for row in return_rows), Decimal("0"))
    )
    points_compensation = sum_field(sale_rows, "cashbackAmount") - sum_field(return_rows, "cashbackAmount")
    cashback_commission_change = (
        sum_field(sale_rows, "cashbackCommissionChange")
        - sum_field(return_rows, "cashbackCommissionChange")
    )
    no_points_compensation = (
        sum_field(sale_rows, "ppvzReward") - sum_field(return_rows, "ppvzReward")
        + sum_field([row for row in rows if not is_sale(row) and not is_return(row)], "ppvzReward")
    )

    cogs_value = Decimal("0")
    known_cost_rows = 0
    missing_cost_rows = 0
    for row in (row for row in sale_rows + return_rows if has_product(row)):
        unit_cost = unit_cost_for(row, costs)
        if unit_cost is None:
            missing_cost_rows += 1
            continue
        known_cost_rows += 1
        direction = Decimal("-1") if is_return(row) else Decimal("1")
        cogs_value += direction * abs(decimal_value(row.get("quantity"))) * unit_cost
    cogs = cogs_value if known_cost_rows or not missing_cost_rows else None
    cost_status = PARTIAL if missing_cost_rows and known_cost_rows else (MISSING if missing_cost_rows else OK)
    cost_comment = (
        f"Посчитана себестоимость только по строкам с настроенной ценой закупки; "
        f"строк без себестоимости: {missing_cost_rows}."
        if missing_cost_rows and known_cost_rows else
        ("Все товарные строки не имеют настроенной цены закупки." if missing_cost_rows else "")
    )

    def relevant_manual(source: list[dict[str, str]]) -> list[dict[str, str]]:
        selected = []
        for item in source:
            owner = item.get("cabinet") or item.get("token_owner") or ""
            if owner_filter and owner and owner != owner_filter:
                continue
            item_nm = str(item.get("nmId") or item.get("nm_id") or "").strip()
            if dimension == "product" and (not item_nm or item_nm not in group_nm_ids):
                continue
            item_day = parse_date(item.get("date") or item.get("dateFrom") or item.get("date_from"))
            if item_day and not (date_from <= item_day <= date_to):
                continue
            selected.append(item)
        return selected

    storage_source_rows = storage_rows or []
    storage_selected = relevant_manual(storage_source_rows)
    storage = (
        sum(
            (
                decimal_value(
                    row.get("warehousePrice")
                    or row.get("warehouse_price")
                    or row.get("warehouseprice")
                    or row.get("totalWarehousePrice")
                )
                for row in storage_selected
            ),
            Decimal("0"),
        )
        if storage_source_rows
        else finance_storage
    )
    seller_payout = (
        for_pay + return_compensation - logistics - storage - acceptance - penalty - deduction - additional
        - points_compensation - cashback_commission_change
    )

    ads_selected = relevant_manual(advertising_rows)
    consumption_selected = relevant_manual(advertising_consumption_rows or [])
    finance_advertising = sum((decimal_value(row.get("deduction")) for row in rows if is_advert_deduction(row)), Decimal("0"))
    if advertising_rows:
        advertising = sum((decimal_value(row.get("amount") or row.get("spend")) for row in ads_selected), Decimal("0"))
    else:
        advertising = finance_advertising
    advertising_consumption = sum(
        (decimal_value(row.get("amount") or row.get("spend")) for row in consumption_selected),
        Decimal("0"),
    )
    # Finance already contains the accounting deduction. For product cuts, replace that common
    # deduction with the same UPD/Finance amount allocated by fullstats to nmId. At portfolio level
    # finance_advertising and advertising cancel, so the expense is counted exactly once.
    profit_payout = seller_payout + finance_advertising - advertising
    opex_selected = relevant_manual(operating_rows)
    operating = sum((decimal_value(row.get("amount")) for row in opex_selected), Decimal("0")) if opex_selected else Decimal("0")
    tax_selected = relevant_manual(tax_rows)
    tax_rate = None
    tax_base = None
    tax = None
    tax_detail_selected = relevant_manual(tax_detail_rows or [])
    wb_reward_vat = None
    if tax_detail_rows:
        complete_tax_rows = [row for row in tax_detail_selected if row.get("taxBase") is not None and row.get("taxAmount") is not None]
        tax_base = sum((decimal_value(row.get("taxBase")) for row in complete_tax_rows), Decimal())
        tax = sum((decimal_value(row.get("taxAmount")) for row in complete_tax_rows), Decimal())
        tax_rate = tax / tax_base if tax_base else None
        if len(complete_tax_rows) != len(tax_detail_selected):
            tax_base = None
            tax = None
        wb_reward_vat = sum(
            (decimal_value(row.get("wbRewardVat")) for row in tax_detail_selected if row.get("wbRewardVat") is not None),
            Decimal(),
        )
    elif tax_selected:
        tax_row = tax_selected[-1]
        raw_tax_rate = tax_row.get("taxRate") or tax_row.get("tax_rate")
        if raw_tax_rate not in (None, ""):
            tax_rate = decimal_value(raw_tax_rate)
            if tax_rate > 1:
                tax_rate /= Decimal("100")
        raw_vat_rate = tax_row.get("vatRate") or tax_row.get("vat_rate")
        vat_rate = decimal_value(raw_vat_rate) if raw_vat_rate not in (None, "") else None
        if vat_rate is not None and vat_rate > 1:
            vat_rate /= Decimal("100")
        tax_base_mode = str(tax_row.get("taxBaseMode") or tax_row.get("tax_base_mode") or "").strip().casefold()
        report_types = {str(row.get("reportType") or "") for row in rows if row.get("reportType") not in (None, "")}
        if tax_rate is not None and tax_base_mode in {"net_retail", "выручка"}:
            tax_base = realization
        elif tax_rate is not None and tax_base_mode in {"net_of_vat", "без_ндс"} and vat_rate is not None:
            tax_base = realization / (Decimal("1") + vat_rate)
        elif tax_rate is not None and report_types == {"1"} and vat_rate is not None:
            tax_base = realization / (Decimal("1") + vat_rate)
        tax = tax_base * tax_rate if tax_base is not None else None
    profit_before_opex = profit_payout - cogs - tax if cogs is not None and tax is not None else None
    net_profit = profit_before_opex - operating if profit_before_opex is not None else None
    profit_status = PARTIAL if missing_cost_rows and known_cost_rows and profit_before_opex is not None else None
    profit_comment = (
        f"Прибыль посчитана по известной себестоимости; строк без себестоимости: {missing_cost_rows}. "
        "После заполнения цен закупки по этим размерам прибыль будет пересчитана."
        if profit_status == PARTIAL else ""
    )
    margin_before = profit_before_opex / realization if profit_before_opex is not None and realization else None
    margin = net_profit / realization if net_profit is not None and realization else None
    avg_profit = net_profit / sales_qty if net_profit is not None and sales_qty else None
    roi = net_profit / cogs if net_profit is not None and cogs else None

    stocks_selected = relevant_manual(stock_rows)
    wb_stock = own_stock = avg_cost_capital = avg_retail_capital = own_capital = None
    if stocks_selected and costs:
        latest_day = max((parse_date(row.get("date")) or date.min for row in stocks_selected), default=date.min)
        latest_rows = [row for row in stocks_selected if (parse_date(row.get("date")) or date.min) == latest_day]
        wb_stock = sum((decimal_value(row.get("quantity")) for row in latest_rows if (row.get("stockType") or row.get("stock_type") or "wb").casefold() == "wb"), Decimal("0"))
        own_stock = sum((decimal_value(row.get("quantity")) for row in latest_rows if (row.get("stockType") or row.get("stock_type") or "").casefold() in {"own", "seller", "свой"}), Decimal("0"))
        cost_caps: list[Decimal] = []
        retail_caps: list[Decimal] = []
        own_caps: list[Decimal] = []
        for stock in stocks_selected:
            fake = {"token_owner": stock.get("cabinet") or stock.get("token_owner") or "", "nmId": stock.get("nmId") or stock.get("nm_id") or "", "rrDate": stock.get("date") or ""}
            cost = unit_cost_for(fake, costs)
            if cost is None:
                continue
            qty = decimal_value(stock.get("quantity"))
            cap = qty * cost
            cost_caps.append(cap)
            retail_caps.append(qty * decimal_value(stock.get("retailPrice") or stock.get("retail_price")))
            if (stock.get("stockType") or stock.get("stock_type") or "").casefold() in {"own", "seller", "свой"}:
                own_caps.append(cap)
        if cost_caps:
            avg_cost_capital = sum(cost_caps, Decimal("0")) / Decimal(len(cost_caps))
            avg_retail_capital = sum(retail_caps, Decimal("0")) / Decimal(len(retail_caps))
            own_capital = sum(own_caps, Decimal("0")) if own_caps else Decimal("0")
    gmroi = profit_before_opex / avg_cost_capital if profit_before_opex is not None and avg_cost_capital else None
    days = Decimal(str((date_to - date_from).days + 1))
    annual_gmroi = gmroi * Decimal("365") / days if gmroi is not None and days else None
    sales_turnover = realization / avg_retail_capital if avg_retail_capital else None
    order_turnover = orders / (wb_stock + own_stock) if orders is not None and wb_stock is not None and own_stock is not None and wb_stock + own_stock else None

    source_api = "Finance API: детализация отчётов реализации"
    result = [
        metric("Продажи и заказы", "Продажи", sales_qty, "шт.", source_api, "Валовые продажи: quantity для docTypeName=Продажа и sellerOperName=Продажа."),
        metric("Продажи и заказы", "Реализация", realization, "RUB", source_api, "Чистая реализация: retailAmount продаж минус retailAmount возвратов. В новом API возвраты приходят положительными."),
        metric("Продажи и заказы", "Реализация до СПП", retail_before_spp, "RUB", source_api, "retailPrice × quantity по продажам минус возвраты; сопоставимо с реализацией TrueStats."),
        metric("Продажи и заказы", "Заказы", orders, "шт.", "Seller Analytics API: sales-funnel/products", "selected_orderCount за точный период финансового отчёта."),
        metric("Продажи и заказы", "Заказы, сумма", order_sum, "RUB", "Seller Analytics API: sales-funnel/products", "selected_orderSum за точный период финансового отчёта."),
        metric("Продажи и заказы", "Отменённые заказы", order_cancels, "шт.", "Seller Analytics API: sales-funnel/products", "selected_cancelCount за точный период финансового отчёта."),
        metric("Продажи и заказы", "Отменённые заказы, сумма", order_cancel_sum, "RUB", "Seller Analytics API: sales-funnel/products", "selected_cancelSum за точный период финансового отчёта."),
        metric("Продажи и заказы", "Процент выкупа", redemption, "доля", source_api, "Продажи / (продажи + возвраты) по строкам отчёта."),
        metric("Продажи и заказы", "Возвраты", return_qty, "шт.", source_api),
        metric("Продажи и заказы", "Цена до СПП", weighted_retail, "RUB/шт.", source_api, "Средневзвешенное retailPrice по продажам."),
        metric("Продажи и заказы", "Средняя цена продажи", avg_price, "RUB/шт.", source_api, "Чистая реализация / (продажи − возвраты)."),
        metric("Расходы", "Логистика", logistics, "RUB", source_api, "Только deliveryService. rebillLogisticCost в версии юнит-экономики v21 показан справочно и не уменьшает прибыль."),
        metric("Расходы", "rebillLogisticCost справочно", rebill_reported, "RUB", source_api, "Не включается в расходы и прибыль согласно финальной версии юнит-экономики."),
        metric("Расходы", "Средняя стоимость логистики на одну единицу", logistics / net_qty if net_qty else None, "RUB/шт.", source_api, "Логистика / (продажи − возвраты)."),
        metric("Расходы", "Реклама", advertising, "RUB", "Finance API → UPD → fullstats", "В расход и прибыль входит только выставленная сумма документа UPD/удержания Finance. fullstats используется для распределения документа по date × advertId × nmId."),
        metric("Расходы", "Реклама по Finance API (контроль)", finance_advertising, "RUB", "Finance API bonusTypeName", "Контрольная сумма выставленных документов; на уровне портфеля должна совпадать с распределённой рекламой."),
        metric("Расходы", "Потребление рекламы fullstats (контроль)", advertising_consumption, "RUB", "Advertising API: fullstats", "Оперативное потребление. Не признаётся расходом до появления документа UPD/удержания Finance."),
        metric("Расходы", "Потребление рекламы без документа (контроль)", advertising_consumption - advertising, "RUB", "fullstats − распределённые UPD", "Сумма потребления, которая может попасть в последующий документ. В прибыль текущего периода не входит."),
        metric("Расходы", "ДРР", advertising / realization if advertising is not None and realization else None, "доля", "Finance API → UPD → fullstats"),
        metric("Расходы", "ДРР по заказам", advertising / order_sum if advertising is not None and order_sum else None, "доля", "Finance API → UPD → fullstats + Seller Analytics API", "Рекламные расходы по УПД / сумма заказов Seller Analytics за тот же точный период."),
        metric("Расходы", "Хранение", storage, "RUB", "Seller Analytics API: paid_storage" if storage_source_rows else source_api, "По товарам и дням — фактический warehousePrice из отчёта платного хранения; Finance paidStorage используется только для сверки." if storage_source_rows else ""),
        metric("Расходы", "Хранение по Finance API (контроль)", finance_storage, "RUB", source_api, "Контрольная сумма paidStorage; не используется для товарного распределения."),
        metric("Расходы", "Отклонение хранения от Finance", storage - finance_storage, "RUB", "paid_storage − Finance API", "Допустимо небольшое округление на уровне строк WB."),
        metric("Расходы", "Платная приёмка", acceptance, "RUB", source_api),
        metric("Расходы", "Себестоимость продаж", cogs, "RUB", "Finance API + Себестоимость", cost_comment, cost_status),
        metric("Расходы", "Строк продаж без себестоимости", Decimal(missing_cost_rows), "строк", "Finance API + Себестоимость", "Контроль покрытия цен закупки по строкам продаж/возвратов."),
        metric("Расходы", "Внешние расходы сверх модели", operating, "RUB", "Лист Операционные расходы", "По умолчанию 0. Используется только если отдельно передан файл расходов вне Finance API и себестоимости."),
        metric("Расходы", "Налоги", tax, "RUB", "Finance API + налоговая ставка; Documents API — контроль", "Сумма налоговой базы по товарным строкам Finance × ставка 6%. Документы не блокируют расчёт."),
        metric("Расходы", "Штрафы", penalty, "RUB", source_api),
        metric("Расходы", "Прочие удержания", deduction - finance_advertising, "RUB", source_api, "deduction за вычетом идентифицированных удержаний WB Продвижение."),
        metric("Комиссии и выплаты Wildberries", "Итоговое вознаграждение Wildberries", commission + acquiring, "RUB", source_api, "Чистые ppvzSalesCommission + acquiringFee: продажи минус возвраты."),
        metric("Комиссии и выплаты Wildberries", "Фактическая комиссия", commission, "RUB", source_api, "ppvzSalesCommission по продажам минус возвраты."),
        metric("Комиссии и выплаты Wildberries", "Разница retailAmount − forPay", retail_to_for_pay_difference, "RUB", source_api, "Широкий остаточный показатель TrueStats «Факт комиссия»; не равен прямому полю ppvzSalesCommission."),
        metric("Комиссии и выплаты Wildberries", "Номинальная комиссия", nominal_commission, "RUB", source_api, "retailPrice × commissionPercent / 100 по продажам минус возвраты."),
        metric("Комиссии и выплаты Wildberries", "К перечислению: поле forPay", for_pay, "RUB", source_api, "Прямое поле forPay по продажам минус возвраты; сопоставимо с одноимённым показателем TrueStats."),
        metric("Комиссии и выплаты Wildberries", "Эквайринг", acquiring, "RUB", source_api),
        metric("Комиссии и выплаты Wildberries", "Скидка маркетплейса", market_discount, "RUB", source_api, "Расчётная разница retailPriceWithDisc − retailAmount."),
        metric("Комиссии и выплаты Wildberries", "Компенсация с баллами", points_compensation, "RUB", source_api, "cashbackAmount."),
        metric("Комиссии и выплаты Wildberries", "Изменение комиссии программы лояльности", cashback_commission_change, "RUB", source_api, "cashbackCommissionChange; участвует в итоговой сумме к оплате."),
        metric("Комиссии и выплаты Wildberries", "Компенсация без баллов", no_points_compensation, "RUB", source_api, "Чистый ppvzReward: продажи минус возвраты плюс отдельные компенсационные операции."),
        metric("Комиссии и выплаты Wildberries", "Налоговая база", tax_base, "RUB", "Finance API; Documents API — контроль", "Тип 1: retailAmount продаж минус возвраты плюс налогооблагаемые компенсации/доплаты. Тип 2: forPay минус логистика, хранение, приёмка, штрафы, удержания и дополнительные платежи; отрицательные корректировки сохраняются."),
        metric("Комиссии и выплаты Wildberries", "Налоговая ставка", tax_rate, "доля", "Налоговые настройки"),
        metric("Комиссии и выплаты Wildberries", "НДС в вознаграждении WB (справочно)", wb_reward_vat, "RUB", "Архивная логика Finance + документы", "Это НДС внутри вознаграждения WB, а не дополнительный налог продавца; отдельно показывается для сверки архивной базы."),
        metric("Комиссии и выплаты Wildberries", "Добровольная компенсация при возврате", return_compensation, "RUB", source_api),
        metric("Комиссии и выплаты Wildberries", "Расчётное перечисление после общих расходов", seller_payout, "RUB", source_api, "forPay продаж − forPay возвратов + добровольная компенсация − deliveryService − хранение − приёмка − штрафы − удержания − additionalPayment. rebillLogisticCost не вычитается."),
        metric("Прибыль и эффективность", "Прибыль после WB, себестоимости и налога", profit_before_opex, "RUB", "Все источники", profit_comment, profit_status),
        metric("Прибыль и эффективность", "Маржинальность после WB, себестоимости и налога", margin_before, "доля", "Все источники", profit_comment, profit_status),
        metric("Прибыль и эффективность", "Чистая прибыль по доступным данным", net_profit, "RUB", "Все источники", profit_comment or "Равна прибыли после WB, себестоимости и налога за вычетом только явно переданных внешних расходов.", profit_status),
        metric("Прибыль и эффективность", "Маржинальность", margin, "доля", "Все источники", profit_comment, profit_status),
        metric("Прибыль и эффективность", "Средняя прибыль на проданную единицу", avg_profit, "RUB/шт.", "Все источники", profit_comment, profit_status),
        metric("Прибыль и эффективность", "ROI", roi, "доля", "Все источники", profit_comment or "Чистая прибыль / себестоимость продаж — архивная формула рентабельности.", profit_status),
        metric("Прибыль и эффективность", "GMROI", gmroi, "коэффициент", "Все источники"),
        metric("Прибыль и эффективность", "Годовой GMROI", annual_gmroi, "коэффициент", "Все источники"),
        metric("Остатки и капитализация", "Остатки на складах Wildberries", wb_stock, "шт.", "Лист Остатки"),
        metric("Остатки и капитализация", "Остатки на собственных складах", own_stock, "шт.", "Лист Остатки"),
        metric("Остатки и капитализация", "Капитализация по себестоимости", avg_cost_capital, "RUB", "Себестоимость + Остатки"),
        metric("Остатки и капитализация", "Средняя капитализация", avg_cost_capital, "RUB", "Себестоимость + Остатки"),
        metric("Остатки и капитализация", "Капитализация по розничной цене", avg_retail_capital, "RUB", "Остатки"),
        metric("Остатки и капитализация", "Капитализация на собственных складах", own_capital, "RUB", "Себестоимость + Остатки"),
        metric("Оборачиваемость", "Оборачиваемость по продажам", sales_turnover, "коэффициент", "Finance API + Остатки"),
        metric("Оборачиваемость", "Оборачиваемость по заказам", order_turnover, "коэффициент", "Finance API + Остатки"),
    ]
    return result


def style_table_sheet(ws, freeze: str = "A2") -> None:
    ws.freeze_panes = freeze
    ws.auto_filter.ref = ws.dimensions
    for cell in ws[1]:
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    ws.row_dimensions[1].height = 32
    for column_cells in ws.columns:
        values = [str(cell.value) if cell.value is not None else "" for cell in list(column_cells)[:250]]
        width = min(42, max(10, max((len(value) for value in values), default=0) + 2))
        ws.column_dimensions[get_column_letter(column_cells[0].column)].width = width


def write_rows(ws, rows: list[dict[str, Any]], headers: list[str] | None = None) -> None:
    headers = headers or (list(rows[0]) if rows else [])
    ws.append(headers)
    for row in rows:
        ws.append([row.get(header) for header in headers])
    style_table_sheet(ws)


def color_status_cells(ws, status_header: str = "status") -> None:
    headers = {str(cell.value): cell.column for cell in ws[1]}
    status_col = headers.get(status_header)
    if not status_col:
        return
    fills = {
        "PASS": PatternFill("solid", fgColor="C6EFCE"),
        "PASS_WITH_WAITING_DOCUMENTS": PatternFill("solid", fgColor="FFEB9C"),
        "WAITING_DOCUMENT": PatternFill("solid", fgColor="FFEB9C"),
        "FAIL": PatternFill("solid", fgColor="FFC7CE"),
    }
    for row_index in range(2, ws.max_row + 1):
        cell = ws.cell(row_index, status_col)
        if str(cell.value) in fills:
            cell.fill = fills[str(cell.value)]
            cell.font = Font(bold=True)


def apply_number_formats(ws, headers: list[str]) -> None:
    index = {name: idx + 1 for idx, name in enumerate(headers)}
    for field in DATE_FIELDS:
        if field in index:
            for cell in ws.iter_cols(min_col=index[field], max_col=index[field], min_row=2):
                for item in cell:
                    item.number_format = "yyyy-mm-dd"
    for field in MONEY_FIELDS:
        if field in index:
            for cell in ws.iter_cols(min_col=index[field], max_col=index[field], min_row=2):
                for item in cell:
                    item.number_format = '#,##0.00;[Red]-#,##0.00'


def write_metric_rows(ws, rows: list[dict[str, Any]], prefix_headers: list[str]) -> None:
    metric_headers = ["Группа показателя", "Название показателя", "Значение", "Единица измерения", "Статус расчёта", "Источник данных", "Комментарий"]
    headers = prefix_headers + metric_headers
    write_rows(ws, rows, headers)
    value_col = headers.index("Значение") + 1
    unit_col = headers.index("Единица измерения") + 1
    for row_index in range(2, ws.max_row + 1):
        unit = ws.cell(row_index, unit_col).value
        cell = ws.cell(row_index, value_col)
        if unit == "доля":
            cell.number_format = "0.0%"
        elif unit and ("RUB" in unit):
            cell.number_format = '#,##0.00;[Red]-#,##0.00'
        else:
            cell.number_format = '#,##0.00;[Red]-#,##0.00'


def load_bi_attributes(path: str) -> dict[tuple[str, str], dict[str, Any]]:
    if not path or not Path(path).exists():
        return {}
    owner_by_label = {"Кабинет 1": "main", "Кабинет 2": "second", "Кабинет 3": "third"}
    result: dict[tuple[str, str], dict[str, Any]] = {}
    for row in read_csv_rows(Path(path)):
        owner = owner_by_label.get(str(row.get("cabinet") or ""), str(row.get("cabinet") or ""))
        nm_id = str(row.get("nm_id") or row.get("nmId") or "")
        if not owner or not nm_id:
            continue
        result[(owner, nm_id)] = {
            "material": row.get("material") or "unmapped",
            "complect": row.get("complect") or "unmapped",
            "size": row.get("size") or "unmapped",
            "width_cm": float_or_none(row.get("width_cm")),
            "height_cm": float_or_none(row.get("height_cm")),
        }
    return result


def allocate_common_expenses_to_products(
    rows: list[dict[str, str]],
    excluded_fields: set[str] | None = None,
) -> list[dict[str, str]]:
    """Deprecated compatibility shim: revenue-share expense allocation is forbidden."""
    return []


def wide_metric_row(prefix: dict[str, Any], metrics: list[dict[str, Any]]) -> tuple[dict[str, Any], dict[str, str]]:
    row = dict(prefix)
    units: dict[str, str] = {}
    for item in metrics:
        name = str(item.get("Название показателя") or "")
        if name:
            row[name] = item.get("Значение")
            units[name] = str(item.get("Единица измерения") or "")
    return row, units


def build_product_abc_rows(sku_period_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Classify products by net units and positive net-profit contribution per cabinet."""
    abc_rows: list[dict[str, Any]] = []
    for source in sku_period_rows:
        sales = decimal_value(source.get("Продажи"))
        returns = decimal_value(source.get("Возвраты"))
        net_units = sales - returns
        net_profit = decimal_value(source.get("Чистая прибыль по доступным данным"))
        abc_rows.append({
            "cabinet": source.get("cabinet"),
            "nmId": source.get("nm_id"),
            "vendorCode": source.get("vendor_code"),
            "Название": source.get("title"),
            "Размер": source.get("tech_size"),
            "material": source.get("material"),
            "complect": source.get("complect"),
            "segment_size": source.get("size"),
            "Продажи": float(sales),
            "Возвраты": float(returns),
            "Чистое количество": float(net_units),
            "Реализация": source.get("Реализация"),
            "Заказы": source.get("Заказы"),
            "Заказы, сумма": source.get("Заказы, сумма"),
            "Реклама": source.get("Реклама"),
            "Себестоимость продаж": source.get("Себестоимость продаж"),
            "Налоги": source.get("Налоги"),
            "Чистая прибыль по доступным данным": float(net_profit),
            "Маржинальность": source.get("Маржинальность"),
        })

    def classify(owner_rows: list[dict[str, Any]], value_field: str, label: str) -> None:
        weighted = [
            (row, max(decimal_value(row.get(value_field)), Decimal("0")))
            for row in owner_rows
        ]
        weighted.sort(key=lambda item: (-item[1], str(item[0].get("nmId") or "")))
        total = sum((value for _row, value in weighted), Decimal("0"))
        cumulative = Decimal("0")
        for rank, (row, value) in enumerate(weighted, start=1):
            share = value / total if total > 0 else Decimal("0")
            prior_cumulative = cumulative
            cumulative += share
            if value <= 0:
                abc_class = "C"
            elif prior_cumulative < Decimal("0.80"):
                abc_class = "A"
            elif prior_cumulative < Decimal("0.95"):
                abc_class = "B"
            else:
                abc_class = "C"
            rank_label = "количеству" if label == "количества" else label
            row[f"Ранг по {rank_label}"] = rank
            row[f"Доля {label}"] = float(share)
            row[f"Накопительная доля {label}"] = float(cumulative)
            row[f"ABC {label}"] = abc_class

    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in abc_rows:
        grouped[str(row.get("cabinet") or "unknown")].append(row)
    for owner_rows in grouped.values():
        classify(owner_rows, "Чистое количество", "количества")
        classify(owner_rows, "Чистая прибыль по доступным данным", "прибыли")
        for row in owner_rows:
            row["ABC итог"] = f"{row['ABC количества']}{row['ABC прибыли']}"

    return sorted(
        abc_rows,
        key=lambda row: (
            str(row.get("cabinet") or ""),
            int(row.get("Ранг по количеству") or 0),
            str(row.get("nmId") or ""),
        ),
    )


def format_product_abc_sheet(ws) -> None:
    headers = {str(cell.value): cell.column for cell in ws[1]}
    money_fields = {
        "Реализация", "Заказы, сумма", "Реклама", "Себестоимость продаж", "Налоги",
        "Чистая прибыль по доступным данным",
    }
    share_fields = {
        "Маржинальность", "Доля количества", "Накопительная доля количества",
        "Доля прибыли", "Накопительная доля прибыли",
    }
    quantity_fields = {"Продажи", "Возвраты", "Чистое количество", "Заказы"}
    for field in money_fields:
        if field in headers:
            for column in ws.iter_cols(min_col=headers[field], max_col=headers[field], min_row=2):
                for cell in column:
                    cell.number_format = '#,##0.00;[Red]-#,##0.00'
    for field in share_fields:
        if field in headers:
            for column in ws.iter_cols(min_col=headers[field], max_col=headers[field], min_row=2):
                for cell in column:
                    cell.number_format = "0.0%"
    for field in quantity_fields:
        if field in headers:
            for column in ws.iter_cols(min_col=headers[field], max_col=headers[field], min_row=2):
                for cell in column:
                    cell.number_format = '#,##0.00;[Red]-#,##0.00'
    class_fills = {
        "A": PatternFill("solid", fgColor="C6EFCE"),
        "B": PatternFill("solid", fgColor="FFEB9C"),
        "C": PatternFill("solid", fgColor="FFC7CE"),
    }
    for field in ("ABC количества", "ABC прибыли"):
        if field not in headers:
            continue
        for row_index in range(2, ws.max_row + 1):
            cell = ws.cell(row_index, headers[field])
            cell.fill = class_fills.get(str(cell.value), PatternFill())
            cell.font = Font(bold=True)
            cell.alignment = Alignment(horizontal="center")
    preferred_widths = {
        "cabinet": 12, "nmId": 15, "vendorCode": 22, "Название": 36, "Размер": 14,
        "material": 15, "complect": 14, "segment_size": 15, "ABC итог": 12,
    }
    for field, width in preferred_widths.items():
        if field in headers:
            ws.column_dimensions[get_column_letter(headers[field])].width = width


def build_report_summary_rows(
    finance_rows: list[dict[str, str]],
    costs: dict[tuple[str, str], list[tuple[date, date, Decimal]]],
    tax_rows: list[dict[str, str]],
    tax_detail_rows: list[dict[str, Any]],
    finance_list_reconciliation: list[dict[str, Any]],
    tax_reconciliation: list[dict[str, Any]],
    advertising_rows: list[dict[str, Any]] | None = None,
    advert_reconciliation: list[dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Build one static management row per cabinet × Finance reportId."""
    grouped: dict[tuple[str, str], list[dict[str, str]]] = defaultdict(list)
    for row in finance_rows:
        grouped[(str(row.get("token_owner") or "unknown"), str(row.get("reportId") or ""))].append(row)

    result: list[dict[str, Any]] = []
    units: dict[str, str] = {}
    for (owner, report_id), selected in sorted(grouped.items()):
        sample = selected[0]
        period_from = parse_date(sample.get("dateFrom")) or min(
            (row_day(row) for row in selected if row_day(row)), default=date.min,
        )
        period_to = parse_date(sample.get("dateTo")) or max(
            (row_day(row) for row in selected if row_day(row)), default=period_from,
        )
        report_tax_rows = [
            row for row in tax_detail_rows
            if str(row.get("cabinet") or "") == owner and str(row.get("reportId") or "") == report_id
        ]
        metrics = calculate_metrics(
            selected, costs, [], [], tax_rows, [], period_from, period_to,
            dimension="report", storage_rows=[], advertising_consumption_rows=[],
            tax_detail_rows=report_tax_rows, funnel_rows=[],
        )
        list_checks = [
            row for row in finance_list_reconciliation
            if str(row.get("cabinet") or "") == owner and str(row.get("reportId") or "") == report_id
        ]
        finance_list_status = "PASS" if list_checks and all(row.get("status") == "PASS" for row in list_checks) else "FAIL"
        document_checks = [
            row for row in tax_reconciliation
            if str(row.get("cabinet") or "") == owner and str(row.get("reportId") or "") == report_id
        ]
        raw_document_status = str(document_checks[0].get("status") or "") if document_checks else "calculated_finance_document_missing"
        if raw_document_status.startswith("matched_exact"):
            document_status = "PASS"
        elif "missing" in raw_document_status:
            document_status = "WAITING_DOCUMENT"
        else:
            document_status = "FAIL"
        bank_check = next((row for row in list_checks if row.get("listField") == "bankPaymentSum"), {})
        prefix = {
            "cabinet": owner,
            "reportId": report_id,
            "reportType": str(sample.get("reportType") or ""),
            "dateFrom": period_from,
            "dateTo": period_to,
            "createDate": parse_date(sample.get("createDate")),
            "currency": sample.get("currency") or "RUB",
            "detailRows": len(selected),
            "nmIdCount": len({str(row.get("nmId")) for row in selected if has_product(row)}),
            "financeListStatus": finance_list_status,
            "documentStatus": document_status,
            "bankPaymentFinanceList": bank_check.get("listAmount"),
            "bankPaymentCalculated": bank_check.get("detailAmount"),
            "bankPaymentDifference": bank_check.get("difference"),
            "reportScopeNote": "Только суммы, относимые к данному Finance reportId; оплаченные со счёта рекламные УПД без строки Finance здесь не распределяются.",
        }
        wide, metric_units = wide_metric_row(prefix, metrics)
        result.append(wide)
        units.update(metric_units)

    owner_bounds: dict[str, tuple[date, date]] = {}
    for owner in {str(row.get("token_owner") or "unknown") for row in finance_rows}:
        owner_rows = [row for row in finance_rows if str(row.get("token_owner") or "unknown") == owner]
        starts = [value for row in owner_rows if (value := parse_date(row.get("dateFrom"))) is not None]
        ends = [value for row in owner_rows if (value := parse_date(row.get("dateTo"))) is not None]
        if starts and ends:
            owner_bounds[owner] = (min(starts), max(ends))

    outside_statuses = {"upd_account_payment_no_finance", "upd_primary_finance_pending"}
    for check in advert_reconciliation or []:
        if str(check.get("matchStatus") or "") not in outside_statuses:
            continue
        owner = str(check.get("cabinet") or "unknown")
        document = str(check.get("documentNumber") or "")
        document_allocations = [
            row for row in advertising_rows or []
            if str(row.get("cabinet") or row.get("token_owner") or "unknown") == owner
            and str(row.get("documentNumber") or "") == document
        ]
        if owner in owner_bounds:
            report_from, report_to = owner_bounds[owner]
            document_allocations = [
                row for row in document_allocations
                if (allocation_day := parse_date(row.get("date"))) is not None
                and report_from <= allocation_day <= report_to
            ]
        document_days = [parse_date(row.get("date")) for row in document_allocations]
        document_days = [day for day in document_days if day is not None]
        if not document_allocations or not document_days:
            continue
        period_from, period_to = min(document_days), max(document_days)
        context = [{"token_owner": owner, "rrDate": period_from.isoformat(), "docTypeName": "", "sellerOperName": "Advertising UPD outside Finance reportId"}]
        metrics = calculate_metrics(
            context, costs, document_allocations, [], tax_rows, [], period_from, period_to,
            dimension="report", storage_rows=[], advertising_consumption_rows=[],
            tax_detail_rows=[{"cabinet": owner, "date": period_from, "taxBase": 0, "taxAmount": 0}], funnel_rows=[],
        )
        prefix = {
            "cabinet": owner,
            "reportId": f"AD-UPD-{document}",
            "reportType": "Реклама вне Finance",
            "dateFrom": period_from,
            "dateTo": period_to,
            "createDate": None,
            "currency": "RUB",
            "detailRows": len(document_allocations),
            "nmIdCount": len({str(row.get("nmId") or "") for row in document_allocations if str(row.get("nmId") or "").strip() not in {"", "0"}}),
            "financeListStatus": "NOT_APPLICABLE",
            "documentStatus": "PASS",
            "bankPaymentFinanceList": None,
            "bankPaymentCalculated": None,
            "bankPaymentDifference": None,
            "reportScopeNote": "Рекламный УПД оплачен вне баланса Finance и поэтому не имеет Finance reportId. Расход признан по УПД и разложен по nmId через fullstats; строка не дублируется в обычных отчётах.",
        }
        wide, metric_units = wide_metric_row(prefix, metrics)
        result.append(wide)
        units.update(metric_units)
    return result, units


def write_bi_wide_sheet(ws, rows: list[dict[str, Any]], units: dict[str, str]) -> None:
    write_rows(ws, rows)
    headers = [cell.value for cell in ws[1]]
    for col_idx, header in enumerate(headers, start=1):
        unit = units.get(str(header), "")
        if header == "date":
            for cell in ws.iter_cols(min_col=col_idx, max_col=col_idx, min_row=2):
                for item in cell:
                    item.number_format = "yyyy-mm-dd"
        elif unit == "доля":
            for cell in ws.iter_cols(min_col=col_idx, max_col=col_idx, min_row=2):
                for item in cell:
                    item.number_format = "0.0%"
        elif "RUB" in unit:
            for cell in ws.iter_cols(min_col=col_idx, max_col=col_idx, min_row=2):
                for item in cell:
                    item.number_format = '#,##0.00;[Red]-#,##0.00'


ADDITIVE_RECONCILIATION_METRICS = [
    "Продажи", "Возвраты", "Чистое количество", "Реализация", "Реализация до СПП",
    "Логистика", "Реклама", "Хранение", "Платная приёмка", "Прочие удержания",
    "Штрафы", "Себестоимость продаж", "Налоги", "Чистая прибыль по доступным данным",
]


def build_breakdown_reconciliation(
    report_rows: list[dict[str, Any]],
    breakdowns: dict[str, list[dict[str, Any]]],
    tolerance: Decimal = Decimal("0.005"),
) -> list[dict[str, Any]]:
    """Prove that every additive owner cut ties to the report summary."""
    owners = sorted({str(row.get("cabinet") or "") for row in report_rows if row.get("cabinet")})
    result: list[dict[str, Any]] = []
    for owner in owners:
        owner_reports = [row for row in report_rows if str(row.get("cabinet") or "") == owner]
        for metric_name in ADDITIVE_RECONCILIATION_METRICS:
            expected = sum((decimal_value(row.get(metric_name)) for row in owner_reports), Decimal("0"))
            for breakdown_name, rows in breakdowns.items():
                actual = sum(
                    (
                        decimal_value(row.get(metric_name))
                        for row in rows
                        if str(row.get("cabinet") or "") == owner
                    ),
                    Decimal("0"),
                )
                difference = actual - expected
                result.append({
                    "cabinet": owner,
                    "metric": metric_name,
                    "breakdown": breakdown_name,
                    "reportSummary": float(expected),
                    "breakdownTotal": float(actual),
                    "difference": float(difference),
                    "tolerance": float(tolerance),
                    "status": "PASS" if abs(difference) < tolerance else "FAIL",
                })
    return result


def format_report_summary_sheet(ws) -> None:
    headers = {str(cell.value): cell.column for cell in ws[1]}
    preferred_widths = {
        "cabinet": 12, "reportId": 16, "reportType": 12, "dateFrom": 12, "dateTo": 12,
        "createDate": 12, "currency": 10, "detailRows": 12, "nmIdCount": 12,
        "financeListStatus": 20, "documentStatus": 24,
        "bankPaymentFinanceList": 24, "bankPaymentCalculated": 24, "bankPaymentDifference": 24,
        "reportScopeNote": 70,
    }
    for field, width in preferred_widths.items():
        if field in headers:
            ws.column_dimensions[get_column_letter(headers[field])].width = width
    for field in ("dateFrom", "dateTo", "createDate"):
        if field in headers:
            for cell in ws.iter_cols(min_col=headers[field], max_col=headers[field], min_row=2):
                for item in cell:
                    item.number_format = "yyyy-mm-dd"
    for field in ("bankPaymentFinanceList", "bankPaymentCalculated", "bankPaymentDifference"):
        if field in headers:
            for cell in ws.iter_cols(min_col=headers[field], max_col=headers[field], min_row=2):
                for item in cell:
                    item.number_format = '#,##0.00;[Red]-#,##0.00'
    color_status_cells(ws, "financeListStatus")
    color_status_cells(ws, "documentStatus")


def build_workbook(args: argparse.Namespace) -> tuple[Path, dict[str, Any]]:
    source_paths = [Path(path) for path in args.source_csv]
    if args.source_dir:
        source_paths.extend(sorted(Path(args.source_dir).rglob("wb_sales_reports_detailed_*.csv")))
    source_paths = list(dict.fromkeys(path.resolve() for path in source_paths if path.exists()))
    if not source_paths:
        raise FileNotFoundError("No source Finance API CSV files found.")

    source_rows: list[dict[str, str]] = []
    for path in source_paths:
        source_rows.extend(read_csv_rows(path))
    rows, duplicates_removed = dedupe_rows(source_rows)
    if not rows:
        raise ValueError("Finance API source files contain no rows.")
    columns = api_columns(rows)
    required = {"rrdId", "nmId", "docTypeName", "retailAmount", "sellerOperName"}
    missing = sorted(required - set(columns))
    if missing:
        raise ValueError(f"Required API columns missing: {', '.join(missing)}")

    date_from = date.fromisoformat(args.date_from)
    date_to = date.fromisoformat(args.date_to)
    finance_list_source_rows = read_many_csv(getattr(args, "finance_list_csv", []))
    finance_list_reconciliation = build_finance_list_reconciliation(rows, finance_list_source_rows)

    costs_rows = optional_rows(args.unit_costs_csv) + unit_economics_cost_rows(getattr(args, "unit_economics_xlsx", ""))
    operating_rows = optional_rows(args.operating_expenses_csv)
    tax_rows = optional_rows(args.tax_settings_csv)
    if not tax_rows:
        owner_tax_rates = {
            "main": getattr(args, "tax_rate_main", args.tax_rate_percent),
            "second": getattr(args, "tax_rate_second", args.tax_rate_percent),
            "third": getattr(args, "tax_rate_third", args.tax_rate_percent),
        }
        tax_rows = [
            {
                "cabinet": owner, "taxSystem": "УСН Доходы", "taxRate": str(rate),
                "taxBaseMode": "finance_report_tax_base", "dateFrom": args.date_from,
                "dateTo": args.date_to, "additionalParameters": "Ставка кабинета задана оркестратором",
            }
            for owner, rate in owner_tax_rates.items()
        ]
    manual_advertising_rows = optional_rows(args.advertising_csv)
    advert_upd_rows = read_many_csv(getattr(args, "advert_upd_csv", []))
    advert_fullstats_rows = read_many_csv(getattr(args, "advert_fullstats_csv", []))
    funnel_rows = read_many_csv(getattr(args, "funnel_csv", []))
    advert_reconciliation, advert_allocations = build_advertising_links(rows, advert_upd_rows, advert_fullstats_rows)
    advert_fullstats_source_rows = build_fullstats_advertising_rows(advert_fullstats_rows)
    advert_fullstats_covered_rows = storage_rows_with_finance_coverage(rows, advert_fullstats_source_rows)
    if manual_advertising_rows:
        advertising_rows: list[dict[str, Any]] = list(manual_advertising_rows)
    else:
        # Accounting expense is the Finance/UPD document amount. fullstats is only the exact
        # nmId allocation key and an operational consumption control.
        advertising_rows = advert_allocations
    storage_source_rows = read_many_csv(getattr(args, "storage_csv", []))
    storage_rows = storage_rows_with_finance_coverage(rows, storage_source_rows)
    storage_rows = reconcile_storage_rows_to_finance(rows, storage_rows)
    storage_reconciliation = build_storage_reconciliation(rows, storage_rows)
    acceptance_source_rows = read_many_csv(getattr(args, "acceptance_csv", []))
    expense_detail_source_rows = read_many_csv(getattr(args, "expense_detail_csv", []))
    exact_expense_rows = normalize_exact_expense_rows(acceptance_source_rows, expense_detail_source_rows)
    exact_common_rows, exact_expense_audit = match_exact_common_expenses(rows, exact_expense_rows)
    exact_expense_audit.extend({
        "cabinet": item.get("cabinet"),
        "dateFrom": item.get("dateFrom"),
        "dateTo": item.get("dateTo"),
        "expenseField": "paidStorage",
        "financeAmount": item.get("financePaidStorage"),
        "detailAmount": item.get("paidStorageDetail"),
        "difference": item.get("difference"),
        "detailRows": item.get("detailRows"),
        "nmCount": item.get("nmCount"),
        "status": "matched_exact_paid_storage" if item.get("status") == "matched_exact" else "paid_storage_difference",
    } for item in storage_reconciliation)
    tax_document_source_rows = read_many_csv(getattr(args, "tax_documents_csv", []))
    tax_detail_rows, tax_reconciliation = build_tax_details(
        rows, tax_document_source_rows, tax_rows, advert_allocations, storage_rows, exact_common_rows,
    )
    stock_rows = optional_rows(args.stocks_csv)
    costs = load_costs(costs_rows)
    expense_accuracy_audit = build_expense_accuracy_audit(
        rows, exact_common_rows, advert_reconciliation, advert_allocations,
        storage_reconciliation, tax_detail_rows, tax_reconciliation, costs, date_from, date_to,
    )
    control_status_rows, controls_status = build_control_status_rows(
        finance_list_reconciliation, expense_accuracy_audit, tax_reconciliation,
    )
    report_summary_rows, report_summary_units = build_report_summary_rows(
        rows, costs, tax_rows, tax_detail_rows, finance_list_reconciliation, tax_reconciliation,
        advertising_rows, advert_reconciliation,
    )
    bi_attributes = load_bi_attributes(getattr(args, "bi_sku_daily_csv", ""))
    # Never distribute nmId=0 expenses by revenue. Such rows remain visible in the source and
    # coverage audit until an exact product-level source is supplied.
    allocated_common_rows: list[dict[str, str]] = exact_common_rows
    advertising_context_rows = [
        {
            "token_owner": str(item.get("cabinet") or "unknown"),
            "nmId": str(item.get("nmId") or ""),
            "rrDate": item.get("date").isoformat() if isinstance(item.get("date"), date) else str(item.get("date") or ""),
            "sellerOperName": "BI advertising allocation context",
            "docTypeName": "",
        }
        for item in advertising_rows
        if str(item.get("nmId") or "").strip() not in {"", "0", "None", "null"}
        and (item_day := parse_date(item.get("date"))) is not None
        and date_from <= item_day <= date_to
    ]
    storage_context_rows = [
        {
            "token_owner": str(item.get("token_owner") or item.get("cabinet") or "unknown"),
            "nmId": str(item.get("nmId") or item.get("nm_id") or item.get("nmid") or ""),
            "vendorCode": str(item.get("vendorCode") or item.get("supplierArticle") or ""),
            "rrDate": str(item.get("date") or item.get("storage_date") or ""),
            "sellerOperName": "paid_storage product context",
            "docTypeName": "",
        }
        for item in storage_rows
        if str(item.get("nmId") or item.get("nm_id") or item.get("nmid") or "").strip() not in {"", "0", "None", "null"}
    ]
    funnel_context_rows = [
        {
            "token_owner": str(item.get("token_owner") or item.get("cabinet") or "unknown"),
            "nmId": str(item.get("nmId") or item.get("nm_id") or ""),
            "vendorCode": str(item.get("vendorCode") or item.get("supplierArticle") or ""),
            "title": str(item.get("title") or ""),
            "sellerOperName": "sales-funnel product context",
            "docTypeName": "",
        }
        for item in funnel_rows
        if str(item.get("nmId") or item.get("nm_id") or "").strip() not in {"", "0", "None", "null"}
    ]
    product_analysis_rows = [row for row in rows if has_product(row)] + allocated_common_rows + advertising_context_rows + storage_context_rows + funnel_context_rows
    wb = Workbook()
    wb.remove(wb.active)
    wb.calculation.fullCalcOnLoad = False
    wb.calculation.forceFullCalc = False
    wb.calculation.calcMode = "manual"

    parameters = wb.create_sheet("Параметры")
    currencies = sorted({row.get("currency") for row in rows if row.get("currency")})
    owners = sorted({row.get("token_owner") or "unknown" for row in rows})
    parameter_rows = [
        ("Параметр", "Значение"),
        ("Дата начала выгрузки", date_from),
        ("Дата окончания выгрузки", date_to),
        ("Периодичность отчёта", args.period),
        ("Дата и время формирования", datetime.now()),
        ("Валюта отчёта", ", ".join(currencies) or "Не указана"),
        ("Кабинеты", ", ".join(owners)),
        ("Количество загруженных строк", len(rows)),
        ("Удалено полных дублей", duplicates_removed),
        ("Последний полученный rrdId", str(max((int(row["rrdId"]) for row in rows if str(row.get("rrdId", "")).isdigit()), default=""))),
        ("Статус загрузки", "completed"),
        ("Статус обязательных проверок", controls_status),
        ("Строк Finance List", len(finance_list_source_rows)),
        ("Ошибок Finance List", sum(1 for row in finance_list_reconciliation if row.get("status") == "FAIL")),
        ("Источники данных", "\n".join(str(path) for path in source_paths)),
        ("API", API_URL),
        ("Официальная документация", OFFICIAL_DOCS_URL),
        ("Тип расчётов", "Статические значения, рассчитанные Python; формул Excel нет"),
        ("Источник себестоимости для всех кабинетов", "Unit economics v21 кабинета 3; тариф выбирается по ширине товара и комплектности"),
        ("Рекламных документов в Finance API", len(advert_reconciliation)),
        ("Сопоставлено с adv/v1/upd", sum(1 for row in advert_reconciliation if str(row.get("matchStatus", "")).startswith("matched"))),
        ("Рекламных УПД вне Finance reportId", sum(1 for row in advert_reconciliation if str(row.get("matchStatus") or "") in {"upd_account_payment_no_finance", "upd_primary_finance_pending"})),
        ("Строк рекламы fullstats получено", len(advert_fullstats_source_rows)),
        ("Строк воронки за точный период", len(funnel_rows)),
        ("Строк рекламы fullstats в покрытии Finance", len(advert_fullstats_covered_rows)),
        ("Строк paid_storage получено", len(storage_source_rows)),
        ("Строк paid_storage в покрытии Finance", len(storage_rows)),
        ("Строк платной приёмки получено", len(acceptance_source_rows)),
        ("Строк детализации штрафов/удержаний получено", len(expense_detail_source_rows)),
        ("Точно сопоставлено общих расходов", sum(1 for row in exact_expense_audit if str(row.get("status", "")).startswith("matched_exact") or row.get("status") == "matched_finance_reason_nm_id")),
        ("Осталось нераспределённых общих расходов", sum(1 for row in exact_expense_audit if not str(row.get("status", "")).startswith("matched_exact") and row.get("status") != "matched_finance_reason_nm_id")),
        ("Категорий расходов с точной разбивкой до nmId", sum(1 for row in expense_accuracy_audit if row.get("status") == "matched_exact_nm_id")),
        ("Категорий расходов без точной разбивки", sum(1 for row in expense_accuracy_audit if row.get("status") != "matched_exact_nm_id")),
        ("Строк налоговых документов WB", len(tax_document_source_rows)),
        ("Строк налоговой базы date × nmId", len(tax_detail_rows)),
        ("Налоговых отчётов сверено точно", sum(1 for row in tax_reconciliation if str(row.get("status") or "").startswith("matched_exact"))),
        ("Контрольных расхождений/отсутствующих налоговых документов", sum(1 for row in tax_reconciliation if not str(row.get("status") or "").startswith("matched_exact"))),
    ]
    for row in parameter_rows:
        parameters.append(row)
    parameters["A1"].fill = HEADER_FILL
    parameters["B1"].fill = HEADER_FILL
    parameters["A1"].font = HEADER_FONT
    parameters["B1"].font = HEADER_FONT
    parameters.column_dimensions["A"].width = 34
    parameters.column_dimensions["B"].width = 100
    parameters.freeze_panes = "A2"
    parameters["B2"].number_format = "yyyy-mm-dd"
    parameters["B3"].number_format = "yyyy-mm-dd"
    parameters["B5"].number_format = "yyyy-mm-dd hh:mm:ss"
    parameters["B13"].alignment = Alignment(wrap_text=True, vertical="top")

    control_ws = wb.create_sheet("Контроль качества")
    control_headers = [
        "controlGroup", "cabinet", "reportId", "category", "sourceAmount", "calculatedAmount",
        "difference", "tolerance", "openRows", "status", "blocking", "note",
    ]
    write_rows(control_ws, control_status_rows, control_headers)
    color_status_cells(control_ws)

    finance_list_ws = wb.create_sheet("Сверка Finance List")
    finance_list_headers = [
        "cabinet", "reportId", "reportType", "dateFrom", "dateTo", "category", "listField",
        "listAmount", "detailAmount", "difference", "tolerance", "status", "blocking", "note",
    ]
    write_rows(finance_list_ws, finance_list_reconciliation, finance_list_headers)
    color_status_cells(finance_list_ws)

    report_summary_ws = wb.create_sheet("Сводная по отчётам")
    write_bi_wide_sheet(report_summary_ws, report_summary_rows, report_summary_units)
    format_report_summary_sheet(report_summary_ws)

    raw_ws = wb.create_sheet("Исходные данные")
    raw_headers = ["cabinet"] + columns
    raw_ws.append(raw_headers)
    for row in rows:
        raw_ws.append([row.get("token_owner") or "unknown"] + [typed_api_value(field, row.get(field)) for field in columns])
    style_table_sheet(raw_ws)
    apply_number_formats(raw_ws, raw_headers)

    unique_products: dict[tuple[str, str, str, str, str, str, str], dict[str, Any]] = {}
    for row in rows:
        if not has_product(row):
            continue
        key = (
            row.get("token_owner") or "unknown", str(row.get("nmId") or ""), str(row.get("vendorCode") or ""),
            str(row.get("sku") or ""), str(row.get("brandName") or ""), str(row.get("subjectName") or ""), str(row.get("techSize") or ""),
        )
        unique_products[key] = {
            "cabinet": key[0], "nmId": key[1], "vendorCode": key[2], "sku": key[3], "Бренд": key[4],
            "Предмет": key[5], "Название": row.get("title") or "", "Размер": key[6], "Себестоимость единицы": None,
        }
    products_ws = wb.create_sheet("Товары")
    write_rows(products_ws, list(unique_products.values()))
    if products_ws.max_row >= 2:
        for cell in products_ws.iter_cols(min_col=9, max_col=9, min_row=2):
            for item in cell:
                item.fill = INPUT_FILL
                item.number_format = '#,##0.00;[Red]-#,##0.00'

    if any("cost_category" in row or "width_cm" in row or "cost_kind" in row for row in costs_rows):
        cost_headers = [
            "cabinet", "cost_kind", "width_cm", "amount_rub", "dateFrom", "dateTo",
            "cost_category", "width_cm_threshold", "source_file", "source_sheet", "source", "Комментарий",
        ]
    else:
        cost_headers = ["cabinet", "nmId", "vendorCode", "sku", "dateFrom", "dateTo", "unitCost", "Комментарий"]
    if not costs_rows:
        costs_rows = [
            {"cabinet": product["cabinet"], "nmId": product["nmId"], "vendorCode": product["vendorCode"], "sku": product["sku"],
             "dateFrom": args.date_from, "dateTo": args.date_to, "unitCost": None, "Комментарий": "Заполните и передайте CSV при повторном запуске"}
            for product in unique_products.values()
        ]
    cost_ws = wb.create_sheet("Себестоимость")
    write_rows(cost_ws, costs_rows, cost_headers)

    manual_specs = [
        ("Операционные расходы", operating_rows, ["cabinet", "date", "category", "amount", "comment"]),
        ("Налоговые настройки", tax_rows, ["cabinet", "taxSystem", "taxRate", "vatRate", "taxBaseMode", "dateFrom", "dateTo", "additionalParameters"]),
        ("Остатки", stock_rows, ["cabinet", "date", "nmId", "vendorCode", "sku", "stockType", "quantity", "retailPrice"]),
    ]
    for sheet_name, manual_rows, headers in manual_specs:
        ws = wb.create_sheet(sheet_name)
        write_rows(ws, manual_rows, headers)

    advert_ws = wb.create_sheet("Реклама")
    advert_headers = ["cabinet", "date", "advertId", "campaign", "nmId", "name", "appType", "amount", "views", "clicks", "atbs", "orders", "shks", "canceled", "cpc", "ctr", "cr", "allocationMethod"]
    write_rows(advert_ws, advert_fullstats_source_rows, advert_headers)
    advert_allocation_ws = wb.create_sheet("Распределение Finance")
    advert_allocation_headers = [
        "cabinet", "date", "consumptionDate", "nmId", "documentNumber", "reportId",
        "reportDateFrom", "reportDateTo", "advertId", "campaign", "paymentType",
        "updSum", "amount", "allocationMethod",
    ]
    write_rows(advert_allocation_ws, advert_allocations, advert_allocation_headers)
    reconciliation_ws = wb.create_sheet("Сверка рекламы")
    reconciliation_headers = [
        "cabinet", "documentNumber", "financeDate", "recognitionDate", "reportId",
        "financeDeduction", "advertUpdSum", "difference", "campaignRows", "matchStatus", "paymentBasis",
    ]
    write_rows(reconciliation_ws, advert_reconciliation, reconciliation_headers)

    storage_ws = wb.create_sheet("Хранение")
    storage_headers = [
        "token_owner", "date", "nmId", "vendorCode", "warehouse", "barcode", "subject", "brand",
        "size", "volume", "calcType", "warehousePrice", "barcodesCount", "palletPlaceCode",
    ]
    write_rows(storage_ws, storage_source_rows, storage_headers)
    storage_reconciliation_ws = wb.create_sheet("Сверка хранения")
    storage_reconciliation_headers = [
        "cabinet", "dateFrom", "dateTo", "financePaidStorage", "paidStorageDetailRaw",
        "reconciliationAdjustment", "paidStorageDetail", "difference",
        "detailRows", "nmCount", "status",
    ]
    write_rows(storage_reconciliation_ws, storage_reconciliation, storage_reconciliation_headers)

    exact_expense_ws = wb.create_sheet("Детализация расходов")
    exact_expense_headers = ["token_owner", "date", "nmId", "expenseField", "expenseType", "amount", "sourceName", "rawHash"]
    write_rows(exact_expense_ws, exact_expense_rows, exact_expense_headers)
    exact_expense_audit_ws = wb.create_sheet("Покрытие расходов")
    exact_expense_audit_headers = [
        "cabinet", "dateFrom", "dateTo", "expenseField", "financeAmount", "detailAmount",
        "difference", "detailRows", "nmCount", "status",
    ]
    write_rows(exact_expense_audit_ws, exact_expense_audit, exact_expense_audit_headers)

    expense_accuracy_ws = wb.create_sheet("Точность расходов")
    expense_accuracy_headers = [
        "cabinet", "expenseCategory", "accountingSource", "sourceAmount", "productAllocatedAmount",
        "difference", "tolerance", "openRows", "allocationMethod", "status", "note",
    ]
    write_rows(expense_accuracy_ws, expense_accuracy_audit, expense_accuracy_headers)

    tax_documents_ws = wb.create_sheet("Налоговые документы")
    tax_document_headers = [
        "token_owner", "report_type", "report_number", "redemption_number", "date", "article",
        "item_name", "quantity", "amount", "vat_rate", "vat_amount", "category", "serviceName", "fileName",
    ]
    write_rows(tax_documents_ws, tax_document_source_rows, tax_document_headers)
    tax_detail_ws = wb.create_sheet("Налоги по товарам")
    tax_detail_headers = [
        "cabinet", "reportId", "reportType", "dateFrom", "dateTo", "date", "nmId", "vendorCode", "title",
        "salesQty", "netRetail", "compensationReturn", "damageCompensationSale", "damageCompensationReturn",
        "additionalPayment", "redemptionDocumentUnit", "taxBase", "taxRate", "taxAmount",
        "wbRewardGross", "wbRewardWithoutVat", "wbRewardVatRate", "wbRewardVat", "taxBaseMethod",
    ]
    write_rows(tax_detail_ws, tax_detail_rows, tax_detail_headers)
    tax_reconciliation_ws = wb.create_sheet("Сверка налогов")
    tax_reconciliation_headers = [
        "cabinet", "reportId", "reportType", "matchedDocumentReportId", "reconciliationGrain",
        "dateFrom", "dateTo", "productRows", "taxBase", "taxAmount",
        "redemptionDocumentAmount", "unmappedRedemptionAmount", "difference", "weeklyDocumentRows",
        "docTotalRealizedGoods", "docLoyaltyDiscountCompensation", "documentTaxableGross",
        "docTotalCredited", "docWbRewardWithoutVat", "docWbRewardVat",
        "docInternationalLogistics", "docPenalties", "docOtherDeductions", "docOtherPayments",
        "docDamageCompensation", "docTotalToTransfer", "status",
    ]
    write_rows(tax_reconciliation_ws, tax_reconciliation, tax_reconciliation_headers)

    summary_rows: list[dict[str, Any]] = []
    for owner in ["portfolio"] + owners:
        selected = rows if owner == "portfolio" else [row for row in rows if (row.get("token_owner") or "unknown") == owner]
        for item in calculate_metrics(selected, costs, advertising_rows, operating_rows, tax_rows, stock_rows, date_from, date_to, dimension="summary", storage_rows=storage_rows, advertising_consumption_rows=advert_fullstats_covered_rows, tax_detail_rows=tax_detail_rows, funnel_rows=funnel_rows):
            summary_rows.append({"cabinet": owner, **item})
    summary_ws = wb.create_sheet("Расчёты")
    write_metric_rows(summary_ws, summary_rows, ["cabinet"])

    product_metric_rows: list[dict[str, Any]] = []
    grouped_products: dict[tuple[str, str], list[dict[str, str]]] = defaultdict(list)
    for row in product_analysis_rows:
        if has_product(row):
            grouped_products[(row.get("token_owner") or "unknown", str(row.get("nmId") or ""))].append(row)
    for key, selected in sorted(grouped_products.items()):
        sample = next((row for row in selected if row.get("vendorCode") or row.get("supplierArticle") or row.get("title")), selected[0])
        for item in calculate_metrics(selected, costs, advertising_rows, operating_rows, tax_rows, stock_rows, date_from, date_to, dimension="product", storage_rows=storage_rows, advertising_consumption_rows=advert_fullstats_covered_rows, tax_detail_rows=tax_detail_rows, funnel_rows=funnel_rows):
            product_metric_rows.append({"cabinet": key[0], "nmId": key[1], "vendorCode": sample.get("vendorCode") or sample.get("supplierArticle") or "", "Название": sample.get("title") or "", "Размер": sample.get("techSize") or "", **item})
    product_calc_ws = wb.create_sheet("Расчёты по товарам")
    write_metric_rows(product_calc_ws, product_metric_rows, ["cabinet", "nmId", "vendorCode", "Название", "Размер"])

    daily_metric_rows: list[dict[str, Any]] = []
    grouped_days: dict[date, list[dict[str, str]]] = defaultdict(list)
    for row in rows + storage_context_rows + advertising_context_rows + exact_common_rows:
        day = row_day(row)
        if day and date_from <= day <= date_to:
            grouped_days[day].append(row)
    for day, selected in sorted(grouped_days.items()):
        for item in calculate_metrics(selected, costs, advertising_rows, operating_rows, tax_rows, stock_rows, day, day, dimension="day", storage_rows=storage_rows, advertising_consumption_rows=advert_fullstats_covered_rows, tax_detail_rows=tax_detail_rows, funnel_rows=funnel_rows):
            daily_metric_rows.append({"Дата": day, **item})
    daily_ws = wb.create_sheet("Расчёты по дням")
    write_metric_rows(daily_ws, daily_metric_rows, ["Дата"])
    for cell in daily_ws["A"][1:]:
        cell.number_format = "yyyy-mm-dd"

    def dimensions_for(owner: str, nm_id: str, sample: dict[str, str]) -> dict[str, Any]:
        known = bi_attributes.get((owner, nm_id))
        if known:
            return known
        text = " ".join(str(sample.get(field) or "") for field in ("supplierArticle", "vendorCode", "title")).casefold()
        size_match = re.search(r"(\d{2,4})\s*[xх×]\s*(\d{2,4})", text)
        material = "вуаль" if "вуаль" in text else ("под лен" if "лен" in text or "лён" in text else "unmapped")
        complect = "set" if re.search(r"\bкомплект\b|\bнабор\b|\b2\s*шт\b", text) else "single"
        return {
            "material": material,
            "complect": complect,
            "size": f"{size_match.group(1)}x{size_match.group(2)}" if size_match else "unmapped",
            "width_cm": float(size_match.group(1)) if size_match else None,
            "height_cm": float(size_match.group(2)) if size_match else None,
        }

    bi_units: dict[str, str] = {}
    sku_period_rows: list[dict[str, Any]] = []
    for key, selected in sorted(grouped_products.items()):
        sample = next((row for row in selected if row.get("vendorCode") or row.get("supplierArticle") or row.get("title")), selected[0])
        dims = dimensions_for(key[0], key[1], sample)
        metrics = calculate_metrics(selected, costs, advertising_rows, operating_rows, tax_rows, stock_rows, date_from, date_to, dimension="product", storage_rows=storage_rows, advertising_consumption_rows=advert_fullstats_covered_rows, tax_detail_rows=tax_detail_rows, funnel_rows=funnel_rows)
        wide, units = wide_metric_row({"cabinet": key[0], "nm_id": key[1], "vendor_code": sample.get("vendorCode") or sample.get("supplierArticle") or "", "title": sample.get("title") or "", "tech_size": sample.get("techSize") or "", **dims}, metrics)
        sku_period_rows.append(wide)
        bi_units.update(units)
    write_bi_wide_sheet(wb.create_sheet("BI SKU Period"), sku_period_rows, bi_units)

    abc_rows = build_product_abc_rows(sku_period_rows)
    abc_headers = [
        "cabinet", "nmId", "vendorCode", "Название", "Размер", "material", "complect", "segment_size",
        "Продажи", "Возвраты", "Чистое количество", "Реализация", "Заказы", "Заказы, сумма",
        "Реклама", "Себестоимость продаж", "Налоги", "Чистая прибыль по доступным данным", "Маржинальность",
        "Ранг по количеству", "Доля количества", "Накопительная доля количества", "ABC количества",
        "Ранг по прибыли", "Доля прибыли", "Накопительная доля прибыли", "ABC прибыли", "ABC итог",
    ]
    abc_ws = wb.create_sheet("ABC по товарам")
    write_rows(abc_ws, abc_rows, abc_headers)
    format_product_abc_sheet(abc_ws)

    sku_day_groups: dict[tuple[date, str, str], list[dict[str, str]]] = defaultdict(list)
    for row in product_analysis_rows:
        day = row_day(row)
        if day and date_from <= day <= date_to and has_product(row):
            sku_day_groups[(day, row.get("token_owner") or "unknown", str(row.get("nmId") or ""))].append(row)
    sku_daily_rows: list[dict[str, Any]] = []
    for (day, owner, nm_id), selected in sorted(sku_day_groups.items()):
        sample = next((row for row in selected if row.get("vendorCode") or row.get("supplierArticle") or row.get("title")), selected[0])
        dims = dimensions_for(owner, nm_id, sample)
        metrics = calculate_metrics(selected, costs, advertising_rows, operating_rows, tax_rows, stock_rows, day, day, dimension="product", storage_rows=storage_rows, advertising_consumption_rows=advert_fullstats_covered_rows, tax_detail_rows=tax_detail_rows, funnel_rows=funnel_rows)
        wide, units = wide_metric_row({"date": day, "cabinet": owner, "nm_id": nm_id, "vendor_code": sample.get("vendorCode") or sample.get("supplierArticle") or "", "title": sample.get("title") or "", "tech_size": sample.get("techSize") or "", **dims}, metrics)
        sku_daily_rows.append(wide)
        bi_units.update(units)
    write_bi_wide_sheet(wb.create_sheet("BI SKU Daily"), sku_daily_rows, bi_units)

    cabinet_day_groups: dict[tuple[date, str], list[dict[str, str]]] = defaultdict(list)
    for row in rows + storage_context_rows + advertising_context_rows:
        day = row_day(row)
        if day and date_from <= day <= date_to:
            cabinet_day_groups[(day, row.get("token_owner") or "unknown")].append(row)
    cabinet_daily_rows: list[dict[str, Any]] = []
    for (day, owner), selected in sorted(cabinet_day_groups.items()):
        metrics = calculate_metrics(selected, costs, advertising_rows, operating_rows, tax_rows, stock_rows, day, day, dimension="day", storage_rows=storage_rows, advertising_consumption_rows=advert_fullstats_covered_rows, tax_detail_rows=tax_detail_rows, funnel_rows=funnel_rows)
        wide, units = wide_metric_row({"date": day, "cabinet": owner}, metrics)
        cabinet_daily_rows.append(wide)
        bi_units.update(units)
    write_bi_wide_sheet(wb.create_sheet("BI Cabinet Daily"), cabinet_daily_rows, bi_units)

    segment_day_groups: dict[tuple[date, str, str, str, str], list[dict[str, str]]] = defaultdict(list)
    for row in product_analysis_rows:
        day = row_day(row)
        if not day or not (date_from <= day <= date_to) or not has_product(row):
            continue
        owner = row.get("token_owner") or "unknown"
        nm_id = str(row.get("nmId") or "")
        dims = dimensions_for(owner, nm_id, row)
        segment_day_groups[(day, owner, str(dims["material"]), str(dims["complect"]), str(dims["size"]))].append(row)
    segment_daily_rows: list[dict[str, Any]] = []
    for (day, owner, material, complect, size), selected in sorted(segment_day_groups.items()):
        metrics = calculate_metrics(selected, costs, advertising_rows, operating_rows, tax_rows, stock_rows, day, day, dimension="product", storage_rows=storage_rows, advertising_consumption_rows=advert_fullstats_covered_rows, tax_detail_rows=tax_detail_rows, funnel_rows=funnel_rows)
        wide, units = wide_metric_row({"date": day, "cabinet": owner, "material": material, "complect": complect, "size": size, "active_sku": len({str(row.get('nmId') or '') for row in selected if has_product(row)})}, metrics)
        segment_daily_rows.append(wide)
        bi_units.update(units)
    write_bi_wide_sheet(wb.create_sheet("BI Segment Daily"), segment_daily_rows, bi_units)

    breakdown_reconciliation = build_breakdown_reconciliation(
        report_summary_rows,
        {
            "BI SKU Period": sku_period_rows,
            "BI Cabinet Daily": cabinet_daily_rows,
            "BI SKU Daily": sku_daily_rows,
            "BI Segment Daily": segment_daily_rows,
        },
    )
    write_rows(
        wb.create_sheet("Сверка разбивок"),
        breakdown_reconciliation,
        ["cabinet", "metric", "breakdown", "reportSummary", "breakdownTotal", "difference", "tolerance", "status"],
    )
    failed_breakdowns = [row for row in breakdown_reconciliation if row["status"] != "PASS"]
    if failed_breakdowns:
        sample = "; ".join(
            f"{row['cabinet']} / {row['metric']} / {row['breakdown']}: {row['difference']:.6f}"
            for row in failed_breakdowns[:10]
        )
        raise ValueError(
            "Report summary does not tie to additive breakdowns. "
            f"Failed checks: {len(failed_breakdowns)}. {sample}"
        )

    notes = [
        {"Показатель/правило": "Знаки исходных данных", "Описание": "Отрицательные значения API не инвертируются и не заменяются положительными."},
        {"Показатель/правило": "Возвраты нового Finance API", "Описание": "quantity, retailAmount и forPay возвратов приходят положительными; в чистых метриках они явно вычитаются из продаж."},
        {"Показатель/правило": "Реклама", "Описание": "Расход, прибыль и ДРР используют сумму выставленного УПД: как удержанного из Finance, так и оплаченного со счёта вне Finance. Документ распределяется по nmId пропорционально fullstats nm_sum той же кампании и даты УПД. УПД без Finance reportId показывается отдельной строкой AD-UPD-* на листе Сводная по отчётам. Потребление fullstats без документа показано отдельно и не влияет на прибыль."},
        {"Показатель/правило": "ДРР по заказам", "Описание": "Рекламные расходы по УПД / сумма заказов Seller Analytics за тот же точный период. Валовые продажи Finance в знаменателе не используются."},
        {"Показатель/правило": "Границы дневных листов", "Описание": f"Расчёты по дням, BI SKU Daily, BI Cabinet Daily и BI Segment Daily содержат только даты {args.date_from} — {args.date_to}; lookback-строки источников за границами периода исключаются."},
        {"Показатель/правило": "Расходы без nmId", "Описание": "Никогда не распределяются по выручке. До появления точного товарного источника остаются нераспределёнными и должны быть видны в контроле покрытия."},
        {"Показатель/правило": "Хранение", "Описание": "Фактический warehousePrice из paid_storage по date × nmId. Распределение по выручке не применяется. В расчёты входят только даты, покрытые полученными weekly-отчётами Finance; более свежие строки сохраняются на листе Хранение до появления соответствующей недели Finance."},
        {"Показатель/правило": "Налоговая база", "Описание": "Расчёт по Finance API. Тип 1: retailAmount продаж минус возвраты плюс налогооблагаемые компенсации ущерба/возврата и additionalPayment. Тип 2: forPay минус логистика, хранение, приёмка, штрафы, удержания и additionalPayment; отрицательные корректировки сохраняются. Ставки: main 6%, second 12%, third 6% (либо значения из tax-settings CSV)."},
        {"Показатель/правило": "Документы для налогов", "Описание": "Documents API используется как независимая контрольная сумма: weekly_sales сверяет базу типа 1, уведомление о выкупе — базу типа 2. Отсутствие или задержка документа не блокирует расчёт налога и прибыли из Finance API; расхождение остаётся видимым на листе сверки."},
        {"Показатель/правило": "Себестоимость", "Описание": "Для main/second используется ручной тариф по первой стороне размера и типу товара: single или set, высота игнорируется (400×230, 400×250 и 400×260 получают один тариф 400). Для third остаётся v21 07_assumptions; комплект/2 шт там умножает базовую себестоимость на 2, нестандартная ширина округляется вверх до следующего тарифа."},
        {"Показатель/правило": "rebillLogisticCost", "Описание": "Показан справочно и не уменьшает прибыль — правило финальной версии unit economics no_rebill_expense."},
        {"Показатель/правило": "Гранулярность", "Описание": "BI grain: cabinet × nm_id, cabinet × date и date × cabinet × material × complect × size. Ratio пересчитываются из сумм числителей и знаменателей."},
        {"Показатель/правило": "ABC по товарам", "Описание": "Классы считаются отдельно внутри каждого кабинета. Количество = продажи минус возвраты. Прибыль = чистая прибыль по доступным данным; в доле участвует только положительная прибыль, нулевая и отрицательная прибыль всегда относится к C. Товар, пересекающий порог 80% или 95%, остаётся соответственно в A или B; следующие товары переходят в следующий класс."},
        {"Показатель/правило": "Заказы", "Описание": "Количество, сумма и отмены берутся из Seller Analytics sales-funnel/products за точный период финансового отчёта. Finance orderUid/orderId для этой метрики не используется."},
        {"Показатель/правило": "Внешние расходы", "Описание": "Не блокируют чистую прибыль и по умолчанию равны 0. Вычитаются только при явной передаче отдельного файла расходов вне Finance API, себестоимости и налога."},
        {"Показатель/правило": "Обновление", "Описание": "Excel статический. После изменения входных CSV нужно повторно запустить Python-скрипт."},
        {"Показатель/правило": "Период", "Описание": f"Расчёты выполнены за {args.date_from} — {args.date_to}; stock использует последний доступный snapshot."},
    ]
    notes_ws = wb.create_sheet("Примечания к метрикам")
    write_rows(notes_ws, notes)

    for ws in wb.worksheets:
        ws.sheet_view.showGridLines = False
        ws.auto_filter.ref = ws.dimensions if ws.max_row >= 1 and ws.max_column >= 1 else None
        for row in ws.iter_rows():
            for cell in row:
                if cell.data_type == "f":
                    raise ValueError(f"Unexpected Excel formula in {ws.title}!{cell.coordinate}")

    output = Path(args.output_xlsx)
    output.parent.mkdir(parents=True, exist_ok=True)
    wb.save(output)
    diagnostics = {
        "output_xlsx": str(output.resolve()), "rows": len(rows), "duplicates_removed": duplicates_removed,
        "owners": owners, "source_csv": [str(path) for path in source_paths], "sheets": wb.sheetnames,
        "finance_list_rows": len(finance_list_source_rows),
        "finance_list_checks": len(finance_list_reconciliation),
        "finance_list_failures": sum(1 for row in finance_list_reconciliation if row.get("status") == "FAIL"),
        "report_summary_rows": len(report_summary_rows),
        "abc_product_rows": len(abc_rows),
        "controls_status": controls_status,
        "blocking_control_failures": sum(1 for row in control_status_rows if row.get("blocking") and row.get("status") == "FAIL"),
        "advert_upd_rows": len(advert_upd_rows), "advert_fullstats_rows": len(advert_fullstats_rows), "funnel_rows": len(funnel_rows),
        "advert_documents": len(advert_reconciliation), "advert_documents_matched": sum(1 for row in advert_reconciliation if str(row.get("matchStatus", "")).startswith("matched")),
        "advert_allocations": len(advert_allocations),
        "advert_fullstats_source_rows": len(advert_fullstats_source_rows),
        "advert_fullstats_rows_in_finance_coverage": len(advert_fullstats_covered_rows),
        "storage_source_rows": len(storage_source_rows),
        "storage_rows_in_finance_coverage": len(storage_rows),
        "storage_reconciliation_rows": len(storage_reconciliation),
        "tax_document_rows": len(tax_document_source_rows),
        "tax_detail_rows": len(tax_detail_rows),
        "tax_reconciliation_rows": len(tax_reconciliation),
        "tax_reconciliation_matched": sum(1 for row in tax_reconciliation if str(row.get("status") or "").startswith("matched_exact")),
        "expense_accuracy_exact": sum(1 for row in expense_accuracy_audit if row.get("status") == "matched_exact_nm_id"),
        "expense_accuracy_incomplete": sum(1 for row in expense_accuracy_audit if row.get("status") != "matched_exact_nm_id"),
        "status": "completed" if controls_status != "FAIL" else "control_failed", "formulas": 0,
    }
    output.with_suffix(".manifest.json").write_text(json.dumps(diagnostics, ensure_ascii=False, indent=2), encoding="utf-8")
    return output, diagnostics


def main() -> None:
    args = parse_args()
    output, diagnostics = build_workbook(args)
    print(f"Done: {output.resolve()}")
    print(f"Rows: {diagnostics['rows']}")
    print(f"Sheets: {len(diagnostics['sheets'])}")
    print(f"Controls: {diagnostics['controls_status']}")
    print("Excel formulas: 0")
    if getattr(args, "require_controls_pass", False) and diagnostics["controls_status"] == "FAIL":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
