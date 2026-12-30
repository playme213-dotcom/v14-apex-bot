use numpy::{IntoPyArray, PyArray1, PyReadonlyArray1};
use pyo3::prelude::*;

fn ema_values(values: &[f64], span: usize) -> Vec<f64> {
    let mut output = Vec::with_capacity(values.len());
    if values.is_empty() || span == 0 {
        output.resize(values.len(), f64::NAN);
        return output;
    }
    let alpha = 2.0 / (span as f64 + 1.0);
    let mut previous = values[0];
    output.push(previous);
    for &value in &values[1..] {
        if value.is_finite() && previous.is_finite() {
            previous = previous + alpha * (value - previous);
        } else {
            previous = f64::NAN;
        }
        output.push(previous);
    }
    output
}

fn rolling_values<F: Fn(&[f64]) -> f64>(values: &[f64], period: usize, reducer: F) -> Vec<f64> {
    let mut output = vec![f64::NAN; values.len()];
    if period == 0 || values.len() < period {
        return output;
    }
    for index in (period - 1)..values.len() {
        let window = &values[(index + 1 - period)..=index];
        if window.iter().all(|value| value.is_finite()) {
            output[index] = reducer(window);
        }
    }
    output
}

fn rolling_sum(values: &[f64], period: usize) -> Vec<f64> {
    rolling_values(values, period, |window| window.iter().sum())
}

fn rolling_mean(values: &[f64], period: usize) -> Vec<f64> {
    rolling_values(values, period, |window| {
        window.iter().sum::<f64>() / period as f64
    })
}

fn kdj_peak_exhaustion_series(
    high: &[f64],
    low: &[f64],
    close: &[f64],
    lookback: usize,
    smooth: usize,
    overbought: f64,
    reset_level: f64,
    peak_band: f64,
) -> (Vec<f64>, Vec<f64>, Vec<f64>) {
    let length = close.len();
    let mut k_values = vec![f64::NAN; length];
    let mut d_values = vec![f64::NAN; length];
    let mut j_values = vec![f64::NAN; length];
    if length == 0 || lookback == 0 || smooth == 0 {
        return (j_values, vec![0.0; length], vec![-100.0; length]);
    }

    let alpha = 1.0 / smooth as f64;
    let mut previous_k = f64::NAN;
    let mut previous_d = f64::NAN;
    for index in 0..length {
        if index + 1 < lookback {
            continue;
        }
        let start = index + 1 - lookback;
        let mut low_min = f64::INFINITY;
        let mut high_max = f64::NEG_INFINITY;
        for window_index in start..=index {
            let high_value = high[window_index];
            let low_value = low[window_index];
            if !high_value.is_finite() || !low_value.is_finite() {
                low_min = f64::NAN;
                high_max = f64::NAN;
                break;
            }
            high_max = high_max.max(high_value);
            low_min = low_min.min(low_value);
        }
        let close_value = close[index];
        if !close_value.is_finite() || !low_min.is_finite() || !high_max.is_finite() {
            previous_k = f64::NAN;
            previous_d = f64::NAN;
            continue;
        }
        let rsv = (close_value - low_min) / (high_max - low_min + 1.0e-9) * 100.0;
        let k_value = if previous_k.is_finite() {
            previous_k + alpha * (rsv - previous_k)
        } else {
            rsv
        };
        let d_value = if previous_d.is_finite() {
            previous_d + alpha * (k_value - previous_d)
        } else {
            k_value
        };
        k_values[index] = k_value;
        d_values[index] = d_value;
        j_values[index] = 3.0 * k_value - 2.0 * d_value;
        previous_k = k_value;
        previous_d = d_value;
    }

    let tolerance = peak_band.max(0.0);
    let mut triggers = vec![0.0; length];
    let mut proximity = vec![-100.0; length];
    let mut armed = true;
    let mut episode = false;
    let mut peak = f64::NAN;
    for index in 0..length {
        let j_value = j_values[index];
        if !j_value.is_finite() {
            proximity[index] = -100.0;
            continue;
        }
        if j_value < reset_level {
            episode = false;
            peak = f64::NAN;
            armed = true;
        } else {
            if j_value >= overbought {
                if episode {
                    peak = peak.max(j_value);
                } else {
                    episode = true;
                    peak = j_value;
                }
            } else if episode {
                peak = peak.max(j_value);
            }
            let previous_j = if index > 0 {
                j_values[index - 1]
            } else {
                f64::NAN
            };
            let within_peak = episode && j_value >= peak * (1.0 - tolerance);
            let below_peak = episode && j_value < peak;
            if armed && previous_j.is_finite() && j_value < previous_j && within_peak && below_peak
            {
                triggers[index] = 1.0;
                armed = false;
            }
        }
        if episode && peak.is_finite() && peak > 0.0 {
            let peak_ratio = (j_value / peak).clamp(0.0, 1.0);
            let score = if triggers[index] > 0.5 {
                (100.0 * peak_ratio).clamp(95.0, 100.0)
            } else {
                60.0 + 34.0 * peak_ratio
            };
            proximity[index] = score.clamp(-100.0, 120.0);
        } else {
            let score = 60.0 - (overbought - j_value) * 1.25;
            proximity[index] = score.clamp(-100.0, 120.0);
        }
    }
    (j_values, triggers, proximity)
}

