from __future__ import annotations

import tempfile
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

from openpyxl import load_workbook

import build_wb_finance_excel_report as report
import run_wb_finance_all3_excel as runner
import run_wb_finance_sales_reports as collector


class WbFinanceExcelTest(unittest.TestCase):
    def test_product_abc_is_separate_by_cabinet_and_nonpositive_profit_is_c(self):
        rows = [
            {"cabinet": "main", "nm_id": "1", "Продажи": 80, "Возвраты": 0, "Чистая прибыль по доступным данным": 100},
            {"cabinet": "main", "nm_id": "2", "Продажи": 15, "Возвраты": 0, "Чистая прибыль по доступным данным": -5},
            {"cabinet": "main", "nm_id": "3", "Продажи": 5, "Возвраты": 0, "Чистая прибыль по доступным данным": 20},
            {"cabinet": "second", "nm_id": "4", "Продажи": 1, "Возвраты": 0, "Чистая прибыль по доступным данным": 1},
        ]
        result = report.build_product_abc_rows(rows)
        by_key = {(row["cabinet"], row["nmId"]): row for row in result}

        self.assertEqual(by_key[("main", "1")]["ABC количества"], "A")
        self.assertEqual(by_key[("main", "2")]["ABC количества"], "B")
        self.assertEqual(by_key[("main", "3")]["ABC количества"], "C")
        self.assertEqual(by_key[("main", "2")]["ABC прибыли"], "C")
        self.assertEqual(by_key[("second", "4")]["ABC итог"], "AA")
        self.assertEqual([row["nmId"] for row in result if row["cabinet"] == "main"], ["1", "2", "3"])
        self.assertEqual(by_key[("main", "1")]["Ранг по количеству"], 1)
        self.assertAlmostEqual(sum(row["Доля количества"] for row in result if row["cabinet"] == "main"), 1.0)
        self.assertAlmostEqual(sum(row["Доля прибыли"] for row in result if row["cabinet"] == "main"), 1.0)

    def test_load_env_file_does_not_override_existing_value(self):
        import os

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ".env"
            path.write_text("WB_FINANCE_TEST_TOKEN=file-secret\n", encoding="utf-8")
            os.environ["WB_FINANCE_TEST_TOKEN"] = "process-secret"
            names = collector.load_env_file(path)
        self.assertEqual(names, ["WB_FINANCE_TEST_TOKEN"])
        self.assertEqual(os.environ["WB_FINANCE_TEST_TOKEN"], "process-secret")

    def test_finance_list_reconciles_every_accounting_category_and_bank_payment(self):
        finance = [
            {
                "token_owner": "third", "reportId": "101", "reportType": "1",
                "dateFrom": "2026-07-13", "dateTo": "2026-07-19", "docTypeName": "Продажа",
                "retailAmount": "100", "forPay": "80", "deliveryService": "10", "paidStorage": "2",
                "paidAcceptance": "1", "deduction": "3", "penalty": "4", "additionalPayment": "5",
            },
            {
                "token_owner": "third", "reportId": "101", "reportType": "1",
                "dateFrom": "2026-07-13", "dateTo": "2026-07-19", "docTypeName": "Возврат",
                "retailAmount": "20", "forPay": "15",
            },
        ]
        listed = [{
            "token_owner": "third", "reportId": "101", "reportType": "1",
            "dateFrom": "2026-07-13", "dateTo": "2026-07-19",
            "retailAmountSum": "80", "forPaySum": "65", "deliveryServiceSum": "10",
            "paidStorageSum": "2", "paidAcceptanceSum": "1", "deductionSum": "3",
            "penaltySum": "4", "additionalPaymentSum": "5", "cashbackAmountSum": "0",
            "cashbackDiscountSum": "0", "cashbackCommissionChangeSum": "0", "bankPaymentSum": "40",
        }]
        reconciliation = report.build_finance_list_reconciliation(finance, listed)
        self.assertEqual({row["status"] for row in reconciliation}, {"PASS"})
        self.assertEqual(next(row for row in reconciliation if row["category"] == "Итого к оплате")["detailAmount"], 40.0)

    def test_finance_list_bank_payment_includes_cashback_adjustments(self):
        finance = [{
            "token_owner": "second", "reportId": "101", "reportType": "1",
            "dateFrom": "2026-07-13", "dateTo": "2026-07-19", "docTypeName": "Продажа",
            "retailAmount": "100", "forPay": "80", "cashbackAmount": "-10",
            "cashbackCommissionChange": "-2",
        }]
        listed = [{
            "token_owner": "second", "reportId": "101", "reportType": "1",
            "dateFrom": "2026-07-13", "dateTo": "2026-07-19", "retailAmountSum": "100",
            "forPaySum": "80", "deliveryServiceSum": "0", "paidStorageSum": "0",
            "paidAcceptanceSum": "0", "deductionSum": "0", "penaltySum": "0",
            "additionalPaymentSum": "0", "cashbackAmountSum": "-10", "cashbackDiscountSum": "0",
            "cashbackCommissionChangeSum": "-2", "paymentSchedule": "0", "bankPaymentSum": "92",
        }]
        reconciliation = report.build_finance_list_reconciliation(finance, listed)
        bank = next(row for row in reconciliation if row["category"] == "Итого к оплате")
        self.assertEqual(bank["status"], "PASS")
        self.assertEqual(bank["detailAmount"], 92.0)

    def test_control_status_blocks_mismatch_but_not_delayed_document(self):
        list_checks = [{
            "cabinet": "third", "reportId": "1", "category": "Продажа", "listAmount": 100,
            "detailAmount": 99, "difference": -1, "tolerance": 0.01, "status": "FAIL",
            "blocking": True, "note": "mismatch",
        }]
        tax_checks = [{
            "cabinet": "third", "reportId": "1", "taxBase": 100,
            "redemptionDocumentAmount": None, "difference": None,
            "status": "calculated_finance_document_missing",
        }]
        rows, status = report.build_control_status_rows(list_checks, [], tax_checks)
        self.assertEqual(status, "FAIL")
        self.assertEqual(next(row for row in rows if row["controlGroup"] == "Документы")["status"], "WAITING_DOCUMENT")

        list_checks[0].update({"detailAmount": 100, "difference": 0, "status": "PASS", "blocking": False})
        _rows, status = report.build_control_status_rows(list_checks, [], tax_checks)
        self.assertEqual(status, "PASS_WITH_WAITING_DOCUMENTS")

    def test_report_summary_has_one_row_per_report_without_product_detail(self):
        finance = [
            {
                "token_owner": "third", "reportId": "101", "reportType": "1",
                "dateFrom": "2026-07-13", "dateTo": "2026-07-19", "rrDate": "2026-07-15",
                "nmId": "111", "docTypeName": "Продажа", "sellerOperName": "Продажа",
                "quantity": "1", "retailAmount": "100", "forPay": "80",
            },
            {
                "token_owner": "third", "reportId": "101", "reportType": "1",
                "dateFrom": "2026-07-13", "dateTo": "2026-07-19", "rrDate": "2026-07-15",
                "nmId": "222", "docTypeName": "Продажа", "sellerOperName": "Продажа",
                "quantity": "1", "retailAmount": "200", "forPay": "160",
            },
            {
                "token_owner": "third", "reportId": "202", "reportType": "2",
                "dateFrom": "2026-07-13", "dateTo": "2026-07-19", "rrDate": "2026-07-16",
                "nmId": "333", "docTypeName": "Продажа", "sellerOperName": "Продажа",
                "quantity": "1", "retailAmount": "50", "forPay": "40",
            },
        ]
        list_checks = [
            {"cabinet": "third", "reportId": report_id, "listField": "bankPaymentSum",
             "listAmount": amount, "detailAmount": amount, "difference": 0, "status": "PASS"}
            for report_id, amount in (("101", 240), ("202", 40))
        ]
        tax_detail = [
            {"cabinet": "third", "reportId": "101", "date": date(2026, 7, 15), "taxBase": 300, "taxRate": 0.06, "taxAmount": 18},
            {"cabinet": "third", "reportId": "202", "date": date(2026, 7, 16), "taxBase": 40, "taxRate": 0.06, "taxAmount": 2.4},
        ]
        tax_checks = [
            {"cabinet": "third", "reportId": "101", "status": "matched_exact"},
            {"cabinet": "third", "reportId": "202", "status": "calculated_finance_document_missing"},
        ]
        rows, _units = report.build_report_summary_rows(
            finance, {}, [{"taxRate": "6"}], tax_detail, list_checks, tax_checks,
        )
        self.assertEqual(len(rows), 2)
        by_report = {row["reportId"]: row for row in rows}
        self.assertEqual(by_report["101"]["Реализация"], 300.0)
        self.assertEqual(by_report["101"]["financeListStatus"], "PASS")
        self.assertEqual(by_report["202"]["documentStatus"], "WAITING_DOCUMENT")

    def test_report_summary_shows_account_paid_advertising_outside_finance_report_id(self):
        finance = [{
            "token_owner": "third", "reportId": "101", "reportType": "1",
            "dateFrom": "2026-07-13", "dateTo": "2026-07-19", "rrDate": "2026-07-15",
            "nmId": "111", "docTypeName": "Продажа", "quantity": "1", "retailAmount": "100", "forPay": "80",
        }]
        allocations = [{
            "cabinet": "third", "date": date(2026, 7, 18), "nmId": "111",
            "documentNumber": "307228374", "amount": 4695,
        }, {
            "cabinet": "third", "date": date(2026, 7, 12), "nmId": "111",
            "documentNumber": "307228374", "amount": 252,
        }]
        reconciliation = [{
            "cabinet": "third", "documentNumber": "307228374",
            "matchStatus": "upd_account_payment_no_finance",
        }]
        rows, _units = report.build_report_summary_rows(
            finance, {("dummy", "dummy"): []},
            [{"cabinet": "third", "taxRate": "6", "taxBaseMode": "net_retail"}],
            [], [], [], allocations, reconciliation,
        )
        outside = next(row for row in rows if row["reportId"] == "AD-UPD-307228374")
        self.assertEqual(outside["Реклама"], 4695.0)
        self.assertEqual(outside["Чистая прибыль по доступным данным"], -4695.0)
        self.assertEqual(outside["dateFrom"], date(2026, 7, 18))
        self.assertEqual(outside["financeListStatus"], "NOT_APPLICABLE")

    def test_calculation_preserves_signed_api_values(self):
        rows = [
            {"token_owner": "third", "nmId": "1", "docTypeName": "Продажа", "quantity": "2", "retailAmount": "1000", "retailPrice": "600", "forPay": "800", "rrDate": "2026-06-29", "orderUid": "a"},
            {"token_owner": "third", "nmId": "1", "docTypeName": "Возврат", "quantity": "1", "retailAmount": "500", "forPay": "400", "rrDate": "2026-06-29", "orderUid": "b"},
        ]
        metrics = report.calculate_metrics(rows, {}, [], [], [], [], date(2026, 6, 29), date(2026, 6, 29))
        by_name = {row["Название показателя"]: row for row in metrics}
        self.assertEqual(by_name["Реализация"]["Значение"], 500.0)
        self.assertEqual(by_name["Продажи"]["Значение"], 2.0)
        self.assertEqual(by_name["Возвраты"]["Значение"], 1.0)

    def test_owner_specific_tax_rates(self):
        settings = [
            {"cabinet": "main", "taxRate": "6", "dateFrom": "2026-01-01"},
            {"cabinet": "second", "taxRate": "12", "dateFrom": "2026-01-01"},
            {"cabinet": "third", "taxRate": "6", "dateFrom": "2026-01-01"},
        ]
        self.assertEqual(report.tax_rate_for("main", date(2026, 7, 15), settings), report.Decimal("0.06"))
        self.assertEqual(report.tax_rate_for("second", date(2026, 7, 15), settings), report.Decimal("0.12"))
        self.assertEqual(report.tax_rate_for("third", date(2026, 7, 15), settings), report.Decimal("0.06"))

    def test_service_rows_with_zero_nm_id_are_not_product_realization(self):
        rows = [
            {"token_owner": "third", "nmId": "123", "docTypeName": "Продажа", "quantity": "1", "retailAmount": "100", "rrDate": "2026-06-29"},
            {"token_owner": "third", "nmId": "0", "docTypeName": "", "retailAmount": "999", "sellerOperName": "Удержание", "rrDate": "2026-06-29"},
        ]
        metrics = report.calculate_metrics(rows, {}, [], [], [], [], date(2026, 6, 29), date(2026, 6, 29))
        by_name = {row["Название показателя"]: row for row in metrics}
        self.assertEqual(by_name["Реализация"]["Значение"], 100.0)
        self.assertFalse(report.has_product(rows[1]))

    def test_advertising_links_use_document_number_from_finance_reason(self):
        finance = [{
            "token_owner": "main", "rrDate": "2026-07-01", "bonusTypeName": "Оказание услуг «WB Продвижение», документ №305073924", "deduction": "2000"
        }]
        upd = [
            {"token_owner": "main", "updNum": "305073924", "updTime": "2026-07-01", "updSum": "1200", "advertId": "10", "campName": "A", "raw_hash": "1"},
            {"token_owner": "main", "updNum": "305073924", "updTime": "2026-07-01", "updSum": "800", "advertId": "20", "campName": "B", "raw_hash": "2"},
        ]
        fullstats = [
            {"token_owner": "main", "advertId": "10", "nmId": "111", "date": "2026-07-01", "nm_sum": "30"},
            {"token_owner": "main", "advertId": "10", "nmId": "222", "date": "2026-07-01", "nm_sum": "70"},
            {"token_owner": "main", "advertId": "20", "nmId": "333", "date": "2026-07-01", "nm_sum": "10"},
        ]
        reconciliation, allocations = report.build_advertising_links(finance, upd, fullstats)
        self.assertEqual(reconciliation[0]["matchStatus"], "matched_exact")
        self.assertAlmostEqual(sum(row["amount"] for row in allocations), 2000.0)
        by_nm = {row["nmId"]: row["amount"] for row in allocations}
        self.assertAlmostEqual(by_nm["111"], 360.0)
        self.assertAlmostEqual(by_nm["222"], 840.0)
        self.assertAlmostEqual(by_nm["333"], 800.0)

    def test_finance_posting_date_keeps_full_upd_in_product_period(self):
        finance = [{
            "token_owner": "second", "reportId": "785695429", "dateFrom": "2026-07-13",
            "dateTo": "2026-07-19", "rrDate": "2026-07-19", "deduction": "57990",
            "bonusTypeName": "Оказание услуг «WB Продвижение», документ №307192992",
        }]
        upd = [
            {"token_owner": "second", "updNum": "307192992", "updTime": "2026-07-12T23:59:59+03:00",
             "updSum": "3054", "advertId": "10", "raw_hash": "previous-boundary"},
            {"token_owner": "second", "updNum": "307192992", "updTime": "2026-07-13T12:00:00+03:00",
             "updSum": "54936", "advertId": "20", "raw_hash": "current-period"},
        ]
        fullstats = [
            {"token_owner": "second", "advertId": "10", "nmId": "111", "date": "2026-07-12", "nm_sum": "100"},
            # nmId 222 deliberately has advertising but no sale/order row.
            {"token_owner": "second", "advertId": "20", "nmId": "222", "date": "2026-07-13", "nm_sum": "100"},
        ]
        reconciliation, allocations = report.build_advertising_links(finance, upd, fullstats)

        self.assertEqual(reconciliation[0]["recognitionDate"], date(2026, 7, 19))
        self.assertEqual({row["date"] for row in allocations}, {date(2026, 7, 19)})
        self.assertEqual({row["consumptionDate"] for row in allocations}, {date(2026, 7, 12), date(2026, 7, 13)})
        self.assertAlmostEqual(sum(row["amount"] for row in allocations), 57990.0)
        self.assertAlmostEqual(sum(row["amount"] for row in allocations if row["nmId"] == "222"), 54936.0)

    def test_breakdown_reconciliation_rejects_missing_sku_expense(self):
        report_rows = [{"cabinet": "second", "Реклама": 57990.0}]
        bad_rows = [{"cabinet": "second", "Реклама": 54936.0}]
        checks = report.build_breakdown_reconciliation(
            report_rows,
            {"BI SKU Period": bad_rows},
        )
        advertising_check = next(row for row in checks if row["metric"] == "Реклама")
        self.assertEqual(advertising_check["status"], "FAIL")
        self.assertEqual(advertising_check["difference"], -3054.0)

    def test_advertising_document_without_same_day_fullstats_is_not_split_equally(self):
        finance = [{
            "token_owner": "main", "rrDate": "2026-07-01",
            "bonusTypeName": "Оказание услуг «WB Продвижение», документ №305073924", "deduction": "100",
        }]
        upd = [{
            "token_owner": "main", "updNum": "305073924", "updTime": "2026-07-01",
            "updSum": "100", "advertId": "10", "campName": "A", "raw_hash": "1",
        }]
        fullstats = [
            {"token_owner": "main", "advertId": "10", "nmId": "111", "date": "2026-06-30", "nm_sum": "50"},
            {"token_owner": "main", "advertId": "10", "nmId": "222", "date": "2026-06-30", "nm_sum": "50"},
        ]
        _reconciliation, allocations = report.build_advertising_links(finance, upd, fullstats)
        self.assertEqual(len(allocations), 1)
        self.assertEqual(allocations[0]["nmId"], "")
        self.assertEqual(allocations[0]["allocationMethod"], "unallocated_no_fullstats_nm_day")

    def test_advertising_finance_difference_does_not_scale_upd(self):
        finance = [{
            "token_owner": "main", "deduction": "120", "rrDate": "2026-07-01",
            "bonusTypeName": "Продвижение: оказание услуг, документ № 305073924",
        }]
        upd = [{
            "token_owner": "main", "updNum": "305073924", "updTime": "2026-07-01",
            "updSum": "100", "advertId": "10", "campName": "A", "raw_hash": "1",
        }]
        fullstats = [{
            "token_owner": "main", "advertId": "10", "nmId": "111", "date": "2026-07-01", "nm_sum": "50",
        }]
        reconciliation, allocations = report.build_advertising_links(finance, upd, fullstats)
        self.assertEqual(reconciliation[0]["matchStatus"], "finance_difference_upd_exact")
        self.assertEqual(allocations[0]["amount"], 100.0)

    def test_account_paid_upd_is_expensed_without_finance_deduction(self):
        upd = [{
            "token_owner": "third", "updNum": "307228374", "updTime": "2026-07-18",
            "updSum": "4695", "advertId": "10", "paymentType": "Счет", "raw_hash": "upd-1",
        }]
        fullstats = [
            {"token_owner": "third", "advertId": "10", "nmId": "111", "date": "2026-07-18", "nm_sum": "30"},
            {"token_owner": "third", "advertId": "10", "nmId": "222", "date": "2026-07-18", "nm_sum": "70"},
        ]
        reconciliation, allocations = report.build_advertising_links([], upd, fullstats)
        self.assertEqual(reconciliation[0]["matchStatus"], "upd_account_payment_no_finance")
        self.assertEqual(reconciliation[0]["financeDeduction"], 0.0)
        self.assertIsNone(reconciliation[0]["difference"])
        self.assertAlmostEqual(sum(row["amount"] for row in allocations), 4695.0)
        self.assertEqual({row["date"] for row in allocations}, {date(2026, 7, 18)})

    def test_funnel_is_order_source_and_nominal_commission_uses_retail_price(self):
        finance = [{
            "token_owner": "third", "nmId": "111", "docTypeName": "Продажа", "sellerOperName": "Продажа",
            "quantity": "1", "retailAmount": "100", "retailPrice": "150", "commissionPercent": "20",
            "forPay": "80", "rrDate": "2026-07-18", "orderUid": "finance-row-does-not-count",
        }]
        funnel = [{
            "token_owner": "third", "nmId": "111", "request_selected_start": "2026-07-13",
            "request_selected_end": "2026-07-19", "selected_orderCount": "2", "selected_orderSum": "2801",
            "selected_cancelCount": "0", "selected_cancelSum": "0",
        }]
        advertising = [{"cabinet": "third", "nmId": "111", "date": "2026-07-18", "amount": "280.1"}]
        metrics = report.calculate_metrics(
            finance, {}, advertising, [], [], [], date(2026, 7, 13), date(2026, 7, 19), funnel_rows=funnel,
        )
        by_name = {row["Название показателя"]: row["Значение"] for row in metrics}
        self.assertEqual(by_name["Заказы"], 2.0)
        self.assertEqual(by_name["Заказы, сумма"], 2801.0)
        self.assertEqual(by_name["Номинальная комиссия"], 30.0)
        self.assertAlmostEqual(by_name["ДРР по заказам"], 0.1)

    def test_daily_period_boundary_rule(self):
        date_from, date_to = date(2026, 7, 13), date(2026, 7, 19)
        days = [date(2026, 7, 12), date(2026, 7, 13), date(2026, 7, 19), date(2026, 7, 20)]
        self.assertEqual([day for day in days if date_from <= day <= date_to], [date_from, date_to])

    def test_exact_common_expense_requires_finance_reconciliation(self):
        finance = [{
            "token_owner": "main", "nmId": "0", "dateFrom": "2026-06-29", "dateTo": "2026-07-05",
            "rrDate": "2026-07-05", "paidAcceptance": "10.00",
        }]
        exact = [{
            "token_owner": "main", "date": date(2026, 7, 1), "nmId": "123",
            "expenseField": "paidAcceptance", "expenseType": "paid_acceptance", "amount": 10.0,
        }]
        allocated, audit = report.match_exact_common_expenses(finance, exact)
        self.assertEqual(len(allocated), 1)
        self.assertEqual(allocated[0]["nmId"], "123")
        self.assertEqual(audit[0]["status"], "matched_exact_detail")

        exact[0]["amount"] = 9.50
        allocated, audit = report.match_exact_common_expenses(finance, exact)
        self.assertEqual(allocated, [])
        self.assertEqual(audit[0]["status"], "unallocated_detail_mismatch")

    def test_common_amount_without_product_key_is_kept_in_explicit_cabinet_bucket(self):
        finance = [
            {
                "token_owner": "second", "reportId": "793086775", "reportType": "1",
                "dateFrom": "2026-07-20", "dateTo": "2026-07-26", "rrDate": "2026-07-22",
                "nmId": "0", "deduction": "-2106.31", "sellerOperName": "Удержание",
                "bonusTypeName": "Добровольная выплата за товары, документ №2196150",
            },
            {
                "token_owner": "third", "reportId": "792737311", "reportType": "1",
                "dateFrom": "2026-07-20", "dateTo": "2026-07-26", "rrDate": "2026-07-25",
                "nmId": "0", "additionalPayment": "3822.15", "sellerOperName": "Удержание",
                "bonusTypeName": "Остаток по минимальному платежу",
            },
        ]

        allocated, audit = report.match_exact_common_expenses(finance, [])

        self.assertEqual(len(allocated), 2)
        by_owner = {row["token_owner"]: row for row in allocated}
        self.assertEqual(by_owner["second"]["nmId"], "__CABINET_LEVEL__")
        self.assertEqual(by_owner["second"]["deduction"], "-2106.31")
        self.assertEqual(by_owner["third"]["nmId"], "__CABINET_LEVEL__")
        self.assertEqual(by_owner["third"]["additionalPayment"], "3822.15")
        self.assertTrue(all(row["allocationMethod"] == "exact_cabinet_level_no_product_key" for row in allocated))
        self.assertTrue(all(row["status"] == "matched_exact_cabinet_level" for row in audit))

    def test_type2_tax_base_uses_redemption_document_when_available(self):
        finance = [
            {
                "token_owner": "main", "reportId": "1", "reportType": "1", "dateFrom": "2026-06-29", "dateTo": "2026-07-05",
                "rrDate": "2026-07-01", "nmId": "111", "vendorCode": "A", "docTypeName": "Продажа",
                "sellerOperName": "Продажа", "quantity": "1", "retailAmount": "100", "forPay": "80",
            },
            {
                "token_owner": "main", "reportId": "2", "reportType": "2", "dateFrom": "2026-06-29", "dateTo": "2026-07-05",
                "rrDate": "2026-07-02", "nmId": "222", "vendorCode": "B", "docTypeName": "Продажа",
                "sellerOperName": "Продажа", "quantity": "2", "retailAmount": "200", "forPay": "160",
            },
        ]
        documents = [
            {
                "token_owner": "main", "report_type": "redemption_notification", "redemption_number": "2",
                "date": "2026-06-29", "article": "B", "item_name": "Product B", "quantity": "2", "amount": "150",
            },
            {
                "token_owner": "main", "report_type": "weekly_sales", "report_number": "1",
                "item_name": "Всего стоимость реализованного товара", "amount": "100",
            },
        ]
        details, reconciliation = report.build_tax_details(
            finance, documents, [{"taxRate": "6"}], [], [], [],
        )
        by_report = {row["reportId"]: row for row in details}
        self.assertEqual(by_report["1"]["taxBase"], 100.0)
        self.assertEqual(by_report["1"]["taxAmount"], 6.0)
        self.assertEqual(by_report["2"]["taxBase"], 150.0)
        self.assertEqual(by_report["2"]["taxAmount"], 9.0)
        self.assertEqual(
            {row["status"] for row in reconciliation},
            {"matched_exact"},
        )

    def test_daily_tax_reports_link_to_weekly_documents_by_week(self):
        finance = [
            {
                "token_owner": "third", "reportId": "daily-1", "reportType": "1",
                "dateFrom": "2026-06-01", "dateTo": "2026-06-01", "rrDate": "2026-06-01",
                "nmId": "111", "vendorCode": "A", "docTypeName": "Продажа",
                "sellerOperName": "Продажа", "quantity": "1", "retailAmount": "100", "forPay": "80",
            },
            {
                "token_owner": "third", "reportId": "daily-4", "reportType": "1",
                "dateFrom": "2026-06-04", "dateTo": "2026-06-04", "rrDate": "2026-06-04",
                "nmId": "111", "vendorCode": "A", "docTypeName": "Продажа",
                "sellerOperName": "Продажа", "quantity": "1", "retailAmount": "200", "forPay": "160",
            },
            {
                "token_owner": "third", "reportId": "daily-redemption", "reportType": "2",
                "dateFrom": "2026-06-19", "dateTo": "2026-06-19", "rrDate": "2026-06-19",
                "nmId": "222", "vendorCode": "B", "docTypeName": "Продажа",
                "sellerOperName": "Продажа", "quantity": "2", "retailAmount": "200", "forPay": "160",
            },
        ]
        documents = [
            {
                "token_owner": "third", "report_type": "weekly_sales", "report_number": "weekly-1",
                "date": "2026-06-01", "item_name": "Всего стоимость реализованного товара", "amount": "300",
            },
            {
                "token_owner": "third", "report_type": "redemption_notification", "redemption_number": "notice-1",
                "date": "2026-06-15", "article": "B", "item_name": "Product B", "quantity": "2", "amount": "150",
            },
        ]
        details, reconciliation = report.build_tax_details(
            finance, documents, [{"taxRate": "6"}], [], [], [],
        )
        by_report = {row["reportId"]: row for row in details}
        self.assertEqual(by_report["daily-1"]["taxBase"], 100.0)
        self.assertEqual(by_report["daily-4"]["taxBase"], 200.0)
        self.assertEqual(by_report["daily-redemption"]["taxBase"], 150.0)
        self.assertEqual(
            {row["status"] for row in reconciliation},
            {"matched_exact_week"},
        )

    def test_type2_tax_base_keeps_logistics_corrections(self):
        finance = [
            {
                "token_owner": "third", "reportId": "2", "reportType": "2",
                "dateFrom": "2026-07-13", "dateTo": "2026-07-19", "rrDate": "2026-07-15",
                "nmId": "1087244407", "docTypeName": "Продажа", "sellerOperName": "Продажа",
                "quantity": "1", "retailAmount": "840.22", "forPay": "583.84",
            },
            {
                "token_owner": "third", "reportId": "2", "reportType": "2",
                "dateFrom": "2026-07-13", "dateTo": "2026-07-19", "rrDate": "2026-07-15",
                "nmId": "1087244407", "sellerOperName": "Логистика", "deliveryService": "144.59",
            },
            {
                "token_owner": "third", "reportId": "2", "reportType": "2",
                "dateFrom": "2026-07-13", "dateTo": "2026-07-19", "rrDate": "2026-07-16",
                "nmId": "1087244407", "sellerOperName": "Логистика", "deliveryService": "220.69",
            },
        ]
        details, _ = report.build_tax_details(finance, [], [{"taxRate": "6"}], [], [], [])
        self.assertAlmostEqual(sum(row["taxBase"] for row in details), 218.56)
        self.assertAlmostEqual(sum(row["taxAmount"] for row in details), 13.1136)
        self.assertEqual(
            {row["taxBaseMethod"] for row in details},
            {"finance_report_type2_provisional_document_missing"},
        )

    def test_type2_document_zeros_logistics_only_rows_without_redemption_item(self):
        finance = [
            {
                "token_owner": "main", "reportId": "2", "reportType": "2",
                "dateFrom": "2026-07-13", "dateTo": "2026-07-19", "rrDate": "2026-07-15",
                "nmId": "111", "vendorCode": "A", "docTypeName": "Продажа",
                "sellerOperName": "Продажа", "quantity": "1", "forPay": "80",
            },
            {
                "token_owner": "main", "reportId": "2", "reportType": "2",
                "dateFrom": "2026-07-13", "dateTo": "2026-07-19", "rrDate": "2026-07-16",
                "nmId": "222", "vendorCode": "B", "sellerOperName": "Логистика",
                "deliveryService": "10",
            },
        ]
        documents = [{
            "token_owner": "main", "report_type": "redemption_notification",
            "redemption_number": "2", "date": "2026-07-13", "article": "A",
            "quantity": "1", "amount": "75",
        }]

        details, reconciliation = report.build_tax_details(
            finance, documents, [{"taxRate": "6"}], [], [], [],
        )

        self.assertEqual(sum(row["taxBase"] for row in details), 75.0)
        logistics_row = next(row for row in details if row["nmId"] == "222")
        self.assertEqual(logistics_row["taxBase"], 0.0)
        self.assertEqual(logistics_row["taxBaseMethod"], "redemption_document_no_product_item")
        self.assertEqual(reconciliation[0]["status"], "matched_exact")

    def test_paid_storage_uses_exact_product_detail_instead_of_revenue_allocation(self):
        finance = [{
            "token_owner": "main", "nmId": "123", "docTypeName": "", "paidStorage": "10.00",
            "rrDate": "2026-06-29", "dateFrom": "2026-06-29", "dateTo": "2026-07-05",
        }]
        storage = [
            {"token_owner": "main", "nmId": "123", "date": "2026-06-29", "warehousePrice": "3.25"},
            {"token_owner": "main", "nmId": "456", "date": "2026-06-29", "warehousePrice": "6.77"},
        ]
        metrics = report.calculate_metrics(
            finance, {}, [], [], [], [], date(2026, 6, 29), date(2026, 7, 5),
            dimension="product", storage_rows=storage,
        )
        value_key = list(metrics[0])[2]
        source_key = list(metrics[0])[5]
        exact_storage = next(row for row in metrics if row[source_key] == "Seller Analytics API: paid_storage")
        self.assertEqual(exact_storage[value_key], 3.25)

        reconciliation = report.build_storage_reconciliation(finance, storage)
        self.assertAlmostEqual(reconciliation[0]["paidStorageDetail"], 10.02)
        self.assertAlmostEqual(reconciliation[0]["difference"], 0.02)

        allocated = report.allocate_common_expenses_to_products(finance, excluded_fields={"paidStorage"})
        self.assertEqual(allocated, [])

    def test_fullstats_advertising_keeps_exact_day_and_product_spend(self):
        finance = [{
            "token_owner": "third", "nmId": "0", "dateFrom": "2026-06-29", "dateTo": "2026-07-05",
            "rrDate": "2026-07-01", "deduction": "0",
        }]
        fullstats = [
            {"token_owner": "third", "advertId": "10", "nmId": "111", "date": "2026-06-30T00:00:00Z", "nm_sum": "12.34", "nm_views": "100"},
            {"token_owner": "third", "advertId": "10", "nmId": "222", "date": "2026-06-30T00:00:00Z", "nm_sum": "5.66", "nm_views": "50"},
            {"token_owner": "third", "advertId": "10", "nmId": "111", "date": "2026-07-06T00:00:00Z", "nm_sum": "9.99", "nm_views": "70"},
        ]
        detailed = report.build_fullstats_advertising_rows(fullstats)
        covered = report.storage_rows_with_finance_coverage(finance, detailed)
        self.assertEqual(len(covered), 2)
        self.assertEqual(sum(row["amount"] for row in covered), 18.0)
        self.assertEqual({row["nmId"] for row in covered}, {"111", "222"})
        self.assertEqual({row["date"] for row in covered}, {date(2026, 6, 30)})

    def test_storage_rows_tie_to_finance_without_sales_share(self):
        finance = [{
            "token_owner": "second", "dateFrom": "2026-07-13", "dateTo": "2026-07-19",
            "paidStorage": "10.00",
        }]
        storage = [
            {"token_owner": "second", "date": "2026-07-14", "nmId": "111", "warehousePrice": "6.003"},
            {"token_owner": "second", "date": "2026-07-15", "nmId": "222", "warehousePrice": "4.001"},
        ]
        adjusted = report.reconcile_storage_rows_to_finance(finance, storage)
        self.assertAlmostEqual(sum(float(row["warehousePrice"]) for row in adjusted), 10.0)
        changed = next(row for row in adjusted if row.get("reconciliationAdjustment"))
        self.assertEqual(changed["allocationMethod"], "paid_storage_exact_nm_plus_document_rounding_residual")
        self.assertAlmostEqual(float(changed["reconciliationAdjustment"]), -0.004)
        reconciliation = report.build_storage_reconciliation(finance, adjusted)
        self.assertEqual(reconciliation[0]["status"], "matched_exact")
        self.assertAlmostEqual(reconciliation[0]["paidStorageDetailRaw"], 10.004)
        self.assertAlmostEqual(reconciliation[0]["paidStorageDetail"], 10.0)

    def test_workbook_contains_no_formulas(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source.csv"
            source.write_text(
                "token_owner;rrdId;nmId;docTypeName;retailAmount;sellerOperName;quantity;rrDate;currency;raw_hash\n"
                "third;1;123;Продажа;100;Продажа;1;2026-06-29;RUB;abc\n",
                encoding="utf-8-sig",
            )
            output = root / "report.xlsx"
            args = type("Args", (), {
                "source_csv": [str(source)], "source_dir": "", "date_from": "2026-06-29", "date_to": "2026-06-29",
                "period": "daily", "output_xlsx": str(output), "unit_costs_csv": "", "operating_expenses_csv": "",
                "tax_settings_csv": "", "tax_rate_percent": 6.0, "advertising_csv": "", "stocks_csv": "",
            })()
            report.build_workbook(args)
            wb = load_workbook(output, data_only=False)
            formulas = [cell.coordinate for ws in wb.worksheets for row in ws.iter_rows() for cell in row if cell.data_type == "f"]
        self.assertEqual(formulas, [])

    def test_width_cost_assumption_and_six_percent_tax(self):
        rows = [{
            "token_owner": "main", "nmId": "123", "supplierArticle": "тюль лен 300х250",
            "docTypeName": "Продажа", "sellerOperName": "Продажа", "quantity": "2",
            "retailAmount": "1000", "forPay": "800", "rrDate": "2026-06-29",
        }]
        costs = report.load_costs([
            {"cost_category": "Себестоимость 2 м", "amount_rub": "300"},
            {"cost_category": "Себестоимость 3 м", "amount_rub": "350"},
        ])
        metrics = report.calculate_metrics(
            rows, costs, [], [], [{"taxRate": "6", "taxBaseMode": "net_retail"}], [],
            date(2026, 6, 29), date(2026, 6, 29),
        )
        by_name = {row["Название показателя"]: row for row in metrics}
        self.assertEqual(by_name["Себестоимость продаж"]["Значение"], 700.0)
        self.assertEqual(by_name["Налоги"]["Значение"], 60.0)

    def test_service_sale_row_does_not_break_cost_coverage(self):
        rows = [
            {"token_owner": "main", "nmId": "123", "supplierArticle": "тюль 200х250", "docTypeName": "Продажа", "quantity": "1", "retailAmount": "500", "forPay": "400", "rrDate": "2026-06-29"},
            {"token_owner": "main", "nmId": "0", "docTypeName": "Продажа", "quantity": "0", "retailAmount": "0", "forPay": "0", "rrDate": "2026-06-29"},
        ]
        costs = report.load_costs([{"cost_category": "Себестоимость 2 м", "amount_rub": "300"}])
        metrics = report.calculate_metrics(rows, costs, [], [], [{"taxRate": "6", "taxBaseMode": "net_retail"}], [], date(2026, 6, 29), date(2026, 6, 29))
        by_name = {row["Название показателя"]: row for row in metrics}
        self.assertEqual(by_name["Себестоимость продаж"]["Значение"], 300.0)

    def test_final_unit_economics_rules_multiply_sets_and_ignore_rebill(self):
        rows = [{
            "token_owner": "main", "nmId": "123", "supplierArticle": "тюль комплект 250х250 2 шт",
            "docTypeName": "Продажа", "sellerOperName": "Продажа", "quantity": "1",
            "retailAmount": "1000", "forPay": "900", "deliveryService": "100",
            "rebillLogisticCost": "500", "rrDate": "2026-06-29",
        }]
        costs = report.load_costs([
            {"cost_category": "__set_multiplier__", "amount_rub": "2"},
            {"cost_category": "Себестоимость 2 м", "amount_rub": "300"},
            {"cost_category": "Себестоимость 3 м", "amount_rub": "350"},
        ])
        metrics = report.calculate_metrics(rows, costs, [], [], [{"taxRate": "6", "taxBaseMode": "net_retail"}], [], date(2026, 6, 29), date(2026, 6, 29))
        by_name = {row["Название показателя"]: row for row in metrics}
        self.assertEqual(by_name["Себестоимость продаж"]["Значение"], 700.0)
        self.assertEqual(by_name["rebillLogisticCost справочно"]["Значение"], 500.0)
        self.assertEqual(by_name["Чистая прибыль по доступным данным"]["Значение"], 40.0)

    def test_main_second_manual_costs_use_width_and_product_kind(self):
        costs = report.load_costs([
            {"cabinet": "main", "cost_kind": "single", "width_cm": "400", "amount_rub": "420"},
            {"cabinet": "second", "cost_kind": "single", "width_cm": "400", "amount_rub": "420"},
            {"cabinet": "main", "cost_kind": "set", "width_cm": "400", "amount_rub": "840"},
            {"cost_category": "__set_multiplier__", "amount_rub": "2"},
            {"cost_category": "Себестоимость 4 м", "amount_rub": "999"},
        ])
        rows = [
            {"token_owner": "main", "nmId": "1", "supplierArticle": "400х230 тюль", "rrDate": "2026-07-01"},
            {"token_owner": "second", "nmId": "2", "supplierArticle": "400х260 тюль", "rrDate": "2026-07-01"},
            {"token_owner": "main", "nmId": "3", "supplierArticle": "400х250 комплект 2 шт", "rrDate": "2026-07-01"},
        ]
        self.assertEqual(report.unit_cost_for(rows[0], costs), Decimal("420"))
        self.assertEqual(report.unit_cost_for(rows[1], costs), Decimal("420"))
        self.assertEqual(report.unit_cost_for(rows[2], costs), Decimal("840"))

    def test_main_second_manual_costs_do_not_guess_missing_set_width(self):
        costs = report.load_costs([
            {"cabinet": "main", "cost_kind": "set", "width_cm": "400", "amount_rub": "840"},
            {"cost_category": "Себестоимость 6 м", "amount_rub": "1200"},
        ])
        row = {"token_owner": "main", "nmId": "1", "supplierArticle": "500х250 комплект 2 шт", "rrDate": "2026-07-01"}
        self.assertIsNone(report.unit_cost_for(row, costs))

    def test_partial_missing_costs_keep_known_profit_visible(self):
        rows = [
            {
                "token_owner": "main", "nmId": "1", "supplierArticle": "300х250",
                "docTypeName": "Продажа", "sellerOperName": "Продажа", "quantity": "1",
                "retailAmount": "1000", "forPay": "900", "rrDate": "2026-07-01",
            },
            {
                "token_owner": "main", "nmId": "2", "supplierArticle": "400х250",
                "docTypeName": "Продажа", "sellerOperName": "Продажа", "quantity": "1",
                "retailAmount": "1000", "forPay": "900", "rrDate": "2026-07-01",
            },
        ]
        costs = report.load_costs([
            {"cabinet": "main", "cost_kind": "single", "width_cm": "300", "amount_rub": "340"},
        ])
        metrics = report.calculate_metrics(
            rows, costs, [], [], [{"taxRate": "6", "taxBaseMode": "net_retail"}], [],
            date(2026, 7, 1), date(2026, 7, 1),
        )
        by_name = {row["Название показателя"]: row for row in metrics}
        self.assertEqual(by_name["Себестоимость продаж"]["Значение"], 340.0)
        self.assertEqual(by_name["Себестоимость продаж"]["Статус расчёта"], report.PARTIAL)
        self.assertEqual(by_name["Строк продаж без себестоимости"]["Значение"], 1.0)
        self.assertEqual(by_name["Чистая прибыль по доступным данным"]["Значение"], 1340.0)
        self.assertEqual(by_name["Чистая прибыль по доступным данным"]["Статус расчёта"], report.PARTIAL)

    def test_unit_costs_can_be_materialized_from_json_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = runner.write_config_unit_costs({
                "unit_costs_by_owner": {
                    "main": {"1 шт": {"300": 340}, "2 шт": {"300": 680, "400": None}},
                    "third": {"single": [{"width_cm": 200, "amount_rub": 310}]},
                }
            }, root)
            self.assertIsNotNone(path)
            rows = report.optional_rows(str(path))
            costs = report.load_costs(rows)
            self.assertEqual(report.unit_cost_for(
                {"token_owner": "main", "nmId": "1", "supplierArticle": "300х250", "rrDate": "2026-07-01"},
                costs,
            ), Decimal("340"))
            self.assertEqual(report.unit_cost_for(
                {"token_owner": "main", "nmId": "2", "supplierArticle": "300х250 комплект 2 шт", "rrDate": "2026-07-01"},
                costs,
            ), Decimal("680"))
            self.assertEqual(report.unit_cost_for(
                {"token_owner": "third", "nmId": "3", "supplierArticle": "200х250", "rrDate": "2026-07-01"},
                costs,
            ), Decimal("310"))
            self.assertIsNone(report.unit_cost_for(
                {"token_owner": "main", "nmId": "4", "supplierArticle": "400х250 комплект 2 шт", "rrDate": "2026-07-01"},
                costs,
            ))


if __name__ == "__main__":
    unittest.main()
