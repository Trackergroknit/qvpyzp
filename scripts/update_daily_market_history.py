from __future__ import annotations

import json
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from quant_dashboard.daily_recommendation import run_update_cli


if __name__ == "__main__":
    print(json.dumps(run_update_cli(), ensure_ascii=False, indent=2))
