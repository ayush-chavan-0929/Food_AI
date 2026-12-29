"""Demand forecasting pipeline with chronological evaluation.

Models compared:
1. Seasonal Naive (lag-7)
2. Moving Average (7-day rolling mean)
3. Exponential Smoothing (Holt-Winters via statsmodels)
4. XGBoost (feature-based ML with calendar, lag, rolling, holiday/event features)

Uses strictly chronological train/test splits (never random shuffling) and
reports MAE, RMSE, and WAPE (avoiding MAPE when demand can be near zero).
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import numpy as np
import pandas as pd

try:
    from statsmodels.tsa.holtwinters import ExponentialSmoothing
except Exception:  # pragma: no cover
    ExponentialSmoothing = None

try:
    from xgboost import XGBRegressor
except Exception:  # pragma: no cover
    XGBRegressor = None

try:
    from sklearn.ensemble import GradientBoostingRegressor
except Exception:  # pragma: no cover
    GradientBoostingRegressor = None


class _NumpyRidgeRegressor:
    """Pure-NumPy closed-form Ridge regression fallback (no extra native DLLs)."""

    def __init__(self, alpha: float = 1.0) -> None:
        self.alpha = alpha
        self.coef_: np.ndarray | None = None
        self.intercept_: float = 0.0
        self.mean_: np.ndarray | None = None
        self.std_: np.ndarray | None = None

    def fit(self, X: pd.DataFrame | np.ndarray, y: np.ndarray) -> "_NumpyRidgeRegressor":
        Xa = np.asarray(X, dtype=float)
        ya = np.asarray(y, dtype=float)
        self.mean_ = Xa.mean(axis=0)
        self.std_ = np.where(Xa.std(axis=0) > 1e-8, Xa.std(axis=0), 1.0)
        Xs = (Xa - self.mean_) / self.std_
        n_features = Xs.shape[1]
        self.intercept_ = float(ya.mean())
        yc = ya - self.intercept_
        self.coef_ = np.linalg.solve(Xs.T @ Xs + self.alpha * np.eye(n_features), Xs.T @ yc)
        return self

    def predict(self, X: pd.DataFrame | np.ndarray) -> np.ndarray:
        Xa = np.asarray(X, dtype=float)
        Xs = (Xa - self.mean_) / self.std_
        return Xs @ self.coef_ + self.intercept_


def compute_metrics(y_true: np.ndarray, y_pred: np.ndarray) -> dict[str, float]:
    y_true = np.asarray(y_true, dtype=float)
    y_pred = np.maximum(0.0, np.asarray(y_pred, dtype=float))
    abs_err = np.abs(y_true - y_pred)
    mae = float(np.mean(abs_err))
    rmse = float(np.sqrt(np.mean((y_true - y_pred) ** 2)))
    denom = float(np.sum(np.abs(y_true)))
    wape = float(np.sum(abs_err) / denom * 100.0) if denom > 1e-9 else 0.0
    return {
        "mae": round(mae, 2),
        "rmse": round(rmse, 2),
        "wape": round(wape, 2),
    }


def _seasonal_naive_forecast(train_y: np.ndarray, horizon: int, season: int = 7) -> np.ndarray:
    if len(train_y) < season:
        fill = float(np.mean(train_y)) if len(train_y) else 0.0
        return np.full(horizon, max(0.0, fill))
    last_season = train_y[-season:]
    reps = (horizon // season) + 1
    return np.maximum(0.0, np.tile(last_season, reps)[:horizon])


def _moving_average_forecast(train_y: np.ndarray, horizon: int, window: int = 7) -> np.ndarray:
    vals = list(train_y.astype(float))
    preds: list[float] = []
    for _ in range(horizon):
        w = vals[-window:] if len(vals) >= window else vals
        p = max(0.0, float(np.mean(w))) if w else 0.0
        preds.append(p)
        vals.append(p)
    return np.array(preds)


def _exp_smoothing_forecast(train_y: np.ndarray, horizon: int) -> np.ndarray:
    if ExponentialSmoothing is None or len(train_y) < 14:
        return _moving_average_forecast(train_y, horizon, window=7)
    try:
        model = ExponentialSmoothing(
            train_y,
            trend="add",
            seasonal="add",
            seasonal_periods=7,
            initialization_method="estimated",
        ).fit(optimized=True)
        preds = model.forecast(horizon)
        return np.maximum(0.0, np.asarray(preds, dtype=float))
    except Exception:
        return _moving_average_forecast(train_y, horizon, window=7)


def _build_features(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    dt = pd.to_datetime(out["record_date"])
    out["dow"] = dt.dt.dayofweek
    out["is_weekend"] = (out["dow"] >= 5).astype(int)
    out["month"] = dt.dt.month
    out["day"] = dt.dt.day
    out["is_holiday"] = out["is_holiday"].astype(int)
    out["is_event"] = out["is_event"].astype(int)
    out["lag_1"] = out["quantity_sold"].shift(1)
    out["lag_7"] = out["quantity_sold"].shift(7)
    out["lag_14"] = out["quantity_sold"].shift(14)
    out["rolling_7"] = out["quantity_sold"].shift(1).rolling(7, min_periods=1).mean()
    out["rolling_14"] = out["quantity_sold"].shift(1).rolling(14, min_periods=1).mean()
    return out


FEATURE_COLS = [
    "dow",
    "is_weekend",
    "month",
    "day",
    "is_holiday",
    "is_event",
    "lag_1",
    "lag_7",
    "lag_14",
    "rolling_7",
    "rolling_14",
]


def _make_regressor():
    if XGBRegressor is not None:
        return XGBRegressor(
            n_estimators=120,
            max_depth=4,
            learning_rate=0.08,
            subsample=0.85,
            colsample_bytree=0.85,
            random_state=42,
            verbosity=0,
        )
    if GradientBoostingRegressor is not None:
        return GradientBoostingRegressor(
            n_estimators=100,
            max_depth=3,
            learning_rate=0.08,
            random_state=42,
        )
    return _NumpyRidgeRegressor(alpha=2.0)


def _xgb_forecast(train_df: pd.DataFrame, future_dates: list[date]) -> np.ndarray:
    if len(train_df) < 21:
        return _seasonal_naive_forecast(
            train_df["quantity_sold"].to_numpy(dtype=float), len(future_dates)
        )

    feat_df = _build_features(train_df).dropna(subset=["lag_1", "lag_7"])
    feat_df = feat_df.fillna(feat_df["quantity_sold"].mean())
    if len(feat_df) < 10:
        return _seasonal_naive_forecast(
            train_df["quantity_sold"].to_numpy(dtype=float), len(future_dates)
        )

    X_train = feat_df[FEATURE_COLS]
    y_train = feat_df["quantity_sold"].to_numpy(dtype=float)

    model = _make_regressor()
    model.fit(X_train, y_train)

    history = list(train_df["quantity_sold"].to_numpy(dtype=float))
    preds: list[float] = []
    for fdate in future_dates:
        row = pd.DataFrame(
            [
                {
                    "dow": fdate.weekday(),
                    "is_weekend": int(fdate.weekday() >= 5),
                    "month": fdate.month,
                    "day": fdate.day,
                    "is_holiday": 0,
                    "is_event": 0,
                    "lag_1": history[-1],
                    "lag_7": history[-7] if len(history) >= 7 else float(np.mean(history)),
                    "lag_14": history[-14] if len(history) >= 14 else float(np.mean(history)),
                    "rolling_7": float(np.mean(history[-7:])),
                    "rolling_14": float(np.mean(history[-14:])),
                }
            ]
        )
        p = max(0.0, float(model.predict(row[FEATURE_COLS])[0]))
        preds.append(p)
        history.append(p)
    return np.array(preds)


def _run_model(
    model_name: str, train_df: pd.DataFrame, future_dates: list[date]
) -> np.ndarray:
    y_train = train_df["quantity_sold"].to_numpy(dtype=float)
    horizon = len(future_dates)
    if model_name == "seasonal_naive":
        return _seasonal_naive_forecast(y_train, horizon)
    if model_name == "moving_average":
        return _moving_average_forecast(y_train, horizon)
    if model_name == "exponential_smoothing":
        return _exp_smoothing_forecast(y_train, horizon)
    if model_name == "xgboost":
        return _xgb_forecast(train_df, future_dates)
    raise ValueError(f"Unsupported model: {model_name}")


def run_demand_forecast(
    records_df: pd.DataFrame,
    horizon_days: int = 7,
    requested_model: str = "auto",
    planned_quantity: float | None = None,
) -> dict[str, Any]:
    """Evaluate baselines + ML model chronologically and forecast ahead."""
    if records_df.empty:
        raise ValueError("No historical demand records found for this donor/category.")

    df = records_df.copy()
    df["record_date"] = pd.to_datetime(df["record_date"]).dt.date
    df = (
        df.groupby("record_date", as_index=False)
        .agg(
            quantity_sold=("quantity_sold", "sum"),
            quantity_prepared=("quantity_prepared", "sum"),
            quantity_leftover=("quantity_leftover", "sum"),
            is_holiday=("is_holiday", "max"),
            is_event=("is_event", "max"),
        )
        .sort_values("record_date")
        .reset_index(drop=True)
    )

    n = len(df)
    test_size = max(7, min(14, n // 5)) if n >= 21 else max(1, n // 4)
    if n <= 3:
        test_size = 0

    candidates = [
        "seasonal_naive",
        "moving_average",
        "exponential_smoothing",
        "xgboost",
    ]
    metrics_list: list[dict[str, Any]] = []
    rmse_by_model: dict[str, float] = {}

    if test_size > 0:
        train_df = df.iloc[:-test_size].reset_index(drop=True)
        test_df = df.iloc[-test_size:].reset_index(drop=True)
        test_dates = list(test_df["record_date"])
        y_true = test_df["quantity_sold"].to_numpy(dtype=float)

        for m in candidates:
            preds = _run_model(m, train_df, test_dates)
            met = compute_metrics(y_true, preds)
            metrics_list.append({"model_name": m, **met})
            rmse_by_model[m] = met["rmse"]
    else:
        for m in candidates:
            metrics_list.append({"model_name": m, "mae": 0.0, "rmse": 0.0, "wape": 0.0})
            rmse_by_model[m] = 0.0

    metrics_list.sort(key=lambda x: x["rmse"])
    selected_model = (
        metrics_list[0]["model_name"] if requested_model == "auto" else requested_model
    )

    last_date: date = df["record_date"].iloc[-1]
    future_dates = [last_date + timedelta(days=i + 1) for i in range(horizon_days)]
    future_preds = _run_model(selected_model, df, future_dates)

    # Estimate simple prediction band using held-out RMSE (or 15% fallback)
    selected_rmse = rmse_by_model.get(selected_model, 0.0)
    forecasts = []
    for fdate, pred in zip(future_dates, future_preds):
        p = round(float(pred), 2)
        band = selected_rmse * 1.28 if selected_rmse > 0 else max(1.0, p * 0.15)
        est_surplus = (
            round(max(0.0, float(planned_quantity) - p), 2)
            if planned_quantity is not None
            else None
        )
        forecasts.append(
            {
                "forecast_date": fdate,
                "predicted_demand": p,
                "estimated_surplus": est_surplus,
                "lower_bound": round(max(0.0, p - band), 2),
                "upper_bound": round(p + band, 2),
            }
        )

    history_tail = [
        {
            "date": row["record_date"].isoformat(),
            "quantity_sold": round(float(row["quantity_sold"]), 2),
            "quantity_prepared": round(float(row["quantity_prepared"]), 2),
            "quantity_leftover": round(float(row["quantity_leftover"]), 2),
        }
        for _, row in df.tail(28).iterrows()
    ]

    if selected_model == "xgboost":
        if XGBRegressor is not None:
            model_version = "xgboost-v1.0"
        elif GradientBoostingRegressor is not None:
            model_version = "sklearn-gbr-fallback-v1.0"
        else:
            model_version = "numpy-ridge-fallback-v1.0"
    else:
        model_version = f"{selected_model}-v1.0"

    return {
        "selected_model": selected_model,
        "model_version": model_version,
        "train_rows": max(0, n - test_size),
        "test_rows": test_size,
        "metrics": metrics_list,
        "forecasts": forecasts,
        "history_tail": history_tail,
    }
