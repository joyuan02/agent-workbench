import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { after, before, test } from "node:test";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { createServer } from "vite";

let server;
let usage;
let StepDiagnostics;
let CallBreakdown;
before(async () => {
  server = await createServer({
    server: { middlewareMode: true, hmr: false },
    appType: "custom",
  });
  usage = await server.ssrLoadModule("/src/conversations/usage.ts");
  ({ StepDiagnostics } = await server.ssrLoadModule(
    "/src/conversations/StepDiagnostics.tsx",
  ));
  ({ CallBreakdown } = await server.ssrLoadModule(
    "/src/conversations/CallBreakdown.tsx",
  ));
});
after(async () => {
  await server?.close();
});

function attempt(report, extra = {}) {
  return {
    number: 1,
    status: "succeeded",
    error: null,
    started_at: 1,
    finished_at: 2,
    partial_response: "",
    usage: report,
    diagnostics: {},
    ...extra,
  };
}
function step(attempts) {
  return {
    key: "test-step",
    name: "测试智能体",
    member_id: "test-member",
    ordinal: 0,
    input_step_keys: [],
    instruction: "",
    attempts,
  };
}
function renderDiagnostics(attempts) {
  return renderToStaticMarkup(
    createElement(StepDiagnostics, { step: step(attempts) }),
  );
}
function renderBreakdown(attempts) {
  return renderToStaticMarkup(
    createElement(CallBreakdown, { steps: [step(attempts)] }),
  );
}

test("the three sanitized reports from the failing run render with their observed token totals", () => {
  const reports = JSON.parse(
    readFileSync(
      new URL("./fixtures/navigation-usage.json", import.meta.url),
      "utf8",
    ),
  );
  assert.equal(reports.length, 3);
  const expectedInput = reports.reduce(
    (sum, report) => sum + report.prompt_tokens,
    0,
  );
  const expectedOutput = reports.reduce(
    (sum, report) => sum + report.completion_tokens,
    0,
  );
  assert.equal(expectedInput, 24029);
  assert.equal(expectedOutput, 988);
  const parsed = reports.map((report) => usage.parseUsage(report));
  for (const [index, report] of reports.entries()) {
    assert.equal(parsed[index].counts.input_tokens, report.prompt_tokens);
    assert.equal(parsed[index].counts.output_tokens, report.completion_tokens);
    assert.equal(
      parsed[index].counts.cache_write_tokens,
      report.prompt_tokens_details.cache_write_tokens,
    );
    assert.equal(
      parsed[index].counts.reasoning_tokens,
      report.completion_tokens_details.reasoning_tokens,
    );
    const html = renderDiagnostics([attempt(report)]);
    assert.match(html, /prompt_tokens_details\.cache_write_tokens/);
    assert.match(html, /completion_tokens_details\.reasoning_tokens/);
    assert.doesNotMatch(
      html,
      /\[object Object\]|用量格式异常|明细格式异常|无效计数/,
    );
    const breakdown = renderBreakdown([attempt(report)]);
    assert.match(breakdown, new RegExp("输入：" + report.prompt_tokens));
    assert.match(breakdown, new RegExp("生成：" + report.completion_tokens));
  }
  const totals = usage.summarizeUsage(parsed);
  assert.equal(totals.input_tokens.sum, expectedInput);
  assert.equal(totals.output_tokens.sum, expectedOutput);
  assert.equal(totals.input_tokens.knownCalls, 3);
  assert.equal(totals.output_tokens.unknownCalls, 0);
  // The first request reports cache writes, but no cache reads. Keep that
  // distinction rather than claiming the observed cache-read sum is complete.
  assert.equal(parsed[0].counts.cached_tokens, null);
  assert.equal(totals.cached_tokens.knownCalls, 2);
  assert.equal(totals.cached_tokens.unknownCalls, 1);
  const attempts = reports.map((report, index) =>
    attempt(report, { number: index + 1 }),
  );
  assert.equal(
    (renderDiagnostics(attempts).match(/class="attempt-record"/g) ?? []).length,
    3,
  );
  const breakdown = renderBreakdown(attempts);
  assert.match(breakdown, new RegExp("输入：" + expectedInput));
  assert.match(breakdown, new RegExp("生成：" + expectedOutput));
  assert.doesNotMatch(breakdown, /部分已报告|输入：未知|生成：未知/);
});

