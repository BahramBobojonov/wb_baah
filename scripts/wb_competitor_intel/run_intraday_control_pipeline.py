from __future__ import annotations

import argparse
import os
import sys
import csv
from datetime import date, datetime, timedelta
from pathlib import Path

import history_store
import run_full_pipeline_config as full


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run 4-hour public_intraday + official + Silver + Gold + daily report control loop.")
    parser.add_argument("--repo-root", default=str(full.REPO_ROOT))
    parser.add_argument("--run-name", default="")
    parser.add_argument("--curl-file", default="")
    parser.add_argument("--queries-file", default="")
    parser.add_argument("--output-root", default="")
    parser.add_argument("--token-owner", default="")
    parser.add_argument("--token-env", default="")
    parser.add_argument(
        "--seller-account",
        action="append",
        default=[],
        help="Seller official API account as owner=ENV_VAR. Can be repeated. Public parsing still runs once.",
    )
    parser.add_argument("--region", default="")
    parser.add_argument("--pages", type=int, default=3)
    parser.add_argument("--skip-search-report", action="store_true")
    parser.add_argument("--skip-official", action="store_true")
    parser.add_argument("--history-root", default="")
    parser.add_argument("--history-date", default="")
    parser.add_argument("--disable-history", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    return parser.parse_args()


def run(command: list[str], dry_run: bool) -> None:
    full.run_command(command, dry_run)


def parse_seller_accounts(args: argparse.Namespace, config: dict) -> list[tuple[str, str]]:
    accounts: list[tuple[str, str]] = []
    for raw in args.seller_account or []:
        if "=" not in raw:
            raise SystemExit(f"--seller-account must be owner=ENV_VAR, got: {raw}")
        owner, env = raw.split("=", 1)
        owner = owner.strip()
        env = env.strip()
        if not owner or not env:
            raise SystemExit(f"--seller-account must be owner=ENV_VAR, got: {raw}")
        accounts.append((owner, env))
    if not accounts:
        for account in config.get("SELLER_ACCOUNTS", []):
            owner = str(account.get("token_owner") or account.get("owner") or "").strip()
            env = str(account.get("token_env") or account.get("env") or "").strip()
            if owner and env:
                accounts.append((owner, env))
    if not accounts:
        accounts.append((config["SELLER_TOKEN_OWNER"], config["SELLER_TOKEN_ENV"]))
    seen = set()
    unique = []
    for owner, env in accounts:
        key = (owner, env)
        if key not in seen:
            seen.add(key)
            unique.append(key)
    return unique


def extract_seller_nm_ids_for_owner(bronze_dir: Path, token_owner: str, output_file: Path) -> int:
    source_patterns = [
        "official/content/wb_content_cards_*.csv",
        "official/finance/wb_sales_reports_detailed_*.csv",
        "official/orders/wb_supplier_orders_*.csv",
        "official/sales/wb_supplier_sales_*.csv",
        "official/prices/wb_sales_funnel_products_*.csv",
        "official/region_sales/wb_sales_funnel_products_history_*.csv",
        "official/ads/wb_search_report_group_items_*.csv",
        "official/ads/wb_search_report_product_search_texts_*.csv",
        "official/ads/wb_search_report_product_orders_items_*.csv",
    ]
    ids: set[str] = set()
    for pattern in source_patterns:
        for path in bronze_dir.glob(pattern):
            delimiter = full.csv_delimiter(path)
            with path.open("r", newline="", encoding="utf-8-sig") as file:
                reader = csv.DictReader(file, delimiter=delimiter)
                for row in reader:
                    if str(row.get("token_owner") or "").strip() != token_owner:
                        continue
                    nm = str(row.get("nmID") or row.get("nmId") or row.get("nm_id") or "").strip()
                    if nm and nm != "0":
                        ids.add(nm.removesuffix(".0"))
    output_file.parent.mkdir(parents=True, exist_ok=True)
    output_file.write_text("\n".join(sorted(ids, key=lambda item: int(item))) + ("\n" if ids else ""), encoding="utf-8")
    return len(ids)


def main() -> None:
    args = parse_args()
    repo_root = Path(args.repo_root)
    script_dir = Path(__file__).resolve().parent
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    run_name = args.run_name or f"intraday_control_{stamp}"
    output_root = Path(args.output_root) if args.output_root else repo_root / "output" / "scheduled" / "intraday_control"
    run_root = output_root / run_name
    bronze_dir = run_root / "bronze"
    silver_dir = run_root / "silver"
    gold_dir = run_root / "gold"
    work_dir = run_root / "_work"
    queries_file = work_dir / "queries.txt"
    seller_nm_ids_file = work_dir / "seller_nm_ids.txt"
    bronze_run_id = f"bronze_{stamp}"
    bronze_snapshot_ts = datetime.now().isoformat(timespec="seconds")

    config = dict(full.CONFIG)
    config["RUN_NAME"] = run_name
    config["PUBLIC_COLLECTION_PROFILE"] = "public_intraday"
    config["PUBLIC_PAGES"] = args.pages
    config["TOP_N_CARDS"] = 0
    config["TAIL_N_CARDS"] = 0
    config["RANDOM_TAIL_N_CARDS"] = 0
    config["MAX_DEEP_CARDS"] = 0
    config["FEEDBACK_LIMIT"] = 0
    config["PARSE_SELLER_NM_CARD_JSON"] = False
    config["RUN_SEARCH_REPORT_API"] = bool(config.get("RUN_SEARCH_REPORT_API")) and not args.skip_search_report
    if args.skip_official:
        config["RUN_OFFICIAL_API"] = False
    if args.curl_file:
        config["CURL_FILE"] = args.curl_file
    if args.token_owner:
        config["SELLER_TOKEN_OWNER"] = args.token_owner
    if args.token_env:
        config["SELLER_TOKEN_ENV"] = args.token_env
    if args.region:
        config["DEST_PRESET"] = args.region

    seller_accounts = parse_seller_accounts(args, config)
    if config["RUN_OFFICIAL_API"]:
        missing_env = [env for _, env in seller_accounts if not os.getenv(env, "").strip()]
        if missing_env:
            raise SystemExit(f"Official API is enabled, but env var(s) are empty: {', '.join(missing_env)}")

    full.ensure_bronze_contour_dirs(bronze_dir, args.dry_run)
    query_source = "query_preset_discovery"
    if args.queries_file:
        query_source = "queries_file_override"
        if not args.dry_run:
            queries_file.parent.mkdir(parents=True, exist_ok=True)
            queries_file.write_text(Path(args.queries_file).read_text(encoding="utf-8", errors="replace"), encoding="utf-8")
    elif config.get("USE_QUERY_PRESET_DISCOVERY"):
        queries_file = full.run_query_preset_discovery(config, bronze_dir, args.dry_run)
    else:
        query_source = "QUERY_LIST"
        if not args.dry_run:
            full.write_queries_file(queries_file)
    print(f"Query source: {query_source}")
    print(f"Queries file: {queries_file}")

    run(
        [
            sys.executable,
            str(script_dir / "run_wb_competitor_intel.py"),
            "--queries-file",
            str(queries_file),
            "--curl-file",
            config["CURL_FILE"],
            "--dest-preset",
            config["DEST_PRESET"],
            "--collection-profile",
            "public_intraday",
            "--pages",
            str(config["PUBLIC_PAGES"]),
            "--tail-pages",
            str(config["TAIL_PAGES"]),
            "--tail-max-page",
            str(config["TAIL_MAX_PAGE"]),
            "--tail-probe-pages",
            str(config["TAIL_PROBE_PAGES"]),
            "--output-dir",
            str(bronze_dir / "public_competitor"),
            "--skip-official",
            "--sleep-pages",
            str(config["SLEEP_PAGES"]),
            "--sleep-queries",
            str(config["SLEEP_QUERIES"]),
            "--sleep-cards",
            str(config["SLEEP_CARDS"]),
        ],
        args.dry_run,
    )
    full.organize_public_competitor(bronze_dir, args.dry_run)

    run([sys.executable, str(script_dir / "import_wb_search_queries_excel.py"), "--input-dir", config["QUERY_EXCEL_INPUT_DIR"], "--output-dir", str(bronze_dir / "_staging" / "query_frequency")], args.dry_run)
    run([sys.executable, str(script_dir / "import_unit_costs_excel.py"), "--xlsx-file", config["UNIT_COSTS_XLSX"], "--output-dir", str(bronze_dir / "_staging" / "unit_costs")], args.dry_run)
    full.materialize_input_layer(config, bronze_dir, bronze_run_id, bronze_snapshot_ts, args.dry_run)

    if config["RUN_OFFICIAL_API"]:
        for token_owner, token_env in seller_accounts:
            print("=" * 100)
            print(f"Official API account: {token_owner} ({token_env})")
            owner_nm_ids_file = work_dir / f"seller_nm_ids_{token_owner}.txt"
            if config["RUN_CONTENT_CARDS_API"]:
                run([sys.executable, str(script_dir / "run_wb_content_cards_list.py"), "--token-owner", token_owner, "--token-env", token_env, "--limit", str(config["CONTENT_CARDS_LIMIT"]), "--max-pages", str(config["CONTENT_CARDS_MAX_PAGES"]), "--sleep-seconds", str(config["CONTENT_CARDS_SLEEP_SECONDS"]), "--output-dir", str(bronze_dir / "official" / "content"), "--save-raw-pages"], args.dry_run)
            run([sys.executable, str(script_dir / "run_wb_statistics_orders.py"), "--token-owner", token_owner, "--token-env", token_env, "--date-from", config["STATISTICS_DATE_FROM"], "--flag", str(config["STATISTICS_FLAG"]), "--sleep-seconds", str(config["STATISTICS_SLEEP_SECONDS"]), "--max-pages", str(config["STATISTICS_MAX_PAGES"]), "--output-dir", str(bronze_dir / "official" / "orders"), "--save-raw-pages"], args.dry_run)
            run([sys.executable, str(script_dir / "run_wb_statistics_sales.py"), "--token-owner", token_owner, "--token-env", token_env, "--date-from", config["STATISTICS_DATE_FROM"], "--flag", str(config["STATISTICS_FLAG"]), "--sleep-seconds", str(config["STATISTICS_SLEEP_SECONDS"]), "--max-pages", str(config["STATISTICS_MAX_PAGES"]), "--output-dir", str(bronze_dir / "official" / "sales"), "--save-raw-pages"], args.dry_run)
            run([sys.executable, str(script_dir / "run_wb_sales_funnel_products.py"), "--token-owner", token_owner, "--token-env", token_env, "--date-from", config["SALES_FUNNEL_DATE_FROM"], "--date-to", config["SALES_FUNNEL_DATE_TO"], "--limit", str(config["SALES_FUNNEL_LIMIT"]), "--sleep-seconds", str(config["SALES_FUNNEL_SLEEP_SECONDS"]), "--max-pages", str(config["SALES_FUNNEL_MAX_PAGES"]), "--output-dir", str(bronze_dir / "official" / "prices"), "--save-raw-pages"], args.dry_run)
            if args.dry_run:
                print("=" * 100)
                print(f"Would extract seller nm_ids for {token_owner} into {owner_nm_ids_file}")
            else:
                count = extract_seller_nm_ids_for_owner(bronze_dir, token_owner, owner_nm_ids_file)
                print(f"Seller nm_id count for {token_owner} intraday official prices: {count}")
            if config["RUN_PRICES_API"]:
                run([sys.executable, str(script_dir / "run_wb_prices_goods_filter.py"), "--token-owner", token_owner, "--token-env", token_env, "--nm-ids-file", str(owner_nm_ids_file), "--batch-size", str(config["PRICES_BATCH_SIZE"]), "--sleep-seconds", str(config["PRICES_SLEEP_SECONDS"]), "--output-dir", str(bronze_dir / "official" / "prices"), "--save-raw-pages"], args.dry_run)
            if config["RUN_ADV_API"]:
                run([sys.executable, str(script_dir / "run_wb_adv_campaigns.py"), "--token-owner", token_owner, "--token-env", token_env, "--date-from", config["ADV_DATE_FROM"], "--date-to", config["ADV_DATE_TO"], "--max-campaigns", str(config["ADV_MAX_CAMPAIGNS"]), "--fullstats-batch-size", str(config["ADV_FULLSTATS_BATCH_SIZE"]), "--normquery-batch-size", str(config["ADV_NORMQUERY_BATCH_SIZE"]), "--sleep-fullstats-seconds", str(config["ADV_SLEEP_FULLSTATS_SECONDS"]), "--sleep-normquery-seconds", str(config["ADV_SLEEP_NORMQUERY_SECONDS"]), "--output-dir", str(bronze_dir / "official" / "ads"), "--save-raw-pages"], args.dry_run)
            if config["RUN_PROMO_API"]:
                promo_cmd = [sys.executable, str(script_dir / "run_wb_promo_calendar.py"), "--token-owner", token_owner, "--token-env", token_env, "--start-date-time", config["PROMO_START_DATE_TIME"], "--end-date-time", config["PROMO_END_DATE_TIME"], "--limit", str(config["PROMO_LIMIT"]), "--max-pages", str(config["PROMO_MAX_PAGES"]), "--sleep-seconds", str(config["PROMO_SLEEP_SECONDS"]), "--output-dir", str(bronze_dir / "official" / "promo"), "--save-raw-pages"]
                if config["PROMO_ALL_PROMO"]:
                    promo_cmd.append("--all-promo")
                if config["PROMO_FETCH_DETAILS"]:
                    promo_cmd.append("--fetch-details")
                if config["PROMO_FETCH_NOMENCLATURES"]:
                    promo_cmd.append("--fetch-nomenclatures")
                run(promo_cmd, args.dry_run)

    history_paths = None
    if not args.disable_history:
        history_root = Path(args.history_root) if args.history_root else output_root / "history"
        history_date = args.history_date or date.today().isoformat()
        history_paths = history_store.publish_intraday_run(
            run_bronze_dir=bronze_dir,
            history_root=history_root,
            history_date=history_date,
            snapshot_name=f"snapshot_{stamp}",
            dry_run=args.dry_run,
        )
        print(f"Published history snapshot: {history_paths.snapshot_dir}")

    run([sys.executable, str(script_dir / "build_silver_layer.py"), "--bronze-dir", str(bronze_dir), "--output-dir", str(silver_dir), "--local-timezone", config["LOCAL_TIMEZONE"]], args.dry_run)
    run([sys.executable, str(script_dir / "build_gold_layer.py"), "--silver-dir", str(silver_dir), "--bronze-dir", str(bronze_dir), "--input-dir", config["QUERY_EXCEL_INPUT_DIR"], "--output-dir", str(gold_dir)], args.dry_run)

    report_gold_dir = gold_dir
    report_silver_dir = silver_dir
    if history_paths is not None:
        run([sys.executable, str(script_dir / "build_silver_layer.py"), "--bronze-dir", str(history_paths.bronze_dir), "--output-dir", str(history_paths.silver_dir), "--local-timezone", config["LOCAL_TIMEZONE"]], args.dry_run)
        run([sys.executable, str(script_dir / "build_gold_layer.py"), "--silver-dir", str(history_paths.silver_dir), "--bronze-dir", str(history_paths.bronze_dir), "--input-dir", config["QUERY_EXCEL_INPUT_DIR"], "--output-dir", str(history_paths.gold_dir)], args.dry_run)
        report_gold_dir = history_paths.gold_dir
        report_silver_dir = history_paths.silver_dir

    run([sys.executable, str(script_dir / "build_daily_control_report.py"), "--gold-dir", str(report_gold_dir), "--silver-dir", str(report_silver_dir), "--output-dir", str(repo_root / "output" / "reports"), "--report-date", date.today().isoformat()], args.dry_run)

    print("=" * 100)
    print("Intraday control pipeline complete.")
    print(f"Bronze: {bronze_dir}")
    print(f"Silver: {silver_dir}")
    print(f"Gold:   {gold_dir}")
    if history_paths is not None:
        print(f"History Bronze: {history_paths.bronze_dir}")
        print(f"History Silver: {history_paths.silver_dir}")
        print(f"History Gold:   {history_paths.gold_dir}")


if __name__ == "__main__":
    main()
