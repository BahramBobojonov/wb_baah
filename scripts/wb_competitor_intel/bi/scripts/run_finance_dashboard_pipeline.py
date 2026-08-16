from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path


BI_ROOT = Path(__file__).resolve().parents[1]
PROJECT_ROOT = BI_ROOT.parent
RUNTIME = BI_ROOT / "runtime"


def latest_finance_workbook() -> Path:
    candidates = [
        path
        for path in (PROJECT_ROOT / "output" / "finance_weekly").glob(
            "run_*/wb_finance_*_fresh.xlsx"
        )
        if "manager" not in path.name.lower()
    ]
    if not candidates:
        raise FileNotFoundError(
            "No fresh detailed finance workbook found; pass --workbook explicitly"
        )
    return max(candidates, key=lambda path: path.stat().st_mtime)


def run(command: list[str]) -> None:
    print("RUN:", " ".join(command))
    subprocess.run(command, cwd=PROJECT_ROOT, check=True)


def postgres_user() -> str:
    env_path = BI_ROOT / ".env"
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        if raw_line.startswith("POSTGRES_USER="):
            return raw_line.split("=", 1)[1].strip()
    raise RuntimeError("POSTGRES_USER is missing in bi/.env")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Refresh only WB finance CSV, PostgreSQL and Metabase factoids"
    )
    parser.add_argument("--workbook", type=Path)
    parser.add_argument("--skip-docker-up", action="store_true")
    parser.add_argument("--skip-bootstrap", action="store_true")
    parser.add_argument("--skip-validate", action="store_true")
    args = parser.parse_args()
    workbook = (args.workbook or latest_finance_workbook()).resolve()

    run([
        sys.executable,
        str(BI_ROOT / "scripts" / "prepare_finance_csv.py"),
        "--workbook", str(workbook),
        "--output-dir", str(RUNTIME),
    ])
    if not args.skip_docker_up:
        run([
            "docker", "compose", "-f", str(BI_ROOT / "docker-compose.yml"),
            "up", "-d",
        ])
    run([
        "docker", "exec", "wb-bi-postgres", "psql",
        "-v", "ON_ERROR_STOP=1", "-U", postgres_user(), "-d", "wb_analytics",
        "-f", "/opt/wb-bi/sql/finance_refresh.sql",
    ])
    if not args.skip_bootstrap:
        run([
            sys.executable,
            str(BI_ROOT / "scripts" / "bootstrap_metabase.py"),
            "--finance-only",
        ])
    if not args.skip_validate:
        run([
            sys.executable,
            str(BI_ROOT / "scripts" / "validate_finance_metabase.py"),
        ])
    print(f"Finance dashboard refreshed from: {workbook}")


if __name__ == "__main__":
    main()
