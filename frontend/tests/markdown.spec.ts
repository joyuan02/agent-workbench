import { expect, test } from "@playwright/test";
import { createSpace, openSpace, send } from "./helpers";

const fence = String.fromCharCode(96).repeat(3);
const markdown = [
  "# 角色说明",
  "",
  "只评估**证据**。",
  "",
  "- 输入",
  "  - 子项",
  "",
  fence + "json",
  '{"value": 1}',
  fence,
].join("\n");

test("agent Markdown formatting, preview and multiline SOP survive saving", async ({
  page,
}) => {
  await page.goto("/");
  await page
    .getByRole("navigation")
    .getByRole("button", { name: "智能体", exact: true })
    .click();
  await page.getByRole("button", { name: "创建智能体", exact: true }).click();
  const dialog = page.getByRole("dialog");
  const name = "Markdown角色" + Date.now();
  await page.getByLabel("角色名称", { exact: true }).fill(name);
  const editor = dialog.getByTestId("markdown-editor").first();
  const instructions = page.getByLabel("角色指令", { exact: true });
  // Required validation must reveal the source rather than leave a hidden invalid control.
  await editor.getByRole("button", { name: "预览", exact: true }).click();
  await dialog.getByRole("button", { name: "创建智能体", exact: true }).click();
  await expect(instructions).toBeVisible();
  await instructions.fill(markdown);
  await editor.getByRole("button", { name: "预览", exact: true }).click();
  await expect(editor.getByRole("heading", { name: "角色说明" })).toBeVisible();
  await expect(editor.locator("strong")).toHaveText("证据");
  await expect(editor.locator("pre code")).toContainText('{"value": 1}');
  await editor.getByRole("button", { name: "编辑", exact: true }).click();
  await expect(instructions).toHaveValue(markdown);
  await instructions.evaluate((element) => {
    const input = element as HTMLTextAreaElement;
    const start = input.value.indexOf("只评估");
    input.focus();
    input.setSelectionRange(start, start + 3);
  });
  await editor.getByRole("button", { name: "加粗", exact: true }).click();
  await expect(instructions).toHaveValue(
    markdown.replace("只评估", "**只评估**"),
  );
  await instructions.press("Control+b");
  await expect(instructions).toHaveValue(markdown);
  const sop = "1. **明确问题**\n   - 保留嵌套说明\n\n2. 验证\n\n> 标注不确定性";
  await page.getByLabel("SOP", { exact: true }).fill(sop);
  await editor.getByRole("button", { name: "预览", exact: true }).click();
  const saved = page.waitForResponse(
    (response) =>
      response.url().endsWith("/api/agents") &&
      response.request().method() === "POST",
  );
  await dialog.getByRole("button", { name: "创建智能体", exact: true }).click();
  const result = await (await saved).json();
  expect(result.config.instructions).toBe(markdown);
  expect(result.config.sop.join("\n")).toBe(sop);
  await page
    .locator(".role-row")
    .filter({ hasText: name })
    .getByRole("button", { name: "编辑", exact: true })
    .click();
  await expect(page.getByLabel("角色指令", { exact: true })).toHaveValue(
    markdown,
  );
  await expect(page.getByLabel("SOP", { exact: true })).toHaveValue(sop);
  await page
    .getByRole("dialog")
    .getByTestId("markdown-editor")
    .first()
    .getByRole("button", { name: "预览", exact: true })
    .click();
  await page.screenshot({
    path: "../.runtime/ui-markdown-agent.png",
    fullPage: true,
  });
});

