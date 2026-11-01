import { expect, test } from "@playwright/test";
import { createAgent, createSpace } from "./helpers";

test("service connections and task resource scopes save independently of roles", async ({
  page,
  request,
}) => {
  const stamp = Date.now();
  const agent = await createAgent(request, "资源测试成员" + stamp);
  await page.goto("/");
  await page.getByRole("button", { name: "设置", exact: true }).click();
  await page.getByRole("tab", { name: "服务连接", exact: true }).click();
  await page.getByRole("button", { name: "添加连接", exact: true }).click();
  let dialog = page.getByRole("dialog");
  await dialog.getByLabel("名称", { exact: true }).fill("搜索配置" + stamp);
  await dialog.getByLabel("服务", { exact: true }).selectOption("tavily");
  await dialog
    .getByLabel("Tavily API Key", { exact: true })
    .fill("fixture-test-key");
  await dialog.getByRole("button", { name: "保存", exact: true }).click();
  await expect(
    page.getByText("搜索配置" + stamp, { exact: true }),
  ).toBeVisible();
  await page.getByRole("button", { name: "返回", exact: true }).click();
  await page
    .getByRole("button", { name: "新建任务", exact: true })
    .first()
    .click();
  dialog = page.getByRole("dialog");
  await dialog.getByLabel("名称", { exact: true }).fill("作用域配置" + stamp);
  await dialog.getByLabel("负责人", { exact: true }).selectOption(agent.id);
  await dialog.getByText("输入范围与工具环境", { exact: true }).click();
  await dialog.getByLabel("输入范围", { exact: true }).selectOption("strict");
  await dialog.getByLabel("联网", { exact: true }).selectOption("search");
  await dialog
    .getByLabel("联网服务", { exact: true })
    .selectOption({ label: "搜索配置" + stamp });
  await dialog.getByLabel("交付必须引用已读取正文", { exact: true }).check();
  await dialog.getByRole("button", { name: "保存", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "作用域配置" + stamp, exact: true }),
  ).toBeVisible();
  const tasks = await (await request.get("/api/conversations")).json();
  const task = tasks.find(
    (t: { title: string }) => t.title === "作用域配置" + stamp,
  );
  expect(task.run_settings.context_policy.mode).toBe("strict");
  expect(task.run_settings.research.require_evidence).toBe(true);
  expect(
    (await (await request.get("/api/conversations/" + task.id)).json())
      .executions,
  ).toHaveLength(0);
});

test("generic scenarios import into the unified center and expose finite comparisons", async ({
  page,
}) => {
  const stamp = Date.now();
  const environment = {
    initial: { budget: 2, score: 0, hidden: 15 },
    lower_bounds: { budget: 0 },
    goals_at_least: { score: 2 },
    actions: [{ name: "act", changes: { budget: -1, score: 1 } }],
    max_steps: 4,
  };
  await page.goto("/");
  await page.getByRole("button", { name: "设置", exact: true }).click();
  await page.getByRole("tab", { name: "场景实验", exact: true }).click();
  await page.getByRole("button", { name: "前往场景实验", exact: true }).click();
  await page.getByRole("button", { name: "新建实验", exact: true }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByText("高级：JSON 导入与导出", { exact: true }).click();
  await dialog.getByLabel("实验 JSON", { exact: true }).fill(
    JSON.stringify({
      title: "策略对照" + stamp,
      cases: [environment],
      strategies: [
        { key: "A", actions: ["act", "act"] },
        { key: "B", actions: ["act", "act", "act"] },
      ],
    }),
  );
  await dialog
    .getByRole("button", { name: "识别并载入表单", exact: true })
    .click();
  await expect(dialog.getByLabel("hidden初始值", { exact: true })).toHaveValue(
    "15",
  );
  await dialog.getByRole("button", { name: "下一步", exact: true }).click();
  await dialog.getByRole("button", { name: "下一步", exact: true }).click();
  await dialog
    .getByRole("button", { name: "开始对照实验", exact: true })
    .click();
  const summary = page.locator(".table-wrap").first();
  await expect(
    summary.getByRole("row").filter({ hasText: /^A/ }),
  ).toContainText("1／1 个案例");
  await expect(
    summary.getByRole("row").filter({ hasText: /^B/ }),
  ).toContainText("0／1 个案例");
  await page.getByRole("button", { name: "轨迹", exact: true }).first().click();
  await expect(page.getByRole("dialog")).toContainText("hidden：15 → 15");
  await expect(page.locator(".trace-state-step")).toHaveCount(2);
});

test("private task association shows a bounded grant without starting its target", async ({
  page,
  request,
}) => {
  const stamp = Date.now();
  const target = await createSpace(request, "诊断目标" + stamp, ["A"]);
  const agent = await createAgent(request, "任意诊断角色" + stamp);
  await page.goto("/");
  await page.getByRole("button", { name: "智能体", exact: true }).click();
  const row = page.locator(".role-row").filter({ hasText: agent.name });
  await row.getByRole("button", { name: "私聊", exact: true }).click();
  await page.getByRole("button", { name: "选项", exact: true }).click();
  await page.getByRole("button", { name: "关联任务", exact: true }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("搜索任务", { exact: true }).fill(target.task_code);
  await dialog.getByLabel("目标任务", { exact: true }).selectOption(target.id);
  await dialog.getByRole("button", { name: "关联", exact: true }).click();
  await page.getByText("任务关联 · 1 个有效范围", { exact: true }).click();
  await expect(
    page.getByRole("button", { name: "撤销授权", exact: true }),
  ).toBeVisible();
  const detail = await (
    await request.get("/api/conversations/" + target.id)
  ).json();
  expect(detail.stage).toBe("prepare");
  expect(detail.executions).toHaveLength(0);
  await page.getByRole("button", { name: "撤销授权", exact: true }).click();
  await expect(
    page.getByText("任务关联 · 0 个有效范围", { exact: true }),
  ).toBeVisible();
});
