import { expect, test } from "@playwright/test";
import { createAgent, openSpace } from "./helpers";

async function createTask(
  api: Parameters<typeof createAgent>[0],
  title: string,
  description = "形成一个方案",
) {
  const owner = await createAgent(api, title + "负责人");
  const response = await api.post("/api/conversations", {
    data: { title, description, owner_agent_id: owner.id },
  });
  expect(response.ok()).toBeTruthy();
  return { owner, task: await response.json() };
}

test("description @ completes from library, saves stable identity and waits for start", async ({
  page,
  request,
}) => {
  const stamp = Date.now();
  const owner = await createAgent(request, "主负责人" + stamp);
  const target = await createAgent(request, "后续审查" + stamp);
  await page.goto("/");
  await page
    .getByRole("button", { name: "新建任务", exact: true })
    .first()
    .click();
  const title = "按需交接" + stamp;
  await page.getByLabel("名称", { exact: true }).fill(title);
  await page.getByLabel("负责人", { exact: true }).selectOption(owner.id);
  const input = page.getByLabel("任务描述", { exact: true });
  await input.fill("先形成草案，完成后 @" + target.name);
  const options = page.getByRole("listbox", { name: "可调用智能体" });
  await expect(options.getByRole("option")).toHaveCount(1);
  await expect(options).toContainText(target.name);
  await input.press("Enter");
  await expect(page.getByRole("dialog")).toBeVisible();
  await input.press("End");
  await input.press("Shift+Enter");
  await input.pressSequentially("检查方案");
  await page.getByRole("button", { name: "保存", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: title, exact: true }),
  ).toBeVisible();
  await expect(page.getByLabel("任务阶段")).toHaveValue("prepare");
  await expect(
    page.getByRole("button", { name: "成员 1", exact: true }),
  ).toBeVisible();
  await expect(page.getByTestId("message")).toHaveCount(0);
  const room = (await (await request.get("/api/conversations")).json()).find(
    (t: { title: string }) => t.title === title,
  );
  expect(room.description_mentions[0].agent_id).toBe(target.id);
  await page.getByRole("button", { name: "开始运行", exact: true }).click();
  await expect(page.locator(".execution-card .status")).toHaveText(
    "本轮执行结束",
  );
  await expect(page.getByLabel("任务阶段")).toHaveValue("review");
  await expect(page.locator(".message-author strong")).toHaveText([
    "我",
    owner.name,
    target.name,
  ]);
  await page.screenshot({
    path: "../.runtime/ui-task-handoff.png",
    fullPage: true,
  });
});

test("mention selection works at caret and Escape keeps editor open", async ({
  page,
  request,
}) => {
  const title = "光标补全" + Date.now();
  const { task } = await createTask(request, title);
  const target = await createAgent(request, "插入目标" + Date.now());
  await openSpace(page, task.title);
  await page.getByRole("button", { name: "编辑会话", exact: true }).click();
  const input = page.getByLabel("任务描述", { exact: true });
  await input.fill("先起草，完成后 @插入目标 检查后面的内容");
  await input.evaluate((element: HTMLTextAreaElement) => {
    element.focus();
    const position = element.value.indexOf(" 检查");
    element.setSelectionRange(position, position);
    element.dispatchEvent(new Event("select", { bubbles: true }));
  });
  await input.press("Backspace");
  await input.pressSequentially("标");
  await expect(page.getByRole("listbox")).toContainText(target.name);
  await input.press("Escape");
  await expect(page.getByRole("listbox")).toHaveCount(0);
  await expect(page.getByRole("dialog")).toBeVisible();
  await input.press("Backspace");
  await input.pressSequentially("标");
  await expect(page.getByRole("listbox")).toBeVisible();
  await page
    .getByRole("listbox")
    .getByRole("option", { name: "@" + target.name + " 智能体库", exact: true })
    .click();
  await expect(input).toHaveValue(
    new RegExp("@" + target.name + "  检查后面的内容"),
  );
  await page.getByRole("button", { name: "保存", exact: true }).click();
});

