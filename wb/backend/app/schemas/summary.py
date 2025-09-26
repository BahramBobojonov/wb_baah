from typing import Optional, List
from pydantic import BaseModel, conint, confloat


class ReportSummaryOut(BaseModel):
    realizationreport_id: int
    prodazha_do_komissii: Optional[float] = None
    vozvrat_do_komissii: Optional[float] = None
    prodazha_posle_komissii: Optional[float] = None
    vozvrat_posle_komissii: Optional[float] = None
    komissia: Optional[float] = None
    margin_after_commission: Optional[float] = None
    k_perechisleniyu_za_tovar: Optional[float] = None
    logistics_total: Optional[float] = None
    penalties_total: Optional[float] = None
    storage_fee_total: Optional[float] = None
    deduction_total: Optional[float] = None
    total_to_transfer: Optional[float] = None
    net_retail_amount: Optional[float] = None
    net_amount_after_vat: Optional[float] = None
    tax_to_pay: Optional[float] = None
    vat_amount: Optional[float] = None
    profit_after_all: Optional[float] = None


class Pagination(BaseModel):
    page: int
    page_size: int
    total: int


class ReportSummaryListOut(BaseModel):
    items: List[ReportSummaryOut]
    pagination: Pagination


class KPIsOut(BaseModel):
    totals: dict
    averages: dict
    top: List[ReportSummaryOut]
    bottom: List[ReportSummaryOut]


class TimeseriesPoint(BaseModel):
    x: int
    total_to_transfer: Optional[float] = None
    profit_after_all: Optional[float] = None


class TimeseriesOut(BaseModel):
    points: List[TimeseriesPoint]


