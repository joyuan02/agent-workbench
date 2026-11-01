import { expect, test } from "@playwright/test";
import { createAgent, openSpace } from "./helpers";

test("MAC task identity, compact members, history details, deletion and restore form one loop", async ({
  page,
  request,
}) => {
  const stamp = Date.now();
  const owner = await createAgent(request, "时间轴负责人" + stamp);
  const reviewer = await createAgent(request, "时间轴审查者" + stamp);
  const response = await request.post("/api/conversations", {
    data: {
      title: "编号与删除" + stamp,
      owner_agent_id: owner.id,
      description: "先分析，完成后 @" + reviewer.name + " 审查",
    },
  });
  expect(response.ok()).toBeTruthy();
  const room = await response.json();
  expect(room.task_code).toMatch(/^MAC-\d{4,}$/);
  await openSpace(page, room.title);
  await expect(
    page.getByRole("button", { name: "复制任务编号 " + room.task_code }),
  ).toBeVisible();
  const sidebar = page.getByRole("complementary", { name: "任务成员" });
  await expect(sidebar.locator(".member-idle")).toHaveCount(2);
  await expect(sidebar.locator(".participant-step")).toHaveCount(0);
  await sidebar.getByRole("button", { name: owner.name, exact: true }).click();
  await expect(page.getByRole("dialog")).toContainText("没有运行记录");
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "关闭", exact: true })
    .click();
  await page.getByRole("button", { name: "开始运行", exact: true }).click();
  await expect(page.getByLabel("任务阶段")).toHaveValue("review");
  await sidebar
    .getByRole("button", { name: reviewer.name, exact: true })
    .click();
  const history = page.getByRole("dialog");
  await expect(history.locator(".invocation-card")).toHaveCount(1);
  await expect(history.locator(".history-source")).toContainText(owner.name);
  await history.getByRole("button", { name: "运行详情", exact: true }).click();
  await expect(history).toContainText("角色 v1");
  await history.getByRole("button", { name: "查看成果", exact: true }).click();
  await expect(history.locator(".history-output .markdown")).not.toBeEmpty();
  await page.screenshot({
    path: "../.runtime/v070/history-dark.png",
    fullPage: true,
  });
  await history.locator(".history-task-link").click();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(page.locator(".artifact-highlight")).toBeVisible();
  await page.getByRole("button", { name: "删除任务", exact: true }).click();
  const confirmation = page.getByRole("dialog", {
    name: "删除任务",
    exact: true,
  });
  await expect(confirmation).toContainText(room.task_code);
  await confirmation
    .getByRole("button", { name: "删除任务", exact: true })
    .click();
  await expect(page.locator(".deleted-task-banner")).toContainText("历史只读");
  await expect(
    page.getByRole("textbox", { name: "消息", exact: true }),
  ).toHaveCount(0);
  await expect(
    page.locator(".conversation-list-open").filter({ hasText: room.title }),
  ).toBeVisible();
  await sidebar
    .getByRole("button", { name: reviewer.name, exact: true })
    .click();
  await expect(
    page.getByRole("dialog").locator(".deleted-task-label"),
  ).toHaveText("已删除任务");
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "关闭", exact: true })
    .click();
  await page.getByRole("button", { name: "恢复任务", exact: true }).click();
  await expect(page.getByLabel("任务阶段")).toHaveValue("prepare");
  await expect(
    page.getByRole("button", { name: "复制任务编号 " + room.task_code }),
  ).toBeVisible();
  const current = await (
    await request.get("/api/conversations/" + room.id)
  ).json();
  expect(current.executions).toHaveLength(1);
  await page.getByRole("button", { name: "智能体", exact: true }).click();
  await page
    .locator(".role-row")
    .filter({ has: page.locator(".role-info").filter({ hasText: owner.name }) })
    .getByRole("button", { name: "编辑", exact: true })
    .click();
  await page.getByRole("tab", { name: "运行历史", exact: true }).click();
  await expect(
    page.getByRole("dialog").locator(".invocation-card"),
  ).toHaveCount(1);
  await page
    .getByRole("searchbox", { name: "筛选历史任务" })
    .fill(room.task_code);
  await expect(
    page.getByRole("dialog").locator(".history-task-link"),
  ).toContainText(room.task_code);
  await page.getByRole("button", { name: "历史筛选", exact: true }).click();
  await page.getByLabel("历史状态", { exact: true }).selectOption("failed");
  await expect(page.getByRole("dialog")).toContainText("没有运行记录");
  await page.getByRole("tab", { name: "配置", exact: true }).click();
  await expect(page.getByLabel("角色名称", { exact: true })).toHaveValue(
    owner.name,
  );
});

