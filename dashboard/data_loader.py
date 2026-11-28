"""Загрузка одного согласованного снимка решений BE для дашборда (CONTRACTS §13)."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
ARTIFACTS = ROOT / "artifacts"

# Порядок поиска: реальный запуск BE, затем демонстрационный.
MANIFEST_CANDIDATES = [
    ARTIFACTS / "manifest.json",
    ARTIFACTS / "mock" / "decision" / "manifest.json",
]
SNAPSHOT_TABLES = [
    "segments",
    "predictions",
    "monthly_predictions",
    "candidates",
    "recommendations",
    "selected_offers",
]


@dataclass
class Snapshot:
    """Все артефакты одного запуска; дашборд не смешивает разные run_id."""

    path: Path
    manifest: dict
    tables: dict[str, pd.DataFrame] = field(default_factory=dict)
    budget: dict = field(default_factory=dict)
    validation: dict = field(default_factory=dict)
    submission: pd.DataFrame | None = None
    submission_name: str | None = None
    extras: dict = field(default_factory=dict)

    @property
    def is_mock(self) -> bool:
        return bool(self.manifest.get("is_mock", True))

    @property
    def run_id(self) -> str:
        return str(self.manifest.get("run_id", "unknown"))

    def table(self, name: str) -> pd.DataFrame:
        return self.tables.get(name, pd.DataFrame())


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def resolve_snapshot_dir(explicit: str | None = None) -> Path | None:
    """Каталог снимка: явный путь, переменная DASHBOARD_SNAPSHOT или последний manifest."""
    explicit = explicit or os.environ.get("DASHBOARD_SNAPSHOT")
    if explicit:
        path = Path(explicit)
        path = path if path.is_absolute() else ROOT / path
        return path if (path / "manifest.json").exists() else None
    for manifest_path in MANIFEST_CANDIDATES:
        meta = _read_json(manifest_path)
        if not meta:
            continue
        snapshot = meta.get("snapshot_path")
        if snapshot:
            candidate = manifest_path.parent / Path(str(snapshot).replace("\\", "/"))
            if (candidate / "manifest.json").exists():
                return candidate
        return manifest_path.parent
    return None


def snapshot_version(path: Path) -> float:
    """Ключ кеша: меняется при перезаписи manifest (новый run_id)."""
    return (path / "manifest.json").stat().st_mtime


def load_snapshot(path: Path) -> Snapshot:
    snap = Snapshot(path=path, manifest=_read_json(path / "manifest.json"))
    for name in SNAPSHOT_TABLES:
        file = path / f"{name}.parquet"
        if file.exists():
            snap.tables[name] = pd.read_parquet(file)
    snap.budget = _read_json(path / "budget_summary.json")
    snap.validation = _read_json(path / "validation_report.json")
    for csv_name in ("submission.csv", "preview.csv"):
        if (path / csv_name).exists():
            snap.submission = pd.read_csv(path / csv_name, sep=";")
            snap.submission_name = csv_name
            break
    snap.extras = _load_extras(snap)
    return snap


def _load_extras(snap: Snapshot) -> dict:
    """Профили ML1, метрики ML2 и проверки аналитика — только для реального запуска."""
    extras: dict = {}
    if snap.is_mock:
        return extras
    for name in ("segment_profiles", "segment_category_profiles"):
        file = ARTIFACTS / f"{name}.parquet"
        if file.exists():
            extras[name] = pd.read_parquet(file)
    for name in ("model_metrics", "segmentation_metrics"):
        data = _read_json(ARTIFACTS / f"{name}.json")
        if data:
            extras[name] = data
    cross_path = ARTIFACTS / "analytics" / "economics_crosscheck.parquet"
    if cross_path.exists():
        cross = pd.read_parquet(cross_path)
        # Проверка аналитика относится к конкретному запуску: другой run_id не показываем.
        if "run_id" in cross and (cross["run_id"] == snap.run_id).all():
            extras["economics_crosscheck"] = cross
            validation = _read_json(ARTIFACTS / "analytics" / "economics_validation.json")
            if validation:
                extras["economics_validation"] = validation
    gate_path = ARTIFACTS / "analytics" / "strategy_gate.parquet"
    if gate_path.exists():
        gate = pd.read_parquet(gate_path)
        gate = gate[gate["run_id"] == snap.run_id]
        if len(gate):
            extras["strategy_gate"] = gate
    periods_path = ARTIFACTS / "analytics" / "strategy_gate_periods.parquet"
    if periods_path.exists():
        periods = pd.read_parquet(periods_path)
        periods = periods[periods["run_id"] == snap.run_id]
        if len(periods):
            extras["strategy_gate_periods"] = periods
    walk = _read_json(ARTIFACTS / "analytics" / "walk_forward.json")
    if walk:
        extras["walk_forward"] = walk
    review = _read_json(ARTIFACTS / "analytics" / "model_review.json")
    if review and review.get("run_id") == snap.run_id:
        extras["model_review"] = review
    return extras


def categories(snap: Snapshot) -> pd.DataFrame:
    """Справочник категорий из кандидатов снимка (id, название, m_c, лимит)."""
    cand = snap.table("candidates")
    cols = [c for c in ("category_id", "category_name", "m_c", "r_max_pct") if c in cand]
    if cand.empty or "category_id" not in cols:
        return pd.DataFrame(columns=["category_id", "category_name"])
    out = cand[cols].drop_duplicates("category_id").sort_values("category_id")
    if "category_name" not in out:
        out["category_name"] = out["category_id"].astype(str)
    return out.reset_index(drop=True)


def segment_names(snap: Snapshot) -> pd.DataFrame:
    seg = snap.table("segments")
    if seg.empty:
        return pd.DataFrame(columns=["segment_id", "segment_name"])
    return (
        seg.groupby("segment_id", as_index=False)
        .agg(segment_name=("segment_name", "first"), n_clients=("user_id", "nunique"))
        .sort_values("segment_id")
        .reset_index(drop=True)
    )


# --------------------------------------------------------------------------- история (факт)

HISTORY_FILES = {
    "segments": ARTIFACTS / "segments.parquet",
    "segment_profiles": ARTIFACTS / "segment_profiles.parquet",
    "segment_category_profiles": ARTIFACTS / "segment_category_profiles.parquet",
    "effect_rate": ARTIFACTS / "analytics" / "campaign_effect_rate.parquet",
    "effect_category_rate": ARTIFACTS / "analytics" / "campaign_effect_category_rate.parquet",
    "effect_segment_rate": ARTIFACTS / "analytics" / "campaign_effect_segment_rate.parquet",
    "balance": ARTIFACTS / "analytics" / "campaign_balance.parquet",
}


def history_version() -> float:
    """Ключ кеша исторических артефактов ML1 и аналитика."""
    return sum(p.stat().st_mtime for p in HISTORY_FILES.values() if p.exists())


def load_history() -> dict:
    """Исторические артефакты ML1 и аналитика; не зависят от снимка решений BE."""
    data: dict = {
        name: pd.read_parquet(path) for name, path in HISTORY_FILES.items() if path.exists()
    }
    metrics = _read_json(ARTIFACTS / "segmentation_metrics.json")
    if metrics:
        data["segmentation_metrics"] = metrics
    return data
