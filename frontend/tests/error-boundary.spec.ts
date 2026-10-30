import { expect, test } from "@playwright/test";
import react from "@vitejs/plugin-react";
import { fileURLToPath } from "node:url";
import { createServer, type ViteDevServer } from "vite";

let server: ViteDevServer;
let origin: string;

test.beforeAll(async () => {
  server = await createServer({
    configFile: false,
    root: fileURLToPath(new URL("..", import.meta.url)),
    plugins: [react()],
    server: { host: "127.0.0.1", port: 0, hmr: false },
  });
  await server.listen();
  const address = server.httpServer?.address();
  if (!address || typeof address === "string")
    throw new Error("Boundary fixture server did not bind a loopback port");
  origin = `http://127.0.0.1:${address.port}`;
});

test.afterAll(async () => {
  await server?.close();
});

for (const [scope, title] of [
  ["page", "页面内容暂时无法显示"],
  ["execution", "执行详情暂时无法显示"],
  ["invocation", "调用记录暂时无法显示"],
]) {
  test(`${scope} rendering failures preserve surrounding controls and recover on retry`, async ({
    page,
  }) => {
    const pageErrors: string[] = [];
    const consoleMessages: string[] = [];
    page.on("pageerror", (error) => pageErrors.push(error.message));
    page.on("console", (message) => consoleMessages.push(message.text()));
    await page.goto(
      `${origin}/tests/fixtures/error-boundary.html?scope=${scope}`,
    );
    await page.getByRole("textbox", { name: "消息输入" }).fill("保留的草稿");
    await page.getByRole("button", { name: "触发显示故障" }).click();
    const fallback = page.getByRole("alert", { name: title });
    await expect(fallback).toBeVisible();
    await expect(fallback).toContainText(
      "11111111-1111-4111-8111-111111111111",
    );
    await expect(fallback).not.toContainText("PRIVATE_");
    await expect(page.getByText("保留的聊天正文")).toBeVisible();
    await expect(page.getByRole("textbox", { name: "消息输入" })).toHaveValue(
      "保留的草稿",
    );
    await page.getByRole("button", { name: "智能体", exact: true }).click();
    await expect(page.getByLabel("导航状态")).toHaveText("智能体");
    await page.getByRole("button", { name: "恢复数据" }).click();
    await expect(fallback).toBeVisible();
    await page.getByRole("button", { name: "重试显示" }).click();
    await expect(page.getByText("当前详情：first")).toBeVisible();
    expect(pageErrors).toEqual([]);
    expect(consoleMessages.join("\n")).not.toContain("PRIVATE_");
  });
}

test("changing the reset target clears a previous rendering failure", async ({
  page,
}) => {
  const pageErrors: string[] = [];
  page.on("pageerror", (error) => pageErrors.push(error.message));
  await page.goto(`${origin}/tests/fixtures/error-boundary.html`);
  await page.getByRole("button", { name: "触发显示故障" }).click();
  await expect(
    page.getByRole("alert", { name: "执行详情暂时无法显示" }),
  ).toBeVisible();
  await page.getByRole("button", { name: "切换目标" }).click();
  await expect(page.getByText("当前详情：second")).toBeVisible();
  await expect(page.getByRole("alert")).toHaveCount(0);
  expect(pageErrors).toEqual([]);
});

test("malformed invocation details remain local to the expanded history", async ({
  page,
}) => {
  const pageErrors: string[] = [];
  page.on("pageerror", (error) => pageErrors.push(error.message));
  await page.route("**/api/agents/*/history/*", (route) =>
    route.fulfill({
      json: {
        agent_name: "测试智能体",
        agent_version: 1,
        call_count: 1,
        attempts: null,
      },
    }),
  );
  await page.goto(`${origin}/tests/fixtures/error-boundary.html?mode=history`);
  const fallback = page.getByRole("alert", {
    name: "调用记录暂时无法显示",
  });
  await expect(fallback).toBeVisible();
  await expect(fallback).toContainText("22222222-2222-4222-8222-222222222222");
  await expect(page.getByText("保留的聊天正文")).toBeVisible();
  await page.getByRole("textbox", { name: "消息输入" }).fill("仍可输入");
  await expect(page.getByRole("textbox", { name: "消息输入" })).toHaveValue(
    "仍可输入",
  );
  expect(pageErrors).toEqual([]);
});

test("the actual app retains its main navigation when page content fails", async ({
  page,
}) => {
  const pageErrors: string[] = [];
  page.on("pageerror", (error) => pageErrors.push(error.message));
  await page.route("**/api/**", (route) => {
    const path = new URL(route.request().url()).pathname;
    return route.fulfill({
      json:
        path === "/api/health"
          ? { active_workers: 0, legacy_live_ready: false }
          : path === "/api/agents"
            ? [null]
            : [],
    });
  });
  await page.goto(`${origin}/tests/fixtures/error-boundary.html?mode=app`);
  const navigation = page.getByRole("navigation", { name: "主导航" });
  await navigation.getByRole("button", { name: "智能体", exact: true }).click();
  await expect(
    page.getByRole("alert", { name: "页面内容暂时无法显示" }),
  ).toBeVisible();
  await expect(navigation).toBeVisible();
  await navigation.getByRole("button", { name: "运行时", exact: true }).click();
  await expect(
    page.getByRole("button", { name: "模型 API", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("alert", { name: "页面内容暂时无法显示" }),
  ).toHaveCount(0);
  expect(pageErrors).toEqual([]);
});
