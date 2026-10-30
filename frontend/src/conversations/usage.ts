/** Unvalidated wire data is parsed here before it reaches a React child or a sum. */
export type UsageReport = Record<string, unknown>;
export type DetailField = { path: string; text: string };
export type UsageMetric =
  | "input_tokens"
  | "output_tokens"
  | "cached_tokens"
  | "cache_write_tokens"
  | "reasoning_tokens";
export type ParsedUsage = {
  counts: Record<UsageMetric, number | null>;
  details: DetailField[];
};
export type UsageTotal = {
  sum: number | null;
  knownCalls: number;
  unknownCalls: number;
  overflow: boolean;
};

const metrics: UsageMetric[] = [
  "input_tokens",
  "output_tokens",
  "cached_tokens",
  "cache_write_tokens",
  "reasoning_tokens",
];
const countFields = new Set([
  ...metrics,
  "total_tokens",
  "prompt_tokens",
  "completion_tokens",
  "cache_read_tokens",
]);
const detailFields = new Set([
  "input_tokens_details",
  "prompt_tokens_details",
  "output_tokens_details",
  "completion_tokens_details",
]);
const nestedCountFields = new Set([
  "cached_tokens",
  "cache_read_tokens",
  "cache_write_tokens",
  "reasoning_tokens",
]);

function isRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function record(value: unknown): Record<string, unknown> | null {
  return isRecord(value) ? value : null;
}

function field(
  data: Record<string, unknown> | null,
  key: string,
  fallback?: unknown,
): unknown {
  return data && Object.prototype.hasOwnProperty.call(data, key)
    ? data[key]
    : fallback;
}

function count(value: unknown): number | null {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0
    ? value
    : null;
}

function countText(value: unknown): string {
  const number = count(value);
  return number !== null
    ? String(number)
    : value === null || value === undefined
      ? "未报告"
      : "无效计数";
}

function usageDetails(value: unknown, data: UsageReport | null): DetailField[] {
  if (!data)
    return [
      {
        path: "usage",
        text: value === null || value === undefined ? "未报告" : "用量格式异常",
      },
    ];
  if (!Object.keys(data).length) return [{ path: "usage", text: "未报告" }];
  return Object.entries(data).flatMap(([path, value]): DetailField[] => {
    if (countFields.has(path)) return [{ path, text: countText(value) }];
    if (!detailFields.has(path)) return [{ path, text: "未识别用量字段" }];
    const details = record(value);
    if (!details)
      return [
        {
          path,
          text:
            value === null || value === undefined
              ? "未报告明细"
              : "明细格式异常",
        },
      ];
    if (!Object.keys(details).length) return [{ path, text: "未报告明细" }];
    return Object.entries(details).map(([key, detail]) => ({
      path: path + "." + key,
      text: nestedCountFields.has(key) ? countText(detail) : "未识别用量字段",
    }));
  });
}

export function parseUsage(value: unknown): ParsedUsage {
  const data = record(value);
  // Match the server's precedence: a present canonical field, even null or
  // malformed, does not silently fall back to a conflicting alias.
  const inputs = record(
    field(data, "input_tokens_details", field(data, "prompt_tokens_details")),
  );
  const outputs = record(
    field(
      data,
      "output_tokens_details",
      field(data, "completion_tokens_details"),
    ),
  );
  return {
    counts: {
      input_tokens: count(
        field(data, "input_tokens", field(data, "prompt_tokens")),
      ),
      output_tokens: count(
        field(data, "output_tokens", field(data, "completion_tokens")),
      ),
      cached_tokens: count(
        field(
          inputs,
          "cached_tokens",
          field(
            inputs,
            "cache_read_tokens",
            field(data, "cached_tokens", field(data, "cache_read_tokens")),
          ),
        ),
      ),
      cache_write_tokens: count(
        field(inputs, "cache_write_tokens", field(data, "cache_write_tokens")),
      ),
      reasoning_tokens: count(
        field(outputs, "reasoning_tokens", field(data, "reasoning_tokens")),
      ),
    },
    details: usageDetails(value, data),
  };
}

export function summarizeUsage(
  reports: ParsedUsage[],
): Record<UsageMetric, UsageTotal> {
  const summarize = (metric: UsageMetric): UsageTotal => {
    const known = reports
      .map((report) => report.counts[metric])
      .filter((value): value is number => value !== null);
    const sum = known.reduce((total, value) => total + value, 0);
    const overflow = !Number.isSafeInteger(sum);
    return {
      sum: known.length && !overflow ? sum : null,
      knownCalls: known.length,
      unknownCalls: reports.length - known.length,
      overflow,
    };
  };
  return {
    input_tokens: summarize("input_tokens"),
    output_tokens: summarize("output_tokens"),
    cached_tokens: summarize("cached_tokens"),
    cache_write_tokens: summarize("cache_write_tokens"),
    reasoning_tokens: summarize("reasoning_tokens"),
  };
}

function diagnosticText(value: unknown): string {
  if (typeof value === "string" || typeof value === "boolean")
    return String(value);
  if (typeof value === "number")
    return Number.isFinite(value) ? String(value) : "诊断格式异常";
  return Array.isArray(value) ? "列表诊断字段" : "结构化诊断字段";
}

export function parseDiagnostics(value: unknown) {
  const data = record(value);
  const seconds = (key: string): number | null => {
    const candidate = field(data, key);
    return typeof candidate === "number" &&
      Number.isFinite(candidate) &&
      candidate >= 0
      ? candidate
      : null;
  };
  const code = field(data, "error_code");
  return {
    errorCode: typeof code === "string" ? code : "",
    details: data
      ? Object.entries(data)
          .filter(
            ([, item]) => item !== null && item !== undefined && item !== "",
          )
          .map(([path, item]) => ({ path, text: diagnosticText(item) }))
      : value === null || value === undefined
        ? []
        : [{ path: "diagnostics", text: "诊断格式异常" }],
    firstDataSeconds: seconds("first_data_seconds"),
    firstContentSeconds: seconds("first_content_seconds"),
    elapsedSeconds: seconds("elapsed_seconds"),
  };
}
