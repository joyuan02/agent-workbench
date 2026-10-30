import { expect, type APIRequestContext, type Page } from "@playwright/test";
export async function createAgent(api: APIRequestContext, name: string) {
  const response = await api.post("/api/agents", {
    data: {
      name,
      config: { instructions: "依据输入完成本次职责，明确事实和不确定性。" },
    },
  });
  expect(response.ok()).toBeTruthy();
  return response.json();
}
export async function createSpace(
  api: APIRequestContext,
  title: string,
  names = ["A", "B", "C"],
  kind = "workspace",
) {
  const agents = await Promise.all(
    names.map((name) => createAgent(api, title + name)),
  );
  const response = await api.post("/api/conversations", {
    data: {
      kind,
      title,
      description: "目标和约束",
      members: agents.map((a, i) => ({
        agent_version_id: a.version_id,
        alias: names[i],
      })),
    },
  });
  expect(response.ok()).toBeTruthy();
  return response.json();
}
export async function openSpace(page: Page, title: string) {
  await page.goto("/");
  await expect(page.locator(".workspace-layout")).toBeVisible();
  const listToggle = page.getByRole("button", {
    name: "展开会话列表",
    exact: true,
  });
  if (await listToggle.isVisible()) await listToggle.click();
  await page
    .locator(".conversation-list-items .conversation-list-open")
    .filter({ hasText: title })
    .click();
  await expect(
    page.getByRole("heading", { name: title, exact: true }),
  ).toBeVisible();
}
export async function send(page: Page, content: string) {
  await page.getByRole("textbox", { name: "消息", exact: true }).fill(content);
  await page.getByRole("button", { name: "发送", exact: true }).click();
  const stage = page.getByLabel("任务阶段", { exact: true });
  if ((await stage.count()) && (await stage.inputValue()) !== "running")
    await page.getByRole("button", { name: "开始运行", exact: true }).click();
}
