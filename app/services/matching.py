"""Recipient matching and allocation optimisation engine.

Provides:
1. Simple ranked heuristic matcher (distance + capacity + category + deadline urgency)
2. Nearest-eligible-recipient baseline (for rigorous evaluation comparison)
3. Capacity- and deadline-aware optimiser using Google OR-Tools (GLOP/CBC via pywraplp)
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import numpy as np
from scipy.optimize import linprog

try:
    from ortools.linear_solver import pywraplp
except Exception:  # pragma: no cover
    pywraplp = None

from app.models.entities import Donation, Organisation
from app.utils.geo import haversine_km


def _as_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _recipient_available_capacity(org: Organisation) -> float:
    cap = org.capabilities
    if not cap or not cap.is_accepting:
        return 0.0
    return round(max(0.0, cap.maximum_capacity_kg - cap.current_committed_kg), 2)


def _is_compatible(donation: Donation, recipient: Organisation, max_distance_km: float) -> tuple[bool, float]:
    cap = recipient.capabilities
    if not cap or not cap.is_accepting:
        return False, 0.0
    if _recipient_available_capacity(recipient) <= 0:
        return False, 0.0
    if donation.donor_id == recipient.organisation_id:
        return False, 0.0
    if cap.accepted_food_categories and donation.food_category not in cap.accepted_food_categories:
        return False, 0.0
    if cap.storage_capabilities and donation.storage_condition not in cap.storage_capabilities:
        return False, 0.0

    dist = haversine_km(
        donation.donor.latitude,
        donation.donor.longitude,
        recipient.latitude,
        recipient.longitude,
    )
    if dist > max_distance_km:
        return False, dist
    return True, dist


def rank_recipients_for_donation(
    donation: Donation,
    recipients: list[Organisation],
    max_distance_km: float = 25.0,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Rank eligible recipients for a single donation using an explainable score."""
    current = _as_utc(now or datetime.now(timezone.utc))
    hours_left = max(0.0, (_as_utc(donation.collection_deadline) - current).total_seconds() / 3600.0)
    results: list[dict[str, Any]] = []

    for r in recipients:
        ok, dist = _is_compatible(donation, r, max_distance_km)
        if not ok:
            continue
        avail_cap = _recipient_available_capacity(r)
        proposed_qty = round(min(donation.quantity_kg, avail_cap), 2)

        dist_score = max(0.0, 1.0 - (dist / max_distance_km))
        cap_fit = proposed_qty / max(donation.quantity_kg, 0.01)
        urgency_boost = 1.0 if hours_left <= 3.0 else 0.7

        # Weighted transparent score out of 100
        score = round((0.45 * dist_score + 0.40 * cap_fit + 0.15 * urgency_boost) * 100.0, 1)
        explanation = (
            f"Distance {dist:.1f} km; available capacity {avail_cap:.1f} kg "
            f"(covers {cap_fit * 100:.0f}% of batch); storage '{donation.storage_condition}' supported; "
            f"{hours_left:.1f} h until deadline."
        )
        results.append(
            {
                "donation_id": donation.donation_id,
                "recipient_id": r.organisation_id,
                "recipient_name": r.name,
                "distance_km": dist,
                "available_capacity_kg": avail_cap,
                "match_score": score,
                "proposed_quantity_kg": proposed_qty,
                "allocation_method": "ranked_heuristic",
                "explanation": explanation,
            }
        )

    results.sort(key=lambda x: (-x["match_score"], x["distance_km"]))
    return results


def _compute_summary(
    method: str,
    solver_status: str,
    donations: list[Donation],
    allocations: list[dict[str, Any]],
    total_cost: float,
) -> dict[str, Any]:
    total_available = round(sum(d.quantity_kg for d in donations), 2)
    total_allocated = round(sum(a["allocated_kg"] for a in allocations), 2)
    unallocated = round(max(0.0, total_available - total_allocated), 2)
    rate = round((total_allocated / total_available * 100.0) if total_available > 0 else 0.0, 1)
    if total_allocated > 0:
        avg_dist = round(
            sum(a["distance_km"] * a["allocated_kg"] for a in allocations) / total_allocated,
            2,
        )
    else:
        avg_dist = 0.0

    return {
        "method": method,
        "solver_status": solver_status,
        "total_eligible_donations": len(donations),
        "total_available_kg": total_available,
        "total_allocated_kg": total_allocated,
        "unallocated_kg": unallocated,
        "allocation_rate_pct": rate,
        "average_distance_km": avg_dist,
        "total_objective_cost": round(total_cost, 2),
        "allocations": allocations,
    }


