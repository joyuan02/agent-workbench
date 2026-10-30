import { expect, test, type Page, type Route } from "@playwright/test";
import { randomUUID } from "node:crypto";
import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import react from "@vitejs/plugin-react";
import { createServer, type ViteDevServer } from "vite";
import type { AttachmentSummary } from "../src/attachments/types";

let server: ViteDevServer;
let origin: string;
const first = "11111111-1111-4111-8111-111111111111";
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
    throw new Error("Attachment fixture did not bind loopback");
  origin = `http://127.0.0.1:${address.port}`;
});
test.afterAll(async () => {
  await server?.close();
});

async function setup(page: Page, query = "") {
  const state = {
    removals: [] as Record<string, unknown>[],
    referenced: false,
    reuse: false,
    ready: false,
    zipReady: false,
    uploads: [] as AttachmentSummary[],
    sent: [] as Record<string, unknown>[],
    actions: [] as Record<string, unknown>[],
    errors: [] as string[],
    headers: [] as string[],
    hold: null as Promise<void> | null,
  };
  page.on("pageerror", (error) => state.errors.push(error.message));
  const projection = (item: AttachmentSummary): AttachmentSummary => {
    const status =
      item.format === "zip" && !state.zipReady
        ? "needs_selection"
        : state.ready
          ? "ready"
          : "queued";
    return {
      ...item,
      revision: 1,
      referenced: state.referenced,
      status,
      representation:
        status === "queued"
          ? null
          : {
              id: item.representation!.id,
              sha256: "b".repeat(64),
              status,
              coverage: { text_complete: status === "ready" },
              warnings: [],
              page_count: item.format === "pdf" ? 2 : null,
            },
      job: {
        ...item.job!,
        status: status === "queued" ? "queued" : "succeeded",
        revision: status === "queued" ? 1 : 2,
      },
    };
  };
  await page.route("**/api/**", async (route: Route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === "/api/channels") return route.fulfill({ json: [] });
    if (path === "/api/attachment-environment")
      return route.fulfill({
        json: {
          checks: [
            {
              id: "pdf",
              label: "PDF / 扫描页",
              ready: true,
              message: "本机离线模型已检查",
            },
            {
              id: "doc",
              label: "旧 DOC 转换",
              ready: false,
              message: "请打开 Docker Desktop 并等待 Engine running",
            },
          ],
        },
      });
    if (/\/attachments\/[^/]+\/removal$/.test(path)) {
      const data = route.request().postDataJSON();
      state.removals.push(data);
      const index = state.uploads.findIndex((item) => path.includes(item.id));
      const item = state.uploads[index];
      state.uploads.splice(index, 1);
      return route.fulfill({
        json: {
          id: item.id,
          state: data.action === "hide" ? "hidden" : "deleting",
        },
      });
    }
    if (path === "/api/health")
      return route.fulfill({ json: { legacy_live_ready: false } });
    if (/\/conversations\/[^/]+\/attachments$/.test(path)) {
      const conversationId = path.split("/")[3];
      if (route.request().method() === "GET")
        return route.fulfill({
          json: state.uploads
            .filter((item) => item.conversation_id === conversationId)
            .map(projection),
        });
      const body = route.request().postDataBuffer()?.toString("utf8") ?? "";
      const name = /filename="([^"]+)"/.exec(body)?.[1] ?? "unknown.txt";
      const format = name.split(".").pop()!.toLowerCase();
      const item: AttachmentSummary = {
        id: randomUUID(),
        conversation_id: conversationId,
        name,
        version_id: randomUUID(),
        version: 1,
        sha256: "a".repeat(64),
        size: 20,
        mime:
          format === "png"
            ? "image/png"
            : format === "pdf"
              ? "application/pdf"
              : "text/plain",
        format,
        status: "queued",
        representation: {
          id: randomUUID(),
          sha256: "b".repeat(64),
          status: "ready",
          coverage: {},
          warnings: [],
        },
        job: { id: randomUUID(), revision: 1, status: "queued", error: null },
      };
      if (state.reuse && state.uploads.length)
        return route.fulfill({
          status: 201,
          json: { ...projection(state.uploads[0]), reused: true },
        });
      state.uploads.push(item);
      state.headers.push(route.request().headers().authorization ?? "");
      if (state.hold) await state.hold;
      try {
        await route.fulfill({ status: 201, json: projection(item) });
      } catch {
        /* The client may have explicitly cancelled this request. */
      }
      return;
    }
    if (/\/conversations\/[^/]+\/messages$/.test(path)) {
      state.sent.push(route.request().postDataJSON());
      return route.fulfill({ status: 202, json: { id: randomUUID() } });
    }
    if (/\/attachment-jobs\/[^/]+\/actions$/.test(path)) {
      const action = route.request().postDataJSON();
      state.actions.push(action);
      const item = state.uploads.find((value) => path.includes(value.job!.id))!;
      state.ready = true;
      state.zipReady = true;
      item.representation!.id = randomUUID();
      return route.fulfill({
        json: {
          id: item.job!.id,
          revision: 3,
          status: "queued",
          version: {
            ...projection(item),
            status: "queued",
            job: { ...item.job!, status: "queued", revision: 3 },
          },
        },
      });
    }
    const item = state.uploads.find((value) => path.includes(value.id));
    if (item && /\/manifest$/.test(path)) {
      return route.fulfill({
        json: {
          attachment_id: item.id,
          version_id: item.version_id,
          representation_id: item.representation!.id,
          sha256: "b".repeat(64),
          format: item.format,
          segments:
            item.format === "zip"
              ? [
                  {
                    id: "member-one",
                    kind: "archive_member",
                    locator: { member: "folder/input.txt" },
                    text_length: 20,
                  },
                ]
              : [
                  {
                    id: "part-one",
                    kind: "text",
                    locator: { start_line: 1 },
                    text_length: 20,
                  },
                  {
                    id: "part-two",
                    kind: "text",
                    locator: { start_line: 2 },
                    text_length: 20,
                  },
                ],
          assets: [],
          coverage: { complete: true },
          warnings: [],
          status: projection(item).status,
        },
      });
    }
    if (item && /\/content$/.test(path))
      return route.fulfill({
        json: {
          attachment_id: item.id,
          version_id: item.version_id,
          representation_id: item.representation!.id,
          segments: [
            {
              id: "part-one",
              kind: "text",
              locator: { start_line: 1 },
              text: "明确的原文资料",
            },
          ],
          next_cursor: null,
          complete: true,
        },
      });
    if (item && /\/original$/.test(path)) {
      state.headers.push(route.request().headers().authorization ?? "");
      if (item.mime === "image/png")
        return route.fulfill({
          contentType: "image/png",
          body: Buffer.from(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aJ8kAAAAASUVORK5CYII=",
            "base64",
          ),
        });
      return route.fulfill({
        contentType: "text/plain",
        body: "original bytes\n",
      });
    }
    return route.fulfill({
      status: 404,
      json: { message: "Fixture route unavailable" },
    });
  });
  await page.goto(origin + "/tests/fixtures/attachments.html" + query);
  await expect(
    page.getByRole("textbox", { name: "消息", exact: true }),
  ).toBeVisible();
  return state;
}

