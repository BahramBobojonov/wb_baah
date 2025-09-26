from typing import Optional

from sqlmodel import SQLModel, Field


class ReportSummary(SQLModel, table=True):
    __tablename__ = "report_summary"
    __table_args__ = {"schema": "wb"}

    realizationreport_id: int = Field(primary_key=True, index=True)

    prodazha_do_komissii: Optional[float] = None
    vozvrat_do_komissii: Optional[float] = None
    prodazha_posle_komissii: Optional[float] = None
    vozvrat_posle_komissii: Optional[float] = None
    acquiring_fee_sum: Optional[float] = None
    korrektirovka_ekvayringa: Optional[float] = None
    kompensaciya_pri_vozvrate: Optional[float] = None
    kompensaciya_uscherba_prodazha: Optional[float] = None
    kompensaciya_uscherba_vozvrat: Optional[float] = None
    oplata_braka: Optional[float] = None
    chastichnaya_kompensaciya_braka: Optional[float] = None
    kompensaciya_braka: Optional[float] = None
    kompensaciya_podmenennogo_tovara: Optional[float] = None
    oplata_poteryannogo_tovara: Optional[float] = None
    kompensaciya_poteryannogo_tovara: Optional[float] = None
    oplata_po_itogam_inventarizacii: Optional[float] = None
    avansovaya_oplata_bez_dvizheniya_prodazha: Optional[float] = None
    avansovaya_oplata_bez_dvizheniya_vozvrat: Optional[float] = None
    komissia: Optional[float] = None
    margin_after_commission: Optional[float] = None
    k_perechisleniyu_za_tovar: Optional[float] = None

    logistics_total: Optional[float] = None
    logistics_count: Optional[int] = None
    logistics_storno_count: Optional[int] = None
    correction_count: Optional[int] = None
    logistics_return_positive_total: Optional[float] = None
    logistics_return_positive_count: Optional[int] = None
    bonus_return_total: Optional[float] = None
    bonus_return_count: Optional[int] = None
    logistics_positive_total: Optional[float] = None
    penalties_total: Optional[float] = None
    additional_payment_total: Optional[float] = None
    storage_fee_total: Optional[float] = None
    storage_recalculation_total: Optional[float] = None
    storage_correction_total: Optional[float] = None
    acceptance_total: Optional[float] = None
    acceptance_recalculation_total: Optional[float] = None
    deduction_total: Optional[float] = None
    deduction_negative_total: Optional[float] = None
    deduction_positive_total: Optional[float] = None
    deduction_writeoff_total: Optional[float] = None
    deduction_adv_total: Optional[float] = None
    deduction_other_total: Optional[float] = None
    total_to_transfer: Optional[float] = None
    net_retail_amount: Optional[float] = None
    net_amount_after_vat: Optional[float] = None
    tax_to_pay: Optional[float] = None
    vat_amount: Optional[float] = None
    profit_after_all: Optional[float] = None


