import { expect, test } from "@playwright/test";
import { createAgent } from "./helpers";

test("projects, parent navigation, child navigation, drafts and atomic group moves form a loop", async ({
  page,
  request,
}, testInfo) => {
  const stamp = Date.now();
  const actor = await createAgent(request, "项目成员" + stamp);
  await page.goto("/");
  await page.getByRole("button", { name: "新建项目", exact: true }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("项目名称", { exact: true }).fill("课程项目" + stamp);
  await dialog
    .getByLabel("项目背景", { exact: true })
    .fill("共同背景：预算只用于合成规则实验。");
  const savedProject = page.waitForResponse(
    (response) =>
      response.url().endsWith("/api/projects") &&
      response.request().method() === "POST",
  );
  await dialog.getByRole("button", { name: "保存项目", exact: true }).click();
  const project = await (await savedProject).json();
  await expect(
    page.locator(`[data-project-id="${project.id}"]`),
  ).toHaveAttribute("aria-current", "page");
  await page.getByRole("button", { name: "新建任务", exact: true }).click();
  await page.getByLabel("名称", { exact: true }).fill("父任务" + stamp);
  await page.getByLabel("负责人", { exact: true }).selectOption(actor.id);
  await page.getByRole("button", { name: "保存", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "父任务" + stamp, exact: true }),
  ).toBeVisible();
  await page
    .getByRole("textbox", { name: "消息", exact: true })
    .fill("父任务未发送草稿");
  await page.getByRole("tab", { name: "子任务", exact: true }).click();
  await page.getByRole("button", { name: "新建子任务", exact: true }).click();
  await page.getByLabel("名称", { exact: true }).fill("子任务" + stamp);
  await page.getByLabel("负责人", { exact: true }).selectOption(actor.id);
  await page.getByRole("button", { name: "保存", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "子任务" + stamp, exact: true }),
  ).toBeVisible();
  await page
    .getByRole("textbox", { name: "消息", exact: true })
    .fill("子任务未发送草稿");
  await page
    .getByRole("navigation", { name: "任务路径" })
    .getByRole("button", { name: new RegExp("父任务" + stamp) })
    .click();
  await expect(
    page.getByRole("textbox", { name: "消息", exact: true }),
  ).toHaveValue("父任务未发送草稿");
  await page.getByRole("tab", { name: /^子任务/ }).click();
  await page
    .locator(".task-info-panel .related-task")
    .filter({ hasText: "子任务" + stamp })
    .click();
  await expect(
    page.getByRole("textbox", { name: "消息", exact: true }),
  ).toHaveValue("子任务未发送草稿");
  const other = await (
    await request.post("/api/projects", { data: { title: "迁移目标" + stamp } })
  ).json();
  await page
    .getByRole("button", { name: "移动任务到项目", exact: true })
    .click();
  await page.getByLabel("目标项目", { exact: true }).selectOption(other.id);
  await expect(page.getByRole("dialog").getByRole("alert")).toContainText(
    "父任务",
  );
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "取消", exact: true })
    .click();
  await page
    .getByRole("navigation", { name: "任务路径" })
    .getByRole("button", { name: new RegExp("父任务" + stamp) })
    .click();
  await page
    .getByRole("button", { name: "移动任务到项目", exact: true })
    .click();
  await page.getByLabel("目标项目", { exact: true }).selectOption(other.id);
  await page.getByRole("button", { name: "确认移动", exact: true }).click();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(page.locator(`[data-project-id="${other.id}"]`)).toHaveAttribute(
    "aria-current",
    "page",
  );
  const found = await (
    await request.get("/api/task-search?project_id=" + other.id)
  ).json();
  expect(found.items).toHaveLength(2);
  expect(
    found.items.every((t: { task_code: string }) =>
      /^MAC-\d+/.test(t.task_code),
    ),
  ).toBeTruthy();
  await page.screenshot({
    path: testInfo.outputPath("project-navigation-desktop.png"),
    fullPage: true,
  });
  await page.reload();
  await expect(
    page.getByRole("textbox", { name: "消息", exact: true }),
  ).toHaveValue("父任务未发送草稿");
});

