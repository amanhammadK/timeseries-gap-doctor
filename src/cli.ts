#!/usr/bin/env node
import * as core from "./core.js";

const [, , command, ...rest] = process.argv;

function parseArg(a: string): any {
  try {
    return JSON.parse(a);
  } catch {
    return a;
  }
}

const BASE_FUNCTIONS = new Set([
  "query", "getRecord", "stats", "aggregate", "timeSeries", "movingAverage",
  "detectAnomalies", "textSearch", "histogramData", "correlation", "processItem",
]);

async function main() {
  if (!command || command === "help" || command === "--help") {
    const available = Object.keys(core)
      .filter((k) => typeof (core as any)[k] === "function")
      .filter((k) => !BASE_FUNCTIONS.has(k));
    console.log(
      JSON.stringify(
        {
          tool: "ANALYTICS_CLI",
          usage: "node src/cli.ts <command> [jsonArg1, jsonArg2, ...]",
          example: 'node src/cli.ts volatilityAnalysis "AAPL"',
          commands: available,
        },
        null,
        2
      )
    );
    process.exit(0);
  }
  const fn = (core as any)[command];
  if (typeof fn !== "function") {
    const available = Object.keys(core)
      .filter((k) => typeof (core as any)[k] === "function")
      .filter((k) => !BASE_FUNCTIONS.has(k));
    console.log(
      JSON.stringify(
        { error: `Unknown analytics command "${command}"`, available },
        null,
        2
      )
    );
    process.exit(1);
  }
  const args = rest.map(parseArg);
  const result = await fn(...args);
  console.log(JSON.stringify(result, null, 2));
}

main().catch((e) => {
  console.error(e);
  process.exit(1);
});