test("multi-file uploads stay drafts until parsing is ready and the user sends", async ({
  page,
}) => {
  const state = await setup(page);
  await page.locator('input[type="file"]').setInputFiles([
    { name: "first.txt", mimeType: "text/plain", buffer: Buffer.from("first") },
    {
      name: "second.pdf",
      mimeType: "application/pdf",
      buffer: Buffer.from("pdf fixture"),
    },
  ]);
  await expect(page.getByTestId("selected-attachment")).toHaveCount(2);
  await page
    .getByRole("textbox", { name: "消息", exact: true })
    .fill("阅读附件并说明依据");
  await page.getByRole("button", { name: "发送", exact: true }).click();
  expect(state.sent).toHaveLength(0);
  await expect(
    page.getByText("草稿已保留在当前会话；附件就绪后请再次点击发送。", {
      exact: true,
    }),
  ).toBeVisible();
  state.ready = true;
  await expect(
    page.getByTestId("selected-attachment").filter({ hasText: "解析可用" }),
  ).toHaveCount(2);
  expect(state.sent).toHaveLength(0);
  await page.getByRole("button", { name: "发送", exact: true }).click();
  await expect(page.getByLabel("已发送数量")).toHaveText("1");
  expect(state.sent[0].attachment_refs).toHaveLength(2);
  for (const ref of state.sent[0].attachment_refs as {
    version_id: string;
    representation_id: string;
    include_images: boolean;
  }[]) {
    expect(ref.version_id).toMatch(/^[a-f0-9-]{36}$/);
    expect(ref.representation_id).toMatch(/^[a-f0-9-]{36}$/);
    expect(ref.include_images).toBe(false);
  }
  expect(state.errors).toEqual([]);
});

