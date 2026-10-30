import { defineConfig } from "@playwright/test";
import { existsSync } from "node:fs";
import { resolve } from "node:path";

const edge = "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe";
const resultsRoot = process.env.WORKBENCH_E2E_DATA ?? "../.runtime";
export default defineConfig({
  testDir: "./tests",
  fullyParallel: false,
  workers: 1,
  timeout: 30000,
  expect: { timeout: 12000 },
  reporter: [
    ["list"],
    ["json", { outputFile: resolve(resultsRoot, "browser-results.json") }],
  ],
  outputDir: resolve(resultsRoot, "browser-results"),
  use: {
    baseURL: process.env.WORKBENCH_E2E_URL ?? "http://127.0.0.1:8001",
    headless: true,
    viewport: { width: 1440, height: 1000 },
    trace: "retain-on-failure",
    launchOptions: process.env.WORKBENCH_BROWSER_EXECUTABLE
      ? { executablePath: process.env.WORKBENCH_BROWSER_EXECUTABLE }
      : existsSync(edge)
        ? { executablePath: edge }
        : {},
  },
});
