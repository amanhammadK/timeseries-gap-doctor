import { readFileSync } from "fs";
import { fileURLToPath } from "url";
import { dirname, join } from "path";

const __dirname = dirname(fileURLToPath(import.meta.url));
const DATA_PATH = join(__dirname, "..", "data", "dataset.json");

export interface DataRecord { [key: string]: any; }

function load(): DataRecord[] {
  try {
    return JSON.parse(readFileSync(DATA_PATH, "utf-8"));
  } catch {
    return [];
  }
}

function numericValues(rows: DataRecord[], field: string): number[] {
  return rows.map((r) => r[field]).filter((v) => typeof v === "number" && !isNaN(v));
}

function mean(vals: number[]): number { return vals.length ? vals.reduce((a, b) => a + b, 0) / vals.length : 0; }
function stddev(vals: number[]): number {
  if (vals.length < 2) return 0;
  const m = mean(vals);
  return Math.sqrt(vals.reduce((s, v) => s + (v - m) ** 2, 0) / (vals.length - 1));
}
function percentile(vals: number[], p: number): number {
  if (!vals.length) return 0;
  const s = [...vals].sort((a, b) => a - b);
  const idx = (p / 100) * (s.length - 1);
  const lo = Math.floor(idx), hi = Math.ceil(idx);
  return lo === hi ? s[lo] : s[lo] + (s[hi] - s[lo]) * (idx - lo);
}
function median(vals: number[]): number { return percentile(vals, 50); }
function round(n: number | null | undefined, dp = 2): number | null {
  if (n == null || isNaN(n)) return null;
  return Math.round(n * 10 ** dp) / 10 ** dp;
}
function dtParts(ts: string): { hour: number; month: number; day: number; weekday: number; season: string; isDaytime: boolean } {
  const d = new Date(ts);
  const month = isNaN(d.getTime()) ? 0 : d.getMonth() + 1;
  const hour = isNaN(d.getTime()) ? 0 : d.getHours();
  const day = isNaN(d.getTime()) ? 0 : d.getDate();
  const weekday = isNaN(d.getTime()) ? 0 : d.getDay();
  const season = ["Winter", "Spring", "Summer", "Fall"][Math.floor(((month + 9) % 12) / 3)];
  return { hour, month, day, weekday, season, isDaytime: hour >= 6 && hour <= 18 };
}
function extremeEventOf(r: DataRecord): string | null {
  const temp = Number(r.temperature_celsius);
  const wind = Number(r.wind_speed_kmh);
  const precip = Number(r.precipitation_mm);
  if (temp > 38) return "Heat Wave";
  if (temp < -10) return "Cold Snap";
  if (wind > 50) return "Wind Storm";
  if (precip > 20) return "Heavy Precipitation";
  return null;
}
function citySeries(city?: string): DataRecord[] {
  const rows = load();
  const filtered = city ? rows.filter((r) => r.city === city) : rows;
  return [...filtered].sort((a, b) => String(a.timestamp).localeCompare(String(b.timestamp)));
}

export interface QueryResult {
  total: number;
  returned: number;
  offset: number;
  records: DataRecord[];
}

export async function query(
  filters: DataRecord = {},
  limit = 25,
  offset = 0,
  sortBy?: string,
  sortDir: "asc" | "desc" = "asc"
): Promise<QueryResult> {
  let rows = load();
  for (const [key, value] of Object.entries(filters)) {
    rows = rows.filter((r) => String(r[key]) === String(value));
  }
  if (sortBy) {
    rows.sort((a, b) => {
      const va = a[sortBy], vb = b[sortBy];
      if (va === vb) return 0;
      const cmp = va < vb ? -1 : 1;
      return sortDir === "asc" ? cmp : -cmp;
    });
  }
  const total = rows.length;
  const records = rows.slice(offset, offset + limit);
  return { total, returned: records.length, offset, records };
}

export async function getRecord(idValue: string, idField = "id"): Promise<DataRecord | null> {
  const rows = load();
  return rows.find((r) => String(r[idField]) === String(idValue)) ?? null;
}

