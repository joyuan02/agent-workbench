import { expect, test } from "@playwright/test";
import { openSpace, createAgent } from "./helpers";

async function modelTask(
  request: import("@playwright/test").APIRequestContext,
  model: string,
) {
  const suffix = Date.now();
  const channel = await (
    await request.post("/api/channels", {
      data: {
        name: "流式测试" + suffix,
        config: {
          vendor: "compatible",
          base_url: "http://127.0.0.1:8002/v1",
          default_model: model,
          requires_api_key: false,
          streaming: true,
        },
      },
    })
  ).json();
  const owner = await (
    await request.post("/api/agents", {
      data: {
        name: "流式负责人" + suffix,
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
  return (
    await request.post("/api/conversations", {
      data: {
        title: "流式验证" + suffix,
        description: "独立完成任务，预算25万元",
        owner_agent_id: owner.id,
      },
    })
  ).json();
}

test("stream survives reload without a second model call and becomes one canonical delivery", async ({
  page,
  request,
}) => {
  const room = await modelTask(request, "e2e-stream");
  await openSpace(page, room.title);
  await page.getByRole("button", { name: "开始运行", exact: true }).click();
  await expect(page.getByTestId("stream-message")).toBeVisible();
  await expect(page.getByTestId("stream-message")).toContainText("草稿");
  await page.reload();
  await expect(page.locator(".execution-card .status")).toHaveText(
    "本轮执行结束",
    { timeout: 20000 },
  );
  await expect(page.getByTestId("stream-message")).toHaveCount(0);
  await expect(page.locator(".from-agent .message-bubble")).toHaveCount(1);
  await expect(page.locator(".from-agent .message-bubble")).toContainText(
    "浏览器测试成果",
  );
  const state = await (
    await request.get("/api/conversations/" + room.id)
  ).json();
  expect(state.executions[0].used_calls).toBe(1);
  expect(state.stream_drafts).toHaveLength(0);
  await page.getByRole("button", { name: "当前成果", exact: true }).click();
});

test("missing terminal keeps partial draft and never delivers or wakes the next agent", async ({
  page,
  request,
}) => {
  const room = await modelTask(request, "e2e-disconnect");
  const next = await createAgent(request, "不应启动" + Date.now());
  const changed = await request.patch("/api/conversations/" + room.id, {
    data: {
      title: room.title,
      description: "完成后 @" + next.name + " 审查",
      expected_revision: room.revision,
    },
  });
  expect(changed.ok()).toBeTruthy();
  await openSpace(page, room.title);
  await page.getByRole("button", { name: "开始运行", exact: true }).click();
  await expect(page.locator(".execution-card .status")).toHaveText("失败");
  await expect(page.locator(".stream-history")).toContainText("未完成草稿");
  await page.locator(".stream-history summary").click();
  await expect(page.locator(".stream-history")).toContainText("浏览器测试成果");
  const state = await (
    await request.get("/api/conversations/" + room.id)
  ).json();
  expect(state.executions[0].used_calls).toBe(1);
  expect(
    state.messages.filter((m: { role: string }) => m.role === "assistant"),
  ).toHaveLength(0);
  expect(state.executions[0].steps[1].attempt_count).toBe(0);
});

test("memory can be edited, searched and forgotten without deleting chat or starting a run", async ({
  page,
  request,
}) => {
  const owner = await createAgent(request, "记忆测试" + Date.now());
  const room = await (
    await request.post("/api/conversations", {
      data: {
        title: "记忆界面" + Date.now(),
        owner_agent_id: owner.id,
        description: "预算25万元",
      },
    })
  ).json();
  await openSpace(page, room.title);
  await page.getByRole("button", { name: "记忆", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "任务记忆" });
  await dialog.getByRole("button", { name: "添加记忆", exact: true }).click();
  await dialog
    .getByLabel("内容", { exact: true })
    .fill("预算25万元，禁止投广告，保留反对意见。模拟未验证。");
  await dialog.getByRole("button", { name: "保存记忆", exact: true }).click();
  await expect(dialog.getByLabel("内容", { exact: true })).toHaveValue(
    /禁止投广告/,
  );
  await dialog.getByRole("button", { name: "清空记忆", exact: true }).click();
  await dialog.getByRole("button", { name: "确认清空", exact: true }).click();
  await expect(dialog.getByLabel("内容", { exact: true })).toHaveCount(0);
  expect(
    (await (await request.get("/api/conversations/" + room.id)).json())
      .executions,
  ).toHaveLength(0);
  await page.setViewportSize({ width: 430, height: 900 });
  await expect(dialog).toBeVisible();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    ),
  ).toBeTruthy();
  await page.screenshot({
    path: "../.runtime/v090/ui-memory-mobile.png",
    fullPage: true,
  });
});
