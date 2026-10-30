import { randomUUID } from "node:crypto";
import { expect, test } from "@playwright/test";

for (const mobile of [false, true])
  test(`real backread opens a fixed deep excerpt and reading coverage (${mobile ? "mobile" : "desktop"})`, async ({
    page,
    request,
  }, testInfo) => {
    const stamp = randomUUID().slice(0, 6),
      errors: string[] = [];
    page.on("pageerror", (error) => errors.push(error.message));
    const channel = await (
      await request.post("/api/channels", {
        data: {
          name: "来源验收" + stamp,
          config: {
            base_url: "http://127.0.0.1:8002/v1",
            default_model: "e2e-attachment-evidence",
            requires_api_key: false,
            streaming: false,
          },
        },
      })
    ).json();
    const actorResponse = await request.post("/api/agents", {
      data: {
        name: "来源角色" + stamp,
        config: {
          instructions: "只使用本次资料并引用实际原文。",
          model: { provider: "channel", channel_id: channel.id },
        },
      },
    });
    expect(actorResponse.ok()).toBeTruthy();
    const actor = await actorResponse.json();
    const created = await request.post("/api/conversations", {
      data: {
        kind: "private",
        title: "阅读与来源" + stamp,
        members: [{ agent_version_id: actor.version_id }],
      },
    });
    expect(created.ok()).toBeTruthy();
    const source = await created.json();
    if (mobile) await page.setViewportSize({ width: 390, height: 844 });
    await page.addInitScript(
      (id) =>
        sessionStorage.setItem(
          "workbench-location",
          JSON.stringify({
            page: "private",
            selected: { workspace: null, private: id },
          }),
        ),
      source.id,
    );
    await page.goto("/");
    const marker = "SECOND_BATCH_MARKER_250000：预算为25万元，仅用于自制验收。";
    await page
      .locator('.composer-shell input[type="file"]')
      .setInputFiles({
        name: "深位置资料.txt",
        mimeType: "text/plain",
        buffer: Buffer.from("A".repeat(16000) + marker, "utf8"),
      });
    await expect(page.getByTestId("selected-attachment")).toContainText(
      "解析可用",
      { timeout: 20000 },
    );
    await page
      .getByRole("textbox", { name: "消息", exact: true })
      .fill("核对后续内容，并给出可定位的来源。");
    await page.getByRole("button", { name: "发送", exact: true }).click();
    await expect
      .poll(
        async () =>
          (await (await request.get(`/api/conversations/${source.id}`)).json())
            .executions[0]?.status,
        { timeout: 25000 },
      )
      .toBe("succeeded");
    const cite = page.locator(".attachment-citation-link");
    await expect(cite).toHaveCount(1);
    await cite.click();
    const quote = page.getByRole("dialog", { name: "引用原文与位置" });
    await expect(quote.locator("mark")).toContainText(marker);
    await expect(quote).toContainText("字符范围 16000");
    await expect(quote).toContainText("结论是否得到原文支持仍需审查");
    await quote.getByText("固定来源信息", { exact: true }).click();
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    ).toBeTruthy();
    await page.screenshot({
      path: testInfo.outputPath("precise-excerpt.png"),
      fullPage: true,
    });
    await quote.getByRole("button", { name: "关闭", exact: true }).click();
    await page
      .getByRole("button", { name: "资料阅读记录", exact: true })
      .last()
      .click();
    const reading = page.getByRole("dialog", { name: "资料阅读记录" });
    await expect(reading).toContainText("已提交模型请求（已收到服务响应）");
    await expect(reading).toContainText("工具已回读原文");
    await reading
      .getByRole("button", {
        name: "查看该步骤累计范围及未载入内容",
        exact: true,
      })
      .first()
      .click();
    await expect(reading).toContainText("尚无提交确认的文字 0 字符");
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    ).toBeTruthy();
    await page.screenshot({
      path: testInfo.outputPath("reading-records.png"),
      fullPage: true,
    });
    await reading.getByRole("button", { name: "关闭", exact: true }).click();
    const after = await (
      await request.get(`/api/conversations/${source.id}`)
    ).json();
    expect(after.executions).toHaveLength(1);
    expect(after.executions[0].used_calls).toBe(2);
    expect(errors).toEqual([]);
  });

test("demo reading records do not claim input was sent to a model", async ({
  page,
  request,
}) => {
  const actor = await (
    await request.post("/api/agents", {
      data: {
        name: "演示阅读" + Date.now(),
        config: { instructions: "验证流程", model: { provider: "demo" } },
      },
    })
  ).json();
  const room = await (
    await request.post("/api/conversations", {
      data: {
        kind: "private",
        title: "演示记录" + Date.now(),
        members: [{ agent_version_id: actor.version_id }],
      },
    })
  ).json();
  await page.addInitScript(
    (id) =>
      sessionStorage.setItem(
        "workbench-location",
        JSON.stringify({
          page: "private",
          selected: { workspace: null, private: id },
        }),
      ),
    room.id,
  );
  await page.goto("/");
  await page
    .locator('.composer-shell input[type="file"]')
    .setInputFiles({
      name: "演示资料.txt",
      mimeType: "text/plain",
      buffer: Buffer.from("自制资料"),
    });
  await expect(page.getByTestId("selected-attachment")).toContainText(
    "解析可用",
    { timeout: 20000 },
  );
  await page
    .getByRole("textbox", { name: "消息", exact: true })
    .fill("查看资料");
  await page.getByRole("button", { name: "发送", exact: true }).click();
  await expect
    .poll(
      async () =>
        (await (await request.get(`/api/conversations/${room.id}`)).json())
          .executions[0]?.status,
    )
    .toBe("succeeded");
  await page
    .getByRole("button", { name: "资料阅读记录", exact: true })
    .last()
    .click();
  const dialog = page.getByRole("dialog", { name: "资料阅读记录" });
  await expect(dialog).toContainText("未发送模型请求／演示执行");
  await expect(dialog).not.toContainText("已提交模型请求（已收到服务响应）");
});
