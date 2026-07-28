from __future__ import annotations

import argparse
import csv
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta
from pathlib import Path


SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_ENV_FILE = Path(r"C:\Users\vivar\wb_promotion\.env")
DEFAULT_UNIT_ECONOMICS_XLSX = Path(r"C:\Users\vivar\Downloads\wb_unit_economics_with_cogs_tax_no_rebill_expense_2026_03_05.xlsx")
DEFAULT_UNIT_COSTS_CSV = SCRIPT_DIR / "input" / "unit_costs_manual.csv"
DEFAULT_CONFIG_JSON = SCRIPT_DIR / "input" / "finance_report_config.json"
DEFAULT_BI_SKU_DAILY_CSV = SCRIPT_DIR / "bi" / "runtime" / "all_cabinet_sku_daily.csv"
OWNERS = {
    "main": ("WB_FINANCE_MAIN_TOKEN", "WB_STATISTICS_MAIN_TOKEN"),
    "second": ("WB_FINANCE_SECOND_TOKEN", "WB_STATISTICS_SECOND_TOKEN"),
    "third": ("WB_FINANCE_THIRD_TOKEN", "WB_STATISTICS_THIRD_TOKEN"),
}


def load_config(path: Path) -> dict[str, object]:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def config_value(config: dict[str, object], key: str, default: object) -> object:
    return config.get(key, default)


def config_path(value: object) -> str:
    if value in (None, ""):
        return ""
    path = Path(str(value))
    if path.is_absolute():
        return str(path)
    return str((SCRIPT_DIR / path).resolve())


def parse_args() -> argparse.Namespace:
    config_parser = argparse.ArgumentParser(add_help=False)
    config_parser.add_argument("--config", default=str(DEFAULT_CONFIG_JSON), help="JSON file with default run parameters.")
    config_args, _ = config_parser.parse_known_args()
    config = load_config(Path(config_args.config))
    tax_rates = config.get("tax_rates_by_owner") or config.get("tax_rates") or {}
    if not isinstance(tax_rates, dict):
        tax_rates = {}
    owners = config_value(config, "owners", "main,second,third")
    if isinstance(owners, list):
        owners = ",".join(str(item) for item in owners)

    parser = argparse.ArgumentParser(
        description="Collect WB Finance data for three cabinets and build a static Excel report.",
        parents=[config_parser],
    )
    parser.add_argument("--date-from", default=str(config_value(config, "date_from", "2026-06-29")))
    parser.add_argument("--date-to", default=str(config_value(config, "date_to", date.today().isoformat())))
    parser.add_argument("--period", default=str(config_value(config, "period", "weekly")), choices=["daily", "weekly"])
    parser.add_argument(
        "--mode",
        default=str(config_value(config, "mode", "")),
        choices=["daily", "weekly"],
        help="Named process mode. When provided, overrides --period and uses a separate mode-specific output directory.",
    )
    parser.add_argument("--env-file", default=config_path(config_value(config, "env_file", DEFAULT_ENV_FILE)))
    parser.add_argument("--owners", default=str(owners))
    parser.add_argument("--output-root", default=config_path(config_value(config, "output_root", "")))
    parser.add_argument("--output-xlsx", default=config_path(config_value(config, "output_xlsx", "")), help="Explicit workbook path; useful when an earlier workbook is open in Excel.")
    parser.add_argument("--manager-output-xlsx", default=config_path(config_value(config, "manager_output_xlsx", "")), help="Explicit compact manager workbook path.")
    parser.add_argument("--sleep-seconds", type=float, default=float(config_value(config, "sleep_seconds", 61.0)))
    parser.add_argument("--retry-429-seconds", type=float, default=float(config_value(config, "retry_429_seconds", 61.0)))
    parser.add_argument("--advert-lookback-days", type=int, default=int(config_value(config, "advert_lookback_days", 7)), help="Support window before date-from for documents posted at the period boundary.")
    parser.add_argument("--workers", type=int, default=int(config_value(config, "workers", 3)))
    parser.add_argument("--skip-collect", action="store_true", default=bool(config_value(config, "skip_collect", False)))
    parser.add_argument("--skip-finance-list-collect", action="store_true", default=bool(config_value(config, "skip_finance_list_collect", False)), help="Reuse the mandatory Finance report registry control files.")
    parser.add_argument("--skip-advert-collect", action="store_true", default=bool(config_value(config, "skip_advert_collect", False)), help="Reuse advertising UPD/fullstats files from the run root.")
    parser.add_argument("--skip-funnel-collect", action="store_true", default=bool(config_value(config, "skip_funnel_collect", False)), help="Reuse exact-period sales funnel files from the run root.")
    parser.add_argument("--skip-storage-collect", action="store_true", default=bool(config_value(config, "skip_storage_collect", False)), help="Reuse paid_storage files from the run root.")
    parser.add_argument("--skip-acceptance-collect", action="store_true", default=bool(config_value(config, "skip_acceptance_collect", False)), help="Reuse paid acceptance files from the run root.")
    parser.add_argument("--skip-expense-detail-collect", action="store_true", default=bool(config_value(config, "skip_expense_detail_collect", False)), help="Reuse penalties/deductions files from the run root.")
    parser.add_argument("--skip-tax-documents-collect", action="store_true", default=bool(config_value(config, "skip_tax_documents_collect", False)), help="Reuse parsed weekly reports and redemption notices from the run root.")
    parser.add_argument("--unit-costs-csv", default=config_path(config_value(config, "unit_costs_csv", DEFAULT_UNIT_COSTS_CSV)))
    parser.add_argument("--unit-economics-xlsx", default=config_path(config_value(config, "unit_economics_xlsx", DEFAULT_UNIT_ECONOMICS_XLSX)))
    parser.add_argument("--bi-sku-daily-csv", default=config_path(config_value(config, "bi_sku_daily_csv", DEFAULT_BI_SKU_DAILY_CSV)))
    parser.add_argument("--operating-expenses-csv", default=config_path(config_value(config, "operating_expenses_csv", "")))
    parser.add_argument("--tax-settings-csv", default=config_path(config_value(config, "tax_settings_csv", "")))
    parser.add_argument("--tax-rate-percent", type=float, default=float(config_value(config, "tax_rate_percent", 6.0)))
    parser.add_argument("--tax-rate-main", type=float, default=float(tax_rates.get("main", config_value(config, "tax_rate_main", 6.0))))
    parser.add_argument("--tax-rate-second", type=float, default=float(tax_rates.get("second", config_value(config, "tax_rate_second", 12.0))))
    parser.add_argument("--tax-rate-third", type=float, default=float(tax_rates.get("third", config_value(config, "tax_rate_third", 6.0))))
    parser.add_argument("--advertising-csv", default=config_path(config_value(config, "advertising_csv", "")))
    parser.add_argument("--stocks-csv", default=config_path(config_value(config, "stocks_csv", "")))
    args = parser.parse_args()
    args.loaded_config = config
    return args