test("three synthetic reports preserve the real nested tool-round shape without object children", () => {
  // Structurally equivalent fixtures only: these counts are synthetic and no
  // production database, private message or paid model request is used.
  const reports = [1, 2, 3].map((index) =>
    attempt(
      {
        prompt_tokens: index * 100,
        completion_tokens: index * 10,
        prompt_tokens_details: { cached_tokens: index },
        completion_tokens_details: { reasoning_tokens: index * 2 },
      },
      { number: index, status: index < 3 ? "tool_calls" : "succeeded" },
    ),
  );
  const html = renderDiagnostics(reports);
  assert.match(html, /prompt_tokens_details\.cached_tokens/);
  assert.match(html, /completion_tokens_details\.reasoning_tokens/);
  assert.equal((html.match(/class="attempt-record"/g) ?? []).length, 3);
  assert.doesNotMatch(html, /\[object Object\]/);
  const breakdown = renderBreakdown(reports);
  assert.match(breakdown, /输入：600/);
  assert.match(breakdown, /生成：60/);
  assert.match(breakdown, /工具轮次 2/);
});

for (const [input, output] of [
  ["prompt_tokens_details", "completion_tokens_details"],
  ["input_tokens_details", "output_tokens_details"],
]) {
  test(
    input + " and " + output + " normalize cached and reasoning subsets",
    () => {
      const parsed = usage.parseUsage({
        prompt_tokens: 100,
        completion_tokens: 20,
        [input]: { cached_tokens: 30, cache_write_tokens: 10 },
        [output]: { reasoning_tokens: 4 },
      });
      assert.deepEqual(parsed.counts, {
        input_tokens: 100,
        output_tokens: 20,
        cached_tokens: 30,
        cache_write_tokens: 10,
        reasoning_tokens: 4,
      });
      const totals = usage.summarizeUsage([parsed]);
      assert.equal(totals.input_tokens.sum, 100);
      assert.equal(totals.output_tokens.sum, 20);
      assert.equal(totals.cached_tokens.sum, 30);
      assert.match(
        renderDiagnostics([attempt({ [input]: {}, [output]: {} })]),
        /未报告明细/,
      );
    },
  );
}

test("canonical fields and details take precedence without adding aliases twice", () => {
  const parsed = usage.parseUsage({
    input_tokens: 0,
    prompt_tokens: 999,
    output_tokens: 20,
    completion_tokens: 999,
    input_tokens_details: { cached_tokens: 0, cache_write_tokens: 2 },
    prompt_tokens_details: { cached_tokens: 999, cache_write_tokens: 999 },
    output_tokens_details: { reasoning_tokens: 3 },
    completion_tokens_details: { reasoning_tokens: 999 },
    cached_tokens: 999,
    reasoning_tokens: 999,
    total_tokens: 20,
  });
  assert.deepEqual(parsed.counts, {
    input_tokens: 0,
    output_tokens: 20,
    cached_tokens: 0,
    cache_write_tokens: 2,
    reasoning_tokens: 3,
  });
  assert.equal(usage.summarizeUsage([parsed]).input_tokens.sum, 0);
  const unknown = usage.parseUsage({
    input_tokens: null,
    prompt_tokens: 999,
    output_tokens: "invalid",
    completion_tokens: 999,
    input_tokens_details: null,
    prompt_tokens_details: { cached_tokens: 999 },
  });
  assert.equal(unknown.counts.input_tokens, null);
  assert.equal(unknown.counts.output_tokens, null);
  assert.equal(unknown.counts.cached_tokens, null);
});

test("cache-read aliases and top-level fallbacks match the server accounting contract", () => {
  const parsed = usage.parseUsage({
    prompt_tokens: 100,
    prompt_tokens_details: { cache_read_tokens: 30 },
    cache_write_tokens: 20,
    reasoning_tokens: 4,
  });
  assert.deepEqual(parsed.counts, {
    input_tokens: 100,
    output_tokens: null,
    cached_tokens: 30,
    cache_write_tokens: 20,
    reasoning_tokens: 4,
  });
  assert.equal(
    usage.parseUsage({ cache_read_tokens: 5 }).counts.cached_tokens,
    5,
  );
});