test("directory selection is sent as a frozen selector and original bytes download with authentication", async ({
  page,
}) => {
  await page.addInitScript(() =>
    sessionStorage.setItem("workbench-access-token", "fixture-token"),
  );
  const state = await setup(page);
  state.ready = true;
  await page.locator('input[type="file"]').setInputFiles({
    name: "source.txt",
    mimeType: "text/plain",
    buffer: Buffer.from("source"),
  });
  await expect(page.getByTestId("selected-attachment")).toHaveCount(1);
  await page.getByRole("button", { name: "预览与范围" }).click();
  const dialog = page.getByRole("dialog");
  await expect(
    dialog.getByText("明确的原文资料", { exact: true }),
  ).toBeVisible();
  await dialog.getByRole("button", { name: "目录与引用范围" }).click();
  await dialog
    .locator('.attachment-directory input[type="checkbox"]')
    .nth(1)
    .check();
  await dialog.getByRole("button", { name: "使用所选范围" }).click();
  await expect(page.getByTestId("selected-attachment")).toContainText(
    "1 个片段",
  );
  const downloadEvent = page.waitForEvent("download");
  await page
    .getByTestId("selected-attachment")
    .getByRole("button", { name: "原件", exact: true })
    .click();
  const download = await downloadEvent;
  expect(download.suggestedFilename()).toBe("source.txt");
  expect(await readFile((await download.path())!, "utf8")).toBe(
    "original bytes\n",
  );
  await page
    .getByRole("textbox", { name: "消息", exact: true })
    .fill("只读选定片段");
  await page.getByRole("button", { name: "发送", exact: true }).click();
  await expect(page.getByLabel("已发送数量")).toHaveText("1");
  expect(
    (state.sent[0].attachment_refs as { selector: unknown }[])[0].selector,
  ).toEqual({ segment_ids: ["part-two"] });
  expect(
    state.headers.every((header) => header === "Bearer fixture-token"),
  ).toBe(true);
  expect(state.errors).toEqual([]);
});

test("switching conversations aborts an upload and keeps its result out of the new draft", async ({
  page,
}) => {
  const state = await setup(page);
  let release!: () => void;
  state.hold = new Promise<void>((resolve) => {
    release = resolve;
  });
  await page
    .getByRole("textbox", { name: "消息", exact: true })
    .fill("会话 A 的草稿");
  await page.locator('input[type="file"]').setInputFiles({
    name: "a-only.txt",
    mimeType: "text/plain",
    buffer: Buffer.from("A private source"),
  });
  await expect(page.getByTestId("attachment-upload")).toBeVisible();
  await page.getByRole("button", { name: "切换会话" }).click();
  await expect(page.getByLabel("当前会话")).toHaveText("会话 B");
  await page
    .getByRole("textbox", { name: "消息", exact: true })
    .fill("会话 B 的草稿");
  release();
  await expect(page.getByTestId("selected-attachment")).toHaveCount(0);
  await expect(page.getByLabel("会话附件")).not.toContainText("a-only.txt");
  expect(state.sent).toHaveLength(0);
  await page.getByRole("button", { name: "切换会话" }).click();
  await expect(
    page.getByRole("textbox", { name: "消息", exact: true }),
  ).toHaveValue("会话 A 的草稿");
  expect(state.errors).toEqual([]);
});

