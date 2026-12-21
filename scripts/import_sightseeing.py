"""Import the anonymized event archive alongside the active app database."""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.services.supplier_tours import DEFAULT_ARCHIVE, ensure_supplier_data  # noqa: E402

if __name__ == "__main__":
    ensure_supplier_data(Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_ARCHIVE)
