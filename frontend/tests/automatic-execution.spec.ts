import { randomUUID } from "node:crypto";
import { expect, test } from "@playwright/test";
import { createAgent, openSpace } from "./helpers";

test("new task defaults to automatic execution and limits are optional", async ({
  page,
  request,
}) => {
  const owner = await createAgent(request, "自动负责人" + Date.now());
  await page.goto("/");
  await page
    .getByRole("button", { name: "新建工作区", exact: true })
    .first()
    .click();
  await page.getByLabel("名称", { exact: true }).fill("默认自动" + Date.now());
  await page.getByLabel("负责人", { exact: true }).selectOption(owner.id);
  await expect(
    page.getByLabel("模型请求次数上限", { exact: true }),
  ).toBeHidden();
  await page.getByText("更多设置", { exact: true }).click();
  await expect(page.getByLabel("执行方式", { exact: true })).toHaveValue(
    "auto",
  );
  await page.getByLabel("执行方式", { exact: true }).selectOption("custom");
  await expect(
    page.getByLabel("模型请求次数上限", { exact: true }),
  ).toHaveValue("12");
  await page.getByLabel("执行方式", { exact: true }).selectOption("auto");
  await page.getByRole("button", { name: "保存", exact: true }).click();
  await expect(page.locator(".task-controls")).toContainText("自动执行");
  await page.getByRole("button", { name: "开始运行", exact: true }).click();
  await expect(page.locator(".execution-card .status")).toHaveText(
    "本轮执行结束",
  );
  await expect(page.locator(".execution-heading")).toContainText("已运行");
  await page.locator(".execution-heading").click();
  await page.getByText("执行保护与用量", { exact: true }).click();
  await expect(page.locator(".execution-policy-details")).toContainText(
    "自动执行",
  );
  await expect(page.locator(".execution-policy-details")).toContainText(
    "费用未知",
  );
  await page.getByRole("button", { name: "选项", exact: true }).click();
  await expect(page.getByLabel("执行方式", { exact: true })).toHaveValue(
    "auto",
  );
  await expect(
    page.getByLabel("模型请求次数上限", { exact: true }),
  ).toBeHidden();
});

for (const mobile of [false, true]) {
  test(`custom limit pauses with a real tool receipt and continues once (${mobile ? "mobile" : "desktop"})`, async ({
    page,
    request,
  }, testInfo) => {
    const stamp = randomUUID();
    const channel = await (
      await request.post("/api/channels", {
        data: {
          name: "本地继续测试" + stamp,
          config: {
            base_url: "http://127.0.0.1:8002/v1",
            default_model: "e2e-navigation",
            requires_api_key: false,
          },
        },
      })
    ).json();
    const ownerResponse = await request.post("/api/agents", {
      data: {
        name: "受控工具角色" + stamp,
        config: {
          instructions: "执行本次工作",
          capability_ids: ["platform_navigate"],
          model: { provider: "channel", channel_id: channel.id },
        },
      },
    });
    expect(ownerResponse.ok()).toBeTruthy();
    const owner = await ownerResponse.json();
    const roomResponse = await request.post("/api/conversations", {
      data: {
        title: "暂停继续" + stamp,
        owner_agent_id: owner.id,
        description: "打开工作区并说明结果",
        run_settings: { execution_mode: "custom", max_calls: 1 },
      },
    });
    expect(roomResponse.ok()).toBeTruthy();
    const room = await roomResponse.json();
    if (mobile) await page.setViewportSize({ width: 390, height: 844 });
    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(error.message));
    await openSpace(page, room.title);
    await page.getByRole("button", { name: "开始运行", exact: true }).click();
    const card = page.getByTestId("execution-card");
    await expect(card.locator(".status").first()).toHaveText("已暂停");
    await expect(card.locator(".execution-continuation")).toContainText(
      "增加 1 次模型请求额度",
    );
    const before = await (
      await request.get("/api/conversations/" + room.id)
    ).json();
    expect(before.executions[0].used_calls).toBe(1);
    await page.screenshot({
      path: testInfo.outputPath("paused.png"),
      fullPage: true,
    });
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    ).toBeTruthy();
    const continueButton = (
      mobile ? page.locator(".task-controls") : card
    ).getByRole("button", { name: "继续执行", exact: true });
    if (mobile) await expect(continueButton).toBeInViewport();
    await continueButton.click();
    await expect(card.locator(".status").first()).toHaveText("本轮执行结束");
    const after = await (
      await request.get("/api/conversations/" + room.id)
    ).json();
    expect(after.executions).toHaveLength(1);
    expect(after.executions[0].used_calls).toBe(2);
    expect(after.executions[0].max_calls).toBe(2);
    const events = await (
      await request.get("/api/workflow-runs/" + after.executions[0].workflow_id)
    ).json();
    expect(
      events.events.filter(
        (e: { kind: string }) => e.kind === "execution_continued",
      ),
    ).toHaveLength(1);
    expect(errors).toEqual([]);
    await page.screenshot({
      path: testInfo.outputPath("continued.png"),
      fullPage: true,
    });
  });
}
