import { expect, test } from "@playwright/test";

test("configures QQ and confirms a pairing receipt without persisting its secret", async ({
  page,
}) => {
  const appId = "1024001";
  const secret = "test-only-qq-secret";
  const destinationId = "qq-test-group";
  let enabled = false;
  let botSaved = false;
  let destinationSaved = false;
  let paired = false;
  let proofSubmitted = false;
  const url = `**/api/qq/destinations/${destinationId}`;
  await page.route("**/api/qq/settings", (route) =>
    route.fulfill({
      json: {
        bots: botSaved
          ? [
              {
                app_id: appId,
                label: "技术总控",
                mode: "master",
                enabled,
                has_secret: true,
                status: enabled ? "connected" : "disabled",
              },
            ]
          : [],
        destinations: destinationSaved
          ? [
              {
                id: destinationId,
                label: "测试项目群",
                chat_scope: "group",
                allow_start: false,
                workflow_aliases: {},
                active: true,
                targets: paired
                  ? [
                      {
                        app_id: appId,
                        status: "paired",
                        grant_count: 1,
                        allow_publish: false,
                      },
                    ]
                  : proofSubmitted
                    ? [
                        {
                          app_id: appId,
                          status: "pending",
                          pending_id: "candidate-1",
                          pending_proof: "A2C4",
                        },
                      ]
                    : [],
              },
            ]
          : [],
      },
    }),
  );
  await page.route("**/api/qq/bots", (route) => {
    expect(route.request().postDataJSON()).toEqual({
      app_id: appId,
      label: "技术总控",
      mode: "master",
      enabled: true,
      agent_version_id: null,
      client_secret: secret,
    });
    botSaved = enabled = true;
    return route.fulfill({ json: {} });
  });
  await page.route("**/api/qq/destinations", (route) => {
    expect(route.request().postDataJSON()).toEqual({
      label: "测试项目群",
      chat_scope: "group",
      project_id: null,
      allow_start: false,
      workflow_aliases: {},
      active: true,
    });
    destinationSaved = true;
    return route.fulfill({ json: {} });
  });
  await page.route(`${url}/pair`, (route) => {
    expect(route.request().postDataJSON()).toEqual({
      app_id: appId,
      grant_access: true,
      allow_publish: null,
    });
    proofSubmitted = true;
    return route.fulfill({
      json: { code: "QQ1234", expires_at: Date.now() / 1000 + 300 },
    });
  });
  await page.route(`${url}/confirm`, (route) => {
    expect(route.request().postDataJSON()).toEqual({
      pending_id: "candidate-1",
    });
    paired = true;
    return route.fulfill({ status: 204 });
  });

  await page.goto("/");
  await page.getByRole("button", { name: "设置", exact: true }).click();
  await page.getByRole("tab", { name: "服务连接", exact: true }).click();
  const section = page.getByRole("region", { name: "QQ 连接" });
  await section.getByRole("button", { name: "添加 QQ 机器人" }).click();
  const bot = page.getByRole("dialog", { name: "添加 QQ 机器人" });
  await bot.getByLabel("机器人名称").fill("技术总控");
  await bot.getByLabel("AppID", { exact: true }).fill(appId);
  await expect(bot.getByLabel("AppSecret", { exact: true })).toHaveAttribute(
    "type",
    "password",
  );
  await bot.getByLabel("AppSecret", { exact: true }).fill(secret);
  await bot.getByLabel("启用此机器人").check();
  await bot.getByRole("button", { name: "保存机器人" }).click();
  await expect(
    section.getByRole("article", { name: "技术总控" }),
  ).toContainText("已连接");
  expect(
    await page.evaluate(() =>
      JSON.stringify({ ...localStorage, ...sessionStorage }),
    ),
  ).not.toContain(secret);
  await section.getByRole("button", { name: "添加 QQ 入口" }).click();
  const destination = page.getByRole("dialog", { name: "添加 QQ 入口" });
  await destination.getByLabel("入口名称", { exact: true }).fill("测试项目群");
  await destination.getByRole("button", { name: "保存入口" }).click();
  const group = section.getByRole("article", { name: "测试项目群" });
  await group.getByRole("button", { name: "绑定 / 授权" }).click();
  const pairing = page.getByRole("dialog", { name: "绑定 QQ 机器人" });
  await pairing.getByLabel("选择机器人").selectOption(appId);
  await pairing.getByRole("button", { name: "生成绑定码" }).click();
  await expect(pairing.getByLabel("绑定命令", { exact: true })).toHaveValue(
    "/绑定 QQ1234",
  );
  await expect(pairing).toContainText("A2C4");
  await expect(
    pairing.getByRole("button", { name: "确认绑定" }),
  ).toBeDisabled();
  await pairing.getByLabel("我在目标 QQ 会话中看到了相同的核对码").check();
  await pairing.getByRole("button", { name: "确认绑定" }).click();
  await expect(pairing).toHaveCount(0);
  await expect(group).toContainText("已绑定");
  await expect(group).toContainText("1 个已授权账号");
  await expect(group.getByRole("button", { name: "发布公开摘要" })).toHaveCount(
    0,
  );
});

