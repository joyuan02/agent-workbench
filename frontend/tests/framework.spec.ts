import { expect, test } from "@playwright/test";
import { createAgent } from "./helpers";

test("custom task steps save in preparation and run without a built-in role", async ({
  page,
  request,
}) => {
  const stamp = Date.now();
  const agent = await createAgent(request, "自由角色" + stamp);
  const name = "自由框架任务" + stamp;
  await page.goto("/");
  await page
    .getByRole("button", { name: "新建工作区", exact: true })
    .first()
    .click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("名称", { exact: true }).fill(name);
  await dialog.getByText("自定义步骤（可选）", { exact: true }).click();
  await dialog.getByRole("button", { name: "添加步骤", exact: true }).click();
  await dialog.getByLabel("执行智能体", { exact: true }).selectOption(agent.id);
  await dialog
    .getByLabel("本步要求", { exact: true })
    .fill("列出输入要求与待验证假设");
  await dialog.getByRole("button", { name: "保存", exact: true }).click();
  await expect(page.getByRole("heading", { name, exact: true })).toBeVisible();
  await expect(page.getByLabel("任务阶段", { exact: true })).toHaveValue(
    "prepare",
  );
  const task = (await (await request.get("/api/conversations")).json()).find(
    (t: { title: string }) => t.title === name,
  );
  expect(task.run_settings.steps).toHaveLength(1);
  const before = await (
    await request.get("/api/conversations/" + task.id)
  ).json();
  expect(before.executions).toHaveLength(0);
  await page.getByRole("button", { name: "开始运行", exact: true }).click();
  await expect(page.locator(".execution-card .status")).toHaveText(
    "本轮执行结束",
  );
  await expect(page.locator(".message-author strong")).toHaveText([
    "我",
    agent.name,
  ]);
});

test("settings expose independent capabilities and paired offline evaluation", async ({
  page,
}) => {
  await page.goto("/");
  await page.getByRole("button", { name: "设置", exact: true }).click();
  await page.getByRole("tab", { name: "能力目录", exact: true }).click();
  await expect(page.getByRole("region", { name: "能力目录" })).toContainText(
    "规则推演",
  );
  await expect(
    page
      .locator(".capability-row")
      .filter({ has: page.getByText("calculate · v1", { exact: true }) }),
  ).toContainText("calculate");
  await page.getByRole("tab", { name: "离线评估", exact: true }).click();
  await page
    .getByLabel("评估名称", { exact: true })
    .fill("保留约束检查" + Date.now());
  await page.getByLabel("必须保留的文本", { exact: true }).fill("预算100元");
  await page.getByLabel("原配置输出", { exact: true }).fill("执行活动");
  await page
    .getByLabel("候选配置输出", { exact: true })
    .fill("预算100元，按预算执行活动");
  await page.getByRole("button", { name: "比较并保存", exact: true }).click();
  await expect(
    page.getByRole("row", { name: "原配置 0 / 1 否" }),
  ).toBeVisible();
  await expect(
    page.getByRole("row", { name: "候选配置 1 / 1 是" }),
  ).toBeVisible();
});

test("unlisted vendor uses the existing adapter and survives editing", async ({
  page,
  request,
}) => {
  const name = "扩展服务" + Date.now();
  const response = await request.post("/api/channels", {
    data: {
      name,
      config: {
        vendor: "new-vendor",
        protocol: "chat_completions",
        base_url: "http://127.0.0.1:8002/v1",
        default_model: "e2e-model",
        requires_api_key: false,
      },
    },
  });
  expect(response.ok()).toBeTruthy();
  const channel = await response.json();
  await page.goto("/");
  await page.getByRole("button", { name: "运行时", exact: true }).click();
  const card = page
    .locator(".channel-card")
    .filter({ has: page.getByRole("heading", { name, exact: true }) });
  await expect(card).toContainText("new-vendor");
  await card.getByRole("button", { name: "编辑", exact: false }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByText("连接适配", { exact: true }).click();
  await expect(dialog.getByLabel("服务标识", { exact: true })).toHaveValue(
    "new-vendor",
  );
  await expect(dialog.getByLabel("适配器", { exact: true })).toHaveValue(
    "native-text@2",
  );
  await dialog.getByRole("button", { name: /保存/ }).click();
  await expect(dialog).toHaveCount(0);
  const channels = await (await request.get("/api/channels")).json();
  const changed = channels.find((c: { id: string }) => c.id === channel.id);
  expect(changed.config.vendor).toBe("new-vendor");
  expect(changed.config.adapter_id).toBe("native-text");
});
