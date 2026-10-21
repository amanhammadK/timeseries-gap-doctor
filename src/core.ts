import { readFileSync } from "fs";
import { fileURLToPath } from "url";
import { dirname, join } from "path";

const __dirname = dirname(fileURLToPath(import.meta.url));
const DATA_PATH = join(__dirname, "..", "data", "dataset.json");

export interface Record { [key: string]: any; }

function load(): Record[] {
  try {
    return JSON.parse(readFileSync(DATA_PATH, "utf-8"));
  } catch {
    return [];
  }
}

export interface QueryResult {
  total: number;
  returned: number;
  offset: number;
  records: Record[];
}

type FilterValue = string | number | boolean | null | (string | number)[];
type FilterOp = "=" | "!=" | ">" | ">=" | "<" | "<=" | "contains" | "starts_with" | "ends_with" | "in" | "between" | "is_null" | "is_not_null";

interface AdvancedFilter {
  field: string;
  op: FilterOp;
  value: any;
}

function matchFilter(record: Record, filter: AdvancedFilter): boolean {
  const val = record[filter.field];
  const cmp = filter.value;
  switch (filter.op) {
    case "=": return val === cmp;
    case "!=": return val !== cmp;
    case ">": return typeof val === "number" && val > cmp;
    case ">=": return typeof val === "number" && val >= cmp;
    case "<": return typeof val === "number" && val < cmp;
    case "<=": return typeof val === "number" && val <= cmp;
    case "contains": return String(val).toLowerCase().includes(String(cmp).toLowerCase());
    case "starts_with": return String(val).toLowerCase().startsWith(String(cmp).toLowerCase());
    case "ends_with": return String(val).toLowerCase().endsWith(String(cmp).toLowerCase());
    case "in": return Array.isArray(cmp) && cmp.includes(val);
    case "between": return typeof val === "number" && val >= cmp[0] && val <= cmp[1];
    case "is_null": return val === null || val === undefined;
    case "is_not_null": return val !== null && val !== undefined;
    default: return true;
  }
}

export async function query(
  filters: Record | AdvancedFilter[] = {},
  limit = 25,
  offset = 0,
  sortBy?: string,
  sortDir: "asc" | "desc" = "asc"
): Promise<QueryResult> {
  let rows = load();
  if (Array.isArray(filters)) {
    for (const f of filters) {
      rows = rows.filter((r) => matchFilter(r, f));
    }
  } else {
    for (const [key, value] of Object.entries(filters)) {
      if (value === null || value === undefined) {
        rows = rows.filter((r) => r[key] === null || r[key] === undefined);
      } else if (Array.isArray(value)) {
        rows = rows.filter((r) => value.includes(r[key]));
      } else if (typeof value === "string" && value.startsWith("%") && value.endsWith("%")) {
        const sub = value.slice(1, -1).toLowerCase();
        rows = rows.filter((r) => String(r[key]).toLowerCase().includes(sub));
      } else {
        rows = rows.filter((r) => String(r[key]) === String(value));
      }
    }
  }
  if (sortBy) {
    rows.sort((a, b) => {
      const va = a[sortBy], vb = b[sortBy];
      if (va === vb) return 0;
      if (va === null || va === undefined) return 1;
      if (vb === null || vb === undefined) return -1;
      const cmp = va < vb ? -1 : 1;
      return sortDir === "asc" ? cmp : -cmp;
    });
  }
  const total = rows.length;
  const records = rows.slice(offset, offset + limit);
  return { total, returned: records.length, offset, records };
}

export async function getRecord(idValue: string, idField = "id"): Promise<Record | null> {
  const rows = load();
  return rows.find((r) => String(r[idField]) === String(idValue)) ?? null;
}

function numericValues(rows: Record[], field: string): number[] {
  return rows.map((r) => r[field]).filter((v) => typeof v === "number" && !isNaN(v));
}

function mean(vals: number[]): number { return vals.length ? vals.reduce((a, b) => a + b, 0) / vals.length : 0; }
function median(vals: number[]): number {
  if (!vals.length) return 0;
  const s = [...vals].sort((a, b) => a - b);
  const mid = Math.floor(s.length / 2);
  return s.length % 2 ? s[mid] : (s[mid - 1] + s[mid]) / 2;
}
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
function histogram(vals: number[], bins = 10): { range: string; count: number }[] {
  if (!vals.length) return [];
  const min = Math.min(...vals), max = Math.max(...vals);
  const binSize = (max - min) / bins || 1;
  const result: { range: string; count: number }[] = [];
  for (let i = 0; i < bins; i++) {
    const lo = min + i * binSize, hi = min + (i + 1) * binSize;
    result.push({ range: `${lo.toFixed(2)}-${hi.toFixed(2)}`, count: vals.filter((v) => v >= lo && (i === bins - 1 ? v <= hi : v < hi)).length });
  }
  return result;
}

