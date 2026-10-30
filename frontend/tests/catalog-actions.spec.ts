import {
  expect,
  test,
  type APIRequestContext,
  type Page,
} from "@playwright/test";

async function role(
  api: APIRequestContext,
  name: string,
  skills: string[] = [],
) {
  const response = await api.post("/api/agents", {
    data: {
      name,
      config: { instructions: "Check evidence.", skill_version_ids: skills },
    },
  });
  expect(response.ok()).toBeTruthy();
  return response.json();
}
async function method(api: APIRequestContext, name: string) {
  const response = await api.post("/api/skills", {
    data: {
      name,
      description: "Catalog action test",
      content: "# Method\nOriginal immutable content.",
    },
  });
  expect(response.ok()).toBeTruthy();
  return response.json();
}
async function openCatalog(page: Page, skills = false) {
  await page.goto("/");
  await page
    .getByRole("navigation")
    .getByRole("button", { name: "智能体", exact: true })
    .click();
  if (skills)
    await page.getByRole("button", { name: "Skills", exact: true }).click();
}

test("agent context menu edits and deletes while keeping a private history", async ({
  page,
  request,
}) => {
  const name = "删除角色" + Date.now();
  const item = await role(request, name);
  const room = await (
    await request.post("/api/conversations", {
      data: {
        kind: "private",
        title: name,
        members: [{ agent_version_id: item.version_id }],
      },
    })
  ).json();
  await request.post("/api/conversations/" + room.id + "/messages", {
    data: { content: "保留的历史消息", execute: false },
    headers: { "Idempotency-Key": "catalog-history-" + Date.now() },
  });
  await openCatalog(page);
  const row = page.locator(".role-row").filter({ hasText: name });
  await row.click({ button: "right" });
  await page.getByRole("menuitem", { name: "编辑", exact: true }).click();
  await expect(page.getByRole("dialog")).toContainText(name);
  await page.getByRole("button", { name: "取消", exact: true }).click();
  await row
    .getByRole("button", { name: "更多操作 · " + name, exact: true })
    .click();
  await page.getByRole("menuitem", { name: "删除", exact: true }).click();
  await expect(page.getByRole("dialog")).toContainText("1 段私聊");
  await page.getByRole("button", { name: "取消", exact: true }).click();
  await expect(row).toBeVisible();
  await row.click({ button: "right" });
  await page.getByRole("menuitem", { name: "删除", exact: true }).click();
  await page.getByRole("button", { name: "确认删除", exact: true }).click();
  await expect(row).toHaveCount(0);
  const history = await (
    await request.get("/api/conversations/" + room.id)
  ).json();
  expect(history.members).toHaveLength(0);
  expect(history.messages[0].content).toBe("保留的历史消息");
});

test("Skill can be renamed from context menu without changing its binding or content", async ({
  page,
  request,
}) => {
  const name = "改名方法" + Date.now();
  const skill = await method(request, name);
  const agent = await role(request, "绑定角色" + Date.now(), [skill.id]);
  await openCatalog(page, true);
  const card = page.locator(".skill-card").filter({ hasText: name });
  await card.click({ button: "right" });
  await page.screenshot({
    path: "../.runtime/ui-catalog-context-menu.png",
    fullPage: true,
  });
  await page.getByRole("menuitem", { name: "重命名", exact: true }).click();
  await page.getByLabel("显示名称", { exact: true }).fill(name + "新版名称");
  await page.getByRole("button", { name: "保存名称", exact: true }).click();
  await expect(
    page.locator(".skill-card").filter({ hasText: name + "新版名称" }),
  ).toBeVisible();
  const updated = (await (await request.get("/api/skills")).json()).find(
    (s: { id: string }) => s.id === skill.id,
  );
  expect(updated.content).toBe(skill.content);
  expect(updated.content_hash).toBe(skill.content_hash);
  const currentAgent = (await (await request.get("/api/agents")).json()).find(
    (a: { id: string }) => a.id === agent.id,
  );
  expect(currentAgent.config.skill_version_ids).toEqual([skill.id]);
});

test("deleting bound Skill requires explicit detach and publishes the affected role", async ({
  page,
  request,
}) => {
  const name = "解绑方法" + Date.now();
  const skill = await method(request, name);
  const agent = await role(request, "待解绑角色" + Date.now(), [skill.id]);
  await openCatalog(page, true);
  const card = page.locator(".skill-card").filter({ hasText: name });
  await card
    .getByRole("button", { name: "更多操作 · " + name, exact: true })
    .click();
  await page.getByRole("menuitem", { name: "删除", exact: true }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog).toContainText(agent.name);
  await expect(
    dialog.getByRole("button", { name: "确认删除", exact: true }),
  ).toBeDisabled();
  await dialog
    .getByLabel("从这些智能体解绑并发布新版本", { exact: true })
    .check();
  await page.screenshot({
    path: "../.runtime/ui-skill-delete-impact.png",
    fullPage: true,
  });
  await dialog.getByRole("button", { name: "确认删除", exact: true }).click();
  await expect(card).toHaveCount(0);
  const updated = (await (await request.get("/api/agents")).json()).find(
    (a: { id: string }) => a.id === agent.id,
  );
  expect(updated.revision).toBe(2);
  expect(updated.config.skill_version_ids).toEqual([]);
});

test("mobile more menu stays on screen and supports keyboard dismissal", async ({
  page,
  request,
}) => {
  const name = "移动菜单" + Date.now();
  // Keep the trigger below the fold even when running this case alone.
  for (let index = 0; index < 4; index++)
    await method(request, name + "前置" + index);
  await method(request, name);
  await page.setViewportSize({ width: 430, height: 900 });
  await openCatalog(page, true);
  const trigger = page.getByRole("button", {
    name: "更多操作 · " + name,
    exact: true,
  });
  await trigger.click();
  const menu = page.getByRole("menu");
  await expect(menu).toBeVisible();
  const box = await menu.boundingBox();
  expect(box).not.toBeNull();
  expect(box!.x).toBeGreaterThanOrEqual(0);
  expect(box!.x + box!.width).toBeLessThanOrEqual(430);
  expect(box!.y + box!.height).toBeLessThanOrEqual(900);
  await page.keyboard.press("ArrowDown");
  await expect(
    page.getByRole("menuitem", { name: "重命名", exact: true }),
  ).toBeFocused();
  await page.screenshot({
    path: "../.runtime/ui-catalog-mobile-menu.png",
    fullPage: true,
  });
  await page.keyboard.press("Escape");
  await expect(menu).toHaveCount(0);
  await expect(trigger).toBeFocused();
  await trigger.click();
  await expect(menu).toBeVisible();
  await page
    .locator(".application-main")
    .evaluate((element) => (element.scrollTop -= 40));
  await expect(menu).toHaveCount(0);
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBeTruthy();
});