def normalized_cost_kind(value: object) -> str:
    text = str(value or "").strip().casefold().replace(" ", "")
    aliases = {
        "1": "single",
        "1шт": "single",
        "single": "single",
        "одиночка": "single",
        "одиночки": "single",
        "2": "set",
        "2шт": "set",
        "set": "set",
        "комплект": "set",
        "комплекты": "set",
    }
    return aliases.get(text, text)


def unit_cost_rows_from_config(config: dict[str, object]) -> list[dict[str, object]]:
    source = config.get("unit_costs_by_owner")
    if not isinstance(source, dict):
        return []
    rows: list[dict[str, object]] = []
    for owner, owner_costs in source.items():
        if not isinstance(owner_costs, dict):
            continue
        for raw_kind, width_costs in owner_costs.items():
            kind = normalized_cost_kind(raw_kind)
            if kind not in {"single", "set"}:
                continue
            if isinstance(width_costs, dict):
                iterable = width_costs.items()
            elif isinstance(width_costs, list):
                iterable = ((item.get("width_cm"), item.get("amount_rub")) for item in width_costs if isinstance(item, dict))
            else:
                continue
            for width_cm, amount in iterable:
                if width_cm in (None, "") or amount in (None, ""):
                    continue
                rows.append({
                    "cabinet": owner,
                    "cost_kind": kind,
                    "width_cm": width_cm,
                    "amount_rub": amount,
                    "dateFrom": config.get("unit_costs_date_from") or "2026-01-01",
                    "dateTo": config.get("unit_costs_date_to") or "2999-12-31",
                    "source": "finance_report_config.json",
                    "Комментарий": "from unit_costs_by_owner; width-only tariff, height ignored",
                })
    return rows


def write_config_unit_costs(config: dict[str, object], root: Path) -> Path | None:
    rows = unit_cost_rows_from_config(config)
    if not rows:
        return None
    output = root / "source" / "unit_costs" / "unit_costs_from_config.csv"
    output.parent.mkdir(parents=True, exist_ok=True)
    headers = ["cabinet", "cost_kind", "width_cm", "amount_rub", "dateFrom", "dateTo", "source", "Комментарий"]
    with output.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=headers, delimiter=";")
        writer.writeheader()
        writer.writerows(rows)
    return output


def clean_env_value(value: str) -> str:
    return value.strip().strip('"').strip("'")