export interface Stats {
  count: number;
  numericFields: Record<string, {
    min: number; max: number; mean: number; median: number;
    stddev: number; p25: number; p75: number; p95: number;
    histogram: { range: string; count: number }[];
    nullCount: number;
  }>;
  categoricalFields: Record<string, Record<string, number>>;
}

export async function stats(fields?: string[]): Promise<Stats> {
  const rows = load();
  const numeric: Record<string, number[]> = {};
  const nullCounts: Record<string, number> = {};
  for (const r of rows) {
    for (const [k, v] of Object.entries(r)) {
      if (fields && !fields.includes(k)) continue;
      if (typeof v === "number" && !isNaN(v)) {
        (numeric[k] = numeric[k] || []).push(v);
      } else if (v === null || v === undefined) {
        nullCounts[k] = (nullCounts[k] || 0) + 1;
      }
    }
  }
  const numericFields: Record<string, any> = {};
  for (const [k, vals] of Object.entries(numeric)) {
    numericFields[k] = {
      min: Math.min(...vals), max: Math.max(...vals),
      mean: Math.round(mean(vals) * 100) / 100,
      median: Math.round(median(vals) * 100) / 100,
      stddev: Math.round(stddev(vals) * 100) / 100,
      p25: Math.round(percentile(vals, 25) * 100) / 100,
      p75: Math.round(percentile(vals, 75) * 100) / 100,
      p95: Math.round(percentile(vals, 95) * 100) / 100,
      histogram: histogram(vals),
      nullCount: nullCounts[k] || 0,
    };
  }
  const categoricalFields: Record<string, Record<string, number>> = {};
  for (const r of rows) {
    for (const [k, v] of Object.entries(r)) {
      if (fields && !fields.includes(k)) continue;
      if (typeof v === "string" || typeof v === "boolean") {
        const key = String(v);
        if (!categoricalFields[k]) categoricalFields[k] = {};
        categoricalFields[k][key] = (categoricalFields[k][key] || 0) + 1;
      }
    }
  }
  return { count: rows.length, numericFields, categoricalFields };
}

export async function aggregate(
  groupBy: string,
  aggregations: Record<string, "count" | "sum" | "avg" | "min" | "max" | "median">
): Promise<Record[]> {
  const rows = load();
  const groups: Record<string, Record[]> = {};
  for (const r of rows) {
    const key = String(r[groupBy] ?? "null");
    if (!groups[key]) groups[key] = [];
    groups[key].push(r);
  }
  const result: Record[] = [];
  for (const [key, group] of Object.entries(groups)) {
    const row: Record = { [groupBy]: key, _count: group.length };
    for (const [field, agg] of Object.entries(aggregations)) {
      const vals = numericValues(group, field);
      switch (agg) {
        case "count": row[`${field}_count`] = group.length; break;
        case "sum": row[`${field}_sum`] = Math.round(vals.reduce((a, b) => a + b, 0) * 100) / 100; break;
        case "avg": row[`${field}_avg`] = Math.round(mean(vals) * 100) / 100; break;
        case "min": row[`${field}_min`] = vals.length ? Math.min(...vals) : 0; break;
        case "max": row[`${field}_max`] = vals.length ? Math.max(...vals) : 0; break;
        case "median": row[`${field}_median`] = Math.round(median(vals) * 100) / 100; break;
      }
    }
    result.push(row);
  }
  return result.sort((a, b) => b._count - a._count);
}

export async function timeSeries(
  timestampField: string,
  valueField: string,
  interval: "hour" | "day" | "week" | "month" = "day"
): Promise<Record[]> {
  const rows = load();
  const grouped: Record<string, number[]> = {};
  for (const r of rows) {
    const ts = r[timestampField];
    if (!ts) continue;
    const d = new Date(ts);
    let key: string;
    switch (interval) {
      case "hour": key = `${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,"0")}-${String(d.getDate()).padStart(2,"0")}T${String(d.getHours()).padStart(2,"0")}:00`; break;
      case "day": key = `${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,"0")}-${String(d.getDate()).padStart(2,"0")}`; break;
      case "week": { const wd = new Date(d); wd.setDate(d.getDate() - d.getDay()); key = wd.toISOString().slice(0, 10); break; }
      case "month": key = `${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,"0")}`; break;
    }
    const val = r[valueField];
    if (typeof val === "number") {
      if (!grouped[key]) grouped[key] = [];
      grouped[key].push(val);
    }
  }
  return Object.entries(grouped).sort(([a], [b]) => a.localeCompare(b)).map(([period, vals]) => ({
    period, count: vals.length, sum: Math.round(vals.reduce((a, b) => a + b, 0) * 100) / 100,
    avg: Math.round(mean(vals) * 100) / 100, min: Math.min(...vals), max: Math.max(...vals),
    stddev: Math.round(stddev(vals) * 100) / 100,
  }));
}

