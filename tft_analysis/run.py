"""Train, backtest, and reuse a daily TFT for the station network."""
import argparse
import json
from functools import partial
from pathlib import Path

import numpy as np
import pandas as pd
import torch
from lightning.pytorch import Trainer, seed_everything
from lightning.pytorch.callbacks import EarlyStopping, ModelCheckpoint
from pytorch_forecasting import TemporalFusionTransformer, TimeSeriesDataSet
from pytorch_forecasting.data import GroupNormalizer, MultiNormalizer
from pytorch_forecasting.metrics import MultiLoss, QuantileLoss

from data import (
    ROOT, CALENDAR, CAMPAIGNS, FUEL, HORIZON, OBSERVED, PRICE, SHOP,
    STATIC_CATS, STATIC_REALS, TARGETS, VOLUME, future_frame, load_daily,
)


OUTPUT = ROOT / "tft_analysis" / "results"
QUANTILES = [0.1, 0.5, 0.9]
CONFIGS = [
    {"encoder": length, "hidden": 8, "residual": residual}
    for residual in (True, False) for length in (28, 56)
]
SEED = 42
VALIDATION_STARTS = pd.date_range("2023-11-01", periods=4, freq="7D")
TEST_STARTS = pd.date_range("2023-12-04", periods=4, freq="7D")
METRICS = ["total_fuel_sales", "total_fuel_revenue", "shop_total_revenue", "total_revenue"]
REVENUE = [f"revenue_{fuel}" for fuel in FUEL]
KEY = ["station_id", "date"]
DELTAS = [f"delta_{target}" for target in TARGETS]
LAST_WEEK = [f"lag7_{target}" for target in TARGETS]
LAG_TOTALS = ["lag7_fuel", "lag7_shop"]
DIRECT_TFT = "TFT прямой"
RESIDUAL_TFT = "TFT с поправкой"


def with_weekly_features(frame, history=None):
    frame = frame.copy()
    if history is None:
        lag = frame.groupby("station_id", sort=False)[TARGETS].shift(HORIZON).fillna(0)
    else:
        lookup = frame[KEY].assign(date=lambda rows: rows.date - pd.Timedelta(days=HORIZON))
        lag = lookup.merge(history[KEY + TARGETS], on=KEY, how="left", validate="one_to_one")[TARGETS]
        if lag.isna().any().any():
            raise ValueError("Every forecast date must have a same-weekday observation one week earlier")
    frame[LAST_WEEK] = lag.to_numpy()
    frame[DELTAS] = frame[TARGETS].to_numpy() - lag.to_numpy()
    frame[LAG_TOTALS] = np.column_stack((lag[VOLUME].sum(axis=1), lag[SHOP].sum(axis=1)))
    return frame


def dataset(frame, encoder, residual, *, targets=TARGETS, known=None, observed=OBSERVED):
    targets = [f"delta_{name}" for name in targets] if residual else targets
    known = (CALENDAR + CAMPAIGNS if known is None else known) + (LAG_TOTALS if residual else [])
    if residual:
        frame = with_weekly_features(frame)
        frame = frame[frame.time_idx >= HORIZON]
    ds = TimeSeriesDataSet(
        frame, time_idx="time_idx", target=targets, group_ids=["station"],
        min_encoder_length=encoder, max_encoder_length=encoder,
        min_prediction_length=HORIZON, max_prediction_length=HORIZON,
        static_categoricals=STATIC_CATS, static_reals=STATIC_REALS,
        time_varying_known_reals=known,
        time_varying_unknown_reals=targets + observed,
        target_normalizer=MultiNormalizer([GroupNormalizer(groups=["station"]) for _ in targets]),
    )
    return ds.filter(lambda index: index.time_idx_first_prediction.mod(2).eq(0))


def forecast_dataset(parameters, frame, start, holidays, encoder, scenario="base", plan=None, actual=None):
    future = future_frame(frame, start, holidays, scenario, plan)
    if actual is not None:
        future[TARGETS] = future[KEY].merge(actual[KEY + TARGETS], on=KEY, how="left", validate="one_to_one")[TARGETS]
    if parameters["target"][0].startswith("delta_"):
        future = with_weekly_features(future, frame)
        frame = with_weekly_features(frame)
    past = frame[frame.date > frame.date.max() - pd.Timedelta(days=encoder)]
    series = pd.concat([past, future], ignore_index=True, sort=False)
    ds = TimeSeriesDataSet.from_parameters(parameters, series, predict=True, stop_randomization=True)
    return ds, future