test("cancelling an in-flight upload never creates a selected reference", async ({
  page,
}) => {
  const state = await setup(page);
  let release!: () => void;
  state.hold = new Promise<void>((resolve) => {
    release = resolve;
  });
  await page.locator('input[type="file"]').setInputFiles({
    name: "cancel.txt",
    mimeType: "text/plain",
    buffer: Buffer.from("cancel"),
  });
  await page.getByRole("button", { name: "取消上传", exact: true }).click();
  release();
  await expect(page.getByTestId("attachment-upload")).toContainText(
    "上传已取消",
  );
  await expect(page.getByTestId("selected-attachment")).toHaveCount(0);
  expect(state.sent).toHaveLength(0);
  expect(state.errors).toEqual([]);
});

test("drop and image paste use the shared upload path without auto-sending", async ({
  page,
}) => {
  const state = await setup(page);
  state.ready = true;
  await page.locator(".composer-shell").evaluate((node) => {
    const transfer = new DataTransfer();
    transfer.items.add(new File(["drop"], "drop.txt", { type: "text/plain" }));
    node.dispatchEvent(
      new DragEvent("drop", {
        dataTransfer: transfer,
        bubbles: true,
        cancelable: true,
      }),
    );
  });
  await page
    .getByRole("textbox", { name: "消息", exact: true })
    .evaluate((node) => {
      const transfer = new DataTransfer();
      transfer.items.add(
        new File(["image"], "pasted.png", { type: "image/png" }),
      );
      node.dispatchEvent(
        new ClipboardEvent("paste", {
          clipboardData: transfer,
          bubbles: true,
          cancelable: true,
        }),
      );
    });
  await expect(page.getByTestId("selected-attachment")).toHaveCount(2);
  expect(state.uploads.map((item) => item.name).sort()).toEqual([
    "drop.txt",
    "pasted.png",
  ]);
  expect(state.sent).toHaveLength(0);
  expect(state.errors).toEqual([]);
});

test("raster preview uses an authenticated blob and visual input stays an explicit request", async ({
  page,
}) => {
  const state = await setup(page);
  state.ready = true;
  await page.locator('input[type="file"]').setInputFiles({
    name: "preview.png",
    mimeType: "image/png",
    buffer: Buffer.from("fixture"),
  });
  await expect(page.getByTestId("selected-attachment")).toHaveCount(1);
  await expect(page.getByLabel("分析图片与图表", { exact: true })).not.toBeChecked();
  await page.getByLabel("分析图片与图表", { exact: true }).check();
  await expect(
    page.getByText("图片分析需要先在", { exact: false }),
  ).toBeVisible();
  await page.getByRole("button", { name: "预览与范围" }).click();
  const image = page
    .getByRole("dialog")
    .getByRole("img", { name: "preview.png" });
  await expect(image).toBeVisible();
  await expect
    .poll(async () =>
      image.evaluate((node: HTMLImageElement) => node.naturalWidth),
    )
    .toBe(1);
  expect(await image.getAttribute("src")).toMatch(/^blob:/);
  expect(state.sent).toHaveLength(0);
  expect(state.errors).toEqual([]);
});

