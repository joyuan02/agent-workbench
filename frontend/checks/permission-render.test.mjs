import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { createServer } from "vite";

let server;
let PolicyForm;
let configuration;
before(async () => {
  server = await createServer({
    server: { middlewareMode: true, hmr: false },
    appType: "custom",
  });
  ({ PolicyForm } = await server.ssrLoadModule(
    "/src/permissions/PolicyForm.tsx",
  ));
  configuration = await server.ssrLoadModule(
    "/src/permissions/configuration.ts",
  );
});
after(async () => {
  await server?.close();
});

const config = {
  rules: {},
  skill_scope: "selected",
  skill_ids: [],
  channel_ids: [],
  conversation_ids: [],
  execution_id: null,
  expires_at: null,
  max_changes_per_task: 5,
  max_tool_calls_per_task: 30,
  protected: false,
};
function render(extra = {}) {
  return renderToStaticMarkup(
    createElement(PolicyForm, {
      policy: { agent_id: "test-agent", revision: 0, config, ...extra },
      agents: [],
      onSaved() {},
    }),
  );
}

for (const [name, extra] of [
  ["old endpoint", {}],
  [
    "previous sync endpoint",
    { agent_revision: 1, selected_capability_ids: ["calculate"] },
  ],
  [
    "null legacy metadata",
    { agent_revision: null, selected_capability_ids: null },
  ],
  ["unknown authority", { capability_authority: "another_contract" }],
  [
    "missing configuration",
    { capability_authority: "agent_config", config: undefined },
  ],
  [
    "partial old configuration",
    { capability_authority: "agent_config", config: { rules: null } },
  ],
]) {
  test(
    name + " renders a recovery notice instead of crashing or enabling save",
    () => {
      const html = render(extra);
      assert.match(html, /重启后台服务/);
      assert.match(html, /保存权限/);
      assert.match(html, /<fieldset[^>]*disabled/);
      assert.doesNotMatch(html, /class="capability-selector"/);
    },
  );
}

test("current management page contains no functional permission editor", () => {
  const html = render({ capability_authority: "agent_config" });
  assert.match(html, /创建智能体/);
  assert.match(html, /修改指令与 SOP/);
  assert.match(html, /功能在智能体页面设置/);
  assert.doesNotMatch(html, /<fieldset[^>]*disabled/);
  assert.doesNotMatch(html, /class="capability-selector"/);
  assert.doesNotMatch(html, /两处功能配置|同步到智能体配置/);
});

test("legacy capability arrays are ignored and stripped from management state", () => {
  for (const capability_ids of [null, "calculate", ["calculate"]]) {
    const mixed = { ...config, capability_ids };
    const normalized = configuration.readManagementConfig(mixed);
    assert.deepEqual(normalized, config);
    const html = render({
      capability_authority: "agent_config",
      config: mixed,
    });
    assert.doesNotMatch(html, /<fieldset[^>]*disabled/);
    assert.doesNotMatch(html, /class="capability-selector"/);
  }
});

test("frontend requires an explicit server contract before using the new authority", () => {
  for (const value of [undefined, null, {}, { capability_authority: null }]) {
    assert.equal(configuration.supportsAgentCapabilities(value), false);
  }
  assert.equal(
    configuration.supportsAgentCapabilities({
      capability_authority: "agent_config",
    }),
    true,
  );
});