export async function stats(fields?: string[]): Promise<DataRecord> {
  const rows = load();
  const numeric: Record<string, number[]> = {};
  const categorical: Record<string, Record<string, number>> = {};
  for (const r of rows) {
    for (const [k, v] of Object.entries(r)) {
      if (fields && !fields.includes(k)) continue;
      if (typeof v === "number" && !isNaN(v)) {
        (numeric[k] = numeric[k] || []).push(v);
      } else if (typeof v === "string" || typeof v === "boolean") {
        const key = String(v);
        if (!categorical[k]) categorical[k] = {};
        categorical[k][key] = (categorical[k][key] || 0) + 1;
      }
    }
  }
  const numericFields: Record<string, any> = {};
  for (const [k, vals] of Object.entries(numeric)) {
    numericFields[k] = {
      min: round(Math.min(...vals)), max: round(Math.max(...vals)),
      mean: round(mean(vals)), median: round(median(vals)),
      stddev: round(stddev(vals)), p25: round(percentile(vals, 25)),
      p75: round(percentile(vals, 75)), p95: round(percentile(vals, 95)),
    };
  }
  return { count: rows.length, numericFields, categoricalFields: categorical };
}

/* ------------------------- Weather Analytics ------------------------- */

function evalErrors(actual: number[], forecast: number[]): DataRecord {
  let se = 0, ae = 0, bias = 0, count = 0;
  for (let i = 0; i < actual.length; i++) {
    const e = forecast[i] - actual[i];
    se += e * e;
    ae += Math.abs(e);
    bias += e;
    count++;
  }
  if (!count) return { mae: 0, rmse: 0, bias: 0, n: 0 };
  return {
    n: count,
    mae: round(ae / count),
    rmse: round(Math.sqrt(se / count)),
    bias: round(bias / count),
  };
}

export async function forecastAccuracy(): Promise<DataRecord> {
  const cities = [...new Set(load().map((r) => r.city))];
  const persistenceErrors: DataRecord[] = [];
  const climatologyErrors: DataRecord[] = [];
  for (const city of cities) {
    const rows = citySeries(city);
    const temps = rows.map((r) => Number(r.temperature_celsius)).filter((v) => isFinite(v));
    const actual = temps.slice(1);
    const persist = temps.slice(0, -1);
    const pErr = evalErrors(actual, persist);
    persistenceErrors.push({ city, ...pErr });
    const monthClimo: Record<string, number[]> = {};
    for (const r of rows) {
      const m = dtParts(String(r.timestamp)).month;
      (monthClimo[`${m}`] = monthClimo[`${m}`] || []).push(Number(r.temperature_celsius));
    }
    const climoMap: Record<string, number> = {};
    for (const [m, vals] of Object.entries(monthClimo)) climoMap[m] = mean(vals);
    const climos: number[] = [];
    const actual2: number[] = [];
    for (let i = 1; i < rows.length; i++) {
      const m = dtParts(String(rows[i].timestamp)).month;
      if (m > 0 && isFinite(Number(rows[i].temperature_celsius))) {
        actual2.push(Number(rows[i].temperature_celsius));
        climos.push(climoMap[`${m}`]);
      }
    }
    const cErr = evalErrors(actual2, climos);
    climatologyErrors.push({ city, ...cErr });
  }
  const avg = (list: DataRecord[], key: string) => round(mean(list.map((x) => Number(x[key]))), 3);
  const persistenceMAE = avg(persistenceErrors, "mae");
  const climatologyMAE = avg(climatologyErrors, "mae");
  const skill = persistenceMAE !== null && climatologyMAE !== null && persistenceMAE !== 0 ? round(((climatologyMAE - persistenceMAE) / Math.abs(climatologyMAE)) * 100) : null;
  return {
    method: "persistence_and_monthly_climatology",
    cities: persistenceErrors.length,
    persistence: { byCity: persistenceErrors, overall: { mae: avg(persistenceErrors, "mae"), rmse: avg(persistenceErrors, "rmse"), bias: avg(persistenceErrors, "bias") } },
    climatology: { byCity: climatologyErrors, overall: { mae: avg(climatologyErrors, "mae"), rmse: avg(climatologyErrors, "rmse"), bias: avg(climatologyErrors, "bias") } },
    skillScorePersistenceVsClimatologyPct: skill,
    worstCityByMAE: [...persistenceErrors].sort((a, b) => Number(b.mae ?? 0) - Number(a.mae ?? 0))[0] || null,
  };
}

// ============================================================================
// WEATHER ANALYTICS ENGINE
// Real analytics: forecasting-accuracy evaluation, seasonal patterns,
// extreme-event frequency, climate-trend detection, and location comparison.
// ============================================================================

function round2(v: number): number {
  return Math.round(v * 100) / 100;
}