def validation_dataset(parameters, frame, origins, holidays, encoder):
    # A different forecast issue date needs its own decoder inputs.
    from torch.utils.data import ConcatDataset, DataLoader

    windows = []
    for origin in origins:
        history = frame[frame.date < origin]
        window, _ = forecast_dataset(parameters, history, frame.date.min(), holidays, encoder, actual=frame)
        windows.append(window)
    return DataLoader(ConcatDataset(windows), batch_size=64, collate_fn=windows[0].to_dataloader(train=False).collate_fn)


def add_totals(frame):
    frame["total_fuel_sales"] = frame[VOLUME].sum(axis=1)
    frame["total_fuel_revenue"] = frame[REVENUE].sum(axis=1)
    frame["shop_total_revenue"] = frame[SHOP].sum(axis=1)
    frame["total_revenue"] = frame.total_fuel_revenue + frame.shop_total_revenue
    return frame


@torch.inference_mode()
def predict(model, frame, holidays, scenario="base", plan=None, explain=False):
    model.eval()
    encoder = model.dataset_parameters["max_encoder_length"]
    model_targets = model.dataset_parameters["target"]
    residual = model_targets[0].startswith("delta_")
    targets = [name.removeprefix("delta_") for name in model_targets] if residual else model_targets
    ds, future = forecast_dataset(model.dataset_parameters, frame, frame.date.min(), holidays, encoder, scenario, plan)
    prediction, details = [], []
    for x, _ in ds.to_dataloader(train=False, batch_size=64, num_workers=0):
        out = model(x)
        index = ds.x_to_index(x)
        stations = np.repeat(index.station.astype(int).to_numpy(), HORIZON)
        dates = frame.date.min() + pd.to_timedelta(x["decoder_time_idx"].numpy().ravel(), unit="D")
        part = pd.DataFrame({"station_id": stations, "date": dates})
        lag = part.merge(future[KEY + LAST_WEEK], on=KEY, validate="one_to_one") if residual else None
        for name, values in zip(targets, out.prediction):
            quantiles = values.numpy().reshape(-1, 3)
            if residual:
                quantiles = quantiles + lag[f"lag7_{name}"].to_numpy()[:, None]
            low, middle, high = quantiles.clip(min=0).T
            part[name] = middle
            part[f"{name}_p10"] = np.minimum(low, middle)
            part[f"{name}_p90"] = np.maximum(high, middle)
        prediction.append(part)
        if explain:
            for i, station in enumerate(index.station.astype(int)):
                details.append({
                    "station": int(station),
                    "encoder": dict(zip(model.encoder_variables, out.encoder_variables[i, :, 0].mean(dim=0).tolist())),
                    "decoder": dict(zip(model.decoder_variables, out.decoder_variables[i, :, 0].mean(dim=0).tolist())),
                    "static": dict(zip(model.static_variables, out.static_variables[i, 0].tolist())),
                    "attention": out.encoder_attention[i, 0].mean(dim=0).tolist(),
                })
    result = pd.concat(prediction, ignore_index=True).merge(future[KEY + PRICE + CAMPAIGNS], on=KEY, validate="one_to_one")
    if len(result) != len(future) or not np.isfinite(result.select_dtypes("number")).all().all():
        raise ValueError("Forecast is incomplete or nonfinite")
    for target, price, revenue in zip(VOLUME, PRICE, REVENUE):
        if target in targets:
            result[revenue] = result[target] * result[price]
    if targets == TARGETS:
        add_totals(result)
    return result.sort_values(KEY).reset_index(drop=True), details


def baselines(history, dates, weighted):
    weeks = 4 if weighted else 1
    recent = history[history.date >= dates.min() - pd.Timedelta(days=7 * weeks)].copy()
    recent["weekday"] = recent.date.dt.dayofweek
    index = pd.MultiIndex.from_product([history.station_id.unique(), dates], names=KEY).to_frame(index=False)
    index["weekday"] = index.date.dt.dayofweek
    stats = recent.groupby(["station_id", "weekday"])[TARGETS].mean()
    result = index.join(stats, on=["station_id", "weekday"]).drop(columns="weekday")
    prices = history.sort_values("date").groupby("station_id").tail(1).set_index("station_id")[PRICE]
    for target, price, revenue in zip(VOLUME, PRICE, REVENUE):
        result[revenue] = result[target] * result.station_id.map(prices[price])
    return add_totals(result)


def backtest(model, frame, origins, holidays, include_baseline=False):
    name = RESIDUAL_TFT if model.dataset_parameters["target"] == DELTAS else DIRECT_TFT
    methods = {name: []}
    if include_baseline:
        methods.update({"Неделя −1": [], "Среднее 4 недель": []})
    for origin in origins:
        history = frame[frame.date < origin]
        result, _ = predict(model, history, holidays)
        methods[name].append(result)
        if include_baseline:
            dates = pd.date_range(origin, periods=HORIZON)
            methods["Неделя −1"].append(baselines(history, dates, False))
            methods["Среднее 4 недель"].append(baselines(history, dates, True))
    forecasts = {method: pd.concat(parts, ignore_index=True) for method, parts in methods.items()}
    actual = add_totals(frame.merge(forecasts[name][KEY], on=KEY, validate="one_to_one"))
    return actual, forecasts


