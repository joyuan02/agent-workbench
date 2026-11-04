import {
  expect,
  test,
  type APIRequestContext,
  type Page,
} from "@playwright/test";
import { createAgent, createSpace, openSpace, send } from "./helpers";

async function openNotebook(page: Page, title: string) {
  await openSpace(page, title);
  const tab = page.getByRole("tab", { name: "工作检查", exact: true });
  if (!(await tab.isVisible()))
    await page
      .getByRole("button", { name: "任务成员状态", exact: true })
      .click();
  await tab.click();
  await page.getByRole("button", { name: "工作台账", exact: true }).click();
  await expect(
    page.getByRole("button", { name: "保存工作记录并核算", exact: true }),
  ).toBeVisible();
}

async function notebook(api: APIRequestContext, id: string) {
  const response = await api.get(`/api/assurance/conversations/${id}/notebook`);
  expect(response.ok()).toBeTruthy();
  return response.json();
}

test("Skill purpose card is independently versioned and preserves package bytes", async ({
  page,
  request,
}) => {
  const name = "用途卡验收-" + Date.now();
  const created = await request.post("/api/skills", {
    data: {
      name,
      content:
        "# Original method\nCheck the input before recommending an action.",
      description: "Purpose card test",
    },
  });
  expect(created.ok()).toBeTruthy();
  const skill = await created.json();
  await page.goto("/");
  await page
    .getByRole("navigation")
    .getByRole("button", { name: "智能体", exact: true })
    .click();
  await page.getByRole("button", { name: "Skills", exact: true }).click();
  await page.locator(".skill-card").filter({ hasText: name }).click();
  await page.getByText("适用场景与方法选择", { exact: true }).click();
  await page
    .getByLabel("什么时候使用", { exact: true })
    .fill("需要核对可观察输入时");
  await page
    .getByLabel("什么时候跳过", { exact: true })
    .fill("没有任何输入时先请求补充");
  await page.getByRole("button", { name: "保存用途卡", exact: true }).click();
  await expect
    .poll(
      async () =>
        (await (await request.get(`/api/assurance/skills/${skill.id}`)).json())
          .revision,
    )
    .toBe(1);
  const unchanged = (await (await request.get("/api/skills")).json()).find(
    (s: { id: string }) => s.id === skill.id,
  );
  expect(unchanged.content_hash).toBe(skill.content_hash);
  expect(unchanged.content).toBe(skill.content);
});

test("project baseline is calculated, inherited read-only and refreshed by version", async ({
  page,
  request,
}) => {
  const title = "共享基准验收-" + Date.now();
  const agent = await createAgent(request, title + "角色");
  const projectResponse = await request.post("/api/projects", {
    data: { title, background: "用于验证共享数值，不是业务事实。" },
  });
  expect(projectResponse.ok()).toBeTruthy();
  const project = await projectResponse.json();
  const tasks = [];
  for (const suffix of ["基准", "评议"]) {
    const result = await request.post("/api/conversations", {
      data: {
        kind: "workspace",
        title: title + suffix,
        project_id: project.id,
        members: [{ agent_version_id: agent.version_id }],
      },
    });
    expect(result.ok()).toBeTruthy();
    tasks.push(await result.json());
  }
  const base = await notebook(request, tasks[0].id);
  base.data.parameters = [
    { key: "sets", label: "套数", value: "9", unit: "套", provenance: "given" },
    {
      key: "price",
      label: "单价",
      value: "75",
      unit: "元/套",
      provenance: "given",
    },
    {
      key: "cost",
      label: "合计",
      value: "0",
      unit: "元",
      expression: "sets * price",
      provenance: "assumption",
    },
  ];
  const saved = await request.put(
    `/api/assurance/conversations/${tasks[0].id}/notebook`,
    { data: { expected_revision: base.revision, data: base.data } },
  );
  expect(saved.ok()).toBeTruthy();
  await openNotebook(page, tasks[0].title);
  await page
    .getByLabel("作为该项目的共享基准参数源（只共享参数与核算关系）", {
      exact: true,
    })
    .check();
  await page
    .getByRole("button", { name: "保存工作记录并核算", exact: true })
    .click();
  await expect
    .poll(
      async () =>
        (await notebook(request, tasks[0].id)).data.share_project_parameters,
    )
    .toBe(true);
  await openNotebook(page, tasks[1].title);
  await page.getByText("共享参数与核算（3）", { exact: true }).click();
  await expect(
    page.getByLabel("输入值", { exact: true }).first(),
  ).toBeDisabled();
  await expect(page.locator(".work-calculation")).toContainText("675 元");
  const latest = await notebook(request, tasks[0].id);
  latest.data.parameters.find((p: { key: string }) => p.key === "price").value =
    "90";
  expect(
    (
      await request.put(
        `/api/assurance/conversations/${tasks[0].id}/notebook`,
        { data: { expected_revision: latest.revision, data: latest.data } },
      )
    ).ok(),
  ).toBeTruthy();
  await page.reload();
  await page.getByRole("tab", { name: "工作检查", exact: true }).click();
  await page.getByRole("button", { name: "工作台账", exact: true }).click();
  await page.getByText("共享参数与核算（3）", { exact: true }).click();
  await expect(page.locator(".work-calculation")).toContainText("810 元");
  await page.screenshot({
    path: "../.runtime/v015-e2e/work-shared-baseline.png",
    fullPage: true,
  });
});

