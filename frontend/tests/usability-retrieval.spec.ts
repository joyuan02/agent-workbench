import { expect, test } from "@playwright/test";

for (const mobile of [false, true])
  test(`independent coding key saves only on request and clears input (${mobile ? "mobile" : "desktop"})`, async ({
    page,
    request,
  }) => {
    if (mobile) await page.setViewportSize({ width: 390, height: 844 });
    const name = "独立编码配置验收" + Date.now();
    const created = await request.post("/api/service-connections", {
      data: {
        name,
        provider: "sandbox-gateway",
        config: { base_url: "http://127.0.0.1:18992" },
          api_key: "test-only-service-token-123456789",
        enabled: true,
      },
    });
    expect(created.ok()).toBeTruthy();
    const connection = await created.json();
    let posts = 0;
    const setup = {
      configured: false,
      runtime_ready: true,
      revision: "before",
      model: "",
    };
    await page.route(
      `**/api/service-connections/${connection.id}/agent-configuration`,
      async (route) => {
        if (route.request().method() === "POST") {
          const data = route.request().postDataJSON();
          expect(data.api_key).toBe("test-only-not-a-real-openai-key");
          expect(data.expected_revision).toBe("before");
          posts++;
          await route.fulfill({
            json: { ...setup, configured: true, revision: "after" },
          });
        } else await route.fulfill({ json: setup });
      },
    );
    await page.goto("/");
    await page.getByRole("button", { name: "设置", exact: true }).click();
    await page.getByRole("tab", { name: "服务连接", exact: true }).click();
    await page
      .locator(".memory-entry")
      .filter({ has: page.getByText(name, { exact: true }) })
      .getByRole("button", { name: "配置完整编码 Agent", exact: true })
      .click();
    const dialog = page.getByRole("dialog", { name: "配置完整编码 Agent" });
    await expect(dialog).toContainText("尚未配置");
    expect(posts).toBe(0);
    const input = dialog.getByLabel("OpenAI API Key（完整编码 Agent）", {
      exact: true,
    });
    await expect(input).toHaveAttribute("type", "password");
    await input.fill("test-only-not-a-real-openai-key");
    await dialog
      .getByRole("button", { name: "保存编码配置", exact: true })
      .click();
    await expect(dialog.getByRole("status")).toContainText("未调用模型");
    await expect(input).toHaveValue("");
    expect(posts).toBe(1);
    expect(
      await page.evaluate(() =>
        JSON.stringify({ ...localStorage, ...sessionStorage }),
      ),
    ).not.toContain("test-only-not-a-real-openai-key");
  });

for (const mobile of [false, true])
  test(`Tavily explains its own key and saving never auto-tests (${mobile ? "mobile" : "desktop"})`, async ({
    page,
    request,
  }, testInfo) => {
    const errors: string[] = [];
    page.on("pageerror", (e) => errors.push(e.message));
    let tests = 0;
    page.on("request", (r) => {
      if (/\/service-connections\/[^/]+\/test$/.test(new URL(r.url()).pathname))
        tests++;
    });
    if (mobile) await page.setViewportSize({ width: 390, height: 844 });
    await page.goto("/");
    await page.getByRole("button", { name: "设置", exact: true }).click();
    await page.getByRole("tab", { name: "服务连接", exact: true }).click();
    await page.getByRole("button", { name: "添加连接", exact: true }).click();
    const dialog = page.getByRole("dialog", { name: "添加服务连接" });
    await dialog.getByLabel("服务", { exact: true }).selectOption("tavily");
    await expect(
      dialog.getByLabel("Tavily API Key", { exact: true }),
    ).toBeVisible();
    const help = dialog.getByRole("button", {
      name: "Tavily API Key说明",
      exact: true,
    });
    if (mobile) await help.click();
    else await help.hover();
    const tip = page.getByRole("tooltip");
    await expect(tip).toContainText("Tavily 账号后台");
    await expect(tip).toContainText("模型的密钥");
    expect(
      await tip.evaluate((e) => {
        const r = e.getBoundingClientRect();
        return (
          r.left >= 0 &&
          r.right <= innerWidth &&
          r.top >= 0 &&
          r.bottom <= innerHeight
        );
      }),
    ).toBeTruthy();
    await page.screenshot({ path: testInfo.outputPath("tavily-help.png") });
    await page.keyboard.press("Escape");
    await expect(tip).toHaveCount(0);
    await expect(dialog).toBeVisible();
    await dialog.getByLabel("名称", { exact: true }).focus();
    await help.focus();
    await expect(page.getByRole("tooltip")).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(page.getByRole("tooltip")).toHaveCount(0);
    const name = "Tavily说明验收" + Date.now();
    await dialog.getByLabel("名称", { exact: true }).fill(name);
    await dialog
      .getByLabel("Tavily API Key", { exact: true })
      .fill("test-only-not-a-real-key");
    await dialog.getByRole("button", { name: "保存", exact: true }).click();
    await expect(dialog).toHaveCount(0);
    expect(tests).toBe(0);
    const item = (
      await (await request.get("/api/service-connections")).json()
    ).find((c: { name: string }) => c.name === name);
    expect(item.last_test).toEqual({});
    expect(errors).toEqual([]);
  });