def run_nearest_baseline(
    donations: list[Donation],
    recipients: list[Organisation],
    max_distance_km: float = 25.0,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Greedy nearest-eligible-recipient baseline sorted by creation order."""
    current = _as_utc(now or datetime.now(timezone.utc))
    remaining_cap = {r.organisation_id: _recipient_available_capacity(r) for r in recipients}
    allocations: list[dict[str, Any]] = []
    total_cost = 0.0
    unallocated_penalty = 50.0

    for d in donations:
        rem_d = d.quantity_kg
        hours_left = max(0.0, (_as_utc(d.collection_deadline) - current).total_seconds() / 3600.0)
        candidates = []
        for r in recipients:
            if remaining_cap.get(r.organisation_id, 0.0) <= 0:
                continue
            ok, dist = _is_compatible(d, r, max_distance_km)
            if ok:
                candidates.append((dist, r))
        candidates.sort(key=lambda x: x[0])

        for dist, r in candidates:
            if rem_d <= 0.01:
                break
            take = round(min(rem_d, remaining_cap[r.organisation_id]), 2)
            if take <= 0:
                continue
            rem_d -= take
            remaining_cap[r.organisation_id] -= take
            total_cost += take * dist
            allocations.append(
                {
                    "donation_id": d.donation_id,
                    "donation_title": d.title,
                    "donor_name": d.donor.name,
                    "recipient_id": r.organisation_id,
                    "recipient_name": r.name,
                    "distance_km": dist,
                    "allocated_kg": take,
                    "urgency_hours_remaining": round(hours_left, 1),
                    "explanation": f"Nearest eligible baseline ({dist:.1f} km).",
                }
            )
        if rem_d > 0.01:
            total_cost += rem_d * unallocated_penalty

    return _compute_summary(
        method="nearest_baseline",
        solver_status="GREEDY_COMPLETED",
        donations=donations,
        allocations=allocations,
        total_cost=total_cost,
    )


def _run_scipy_linprog_optimisation(
    donations: list[Donation],
    recipients: list[Organisation],
    max_distance_km: float = 25.0,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Exact optimal LP fallback using SciPy HiGHS when OR-Tools DLL is unavailable."""
    current = _as_utc(now or datetime.now(timezone.utc))
    unallocated_penalty = 50.0

    c_obj: list[float] = []
    bounds: list[tuple[float, float]] = []
    var_meta: list[tuple[str, Any]] = []
    don_indices: dict[int, list[int]] = {d.donation_id: [] for d in donations}
    rec_indices: dict[int, list[int]] = {r.organisation_id: [] for r in recipients}

    for d in donations:
        hours_left = max(0.0, (_as_utc(d.collection_deadline) - current).total_seconds() / 3600.0)
        urgency_weight = 1.6 if hours_left <= 3.0 else (1.2 if hours_left <= 8.0 else 0.8)

        u_idx = len(c_obj)
        c_obj.append(unallocated_penalty * urgency_weight)
        bounds.append((0.0, d.quantity_kg))
        var_meta.append(("u", (d,)))
        don_indices[d.donation_id].append(u_idx)

        for r in recipients:
            ok, dist = _is_compatible(d, r, max_distance_km)
            if not ok:
                continue
            avail_cap = _recipient_available_capacity(r)
            max_flow = min(d.quantity_kg, avail_cap)
            x_idx = len(c_obj)
            c_obj.append(dist * urgency_weight)
            bounds.append((0.0, max_flow))
            var_meta.append(("x", (d, r, dist, hours_left)))
            don_indices[d.donation_id].append(x_idx)
            rec_indices[r.organisation_id].append(x_idx)

    n_vars = len(c_obj)
    A_eq = np.zeros((len(donations), n_vars), dtype=float)
    b_eq = np.zeros(len(donations), dtype=float)
    for row_i, d in enumerate(donations):
        for v_idx in don_indices[d.donation_id]:
            A_eq[row_i, v_idx] = 1.0
        b_eq[row_i] = d.quantity_kg

    active_recs = [
        r for r in recipients
        if _recipient_available_capacity(r) > 0 and rec_indices[r.organisation_id]
    ]
    if active_recs:
        A_ub = np.zeros((len(active_recs), n_vars), dtype=float)
        b_ub = np.zeros(len(active_recs), dtype=float)
        for row_i, r in enumerate(active_recs):
            for v_idx in rec_indices[r.organisation_id]:
                A_ub[row_i, v_idx] = 1.0
            b_ub[row_i] = _recipient_available_capacity(r)
    else:
        A_ub = None
        b_ub = None

    res = linprog(c=c_obj, A_ub=A_ub, b_ub=b_ub, A_eq=A_eq, b_eq=b_eq, bounds=bounds, method="highs")

    allocations: list[dict[str, Any]] = []
    if res.success and res.x is not None:
        for v_idx, (kind, meta) in enumerate(var_meta):
            if kind != "x":
                continue
            qty = round(float(res.x[v_idx]), 2)
            if qty < 0.05:
                continue
            d, r, dist, hours_left = meta
            allocations.append(
                {
                    "donation_id": d.donation_id,
                    "donation_title": d.title,
                    "donor_name": d.donor.name,
                    "recipient_id": r.organisation_id,
                    "recipient_name": r.name,
                    "distance_km": dist,
                    "allocated_kg": qty,
                    "urgency_hours_remaining": round(hours_left, 1),
                    "explanation": (
                        f"Exact LP optimal flow (SciPy HiGHS fallback): {qty:.1f} kg, "
                        f"{dist:.1f} km, {hours_left:.1f} h deadline urgency."
                    ),
                }
            )
    allocations.sort(key=lambda a: (a["urgency_hours_remaining"], a["distance_km"]))

    return _compute_summary(
        method="ortools_optimised",
        solver_status="OPTIMAL (HiGHS)" if res.success else "INFEASIBLE",
        donations=donations,
        allocations=allocations,
        total_cost=float(res.fun) if res.success else 0.0,
    )


def run_ortools_optimisation(
    donations: list[Donation],
    recipients: list[Organisation],
    max_distance_km: float = 25.0,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Capacity- and deadline-aware multi-donation allocation using Google OR-Tools (or SciPy HiGHS fallback)."""
    current = _as_utc(now or datetime.now(timezone.utc))
    if not donations or not recipients:
        return _compute_summary("ortools_optimised", "NO_ELIGIBLE_ITEMS", donations, [], 0.0)

    if pywraplp is None:
        return _run_scipy_linprog_optimisation(donations, recipients, max_distance_km, now)

    solver = pywraplp.Solver.CreateSolver("GLOP")
    if solver is None:  # pragma: no cover
        return _run_scipy_linprog_optimisation(donations, recipients, max_distance_km, now)

    objective = solver.Objective()
    unallocated_penalty = 50.0  # per kg unallocated

    x_vars: dict[tuple[int, int], Any] = {}
    edge_meta: dict[tuple[int, int], tuple[Donation, Organisation, float, float]] = {}

    for d in donations:
        hours_left = max(0.0, (_as_utc(d.collection_deadline) - current).total_seconds() / 3600.0)
        # Smaller hours_left => stronger incentive to allocate urgently (lower cost penalty)
        # Further donations get higher travel-time delay risk on urgent items.
        urgency_weight = 1.6 if hours_left <= 3.0 else (1.2 if hours_left <= 8.0 else 0.8)

        d_constraint = solver.Constraint(d.quantity_kg, d.quantity_kg, f"don_{d.donation_id}")
        u_var = solver.NumVar(0.0, d.quantity_kg, f"unalloc_{d.donation_id}")
        d_constraint.SetCoefficient(u_var, 1.0)
        # Extra penalty for leaving urgent food unallocated
        objective.SetCoefficient(u_var, unallocated_penalty * urgency_weight)

        for r in recipients:
            ok, dist = _is_compatible(d, r, max_distance_km)
            if not ok:
                continue
            avail_cap = _recipient_available_capacity(r)
            max_flow = min(d.quantity_kg, avail_cap)
            var = solver.NumVar(0.0, max_flow, f"x_{d.donation_id}_{r.organisation_id}")
            d_constraint.SetCoefficient(var, 1.0)

            # Distance cost + urgency-scaled travel risk
            cost_per_kg = dist * urgency_weight
            objective.SetCoefficient(var, cost_per_kg)
            x_vars[(d.donation_id, r.organisation_id)] = var
            edge_meta[(d.donation_id, r.organisation_id)] = (d, r, dist, hours_left)

    for r in recipients:
        avail_cap = _recipient_available_capacity(r)
        if avail_cap <= 0:
            continue
        r_constraint = solver.Constraint(0.0, avail_cap, f"rec_{r.organisation_id}")
        for (did, rid), var in x_vars.items():
            if rid == r.organisation_id:
                r_constraint.SetCoefficient(var, 1.0)

    objective.SetMinimization()
    status_code = solver.Solve()
    status_map = {
        pywraplp.Solver.OPTIMAL: "OPTIMAL",
        pywraplp.Solver.FEASIBLE: "FEASIBLE",
        pywraplp.Solver.INFEASIBLE: "INFEASIBLE",
        pywraplp.Solver.UNBOUNDED: "UNBOUNDED",
    }
    status_label = status_map.get(status_code, "UNKNOWN")

    allocations: list[dict[str, Any]] = []
    if status_code in (pywraplp.Solver.OPTIMAL, pywraplp.Solver.FEASIBLE):
        for key, var in x_vars.items():
            qty = round(float(var.solution_value()), 2)
            if qty < 0.05:
                continue
            d, r, dist, hours_left = edge_meta[key]
            allocations.append(
                {
                    "donation_id": d.donation_id,
                    "donation_title": d.title,
                    "donor_name": d.donor.name,
                    "recipient_id": r.organisation_id,
                    "recipient_name": r.name,
                    "distance_km": dist,
                    "allocated_kg": qty,
                    "urgency_hours_remaining": round(hours_left, 1),
                    "explanation": (
                        f"OR-Tools optimal flow: {qty:.1f} kg, {dist:.1f} km, "
                        f"{hours_left:.1f} h deadline urgency."
                    ),
                }
            )
    allocations.sort(key=lambda a: (a["urgency_hours_remaining"], a["distance_km"]))

    return _compute_summary(
        method="ortools_optimised",
        solver_status=status_label,
        donations=donations,
        allocations=allocations,
        total_cost=float(objective.Value()) if status_code in (pywraplp.Solver.OPTIMAL, pywraplp.Solver.FEASIBLE) else 0.0,
    )
