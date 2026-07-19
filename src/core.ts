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
  records: Record[];
}

export async function query(filters: Record = {}, limit = 25, offset = 0): Promise<QueryResult> {
  let rows = load();
  for (const [key, value] of Object.entries(filters)) {
    rows = rows.filter((r) => String(r[key]) === String(value));
  }
  const total = rows.length;
  const records = rows.slice(offset, offset + limit);
  return { total, returned: records.length, records };
}

export async function getRecord(idValue: string, idField = "id"): Promise<Record | null> {
  const rows = load();
  return rows.find((r) => String(r[idField]) === String(idValue)) ?? null;
}

export interface Stats {
  count: number;
  numericFields: Record<string, { min: number; max: number; mean: number }>;
}

export async function stats(): Promise<Stats> {
  const rows = load();
  const numeric: Record<string, number[]> = {};
  for (const r of rows) {
    for (const [k, v] of Object.entries(r)) {
      if (typeof v === "number") {
        (numeric[k] = numeric[k] || []).push(v);
      }
    }
  }
  const numericFields: Record<string, any> = {};
  for (const [k, vals] of Object.entries(numeric)) {
    const min = Math.min(...vals);
    const max = Math.max(...vals);
    const mean = vals.reduce((a, b) => a + b, 0) / vals.length;
    numericFields[k] = { min, max, mean: Math.round(mean * 100) / 100 };
  }
  return { count: rows.length, numericFields };
}
