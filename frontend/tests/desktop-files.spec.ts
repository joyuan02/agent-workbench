import { Buffer } from "node:buffer";
import { expect, test } from "@playwright/test";
import { openSpace } from "./helpers";

test("desktop project folder imports a draft attachment and authorization can be revoked", async ({
  page,
  request,
}) => {
  const projectResponse = await request.post("/api/projects", {
    data: { title: `资料授权 ${Date.now()}` },
  });
  expect(projectResponse.ok()).toBeTruthy();
  const project = await projectResponse.json();
  const taskResponse = await request.post("/api/conversations", {
    data: {
      title: `${project.title} 任务`,
      kind: "workspace",
      project_id: project.id,
    },
  });
  expect(taskResponse.ok()).toBeTruthy();
  const task = await taskResponse.json();
  const folder = {
    id: "mock-folder",
    project_id: project.id,
    name: "活动资料",
    include_subdirectories: true,
  };
  const selectedFile = {
    id: "mock-entry",
    relative_path: "准备/场地说明.txt",
    size: 64,
  };
  const finishCopy = Promise.withResolvers<void>();
  let granted = false;
  let importInput: unknown;
  await page.route(/\/api\/desktop\/folders(?:[/?]|$)/, async (route) => {
    const method = route.request().method();
    const url = new URL(route.request().url());
    const root = "/api/desktop/folders";
    if (url.pathname === root && method === "POST") {
      expect(route.request().postDataJSON()).toEqual({
        projectId: project.id,
        includeSubdirectories: true,
      });
      granted = true;
      return route.fulfill({ json: folder });
    }
    if (url.pathname === root) {
      expect(url.searchParams.get("project_id")).toBe(project.id);
      return route.fulfill({ json: granted ? [folder] : [] });
    }
    if (url.pathname === `${root}/${folder.id}/files`) {
      expect(granted).toBeTruthy();
      return route.fulfill({
        json: { files: [selectedFile], truncated: false },
      });
    }
    if (url.pathname === `${root}/${folder.id}/import`) {
      expect(granted).toBeTruthy();
      importInput = route.request().postDataJSON();
      await finishCopy.promise;
      const uploaded = await request.post(
        `/api/conversations/${task.id}/attachments`,
        {
          multipart: {
            file: {
              name: "场地说明.txt",
              mimeType: "text/plain",
              buffer: Buffer.from("场地仅在周六 10 点开放。"),
            },
          },
        },
      );
      expect(uploaded.ok()).toBeTruthy();
      return route.fulfill({ json: [await uploaded.json()] });
    }
    expect(method).toBe("DELETE");
    expect(url.pathname).toBe(`${root}/${folder.id}`);
    granted = false;
    return route.fulfill({ status: 204 });
  });
  await openSpace(page, task.title);
  const openFiles = page.getByRole("button", { name: "项目文件", exact: true });
  await expect(openFiles).toHaveCount(0);
  await page.addInitScript(() => {
    window.__MAC_DESKTOP__ = true;
    window.__TAURI__ = {
      core: {
        invoke: async (command, args) => {
          if (command !== "connect_project_folder") {
            throw new Error("Unexpected desktop command");
          }
          const response = await fetch("/api/desktop/folders", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(args),
          });
          return response.json();
        },
      },
    };
  });
  await page.reload();
  await openFiles.click();
  const dialog = page.getByRole("dialog", { name: "项目文件" });
  await dialog.getByRole("checkbox", { name: "包含子文件夹" }).check();
  await dialog.getByRole("button", { name: "连接文件夹" }).click();
  const file = dialog.getByRole("checkbox", { name: /场地说明.txt/ });
  await expect(file).toBeVisible();
  const filter = dialog.getByRole("searchbox", { name: "筛选可导入文件" });
  await filter.fill("无此文件");
  await expect(dialog.getByText("没有匹配的文件")).toBeVisible();
  await filter.clear();
  await file.check();
  try {
    await dialog.getByRole("button", { name: "导入到当前任务" }).click();
    await expect(dialog.getByRole("status")).toContainText("正在复制文件");
    await expect(dialog.getByRole("combobox")).toBeDisabled();
    await expect(
      dialog.getByRole("button", { name: "撤销授权" }),
    ).toBeDisabled();
    await page.keyboard.press("Escape");
    await expect(dialog).toBeVisible();
    await expect
      .poll(() => importInput)
      .toEqual({
        conversation_id: task.id,
        entries: [selectedFile.id],
      });
  } finally {
    finishCopy.resolve();
  }
  await expect(dialog).toHaveCount(0);
  await expect(openFiles).toBeFocused();
  await expect(page.getByTestId("selected-attachment")).toContainText(
    "解析可用",
  );
  const stored = await (
    await request.get(`/api/conversations/${task.id}`)
  ).json();
  expect(stored.messages).toHaveLength(0);
  expect(stored.executions).toHaveLength(0);

  await page.getByRole("button", { name: "设置", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "本地文件夹授权" }),
  ).toBeVisible();
  await page
    .getByRole("combobox", { name: "项目", exact: true })
    .selectOption(project.id);
  await page.getByRole("button", { name: "撤销授权" }).click();
  await page.getByRole("button", { name: "确认撤销" }).click();
  await expect(page.getByText("此项目还没有连接的文件夹")).toBeVisible();
  const list = await (
    await request.get(`/api/conversations/${task.id}/attachments`)
  ).json();
  expect(list).toMatchObject([{ name: "场地说明.txt" }]);
});
