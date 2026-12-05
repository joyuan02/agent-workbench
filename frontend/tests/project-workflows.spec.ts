import { expect, test } from "@playwright/test";
import { createAgent } from "./helpers";

test("user-created agents run a project template and approve the bound result", async ({
  page,
  request,
}) => {
  const stamp = Date.now();
  const [author, evidence, reviewer] = await Promise.all(
    ["提案人", "举证人", "复核人"].map((name) =>
      createAgent(request, `${name}${stamp}`),
    ),
  );
  const project = await (
    await request.post("/api/projects", {
      data: { title: `二手书交换${stamp}`, background: "场地 120 分钟。" },
    })
  ).json();
  await page.goto("/");
  await page.locator(`[data-project-id="${project.id}"]`).click();
  await page.getByRole("button", { name: "工作流", exact: true }).click();
  await page.getByRole("button", { name: "新建工作流", exact: true }).click();
  await page
    .getByRole("combobox", { name: "选择模板", exact: true })
    .selectOption({ label: "方案评审 · v1" });
  const setup = page.getByRole("region", { name: "新建工作流" });
  await setup
    .getByRole("combobox", { name: "提案", exact: true })
    .selectOption(author.version_id);
  await setup
    .getByRole("combobox", { name: "举证", exact: true })
    .selectOption(evidence.version_id);
  await setup
    .getByRole("combobox", { name: "独立复核", exact: true })
    .selectOption(reviewer.version_id);
  await page.getByRole("button", { name: "预览创建", exact: true }).click();
  await expect(setup.getByText("任务安排", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "确认创建", exact: true }).click();
  await page.getByRole("button", { name: "运行流程", exact: true }).click();
  await page.getByRole("button", { name: "检查运行条件", exact: true }).click();
  await expect(page.getByText("预检通过", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "开始本轮", exact: true }).click();
  const run = page.getByRole("region", { name: "工作流运行", exact: true });
  await expect(run.getByText("待确认成果 · v1", { exact: true })).toBeVisible();
  const url = page.url();
  await page.reload();
  await expect(run.getByText("待确认成果 · v1", { exact: true })).toBeVisible();
  expect(page.url()).toBe(url);
  await run.getByRole("button", { name: "提交决定", exact: true }).click();
  await expect(
    run.getByRole("heading", { name: "已验收", exact: true }),
  ).toBeVisible();
  await run.getByText("用量与交接", { exact: true }).click();
  await expect(run.getByText("来源交接", { exact: true })).toBeVisible();
  await expect(run.getByText("整轮历时", { exact: true })).toBeVisible();
  await run
    .getByRole("button", { name: "candidate · v1", exact: true })
    .click();
  await expect(page.getByRole("dialog", { name: "成果 · v1" })).toBeVisible();
});
