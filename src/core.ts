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

export async function seasonalPatterns(): Promise<DataRecord> {
  const cities = [...new Set(load().map((r) => r.city))];
  const cityPatterns: DataRecord[] = [];
  const globalMonthly: Record<string, number[]> = {};
  const globalHourly: Record<string, number[]> = {};
  for (const r of load()) {
    const p = dtParts(String(r.timestamp));
    if (p.month > 0) (globalMonthly[`${p.month}`] = globalMonthly[`${p.month}`] || []).push(Number(r.temperature_celsius));
    (globalHourly[`${p.hour}`] = globalHourly[`${p.hour}`] || []).push(Number(r.temperature_celsius));
  }
  for (const city of cities) {
    const rows = citySeries(city);
    const temps = numericValues(rows, "temperature_celsius");
    const monthly: Record<string, number[]> = {};
    for (const r of rows) {
      const m = dtParts(String(r.timestamp)).month;
      if (m > 0) (monthly[`${m}`] = monthly[`${m}`] || []).push(Number(r.temperature_celsius));
    }
    const monthlyMean = Object.entries(monthly).sort((a, b) => Number(a[0]) - Number(b[0])).map(([m, vals]) => ({ month: Number(m), meanTemp: round(mean(vals)) }));
    const means = monthlyMean.map((x) => Number(x.meanTemp));
    const overallMean = mean(temps);
    const between = means.length ? stddev(means) : 0;
    const within = stddev(temps);
    const seasonalityIndex = within > 0 ? between / within : 0;
    cityPatterns.push({
      city,
      meanAnnualTemp: round(overallMean),
      minMonthlyMean: round(Math.min(...means)),
      maxMonthlyMean: round(Math.max(...means)),
      seasonalAmplitude: round(Math.max(...means) - Math.min(...means)),
      seasonalityIndex: round(seasonalityIndex, 3),
      monthlyMean,
      warmestMonth: monthlyMean.length ? [...monthlyMean].sort((a, b) => (b.meanTemp ?? 0) - (a.meanTemp ?? 0))[0] : null,
      coldestMonth: monthlyMean.length ? [...monthlyMean].sort((a, b) => (a.meanTemp ?? 0) - (b.meanTemp ?? 0))[0] : null,
    });
  }
  const hourlyProfile = Object.entries(globalHourly).sort((a, b) => Number(a[0]) - Number(b[0])).map(([h, vals]) => ({ hour: Number(h), meanTemp: round(mean(vals)) }));
  return {
    globalMonthlyMean: Object.entries(globalMonthly).sort((a, b) => Number(a[0]) - Number(b[0])).map(([m, vals]) => ({ month: Number(m), meanTemp: round(mean(vals)) })),
    globalDiurnalCycle: hourlyProfile,
    diurnalRange: round(Math.max(...hourlyProfile.map((x) => Number(x.meanTemp))) - Math.min(...hourlyProfile.map((x) => Number(x.meanTemp)))),
    byCity: cityPatterns,
  };
}