def load_env_file(path: Path) -> list[str]:
    if not path.exists():
        return []
    names: list[str] = []
    for raw_line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        name = name.strip()
        if not name or not name.replace("_", "").isalnum() or name[0].isdigit():
            continue
        if name not in os.environ:
            os.environ[name] = clean_env_value(value)
        names.append(name)
    return names


def token_env_for(owner: str) -> str:
    for env_name in OWNERS[owner]:
        if os.getenv(env_name, "").strip():
            return env_name
    raise SystemExit(f"No Finance-capable token found for {owner}. Expected one of: {', '.join(OWNERS[owner])}")


def storage_token_env_for(owner: str) -> str:
    candidates = (f"WB_STATISTICS_{owner.upper()}_TOKEN", f"WB_FINANCE_{owner.upper()}_TOKEN")
    for env_name in candidates:
        if os.getenv(env_name, "").strip():
            return env_name
    raise SystemExit(f"No paid-storage-capable token found for {owner}. Expected one of: {', '.join(candidates)}")


def funnel_token_env_for(owner: str) -> str:
    candidates = (f"WB_ANALYTICS_{owner.upper()}_TOKEN", f"WB_STATISTICS_{owner.upper()}_TOKEN")
    for env_name in candidates:
        if os.getenv(env_name, "").strip():
            return env_name
    raise SystemExit(f"No sales-funnel-capable token found for {owner}. Expected one of: {', '.join(candidates)}")


def run_collector(owner: str, token_env: str, args: argparse.Namespace, root: Path) -> Path:
    owner_root = root / "source" / owner
    command = [
        sys.executable, str(SCRIPT_DIR / "run_wb_finance_sales_reports.py"),
        "--token-owner", owner, "--token-env", token_env,
        "--env-file", args.env_file, "--date-from", args.date_from, "--date-to", args.date_to,
        "--period", args.period, "--sleep-seconds", str(args.sleep_seconds),
        "--retry-429-seconds", str(args.retry_429_seconds), "--output-dir", str(owner_root), "--save-raw-pages",
    ]
    completed = subprocess.run(command, cwd=SCRIPT_DIR)
    if completed.returncode != 0:
        raise RuntimeError(f"Finance collector failed for owner={owner}, exit_code={completed.returncode}")
    manifest_path = owner_root / "run_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("status") != "completed":
        raise RuntimeError(f"Finance collector is partial for owner={owner}: {manifest.get('status')}")
    return Path(manifest["output_csv"])


def existing_sources(root: Path, owners: list[str]) -> list[Path]:
    result = []
    for owner in owners:
        manifest_path = root / "source" / owner / "run_manifest.json"
        if not manifest_path.exists():
            raise FileNotFoundError(f"Missing manifest for --skip-collect: {manifest_path}")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if manifest.get("status") != "completed":
            raise RuntimeError(f"Source is not completed for {owner}")
        result.append(Path(manifest["output_csv"]))
    return result


def run_finance_list_collector(owner: str, token_env: str, args: argparse.Namespace, root: Path) -> Path:
    list_root = root / "source" / "finance_list" / owner
    command = [
        sys.executable, str(SCRIPT_DIR / "run_wb_finance_reports_list.py"),
        "--token-owner", owner, "--token-env", token_env,
        "--env-file", args.env_file, "--date-from", args.date_from, "--date-to", args.date_to,
        "--period", args.period, "--retry-429-seconds", str(args.retry_429_seconds),
        "--output-dir", str(list_root), "--save-raw-pages",
    ]
    completed = subprocess.run(command, cwd=SCRIPT_DIR)
    if completed.returncode != 0:
        raise RuntimeError(f"Finance list collector failed for owner={owner}, exit_code={completed.returncode}")
    manifest = json.loads((list_root / "run_manifest.json").read_text(encoding="utf-8"))
    if manifest.get("status") != "completed":
        raise RuntimeError(f"Finance list source is partial for owner={owner}: {manifest.get('status')}")
    return Path(manifest["output_csv"])


def existing_finance_list_sources(root: Path, owners: list[str]) -> list[Path]:
    return existing_detail_sources(root, owners, "finance_list")


