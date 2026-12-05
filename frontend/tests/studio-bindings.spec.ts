import { expect, test, type Page } from "@playwright/test";
import { createAgent } from "./helpers";

async function skillsPage(page: Page) {
  await page.goto("/");
  await page
    .getByRole("navigation")
    .getByRole("button", { name: "智能体", exact: true })
    .click();
  await page
    .locator(".inline-tabs")
    .getByRole("button", { name: "Skills", exact: true })
    .click();
}

test("touch users can move a task from its menu without dragging or starting execution", async ({
  browser,
  request,
}, info) => {
  const task = await (
    await request.post("/api/conversations", {
      data: { title: "触屏移动" + Date.now(), kind: "workspace" },
    })
  ).json();
  const context = await browser.newContext({
    viewport: { width: 390, height: 844 },
    hasTouch: true,
    isMobile: true,
  });
  try {
    const page = await context.newPage();
    await page.goto("http://127.0.0.1:8001/");
    const navigation = await page.locator(".app-navigation").boundingBox();
    expect(navigation?.width).toBe(390);
    expect(navigation!.height).toBeLessThanOrEqual(80);
    await page
      .locator(`[data-task-id="${task.id}"]`)
      .getByRole("button", { name: "更多操作 · " + task.title, exact: true })
      .tap();
    await page
      .getByRole("menuitem", { name: "移至人工审查", exact: true })
      .tap();
    const moved = page.locator(
      `[data-stage="review"] [data-task-id="${task.id}"]`,
    );
    await expect(moved).toBeVisible();
    await moved.scrollIntoViewIfNeeded();
    await moved
      .getByRole("button", { name: "更多操作 · " + task.title, exact: true })
      .tap();
    await page.getByRole("menuitem", { name: "打开", exact: true }).tap();
    await expect(page.getByLabel("任务阶段", { exact: true })).toHaveValue(
      "review",
    );
    await expect(
      page.getByRole("textbox", { name: "消息", exact: true }),
    ).toBeInViewport();
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    ).toBeTruthy();
    expect(
      (await (await request.get(`/api/conversations/${task.id}`)).json())
        .executions,
    ).toHaveLength(0);
    await page.screenshot({
      path: info.outputPath("touch-task-detail.png"),
      fullPage: true,
      animations: "disabled",
    });
  } finally {
    await context.close();
  }
});

test("same-name Skill replacement requires a choice and preserves unrelated bindings", async ({
  page,
  request,
}) => {
  const name = "同名版本" + Date.now();
  const create = async (label: string, content: string) =>
    (
      await request.post("/api/skills", { data: { name: label, content } })
    ).json();
  const old = await create(name, "# Old"),
    next = await create(name, "# Next"),
    other = await create("其他方法" + Date.now(), "# Other");
  const actor = await (
    await request.post("/api/agents", {
      data: {
        name: "版本选择角色" + Date.now(),
        config: {
          instructions: "Keep configuration",
          skill_version_ids: [old.id, other.id],
        },
      },
    })
  ).json();
  await skillsPage(page);
  await page
    .locator(`[data-skill-id="${next.id}"]`)
    .getByRole("button", { name: "绑定智能体：" + name, exact: true })
    .click();
  const dialog = page.getByRole("dialog", { name: "绑定智能体", exact: true });
  await dialog.getByRole("checkbox", { name: new RegExp(actor.name) }).check();
  await expect(
    dialog.getByRole("button", { name: "保存绑定", exact: true }),
  ).toBeDisabled();
  await dialog
    .getByLabel(actor.name + "的同名版本处理", { exact: true })
    .selectOption("keep");
  await dialog.getByRole("button", { name: "保存绑定", exact: true }).click();
  await expect(dialog).toHaveCount(0);
  await page
    .locator(`[data-skill-id="${next.id}"]`)
    .getByRole("button", { name: "绑定智能体：" + name, exact: true })
    .click();
  await expect(
    dialog.getByRole("checkbox", { name: new RegExp(actor.name) }),
  ).toBeChecked();
  await dialog
    .getByLabel(actor.name + "的同名版本处理", { exact: true })
    .selectOption("replace");
  await expect(dialog).toContainText("新增绑定 0 个");
  await expect(dialog).toContainText("替换同名旧版本 1 个");
  await dialog.getByRole("button", { name: "保存绑定", exact: true }).click();
  await expect(dialog).toHaveCount(0);
  const updated = (await (await request.get("/api/agents")).json()).find(
    (a: { id: string }) => a.id === actor.id,
  );
  expect(updated.config.skill_version_ids).toEqual([other.id, next.id]);
  expect(
    (await (await request.get("/api/skills")).json()).some(
      (s: { id: string }) => s.id === old.id,
    ),
  ).toBeTruthy();
});

