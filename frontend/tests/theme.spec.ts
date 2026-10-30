import { createSpace, openSpace } from "./helpers";
import { expect, test } from "@playwright/test";

test("theme choice persists across reload and preserves navigation", async ({
  page,
}) => {
  await page.goto("/");
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await page.getByRole("button", { name: "切换浅色主题", exact: true }).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  await page.reload();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  await page
    .getByRole("navigation")
    .getByRole("button", { name: "智能体", exact: true })
    .click();
  await expect(
    page.getByRole("heading", { name: "智能体", exact: true }),
  ).toBeVisible();
  await page.getByRole("button", { name: "切换深色主题", exact: true }).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
});

test("mobile auxiliary navigation is accessible without viewport overflow", async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/");
  await expect(
    page.getByRole("button", { name: "设置", exact: true }),
  ).toBeInViewport();
  await page.getByRole("button", { name: "设置", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "设置", exact: true }),
  ).toBeVisible();
  await page.getByRole("button", { name: "切换浅色主题", exact: true }).click();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBeTruthy();
});

test("short workspace keeps messages readable and its drawer dismissible", async ({
  page,
  request,
}, testInfo) => {
  const title = "短窗口" + Date.now();
  await createSpace(request, title, ["A"]);
  await page.setViewportSize({ width: 720, height: 480 });
  await openSpace(page, title);
  await expect(
    page.getByRole("button", { name: "展开会话列表", exact: true }),
  ).toBeVisible();
  const stream = await page.locator(".message-stream").boundingBox();
  await page.screenshot({
    path: testInfo.outputPath("short-workspace.png"),
    fullPage: true,
  });
  expect(stream!.height).toBeGreaterThanOrEqual(180);
  await expect(
    page.getByRole("textbox", { name: "消息", exact: true }),
  ).toBeInViewport();
  await page.getByRole("button", { name: "展开会话列表", exact: true }).click();
  await expect(
    page.getByRole("complementary", { name: "项目与任务列表", exact: true }),
  ).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(
    page.getByRole("button", { name: "展开会话列表", exact: true }),
  ).toBeFocused();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBeTruthy();
});