function groupBy(rows: Record[], key: string): Record<string, Record[]> {
  const out: Record<string, Record[]> = {};
  for (const r of rows) {
    const k = String(r[key] ?? "null");
    (out[k] = out[k] || []).push(r);
  }
  return out;
}

function mae(actual: number[], predicted: number[]): number {
  if (!actual.length) return 0;
  return actual.reduce((s, v, i) => s + Math.abs(v - (predicted[i] ?? v)), 0) / actual.length;
}

function rmse(actual: number[], predicted: number[]): number {
  if (!actual.length) return 0;
  return Math.sqrt(actual.reduce((s, v, i) => s + (v - (predicted[i] ?? v)) ** 2, 0) / actual.length);
}

export async function forecastingAccuracyEvaluation(): Promise<Record> {
  const rows = load();
  const byCity = groupBy(rows, "city");
  const results: Record[] = [];
  for (const [city, cityRows] of Object.entries(byCity)) {
    cityRows.sort((a, b) => String(a.timestamp).localeCompare(String(b.timestamp)));
    const actual = cityRows.map((r) => Number(r.temperature_celsius)).filter((v) => isFinite(v));
    if (actual.length < 10) continue;
    const seasonalMean: Record<number, number[]> = {};
    cityRows.forEach((r, i) => {
      const d = new Date(String(r.timestamp));
      const month = d.getUTCMonth();
      const v = Number(r.temperature_celsius);
      if (isFinite(v)) (seasonalMean[month] = seasonalMean[month] || []).push(v);
    });
    const monthAvg = Object.fromEntries(
      Object.entries(seasonalMean).map(([m, vals]) => [m, vals.reduce((s, v) => s + v, 0) / vals.length])
    );
    const persistence = actual.map((_, i) => (i === 0 ? actual[0] : actual[i - 1]));
    const climatology = cityRows.map((r, i) => {
      const d = new Date(String(r.timestamp));
      return monthAvg[d.getUTCMonth()] ?? actual[0];
    });
    const naive = actual.map((v, i) => (i === 0 ? v : (persistence[i] + climatology[i]) / 2));
    results.push({
      city,
      samples: actual.length,
      persistence: { mae: round2(mae(actual, persistence)), rmse: round2(rmse(actual, persistence)) },
      climatology: { mae: round2(mae(actual, climatology)), rmse: round2(rmse(actual, climatology)) },
      naiveBaseline: { mae: round2(mae(actual, naive)), rmse: round2(rmse(actual, naive)) },
    });
  }
  results.sort((a, b) => a.naiveBaseline.mae - b.naiveBaseline.mae);
  return {
    method: "baseline_forecast_error_evaluation",
    baselines: ["persistence", "climatology", "naive"],
    bestCity: results[0]?.city ?? null,
    results,
  };
}

export async function seasonalPatterns(): Promise<Record> {
  const rows = load();
  const byCity = groupBy(rows, "city");
  const out: Record[] = [];
  for (const [city, cityRows] of Object.entries(byCity)) {
    const byMonth: Record<number, { temps: number[]; precip: number[]; humidity: number[] }> = {};
    for (const r of cityRows) {
      const m = new Date(String(r.timestamp)).getUTCMonth();
      const bucket = (byMonth[m] = byMonth[m] || { temps: [], precip: [], humidity: [] });
      const t = Number(r.temperature_celsius);
      const p = Number(r.precipitation_mm);
      const h = Number(r.humidity_percent);
      if (isFinite(t)) bucket.temps.push(t);
      if (isFinite(p)) bucket.precip.push(p);
      if (isFinite(h)) bucket.humidity.push(h);
    }
    out.push({
      city,
      monthly: Object.fromEntries(
        Object.entries(byMonth).map(([m, b]) => [
          Number(m) + 1,
          {
            avgTempC: round2(mean(b.temps)),
            avgPrecipMm: round2(mean(b.precip)),
            avgHumidityPct: round2(mean(b.humidity)),
          },
        ])
      ),
    });
  }
  return { method: "monthly_climatology", cities: out };
}

