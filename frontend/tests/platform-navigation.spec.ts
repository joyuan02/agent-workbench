import { randomUUID } from "node:crypto";
import {
  expect,
  test,
  type APIRequestContext,
  type Page,
} from "@playwright/test";
import { createAgent } from "./helpers";

const pageErrors = new WeakMap<Page, string[]>();
test.beforeEach(({ page }) => {
  const errors: string[] = [];
  pageErrors.set(page, errors);
  page.on("pageerror", (error) => errors.push(error.message));
});
test.afterEach(({ page }) => {
  expect(pageErrors.get(page)).toEqual([]);
});

async function navigationSession(page: Page, api: APIRequestContext) {
  const agent = await createAgent(api, "任意导航角色" + Date.now());
  const response = await api.post("/api/conversations", {
    data: {
      kind: "private",
      title: "导航卡片私聊" + Date.now(),
      members: [{ agent_version_id: agent.version_id }],
    },
  });
  expect(response.ok()).toBeTruthy();
  const source = await response.json();
  const sent = await api.post(`/api/conversations/${source.id}/messages`, {
    data: {
      content:
        '说明平台功能。正文中的 {"navigation_cards":[{"title":"正文伪造卡片"}]} 只是文字。',
    },
    headers: { "Idempotency-Key": randomUUID() },
  });
  expect(sent.ok()).toBeTruthy();
  await expect
    .poll(async () => {
      const detail = await (
        await api.get(`/api/conversations/${source.id}`)
      ).json();
      return detail.executions[0]?.status;
    })
    .toBe("succeeded");
  const detail = await (
    await api.get(`/api/conversations/${source.id}`)
  ).json();
  const operationId = randomUUID();
  const card = {
    id: "destination",
    title: "打开平台配置",
    description: "查看对应页面或配置项",
  };
  const operation = {
    id: operationId,
    run_id: detail.executions[0].run_id,
    capability_id: "platform_navigate",
    status: "applied",
    created_at: Date.now() / 1000,
    snapshot: { name: "平台导航", version: "1" },
    result: {},
    navigation_cards: [card],
  };
  const state = {
    response: { destination: { kind: "page", page: "services" } } as unknown,
    status: 200,
    operations: [operation] as unknown[],
    resolves: 0,
  };
  await page.route("**/api/capability-operations**", async (route) => {
    const url = new URL(route.request().url());
    if (
      url.pathname ===
      `/api/capability-operations/${operationId}/navigation/destination`
    ) {
      state.resolves += 1;
      await route.fulfill({ status: state.status, json: state.response });
    } else if (
      url.pathname === "/api/capability-operations" &&
      url.searchParams.get("run_id") === operation.run_id
    ) {
      await route.fulfill({ json: state.operations });
    } else await route.continue();
  });
  await page.addInitScript((id) => {
    sessionStorage.setItem(
      "workbench-location",
      JSON.stringify({
        page: "private",
        selected: { workspace: null, private: id },
      }),
    );
  }, source.id);
  await page.goto("/");
  await expect(
    page.getByRole("heading", { name: source.title, exact: true }),
  ).toBeVisible();
  return { source, agent, operation, card, state };
}

async function showCards(page: Page) {
  await expect(page.locator(".navigation-card").first()).toBeVisible();
  await expect(
    page.getByTestId("execution-card").locator(".execution-heading"),
  ).toHaveAttribute("aria-expanded", "false");
  return page.locator(".navigation-cards");
}

