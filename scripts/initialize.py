import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from workbench.config import Settings  # noqa: E402
from workbench.db import Database  # noqa: E402


def main():
    database = Database(Settings().resolved_database_url())
    try:
        database.migrate()
    finally:
        database.close()


if __name__ == "__main__":
    main()
