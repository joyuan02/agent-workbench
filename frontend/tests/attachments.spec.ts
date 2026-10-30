import { expect, test } from "@playwright/test";
import { readFile } from "node:fs/promises";
import { createAgent } from "./helpers";

test("a real text upload parses without starting a task, then freezes its selected version on manual send", async ({
  page,
  request,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  const agent = await createAgent(request, "附件真实链路" + Date.now());
  const created = await request.post("/api/conversations", {
    data: {
      kind: "private",
      title: "文本附件验收" + Date.now(),
      members: [{ agent_version_id: agent.version_id }],
    },
  });
  expect(created.ok()).toBeTruthy();
  const source = await created.json();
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
  await expect(
    page.getByRole("heading", { name: source.title, exact: true }),
  ).toBeVisible();
  const content =
    "附件基准：客户编号 MAC-0107。\n第二行说明：这是隔离测试资料，不是真实用户文档。\n";
  const original = Buffer.from(content, "utf8");
  await page.locator('.composer-shell input[type="file"]').setInputFiles({
    name: "输入资料.txt",
    mimeType: "text/plain",
    buffer: original,
  });
  await expect(page.getByTestId("selected-attachment")).toContainText(
    "解析可用",
    { timeout: 20000 },
  );
  const before = await (
    await request.get(`/api/conversations/${source.id}`)
  ).json();
  expect(before.executions).toHaveLength(0);
  expect(before.messages).toHaveLength(0);
  const listed = await (
    await request.get(`/api/conversations/${source.id}/attachments`)
  ).json();
  expect(listed).toHaveLength(1);
  const attachment = listed[0];
  expect(attachment.status).toBe("ready");
  expect(attachment.representation.id).toMatch(/^[a-f0-9-]{36}$/);
  await page.getByRole("button", { name: "预览与范围" }).click();
  await expect(
    page.getByRole("dialog").getByLabel("附件解析内容"),
  ).toContainText("客户编号 MAC-0107");
  await expect(page.getByRole("dialog")).toContainText(
    "解析可用不代表模型已读取",
  );
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "关闭", exact: true })
    .click();
  const downloading = page.waitForEvent("download");
  await page
    .getByTestId("selected-attachment")
    .getByRole("button", { name: "原件", exact: true })
    .click();
  const download = await downloading;
  expect(download.suggestedFilename()).toBe("输入资料.txt");
  expect(await readFile((await download.path())!)).toEqual(original);
  await page
    .getByRole("textbox", { name: "消息", exact: true })
    .fill("请阅读本次明确引用的资料，并说明能够验证的内容。");
  await page.getByRole("button", { name: "发送", exact: true }).click();
  await expect(page.getByTestId("message-attachment")).toContainText(
    "输入资料.txt",
  );
  await expect
    .poll(
      async () =>
        (await (await request.get(`/api/conversations/${source.id}`)).json())
          .executions[0]?.status,
    )
    .toBe("succeeded");
  const after = await (
    await request.get(`/api/conversations/${source.id}`)
  ).json();
  const user = after.messages.find(
    (message: { role: string }) => message.role === "user",
  );
  expect(user.attachment_refs).toHaveLength(1);
  expect(user.attachment_refs[0]).toMatchObject({
    attachment_id: attachment.id,
    version_id: attachment.version_id,
    version: 1,
    representation_id: attachment.representation.id,
    include_images: false,
  });
  await expect(page.getByTestId("message-attachment")).toContainText(
    "资料阅读记录",
  );
  await page.reload();
  await expect(page.getByTestId("message-attachment")).toContainText(
    "输入资料.txt",
  );
  await expect(page.getByTestId("selected-attachment")).toHaveCount(0);
  expect(errors).toEqual([]);
});