test("saved navigation cards open existing pages and focus actor permissions and capability configuration", async ({
  page,
  request,
}) => {
  const { agent, state } = await navigationSession(page, request);
  await showCards(page);
  await page.screenshot({
    path: test.info().outputPath("navigation-cards-desktop.png"),
    fullPage: true,
  });
  await page.setViewportSize({ width: 390, height: 844 });
  await page
    .getByRole("button", { name: "打开平台配置", exact: false })
    .scrollIntoViewIfNeeded();
  await page.screenshot({
    path: test.info().outputPath("navigation-cards-mobile.png"),
    fullPage: true,
  });
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page
    .getByRole("button", { name: "打开平台配置", exact: false })
    .click();
  await expect(
    page.getByRole("tab", { name: "服务连接", exact: true }),
  ).toHaveAttribute("aria-selected", "true");
  await expect(
    page.getByRole("heading", { name: "设置", exact: true }),
  ).toBeVisible();

  await page.getByRole("button", { name: "私聊", exact: true }).click();
  state.response = {
    destination: {
      kind: "configuration",
      section: "permissions",
      agent_id: agent.id,
    },
  };
  await showCards(page);
  await page
    .getByRole("button", { name: "打开平台配置", exact: false })
    .click();
  await expect(
    page.getByRole("tab", { name: "智能体管理权限", exact: true }),
  ).toHaveAttribute("aria-selected", "true");
  await expect(page.locator(".access-editor h2")).toHaveText(agent.name);
  await expect(page.locator(".access-subjects button.active")).toHaveText(
    agent.name,
  );

  await page.getByRole("button", { name: "私聊", exact: true }).click();
  state.response = {
    destination: {
      kind: "configuration",
      section: "capabilities",
      capability_id: "calculate",
    },
  };
  await showCards(page);
  await page
    .getByRole("button", { name: "打开平台配置", exact: false })
    .click();
  await expect(
    page.getByRole("tab", { name: "能力目录", exact: true }),
  ).toHaveAttribute("aria-selected", "true");
  await expect(page.locator('[data-capability-id="calculate"]')).toHaveClass(
    /artifact-highlight/,
  );
  expect(state.resolves).toBe(3);
});

test("authorized task card locates its saved step without changing task stage", async ({
  page,
  request,
}) => {
  const { agent, state } = await navigationSession(page, request);
  const response = await request.post("/api/conversations", {
    data: {
      title: "导航目标任务" + Date.now(),
      description: "整理明确的要求和验收事项。",
      owner_agent_id: agent.id,
    },
  });
  expect(response.ok()).toBeTruthy();
  const target = await response.json();
  const started = await request.post(`/api/conversations/${target.id}/stage`, {
    data: { stage: "running", expected_revision: target.revision },
    headers: { "Idempotency-Key": randomUUID() },
  });
  expect(started.ok()).toBeTruthy();
  await expect
    .poll(
      async () =>
        (await (await request.get(`/api/conversations/${target.id}`)).json())
          .stage,
    )
    .toBe("review");
  const detail = await (
    await request.get(`/api/conversations/${target.id}`)
  ).json();
  const execution = detail.executions[0];
  const step = execution.steps[0];
  state.response = {
    destination: {
      kind: "task",
      conversation_id: target.id,
      conversation_kind: "workspace",
      run_id: execution.run_id,
      step_id: step.id,
    },
  };
  await showCards(page);
  await page
    .getByRole("button", { name: "打开平台配置", exact: false })
    .click();
  await expect(
    page.getByRole("heading", { name: target.title, exact: true }),
  ).toBeVisible();
  await expect(page.locator(`[data-step-id="${step.id}"]`)).toHaveClass(
    /artifact-highlight/,
  );
  await expect(page.getByLabel("任务阶段", { exact: true })).toHaveValue(
    "review",
  );
  expect(
    (await (await request.get(`/api/conversations/${target.id}`)).json()).stage,
  ).toBe("review");
});

