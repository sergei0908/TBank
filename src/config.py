"""Load project settings and reconcile the forecast horizon with official rules."""

import json
from pathlib import Path
from typing import Any

import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parents[1]


def load_config(path: Path = ROOT / "configs/config.yaml") -> dict[str, Any]:
    """Read project settings and reject inconsistent evaluation periods."""
    config = yaml.safe_load(path.read_text(encoding="utf-8"))
    periods = config["periods"]
    rules_path = ROOT / config["paths"]["raw_data"] / "offer_rules.json"
    rules = json.loads(rules_path.read_text())
    bounds = [periods["forecast_start"], periods["forecast_end"]]
    months = pd.period_range(*bounds, freq="M")
    if bounds != rules["months"]["evaluation"] or len(months) != rules["evaluation_horizon_months"]:
        raise ValueError("Forecast period conflicts with offer_rules.json")
    return config
