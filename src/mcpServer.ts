import { Server } from "@modelcontextprotocol/sdk/server/index.js";
import {
  ListToolsRequestSchema, CallToolRequestSchema,
  type ListToolsResult, type CallToolResult,
} from "@modelcontextprotocol/sdk/types.js";
import {
  query, getRecord, stats,
  forecastAccuracy, seasonalPatterns, extremeEventFrequency,
  climateTrends, locationComparison, processItem,
} from "./core.js";

export const server = new Server(
  { name: "weather-forecast-dataset", version: "2.0.0" },
  { capabilities: { tools: {} } }
);

const text = (r: any): CallToolResult => ({ content: [{ type: "text", text: JSON.stringify(r, null, 2) }] });
const call = async (fn: () => Promise<any>): Promise<CallToolResult> => text(await fn());

server.setRequestHandler(ListToolsRequestSchema, async (): Promise<ListToolsResult> => ({
  tools: [
    {
      name: "query_dataset",
      description: "Filter weather observation records by field equality and paginate",
      inputSchema: {
        type: "object",
        properties: {
          filters: { type: "object", description: "e.g. { city: \"Chicago\" }" },
          limit: { type: "number", default: 25 },
          offset: { type: "number", default: 0 },
        },
      },
    },
    {
      name: "get_record",
      description: "Fetch a single record by id field",
      inputSchema: {
        type: "object",
        properties: { idValue: { type: "string" }, idField: { type: "string", default: "id" } },
        required: ["idValue"],
      },
    },
    {
      name: "get_stats",
      description: "Summary statistics for numeric and categorical fields",
      inputSchema: { type: "object", properties: { fields: { type: "array", items: { type: "string" } } } },
    },
    {
      name: "forecast_accuracy",
      description: "Evaluate persistence and monthly-climatology forecasts: MAE, RMSE, bias, skill score",
      inputSchema: { type: "object", properties: {} },
    },
    {
      name: "seasonal_patterns",
      description: "Monthly and diurnal seasonal patterns, amplitude, seasonality index per city",
      inputSchema: { type: "object", properties: {} },
    },
    {
      name: "extreme_event_frequency",
      description: "Frequency of heat waves, cold snaps, wind storms, and heavy precipitation by city and month",
      inputSchema: { type: "object", properties: {} },
    },
    {
      name: "climate_trends",
      description: "Linear warming/cooling trends per city and season with R2 and t-statistic",
      inputSchema: { type: "object", properties: {} },
    },
    {
      name: "location_comparison",
      description: "Per-city climate profiles, climate classification, and condition distribution",
      inputSchema: { type: "object", properties: {} },
    },
    {
      name: "process_item",
      description: "Generic dispatcher: params.action = forecast_accuracy|seasonal_patterns|extreme_events|climate_trends|location_comparison|query|stats",
      inputSchema: {
        type: "object",
        properties: { input: { type: "string" }, params: { type: "object" } },
      },
    },
  ],
}));

server.setRequestHandler(CallToolRequestSchema, async (request): Promise<CallToolResult> => {
  const { name, arguments: args } = request.params;
  switch (name) {
    case "query_dataset":
      return call(() => query((args?.filters as any) || {}, (args?.limit as number) || 25, (args?.offset as number) || 0));
    case "get_record":
      return call(() => getRecord(args?.idValue as string, (args?.idField as string) || "id"));
    case "get_stats":
      return call(() => stats(args?.fields as string[]));
    case "forecast_accuracy":
      return call(() => forecastAccuracy());
    case "seasonal_patterns":
      return call(() => seasonalPatterns());
    case "extreme_event_frequency":
      return call(() => extremeEventFrequency());
    case "climate_trends":
      return call(() => climateTrends());
    case "location_comparison":
      return call(() => locationComparison());
    case "process_item":
      return call(() => processItem((args?.input as string) || "", (args?.params as any) || {}));
    default:
      throw new Error("Unknown tool");
  }
});