def error_scores(actual, prediction):
    if isinstance(actual, pd.Series):
        actual, prediction = actual.to_numpy(), prediction.to_numpy()
    total = np.abs(actual).sum()
    errors = prediction - actual
    return {
        "wape": float(np.abs(errors).sum() / total) if total > 0 else None,
        "bias": float(errors.sum() / total) if total > 0 else None,
        "mae": float(np.abs(errors).mean()),
    }


def score_backtest(actual, forecasts):
    columns = TARGETS + REVENUE + METRICS
    actual = actual.set_index(KEY).sort_index()[columns]
    scores = {}
    for name, frame in forecasts.items():
        pred = frame.set_index(KEY).reindex(actual.index)
        network_actual = actual.groupby("date")[columns].sum()
        network_pred = pred.groupby("date")[columns].sum()
        scores[name] = {
            "station_day": {c: error_scores(actual[c], pred[c]) for c in columns},
            "network_day": {c: error_scores(network_actual[c], network_pred[c]) for c in columns},
        }
        if name in (DIRECT_TFT, RESIDUAL_TFT):
            scores[name]["coverage"] = {
                c: float(((actual[c] >= pred[f"{c}_p10"]) & (actual[c] <= pred[f"{c}_p90"])).mean())
                for c in TARGETS
            }
    return scores


def fit(frame, config, output, epochs, val_frame=None, holidays=None, *, targets=TARGETS, known=None, observed=OBSERVED):
    seed_everything(SEED, workers=True, verbose=False)
    train = dataset(frame, config["encoder"], config["residual"], targets=targets, known=known, observed=observed)
    target_weights = (1 / frame[targets].mean().clip(lower=1)).tolist()
    model = TemporalFusionTransformer.from_dataset(
        train, hidden_size=config["hidden"], attention_head_size=2, lstm_layers=1,
        hidden_continuous_size=4, dropout=0.1, learning_rate=0.003,
        output_size=[len(QUANTILES)] * len(targets),
        loss=MultiLoss([QuantileLoss(quantiles=QUANTILES) for _ in targets], weights=target_weights),
        log_interval=-1,
    )
    validation = val_frame is not None
    callbacks = []
    if validation:
        checkpoint = ModelCheckpoint(dirpath=output, filename="best", monitor="val_loss",
                                     mode="min", save_weights_only=True)
        callbacks = [checkpoint, EarlyStopping(monitor="val_loss", patience=3, min_delta=0.002)]
    trainer = Trainer(
        accelerator="cpu", devices=1, max_epochs=epochs, gradient_clip_val=1.0,
        logger=False, enable_model_summary=False, enable_progress_bar=False,
        callbacks=callbacks, enable_checkpointing=validation, num_sanity_val_steps=0,
    )
    loader = train.to_dataloader(train=True, batch_size=128, num_workers=0)
    val_loader = validation_dataset(model.dataset_parameters, val_frame, VALIDATION_STARTS,
                                    holidays, config["encoder"]) if validation else None
    print(f"Fit {config}, {epochs} epochs max, {len(train)} train windows, through {frame.date.max().date()}", flush=True)
    trainer.fit(model, loader, val_loader)
    if validation:
        # Checkpoints are written by this training run and contain library preprocessing objects.
        model = load_checkpoint(Path(checkpoint.best_model_path))
        epoch = torch.load(checkpoint.best_model_path, weights_only=False, map_location="cpu")["epoch"] + 1
        return model, epoch
    if output:
        trainer.save_checkpoint(output, weights_only=True)
    return model, epochs


def load_checkpoint(path):
    return TemporalFusionTransformer.load_from_checkpoint(path, map_location="cpu", weights_only=False)


def tuning_score(errors):
    return float(np.mean([errors[key]["wape"] for key in ("total_fuel_sales", "shop_total_revenue")]))