test("archive member selection reparses explicitly and follows the new representation only in the draft", async ({
  page,
}) => {
  const state = await setup(page);
  await page.locator('input[type="file"]').setInputFiles({
    name: "archive.zip",
    mimeType: "application/zip",
    buffer: Buffer.from("zip"),
  });
  await expect(page.getByTestId("selected-attachment")).toContainText(
    "请选择解析范围",
  );
  await page.getByRole("button", { name: "预览与范围" }).click();
  const dialog = page.getByRole("dialog");
  await expect(
    dialog.getByText("成员 folder/input.txt", { exact: true }),
  ).toBeVisible();
  await dialog.locator('.attachment-directory input[type="checkbox"]').check();
  await expect(
    dialog.getByRole("textbox", { name: "归档成员范围" }),
  ).toHaveValue("folder/input.txt");
  await dialog.getByRole("button", { name: "解析所选成员" }).click();
  await expect.poll(() => state.actions.length).toBe(1);
  expect(state.actions[0]).toMatchObject({
    action: "retry",
    options: { zip_members: ["folder/input.txt"] },
  });
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "关闭", exact: true })
    .click();
  await expect(page.getByTestId("selected-attachment")).toContainText(
    "解析可用",
  );
  expect(state.sent).toHaveLength(0);
  await page
    .getByRole("textbox", { name: "消息", exact: true })
    .fill("阅读选中的归档成员");
  await page.getByRole("button", { name: "发送", exact: true }).click();
  await expect(page.getByLabel("已发送数量")).toHaveText("1");
  expect(
    (state.sent[0].attachment_refs as { representation_id: string }[])[0]
      .representation_id,
  ).toBe(state.uploads[0].representation!.id);
  expect(state.errors).toEqual([]);
});

test("legacy Material references still submit alongside the new default empty collection", async ({
  page,
}) => {
  const state = await setup(page, "?legacy=1");
  await expect(page.getByText("旧文本材料", { exact: true })).toBeVisible();
  await page
    .getByRole("textbox", { name: "消息", exact: true })
    .fill("阅读旧材料");
  await page.getByRole("button", { name: "发送", exact: true }).click();
  await expect(page.getByLabel("已发送数量")).toHaveText("1");
  expect(state.sent[0].material_ids).toEqual([
    "dddddddd-dddd-4ddd-8ddd-dddddddddddd",
  ]);
  expect(state.sent[0].attachment_refs).toEqual([]);
  expect(state.errors).toEqual([]);
});

test("unused uploaded files can be deleted without sending a message", async ({
  page,
}) => {
  const state = await setup(page);
  state.ready = true;
  await page.locator('input[type="file"]').setInputFiles({
    name: "delete-me.md",
    mimeType: "text/markdown",
    buffer: Buffer.from("owned fixture"),
  });
  await expect(page.getByTestId("selected-attachment")).toHaveCount(1);
  await page.getByText("选择已有附件", { exact: false }).click();
  await page.getByRole("button", { name: "删除", exact: true }).click();
  await expect(page.getByRole("dialog")).toContainText(
    "删除后无法从本会话恢复",
  );
  await page.getByRole("button", { name: "确认删除附件", exact: true }).click();
  await expect(page.getByTestId("selected-attachment")).toHaveCount(0);
  await expect(
    page.getByText("本会话尚无附件", { exact: false }),
  ).toBeVisible();
  expect(state.removals).toEqual([{ action: "delete", expected_revision: 1 }]);
  expect(state.sent).toEqual([]);
  expect(state.errors).toEqual([]);
});

test("referenced files use explicit hide with a history explanation", async ({
  page,
}) => {
  const state = await setup(page);
  state.ready = true;
  state.referenced = true;
  await page.locator('input[type="file"]').setInputFiles({
    name: "history.md",
    mimeType: "text/markdown",
    buffer: Buffer.from("owned history"),
  });
  await expect(page.getByTestId("selected-attachment")).toHaveCount(1);
  await page.getByText("选择已有附件", { exact: false }).click();
  await page.getByRole("button", { name: "移出列表", exact: true }).click();
  await expect(page.getByRole("dialog")).toContainText(
    "历史消息中的来源和下载仍会保留",
  );
  await page.getByRole("button", { name: "确认移出列表", exact: true }).click();
  await expect(page.getByTestId("selected-attachment")).toHaveCount(0);
  expect(state.removals[0].action).toBe("hide");
  expect(state.sent).toEqual([]);
});

