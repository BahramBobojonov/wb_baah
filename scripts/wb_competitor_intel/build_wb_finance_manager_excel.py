from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any, Iterable

from openpyxl import Workbook, load_workbook


MANAGER_SHEETS = [
    ("Итоги периода", ["BI Cabinet Period", "Расчёты"]),
    ("Сводная по отчётам", ["Сводная по отчётам"]),
    ("По товарам", ["BI SKU Period", "Расчёты по товарам"]),
    ("По периоду", ["BI Cabinet Daily", "Расчёты по дням"]),
    ("ABC", ["ABC товары", "ABC"]),
]

CONTROL_SHEETS = [
    "Контроль качества",
    "Аудит точности расходов",
]

RECONCILIATION_SHEETS = [
    "Сверка Finance List",
    "Сверка разбивок",
    "Сверка налогов",
    "Сверка расходов",
    "Сверка рекламы",
    "Сверка хранения",
]

CONFIG_SHEETS = [
    "Параметры",
    "Параметры запуска",
    "Себестоимость",
    "Примечания к метрикам",
]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build a compact static manager workbook from the detailed WB Finance workbook.")
    parser.add_argument("--source-xlsx", required=True)
    parser.add_argument("--output-xlsx", required=True)
    return parser.parse_args()


def iter_values(ws) -> Iterable[list[Any]]:
    for row in ws.iter_rows(values_only=True):
        yield list(row)


def append_rows(target, rows: Iterable[list[Any]]) -> int:
    count = 0
    for row in rows:
        target.append(row)
        count += 1
    return count


def copy_first_existing(source_wb, target_wb, target_name: str, candidates: list[str]) -> None:
    ws = target_wb.create_sheet(target_name)
    for name in candidates:
        if name in source_wb.sheetnames:
            append_rows(ws, iter_values(source_wb[name]))
            return
    ws.append(["status", "note"])
    ws.append(["missing_source_sheet", ", ".join(candidates)])


def stack_existing(source_wb, target_wb, target_name: str, candidates: list[str]) -> None:
    ws = target_wb.create_sheet(target_name)
    wrote_any = False
    for name in candidates:
        if name not in source_wb.sheetnames:
            continue
        source_ws = source_wb[name]
        values = list(iter_values(source_ws))
        if not values:
            continue
        width = max((len(row) for row in values), default=0)
        if wrote_any:
            ws.append([])
        ws.append(["source_sheet", name])
        header = ["source_sheet"] + values[0]
        ws.append(header)
        for row in values[1:]:
            ws.append([name] + row + [None] * max(0, width - len(row)))
        wrote_any = True
    if not wrote_any:
        ws.append(["status", "note"])
        ws.append(["missing_source_sheet", ", ".join(candidates)])


def build_manager_workbook(source_xlsx: Path, output_xlsx: Path) -> None:
    source_wb = load_workbook(source_xlsx, data_only=True, read_only=True)
    target_wb = Workbook()
    target_wb.remove(target_wb.active)

    for target_name, candidates in MANAGER_SHEETS:
        copy_first_existing(source_wb, target_wb, target_name, candidates)
    stack_existing(source_wb, target_wb, "Контроль", CONTROL_SHEETS)
    stack_existing(source_wb, target_wb, "Сверки", RECONCILIATION_SHEETS)
    stack_existing(source_wb, target_wb, "Конфиг", CONFIG_SHEETS)

    for ws in target_wb.worksheets:
        for row in ws.iter_rows():
            for cell in row:
                if cell.data_type == "f":
                    raise ValueError(f"Unexpected formula in manager workbook: {ws.title}!{cell.coordinate}")

    output_xlsx.parent.mkdir(parents=True, exist_ok=True)
    target_wb.save(output_xlsx)


def main() -> None:
    args = parse_args()
    build_manager_workbook(Path(args.source_xlsx), Path(args.output_xlsx))
    print(f"Manager workbook saved: {Path(args.output_xlsx).resolve()}")


if __name__ == "__main__":
    main()
