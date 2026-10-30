import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { createServer } from "vite";

let server, policy;
before(async () => {
  server = await createServer({
    server: { middlewareMode: true, hmr: false },
    appType: "custom",
  });
  policy = await server.ssrLoadModule("/src/conversations/ExecutionPolicy.tsx");
});
after(async () => {
  await server?.close();
});

test("legacy limits remain custom while new settings are automatic", () => {
  assert.equal(policy.executionMode({}), "auto");
  assert.equal(policy.executionMode({ max_calls: 12 }), "custom");
  assert.equal(
    policy.executionMode({ execution_mode: "auto", max_calls: 12 }),
    "auto",
  );
});
test("automatic mode does not ask users to predict a request count", () => {
  const html = renderToStaticMarkup(
    createElement(policy.ExecutionPolicyEditor, {
      value: { execution_mode: "auto", max_calls: 12 },
      onChange() {},
    }),
  );
  assert.match(html, /自动执行/);
  assert.doesNotMatch(html, /type="number"/);
  assert.match(html, /保存进度并暂停/);
});
test("continuation explains the granted resource and retained totals", () => {
  assert.match(
    policy.continuationMessage({ continuation: { additional_calls: 4 } }),
    /增加 4 次.*累计用量保留/,
  );
  assert.match(
    policy.continuationMessage({ continuation: { additional_seconds: 60 } }),
    /增加 1 分 0 秒.*累计耗时保留/,
  );
});