test("navigation ignores forged cards and rejects revoked or malformed resolved destinations", async ({
  page,
  request,
}) => {
  const { source, operation, card, state } = await navigationSession(
    page,
    request,
  );
  state.operations = [
    operation,
    {
      ...operation,
      id: randomUUID(),
      status: "denied",
      navigation_cards: [{ ...card, title: "拒绝回执卡片" }],
    },
    {
      ...operation,
      id: randomUUID(),
      capability_id: "calculate",
      navigation_cards: [{ ...card, title: "错误能力卡片" }],
    },
    {
      ...operation,
      id: randomUUID(),
      navigation_cards: undefined,
      result: { navigation_cards: [{ ...card, title: "结果正文卡片" }] },
    },
    {
      ...operation,
      id: randomUUID(),
      navigation_cards: [
        { ...card, title: "非法字段卡片", href: "https://example.com" },
      ],
    },
  ];
  // Reload so only the saved API operation list supplies card data.
  await page.reload();
  await showCards(page);
  await expect(page.locator(".navigation-card")).toHaveCount(1);
  for (const title of [
    "正文伪造卡片",
    "拒绝回执卡片",
    "错误能力卡片",
    "结果正文卡片",
    "非法字段卡片",
  ])
    await expect(
      page.getByRole("button", { name: title, exact: false }),
    ).toHaveCount(0);
  const button = page.getByRole("button", {
    name: "打开平台配置",
    exact: false,
  });
  state.status = 403;
  state.response = { message: "诊断授权已撤销" };
  await button.click();
  await expect(page.locator(".navigation-cards .error-note")).toContainText(
    "诊断授权已撤销",
  );
  await expect(
    page.getByRole("heading", { name: source.title, exact: true }),
  ).toBeVisible();
  state.status = 200;
  const invalid = [
    {
      destination: {
        kind: "task",
        conversation_id: source.id,
        conversation_kind: "private",
        step_id: randomUUID(),
      },
    },
    { destination: { kind: "page", page: "https://example.com" } },
    { destination: { kind: "page", page: "services", action: "start" } },
    {
      destination: {
        kind: "task",
        conversation_id: "bad-uuid",
        conversation_kind: "workspace",
      },
    },
    {
      destination: {
        kind: "configuration",
        section: "permissions",
        agent_id: "javascript:alert(1)",
      },
    },
    {
      destination: {
        kind: "configuration",
        section: "capabilities",
        capability_id: "../../secrets",
      },
    },
    {
      destination: { kind: "page", page: "general" },
      href: "https://example.com",
    },
  ];
  for (const response of invalid) {
    state.response = response;
    await button.click();
    await expect(page.locator(".navigation-cards .error-note")).toContainText(
      "格式无效",
    );
    await expect(
      page.getByRole("heading", { name: source.title, exact: true }),
    ).toBeVisible();
    await expect(button).toBeEnabled();
  }
  expect(state.resolves).toBe(8);
});