def run_advert_collector(owner: str, args: argparse.Namespace, root: Path) -> tuple[list[Path], list[Path]]:
    advert_root = root / "source" / "advert" / owner
    advert_date_from = (date.fromisoformat(args.date_from) - timedelta(days=max(0, args.advert_lookback_days))).isoformat()
    before_upd = set(advert_root.glob("wb_adv_upd_*.csv")) if advert_root.exists() else set()
    before_fullstats = set(advert_root.glob("wb_adv_fullstats_nm_*.csv")) if advert_root.exists() else set()
    command = [
        sys.executable, str(SCRIPT_DIR / "run_wb_adv_campaigns.py"),
        "--token-owner", owner, "--token-env", f"WB_ADVERT_{owner.upper()}_TOKEN",
        "--date-from", advert_date_from, "--date-to", args.date_to,
        "--skip-count", "--skip-normquery", "--save-raw-pages",
        "--output-dir", str(advert_root),
    ]
    completed = subprocess.run(command, cwd=SCRIPT_DIR)
    if completed.returncode != 0:
        raise RuntimeError(f"Advertising collector failed for owner={owner}, exit_code={completed.returncode}")
    manifest = json.loads((advert_root / "run_manifest.json").read_text(encoding="utf-8"))
    if manifest.get("errors"):
        raise RuntimeError(f"Advertising collector returned errors for owner={owner}: {manifest['errors']}")
    upd_files = sorted(set(advert_root.glob("wb_adv_upd_*.csv")) - before_upd)
    fullstats_files = sorted(set(advert_root.glob("wb_adv_fullstats_nm_*.csv")) - before_fullstats)
    if not upd_files:
        upd_files = sorted(advert_root.glob("wb_adv_upd_*.csv"), key=lambda path: path.stat().st_mtime)[-1:]
    if not fullstats_files:
        fullstats_files = sorted(advert_root.glob("wb_adv_fullstats_nm_*.csv"), key=lambda path: path.stat().st_mtime)[-1:]
    return upd_files, fullstats_files


def existing_advert_sources(root: Path, owners: list[str]) -> tuple[list[Path], list[Path]]:
    upd: list[Path] = []
    fullstats: list[Path] = []
    for owner in owners:
        advert_root = root / "source" / "advert" / owner
        owner_upd = sorted(advert_root.glob("wb_adv_upd_*.csv"), key=lambda path: path.stat().st_mtime)
        owner_fullstats = sorted(advert_root.glob("wb_adv_fullstats_nm_*.csv"), key=lambda path: path.stat().st_mtime)
        if owner_upd:
            upd.append(owner_upd[-1])
        if owner_fullstats:
            fullstats.append(owner_fullstats[-1])
    return upd, fullstats


def run_funnel_collector(owner: str, token_env: str, args: argparse.Namespace, root: Path) -> Path:
    funnel_root = root / "source" / "funnel" / owner
    command = [
        sys.executable, str(SCRIPT_DIR / "run_wb_sales_funnel_products.py"),
        "--token-owner", owner, "--token-env", token_env,
        "--date-from", args.date_from, "--date-to", args.date_to,
        "--output-dir", str(funnel_root), "--save-raw-pages",
    ]
    completed = subprocess.run(command, cwd=SCRIPT_DIR)
    if completed.returncode != 0:
        raise RuntimeError(f"Sales funnel collector failed for owner={owner}, exit_code={completed.returncode}")
    manifest_path = funnel_root / "run_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("status", "completed" if manifest.get("output_csv") and manifest.get("rows") is not None else "partial") != "completed":
        raise RuntimeError(f"Sales funnel source is partial for owner={owner}: {manifest.get('status')}")
    return Path(manifest["output_csv"])


def existing_funnel_sources(root: Path, owners: list[str]) -> list[Path]:
    result: list[Path] = []
    for owner in owners:
        manifest_path = root / "source" / "funnel" / owner / "run_manifest.json"
        if not manifest_path.exists():
            raise FileNotFoundError(f"Missing sales funnel manifest for reuse: {manifest_path}")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if manifest.get("status", "completed" if manifest.get("output_csv") and manifest.get("rows") is not None else "partial") != "completed":
            raise RuntimeError(f"Sales funnel source is not completed for {owner}")
        result.append(Path(manifest["output_csv"]))
    return result


def run_storage_collector(owner: str, token_env: str, args: argparse.Namespace, root: Path) -> Path:
    storage_root = root / "source" / "storage" / owner
    command = [
        sys.executable, str(SCRIPT_DIR / "run_wb_paid_storage.py"),
        "--token-owner", owner, "--token-env", token_env,
        "--env-file", args.env_file, "--date-from", args.date_from, "--date-to", args.date_to,
        "--output-dir", str(storage_root), "--save-raw-pages",
    ]
    completed = subprocess.run(command, cwd=SCRIPT_DIR)
    if completed.returncode != 0:
        raise RuntimeError(f"Paid storage collector failed for owner={owner}, exit_code={completed.returncode}")
    manifest_path = storage_root / "run_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("status") != "completed":
        raise RuntimeError(f"Paid storage collector is partial for owner={owner}: {manifest.get('status')}")
    return Path(manifest["output_csv"])


