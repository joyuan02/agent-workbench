import { expect, test, type Page } from "@playwright/test";
import { createAgent } from "./helpers";

async function agentsPage(page: Page) {
  await page.goto("/");
  await page
    .getByRole("navigation")
    .getByRole("button", {
      name: "智能体",
      exact: true,
    })
    .click();
}
async function managementPage(page: Page, name: string) {
  await page.getByRole("button", { name: "设置", exact: true }).click();
  await page.getByRole("tab", { name: "智能体管理权限", exact: true }).click();
  await page
    .locator(".access-subjects")
    .getByRole("button", { name, exact: true })
    .click();
}
async function edit(page: Page, name: string) {
  await page
    .getByRole("navigation")
    .getByRole("button", { name: "智能体", exact: true })
    .click();
  await page
    .locator(".role-row")
    .filter({ hasText: name })
    .getByRole("button", { name: "编辑", exact: true })
    .click();
}

test("agent editor is the only functional grant entry; management changes do not publish roles", async ({
  page,
  request,
}) => {
  const name = "单一功能权限" + Date.now();
  await agentsPage(page);
  await page.getByRole("button", { name: "创建智能体", exact: true }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("角色名称", { exact: true }).fill(name);
  await dialog
    .getByLabel("角色指令", { exact: true })
    .fill("Keep this instruction");
  await dialog
    .getByRole("group", { name: "功能", exact: true })
    .getByLabel("计算", { exact: true })
    .check();
  await dialog.getByRole("button", { name: "创建智能体", exact: true }).click();
  await expect(dialog).toHaveCount(0);
  const agent = (await (await request.get("/api/agents")).json()).find(
    (item: { name: string }) => item.name === name,
  );
  const url = "/api/permissions/agents/" + agent.id;
  let permission = await (await request.get(url)).json();
  expect(permission.config.capability_ids).toBeUndefined();
  expect(permission.revision).toBe(0);
  expect(agent.config.capability_ids).toEqual(["calculate"]);
  await managementPage(page, name);
  await expect(
    page.getByRole("group", { name: "功能权限", exact: true }),
  ).toHaveCount(0);
  await expect(page.locator(".access-policy-form")).toContainText(
    "功能在智能体页面设置",
  );
  await page
    .getByLabel("创建智能体权限", { exact: true })
    .selectOption("allow");
  await page.getByRole("button", { name: "保存权限", exact: true }).click();
  await expect(page.getByRole("status")).toHaveText("权限已保存");
  permission = await (await request.get(url)).json();
  expect(permission.config.rules["agents.create"].mode).toBe("allow");
  const current = (await (await request.get("/api/agents")).json()).find(
    (item: { id: string }) => item.id === agent.id,
  );
  expect(current).toEqual(agent);
  await edit(page, name);
  await expect(
    dialog
      .getByRole("group", { name: "功能", exact: true })
      .getByLabel("计算", { exact: true }),
  ).toBeChecked();
  await dialog
    .getByRole("group", { name: "功能", exact: true })
    .getByLabel("计算", { exact: true })
    .uncheck();
  await dialog.getByRole("button", { name: "发布新版本", exact: true }).click();
  await expect(dialog).toHaveCount(0);
  const after = await (await request.get(url)).json();
  expect(after.config).toEqual(permission.config);
  expect(after.revision).toBe(permission.revision);
});

test("legacy management endpoint remains visible but cannot save under the wrong authority", async ({
  page,
  request,
}) => {
  const agent = await createAgent(request, "旧接口兼容" + Date.now());
  const url = "/api/permissions/agents/" + agent.id;
  const legacy = await (await request.get(url)).json();
  delete legacy.capability_authority;
  legacy.agent_revision = 1;
  legacy.selected_capability_ids = null;
  legacy.config.capability_ids = ["calculate"];
  await page.route("**" + url, (route) => route.fulfill({ json: legacy }));
  await page.goto("/");
  await managementPage(page, agent.name);
  await expect(page.locator(".access-policy-form")).toContainText(
    "重启后台服务",
  );
  await expect(
    page.getByRole("button", { name: "保存权限", exact: true }),
  ).toBeDisabled();
  await expect(
    page.getByRole("group", { name: "功能权限", exact: true }),
  ).toHaveCount(0);
});

test("concurrent management changes do not conflict with owner functional configuration", async ({
  page,
  request,
}) => {
  const agent = await createAgent(request, "独立权限版本" + Date.now());
  await agentsPage(page);
  await edit(page, agent.name);
  const dialog = page.getByRole("dialog");
  await expect(
    dialog.getByRole("button", { name: "发布新版本", exact: true }),
  ).toBeEnabled();
  const url = "/api/permissions/agents/" + agent.id;
  const before = await (await request.get(url)).json();
  const saved = await request.put(url, {
    data: {
      expected_revision: before.revision,
      config: { ...before.config, protected: true },
    },
  });
  expect(saved.ok()).toBeTruthy();
  const permission = await saved.json();
  await dialog
    .getByRole("group", { name: "功能", exact: true })
    .getByLabel("计算", { exact: true })
    .check();
  await dialog.getByRole("button", { name: "发布新版本", exact: true }).click();
  await expect(dialog).toHaveCount(0);
  const after = await (await request.get(url)).json();
  expect(after.config).toEqual(permission.config);
  expect(after.revision).toBe(permission.revision);
  const current = (await (await request.get("/api/agents")).json()).find(
    (item: { id: string }) => item.id === agent.id,
  );
  expect(current.config.capability_ids).toEqual(["calculate"]);
});

test("old service contract blocks agent saving with a clear prompt instead of silent legacy grants", async ({
  page,
  request,
}) => {
  const agent = await createAgent(request, "旧后台保护" + Date.now());
  const health = await (await request.get("/api/health")).json();
  delete health.capability_authority;
  await page.route("**/api/health", (route) => route.fulfill({ json: health }));
  await agentsPage(page);
  await edit(page, agent.name);
  const dialog = page.getByRole("dialog");
  await expect(dialog).toContainText("重启后台服务");
  await expect(
    dialog.getByRole("button", { name: "发布新版本", exact: true }),
  ).toBeDisabled();
});
