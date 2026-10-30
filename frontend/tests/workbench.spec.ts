import { expect, test } from "@playwright/test";
import { createAgent, createSpace, openSpace, send } from "./helpers";

test("workspace messages hand off automatically, expose audit and download", async ({
  page,
  request,
}) => {
  const title = "接力任务" + Date.now();
  await createSpace(request, title, ["A", "B"]);
  await openSpace(page, title);
  await send(page, "A智能体列举完所有可能性后 @B智能体 启动分析");
  await expect(page.locator(".execution-card .status")).toHaveText(
    "本轮执行结束",
  );
  await expect(page.getByTestId("message")).toHaveCount(3);
  await expect(page.locator(".message-author strong")).toHaveText([
    "我",
    "A",
    "B",
  ]);
  await page.locator(".execution-heading").click();
  await page
    .getByRole("button", { name: "输入与运行", exact: true })
    .first()
    .click();
  await expect(page.getByRole("dialog")).toContainText("角色版本");
  await page.getByRole("button", { name: "关闭", exact: true }).click();
  const downloaded = page.waitForEvent("download");
  await page.getByRole("button", { name: "下载", exact: true }).last().click();
  expect((await downloaded).suggestedFilename()).toMatch(/\.md$/);
  await page.screenshot({
    path: "../.runtime/ui-workspace.png",
    fullPage: true,
  });
});

test("workspace is created freely without a collaboration template", async ({
  page,
  request,
}) => {
  const name = "新角色" + Date.now();
  await createAgent(request, name);
  await page.goto("/");
  await page
    .getByRole("button", { name: "新建工作区", exact: true })
    .first()
    .click();
  const title = "自由任务" + Date.now();
  await page.getByLabel("名称", { exact: true }).fill(title);
  await page.getByLabel("任务描述", { exact: true }).fill("列出能够验证的方案");
  await page
    .getByLabel("负责人", { exact: true })
    .selectOption({ label: name });
  await expect(page.getByText("协作方式", { exact: true })).toHaveCount(0);
  await page.getByRole("button", { name: "保存", exact: true }).click();
  await expect(page.getByRole("heading", { name: title })).toBeVisible();
  await send(page, "请完成这项分析");
  await expect(page.locator(".execution-card .status")).toHaveText(
    "本轮执行结束",
  );
  await page.getByRole("button", { name: "归档会话" }).click();
  await expect(page.getByRole("button", { name: "恢复会话" })).toBeVisible();
  await page.getByRole("button", { name: "恢复会话" }).click();
  await expect(page.getByRole("button", { name: "归档会话" })).toBeVisible();
});

test("independent parallel analysis joins only after both outputs commit", async ({
  page,
  request,
}) => {
  const title = "并行任务" + Date.now();
  await createSpace(request, title);
  await openSpace(page, title);
  await page.getByRole("button", { name: "指定输入", exact: true }).click();
  await expect(
    page.getByRole("button", { name: "严格独立", exact: true }),
  ).toBeVisible();
  await page
    .getByRole("textbox", { name: "消息", exact: true })
    .fill("@A 和 @B 并行分析，然后 @C 综合");
  await page.getByRole("button", { name: "查看安排", exact: true }).click();
  await expect(page.getByRole("dialog").locator(".plan-stage")).toHaveCount(2);
  await expect(
    page
      .getByRole("dialog")
      .locator(".plan-stage")
      .first()
      .locator(".plan-person"),
  ).toHaveCount(2);
  await page.getByRole("button", { name: "保存要求", exact: true }).click();
  await page.getByRole("button", { name: "开始运行", exact: true }).click();
  await expect(page.locator(".execution-card .status")).toHaveText(
    "本轮执行结束",
  );
  await expect(page.getByTestId("message")).toHaveCount(4);
  await page.locator(".execution-heading").click();
  await expect(page.locator(".execution-meta")).toContainText(
    "独立输入 · 0 条历史",
  );
});

test("role editing versions and private sessions remain independent", async ({
  page,
}) => {
  await page.goto("/");
  await page
    .getByRole("navigation")
    .getByRole("button", { name: "智能体", exact: true })
    .click();
  await page.getByRole("button", { name: "创建智能体", exact: true }).click();
  const name = "界面测试专家" + Date.now();
  await page.getByLabel("角色名称", { exact: true }).fill(name);
  await page.getByLabel("角色指令", { exact: true }).fill("区分证据与假设。");
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "创建智能体", exact: true })
    .click();
  const row = page.locator(".role-row").filter({ hasText: name });
  await expect(row).toContainText("v1");
  await row.getByRole("button", { name: "编辑", exact: true }).click();
  await page
    .getByLabel("角色指令", { exact: true })
    .fill("新版方法：列出可验证的判断。");
  await page.getByRole("button", { name: "发布新版本", exact: true }).click();
  await expect(row).toContainText("v2");
  await row.getByRole("button", { name: "私聊", exact: true }).click();
  await expect(page.getByRole("heading", { name, exact: true })).toBeVisible();
  await send(page, "私聊里的独立问题");
  await expect(page.locator(".execution-card .status")).toHaveText(
    "本轮执行结束",
  );
  await expect(page.getByTestId("message")).toHaveCount(2);
  await page.screenshot({ path: "../.runtime/ui-private.png", fullPage: true });
});