fn true_range(high: &[f64], low: &[f64], close: &[f64]) -> Vec<f64> {
    let mut output = vec![f64::NAN; high.len()];
    if high.len() < 2 || low.len() != high.len() || close.len() != high.len() {
        return output;
    }
    for index in 1..high.len() {
        let previous_close = close[index - 1];
        output[index] = (high[index] - low[index])
            .max((high[index] - previous_close).abs())
            .max((low[index] - previous_close).abs());
    }
    output
}

fn rsi_series(close: &[f64], period: usize) -> Vec<f64> {
    let mut gains = vec![f64::NAN; close.len()];
    let mut losses = vec![f64::NAN; close.len()];
    for index in 1..close.len() {
        let delta = close[index] - close[index - 1];
        gains[index] = delta.max(0.0);
        losses[index] = (-delta).max(0.0);
    }
    let average_gain = rolling_mean(&gains, period);
    let average_loss = rolling_mean(&losses, period);
    let mut output = vec![f64::NAN; close.len()];
    for index in 0..close.len() {
        if average_gain[index].is_finite()
            && average_loss[index].is_finite()
            && average_loss[index] != 0.0
        {
            let relative_strength = average_gain[index] / average_loss[index];
            output[index] = 100.0 - 100.0 / (1.0 + relative_strength);
        }
    }
    output
}

fn supertrend_direction(
    high: &[f64],
    low: &[f64],
    close: &[f64],
    atr: &[f64],
    period: usize,
    multiplier: f64,
) -> f64 {
    if close.len() <= period {
        return 1.0;
    }
    let mut final_upper = vec![f64::NAN; close.len()];
    let mut final_lower = vec![f64::NAN; close.len()];
    let mut direction = vec![1.0; close.len()];
    let mut basic_upper = vec![f64::NAN; close.len()];
    let mut basic_lower = vec![f64::NAN; close.len()];
    for index in 0..close.len() {
        let midpoint = (high[index] + low[index]) / 2.0;
        basic_upper[index] = midpoint + multiplier * atr[index];
        basic_lower[index] = midpoint - multiplier * atr[index];
    }
    for index in period..close.len() {
        let previous_upper = if final_upper[index - 1].is_finite() {
            final_upper[index - 1]
        } else {
            basic_upper[index - 1]
        };
        let previous_lower = if final_lower[index - 1].is_finite() {
            final_lower[index - 1]
        } else {
            basic_lower[index - 1]
        };
        let previous_close = close[index - 1];
        final_upper[index] =
            if basic_upper[index] < previous_upper || previous_close > previous_upper {
                basic_upper[index]
            } else {
                previous_upper
            };
        final_lower[index] =
            if basic_lower[index] > previous_lower || previous_close < previous_lower {
                basic_lower[index]
            } else {
                previous_lower
            };
        direction[index] = if direction[index - 1] == 1.0 {
            if close[index] < final_lower[index] {
                -1.0
            } else {
                1.0
            }
        } else if close[index] > final_upper[index] {
            1.0
        } else {
            -1.0
        };
    }
    direction[close.len() - 1]
}

fn adx_last(high: &[f64], low: &[f64], tr: &[f64], period: usize) -> f64 {
    let length = high.len();
    let mut plus_dm = vec![0.0; length];
    let mut minus_dm = vec![0.0; length];
    for index in 1..length {
        let up = high[index] - high[index - 1];
        let down = (low[index] - low[index - 1]).abs();
        if up > down && up > 0.0 {
            plus_dm[index] = up;
        }
        if down > up && down > 0.0 {
            minus_dm[index] = down;
        }
    }
    let tr_sum = rolling_sum(tr, period);
    let plus_sum = rolling_sum(&plus_dm, period);
    let minus_sum = rolling_sum(&minus_dm, period);
    let mut dx = vec![f64::NAN; length];
    for index in 0..length {
        if tr_sum[index].is_finite()
            && plus_sum[index].is_finite()
            && minus_sum[index].is_finite()
            && tr_sum[index] != 0.0
        {
            let plus_di = 100.0 * plus_sum[index] / tr_sum[index];
            let minus_di = 100.0 * minus_sum[index] / tr_sum[index];
            let denominator = plus_di + minus_di;
            if denominator != 0.0 {
                dx[index] = 100.0 * (plus_di - minus_di).abs() / denominator;
            }
        }
    }
    let adx = rolling_mean(&dx, period);
    adx.last()
        .copied()
        .filter(|value| value.is_finite())
        .unwrap_or(0.0)
}