export async function movingAverage(
  timestampField: string,
  valueField: string,
  windowSize: number = 7
): Promise<Record[]> {
  const ts = await timeSeries(timestampField, valueField, "day");
  return ts.map((point, idx) => {
    const start = Math.max(0, idx - windowSize + 1);
    const window = ts.slice(start, idx + 1);
    const vals = window.map((w) => w.avg);
    return { ...point, moving_avg: Math.round(mean(vals) * 100) / 100, window_size: window.length };
  });
}

export async function detectAnomalies(
  field: string,
  method: "zscore" | "iqr" = "zscore",
  threshold: number = 2.5
): Promise<{ anomalies: Record[]; total: number; anomalyCount: number; threshold: number }> {
  const rows = load();
  const vals = numericValues(rows, field);
  if (vals.length < 10) return { anomalies: [], total: rows.length, anomalyCount: 0, threshold };
  if (method === "zscore") {
    const m = mean(vals), s = stddev(vals);
    const anomalies = rows.filter((r) => {
      if (typeof r[field] !== "number") return false;
      return Math.abs((r[field] - m) / (s || 1)) > threshold;
    });
    return { anomalies, total: rows.length, anomalyCount: anomalies.length, threshold };
  } else {
    const sorted = [...vals].sort((a, b) => a - b);
    const q1 = percentile(sorted, 25), q3 = percentile(sorted, 75);
    const iqr = q3 - q1;
    const lower = q1 - threshold * iqr, upper = q3 + threshold * iqr;
    const anomalies = rows.filter((r) => typeof r[field] === "number" && (r[field] < lower || r[field] > upper));
    return { anomalies, total: rows.length, anomalyCount: anomalies.length, threshold };
  }
}

export async function textSearch(
  query: string,
  fields?: string[]
): Promise<{ total: number; records: Record[] }> {
  const rows = load();
  const q = query.toLowerCase();
  const searchFields = fields || Object.keys(rows[0] || {});
  const matches = rows.filter((r) =>
    searchFields.some((f) => {
      const v = r[f];
      if (v === null || v === undefined) return false;
      if (Array.isArray(v)) return v.some((item) => String(item).toLowerCase().includes(q));
      return String(v).toLowerCase().includes(q);
    })
  );
  return { total: matches.length, records: matches.slice(0, 100) };
}

export async function histogramData(
  field: string,
  bins: number = 10
): Promise<{ field: string; bins: { range: string; count: number; pct: number }[]; total: number }> {
  const rows = load();
  const vals = numericValues(rows, field);
  const hist = histogram(vals, bins);
  const total = vals.length;
  return {
    field,
    bins: hist.map((h) => ({ ...h, pct: Math.round((h.count / total) * 10000) / 100 })),
    total,
  };
}

export async function correlation(
  field1: string,
  field2: string
): Promise<{ field1: string; field2: string; correlation: number; n: number }> {
  const rows = load();
  const pairs = rows
    .filter((r) => typeof r[field1] === "number" && typeof r[field2] === "number")
    .map((r) => [r[field1], r[field2]] as [number, number]);
  if (pairs.length < 3) return { field1, field2, correlation: 0, n: pairs.length };
  const xs = pairs.map((p) => p[0]), ys = pairs.map((p) => p[1]);
  const mx = mean(xs), my = mean(ys);
  const num = pairs.reduce((s, [x, y]) => s + (x - mx) * (y - my), 0);
  const denX = Math.sqrt(pairs.reduce((s, [x]) => s + (x - mx) ** 2, 0));
  const denY = Math.sqrt(pairs.reduce((s, [, y]) => s + (y - my) ** 2, 0));
  const r = denX && denY ? num / (denX * denY) : 0;
  return { field1, field2, correlation: Math.round(r * 10000) / 10000, n: pairs.length };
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

