import { expect, test } from "@playwright/test";

for (const protocol of ["responses", "chat_completions"] as const) {
  test(
    protocol + " channel can be configured, checked, bound and executed",
    async ({ page }) => {
      const suffix = Date.now() + "-" + protocol;
      await page.goto("/");
      await page.getByRole("button", { name: "运行时", exact: true }).click();
      await page
        .getByRole("button", { name: "添加运行时", exact: true })
        .click();
      await page
        .getByLabel("通道名称", { exact: true })
        .fill("测试通道 " + suffix);
      await page
        .getByLabel("服务类型", { exact: true })
        .selectOption(protocol === "responses" ? "openai" : "qwen");
      await page
        .getByLabel("API 基础地址", { exact: true })
        .fill("http://127.0.0.1:8002/v1");
      await page.getByLabel("默认模型", { exact: true }).fill("e2e-model");
      await page.getByLabel("API Key", { exact: true }).fill("fake-e2e-key");
      const saved = page.waitForResponse(
        (response) =>
          response.url().endsWith("/api/channels") &&
          response.request().method() === "POST",
      );
      await page.getByRole("button", { name: "保存通道", exact: true }).click();
      const channel = await (await saved).json();
      const card = page
        .locator(".channel-card")
        .filter({ hasText: "测试通道 " + suffix });
      await expect(card).toContainText("已加密保存");
      await card.getByRole("button", { name: "测试连接", exact: true }).click();
      await expect(card).toContainText("连接成功");
      await card.getByRole("button", { name: "编辑", exact: false }).click();
      await expect(page.getByLabel("API Key", { exact: true })).toHaveValue("");
      await page.getByRole("button", { name: "取消", exact: true }).click();
      await page.getByRole("button", { name: "智能体", exact: true }).click();
      await page
        .getByRole("button", { name: "创建智能体", exact: true })
        .click();
      await page
        .getByLabel("角色名称", { exact: true })
        .fill("通道专家 " + suffix);
      await page
        .getByLabel("角色指令", { exact: true })
        .fill("依据输入完成任务，区分事实与假设。");
      await page
        .getByLabel("模型连接", { exact: true })
        .selectOption("channel:" + channel.id);
      const agentSaved = page.waitForResponse(
        (response) =>
          response.url().endsWith("/api/agents") &&
          response.request().method() === "POST",
      );
      await page
        .getByRole("dialog")
        .getByRole("button", { name: "创建智能体", exact: true })
        .click();
      await (await agentSaved).json();
      const row = page
        .locator(".role-row")
        .filter({ hasText: "通道专家 " + suffix });
      await expect(row).toContainText("e2e-model");
      await row.getByRole("button", { name: "私聊", exact: true }).click();
      await page
        .getByRole("textbox", { name: "消息", exact: true })
        .fill("通过绑定通道生成文本成果。");
      await page.getByRole("button", { name: "发送", exact: true }).click();
      await expect(page.locator(".execution-card .status")).toHaveText(
        "本轮执行结束",
      );
      await expect(page.locator(".from-agent .message-bubble")).toContainText(
        "浏览器测试成果",
      );
    },
  );
}

test("Qwen preset and narrow channel editor remain usable", async ({
  page,
}) => {
  await page.setViewportSize({ width: 430, height: 900 });
  await page.goto("/");
  await page.getByRole("button", { name: "运行时", exact: true }).click();
  await page.getByRole("button", { name: "添加运行时", exact: true }).click();
  await page.getByLabel("服务类型", { exact: true }).selectOption("qwen");
  await expect(page.getByLabel("默认模型", { exact: true })).toHaveValue(
    "qwen-plus",
  );
  await expect(page.getByLabel("接口协议", { exact: true })).toHaveValue(
    "chat_completions",
  );
  await page.getByText("请求参数", { exact: true }).click();
  await expect(page.getByLabel("思考模式参数", { exact: true })).toHaveValue(
    "default",
  );
  const sizes = await page.evaluate(() => ({
    width: document.documentElement.scrollWidth,
    viewport: window.innerWidth,
  }));
  expect(sizes.width).toBeLessThanOrEqual(sizes.viewport);
  await page.screenshot({
    path: "../.runtime/ui-channel-editor-mobile.png",
    fullPage: true,
  });
});
