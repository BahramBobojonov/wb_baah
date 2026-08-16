from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path


PUBLIC_FILES = {
    "serp_products.csv",
    "query_totals.csv",
    "serp_summary.csv",
    "warehouse_distribution.csv",
    "suggests.csv",
    "collection_errors.csv",
}


@dataclass(frozen=True)
class HistoryPaths:
    day_root: Path
    bronze_dir: Path
    silver_dir: Path
    gold_dir: Path
    snapshot_dir: Path


def _copy_file(src: Path, dst: Path, dry_run: bool) -> None:
    if dry_run:
        print(f"Would copy {src} -> {dst}")
        return
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)


def _copy_tree(src: Path, dst: Path, dry_run: bool) -> None:
    if not src.exists():
        return
    if dry_run:
        print(f"Would copy tree {src} -> {dst}")
        return
    shutil.copytree(src, dst, dirs_exist_ok=True)


def publish_intraday_run(
    run_bronze_dir: Path,
    history_root: Path,
    history_date: str,
    snapshot_name: str,
    dry_run: bool = False,
) -> HistoryPaths:
    """Publish one run folder into an append-only CSV history layout.

    The history layout intentionally keeps every run under a snapshot folder.
    Existing Silver/Gold builders can then read all snapshots recursively today,
    while a later PostgreSQL implementation can map every copied CSV row to an
    append-only fact table with the same grain.
    """
    day_root = history_root / history_date
    bronze_dir = day_root / "bronze"
    silver_dir = day_root / "silver"
    gold_dir = day_root / "gold"
    snapshot_dir = bronze_dir / "snapshots" / snapshot_name

    public_src = run_bronze_dir / "public_competitor" / "public"
    public_dst = snapshot_dir / "public_competitor" / "public"
    if public_src.exists():
        for src in sorted(public_src.iterdir()):
            if src.is_file() and src.name in PUBLIC_FILES:
                _copy_file(src, public_dst / src.name, dry_run)

    cards_src = run_bronze_dir / "public_competitor" / "cards"
    if cards_src.exists():
        _copy_tree(cards_src, snapshot_dir / "public_competitor" / "cards", dry_run)

    official_src = run_bronze_dir / "official"
    if official_src.exists():
        _copy_tree(official_src, snapshot_dir / "official", dry_run)

    input_src = run_bronze_dir / "input"
    staging_src = run_bronze_dir / "_staging"
    _copy_tree(input_src, bronze_dir / "input", dry_run)
    _copy_tree(staging_src, bronze_dir / "_staging", dry_run)

    return HistoryPaths(
        day_root=day_root,
        bronze_dir=bronze_dir,
        silver_dir=silver_dir,
        gold_dir=gold_dir,
        snapshot_dir=snapshot_dir,
    )