test("Skill Markdown supports GFM without executing embedded HTML", async ({
  page,
}) => {
  await page.goto("/");
  await page
    .getByRole("navigation")
    .getByRole("button", { name: "智能体", exact: true })
    .click();
  await page.getByRole("button", { name: "Skills", exact: true }).click();
  await page.getByRole("button", { name: "添加 Skill", exact: true }).click();
  const source =
    "# 核查方法\n\n| 主张 | 状态 |\n| --- | --- |\n| 条目 | 待核验 |\n\n- [x] 确认范围\n\n<script>window.markdownExecuted = true</script>\n\n![外部图片](https://example.invalid/image.png)";
  const dialog = page.getByRole("dialog");
  await page
    .getByLabel("名称", { exact: true })
    .fill("MarkdownSkill" + Date.now());
  await page.getByLabel("SKILL.md 内容", { exact: true }).fill(source);
  await dialog.getByRole("button", { name: "预览", exact: true }).click();
  await expect(
    dialog.getByRole("columnheader", { name: "主张" }),
  ).toBeVisible();
  await expect(dialog.getByRole("cell", { name: "待核验" })).toBeVisible();
  await expect(dialog.locator(".markdown img")).toHaveCount(0);
  expect(
    await page.evaluate(() => Object.hasOwn(window, "markdownExecuted")),
  ).toBe(false);
  const saved = page.waitForResponse(
    (response) =>
      response.url().endsWith("/api/skills") &&
      response.request().method() === "POST",
  );
  await dialog.getByRole("button", { name: "保存版本", exact: true }).click();
  expect((await (await saved).json()).content).toBe(source);
});

test("task, member and message editors preview Markdown while preserving raw input", async ({
  page,
  request,
}) => {
  const title = "Markdown工作区" + Date.now();
  const item = await createSpace(request, title, ["A"]);
  await openSpace(page, title);
  await page.getByRole("button", { name: "编辑会话", exact: true }).click();
  const dialog = page.getByRole("dialog");
  await page
    .getByLabel("任务描述", { exact: true })
    .fill("## 本次目标\n\n- 输出可验证结果");
  await dialog.getByRole("button", { name: "预览", exact: true }).click();
  await expect(dialog.getByRole("heading", { name: "本次目标" })).toBeVisible();
  await dialog.getByRole("button", { name: "保存", exact: true }).click();
  await page.getByRole("button", { name: "成员 1", exact: true }).click();
  await page.locator(".member-roster button").first().click();
  await page
    .getByLabel("本次职责", { exact: true })
    .fill("**独立分析**\n\n> 保留不确定性");
  await dialog.getByRole("button", { name: "预览", exact: true }).click();
  await expect(dialog.locator(".markdown strong")).toHaveText("独立分析");
  await dialog.getByRole("button", { name: "保存成员", exact: true }).click();
  await expect(dialog).toHaveCount(0);
  const composer = page.locator(".composer");
  const draft = "## 草案\n\n请检查**证据**，再给出建议。";
  await page.getByRole("textbox", { name: "消息", exact: true }).fill(draft);
  await composer.getByRole("button", { name: "预览", exact: true }).click();
  await expect(composer.getByRole("heading", { name: "草案" })).toBeVisible();
  await expect(page.getByTestId("execution-card")).toHaveCount(0);
  await page.getByRole("button", { name: "发送", exact: true }).click();
  await page.getByRole("button", { name: "开始运行", exact: true }).click();
  await expect(page.locator(".execution-card .status")).toHaveText(
    "本轮执行结束",
  );
  await expect(
    page.getByRole("textbox", { name: "消息", exact: true }),
  ).toBeVisible();
  const detail = await (
    await request.get("/api/conversations/" + item.id)
  ).json();
  expect(detail.messages[0].content).toBe(draft);
  expect(detail.members[0].instructions).toBe("**独立分析**\n\n> 保留不确定性");
  expect(detail.description).toBe("## 本次目标\n\n- 输出可验证结果");
  await page.setViewportSize({ width: 430, height: 900 });
  await send(page, "继续分析");
  const widths = await page.evaluate(() => ({
    page: document.documentElement.scrollWidth,
    viewport: window.innerWidth,
  }));
  expect(widths.page).toBeLessThanOrEqual(widths.viewport);
});