test("unified project rules work through forms, detail reasons, clone and task adoption", async ({
  page,
  request,
}, testInfo) => {
  const stamp = Date.now();
  const project = await (
    await request.post("/api/projects", { data: { title: "实验项目" + stamp } })
  ).json();
  const room = await (
    await request.post("/api/conversations", {
      data: { title: "采纳实验" + stamp, project_id: project.id },
    })
  ).json();
  await page.goto("/");
  await page.locator(`[data-project-id="${project.id}"]`).click();
  await page.getByRole("button", { name: "场景实验", exact: true }).click();
  await page.getByRole("button", { name: "新建实验", exact: true }).click();
  let dialog = page.getByRole("dialog");
  await dialog.getByLabel("场景模板", { exact: true }).selectOption("project");
  await dialog.getByLabel("实验名称", { exact: true }).fill("项目对照" + stamp);
  await dialog.getByRole("button", { name: "下一步", exact: true }).click();
  await dialog
    .getByLabel("关联任务（可选）", { exact: true })
    .selectOption(room.id);
  await dialog.getByRole("button", { name: "下一步", exact: true }).click();
  await dialog
    .getByRole("button", { name: "开始对照实验", exact: true })
    .click();
  await expect(page.locator(".experiment-title")).toContainText(
    "项目对照" + stamp,
  );
  await expect(page.locator(".goal-miss").first()).toContainText(
    "质量 2／至少 6",
  );
  await page.getByRole("button", { name: "轨迹", exact: true }).first().click();
  await expect(page.getByRole("dialog")).toContainText("质量 为 2");
  await expect(page.locator(".trace-state-step")).toHaveCount(2);
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "关闭", exact: true })
    .click();
  await page
    .getByLabel("关联实验到任务", { exact: true })
    .selectOption(room.id);
  await page
    .getByRole("button", { name: "引用结果到任务", exact: true })
    .click();
  await expect(
    page.getByText("已保存为目标任务的实验材料", { exact: false }),
  ).toBeVisible();
  const state = await (
    await request.get("/api/conversations/" + room.id)
  ).json();
  expect(
    state.materials.some((m: { name: string }) =>
      m.name.includes("项目对照" + stamp),
    ),
  ).toBeTruthy();
  expect(state.executions).toHaveLength(0);
  await page
    .getByRole("button", { name: "复制实验并修改", exact: true })
    .click();
  dialog = page.getByRole("dialog");
  await dialog.getByLabel("预算初始值", { exact: true }).fill("6");
  await dialog.getByRole("button", { name: "下一步", exact: true }).click();
  await dialog.getByRole("button", { name: "下一步", exact: true }).click();
  await dialog
    .getByRole("button", { name: "开始对照实验", exact: true })
    .click();
  await expect(page.locator(".experiment-title")).toContainText("副本");
  const records = await (
    await request.get("/api/experiment-center?project_id=" + project.id)
  ).json();
  expect(records).toHaveLength(2);
  await page.screenshot({
    path: testInfo.outputPath("rule-comparison-desktop.png"),
    fullPage: true,
  });
  await page.setViewportSize({ width: 430, height: 900 });
  await page.getByRole("button", { name: "所有实验", exact: true }).click();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBeTruthy();
  await page.screenshot({
    path: testInfo.outputPath("experiments-mobile.png"),
    fullPage: true,
  });
});

test("private stop interrupts the actual streamed execution and preserves the next draft", async ({
  page,
  request,
}) => {
  test.setTimeout(60000);
  const stamp = Date.now();
  const channel = await (
    await request.post("/api/channels", {
      data: {
        name: "停止测试通道" + stamp,
        config: {
          vendor: "compatible",
          base_url: "http://127.0.0.1:8002/v1",
          default_model: "e2e-stream",
          requires_api_key: false,
          streaming: true,
        },
      },
    })
  ).json();
  const actor = await (
    await request.post("/api/agents", {
      data: {
        name: "停止测试角色" + stamp,
        config: {
          instructions: "交付完整正文",
          model: {
            provider: "channel",
            channel_id: channel.id,
            max_output_tokens: 3000,
          },
        },
      },
    })
  ).json();
  await page.goto("/");
  await page
    .getByRole("navigation", { name: "主导航" })
    .getByRole("button", { name: "智能体", exact: true })
    .click();
  await page
    .locator(".role-row")
    .filter({ hasText: actor.name })
    .getByRole("button", { name: "私聊", exact: true })
    .click();
  await page
    .getByRole("textbox", { name: "消息", exact: true })
    .fill("请生成完整方案");
  await page.getByRole("button", { name: "发送", exact: true }).click();
  await expect(page.getByTestId("stream-message")).toBeVisible();
  await page
    .getByRole("textbox", { name: "消息", exact: true })
    .fill("下一轮草稿");
  await page.getByRole("button", { name: "停止本轮", exact: true }).click();
  await expect(
    page.getByRole("button", { name: "发送", exact: true }),
  ).toBeVisible({ timeout: 20000 });
  await expect(
    page.getByRole("textbox", { name: "消息", exact: true }),
  ).toHaveValue("下一轮草稿");
  await expect(page.locator(".execution-card .status")).toHaveText("已取消");
  await page.reload();
  await expect(
    page.getByRole("textbox", { name: "消息", exact: true }),
  ).toHaveValue("下一轮草稿");
});

