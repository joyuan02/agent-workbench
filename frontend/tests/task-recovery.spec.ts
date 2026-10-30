import { expect, test } from "@playwright/test";
import { createAgent, openSpace } from "./helpers";

test("failed step keeps its successors, retry uses current role and compact sidebar stays accurate", async ({
  page,
  request,
}) => {
  const stamp = Date.now();
  const channel = await (
    await request.post("/api/channels", {
      data: {
        name: "恢复测试通道" + stamp,
        config: {
          base_url: "http://127.0.0.1:8002/v1",
          default_model: "e2e-token-limit",
          requires_api_key: false,
        },
      },
    })
  ).json();
  const ownerResponse = await request.post("/api/agents", {
    data: {
      name: "恢复负责人" + stamp,
      config: {
        instructions: "完成当前步骤",
        model: {
          provider: "channel",
          channel_id: channel.id,
          max_output_tokens: 2000,
        },
      },
    },
  });
  expect(ownerResponse.ok()).toBeTruthy();
  const owner = await ownerResponse.json();
  const next = await createAgent(request, "接力审查" + stamp);
  const response = await request.post("/api/conversations", {
    data: {
      title: "失败后接力" + stamp,
      owner_agent_id: owner.id,
      description: "先形成方案，完成后 @" + next.name + " 审查",
    },
  });
  expect(response.ok()).toBeTruthy();
  const room = await response.json();
  await openSpace(page, room.title);
  const sidebar = page.getByRole("complementary", { name: "任务成员" });
  await expect(sidebar).toContainText(next.name);
  await expect(page.locator(".task-controls")).toContainText("步骤 0/2");
  await page.getByRole("button", { name: "开始运行", exact: true }).click();
  await expect(page.locator(".execution-card .status")).toHaveText("失败");
  await expect(page.getByLabel("任务阶段")).toHaveValue("running");
  await expect(
    sidebar
      .locator(".participant-card")
      .filter({ has: page.getByText(owner.name, { exact: true }) }),
  ).toHaveAttribute("data-state", "idle");
  await expect(
    sidebar.getByRole("button", { name: owner.name + " · 失败", exact: true }),
  ).toBeVisible();
  await expect(
    sidebar
      .locator(".participant-card")
      .filter({ has: page.getByText(next.name, { exact: true }) }),
  ).toContainText("空闲");
  await page.locator(".execution-heading").click();
  await page.getByText("尝试记录 · 1", { exact: true }).click();
  await expect(page.locator(".attempt-record")).toContainText("length");
  await expect(page.locator(".attempt-record")).toContainText("e2e-request-id");
  await page.getByText("未完成片段 · 未交付给后继", { exact: true }).click();
  await expect(page.locator(".unfinished-response")).toContainText(
    "未完成的测试片段",
  );
  const updated = await request.post("/api/agents/" + owner.id + "/versions", {
    data: {
      name: owner.name,
      expected_revision: 1,
      config: {
        ...owner.config,
        model: { ...owner.config.model, max_output_tokens: 6000 },
      },
    },
  });
  expect(updated.ok()).toBeTruthy();
  await page.screenshot({
    path: "../.runtime/ui-recovery-failed.png",
    fullPage: true,
  });
  await sidebar
    .getByRole("button", { name: owner.name + " · 失败", exact: true })
    .click();
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "重试", exact: true })
    .click();
  await expect(page.locator(".execution-card .status")).toHaveText(
    "本轮执行结束",
  );
  await expect(page.getByLabel("任务阶段")).toHaveValue("review");
  await expect(page.locator(".task-controls")).toContainText("步骤 2/2");
  await expect(page.locator(".task-controls")).toContainText("自动执行");
  await expect(sidebar.locator(".member-idle")).toHaveCount(2);
  await expect(page.locator(".message-author strong")).toHaveText([
    "我",
    owner.name,
    next.name,
  ]);
  const final = await (
    await request.get("/api/conversations/" + room.id)
  ).json();
  expect(final.executions).toHaveLength(1);
  expect(final.executions[0].steps[0].attempt_count).toBe(2);
  const center = await page.locator(".conversation-pane").boundingBox();
  expect(center!.width).toBeGreaterThan(600);
  await sidebar
    .getByRole("button", { name: "收起任务成员", exact: true })
    .click();
  await expect(sidebar).toHaveCount(0);
  await page.getByRole("button", { name: "任务成员状态", exact: true }).click();
  await page.screenshot({
    path: "../.runtime/ui-recovery-delivered.png",
    fullPage: true,
  });
});

test("task participants use a keyboard accessible drawer on narrow screens", async ({
  page,
  request,
}) => {
  const owner = await createAgent(request, "移动成员" + Date.now());
  const response = await request.post("/api/conversations", {
    data: {
      title: "成员抽屉" + Date.now(),
      owner_agent_id: owner.id,
      description: "先独立分析",
    },
  });
  const room = await response.json();
  await page.setViewportSize({ width: 430, height: 900 });
  await openSpace(page, room.title);
  const toggle = page.getByRole("button", {
    name: "任务成员状态",
    exact: true,
  });
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
  await toggle.click();
  const drawer = page.getByRole("dialog", { name: "任务信息" });
  await expect(drawer).toContainText(owner.name);
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBeTruthy();
  await page.screenshot({
    path: "../.runtime/ui-recovery-mobile.png",
    fullPage: true,
  });
  await page.keyboard.press("Escape");
  await expect(drawer).toHaveCount(0);
  await expect(toggle).toBeFocused();
});

test("message preview distinguishes retry from a new arrangement", async ({
  page,
  request,
}) => {
  const owner = await createAgent(request, "预览负责人" + Date.now());
  const response = await request.post("/api/conversations", {
    data: {
      title: "操作预览" + Date.now(),
      owner_agent_id: owner.id,
      description: "分析",
    },
  });
  const room = await response.json();
  await openSpace(page, room.title);
  await page.getByRole("button", { name: "选项", exact: true }).click();
  await page.getByLabel("本次操作", { exact: true }).selectOption("new_round");
  await page
    .getByRole("textbox", { name: "消息", exact: true })
    .fill("重新分析这个任务");
  await page.getByRole("button", { name: "查看安排", exact: true }).click();
  const preview = page.getByRole("dialog", { name: "执行安排" });
  await expect(preview).toContainText("开始新一轮");
  await expect(preview).toContainText("演示运行时");
  await preview.getByRole("button", { name: "继续编辑", exact: true }).click();
  expect(
    (await (await request.get("/api/conversations/" + room.id)).json())
      .executions,
  ).toHaveLength(0);
});
