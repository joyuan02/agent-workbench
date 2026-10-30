import {
  expect,
  test,
  type APIRequestContext,
  type Page,
} from "@playwright/test";
import { createAgent, openSpace, send } from "./helpers";

async function configure(
  api: APIRequestContext,
  name: string,
  mode: "allow" | "ask" = "allow",
  protocol = "chat_completions",
) {
  const channelResponse = await api.post("/api/channels", {
    data: {
      name: name + "运行时",
      api_key: "test-key",
      config: {
        vendor: protocol === "responses" ? "openai" : "compatible",
        protocol,
        base_url: "http://127.0.0.1:8002/v1",
        default_model: "e2e-model",
      },
    },
  });
  expect(channelResponse.ok()).toBeTruthy();
  const channel = await channelResponse.json();
  const response = await api.post("/api/agents", {
    data: {
      name,
      config: {
        instructions: "Use platform tools for user-authorized changes.",
        model: { provider: "channel", channel_id: channel.id },
      },
    },
  });
  expect(response.ok()).toBeTruthy();
  const agent = await response.json();
  const policy = await api.put("/api/permissions/agents/" + agent.id, {
    data: {
      expected_revision: 0,
      config: { rules: { "agents.create": { mode } } },
    },
  });
  expect(policy.ok()).toBeTruthy();
  const roomResponse = await api.post("/api/conversations", {
    data: {
      title: name + "工作区",
      members: [{ agent_version_id: agent.version_id, alias: "D" }],
    },
  });
  expect(roomResponse.ok()).toBeTruthy();
  return { agent, room: await roomResponse.json() };
}
const command = (name: string) =>
  "E2E_MANAGEMENT:" +
  JSON.stringify({
    reason: "用户要求新建专家",
    changes: [
      {
        kind: "create",
        name,
        instructions: "Verify evidence and uncertainty.",
        sop: ["Check inputs", "Report limitations"],
      },
    ],
  });

async function openPermissions(page: Page) {
  await page.goto("/");
  await page.getByRole("button", { name: "设置", exact: true }).click();
  await page.getByRole("tab", { name: "智能体管理权限", exact: true }).click();
}

test("settings saves scoped permissions, Skill versions, one-task limits and audit", async ({
  page,
  request,
}) => {
  const subject = await createAgent(request, "权限主体" + Date.now());
  const target = await createAgent(request, "权限目标" + Date.now());
  const skills = await (await request.get("/api/skills")).json();
  await openPermissions(page);
  await page
    .locator(".access-subjects")
    .getByRole("button", { name: subject.name, exact: true })
    .click();
  await page
    .getByLabel("创建智能体权限", { exact: true })
    .selectOption("allow");
  await page
    .getByLabel("修改指令与 SOP权限", { exact: true })
    .selectOption("ask");
  const row = page
    .locator(".access-rule")
    .filter({ has: page.getByLabel("修改指令与 SOP权限", { exact: true }) });
  await row.locator("summary").click();
  await row.getByLabel(target.name, { exact: true }).check();
  await page
    .getByText("允许分配给其他智能体的 Skills 与运行时", { exact: true })
    .click();
  await page
    .getByRole("group", { name: "允许分配的 Skills", exact: true })
    .getByLabel(skills[0].name, { exact: true })
    .check();
  await page.getByText("有效范围与使用限制", { exact: true }).click();
  await page.getByLabel("仅限指定任务", { exact: true }).selectOption("next");
  await page.getByLabel("每个任务最多角色变更次数", { exact: true }).fill("3");
  await page.getByRole("button", { name: "保存权限", exact: true }).click();
  await expect(page.getByRole("status")).toHaveText("权限已保存");
  const stored = await (
    await request.get("/api/permissions/agents/" + subject.id)
  ).json();
  expect(stored.config.rules["agents.update"].agent_ids).toEqual([target.id]);
  expect(stored.config.skill_ids).toContain(skills[0].id);
  expect(stored.config.execution_id).toBe("next");
  expect(stored.config.max_changes_per_task).toBe(3);
  await page.setViewportSize({ width: 430, height: 900 });
  const widths = await page.evaluate(() => ({
    full: document.documentElement.scrollWidth,
    viewport: innerWidth,
  }));
  expect(widths.full).toBeLessThanOrEqual(widths.viewport);
  await page.screenshot({
    path: "../.runtime/ui-permissions-mobile.png",
    fullPage: true,
  });
  await page.getByRole("tab", { name: "操作记录", exact: true }).click();
  await expect(
    page.getByText("更新智能体权限", { exact: true }).first(),
  ).toBeVisible();
});