test("Skill-side binding and agent-side editing share versions and survive refresh", async ({
  page,
  request,
}, info) => {
  const stamp = Date.now();
  const actor = await createAgent(request, "双向绑定角色" + stamp);
  const method = await (
    await request.post("/api/skills", {
      data: {
        name: "双向方法" + stamp,
        content: "# Evidence\nCheck sources.",
        description: "Verify claims and preserve uncertainty.",
      },
    })
  ).json();
  await skillsPage(page);
  const card = page.locator(".skill-card").filter({ hasText: method.name });
  await card
    .getByRole("button", { name: "绑定智能体：" + method.name, exact: true })
    .click();
  const dialog = page.getByRole("dialog", { name: "绑定智能体", exact: true });
  await dialog.getByRole("checkbox", { name: new RegExp(actor.name) }).check();
  await expect(dialog).toContainText("新增绑定 1 个");
  await dialog.getByRole("button", { name: "保存绑定", exact: true }).click();
  await expect(dialog).toHaveCount(0);
  await expect(card).toContainText("管理绑定 · 1 个智能体");
  const updated = (await (await request.get("/api/agents")).json()).find(
    (a: { id: string }) => a.id === actor.id,
  );
  expect(updated.config).toEqual({
    ...actor.config,
    skill_version_ids: [method.id],
  });
  await page
    .locator(".inline-tabs")
    .getByRole("button", { name: "智能体", exact: true })
    .click();
  await page
    .locator(".role-row")
    .filter({ hasText: actor.name })
    .getByRole("button", { name: "编辑", exact: true })
    .click();
  const editor = page.getByRole("dialog", { name: actor.name, exact: true });
  await expect(editor.getByLabel(method.name, { exact: false })).toBeChecked();
  await page.screenshot({
    path: info.outputPath("agent-sections-dark.png"),
    fullPage: true,
  });
  await editor.getByLabel(method.name, { exact: false }).uncheck();
  await editor.getByRole("button", { name: "发布新版本", exact: true }).click();
  await expect(editor).toHaveCount(0);
  await skillsPage(page);
  await expect(card).toContainText("绑定智能体");
  await card
    .getByRole("button", { name: "绑定智能体：" + method.name, exact: true })
    .click();
  await expect(
    dialog.getByRole("checkbox", { name: new RegExp(actor.name) }),
  ).not.toBeChecked();
  await expect(
    dialog.getByRole("button", { name: "保存绑定", exact: true }),
  ).toBeDisabled();
  await page.screenshot({
    path: info.outputPath("skill-binding-desktop.png"),
    fullPage: true,
  });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.evaluate(() => {
    document.documentElement.dataset.theme = "light";
  });
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBeTruthy();
  await page.screenshot({
    path: info.outputPath("skill-binding-mobile-light.png"),
    fullPage: true,
    animations: "disabled",
  });
});

test("a stale batch preserves draft choices, rolls back, and can reload current bindings", async ({
  page,
  request,
}) => {
  const stamp = Date.now();
  const first = await createAgent(request, "原子绑定甲" + stamp),
    second = await createAgent(request, "原子绑定乙" + stamp);
  const method = await (
    await request.post("/api/skills", {
      data: { name: "原子方法" + stamp, content: "# Method" },
    })
  ).json();
  await skillsPage(page);
  await page
    .getByRole("button", { name: "绑定智能体：" + method.name, exact: true })
    .click();
  const dialog = page.getByRole("dialog", { name: "绑定智能体", exact: true });
  await dialog.getByRole("checkbox", { name: new RegExp(first.name) }).check();
  await dialog.getByRole("checkbox", { name: new RegExp(second.name) }).check();
  expect(
    (
      await request.post(`/api/agents/${second.id}/versions`, {
        data: {
          name: second.name,
          description: "外部修改",
          config: second.config,
          expected_revision: second.revision,
        },
      })
    ).ok(),
  ).toBeTruthy();
  await dialog.getByRole("button", { name: "保存绑定", exact: true }).click();
  await expect(dialog.getByRole("alert")).toContainText("已修改");
  await expect(
    dialog.getByRole("checkbox", { name: new RegExp(first.name) }),
  ).toBeChecked();
  const agents = await (await request.get("/api/agents")).json();
  expect(
    agents.find((a: { id: string }) => a.id === first.id).config
      .skill_version_ids,
  ).not.toContain(method.id);
  await dialog
    .getByRole("button", { name: "重新读取绑定关系", exact: true })
    .click();
  await expect(
    dialog.getByRole("checkbox", { name: new RegExp(first.name) }),
  ).not.toBeChecked();
  await expect(
    dialog.getByRole("checkbox", { name: new RegExp(second.name) }),
  ).not.toBeChecked();
});