def existing_storage_sources(root: Path, owners: list[str]) -> list[Path]:
    result = []
    for owner in owners:
        manifest_path = root / "source" / "storage" / owner / "run_manifest.json"
        if not manifest_path.exists():
            raise FileNotFoundError(f"Missing paid storage manifest for --skip-storage-collect: {manifest_path}")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if manifest.get("status") != "completed":
            raise RuntimeError(f"Paid storage source is not completed for {owner}")
        result.append(Path(manifest["output_csv"]))
    return result


def run_acceptance_collector(owner: str, token_env: str, args: argparse.Namespace, root: Path) -> Path:
    acceptance_root = root / "source" / "acceptance" / owner
    command = [
        sys.executable, str(SCRIPT_DIR / "run_wb_paid_acceptance.py"),
        "--token-owner", owner, "--token-env", token_env,
        "--env-file", args.env_file, "--date-from", args.date_from, "--date-to", args.date_to,
        "--output-dir", str(acceptance_root), "--save-raw-pages",
    ]
    completed = subprocess.run(command, cwd=SCRIPT_DIR)
    if completed.returncode != 0:
        raise RuntimeError(f"Paid acceptance collector failed for owner={owner}, exit_code={completed.returncode}")
    manifest = json.loads((acceptance_root / "run_manifest.json").read_text(encoding="utf-8"))
    if manifest.get("status") != "completed":
        raise RuntimeError(f"Paid acceptance collector is partial for owner={owner}: {manifest.get('status')}")
    return Path(manifest["output_csv"])


def run_expense_detail_collector(owner: str, token_env: str, args: argparse.Namespace, root: Path) -> Path:
    expense_root = root / "source" / "expense_details" / owner
    command = [
        sys.executable, str(SCRIPT_DIR / "run_wb_expense_details.py"),
        "--token-owner", owner, "--token-env", token_env,
        "--env-file", args.env_file, "--date-from", args.date_from, "--date-to", args.date_to,
        "--output-dir", str(expense_root), "--save-raw-pages",
    ]
    completed = subprocess.run(command, cwd=SCRIPT_DIR)
    if completed.returncode != 0:
        raise RuntimeError(f"Expense detail collector failed for owner={owner}, exit_code={completed.returncode}")
    manifest = json.loads((expense_root / "run_manifest.json").read_text(encoding="utf-8"))
    if manifest.get("status") != "completed":
        raise RuntimeError(f"Expense detail collector is partial for owner={owner}: {manifest.get('status')}")
    return Path(manifest["output_csv"])


def existing_detail_sources(root: Path, owners: list[str], source_dir: str) -> list[Path]:
    result: list[Path] = []
    for owner in owners:
        manifest_path = root / "source" / source_dir / owner / "run_manifest.json"
        if not manifest_path.exists():
            raise FileNotFoundError(f"Missing {source_dir} manifest for reuse: {manifest_path}")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if manifest.get("status") != "completed":
            raise RuntimeError(f"{source_dir} source is not completed for {owner}")
        result.append(Path(manifest["output_csv"]))
    return result


def run_tax_documents_collector(owner: str, token_env: str, args: argparse.Namespace, root: Path) -> Path:
    tax_root = root / "source" / "tax_documents" / owner
    command = [
        sys.executable, str(SCRIPT_DIR / "run_wb_tax_documents.py"),
        "--token-owner", owner, "--token-env", token_env,
        "--env-file", args.env_file, "--date-from", args.date_from, "--date-to", args.date_to,
        "--output-dir", str(tax_root), "--save-documents",
    ]
    completed = subprocess.run(command, cwd=SCRIPT_DIR)
    if completed.returncode != 0:
        raise RuntimeError(f"Tax documents collector failed for owner={owner}, exit_code={completed.returncode}")
    manifest = json.loads((tax_root / "run_manifest.json").read_text(encoding="utf-8"))
    if manifest.get("status") != "completed":
        raise RuntimeError(f"Tax documents collector is partial for owner={owner}: {manifest.get('status')}")
    return Path(manifest["output_csv"])


def prepare_default_unit_costs(root: Path) -> Path:
    cost_root = root / "source" / "unit_costs"
    command = [
        sys.executable,
        str(SCRIPT_DIR / "import_unit_costs_excel.py"),
        "--xlsx-file",
        str(SCRIPT_DIR / "input" / "sebestoimost.xlsx"),
        "--output-dir",
        str(cost_root),
    ]
    completed = subprocess.run(command, cwd=SCRIPT_DIR)
    if completed.returncode != 0:
        raise RuntimeError(f"Unit cost import failed, exit_code={completed.returncode}")
    output = cost_root / "unit_cost_assumptions.csv"
    if not output.exists():
        raise FileNotFoundError(f"Unit cost import did not create {output}")
    return output