test("duplicate reuse is explained and never doubles draft references", async ({
  page,
}) => {
  const state = await setup(page);
  state.ready = true;
  const fixture = {
    name: "reuse.md",
    mimeType: "text/markdown",
    buffer: Buffer.from("same bytes"),
  };
  await page.locator('input[type="file"]').setInputFiles(fixture);
  await expect(page.getByTestId("selected-attachment")).toHaveCount(1);
  state.reuse = true;
  await page.locator('input[type="file"]').setInputFiles(fixture);
  await expect(
    page.getByText("已复用本会话已有附件", { exact: false }),
  ).toBeVisible();
  await expect(page.getByTestId("selected-attachment")).toHaveCount(1);
  expect(state.uploads).toHaveLength(1);
  expect(state.sent).toEqual([]);
});

test("text reading is independent of image configuration and environment checks are explicit", async ({
  page,
}) => {
  const state = await setup(page);
  state.ready = true;
  await page.locator('input[type="file"]').setInputFiles({
    name: "text.md",
    mimeType: "text/markdown",
    buffer: Buffer.from("ordinary text"),
  });
  await expect(page.getByTestId("selected-attachment")).toContainText(
    "解析可用",
  );
  await expect(page.getByLabel("分析图片与图表", { exact: true })).toHaveCount(0);
  await expect(
    page.getByText("图片分析需要先在", { exact: false }),
  ).toHaveCount(0);
  await page.getByText("解析环境状态", { exact: true }).click();
  await expect(
    page.getByText("PDF / 扫描页：可用", { exact: true }),
  ).toBeVisible();
  await expect(
    page.getByText("旧 DOC 转换：未就绪", { exact: true }),
  ).toBeVisible();
  await expect(
    page.getByText("请打开 Docker Desktop", { exact: false }),
  ).toBeVisible();
  expect(state.sent).toEqual([]);
});

test("management actions and confirmation fit desktop and phone", async ({
  page,
}, testInfo) => {
  const state = await setup(page);
  state.ready = true;
  await page.locator('input[type="file"]').setInputFiles([
    {
      name: "可删除的自制资料.md",
      mimeType: "text/markdown",
      buffer: Buffer.from("owned visual review"),
    },
    {
      name: "图表分析样本.doc",
      mimeType: "application/msword",
      buffer: Buffer.from("owned interface fixture"),
    },
  ]);
  await expect(page.getByTestId("selected-attachment")).toHaveCount(2);
  await page.getByText("选择已有附件", { exact: false }).click();
  await expect(
    page.getByRole("button", { name: "删除", exact: true }),
  ).toHaveCount(2);
  await page.screenshot({
    path: testInfo.outputPath("attachment-management-desktop.png"),
    fullPage: true,
  });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByRole("button", { name: "删除", exact: true }).first().click();
  const dialog = page.getByRole("dialog");
  await expect(dialog).toContainText("删除后无法从本会话恢复");
  const box = await dialog.boundingBox();
  expect(box!.x).toBeGreaterThanOrEqual(0);
  expect(box!.x + box!.width).toBeLessThanOrEqual(390);
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth),
  ).toBeLessThanOrEqual(390);
  await page.screenshot({
    path: testInfo.outputPath("attachment-management-mobile.png"),
    fullPage: true,
  });
  await dialog.getByRole("button", { name: "取消", exact: true }).click();
  expect(state.removals).toHaveLength(0);
  expect(state.sent).toHaveLength(0);
  expect(state.errors).toEqual([]);
});