test("board columns count the whole project, load further pages, and move without dropdowns", async ({
  page,
  request,
}, info) => {
  const stamp = Date.now();
  const project = await (
    await request.post("/api/projects", { data: { title: "看板分页" + stamp } })
  ).json();
  const create = async (title: string) => {
    const r = await request.post("/api/conversations", {
      data: { title, kind: "workspace", project_id: project.id },
    });
    expect(r.ok()).toBeTruthy();
    return await r.json();
  };
  const older = await create("更早的审查任务" + stamp);
  expect(
    (
      await request.post(`/api/conversations/${older.id}/stage`, {
        data: { stage: "review", expected_revision: older.revision },
        headers: { "Idempotency-Key": "older-review-" + stamp },
      })
    ).ok(),
  ).toBeTruthy();
  for (let start = 0; start < 61; start += 10)
    await Promise.all(
      Array.from({ length: Math.min(10, 61 - start) }, (_, i) =>
        create("准备任务" + (start + i) + "-" + stamp),
      ),
    );
  await page.goto("/");
  await page.locator(`[data-project-id="${project.id}"]`).click();
  const board = page.getByRole("region", { name: "任务看板", exact: true });
  const prepare = board.locator('[data-stage="prepare"]'),
    review = board.locator('[data-stage="review"]');
  await expect(prepare.locator("h2 small")).toHaveText("61");
  await expect(review.locator("h2 small")).toHaveText("1");
  await expect(review.locator(`[data-task-id="${older.id}"]`)).toBeVisible();
  await expect(prepare.locator(".task-card")).toHaveCount(30);
  await prepare.getByRole("button", { name: /加载更多/ }).click();
  await expect(prepare.locator(".task-card")).toHaveCount(60);
  await prepare.getByRole("button", { name: /加载更多/ }).click();
  await expect(prepare.locator(".task-card")).toHaveCount(61);
  await expect(board.locator("select")).toHaveCount(0);
  const card = prepare.locator(".task-card").first();
  const identity = await card.getAttribute("data-task-id");
  await card.dragTo(review, {
    sourcePosition: { x: 10, y: 10 },
    targetPosition: { x: 20, y: 20 },
  });
  await expect(review.locator(`[data-task-id="${identity}"]`)).toBeVisible();
  await expect(prepare.locator("h2 small")).toHaveText("60");
  await expect(review.locator("h2 small")).toHaveText("2");
  await page.screenshot({
    path: info.outputPath("project-board-dark.png"),
    fullPage: true,
  });
  await page.getByRole("button", { name: "收起项目导航", exact: true }).click();
  await expect(
    page.getByRole("complementary", { name: "项目与任务列表", exact: true }),
  ).not.toBeVisible();
  await page.setViewportSize({ width: 390, height: 844 });
  await page.evaluate(() => {
    document.documentElement.dataset.theme = "light";
  });
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBeTruthy();
  await page.screenshot({
    path: info.outputPath("project-board-mobile-light.png"),
    fullPage: true,
    animations: "disabled",
  });
  // The later stages must be reachable without scrolling through the first lane.
  const mobileBoard = board.locator(".task-board");
  await expect
    .poll(() => mobileBoard.evaluate((element) => element.scrollWidth))
    .toBeGreaterThan(390);
  await review.locator("h2").scrollIntoViewIfNeeded();
  await expect(review.locator("h2")).toBeInViewport();
});

test("ending a resumable execution requires an explicit confirmation and sends one transition", async ({
  page,
  request,
}) => {
  const task = await (
    await request.post("/api/conversations", {
      data: { title: "完成确认" + Date.now(), kind: "workspace" },
    })
  ).json();
  let writes = 0;
  await page.route(`**/api/conversations/${task.id}`, async (route) => {
    const response = await route.fetch();
    const body = await response.json();
    await route.fulfill({
      response,
      json: {
        ...body,
        execution_status: body.stage === "completed" ? "cancelled" : "paused",
      },
    });
  });
  page.on("request", (r) => {
    if (
      r.url().endsWith(`/conversations/${task.id}/stage`) &&
      r.method() === "POST"
    )
      writes++;
  });
  await page.goto("/");
  const card = page.locator(`[data-task-id="${task.id}"]`);
  await card
    .getByRole("button", { name: "更多操作 · " + task.title, exact: true })
    .click();
  await page.getByRole("menuitem", { name: "移至已完成", exact: true }).click();
  const dialog = page.getByRole("dialog", {
    name: "结束本轮并完成任务",
    exact: true,
  });
  await expect(dialog).toBeVisible();
  expect(writes).toBe(0);
  await dialog
    .getByRole("button", { name: "保留当前执行", exact: true })
    .click();
  expect(
    (await (await request.get(`/api/conversations/${task.id}`)).json()).stage,
  ).toBe("prepare");
  await card
    .getByRole("button", { name: "更多操作 · " + task.title, exact: true })
    .click();
  await page.getByRole("menuitem", { name: "移至已完成", exact: true }).click();
  await dialog
    .getByRole("button", { name: "结束执行并完成", exact: true })
    .click();
  await expect(
    page.locator(`[data-stage="completed"] [data-task-id="${task.id}"]`),
  ).toBeVisible();
  expect(writes).toBe(1);
});
