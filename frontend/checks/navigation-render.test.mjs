import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { createServer } from "vite";

let server;
let domain;
let NavigationCards;
let NavigationContext;
const run = "11111111-1111-4111-8111-111111111111";
const id = "22222222-2222-4222-8222-222222222222";
const message = "33333333-3333-4333-8333-333333333333";
const card = {
  id: "destination",
  title: "工作区",
  description: "打开对应位置",
};
const operation = {
  id,
  run_id: run,
  capability_id: "platform_navigate",
  status: "applied",
  navigation_cards: [card],
};

before(async () => {
  server = await createServer({
    server: { middlewareMode: true, hmr: false },
    appType: "custom",
  });
  domain = await server.ssrLoadModule("/src/framework/operationData.ts");
  ({ NavigationCards } = await server.ssrLoadModule(
    "/src/framework/NavigationCards.tsx",
  ));
  ({ NavigationContext } = await server.ssrLoadModule(
    "/src/framework/NavigationContext.tsx",
  ));
});
after(async () => server?.close());

test("legacy records remain unbound rather than being assigned to a guessed reply", () => {
  const result = domain.readCapabilityOperations([operation, operation], run);
  assert.equal(result.operations.length, 1);
  assert.equal(result.operations[0].message_id, null);
  assert.equal(result.operations[0].attempt_id, null);
});

test("additive provenance survives and cross-run or malformed identities are rejected locally", () => {
  const result = domain.readCapabilityOperations(
    [
      { ...operation, message_id: message, attempt_id: id, step_id: run },
      { ...operation, id: message, run_id: id },
      { ...operation, id: run, message_id: "not-a-message" },
      null,
    ],
    run,
  );
  assert.equal(result.operations.length, 1);
  assert.equal(result.operations[0].message_id, message);
  assert.equal(result.invalidCount, 3);
});

test("only applied navigation operations qualify, even with forged card payloads", () => {
  for (const extra of [{ status: "denied" }, { capability_id: "calculate" }]) {
    const value = domain.readCapabilityOperations(
      [{ ...operation, ...extra }],
      run,
    ).operations[0];
    assert.equal(domain.isNavigationOperation(value), false);
  }
});

test("card schema rejects injected URLs, multiple destinations and malformed values", () => {
  for (const value of [
    null,
    {},
    [],
    [card, card],
    [{ ...card, href: "javascript:alert(1)" }],
    [{ ...card, title: {} }],
  ]) {
    assert.equal(domain.readNavigationCards(value), null);
  }
  assert.deepEqual(domain.readNavigationCards([card]), [card]);
});

test("malformed response containers fail with a safe local message", () => {
  for (const value of [null, {}, "private-data"]) {
    assert.throws(
      () => domain.readCapabilityOperations(value, run),
      /功能调用数据格式无效/,
    );
  }
});

test("navigation renders a button without accepting any URL from the model or result", () => {
  const html = renderToStaticMarkup(
    createElement(
      NavigationContext.Provider,
      { value: { navigate() {}, revision: 0 } },
      createElement(NavigationCards, { operationId: id, cards: [card] }),
    ),
  );
  assert.match(html, /<button/);
  assert.match(html, /工作区/);
  assert.doesNotMatch(html, /href=/);
  const invalid = renderToStaticMarkup(
    createElement(NavigationCards, {
      operationId: id,
      cards: [{ ...card, href: "https://example.com" }],
    }),
  );
  assert.equal(invalid, "");
});
