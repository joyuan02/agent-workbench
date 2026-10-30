import { test, expect, type APIRequestContext } from "@playwright/test";
import { createAgent } from "./helpers";

async function setup(
  request: APIRequestContext,
  model = "e2e-web-six",
  custom = false,
) {
  const stamp = Date.now() + Math.random().toString(16).slice(2);
  const service = await (
    await request.post("/api/service-connections", {
      data: {
        name: "本机自制联网" + stamp,
        provider: "tavily",
        api_key: "e2e-only-fake-key",
      },
    })
  ).json();
  const channel = await (
    await request.post("/api/channels", {
      data: {
        name: "本机自制联网模型" + stamp,
        config: {
          base_url: "http://127.0.0.1:8002/v1",
          default_model: model,
          requires_api_key: false,
          streaming: false,
          model_profiles: [
            {
              model,
              tools: true,
              context_tokens: 32768,
              max_output_tokens: 4096,
            },
          ],
        },
      },
    })
  ).json();
  const actor = await (
    await request.post("/api/agents", {
      data: {
        name: "联网验收" + stamp,
        config: {
          instructions: "只验证保存的联网工具回执。",
          capability_ids: ["web.search", "web.read"],
          model: {
            provider: "channel",
            channel_id: channel.id,
            max_output_tokens: 2000,
          },
        },
      },
    })
  ).json();
  const room = await (
    await request.post("/api/conversations", {
      data: {
        kind: "private",
        title: "联网执行验收" + stamp,
        members: [{ agent_version_id: actor.version_id }],
        run_settings: {
          research: {
            mode: "search",
            connection_id: service.id,
            budget_mode: custom ? "custom" : "auto",
            max_searches: 3,
            max_searches_per_step: 3,
          },
        },
      },
    })
  ).json();
  return room;
}

for (const mobile of [false, true])
  test(`custom research pauses then continues pending calls (${mobile ? "mobile" : "desktop"})`, async ({
    page,
    request,
  }, testInfo) => {
    const room = await setup(request, "e2e-web-six", true);
    if (mobile) await page.setViewportSize({ width: 390, height: 844 });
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
    await page
      .getByRole("textbox", { name: "消息", exact: true })
      .fill("执行六个自制搜索，并按真实回执交付。");
    await page.getByRole("button", { name: "发送", exact: true }).click();
    const card = page.getByTestId("execution-card").last();
    await expect(
      card.getByRole("button", { name: "继续执行", exact: true }),
    ).toBeVisible();
    await card.getByText("联网执行记录", { exact: true }).click();
    await expect(card).toContainText("搜索发送尝试 3 次");
    await expect(card).toContainText("待执行 3 项");
    await page.screenshot({ path: testInfo.outputPath("research-paused.png") });
    await card.getByRole("button", { name: "继续执行", exact: true }).click();
    await expect(card).toContainText("本轮执行结束");
    await card.locator(".execution-heading").click();
    await expect(card).toContainText("搜索发送尝试 6 次");
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    ).toBeTruthy();
    const result = await (
      await request.get("/api/conversations/" + room.id)
    ).json();
    expect(result.executions[0].status).toBe("succeeded");
    expect(result.executions[0].research_summary.successful_requests).toBe(6);
    expect(result.executions[0].used_calls).toBe(2);
  });