export async function extremeEventFrequency(
  heatThresholdC = 35,
  coldThresholdC = 0,
  precipThresholdMm = 10
): Promise<Record> {
  const rows = load();
  const byCity = groupBy(rows, "city");
  const out: Record[] = [];
  for (const [city, cityRows] of Object.entries(byCity)) {
    const heat = cityRows.filter((r) => Number(r.temperature_celsius) >= heatThresholdC).length;
    const cold = cityRows.filter((r) => Number(r.temperature_celsius) <= coldThresholdC).length;
    const heavyRain = cityRows.filter((r) => Number(r.precipitation_mm) >= precipThresholdMm).length;
    const storm = cityRows.filter((r) => String(r.condition).toLowerCase().includes("thunder")).length;
    out.push({
      city,
      samples: cityRows.length,
      heatDays: heat,
      heatRatePct: round2((heat / cityRows.length) * 100),
      coldDays: cold,
      coldRatePct: round2((cold / cityRows.length) * 100),
      heavyRainHours: heavyRain,
      heavyRainRatePct: round2((heavyRain / cityRows.length) * 100),
      thunderstormHours: storm,
      thunderstormRatePct: round2((storm / cityRows.length) * 100),
    });
  }
  out.sort((a, b) => b.heatDays - a.heatDays);
  return { method: "threshold_exceedance", thresholds: { heat: heatThresholdC, cold: coldThresholdC, precip: precipThresholdMm }, cities: out };
}

export async function climateTrend(): Promise<Record> {
  const rows = load();
  const byCity = groupBy(rows, "city");
  const out: Record[] = [];
  for (const [city, cityRows] of Object.entries(byCity)) {
    cityRows.sort((a, b) => String(a.timestamp).localeCompare(String(b.timestamp)));
    const temps = cityRows.map((r) => Number(r.temperature_celsius)).filter((v) => isFinite(v));
    if (temps.length < 10) continue;
    const xs = Array.from({ length: temps.length }, (_, i) => i);
    const mx = mean(xs), my = mean(temps);
    const num = xs.reduce((s, x, i) => s + (x - mx) * (temps[i] - my), 0);
    const den = xs.reduce((s, x) => s + (x - mx) ** 2, 0);
    const slope = den ? num / den : 0;
    const p1 = temps[0], p2 = temps[temps.length - 1];
    const totalChange = p2 - p1;
    out.push({
      city,
      samples: temps.length,
      trendSlopePerHourC: round2(slope * 1000) / 1000,
      totalTempChangeC: round2(totalChange),
      direction: slope > 0.0005 ? "warming" : slope < -0.0005 ? "cooling" : "stable",
      firstTempC: round2(p1),
      lastTempC: round2(p2),
    });
  }
  out.sort((a, b) => b.totalTempChangeC - a.totalTempChangeC);
  return {
    method: "linear_regression_over_time",
    warmingCities: out.filter((c) => c.direction === "warming"),
    coolingCities: out.filter((c) => c.direction === "cooling"),
    allCities: out,
  };
}

export async function locationComparison(): Promise<Record> {
  const rows = load();
  const byCity = groupBy(rows, "city");
  const cities: Record[] = [];
  for (const [city, cityRows] of Object.entries(byCity)) {
    const temps = cityRows.map((r) => Number(r.temperature_celsius)).filter((v) => isFinite(v));
    const precip = cityRows.map((r) => Number(r.precipitation_mm)).filter((v) => isFinite(v));
    const humidity = cityRows.map((r) => Number(r.humidity_percent)).filter((v) => isFinite(v));
    const wind = cityRows.map((r) => Number(r.wind_speed_kmh)).filter((v) => isFinite(v));
    cities.push({
      city,
      avgTempC: round2(mean(temps)),
      tempRangeC: round2((temps.length ? Math.max(...temps) : 0) - (temps.length ? Math.min(...temps) : 0)),
      avgPrecipMm: round2(mean(precip)),
      rainSharePct: round2((cityRows.filter((r) => Number(r.precipitation_mm) > 0).length / cityRows.length) * 100),
      avgHumidityPct: round2(mean(humidity)),
      avgWindKmh: round2(mean(wind)),
      dominantCondition: Object.entries(groupBy(cityRows, "condition")).sort((a, b) => b[1].length - a[1].length)[0]?.[0] ?? null,
      latitude: cityRows[0]?.latitude ?? null,
      longitude: cityRows[0]?.longitude ?? null,
    });
  }
  cities.sort((a, b) => a.avgTempC - b.avgTempC);
  return { method: "per_location_summary", totalCities: cities.length, cities };
}

export interface ProcessResult {
  result: string;
  status: string;
  timestamp: string;
}

export async function processItem(input: string): Promise<ProcessResult> {
  return {
    result: `processed: ${input}`,
    status: "completed",
    timestamp: new Date().toISOString(),
  };
}

