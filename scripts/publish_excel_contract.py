"""Create or refresh the read-only contract the SnM workbook loads from (see vol_fitter/db/excel_contract.py).

Rewrites the xl_ref_zone_map / xl_ref_calendars / xl_ref_holidays reference tables and (re)creates the xl_* views.
Safe to run repeatedly; it never touches vol_fitter's own tables. Re-run after changing
business_time.ZONE_CALENDARS or excel_contract.ZONE_CCY.

Usage:
    python scripts/publish_excel_contract.py
    python scripts/publish_excel_contract.py --print-user-sql     # SQL for a read-only MySQL user, not run

The workbook connects through a Windows ODBC DSN (default name "volfitter") using a read-only user.
Create that user yourself with the printed SQL, choosing the password, then add the DSN in
"ODBC Data Sources (64-bit)" with the MySQL ODBC 8.4 Unicode driver.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from vol_fitter import config
from vol_fitter.db.engine import build_engine
from vol_fitter.db.excel_contract import VIEWS, create_views, refresh_reference_tables

READ_ONLY_USER = "snm_reader"


def user_sql(database: str) -> str:
    grants = "\n".join(f"GRANT SELECT ON `{database}`.`{v}` TO '{READ_ONLY_USER}'@'localhost';" for v in VIEWS)
    return (f"CREATE USER IF NOT EXISTS '{READ_ONLY_USER}'@'localhost' IDENTIFIED BY '<choose a password>';\n"
            f"{grants}\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--print-user-sql", action="store_true", help="print the read-only user SQL and stop")
    args = parser.parse_args()
    if args.print_user_sql:
        print(user_sql(config.MySQLConfig.from_env().database))
        return
    engine = build_engine()
    refresh_reference_tables(engine)
    create_views(engine)


if __name__ == "__main__":
    main()