test("text attachments and quoting selected private messages work", async ({
  page,
  request,
}) => {
  const title = "引用任务" + Date.now();
  const space = await createSpace(request, title, ["A"]);
  const legacyMaterial = await request.post(
    `/api/conversations/${space.id}/materials`,
    { data: { name: "legacy.txt", content: "旧文本材料仍可显式引用。" } },
  );
  expect(legacyMaterial.ok()).toBeTruthy();
  const privateSpace = await createSpace(
    request,
    "私有来源" + Date.now(),
    ["私有角色"],
    "private",
  );
  for (const content of ["不会选择的私人内容", "只引用这一条"])
    await request.post("/api/conversations/" + privateSpace.id + "/messages", {
      data: { content, execute: false },
      headers: { "Idempotency-Key": "note-" + content.length },
    });
  await openSpace(page, title);
  await page.getByRole("button", { name: "引用或依赖" }).click();
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "私聊", exact: true })
    .click();
  await page
    .getByRole("combobox", { name: "来源会话" })
    .selectOption(privateSpace.id);
  await page
    .getByRole("dialog")
    .getByRole("button", { name: /只引用这一条/ })
    .click();
  await page.locator('input[type="file"]').setInputFiles({
    name: "facts.md",
    mimeType: "text/markdown",
    buffer: Buffer.from("# 事实\n独立文件材料"),
  });
  await expect(page.getByTestId("selected-attachment")).toContainText(
    "facts.md",
  );
  await expect(page.getByTestId("selected-attachment")).toContainText(
    "解析可用",
  );
  await page.getByRole("button", { name: "引用或依赖" }).click();
  await page
    .getByRole("dialog")
    .getByRole("combobox", { name: "来源会话" })
    .selectOption(space.id);
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "legacy.txt", exact: true })
    .click();
  await expect(page.locator(".composer-references")).toContainText(
    "legacy.txt",
  );
  await send(page, "根据引用和文件完成分析");
  await expect(page.locator(".execution-card .status")).toHaveText(
    "本轮执行结束",
  );
  await expect(page.locator(".message-reference-labels")).toContainText(
    "legacy.txt",
  );
  await expect(page.getByTestId("message-attachment")).toContainText(
    "facts.md",
  );
});

test("paired scenario experiment still exposes outcomes and trajectories", async ({
  page,
}) => {
  await page.goto("/");
  await page.getByRole("button", { name: "场景实验", exact: true }).click();
  await page.getByRole("button", { name: "新建实验", exact: true }).click();
  await page.getByLabel("场景数量", { exact: true }).fill("8");
  await page.getByRole("button", { name: "下一步", exact: true }).click();
  await page.getByRole("button", { name: "下一步", exact: true }).click();
  await page.getByRole("button", { name: "开始对照实验" }).click();
  await expect(page.locator(".experiment-title .status")).toHaveText("已完成");
  await expect(
    page.locator(".table-wrap").first().locator("tbody tr"),
  ).toHaveCount(2);
  await expect(
    page.locator(".table-wrap").nth(1).locator("tbody tr"),
  ).toHaveCount(16);
  await page.getByRole("button", { name: "轨迹", exact: true }).first().click();
  await expect(page.getByRole("dialog")).toContainText("买方");
  await expect(page.locator(".trace-state-step").first()).toBeVisible();
});

test("mobile workspace keeps conversation and composer visible without overflow", async ({
  page,
  request,
}) => {
  const title = "移动端任务" + Date.now();
  await createSpace(request, title, ["A"]);
  await page.setViewportSize({ width: 430, height: 900 });
  await openSpace(page, title);
  await send(page, "在小屏幕完成任务");
  await expect(page.locator(".execution-card .status")).toHaveText(
    "本轮执行结束",
  );
  await expect(
    page.getByRole("textbox", { name: "消息", exact: true }),
  ).toBeInViewport();
  const widths = await page.evaluate(() => ({
    page: document.documentElement.scrollWidth,
    viewport: window.innerWidth,
  }));
  expect(widths.page).toBeLessThanOrEqual(widths.viewport);
  await page.screenshot({
    path: "../.runtime/ui-workspace-mobile.png",
    fullPage: true,
  });
});

test("task description starts an automatic handoff directly", async ({
  page,
  request,
}) => {
  const title = "描述接力" + Date.now();
  const item = await createSpace(request, title, ["A", "B"]);
  const edited = await request.patch("/api/conversations/" + item.id, {
    data: {
      title,
      description: "A智能体列举完所有可能性后 @B智能体 启动分析",
      expected_revision: item.revision,
    },
  });
  expect(edited.ok()).toBeTruthy();
  await openSpace(page, title);
  await page.getByRole("button", { name: "开始运行", exact: true }).click();
  await expect(page.locator(".execution-card .status")).toHaveText(
    "本轮执行结束",
  );
  await expect(page.locator(".message-author strong")).toHaveText([
    "我",
    "A",
    "B",
  ]);
});