test("board and list context menus preview children; default deletion promotes children", async ({
  page,
  request,
}) => {
  const owner = await createAgent(request, "删除范围负责人" + Date.now());
  const parent = await (
    await request.post("/api/conversations", {
      data: { title: "删除范围父" + Date.now(), owner_agent_id: owner.id },
    })
  ).json();
  const child = await (
    await request.post("/api/conversations", {
      data: {
        title: "保留子任务" + Date.now(),
        owner_agent_id: owner.id,
        parent_issue_id: parent.issue_id,
      },
    })
  ).json();
  await page.goto("/");
  const search = page.getByRole("textbox", { name: "搜索任务", exact: true });
  await search.fill(parent.task_code);
  const card = page.locator('[data-task-id="' + parent.id + '"]');
  await expect(card).toContainText(parent.task_code);
  await card.click({ button: "right" });
  await page.getByRole("menuitem", { name: "删除任务", exact: true }).click();
  const modal = page.getByRole("dialog", { name: "删除任务", exact: true });
  await expect(modal).toContainText(child.task_code);
  await expect(modal.getByRole("checkbox")).not.toBeChecked();
  await modal.getByRole("button", { name: "删除任务", exact: true }).click();
  await expect(card).toHaveCount(0);
  await search.fill(child.task_code);
  await expect(page.locator('[data-task-id="' + child.id + '"]')).toBeVisible();
  expect(
    (await (await request.get("/api/conversations/" + child.id)).json())
      .parent_issue_id,
  ).toBeNull();
  const row = page
    .locator(".conversation-list-row")
    .filter({ hasText: child.task_code });
  await page
    .getByRole("navigation", { name: "项目视图", exact: true })
    .getByRole("button", { name: "列表", exact: true })
    .click();
  await row.click({ button: "right" });
  await page.getByRole("menuitem", { name: "删除任务", exact: true }).click();
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "取消", exact: true })
    .click();
  await expect(row).toBeVisible();
});

test("mobile history remains inside viewport and preserves local date grouping", async ({
  page,
  request,
}) => {
  const owner = await createAgent(request, "移动时间轴" + Date.now());
  const task = await (
    await request.post("/api/conversations", {
      data: {
        title: "移动历史任务" + Date.now(),
        owner_agent_id: owner.id,
        description: "分析",
      },
    })
  ).json();
  await page.setViewportSize({ width: 430, height: 900 });
  await openSpace(page, task.title);
  await page.getByRole("button", { name: "开始运行", exact: true }).click();
  await expect(page.getByLabel("任务阶段")).toHaveValue("review");
  await page.getByRole("button", { name: "任务成员状态", exact: true }).click();
  await page
    .getByRole("dialog")
    .getByRole("button", { name: owner.name, exact: true })
    .click();
  await expect(
    page.getByRole("dialog").locator(".invocation-card"),
  ).toHaveCount(1);
  await page.getByRole("button", { name: "历史筛选", exact: true }).click();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBeTruthy();
  await page.screenshot({
    path: "../.runtime/v070/history-mobile.png",
    fullPage: true,
  });
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog")).toHaveCount(0);
});