test("zero, absent and partially reported usage retain different summaries", () => {
  const zero = attempt({ prompt_tokens: 0, completion_tokens: 0 });
  assert.match(renderBreakdown([zero]), /输入：0/);
  assert.match(renderBreakdown([zero]), /生成：0/);
  assert.doesNotMatch(renderBreakdown([zero]), /部分已报告/);
  const missing = attempt(undefined, { diagnostics: undefined });
  assert.match(renderBreakdown([missing]), /输入：未知/);
  assert.match(renderBreakdown([missing]), /未报告 1 次/);
  assert.match(renderBreakdown([zero, missing]), /输入：0（部分已报告）/);
  assert.match(renderDiagnostics([missing]), /未报告/);
});

test("malformed historic roots, details and count values degrade locally", () => {
  for (const value of [undefined, null, {}, [], "text", true, 123]) {
    const parsed = usage.parseUsage(value);
    assert.equal(parsed.counts.input_tokens, null);
    assert.doesNotThrow(() =>
      renderDiagnostics([attempt(value, { diagnostics: value })]),
    );
    assert.match(
      renderBreakdown([attempt(value, { diagnostics: value })]),
      /输入：未知/,
    );
  }
  for (const value of [null, [], "bad", 3, false, { cached_tokens: {} }]) {
    const report = { prompt_tokens_details: value };
    assert.equal(usage.parseUsage(report).counts.cached_tokens, null);
    assert.doesNotThrow(() => renderDiagnostics([attempt(report)]));
  }
  for (const value of [
    -1,
    1.5,
    NaN,
    Infinity,
    true,
    "20",
    {},
    [],
    Number.MAX_SAFE_INTEGER + 1,
  ]) {
    const parsed = usage.parseUsage({
      input_tokens: value,
      output_tokens: value,
    });
    assert.equal(parsed.counts.input_tokens, null);
    assert.equal(parsed.counts.output_tokens, null);
    assert.match(
      renderBreakdown([attempt({ input_tokens: value })]),
      /输入：未知/,
    );
  }
});

test("safe field text never turns nested values or diagnostic strings into markup", () => {
  const report = {
    input_tokens: "UNTRUSTED-COUNT",
    input_tokens_details: { cached_tokens: { nested: 3 } },
    "<img src=x onerror=alert(1)>": "UNRECOGNIZED-VALUE",
  };
  const html = renderDiagnostics([
    attempt(report, {
      diagnostics: {
        nested: { key: "value" },
        message: "<img src=x onerror=alert(1)>",
      },
    }),
  ]);
  assert.match(html, /无效计数/);
  assert.match(html, /结构化诊断字段/);
  assert.match(html, /&lt;img/);
  assert.doesNotMatch(
    html,
    /<img|UNTRUSTED-COUNT|UNRECOGNIZED-VALUE|\[object Object\]/,
  );
});

test("malformed diagnostics do not fabricate codes or timing while zero seconds remains valid", () => {
  for (const value of [null, undefined, [], "bad", 0, true]) {
    const parsed = usage.parseDiagnostics(value);
    assert.equal(parsed.errorCode, "");
    assert.equal(parsed.elapsedSeconds, null);
    assert.doesNotThrow(() =>
      renderBreakdown([attempt({}, { diagnostics: value })]),
    );
  }
  const parsed = usage.parseDiagnostics({
    error_code: { code: "provider_timeout" },
    first_data_seconds: 0,
    first_content_seconds: -1,
    elapsed_seconds: Infinity,
  });
  assert.equal(parsed.errorCode, "");
  assert.equal(parsed.firstDataSeconds, 0);
  assert.equal(parsed.firstContentSeconds, null);
  assert.equal(parsed.elapsedSeconds, null);
  assert.match(
    renderBreakdown([attempt({}, { diagnostics: { first_data_seconds: 0 } })]),
    /首响应 0秒/,
  );
});

test("unrepresentable sums remain unknown rather than silently rounding token totals", () => {
  const parsed = [Number.MAX_SAFE_INTEGER, 1].map((input_tokens) =>
    usage.parseUsage({ input_tokens }),
  );
  const total = usage.summarizeUsage(parsed).input_tokens;
  assert.equal(total.sum, null);
  assert.equal(total.knownCalls, 2);
  assert.equal(total.overflow, true);
  assert.match(
    renderBreakdown(
      parsed.map((report) =>
        attempt({ input_tokens: report.counts.input_tokens }),
      ),
    ),
    /超出可精确汇总范围/,
  );
});
