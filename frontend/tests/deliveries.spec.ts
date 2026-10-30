import { expect, test } from "@playwright/test";
import { createAgent, openSpace } from "./helpers";

test("full body survives tool acknowledgement and supports explicit notes, provenance and versions", async ({
  page,
  request,
}) => {
  const suffix = Date.now();
  const target = await createAgent(request, "意见接收" + suffix);
  const channel = await (
    await request.post("/api/channels", {
      data: {
        name: "交付模拟" + suffix,
        config: {
          vendor: "compatible",
          base_url: "http://127.0.0.1:8002/v1",
          default_model: "e2e-body-tool",
          requires_api_key: false,
        },
      },
    })
  ).json();
  const owner = await (
    await request.post("/api/agents", {
      data: {
        name: "交付负责人" + suffix,
        config: {
          instructions: "直接交付完整正文",
          model: {
            provider: "channel",
            channel_id: channel.id,
            max_output_tokens: 6000,
          },
        },
      },
    })
  ).json();
  const permission = await request.put("/api/permissions/agents/" + owner.id, {
    data: {
      expected_revision: 0,
      config: { rules: { "agents.read": { mode: "allow", scope: "all" } } },
    },
  });
  expect(permission.ok()).toBeTruthy();
  const room = await (
    await request.post("/api/conversations", {
      data: {
        title: "正文回归" + suffix,
        owner_agent_id: owner.id,
        description: "形成策略 E2E_MENTION:" + target.name,
        run_settings: { max_calls: 8 },
      },
    })
  ).json();
  await openSpace(page, room.title);
  await page.getByRole("button", { name: "开始运行", exact: true }).click();
  await expect(page.locator(".execution-card .status")).toHaveText(
    "本轮执行结束",
  );
  const bubble = page.locator(".from-agent .message-bubble");
  await expect(bubble).toContainText("候选策略 S1");
  await expect(bubble).not.toContainText("PRIVATE-E2E-REASONING");
  await expect(bubble).not.toContainText("publish_draft");
  await expect(page.locator(".task-controls")).toContainText("自定义限制");
  const current = await (
    await request.get("/api/conversations/" + room.id)
  ).json();
  const message = current.messages.find(
    (m: { role: string }) => m.role === "assistant",
  );
  const artifact = await (
    await request.get("/api/artifacts/" + message.artifact_id)
  ).json();
  expect(artifact.content).toBe(message.content);
  const downloaded = await request.get(
    "/api/artifacts/" + message.artifact_id + "/download",
  );
  expect(await downloaded.text()).toBe(message.content);
  await bubble
    .getByRole("button", { name: "@" + target.name, exact: true })
    .click();
  const forward = page.getByRole("dialog", { name: "转交意见" });
  await expect(forward.getByLabel("接收智能体")).toHaveValue(target.id);
  await expect(forward).toContainText("不会新建执行");
  await forward.getByLabel("转交内容").fill("请核对15人的队列口径");
  await forward.getByRole("button", { name: "确认转交", exact: true }).click();
  await expect(bubble.locator(".note-receipts")).toContainText("已排队");
  expect(
    (await (await request.get("/api/conversations/" + room.id)).json())
      .executions,
  ).toHaveLength(1);
  await bubble.getByRole("button", { name: "正文与版本", exact: true }).click();
  const versions = page.getByRole("dialog", { name: "正文与版本" });
  await expect(versions).toContainText("候选策略 S1");
  await versions.getByText("依据与计算 · 0", { exact: true }).click();
  await versions.getByLabel("依据类型").selectOption("calculation");
  await versions.getByLabel("对应内容").fill("注册未留存人数");
  await versions
    .getByLabel("来源、口径或修订说明")
    .fill("20人注册、5人留存，需确认同一队列");
  await versions.getByLabel("算式", { exact: true }).fill("20-5");
  await versions.getByRole("button", { name: "添加标记", exact: true }).click();
  await expect(versions.locator(".evidence-item")).toContainText(
    "15 · 算术已核对",
  );
  await versions
    .getByRole("tab", { name: "调用 1 · 正文草稿", exact: true })
    .click();
  await versions
    .getByRole("button", { name: "将此草稿确认为正文", exact: true })
    .click();
  await versions
    .getByRole("button", { name: "确认发布新版本", exact: true })
    .click();
  await expect(
    versions.getByRole("tab", { name: "v2 · 当前", exact: true }),
  ).toBeVisible();
  await versions.getByRole("button", { name: "关闭", exact: true }).click();
  await expect(page.locator(".from-agent .delivery-label")).toHaveText([
    "v1 · 历史版本",
    "v2 · 正式正文",
  ]);
  await page.screenshot({
    path: "../.runtime/v080/ui-delivery.png",
    fullPage: true,
  });
});

test("Kimi preset has matching endpoint, protocol and model controls", async ({
  page,
}) => {
  await page.setViewportSize({ width: 430, height: 900 });
  await page.goto("/");
  await page.getByRole("button", { name: "运行时", exact: true }).click();
  await page.getByRole("button", { name: "添加运行时", exact: true }).click();
  await page.getByLabel("服务类型", { exact: true }).selectOption("kimi");
  await expect(page.getByLabel("API 基础地址", { exact: true })).toHaveValue(
    "https://api.moonshot.cn/v1",
  );
  await expect(page.getByLabel("默认模型", { exact: true })).toHaveValue(
    "kimi-k2.6",
  );
  await expect(page.getByLabel("接口协议", { exact: true })).toHaveValue(
    "chat_completions",
  );
  await expect(page.getByLabel("接口协议", { exact: true })).toBeDisabled();
  await page.getByText("请求参数", { exact: true }).click();
  await expect(page.getByLabel("思考模式参数", { exact: true })).toHaveValue(
    "default",
  );
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBeTruthy();
  await page.screenshot({
    path: "../.runtime/v080/ui-kimi-mobile.png",
    fullPage: true,
  });
});