def main() -> None:
    args = parse_args()
    if args.mode:
        args.period = args.mode
    if date.fromisoformat(args.date_from) > date.fromisoformat(args.date_to):
        raise SystemExit("date-from must not be after date-to")
    loaded = load_env_file(Path(args.env_file))
    print(f"Loaded environment variable names: {len(loaded)}")
    owners = [value.strip() for value in args.owners.split(",") if value.strip()]
    unknown = sorted(set(owners) - set(OWNERS))
    if unknown:
        raise SystemExit(f"Unknown owners: {', '.join(unknown)}")
    owner_slug = "_".join(owners)
    if args.output_root:
        root = Path(args.output_root)
    elif args.mode:
        root = SCRIPT_DIR / "output" / f"finance_{args.mode}" / f"run_{args.date_from}_{args.date_to}_{owner_slug}"
    else:
        root = SCRIPT_DIR / "output" / "finance_all3" / f"run_{args.date_from}_{args.date_to}"
    root.mkdir(parents=True, exist_ok=True)
    started = datetime.now().isoformat(timespec="seconds")
    pipeline_manifest_path = root / "pipeline_manifest.json"
    pipeline_manifest_path.write_text(json.dumps({
        "status": "running", "started_at": started, "date_from": args.date_from,
        "date_to": args.date_to, "period": args.period, "mode": args.mode or args.period,
        "owners": owners,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    config_unit_costs_csv = write_config_unit_costs(getattr(args, "loaded_config", {}), root)

    if args.skip_collect:
        source_csv = existing_sources(root, owners)
    else:
        token_envs = {owner: token_env_for(owner) for owner in owners}
        source_csv = []
        with ThreadPoolExecutor(max_workers=max(1, min(args.workers, len(owners)))) as executor:
            futures = {executor.submit(run_collector, owner, token_envs[owner], args, root): owner for owner in owners}
            for future in as_completed(futures):
                owner = futures[future]
                path = future.result()
                print(f"Completed source: owner={owner}, csv={path}")
                source_csv.append(path)
        source_csv.sort()

    finance_token_envs = {owner: token_env_for(owner) for owner in owners}
    if args.skip_finance_list_collect:
        finance_list_csv = existing_finance_list_sources(root, owners)
    else:
        finance_list_csv = []
        with ThreadPoolExecutor(max_workers=max(1, min(args.workers, len(owners)))) as executor:
            futures = {
                executor.submit(run_finance_list_collector, owner, finance_token_envs[owner], args, root): owner
                for owner in owners
            }
            for future in as_completed(futures):
                owner = futures[future]
                path = future.result()
                finance_list_csv.append(path)
                print(f"Completed Finance list control: owner={owner}, csv={path}")
        finance_list_csv.sort()

    if args.skip_advert_collect:
        advert_upd_csv, advert_fullstats_csv = existing_advert_sources(root, owners)
    else:
        advert_upd_csv = []
        advert_fullstats_csv = []
        with ThreadPoolExecutor(max_workers=max(1, min(args.workers, len(owners)))) as executor:
            futures = {executor.submit(run_advert_collector, owner, args, root): owner for owner in owners}
            for future in as_completed(futures):
                owner = futures[future]
                upd_files, fullstats_files = future.result()
                advert_upd_csv.extend(upd_files)
                advert_fullstats_csv.extend(fullstats_files)
                print(f"Completed advertising source: owner={owner}, upd={len(upd_files)}, fullstats={len(fullstats_files)}")
        advert_upd_csv.sort()
        advert_fullstats_csv.sort()

    if args.skip_funnel_collect:
        funnel_csv = existing_funnel_sources(root, owners)
    else:
        funnel_token_envs = {owner: funnel_token_env_for(owner) for owner in owners}
        funnel_csv = []
        with ThreadPoolExecutor(max_workers=max(1, min(args.workers, len(owners)))) as executor:
            futures = {
                executor.submit(run_funnel_collector, owner, funnel_token_envs[owner], args, root): owner
                for owner in owners
            }
            for future in as_completed(futures):
                owner = futures[future]
                path = future.result()
                funnel_csv.append(path)
                print(f"Completed sales funnel source: owner={owner}, csv={path}")
        funnel_csv.sort()

    if args.skip_storage_collect:
        storage_csv = existing_storage_sources(root, owners)
    else:
        storage_token_envs = {owner: storage_token_env_for(owner) for owner in owners}
        storage_csv = []
        with ThreadPoolExecutor(max_workers=max(1, min(args.workers, len(owners)))) as executor:
            futures = {
                executor.submit(run_storage_collector, owner, storage_token_envs[owner], args, root): owner
                for owner in owners
            }
            for future in as_completed(futures):
                owner = futures[future]
                path = future.result()
                storage_csv.append(path)
                print(f"Completed paid storage source: owner={owner}, csv={path}")
        storage_csv.sort()

    detail_token_envs = {owner: storage_token_env_for(owner) for owner in owners}
    if args.skip_acceptance_collect:
        acceptance_csv = existing_detail_sources(root, owners, "acceptance")
    else:
        acceptance_csv = []
        with ThreadPoolExecutor(max_workers=max(1, min(args.workers, len(owners)))) as executor:
            futures = {
                executor.submit(run_acceptance_collector, owner, detail_token_envs[owner], args, root): owner
                for owner in owners
            }
            for future in as_completed(futures):
                owner = futures[future]
                path = future.result()
                acceptance_csv.append(path)
                print(f"Completed paid acceptance source: owner={owner}, csv={path}")
        acceptance_csv.sort()

    if args.skip_expense_detail_collect:
        expense_detail_csv = existing_detail_sources(root, owners, "expense_details")
    else:
        expense_detail_csv = []
        with ThreadPoolExecutor(max_workers=max(1, min(args.workers, len(owners)))) as executor:
            futures = {
                executor.submit(run_expense_detail_collector, owner, detail_token_envs[owner], args, root): owner
                for owner in owners
            }
            for future in as_completed(futures):
                owner = futures[future]
                path = future.result()
                expense_detail_csv.append(path)
                print(f"Completed expense detail source: owner={owner}, csv={path}")
        expense_detail_csv.sort()

    if args.skip_tax_documents_collect:
        tax_documents_csv = existing_detail_sources(root, owners, "tax_documents")
    else:
        tax_documents_csv = []
        with ThreadPoolExecutor(max_workers=max(1, min(args.workers, len(owners)))) as executor:
            futures = {
                executor.submit(run_tax_documents_collector, owner, detail_token_envs[owner], args, root): owner
                for owner in owners
            }
            for future in as_completed(futures):
                owner = futures[future]
                path = future.result()
                tax_documents_csv.append(path)
                print(f"Completed tax documents source: owner={owner}, csv={path}")
        tax_documents_csv.sort()

    if args.output_xlsx:
        xlsx = Path(args.output_xlsx)
    elif args.mode:
        xlsx = root / f"wb_finance_{owner_slug}_{args.date_from}_{args.date_to}_{args.mode}.xlsx"
    else:
        xlsx = root / f"wb_finance_all3_{args.date_from}_{args.date_to}.xlsx"
    command = [
        sys.executable, str(SCRIPT_DIR / "build_wb_finance_excel_report.py"),
        "--date-from", args.date_from, "--date-to", args.date_to, "--period", args.period,
        "--output-xlsx", str(xlsx), "--tax-rate-percent", str(args.tax_rate_percent),
        "--tax-rate-main", str(args.tax_rate_main),
        "--tax-rate-second", str(args.tax_rate_second),
        "--tax-rate-third", str(args.tax_rate_third),
        "--unit-economics-xlsx", args.unit_economics_xlsx,
        "--bi-sku-daily-csv", args.bi_sku_daily_csv,
    ]
    for path in source_csv:
        command.extend(["--source-csv", str(path)])
    for path in finance_list_csv:
        command.extend(["--finance-list-csv", str(path)])
    command.append("--require-controls-pass")
    for path in advert_upd_csv:
        command.extend(["--advert-upd-csv", str(path)])
    for path in advert_fullstats_csv:
        command.extend(["--advert-fullstats-csv", str(path)])
    for path in funnel_csv:
        command.extend(["--funnel-csv", str(path)])
    for path in storage_csv:
        command.extend(["--storage-csv", str(path)])
    for path in acceptance_csv:
        command.extend(["--acceptance-csv", str(path)])
    for path in expense_detail_csv:
        command.extend(["--expense-detail-csv", str(path)])
    for path in tax_documents_csv:
        command.extend(["--tax-documents-csv", str(path)])
    optional_args = {
        "--unit-costs-csv": str(config_unit_costs_csv) if config_unit_costs_csv else args.unit_costs_csv,
        "--operating-expenses-csv": args.operating_expenses_csv,
        "--tax-settings-csv": args.tax_settings_csv,
        "--advertising-csv": args.advertising_csv,
        "--stocks-csv": args.stocks_csv,
    }
    for option, value in optional_args.items():
        if value:
            command.extend([option, value])
    completed = subprocess.run(command, cwd=SCRIPT_DIR)
    if args.manager_output_xlsx:
        manager_xlsx = Path(args.manager_output_xlsx)
    else:
        manager_xlsx = root / f"wb_finance_manager_{owner_slug}_{args.date_from}_{args.date_to}_{args.mode or args.period}.xlsx"
    manager_command = [
        sys.executable, str(SCRIPT_DIR / "build_wb_finance_manager_excel.py"),
        "--source-xlsx", str(xlsx),
        "--output-xlsx", str(manager_xlsx),
    ]
    if completed.returncode != 0:
        manager_stage = "not_created"
        if xlsx.exists():
            manager_completed = subprocess.run(manager_command, cwd=SCRIPT_DIR)
            manager_stage = "completed" if manager_completed.returncode == 0 else f"failed:{manager_completed.returncode}"
        pipeline_manifest_path.write_text(json.dumps({
            "status": "failed", "started_at": started,
            "completed_at": datetime.now().isoformat(timespec="seconds"),
            "date_from": args.date_from, "date_to": args.date_to, "period": args.period,
            "mode": args.mode or args.period, "owners": owners,
            "failure_stage": "report_controls", "exit_code": completed.returncode,
            "output_xlsx": str(xlsx.resolve()),
            "manager_output_xlsx": str(manager_xlsx.resolve()) if manager_xlsx.exists() else None,
            "manager_report": manager_stage,
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        raise SystemExit(f"Excel builder failed with exit code {completed.returncode}")

    manager_completed = subprocess.run(manager_command, cwd=SCRIPT_DIR)
    if manager_completed.returncode != 0:
        pipeline_manifest_path.write_text(json.dumps({
            "status": "failed", "started_at": started,
            "completed_at": datetime.now().isoformat(timespec="seconds"),
            "date_from": args.date_from, "date_to": args.date_to, "period": args.period,
            "mode": args.mode or args.period, "owners": owners,
            "failure_stage": "manager_report", "exit_code": manager_completed.returncode,
            "output_xlsx": str(xlsx.resolve()), "manager_output_xlsx": str(manager_xlsx.resolve()),
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        raise SystemExit(f"Manager Excel builder failed with exit code {manager_completed.returncode}")

    manifest = {
        "status": "completed", "started_at": started, "completed_at": datetime.now().isoformat(timespec="seconds"),
        "date_from": args.date_from, "date_to": args.date_to, "period": args.period,
        "mode": args.mode or args.period, "owners": owners,
        "config": str(Path(args.config).resolve()) if args.config else None,
        "source_csv": [str(path.resolve()) for path in source_csv],
        "finance_list_csv": [str(path.resolve()) for path in finance_list_csv],
        "advert_lookback_days": args.advert_lookback_days,
        "advert_upd_csv": [str(path.resolve()) for path in advert_upd_csv],
        "advert_fullstats_csv": [str(path.resolve()) for path in advert_fullstats_csv],
        "funnel_csv": [str(path.resolve()) for path in funnel_csv],
        "storage_csv": [str(path.resolve()) for path in storage_csv],
        "acceptance_csv": [str(path.resolve()) for path in acceptance_csv],
        "expense_detail_csv": [str(path.resolve()) for path in expense_detail_csv],
        "tax_documents_csv": [str(path.resolve()) for path in tax_documents_csv],
        "unit_costs_csv": str((config_unit_costs_csv or Path(args.unit_costs_csv)).resolve()) if (config_unit_costs_csv or args.unit_costs_csv) else None,
        "unit_costs_source": "config" if config_unit_costs_csv else "csv",
        "unit_economics_xlsx": str(Path(args.unit_economics_xlsx).resolve()),
        "bi_sku_daily_csv": str(Path(args.bi_sku_daily_csv).resolve()),
        "tax_rate_percent": args.tax_rate_percent,
        "tax_rates_by_owner": {
            "main": args.tax_rate_main, "second": args.tax_rate_second, "third": args.tax_rate_third,
        },
        "output_xlsx": str(xlsx.resolve()),
        "manager_output_xlsx": str(manager_xlsx.resolve()),
        "stages": {
            "collect": "reused" if args.skip_collect else "completed",
            "finance_list_collect": "reused" if args.skip_finance_list_collect else "completed",
            "advert_collect": "reused" if args.skip_advert_collect else "completed",
            "funnel_collect": "reused" if args.skip_funnel_collect else "completed",
            "storage_collect": "reused" if args.skip_storage_collect else "completed",
            "acceptance_collect": "reused" if args.skip_acceptance_collect else "completed",
            "expense_detail_collect": "reused" if args.skip_expense_detail_collect else "completed",
            "tax_documents_collect": "reused" if args.skip_tax_documents_collect else "completed",
            "report": "completed",
            "manager_report": "completed",
        },
    }
    pipeline_manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Pipeline completed: {root.resolve()}")
    print(f"Excel: {xlsx.resolve()}")


if __name__ == "__main__":
    main()
