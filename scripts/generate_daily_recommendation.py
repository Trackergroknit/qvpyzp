# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
from __future__ import annotations

import json
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from quant_dashboard.daily_recommendation import run_generate_cli


if __name__ == "__main__":
    print(json.dumps(run_generate_cli(), ensure_ascii=False, indent=2))