for (const protocol of ["responses", "chat_completions"]) {
  test(
    protocol +
      " runtime creates an agent through actual permission-checked tool calls",
    async ({ page, request }) => {
      const name = protocol + "管理专家" + Date.now();
      const { room } = await configure(request, name, "allow", protocol);
      const createdName = "工具创建" + Date.now();
      await openSpace(page, room.title);
      await send(page, command(createdName));
      await expect(page.locator(".execution-card .status")).toHaveText(
        "本轮执行结束",
      );
      await expect(page.getByTestId("management-operation")).toContainText(
        createdName,
      );
      const roles = await (await request.get("/api/agents")).json();
      expect(
        roles.filter((a: { name: string }) => a.name === createdName),
      ).toHaveLength(1);
      await page
        .getByTestId("management-operation")
        .getByRole("button", { name: "查看详情", exact: true })
        .click();
      await expect(page.getByRole("dialog")).toContainText(createdName);
      await expect(page.getByRole("dialog")).toContainText(
        "不继承创建者的管理权限",
      );
    },
  );
}

test("pending change shows a concrete diff, keeps running stage while waiting and continues after approval", async ({
  page,
  request,
}) => {
  const { room } = await configure(request, "确认专家" + Date.now(), "ask");
  const createdName = "确认创建" + Date.now();
  await openSpace(page, room.title);
  await send(page, command(createdName));
  await expect(page.locator(".execution-card .status")).toHaveText("等待确认");
  await expect(page.getByLabel("任务阶段")).toHaveValue("running");
  await page.getByRole("button", { name: "查看并确认", exact: true }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog).toContainText(createdName);
  await dialog.getByText("角色指令", { exact: true }).click();
  await expect(dialog).toContainText("Verify evidence and uncertainty.");
  await page.screenshot({
    path: "../.runtime/ui-permission-approval.png",
    fullPage: true,
  });
  await dialog.getByRole("button", { name: "确认执行", exact: true }).click();
  await expect(page.locator(".execution-card .status")).toHaveText(
    "本轮执行结束",
  );
  await expect(page.getByLabel("任务阶段")).toHaveValue("review");
  expect(
    (await (await request.get("/api/agents")).json()).filter(
      (a: { name: string }) => a.name === createdName,
    ),
  ).toHaveLength(1);
});

test("settings confirmation queue can reject without creating the role", async ({
  page,
  request,
}) => {
  const { room } = await configure(request, "拒绝专家" + Date.now(), "ask");
  const createdName = "不应创建" + Date.now();
  await openSpace(page, room.title);
  await send(page, command(createdName));
  await expect(page.locator(".execution-card .status")).toHaveText("等待确认");
  await page.getByRole("button", { name: "设置", exact: true }).click();
  await page.getByRole("tab", { name: "待确认", exact: true }).click();
  await page.getByRole("button", { name: "查看并确认", exact: true }).click();
  await page.getByRole("button", { name: "拒绝本次变更", exact: true }).click();
  await expect(page.getByText("没有待确认变更", { exact: true })).toBeVisible();
  expect(
    (await (await request.get("/api/agents")).json()).some(
      (a: { name: string }) => a.name === createdName,
    ),
  ).toBe(false);
  await openSpace(page, room.title);
  await expect(page.locator(".execution-card .status")).toHaveText(
    "本轮执行结束",
  );
  await expect(page.getByTestId("management-operation")).toContainText(
    "已拒绝",
  );
});

test("library updates immediately follow into workspace and private membership", async ({
  page,
  request,
}) => {
  const role = await createAgent(request, "自动同步角色" + Date.now());
  const roomResponse = await request.post("/api/conversations", {
    data: {
      title: "同步工作区" + Date.now(),
      members: [
        {
          agent_version_id: role.version_id,
          alias: "Local",
          instructions: "LOCAL-RESPONSIBILITY",
        },
      ],
    },
  });
  const room = await roomResponse.json();
  const privateResponse = await request.post("/api/conversations", {
    data: {
      kind: "private",
      title: "同步私聊",
      members: [{ agent_version_id: role.version_id, alias: "Local" }],
    },
  });
  const privateRoom = await privateResponse.json();
  await page.goto("/");
  await page
    .getByRole("navigation")
    .getByRole("button", { name: "智能体", exact: true })
    .click();
  await page
    .locator(".role-row")
    .filter({ hasText: role.name })
    .getByRole("button", { name: "编辑", exact: true })
    .click();
  await page
    .getByLabel("角色指令", { exact: true })
    .fill("AUTOMATIC-LIBRARY-UPDATE");
  await page.getByRole("button", { name: "发布新版本", exact: true }).click();
  await openSpace(page, room.title);
  await page.getByRole("button", { name: "成员 1", exact: true }).click();
  await expect(page.locator(".member-roster")).toContainText("v2");
  const workspace = await (
    await request.get("/api/conversations/" + room.id)
  ).json();
  const privateDetail = await (
    await request.get("/api/conversations/" + privateRoom.id)
  ).json();
  expect(workspace.members[0].instructions).toBe("LOCAL-RESPONSIBILITY");
  expect(workspace.members[0].alias).toBe("Local");
  expect(privateDetail.members[0].version).toBe(2);
});