test("experience stays a draft until explicit role-version publication", async ({
  page,
  request,
}) => {
  const title = "经验发布验收-" + Date.now();
  const room = await createSpace(request, title, ["角色"]);
  const detail = await (
    await request.get(`/api/conversations/${room.id}`)
  ).json();
  const owner = (await (await request.get("/api/agents")).json()).find(
    (a: { id: string }) => a.id === detail.owner_agent_id,
  );
  const initial = await notebook(request, room.id);
  initial.data.experiences = [
    {
      key: "L1",
      lesson: "列出未验证前提，再给出有条件结论。",
      scope: "仅本任务",
      basis: "浏览器验收的人工示例",
      status: "adopted",
      expires_when: "用户撤回时",
    },
  ];
  expect(
    (
      await request.put(`/api/assurance/conversations/${room.id}/notebook`, {
        data: { expected_revision: initial.revision, data: initial.data },
      })
    ).ok(),
  ).toBeTruthy();
  await openNotebook(page, title);
  await page.getByText("经验改进草案（0）", { exact: true }).click();
  await page
    .getByLabel("应用到哪个智能体", { exact: true })
    .selectOption(owner.id);
  await page
    .getByLabel("列出未验证前提，再给出有条件结论。 · 仅本任务", {
      exact: true,
    })
    .check();
  await page.getByRole("button", { name: "生成改进草案", exact: true }).click();
  await expect(page.getByText(/待审阅草案/)).toBeVisible();
  let current = (await (await request.get("/api/agents")).json()).find(
    (a: { id: string }) => a.id === owner.id,
  );
  expect(current.version_id).toBe(owner.version_id);
  await page
    .getByLabel("经验改进草案正文", { exact: true })
    .fill("先列未验证前提；本任务的结论须保留核查条件。");
  await page
    .getByRole("button", { name: "采纳草案并发布角色新版本", exact: true })
    .click();
  await expect(page.getByText(/已发布新版本/)).toBeVisible();
  current = (await (await request.get("/api/agents")).json()).find(
    (a: { id: string }) => a.id === owner.id,
  );
  expect(current.version_id).not.toBe(owner.version_id);
  expect(current.config.sop).toEqual(owner.config.sop);
  expect(current.config.learned_rules[0].scope_id).toBe(room.id);
});

test("reanalysis UI freezes original user facts instead of dropping inputs", async ({
  page,
  request,
}) => {
  const title = "原要求验收-" + Date.now();
  const room = await createSpace(request, title, ["角色"]);
  await openSpace(page, title);
  await send(
    page,
    "原始预算为900元；请给出示例方案，并明确无法验证的现实条件。",
  );
  await expect
    .poll(
      async () =>
        (await (await request.get(`/api/conversations/${room.id}`)).json())
          .executions[0]?.status,
      { timeout: 25000 },
    )
    .toBe("succeeded");
  await page.getByRole("tab", { name: "工作检查", exact: true }).click();
  await page
    .getByRole("button", { name: "沿用资料重新分析", exact: true })
    .first()
    .click();
  await expect(page.getByLabel("资料范围", { exact: true })).toHaveValue(
    "original",
  );
  const response = page.waitForResponse(
    (r) => r.url().includes("/reanalyze") && r.request().method() === "POST",
  );
  await page.getByRole("button", { name: "开始重新分析", exact: true }).click();
  expect((await response).ok()).toBeTruthy();
  await expect
    .poll(
      async () =>
        (await (await request.get(`/api/conversations/${room.id}`)).json())
          .executions.length,
    )
    .toBe(2);
  await expect(
    page.getByRole("heading", { name: title, exact: true }),
  ).toBeVisible();
});