test("requires explicit review and sends only the public QQ summary", async ({
  page,
}) => {
  const destination = "qq-publish-group";
  const project = "qq-publish-project";
  const workflow = "qq-publish-flow";
  const run = "qq-publish-run";
  const appId = "1024002";
  const agentVersion = "agent-version-for-qq";
  const message = "只公开今天的处理结论。";
  let submitted = false;
  await page.route("**/api/qq/settings", (route) =>
    route.fulfill({
      json: {
        bots: [
          {
            app_id: appId,
            label: "技术专家",
            mode: "agent",
            agent_version_id: agentVersion,
            enabled: true,
            has_secret: true,
            status: "connected",
          },
        ],
        destinations: [
          {
            id: destination,
            label: "已授权的项目群",
            chat_scope: "group",
            project_id: project,
            allow_start: false,
            workflow_aliases: {},
            active: true,
            targets: [
              {
                app_id: appId,
                status: "paired",
                active: true,
                grant_count: 1,
                allow_publish: true,
              },
            ],
          },
        ],
      },
    }),
  );
  await page.route(`**/api/projects/${project}/workflows`, (route) =>
    route.fulfill({ json: [{ id: workflow, title: "项目流程" }] }),
  );
  await page.route(`**/api/project-workflows/${workflow}/runs`, (route) =>
    route.fulfill({
      json: [{ id: run, created_at: 1763078400, status: "completed" }],
    }),
  );
  await page.route(`**/api/project-workflow-runs/${run}`, (route) =>
    route.fulfill({
      json: {
        nodes: [
          {
            key: "eligible",
            title: "共享步骤",
            agent_version_id: agentVersion,
            status: "succeeded",
            output: { id: "a", version: 2 },
          },
          {
            key: "other",
            title: "另一位专家的成果",
            agent_version_id: "someone-else",
            status: "succeeded",
            output: { id: "b", version: 1 },
          },
        ],
      },
    }),
  );
  await page.route(
    `**/api/qq/destinations/${destination}/publications`,
    (route) => {
      if (route.request().method() === "POST") {
        expect(route.request().postDataJSON()).toEqual({
          app_id: appId,
          run_id: run,
          node_key: "eligible",
          text: message,
        });
        expect(submitted).toBe(false);
        submitted = true;
        return route.fulfill({
          status: 202,
          json: { id: "message", status: "pending" },
        });
      }
      return route.fulfill({
        json: {
          items: submitted
            ? [
                {
                  id: "message",
                  status: "sent",
                  app_id: appId,
                  node_key: "eligible",
                  run_id: run,
                  text: message,
                },
              ]
            : [],
        },
      });
    },
  );
  await page.goto("/");
  await page.getByRole("button", { name: "设置", exact: true }).click();
  await page.getByRole("tab", { name: "服务连接", exact: true }).click();
  await page
    .getByRole("article", { name: "已授权的项目群" })
    .getByRole("button", { name: "发布公开摘要" })
    .click();
  const dialog = page.getByRole("dialog", { name: "发布 QQ 公开摘要" });
  await dialog.getByLabel("发布机器人", { exact: true }).selectOption(appId);
  await dialog.getByLabel("来源流程", { exact: true }).selectOption(workflow);
  await dialog.getByLabel("来源运行", { exact: true }).selectOption(run);
  await dialog.getByLabel("来源成果", { exact: true }).selectOption("eligible");
  await expect(
    dialog
      .getByLabel("来源成果", { exact: true })
      .locator('option[value="other"]'),
  ).toHaveCount(0);
  await dialog.getByLabel("对外公开文字", { exact: true }).fill(message);
  const send = dialog.getByRole("button", {
    name: "发送公开摘要",
    exact: true,
  });
  await expect(send).toBeDisabled();
  await dialog.getByLabel("我已核对目标群及公开文字，确认发送").check();
  await send.click();
  await expect(dialog.getByRole("status")).toHaveText("等待发送");
  await expect(
    dialog.getByText("已发送 · 技术专家", { exact: true }),
  ).toBeVisible();
});