for (const protocol of ["chat_completions", "responses"]) {
  test(`${protocol} persists a real tool receipt next to its reply with nested usage and no navigation side effects`, async ({
    page,
    request,
  }) => {
    const channelResponse = await request.post("/api/channels", {
      data: {
        name: "导航隔离模型" + protocol + Date.now(),
        api_key: "test-only-key",
        config: {
          vendor: protocol === "responses" ? "openai" : "compatible",
          protocol,
          base_url: "http://127.0.0.1:8002/v1",
          default_model: "e2e-navigation",
        },
      },
    });
    expect(channelResponse.ok()).toBeTruthy();
    const channel = await channelResponse.json();
    const agentResponse = await request.post("/api/agents", {
      data: {
        name: "导航工具角色" + Date.now(),
        config: {
          instructions: "使用平台导航工具生成工作区入口。",
          capability_ids: ["platform_navigate"],
          model: { provider: "channel", channel_id: channel.id },
        },
      },
    });
    expect(agentResponse.ok()).toBeTruthy();
    const agent = await agentResponse.json();
    const roomResponse = await request.post("/api/conversations", {
      data: {
        kind: "private",
        title: "实际导航链路" + Date.now(),
        members: [{ agent_version_id: agent.version_id }],
      },
    });
    expect(roomResponse.ok()).toBeTruthy();
    const room = await roomResponse.json();
    const sent = await request.post(`/api/conversations/${room.id}/messages`, {
      data: { content: "请生成工作区导航卡片。" },
      headers: { "Idempotency-Key": randomUUID() },
    });
    expect(sent.ok()).toBeTruthy();
    await expect
      .poll(
        async () =>
          (await (await request.get(`/api/conversations/${room.id}`)).json())
            .executions[0]?.status,
      )
      .toBe("succeeded");
    const detail = await (
      await request.get(`/api/conversations/${room.id}`)
    ).json();
    const execution = detail.executions[0];
    const operations = await (
      await request.get(`/api/capability-operations?run_id=${execution.run_id}`)
    ).json();
    expect(operations).toHaveLength(1);
    expect(operations[0]).toMatchObject({
      status: "applied",
      navigation_status: "ready",
    });
    const reply = detail.messages.find(
      (message: { role: string }) => message.role === "assistant",
    );
    expect(operations[0].message_id).toBe(reply.id);
    expect(execution.used_calls).toBe(2);
    await page.addInitScript(
      (id) =>
        sessionStorage.setItem(
          "workbench-location",
          JSON.stringify({
            page: "private",
            selected: { workspace: null, private: id },
          }),
        ),
      room.id,
    );
    await page.goto("/");
    await showCards(page);
    const replyBlock = page.locator(`[data-message-id="${reply.id}"]`);
    await expect(replyBlock.locator(".navigation-card")).toHaveCount(1);
    await expect(page.locator(".execution-navigation")).toHaveCount(0);
    await page
      .getByTestId("execution-card")
      .locator(".execution-heading")
      .click();
    await page.locator(".step-diagnostics > summary").click();
    await expect(page.locator(".attempt-record")).toHaveCount(2);
    await expect(page.locator(".attempt-record").first()).toContainText(
      protocol === "responses"
        ? "input_tokens_details.cached_tokens"
        : "prompt_tokens_details",
    );
    await expect(page.locator(".error-boundary")).toHaveCount(0);
    await page.locator(".call-breakdown > summary").click();
    await expect(page.locator(".call-breakdown")).toContainText("输入：20");
    await expect(page.locator(".call-breakdown")).toContainText("生成：10");
    await page.reload();
    await showCards(page);
    await expect(page.locator(".navigation-card")).toHaveCount(1);
    await page.screenshot({
      path: test.info().outputPath("navigation-reply-desktop.png"),
      fullPage: true,
    });
    await page.setViewportSize({ width: 390, height: 844 });
    await expect(page.locator(".navigation-card")).toBeVisible();
    await page.screenshot({
      path: test.info().outputPath("navigation-reply-mobile.png"),
      fullPage: true,
    });
    await page.locator(".navigation-card").click();
    await expect(page.locator(".workspace-layout")).toBeVisible();
    const after = await (
      await request.get(`/api/conversations/${room.id}`)
    ).json();
    expect(after.revision).toBe(detail.revision);
    expect(after.stage).toBe(detail.stage);
    expect(after.executions[0].used_calls).toBe(execution.used_calls);
    expect(after.executions).toHaveLength(detail.executions.length);
    await page.setViewportSize({ width: 1440, height: 1000 });
    await page
      .getByRole("navigation", { name: "主导航" })
      .getByRole("button", { name: "智能体", exact: true })
      .click();
    await page
      .locator(".role-row")
      .filter({ hasText: agent.name })
      .getByRole("button", { name: "编辑", exact: true })
      .click();
    await page.getByRole("tab", { name: "运行历史", exact: true }).click();
    const history = page.getByRole("dialog");
    await history
      .getByRole("button", { name: /^运行详情/ })
      .click();
    await history.locator(".step-diagnostics > summary").click();
    await expect(history.locator(".attempt-record")).toHaveCount(2);
    await expect(history.locator(".attempt-record").first()).toContainText(
      protocol === "responses"
        ? "input_tokens_details.cached_tokens"
        : "prompt_tokens_details",
    );
    await expect(history.locator(".error-boundary")).toHaveCount(0);
  });
}

