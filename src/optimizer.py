"""Select cashback offers for all segments under one quarterly budget."""

from collections import Counter
from decimal import Decimal
from numbers import Integral

import numpy as np
import pandas as pd
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import coo_matrix

from .config import load_config, load_offer_rules
from .economics import KEY

COST = "nominal_cost_rub"


def _greedy(rows, scores, costs, budget, cap):
    # Rows already have a stable order by segment, category and rate.
    order = sorted(
        range(len(rows)),
        key=lambda i: (
            costs[i] != 0,
            -scores[i] / costs[i] if costs[i] else 0,
            -scores[i],
            costs[i],
            i,
        ),
    )
    affordable = (i for i in range(len(rows)) if cap and costs[i] <= budget)
    best_single = max(affordable, key=scores.__getitem__, default=None)
    slots = Counter()
    used = set()
    chosen = []
    for i in order:
        segment, category = rows.at[i, "segment_id"], rows.at[i, "category_id"]
        if costs[i] > budget or slots[segment] >= cap or (segment, category) in used:
            continue
        chosen.append(i)
        slots[segment] += 1
        used.add((segment, category))
        budget -= costs[i]
    if best_single is not None and scores[best_single] > sum(scores[i] for i in chosen):
        return [best_single]
    return chosen


def _constraints(rows, cap, budget):
    pairs = rows.groupby(KEY[:2], sort=False).ngroup().to_numpy()
    segments = rows.groupby("segment_id", sort=False).ngroup().to_numpy()
    n_pairs, n_segments = pairs.max() + 1, segments.max() + 1
    n = len(rows)
    matrix = coo_matrix(
        (
            np.r_[np.ones(n * 2), rows[COST]],
            (
                np.r_[pairs, n_pairs + segments, np.full(n, n_pairs + n_segments)],
                np.tile(np.arange(n), 3),
            ),
        ),
        shape=(n_pairs + n_segments + 1, n),
    ).tocsc()
    return LinearConstraint(
        matrix, -np.inf, np.r_[np.ones(n_pairs), np.full(n_segments, cap), budget]
    )


def optimize_cashback(
    candidates: pd.DataFrame,
    budget_rub: float,
    max_categories: int = 3,
    objective_column: str = "score_rub",
    *,
    config: dict | None = None,
) -> tuple[pd.DataFrame, dict]:
    """Return selected candidate rows and solver diagnostics for a quarterly scenario.

    The budget applies across all segments. A feasible greedy policy is retained
    if HiGHS fails, returns an invalid incumbent, or times out with a worse score.
    """
    config = load_config() if config is None else config
    rules = load_offer_rules(config)
    budget = Decimal(str(budget_rub))
    if not budget.is_finite() or budget < 0 or not np.isfinite(float(budget)):
        raise ValueError("Budget must be finite and nonnegative")
    if (
        isinstance(max_categories, bool)
        or not isinstance(max_categories, Integral)
        or not (0 <= max_categories <= rules["max_categories_per_client_month"])
    ):
        raise ValueError("Category limit outside official bounds")
    if candidates[KEY].isna().any().any() or candidates.duplicated(KEY).any():
        raise ValueError("Missing or duplicate candidate key")
    if (
        not np.isfinite(candidates[[COST, objective_column]].to_numpy(dtype=float)).all()
        or candidates[COST].lt(0).any()
    ):
        raise ValueError("Scores and costs must be finite and costs nonnegative")

    allowed = (
        candidates.is_candidate.eq(True)
        & candidates.eligible.eq(True)
        & candidates.rate_pct.isin(rules["rate_grid_pct"])
        & candidates.rate_pct.le(candidates.r_max_pct)
        & candidates[objective_column].gt(0)
        & candidates[COST].le(float(budget))
    )
    rows = candidates.loc[allowed].sort_values(KEY).reset_index(drop=True)
    scores = [Decimal(str(x)) for x in rows[objective_column]]
    costs = [Decimal(str(x)) for x in rows[COST]]
    chosen = _greedy(rows, scores, costs, budget, max_categories)
    method, status, optimal, gap = "trivial", "trivial", True, None
    if len(rows) and max_categories:
        method, optimal = "greedy", False
        try:
            result = milp(
                c=-rows[objective_column].to_numpy(dtype=float),
                integrality=np.ones(len(rows)),
                bounds=Bounds(0, 1),
                constraints=_constraints(rows, max_categories, float(budget)),
                options={
                    "time_limit": config["optimization"]["time_limit_seconds"],
                    "mip_rel_gap": 0.0,
                },
            )
        except RuntimeError as exc:
            status = f"solver_error: {exc}"
        else:
            status = str(result.message)
            solver_gap = getattr(result, "mip_gap", None)
            if solver_gap is not None and np.isfinite(solver_gap):
                gap = float(solver_gap)
            x = result.x
            if result.status in (0, 1) and x is not None and np.isfinite(x).all():
                binary = np.rint(x)
                indices = np.flatnonzero(binary == 1).tolist()
                subset = rows.iloc[indices]
                feasible = (
                    np.all(np.abs(x - binary) <= 1e-6)
                    and np.isin(binary, [0, 1]).all()
                    and not subset.duplicated(KEY[:2]).any()
                    and subset.groupby("segment_id").size().le(max_categories).all()
                    and sum(costs[i] for i in indices) <= budget
                )
                # Compare objectives at the Float64 precision of the forecast contract.
                # Feasibility above uses the decimal costs without a budget tolerance.
                if feasible and float(sum(scores[i] for i in indices)) >= float(
                    sum(scores[i] for i in chosen)
                ):
                    chosen, method, optimal = indices, "milp", result.status == 0
    selected = rows.iloc[sorted(chosen)].copy()
    selected["is_selected"] = True
    selected["selection_reason"] = pd.Series(
        f"{method}: positive {objective_column} within budget and category limits",
        index=selected.index,
        dtype="string",
    )
    info = dict(
        optimizer=method,
        solver_status=f"greedy fallback (MILP: {status})" if method == "greedy" else status,
        is_optimal=optimal,
        mip_gap=gap if method == "milp" else None,
        nominal_cost_rub=float(sum(costs[i] for i in chosen)),
        objective_value=float(sum(scores[i] for i in chosen)),
    )
    return selected.reset_index(drop=True), info
