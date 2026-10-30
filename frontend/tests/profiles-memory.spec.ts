import { expect, test } from "@playwright/test";
import { createAgent, openSpace } from "./helpers";
test("model switch exposes actual range and requires explicit smaller target adjustment", async ({
  page,
  request,
}) => {
  const name = "能力范围" + Date.now();
  const channel = await (
    await request.post("/api/channels", {
      data: {
        name,
        config: {
          base_url: "http://127.0.0.1:8002/v1",
          default_model: "large",
          requires_api_key: false,
          model_profiles: [
            { model: "small", context_tokens: 8192, max_output_tokens: 3000 },
            {
              model: "large",
              context_tokens: 1000000,
              max_output_tokens: 100000,
            },
          ],
        },
      },
    })
  ).json();
  const agent = await (
    await request.post("/api/agents", {
      data: {
        name,
        config: {
          instructions: "完成任务",
          model: {
            provider: "channel",
            channel_id: channel.id,
            model: "large",
            max_output_tokens: 9000,
          },
        },
      },
    })
  ).json();
  await page.goto("/");
  await page.getByRole("button", { name: "智能体", exact: true }).click();
  await page
    .locator(".role-row")
    .filter({ hasText: name })
    .getByRole("button", { name: "编辑", exact: true })
    .click();
  const dialog = page.getByRole("dialog");
  await expect(
    dialog.getByLabel("生成 Token 目标", { exact: true }),
  ).toHaveAttribute("max", "100000");
  await dialog.getByLabel("模型名称", { exact: true }).fill("small");
  await expect(
    dialog.getByLabel("生成 Token 目标", { exact: true }),
  ).toHaveAttribute("max", "3000");
  await expect(
    dialog.getByLabel("生成 Token 目标", { exact: true }),
  ).toHaveValue("9000");
  await dialog
    .getByRole("button", { name: "调整为 3000", exact: true })
    .click();
  await expect(
    dialog.getByLabel("生成 Token 目标", { exact: true }),
  ).toHaveValue("3000");
  await page.screenshot({
    path: "../.runtime/v0100/ui-model-profile.png",
    fullPage: true,
  });
  await dialog.getByRole("button", { name: "发布新版本", exact: true }).click();
  await expect(dialog).toHaveCount(0);
  const changed = await (await request.get("/api/agents")).json();
  expect(
    changed.find((a: { id: string }) => a.id === agent.id).config.model
      .max_output_tokens,
  ).toBe(3000);
});
test("adopt message with sources, list task artifacts and record human review", async ({
  page,
  request,
}) => {
  const owner = await createAgent(request, "采纳负责人" + Date.now());
  const room = await (
    await request.post("/api/conversations", {
      data: {
        title: "采纳验证" + Date.now(),
        owner_agent_id: owner.id,
        description: "请交付分析正文",
      },
    })
  ).json();
  await openSpace(page, room.title);
  await page.getByRole("button", { name: "开始运行", exact: true }).click();
  await expect(page.locator(".execution-card .status")).toHaveText(
    "本轮执行结束",
  );
  await page
    .locator(".from-agent")
    .getByRole("button", { name: "采纳到记忆", exact: true })
    .click();
  const adopt = page.getByRole("dialog", { name: "采纳到任务记忆" });
  await adopt.getByLabel("类型", { exact: true }).selectOption("decision");
  await adopt.getByRole("button", { name: "采纳", exact: true }).click();
  await expect(adopt).toHaveCount(0);
  await page.getByRole("button", { name: "记忆", exact: true }).click();
  const memory = page.getByRole("dialog", { name: "任务记忆" });
  await expect(memory.getByLabel("内容", { exact: true })).toHaveValue(
    /演示回复/,
  );
  expect(
    await memory.getByLabel("已关联来源", { exact: true }).inputValue(),
  ).not.toBe("");
  await page.setViewportSize({ width: 430, height: 900 });
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBeTruthy();
  await page.screenshot({
    path: "../.runtime/v0100/ui-memory-adoption-mobile.png",
    fullPage: true,
  });
  await memory.getByRole("button", { name: "关闭", exact: true }).click();
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.getByRole("button", { name: "当前成果", exact: true }).click();
  const artifacts = page.getByRole("dialog", { name: "任务成果" });
  await expect(
    artifacts.getByRole("button", { name: "下载完整正文", exact: true }),
  ).toHaveCount(1);
  await artifacts.getByRole("button", { name: "关闭", exact: true }).click();
  await page
    .locator(".from-agent")
    .getByRole("button", { name: "正文与版本", exact: true })
    .click();
  const delivery = page.getByRole("dialog", { name: "正文与版本" });
  await delivery
    .getByRole("button", { name: "人工审查通过", exact: true })
    .click();
  await expect(delivery).toContainText("人工审查：已通过");
});