export async function extremeEventFrequency(): Promise<DataRecord> {
  const rows = load();
  const events: DataRecord[] = [];
  for (const r of rows) {
    const ev = extremeEventOf(r);
    if (ev) events.push({ ...r, extremeEvent: ev });
  }
  const byType: Record<string, number> = {};
  const byCity: Record<string, number> = {};
  const byMonth: Record<string, number> = {};
  const bySeason: Record<string, number> = {};
  for (const e of events) {
    byType[String(e.extremeEvent)] = (byType[String(e.extremeEvent)] || 0) + 1;
    byCity[String(e.city)] = (byCity[String(e.city)] || 0) + 1;
    const p = dtParts(String(e.timestamp));
    if (p.month > 0) byMonth[`${p.month}`] = (byMonth[`${p.month}`] || 0) + 1;
    bySeason[p.season] = (bySeason[p.season] || 0) + 1;
  }
  const byCityType: Record<string, Record<string, number>> = {};
  for (const e of events) {
    (byCityType[String(e.city)] = byCityType[String(e.city)] || {})[String(e.extremeEvent)] = (byCityType[String(e.city)][String(e.extremeEvent)] || 0) + 1;
  }
  const monthlySeries = Object.entries(byMonth).sort((a, b) => Number(a[0]) - Number(b[0])).map(([m, count]) => ({ month: Number(m), count }));
  const recentMonths = monthlySeries.slice(-4).reduce((s, x) => s + x.count, 0);
  const olderMonths = monthlySeries.slice(0, 4).reduce((s, x) => s + x.count, 0);
  return {
    totalExtremeEvents: events.length,
    frequencyPct: round((events.length / rows.length) * 100),
    byType: Object.entries(byType).sort((a, b) => b[1] - a[1]),
    byCity: Object.entries(byCity).sort((a, b) => b[1] - a[1]),
    byMonth: monthlySeries,
    bySeason: bySeason,
    byCityAndType: Object.fromEntries(Object.entries(byCityType).map(([c, m]) => [c, Object.entries(m).sort((a, b) => b[1] - a[1])])),
    trendRecentVsOlder: { recentMonths, olderMonths, trendPct: round(olderMonths ? ((recentMonths - olderMonths) / olderMonths) * 100 : 0) },
    extremeConditions: [...new Set(events.map((e) => String(e.condition)))].sort(),
  };
}

export async function climateTrends(): Promise<DataRecord> {
  const cities = [...new Set(load().map((r) => r.city))];
  const cityTrends: DataRecord[] = [];
  for (const city of cities) {
    const rows = citySeries(city);
    const temps: number[] = [];
    const xs: number[] = [];
    for (let i = 0; i < rows.length; i++) {
      const t = Number(rows[i].temperature_celsius);
      if (isFinite(t)) { temps.push(t); xs.push(i); }
    }
    if (temps.length < 3) continue;
    const mx = mean(xs), my = mean(temps);
    let num = 0, den = 0;
    for (let i = 0; i < temps.length; i++) { num += (xs[i] - mx) * (temps[i] - my); den += (xs[i] - mx) ** 2; }
    const slope = den ? num / den : 0;
    const intercept = my - slope * mx;
    const pred = xs.map((i) => slope * i + intercept);
    const ssRes = temps.reduce((s, v, i) => s + (v - pred[i]) ** 2, 0);
    const ssTot = temps.reduce((s, v) => s + (v - my) ** 2, 0);
    const r2 = ssTot ? 1 - ssRes / ssTot : 0;
    const tStat = slope !== 0 && ssRes > 0 ? slope / (Math.sqrt(ssRes / (temps.length - 2)) / Math.sqrt(den || 1)) : 0;
    cityTrends.push({
      city,
      slopePerObservation: round(slope, 4),
      slopePerYearPct: round(slope * 365 * 24 / (rows.length ? rows.length / 1 : 1), 4),
      direction: slope > 0 ? "warming" : slope < 0 ? "cooling" : "stable",
      rSquared: round(r2, 3),
      tStatistic: round(tStat, 2),
      netChangeOverPeriod: round(slope * (rows.length - 1)),
      totalObservations: temps.length,
    });
  }
  cityTrends.sort((a, b) => Number(b.slopePerObservation ?? 0) - Number(a.slopePerObservation ?? 0));
  const allRows = load();
  const monthlyMeans: Record<string, number[]> = {};
  for (const r of allRows) {
    const m = dtParts(String(r.timestamp)).month;
    if (m > 0) (monthlyMeans[`${m}`] = monthlyMeans[`${m}`] || []).push(Number(r.temperature_celsius));
  }
  const seasonalTrends: DataRecord = {};
  for (const season of ["Winter", "Spring", "Summer", "Fall"]) {
    const seasonRows = allRows.filter((r) => dtParts(String(r.timestamp)).season === season);
    const temps: number[] = [];
    const xs: number[] = [];
    for (let i = 0; i < seasonRows.length; i++) {
      const t = Number(seasonRows[i].temperature_celsius);
      if (isFinite(t)) { temps.push(t); xs.push(i); }
    }
    const mx = mean(xs), my = mean(temps);
    let num = 0, den = 0;
    for (let i = 0; i < temps.length; i++) { num += (xs[i] - mx) * (temps[i] - my); den += (xs[i] - mx) ** 2; }
    const slope = den ? num / den : 0;
    seasonalTrends[season] = { slopePerObservation: round(slope, 4), direction: slope > 0 ? "warming" : slope < 0 ? "cooling" : "stable" };
  }
  return {
    method: "linear_trend_regression",
    citiesAnalyzed: cityTrends.length,
    warmingCities: cityTrends.filter((t) => t.direction === "warming").length,
    coolingCities: cityTrends.filter((t) => t.direction === "cooling").length,
    strongestWarming: cityTrends[0] || null,
    strongestCooling: cityTrends[cityTrends.length - 1] || null,
    byCity: cityTrends,
    bySeason: seasonalTrends,
  };
}