#[pyfunction]
fn ema<'py>(
    py: Python<'py>,
    values: PyReadonlyArray1<'py, f64>,
    span: usize,
) -> Bound<'py, PyArray1<f64>> {
    let values = values.as_slice().expect("contiguous array required");
    ema_values(values, span).into_pyarray(py)
}

#[pyfunction]
fn rolling_mean_py<'py>(
    py: Python<'py>,
    values: PyReadonlyArray1<'py, f64>,
    period: usize,
) -> Bound<'py, PyArray1<f64>> {
    let values = values.as_slice().expect("contiguous array required");
    rolling_mean(values, period).into_pyarray(py)
}

#[pyfunction]
#[pyo3(signature = (high, low, close, lookback=9, smooth=3, overbought=80.0, reset_level=70.0, peak_band=0.05))]
fn kdj_peak_exhaustion<'py>(
    py: Python<'py>,
    high: PyReadonlyArray1<'py, f64>,
    low: PyReadonlyArray1<'py, f64>,
    close: PyReadonlyArray1<'py, f64>,
    lookback: usize,
    smooth: usize,
    overbought: f64,
    reset_level: f64,
    peak_band: f64,
) -> PyResult<(
    Bound<'py, PyArray1<f64>>,
    Bound<'py, PyArray1<f64>>,
    Bound<'py, PyArray1<f64>>,
)> {
    let high = high.as_slice()?;
    let low = low.as_slice()?;
    let close = close.as_slice()?;
    if high.len() != low.len() || high.len() != close.len() {
        return Err(pyo3::exceptions::PyValueError::new_err(
            "high, low, and close must have the same length",
        ));
    }
    let (j_values, triggers, proximity) = kdj_peak_exhaustion_series(
        high,
        low,
        close,
        lookback,
        smooth,
        overbought,
        reset_level,
        peak_band,
    );
    Ok((
        j_values.into_pyarray(py),
        triggers.into_pyarray(py),
        proximity.into_pyarray(py),
    ))
}

#[pyfunction]
#[pyo3(signature = (high, low, close, period=14, multiplier=3.0, ema_span=20))]
fn market_features(
    high: PyReadonlyArray1<'_, f64>,
    low: PyReadonlyArray1<'_, f64>,
    close: PyReadonlyArray1<'_, f64>,
    period: usize,
    multiplier: f64,
    ema_span: usize,
) -> PyResult<(f64, f64, f64, f64, f64)> {
    let high = high.as_slice()?;
    let low = low.as_slice()?;
    let close = close.as_slice()?;
    if high.len() != low.len() || high.len() != close.len() {
        return Err(pyo3::exceptions::PyValueError::new_err(
            "high, low, and close must have the same length",
        ));
    }
    if high.is_empty() {
        return Ok((50.0, 1.0, 0.0, 0.0, 0.0));
    }
    let tr = true_range(high, low, close);
    let atr = rolling_mean(&tr, period);
    let rsi = rsi_series(close, period);
    let rsi_value = if close.len() > period {
        rsi.last()
            .copied()
            .filter(|value| value.is_finite())
            .unwrap_or(50.0)
    } else {
        50.0
    };
    let st_direction = supertrend_direction(high, low, close, &atr, period, multiplier);
    let ema = ema_values(close, ema_span);
    let ema_value = if close.len() >= ema_span {
        ema.last().copied().unwrap_or(close[close.len() - 1])
    } else {
        close[close.len() - 1]
    };
    let adx_value = if close.len() >= period * 2 {
        adx_last(high, low, &tr, period)
    } else {
        0.0
    };
    let atr_value = atr
        .last()
        .copied()
        .filter(|value| value.is_finite())
        .unwrap_or(0.0);
    Ok((rsi_value, st_direction, ema_value, adx_value, atr_value))
}

#[pymodule]
fn v14_core(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(ema, module)?)?;
    module.add_function(wrap_pyfunction!(rolling_mean_py, module)?)?;
    module.add_function(wrap_pyfunction!(kdj_peak_exhaustion, module)?)?;
    module.add_function(wrap_pyfunction!(market_features, module)?)?;
    Ok(())
}