test("nested connection settings preserve the outer task draft and never create the task", async ({
  page,
  request,
}) => {
  const initial = (await (await request.get("/api/conversations")).json())
    .length;
  await page.goto("/");
  await page
    .getByRole("button", { name: "新建工作区", exact: true })
    .first()
    .click();
  const outer = page.getByRole("dialog", { name: "新建工作区" });
  await outer.getByLabel("名称", { exact: true }).fill("尚未提交的任务草稿");
  await outer.getByText("输入范围与工具环境", { exact: true }).click();
  await outer.getByLabel("联网", { exact: true }).selectOption("search");
  await outer
    .getByRole("button", { name: "配置 Tavily 连接", exact: true })
    .click();
  const config = page.getByRole("dialog", {
    name: "配置 Tavily 连接",
    exact: true,
  });
  await config.getByRole("button", { name: "添加连接", exact: true }).click();
  const form = page.getByRole("dialog", { name: "添加服务连接" });
  await form
    .getByLabel("名称", { exact: true })
    .fill("从草稿配置" + Date.now());
  await form
    .getByLabel("Tavily API Key", { exact: true })
    .fill("test-only-own-key");
  await form.getByRole("button", { name: "保存", exact: true }).click();
  await expect(form).toHaveCount(0);
  await config.getByRole("button", { name: "关闭", exact: true }).click();
  await expect(outer.getByLabel("名称", { exact: true })).toHaveValue(
    "尚未提交的任务草稿",
  );
  await expect(outer.getByLabel("联网", { exact: true })).toHaveValue("search");
  expect((await (await request.get("/api/conversations")).json()).length).toBe(
    initial,
  );
  await outer.getByRole("button", { name: "关闭", exact: true }).click();
});

for (const mobile of [false, true])
  test(`real selected-file search opens exact later text without running a model (${mobile ? "mobile" : "desktop"})`, async ({
    page,
    request,
  }, testInfo) => {
    const actor = await (
      await request.post("/api/agents", {
        data: {
          name: "检索角色" + Date.now(),
          config: { instructions: "自制检索验收", model: { provider: "demo" } },
        },
      })
    ).json();
    const room = await (
      await request.post("/api/conversations", {
        data: {
          kind: "private",
          title: "检索验收" + Date.now(),
          members: [{ agent_version_id: actor.version_id }],
        },
      })
    ).json();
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
    if (mobile) await page.setViewportSize({ width: 390, height: 844 });
    await page.goto("/");
    await page.locator('.composer-shell input[type="file"]').setInputFiles([
      {
        name: "试验一.txt",
        mimeType: "text/plain",
        buffer: Buffer.from("A".repeat(18000) + "\n匹配预算为20万元。"),
      },
      {
        name: "试验二.txt",
        mimeType: "text/plain",
        buffer: Buffer.from("匹配预算为25万元。"),
      },
    ]);
    await expect(page.getByTestId("selected-attachment")).toHaveCount(2);
    await expect(page.getByTestId("selected-attachment").first()).toContainText(
      "解析可用",
      { timeout: 20000 },
    );
    await expect(page.getByTestId("selected-attachment").last()).toContainText(
      "解析可用",
      { timeout: 20000 },
    );
    await page
      .getByRole("button", { name: "检索已选附件", exact: true })
      .click();
    const dialog = page.getByRole("dialog", { name: "检索已选附件" });
    await dialog.getByLabel("关键词或短语", { exact: true }).fill("匹配预算");
    await dialog.getByRole("button", { name: "检索", exact: true }).click();
    await expect(
      dialog.locator(".attachment-search-results .reading-record"),
    ).toHaveCount(2);
    await dialog
      .locator(".attachment-search-results .reading-record")
      .filter({ hasText: "试验一.txt" })
      .getByRole("button", { name: "查看此处原文" })
      .click();
    await expect(dialog.getByLabel("检索位置原文")).toContainText("20万元");
    await page.screenshot({
      path: testInfo.outputPath("multi-file-search.png"),
    });
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    ).toBeTruthy();
    await dialog
      .getByLabel("关键词或短语", { exact: true })
      .fill("完全不存在的关键词");
    await dialog.getByRole("button", { name: "检索", exact: true }).click();
    await expect(dialog).toContainText("已解析文字中未找到匹配");
    await expect(dialog).toContainText("未命中不证明原件没有");
    const after = await (
      await request.get("/api/conversations/" + room.id)
    ).json();
    expect(after.executions).toHaveLength(0);
    expect(after.messages).toHaveLength(0);
  });