test("board drag controls execution and preserves all four freely selectable stages", async ({
  page,
  request,
}) => {
  const title = "拖动任务" + Date.now();
  const { task } = await createTask(request, title);
  await page.goto("/");
  const card = page.locator('[data-task-id="' + task.id + '"]');
  await expect(card).toBeVisible();
  await card.dragTo(page.locator('.task-column[data-stage="completed"]'), {
    sourcePosition: { x: 10, y: 10 },
    targetPosition: { x: 20, y: 20 },
  });
  await expect(
    page
      .locator('.task-column[data-stage="completed"]')
      .locator('[data-task-id="' + task.id + '"]'),
  ).toBeVisible();
  expect(
    (await (await request.get("/api/conversations/" + task.id)).json())
      .executions,
  ).toHaveLength(0);
  await card.dragTo(page.locator('.task-column[data-stage="running"]'), {
    sourcePosition: { x: 10, y: 10 },
    targetPosition: { x: 20, y: 20 },
  });
  await expect(
    page
      .locator('.task-column[data-stage="review"]')
      .locator('[data-task-id="' + task.id + '"]'),
  ).toBeVisible();
  const finished = await (
    await request.get("/api/conversations/" + task.id)
  ).json();
  expect(finished.executions).toHaveLength(1);
  expect(finished.executions[0].used_calls).toBe(1);
  await page.screenshot({
    path: "../.runtime/ui-task-board.png",
    fullPage: true,
  });
  await card
    .getByRole("button", { name: "更多操作 · " + title, exact: true })
    .click();
  await page.getByRole("menuitem", { name: "移至准备", exact: true }).click();
  await expect(
    page
      .locator('.task-column[data-stage="prepare"]')
      .locator('[data-task-id="' + task.id + '"]'),
  ).toBeVisible();
});

test("review comments stay dormant until explicit start and previous outputs remain", async ({
  page,
  request,
}) => {
  const title = "人工审查" + Date.now();
  const { task } = await createTask(request, title);
  await openSpace(page, task.title);
  await page.getByRole("button", { name: "开始运行", exact: true }).click();
  await expect(page.getByLabel("任务阶段")).toHaveValue("review");
  await page
    .getByRole("textbox", { name: "消息", exact: true })
    .fill("请补充风险说明");
  await page.getByRole("button", { name: "发送", exact: true }).click();
  await expect(page.getByText("待启动", { exact: true })).toBeVisible();
  let current = await (
    await request.get("/api/conversations/" + task.id)
  ).json();
  expect(
    current.messages.filter((m: { role: string }) => m.role === "assistant"),
  ).toHaveLength(1);
  expect(current.executions[0].status).toBe("draft");
  await page.getByRole("button", { name: "开始运行", exact: true }).click();
  await expect(page.locator(".execution-card .status")).toHaveText([
    "本轮执行结束",
    "本轮执行结束",
  ]);
  current = await (await request.get("/api/conversations/" + task.id)).json();
  expect(
    current.messages.filter((m: { role: string }) => m.role === "assistant"),
  ).toHaveLength(2);
  await page.getByLabel("任务阶段").selectOption("completed");
  await expect(page.getByLabel("任务阶段")).toHaveValue("completed");
});

test("mobile board and mention list stay inside viewport; disabled runtime cannot be selected", async ({
  page,
  request,
}) => {
  const title = "移动看板" + Date.now();
  await createTask(request, title);
  const response = await request.post("/api/channels", {
    data: {
      name: "停用连接",
      enabled: false,
      config: {
        base_url: "http://127.0.0.1:8002/v1",
        default_model: "test",
        requires_api_key: false,
      },
    },
  });
  expect(response.ok()).toBeTruthy();
  const channel = await response.json();
  const role = await request.post("/api/agents", {
    data: {
      name: "停用角色" + Date.now(),
      config: {
        instructions: "执行",
        model: { provider: "channel", channel_id: channel.id },
      },
    },
  });
  expect(role.ok()).toBeTruthy();
  const disabledRole = await role.json();
  await page.setViewportSize({ width: 430, height: 900 });
  await page.goto("/");
  await expect(page.getByRole("region", { name: "任务看板" })).toBeVisible();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBeTruthy();
  await openSpace(page, title);
  await page
    .getByRole("textbox", { name: "消息", exact: true })
    .fill("@" + disabledRole.name);
  await expect(page.getByRole("listbox").getByRole("option")).toHaveAttribute(
    "aria-disabled",
    "true",
  );
  await expect(page.getByRole("listbox")).toContainText("运行时已停用");
  const box = await page.getByRole("listbox").boundingBox();
  expect(box!.x).toBeGreaterThanOrEqual(0);
  expect(box!.x + box!.width).toBeLessThanOrEqual(430);
  await page.screenshot({
    path: "../.runtime/ui-task-mobile.png",
    fullPage: true,
  });
});