export async function locationComparison(): Promise<DataRecord> {
  const cities = [...new Set(load().map((r) => r.city))];
  const cityStats: DataRecord[] = [];
  const conditionFreq: Record<string, number> = {};
  for (const r of load()) conditionFreq[String(r.condition)] = (conditionFreq[String(r.condition)] || 0) + 1;
  for (const city of cities) {
    const rows = load().filter((r) => r.city === city);
    const temps = numericValues(rows, "temperature_celsius");
    const humidity = numericValues(rows, "humidity_percent");
    const precip = numericValues(rows, "precipitation_mm");
    const wind = numericValues(rows, "wind_speed_kmh");
    const meanTemp = mean(temps);
    const annualPrecip = precip.reduce((s, v) => s + v, 0);
    const climate = meanTemp >= 18 && annualPrecip >= 750 ? "Tropical" : meanTemp >= 18 && annualPrecip < 750 ? "Arid/Warm" : meanTemp >= 5 && annualPrecip >= 500 ? "Temperate" : "Continental/Cold";
    cityStats.push({
      city: city,
      latitude: rows[0]?.latitude,
      elevation: rows[0]?.longitude,
      temperature: { mean: round(meanTemp), min: round(Math.min(...temps)), max: round(Math.max(...temps)), stddev: round(stddev(temps)) },
      humidity: { mean: round(mean(humidity)) },
      precipitation: { totalMm: round(annualPrecip), meanHourly: round(mean(precip)) },
      wind: { meanKmh: round(mean(wind)), maxKmh: round(Math.max(...wind)) },
      climateClassification: climate,
    });
  }
  cityStats.sort((a, b) => b.temperature.mean - a.temperature.mean);
  return {
    cities: cityStats.length,
    hottest: cityStats[0]?.city,
    coldest: cityStats[cityStats.length - 1]?.city,
    byCity: cityStats,
    conditionDistribution: Object.entries(conditionFreq).sort((a, b) => b[1] - a[1]),
  };
}

/* ------------------------- processItem dispatcher ------------------------- */

export async function processItem(input: string, params: any = {}): Promise<any> {
  const action = (params.action || "query") as string;
  const timestamp = new Date().toISOString();
  try {
    switch (action) {
      case "query":
        return { status: "completed", input, result: await query(params.filters || {}, params.limit || 25, params.offset || 0), timestamp };
      case "stats":
        return { status: "completed", input, result: await stats(params.fields), timestamp };
      case "forecast_accuracy":
        return { status: "completed", input, result: await forecastAccuracy(), timestamp };
      case "seasonal_patterns":
        return { status: "completed", input, result: await seasonalPatterns(), timestamp };
      case "extreme_events":
        return { status: "completed", input, result: await extremeEventFrequency(), timestamp };
      case "climate_trends":
        return { status: "completed", input, result: await climateTrends(), timestamp };
      case "location_comparison":
        return { status: "completed", input, result: await locationComparison(), timestamp };
      default:
        return { status: "error", input, error: `Unknown action: ${action}`, timestamp };
    }
  } catch (e) {
    return { status: "error", input, error: String(e), timestamp };
  }
}