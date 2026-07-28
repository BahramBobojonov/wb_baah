from __future__ import annotations

import argparse
import csv
import json
import re
from pathlib import Path
from typing import Any


SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_CONFIG = SCRIPT_DIR / "input" / "finance_report_config.json"
DEFAULT_CONTENT = SCRIPT_DIR / "output" / "material_gap_all3" / "material_gap_all3_full_20260718_13_19_34" / "silver" / "silver_content_cards.csv"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Add missing unit-cost width keys to finance_report_config.json from content cards.")
    parser.add_argument("--config", default=str(DEFAULT_CONFIG))
    parser.add_argument("--content-csv", default=str(DEFAULT_CONTENT))
    return parser.parse_args()


def product_kind(text: str) -> str:
    return "set" if re.search(r"\bкомплект\b|\bкомпи\b|\bнабор\b|\b2\s*шт\b", text) else "single"


def extract_content_widths(path: Path) -> dict[str, dict[str, set[str]]]:
    result: dict[str, dict[str, set[str]]] = {}
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle, delimiter=";")
        for row in reader:
            owner = str(row.get("token_owner") or row.get("cabinet") or "").strip()
            if not owner:
                continue
            text = " ".join(str(row.get(field) or "") for field in ("vendor_code", "vendorCode", "title"))
            text = text.casefold().replace("×", "x").replace("х", "x")
            match = re.search(r"(?<!\d)(\d{2,4})(?:[.,]\d+)?\s*x\s*\d{2,4}", text)
            if not match:
                continue
            result.setdefault(owner, {}).setdefault(product_kind(text), set()).add(match.group(1))
    return result


def sync_config(config: dict[str, Any], widths: dict[str, dict[str, set[str]]]) -> int:
    target = config.setdefault("unit_costs_by_owner", {})
    added = 0
    for owner in sorted(widths):
        owner_block = target.setdefault(owner, {})
        for kind in ("single", "set"):
            kind_block = owner_block.setdefault(kind, {})
            for width in sorted(widths[owner].get(kind, set()), key=lambda item: int(item)):
                if width not in kind_block:
                    kind_block[width] = None
                    added += 1
    return added


def main() -> None:
    args = parse_args()
    config_path = Path(args.config)
    content_path = Path(args.content_csv)
    config = json.loads(config_path.read_text(encoding="utf-8"))
    added = sync_config(config, extract_content_widths(content_path))
    config_path.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Updated {config_path.resolve()}: added_width_keys={added}")


if __name__ == "__main__":
    main()
