import { z } from "zod";
import { readFileSync } from "fs";
import { fileURLToPath } from "url";
import { dirname, join } from "path";

const __dirname = dirname(fileURLToPath(import.meta.url));
const DATA_PATH = join(__dirname, "..", "data", "dataset.json");

export const WeatherRecordSchema = z.object({
  id: z.string(),
  timestamp: z.string(),
  city: z.string(),
  latitude: z.number(),
  longitude: z.number(),
  temperature_celsius: z.number().min(-60).max(60),
  feels_like_celsius: z.number().min(-70).max(70),
  humidity_percent: z.number().int().min(0).max(100),
  wind_speed_kmh: z.number().min(0),
  wind_direction: z.string(),
  condition: z.string(),
  precipitation_mm: z.number().min(0),
  cloud_cover_percent: z.number().int().min(0).max(100),
  visibility_km: z.number().min(0),
  pressure_hpa: z.number(),
  uv_index: z.number().int().min(0).max(11),
});

export const DatasetSchema = z.array(WeatherRecordSchema);
export type WeatherRecord = z.infer<typeof WeatherRecordSchema>;

export function loadAndValidate(): { valid: WeatherRecord[]; errors: z.ZodError[] } {
  const raw = JSON.parse(readFileSync(DATA_PATH, "utf-8"));
  const valid: WeatherRecord[] = [];
  const errors: z.ZodError[] = [];
  for (const item of raw) {
    const result = WeatherRecordSchema.safeParse(item);
    if (result.success) {
      valid.push(result.data);
    } else {
      errors.push(result.error);
    }
  }
  return { valid, errors };
}

export function validateRecord(record: unknown): record is WeatherRecord {
  return WeatherRecordSchema.safeParse(record).success;
}
