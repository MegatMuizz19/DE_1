"""
First-run setup: create the synthetic data if it is not there yet
=================================================================

docker compose runs this once before the API starts, so a fresh clone needs no manual step.
If the data already exists it is left alone, so simulated days are never lost.

Usage: python src/setup_data.py
"""

import logging
import os
import subprocess
import sys
from pathlib import Path

logger = logging.getLogger("setup_data")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
GENERATOR = PROJECT_ROOT / "src" / "data_generation" / "generate_synthetic_transactions.py"
# What the mock API serves, and what load_reference.py reads.
NEEDED = ("transactions.json", "transactions_clean.csv")


def make_writable(folder: Path) -> None:
    """Let every container write to the data folder.

    On Linux, Docker creates it owned by root, and Airflow does not run as root.
    Where this is not allowed (or not needed, as on Windows), carry on.
    """
    for path in (folder, *folder.rglob("*")):
        try:
            path.chmod(0o777 if path.is_dir() else 0o666)
        except OSError:
            logger.debug("Could not change permissions of %s", path)


def ensure_data(data_dir: Path) -> bool:
    """Generate the data if none of it exists. Returns True if it generated."""
    raw_dir = data_dir / "raw"
    missing = [name for name in NEEDED if not (raw_dir / name).exists()]
    if not missing:
        logger.info("Data already exists in %s, leaving it alone", raw_dir)
        return False
    if len(missing) < len(NEEDED):
        # Generating now would overwrite the file that is still there.
        raise RuntimeError(f"{raw_dir} is incomplete (missing {missing}). Delete it and rerun.")
    subprocess.run(
        [sys.executable, str(GENERATOR)],
        check=True,
        env={**os.environ, "DE_DATA_DIR": str(data_dir)},
    )
    return True


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    data_dir = Path(os.environ.get("DE_DATA_DIR", PROJECT_ROOT / "data"))
    try:
        ensure_data(data_dir)
    except (RuntimeError, subprocess.CalledProcessError) as e:
        logger.error("%s", e)
        return 1
    make_writable(data_dir)
    return 0


if __name__ == "__main__":
    sys.exit(main())
