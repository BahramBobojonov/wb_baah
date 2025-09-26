from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from slowapi.util import get_remote_address
from slowapi import Limiter
from fastapi import Request
from cachetools import TTLCache
from sqlalchemy import select, func, desc, asc
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.db import get_session
from ..models.report_summary import ReportSummary
from ..schemas.summary import (
    ReportSummaryOut,
    ReportSummaryListOut,
    Pagination,
    KPIsOut,
    TimeseriesOut,
    TimeseriesPoint,
)


router = APIRouter(prefix="/api", tags=["summary"])
_kpi_cache = TTLCache(maxsize=4, ttl=60)


@router.get("/summary/{id}", response_model=ReportSummaryOut)
async def get_summary(id: int, session: AsyncSession = Depends(get_session)):
    stmt = select(ReportSummary).where(ReportSummary.realizationreport_id == id)
    result = await session.execute(stmt)
    row = result.scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Report not found")
    return ReportSummaryOut(**row.dict())


@router.get("/summary", response_model=ReportSummaryListOut)
async def list_summary(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
    sort_by: str = Query("realizationreport_id"),
    sort_dir: str = Query("desc"),
    q: Optional[str] = Query(None),
    min_profit: Optional[float] = Query(None),
    max_profit: Optional[float] = Query(None),
    session: AsyncSession = Depends(get_session),
):
    stmt = select(ReportSummary)
    if q:
        try:
            q_id = int(q)
            stmt = stmt.where(ReportSummary.realizationreport_id == q_id)
        except ValueError:
            pass
    if min_profit is not None:
        stmt = stmt.where(ReportSummary.profit_after_all >= min_profit)
    if max_profit is not None:
        stmt = stmt.where(ReportSummary.profit_after_all <= max_profit)

    total = (await session.execute(select(func.count()).select_from(stmt.subquery()))).scalar() or 0

    sort_column = getattr(ReportSummary, sort_by, ReportSummary.realizationreport_id)
    order = desc(sort_column) if sort_dir.lower() == "desc" else asc(sort_column)
    stmt = stmt.order_by(order).offset((page - 1) * page_size).limit(page_size)

    rows = (await session.execute(stmt)).scalars().all()
    items = [ReportSummaryOut(**r.dict()) for r in rows]
    return ReportSummaryListOut(items=items, pagination=Pagination(page=page, page_size=page_size, total=total))


@router.get("/kpis", response_model=KPIsOut)
async def get_kpis(request: Request, limit: int = Query(10, ge=1, le=100), session: AsyncSession = Depends(get_session)):
    cached = _kpi_cache.get("kpis")
    if cached:
        return cached
    totals_stmt = select(
        func.sum(ReportSummary.prodazha_do_komissii),
        func.sum(ReportSummary.vozvrat_do_komissii),
        func.sum(ReportSummary.komissia),
        func.sum(ReportSummary.total_to_transfer),
        func.sum(ReportSummary.profit_after_all),
    )
    averages_stmt = select(func.avg(ReportSummary.margin_after_commission))

    totals_res = await session.execute(totals_stmt)
    t = totals_res.first()
    totals = {
        "prodazha_do_komissii": t[0] or 0.0,
        "vozvrat_do_komissii": t[1] or 0.0,
        "komissia": t[2] or 0.0,
        "total_to_transfer": t[3] or 0.0,
        "profit_after_all": t[4] or 0.0,
    }

    avg_res = await session.execute(averages_stmt)
    averages = {"margin_after_commission": (avg_res.scalar() or 0.0)}

    top_stmt = (
        select(ReportSummary)
        .order_by(desc(ReportSummary.profit_after_all.nullslast()))
        .limit(limit)
    )
    bottom_stmt = (
        select(ReportSummary)
        .order_by(asc(ReportSummary.profit_after_all.nullsfirst()))
        .limit(limit)
    )
    top_rows = (await session.execute(top_stmt)).scalars().all()
    bottom_rows = (await session.execute(bottom_stmt)).scalars().all()

    resp = KPIsOut(
        totals=totals,
        averages=averages,
        top=[ReportSummaryOut(**r.dict()) for r in top_rows],
        bottom=[ReportSummaryOut(**r.dict()) for r in bottom_rows],
    )
    _kpi_cache["kpis"] = resp
    return resp


@router.get("/timeseries", response_model=TimeseriesOut)
async def get_timeseries(session: AsyncSession = Depends(get_session)):
    stmt = select(
        ReportSummary.realizationreport_id,
        ReportSummary.total_to_transfer,
        ReportSummary.profit_after_all,
    ).order_by(asc(ReportSummary.realizationreport_id))
    rows = await session.execute(stmt)
    points = [
        TimeseriesPoint(
            x=r[0],
            total_to_transfer=r[1],
            profit_after_all=r[2],
        )
        for r in rows.all()
    ]
    return TimeseriesOut(points=points)