def fit_final(frame, output, metadata):
    candidates = metadata["validation_candidates"]
    variants = [
        min((candidate for candidate in candidates if candidate["name"] == name), key=lambda item: item["score"])
        for name in (DIRECT_TFT, RESIDUAL_TFT)
    ]
    for variant in variants:
        variant["december_score"] = tuning_score(metadata["scores"][variant["name"]]["station_day"])
    best = min(variants, key=lambda item: item["december_score"])
    metadata["selected"] = best
    metadata["selection_basis"] = "December station-day WAPE for fuel volume and shop revenue"
    print(f"Final {best['name']}: {best['config']}, December score {best['december_score']:.4%}", flush=True)
    (output / "evaluation.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
    fit(frame, best["config"], output / "tft.ckpt", best["epochs"])
    return load_checkpoint(output / "tft.ckpt")


def train_all(frame, audit, output, epochs):
    holidays = audit["holiday_month_days"]
    validation_train = frame[frame.date < VALIDATION_STARTS.min()]
    candidates = []
    for config in CONFIGS:
        name = RESIDUAL_TFT if config["residual"] else DIRECT_TFT
        tuning_path = output / ".tuning" / f"{'residual' if config['residual'] else 'direct'}_{config['encoder']}"
        model, epoch = fit(validation_train, config, tuning_path, epochs, frame, holidays)
        actual, pred = backtest(model, frame, VALIDATION_STARTS, holidays)
        errors = score_backtest(actual, pred)[name]["station_day"]
        score = tuning_score(errors)
        candidates.append({"config": config, "name": name, "epochs": epoch, "score": score, "errors": errors})
        print(f"Validation {config}, epoch {epoch}: {score:.4%}", flush=True)
    best = min(candidates, key=lambda candidate: candidate["score"])
    test_train = frame[frame.date < TEST_STARTS.min()]
    model, _ = fit(test_train, best["config"], None, best["epochs"])
    actual, forecasts = backtest(model, frame, TEST_STARTS, holidays, include_baseline=True)
    alternative = min((candidate for candidate in candidates if candidate["name"] != best["name"]),
                      key=lambda candidate: candidate["score"])
    alternative_model, _ = fit(test_train, alternative["config"], None, alternative["epochs"])
    _, alternative_forecast = backtest(alternative_model, frame, TEST_STARTS, holidays)
    forecasts = {best["name"]: forecasts.pop(best["name"]), **alternative_forecast, **forecasts}
    scores = score_backtest(actual, forecasts)
    print("Test station-day WAPE:", {
        method: {metric: round(values["station_day"][metric]["wape"], 5) for metric in METRICS}
        for method, values in scores.items()
    }, flush=True)
    actual.to_csv(output / "backtest_actual.csv", index=False, encoding="utf-8-sig")
    pd.concat([pred.assign(model=method) for method, pred in forecasts.items()], ignore_index=True).to_csv(
        output / "backtest_predictions.csv", index=False, encoding="utf-8-sig")
    metadata = {
        "audit": audit, "validation_candidates": candidates, "november_selected": best["name"],
        "validation_origins": [str(d.date()) for d in VALIDATION_STARTS],
        "test_origins": [str(d.date()) for d in TEST_STARTS],
        "scores": scores, "seed": SEED, "horizon": HORIZON, "quantiles": QUANTILES,
        "versions": {"torch": str(torch.__version__), "pandas": pd.__version__},
    }
    return fit_final(frame, output, metadata)


def save_forecast(model, frame, audit, output, plan_path):
    plan = pd.read_csv(plan_path, parse_dates=["date"]) if plan_path else None
    forecast = partial(predict, model, frame, audit["holiday_month_days"])
    base, explanation = forecast(plan=plan, explain=True)
    if plan is not None:
        base.to_csv(output / "forecast_custom.csv", index=False, encoding="utf-8-sig")
        return
    base.to_csv(output / "forecast.csv", index=False, encoding="utf-8-sig")
    base[KEY + CAMPAIGNS + PRICE].to_csv(output / "plan_template.csv", index=False, encoding="utf-8-sig")
    for scenario in ("low", "high"):
        alternative, _ = forecast(scenario=scenario)
        alternative.to_csv(output / f"forecast_{scenario}.csv", index=False, encoding="utf-8-sig")
    (output / "interpretation.json").write_text(json.dumps(explanation, ensure_ascii=False), encoding="utf-8")
    from dashboard import build
    build(frame, output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["train", "forecast"])
    parser.add_argument("--data", type=Path, default=ROOT)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--checkpoint", type=Path)
    parser.add_argument("--plan", type=Path, help="Complete seven-day CSV with campaign rates and fuel prices")
    parser.add_argument("--epochs", default=8, type=int)
    parser.add_argument("--threads", default=4, type=int)
    options = parser.parse_args()
    torch.set_num_threads(options.threads)
    output = options.output
    output.mkdir(parents=True, exist_ok=True)
    frame, audit = load_daily(options.data)
    if options.command == "train":
        model = train_all(frame, audit, output, options.epochs)
    else:
        model = load_checkpoint(options.checkpoint or output / "tft.ckpt")
    save_forecast(model, frame, audit, output, options.plan)


if __name__ == "__main__":
    main()
