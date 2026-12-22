import logging
logging.disable(logging.CRITICAL)

import time
import numpy as np
import pandas as pd
from prophet import Prophet
from prophet.diagnostics import cross_validation, performance_metrics
from db import get_active_pollutants, get_cities, get_engine


def evaluate_prophet_model(
    df: pd.DataFrame,
    date_col: str = "date",
    value_col: str = "value",
    initial: str = "180 days",
    period: str = "14 days",
    horizon: str = "14 days",
) -> dict:
    prophet_df = (
        df[[date_col, value_col]]
        .rename(columns={date_col: "ds", value_col: "y"})
        .copy()
    )
    prophet_df["ds"] = pd.to_datetime(prophet_df["ds"])
    prophet_df = prophet_df.sort_values("ds").dropna()

    model = Prophet()
    model.fit(prophet_df)

    df_cv = cross_validation(
        model,
        initial=initial,
        period=period,
        horizon=horizon,
        disable_tqdm=True,
    )

    # Prophet metrics
    df_p = performance_metrics(df_cv)
    mae = df_p["mae"].mean()
    rmse = df_p["rmse"].mean()
    mape = df_p["mape"].mean()
    coverage = df_p["coverage"].mean()

    # Naive baseline: predict the last known value at each cutoff
    last_known = prophet_df.set_index("ds")["y"]
    df_cv = df_cv.copy()
    df_cv["naive_yhat"] = df_cv["cutoff"].map(last_known)
    naive_errors = df_cv["y"] - df_cv["naive_yhat"]
    naive_mae = naive_errors.abs().mean()
    naive_rmse = np.sqrt((naive_errors ** 2).mean())

    return {
        "mae": mae,
        "rmse": rmse,
        "mape": mape,
        "coverage": coverage,
        "naive_mae": naive_mae,
        "naive_rmse": naive_rmse,
        "folds": df_cv["cutoff"].nunique(),
    }


def main():
    start_time = time.time()
    print("[START] Loading data from database...")

    engine = get_engine()
    cities_df = get_cities(engine)
    active_pollutants = get_active_pollutants(engine)

    city = cities_df["city"].iloc[0]
    pollutant = active_pollutants[0]

    query = f"""
        SELECT date, {pollutant} AS value
        FROM processed_air_quality
        WHERE city = %(city)s
        ORDER BY date
    """
    df = pd.read_sql(query, engine, params={"city": city})

    if df.empty:
        print(f"[END] No data found for {city} ({pollutant}).")
        return

    print(f"[RUNNING] Evaluating Prophet for {city} ({pollutant}) on {len(df)} rows...")
    results = evaluate_prophet_model(df)
    elapsed = time.time() - start_time

    print(f"\n--- Evaluation Results: {city} ({pollutant}) | {results['folds']} cross-validation folds ---")
    print(f"Mean Absolute Error (MAE):          {results['mae']:.2f} µg/m³  (average miss per day)")
    print(f"Root Mean Square Error (RMSE):      {results['rmse']:.2f} µg/m³  (penalizes large spikes/misses)")
    print(f"Mean Absolute Percentage Error:     {results['mape'] * 100:.1f}%  (less reliable when values are near 0)")
    print(f"Interval Coverage (80% band):       {results['coverage'] * 100:.1f}%  (% of actuals inside Prophet's forecast band)")

    print("\n--- Naive Baseline Comparison (predicting last known value) ---")
    print(f"Baseline MAE:                       {results['naive_mae']:.2f} µg/m³")
    print(f"Baseline RMSE:                      {results['naive_rmse']:.2f} µg/m³")
    beats_baseline = results["mae"] < results["naive_mae"]
    verdict = "YES (Prophet beats naive baseline)" if beats_baseline else "NO (naive baseline is closer)"
    print(f"Prophet beats baseline on MAE?      {verdict}")

    print(f"\n[END] Finished in {elapsed:.1f}s.")


if __name__ == "__main__":
    main()