for (const mobile of [false, true])
  test(`use connection selects only the outer draft (${mobile ? "mobile" : "desktop"})`, async ({
    page,
    request,
  }) => {
    const name = "选用连接验收" + Date.now();
    const connection = await (
      await request.post("/api/service-connections", {
        data: { name, provider: "tavily", api_key: "e2e-only-fake-key" },
      })
    ).json();
    const actor = await createAgent(request, "草稿负责人" + Date.now());
    if (mobile) await page.setViewportSize({ width: 390, height: 844 });
    await page.goto("/");
    await page
      .getByRole("button", {
        name: mobile ? "新建任务" : "新建工作区",
        exact: true,
      })
      .first()
      .click();
    const outer = page.getByRole("dialog", { name: "新建工作区" });
    await outer.getByLabel("名称", { exact: true }).fill("选连接前草稿");
    await outer.getByLabel("负责人", { exact: true }).selectOption(actor.id);
    await outer.getByText("输入范围与工具环境", { exact: true }).click();
    await outer.getByLabel("联网", { exact: true }).selectOption("search");
    await outer.getByRole("button", { name: "保存", exact: true }).click();
    await expect(outer).toContainText("尚未选择联网服务");
    await outer
      .getByRole("button", { name: "配置 Tavily 连接", exact: true })
      .click();
    const config = page.getByRole("dialog", {
      name: "配置 Tavily 连接",
      exact: true,
    });
    await config
      .locator(".memory-entry")
      .filter({ has: page.getByText(name, { exact: true }) })
      .getByRole("button", { name: "用于当前会话", exact: true })
      .click();
    await expect(config).toHaveCount(0);
    await expect(outer.getByLabel("名称", { exact: true })).toHaveValue(
      "选连接前草稿",
    );
    await expect(outer.getByLabel("联网服务", { exact: true })).toHaveValue(
      connection.id,
    );
    await expect(
      outer.getByText(
        "已允许联网，但尚未选择联网服务。请在“输入范围与工具环境”中选择连接后保存。",
        { exact: true },
      ),
    ).toHaveCount(0);
    await expect(outer.getByLabel("联网执行方式", { exact: true })).toHaveValue(
      "auto",
    );
    await outer.getByRole("button", { name: "保存", exact: true }).click();
    await expect(outer).toHaveCount(0);
    const rooms = await (await request.get("/api/conversations")).json();
    const room = rooms.find(
      (r: { title: string }) => r.title === "选连接前草稿",
    );
    expect(room.run_settings.research.connection_id).toBe(connection.id);
    expect(
      (await (await request.get("/api/conversations/" + room.id)).json())
        .executions,
    ).toHaveLength(0);
  });

test("automatic research and explicit recheck keep the old answer", async ({
  page,
  request,
}) => {
  const room = await setup(request);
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
  await page
    .getByRole("textbox", { name: "消息", exact: true })
    .fill("自动执行六个自制搜索。");
  await page.getByRole("button", { name: "发送", exact: true }).click();
  const first = page.getByTestId("execution-card").first();
  await expect(first).toContainText("本轮执行结束");
  await first.locator(".execution-heading").click();
  await first
    .getByRole("button", { name: "按新策略重新联网核验", exact: true })
    .click();
  await expect(page.getByTestId("execution-card")).toHaveCount(2);
  await expect(page.getByTestId("execution-card").last()).toContainText(
    "本轮执行结束",
  );
  const result = await (
    await request.get("/api/conversations/" + room.id)
  ).json();
  expect(
    result.messages.filter((m: { role: string }) => m.role === "assistant"),
  ).toHaveLength(2);
  expect(
    result.executions.every(
      (e: { status: string }) => e.status === "succeeded",
    ),
  ).toBeTruthy();
});

test("failed web requests do not publish a completed answer", async ({
  page,
  request,
}) => {
  const room = await setup(request, "e2e-web-failure");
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
  await page
    .getByRole("textbox", { name: "消息", exact: true })
    .fill("核对实时资料。");
  await page.getByRole("button", { name: "发送", exact: true }).click();
  const card = page.getByTestId("execution-card").last();
  await expect(card).toContainText("联网核验未完成");
  await expect(
    card.getByRole("button", { name: "继续执行", exact: true }),
  ).toBeVisible();
  const result = await (
    await request.get("/api/conversations/" + room.id)
  ).json();
  expect(
    result.messages.some((m: { role: string }) => m.role === "assistant"),
  ).toBeFalsy();
  expect(result.executions[0].status).toBe("paused");
});