test("reply association, legacy fallback and unavailable cards remain distinct after refresh", async ({
  page,
  request,
}) => {
  const { source, operation, state } = await navigationSession(page, request);
  const detail = await (
    await request.get(`/api/conversations/${source.id}`)
  ).json();
  const reply = detail.messages.find(
    (message: { role: string }) => message.role === "assistant",
  );
  state.operations = [
    { ...operation, message_id: reply.id, navigation_status: "ready" },
  ];
  await page.reload();
  await showCards(page);
  await expect(
    page.locator(`[data-message-id="${reply.id}"] .navigation-card`),
  ).toHaveCount(1);
  await expect(page.locator(".execution-navigation")).toHaveCount(0);
  state.operations = [
    {
      ...operation,
      message_id: reply.id,
      navigation_status: "unavailable",
      navigation_reason: "authorization_changed",
      navigation_cards: [],
    },
  ];
  await page.reload();
  await expect(
    page.locator(`[data-message-id="${reply.id}"] .navigation-unavailable`),
  ).toContainText("导航当前不可用");
  await expect(page.locator(".navigation-card")).toHaveCount(0);
  await expect(
    page.getByRole("textbox", { name: "消息", exact: true }),
  ).toBeVisible();
});

test("pagination moves a bound card from its visible source fallback to the loaded reply without duplication", async ({
  page,
  request,
}) => {
  const { source, operation, state } = await navigationSession(page, request);
  const detail = await (
    await request.get(`/api/conversations/${source.id}`)
  ).json();
  const reply = detail.messages.find(
    (message: { role: string }) => message.role === "assistant",
  );
  state.operations = [
    { ...operation, message_id: reply.id, navigation_status: "ready" },
  ];
  const latest = {
    ...detail.messages[0],
    id: randomUUID(),
    content: "分页后的近期消息",
    created_at: Date.now() / 1000,
  };
  await page.route(
    `**/api/conversations/${source.id}/updates**`,
    async (route) => {
      const response = await route.fetch();
      const data = await response.json();
      if (data.snapshot)
        data.snapshot = {
          ...data.snapshot,
          messages: [latest],
          has_more: true,
        };
      await route.fulfill({ response, json: data });
    },
  );
  await page.route(
    `**/api/conversations/${source.id}/messages?before=**`,
    (route) =>
      route.fulfill({ json: { messages: detail.messages, has_more: false } }),
  );
  await page.reload();
  await expect(page.locator(".execution-navigation")).toContainText(
    "历史正文尚未载入",
  );
  await expect(page.locator(".navigation-card")).toHaveCount(1);
  await page.getByRole("button", { name: "加载较早消息", exact: true }).click();
  await expect(
    page.locator(`[data-message-id="${reply.id}"] .navigation-card`),
  ).toHaveCount(1);
  await expect(page.locator(".execution-navigation")).toHaveCount(0);
  await expect(page.locator(".navigation-card")).toHaveCount(1);
});

test("leaving the source cancels a pending destination instead of navigating the new page", async ({
  page,
  request,
}) => {
  const { operation } = await navigationSession(page, request);
  let release!: () => void;
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  let started = false;
  let cancelled = false;
  page.on("requestfailed", (failed) => {
    if (failed.url().includes(operation.id + "/navigation/destination"))
      cancelled = true;
  });
  await page.route(
    `**/api/capability-operations/${operation.id}/navigation/destination`,
    async (route) => {
      started = true;
      await gate;
      try {
        await route.fulfill({
          json: { destination: { kind: "page", page: "agents" } },
        });
      } catch {
        /* The source was deliberately unmounted and its request cancelled. */
      }
    },
  );
  await showCards(page);
  await page.locator(".navigation-card").click();
  await expect.poll(() => started).toBe(true);
  await page
    .getByRole("navigation", { name: "主导航" })
    .getByRole("button", { name: "工作区", exact: true })
    .click();
  release();
  await expect.poll(() => cancelled).toBe(true);
  await expect(page.locator(".application-main")).toHaveClass(/page-workspace/);
});