test("agent experiments use real observation and action tool paths in isolated cases", async ({
  page,
  request,
}) => {
  test.setTimeout(60000);
  const stamp = Date.now();
  const channel = await (
    await request.post("/api/channels", {
      data: {
        name: "场景工具通道" + stamp,
        config: {
          vendor: "compatible",
          base_url: "http://127.0.0.1:8002/v1",
          default_model: "e2e-scenario",
          requires_api_key: false,
        },
      },
    })
  ).json();
  const actor = await (
    await request.post("/api/agents", {
      data: {
        name: "场景参与角色" + stamp,
        config: {
          instructions: "只依据可见场景执行目标，使用实际工具核对。",
          capability_ids: ["scenario.observe", "scenario.act"],
          model: { provider: "channel", channel_id: channel.id },
        },
      },
    })
  ).json();
  await page.goto("/");
  await page.getByRole("button", { name: "场景实验", exact: true }).click();
  await page.getByRole("button", { name: "新建实验", exact: true }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("场景模板", { exact: true }).selectOption("project");
  await dialog
    .getByLabel("实验名称", { exact: true })
    .fill("智能体实验" + stamp);
  await dialog.getByRole("button", { name: "下一步", exact: true }).click();
  await dialog.getByLabel("参与方式", { exact: true }).selectOption("agent");
  await dialog.getByRole("button", { name: "添加参与者", exact: true }).click();
  await dialog
    .getByLabel("方案1参与智能体1", { exact: true })
    .selectOption(actor.id);
  await dialog.getByRole("button", { name: "下一步", exact: true }).click();
  await dialog
    .getByRole("button", { name: "开始对照实验", exact: true })
    .click();
  await expect(page.locator(".experiment-title .status")).toHaveText("已完成", {
    timeout: 40000,
  });
  await expect(page.locator(".table-wrap").first()).toContainText(
    "1／1 个案例",
  );
  await expect(
    page.getByText("相同案例的规则基线", { exact: true }),
  ).toBeVisible();
  await page.getByRole("button", { name: "轨迹", exact: true }).first().click();
  await expect(page.locator(".trace-state-step")).toHaveCount(3);
  await expect(page.getByRole("dialog")).toContainText("稳健开发");
});

test("custom template edits preserve recorded versions and rule cases remain independent", async ({
  page,
  request,
}) => {
  const stamp = Date.now();
  const templates = await (
    await request.get("/api/experiment-templates")
  ).json();
  const definition = templates.find(
    (t: { id: string }) => t.id === "project",
  ).definition;
  const saved = await (
    await request.post("/api/experiment-templates", {
      data: { title: "版本模板" + stamp, kind: "rules", definition },
    })
  ).json();
  const original = await (
    await request.post("/api/experiment-center", {
      data: {
        title: "原始快照" + stamp,
        template_id: saved.id,
        template_revision: 1,
      },
    })
  ).json();
  await page.goto("/");
  await page.getByRole("button", { name: "场景实验", exact: true }).click();
  await page.getByRole("button", { name: "场景模板", exact: true }).click();
  await page
    .locator(".template-card")
    .filter({ hasText: saved.title })
    .getByRole("button", { name: "编辑模板", exact: true })
    .click();
  let dialog = page.getByRole("dialog");
  await expect(dialog).toContainText("编辑场景模板");
  await dialog.getByLabel("预算初始值", { exact: true }).fill("9");
  await dialog.getByRole("button", { name: "下一步", exact: true }).click();
  await dialog.getByRole("button", { name: "下一步", exact: true }).click();
  await dialog
    .getByRole("button", { name: "保存模板修改", exact: true })
    .click();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  const current = (
    await (await request.get("/api/experiment-templates")).json()
  ).find((t: { id: string }) => t.id === saved.id);
  expect(current.revision).toBe(2);
  expect(current.definition.environment.initial["预算"]).toBe(9);
  const previous = await (
    await request.get(`/api/experiment-center/rules/${original.id}`)
  ).json();
  expect(
    previous.config._center.template_snapshot.definition.environment.initial[
      "预算"
    ],
  ).toBe(10);
  await page.getByRole("button", { name: "新建实验", exact: true }).click();
  dialog = page.getByRole("dialog");
  await dialog.getByLabel("场景模板", { exact: true }).selectOption("project");
  await dialog
    .getByRole("button", { name: "复制为新案例", exact: true })
    .click();
  await dialog.getByLabel("预算初始值", { exact: true }).fill("6");
  await dialog.getByRole("button", { name: "下一步", exact: true }).click();
  await dialog.getByRole("button", { name: "下一步", exact: true }).click();
  await dialog
    .getByRole("button", { name: "开始对照实验", exact: true })
    .click();
  await expect(page.locator(".experiment-title")).toContainText(
    "2 个独立配置案例",
  );
  const summary = page.locator(".table-wrap").first();
  await expect(
    summary.getByRole("row").filter({ hasText: "稳健开发" }),
  ).toContainText("1／2 个案例");
  await expect(
    summary.getByRole("row").filter({ hasText: "开发后补测试" }),
  ).toContainText("2／2 个案例");
});
