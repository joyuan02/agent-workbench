import { expect, test } from "@playwright/test";
import { createAgent, openSpace, send } from "./helpers";

test("freezes an independent review of a formal workspace artifact and quotes its output", async ({
  page,
  request,
}) => {
  const title = "独立复核验收-" + Date.now();
  const [author, reviewer] = await Promise.all([
    createAgent(request, title + "作者"),
    createAgent(request, title + "复核人"),
  ]);
  const plannedRoleVersion = await request.post(
    `/api/agents/${reviewer.id}/versions`,
    {
      data: {
        name: reviewer.name,
        expected_revision: reviewer.revision,
        config: reviewer.config,
      },
    },
  );
  expect(plannedRoleVersion.ok()).toBeTruthy();
  const project = await request.post("/api/projects", {
    data: { title, background: "本项目需要核对一个例子。" },
  });
  expect(project.ok()).toBeTruthy();
  const taskResponse = await request.post("/api/conversations", {
    data: {
      kind: "workspace",
      title,
      project_id: (await project.json()).id,
      owner_agent_id: author.id,
      members: [{ agent_version_id: author.version_id, alias: "项目作者" }],
    },
  });
  expect(taskResponse.ok()).toBeTruthy();
  const task = await taskResponse.json();
  const taskPath = `/api/conversations/${task.id}`;
  const reviewPath = taskPath + "/independent-reviews";
  const materialResponse = await request.post(taskPath + "/materials", {
    data: {
      name: "可核对的明细",
      content: "三件材料各 20 元，合计 60 元。",
    },
  });
  expect(materialResponse.ok()).toBeTruthy();
  const material = await materialResponse.json();

  await openSpace(page, title);
  await send(page, "请交付一份可复核的简要方案。");
  await expect(page.locator(".execution-card .status")).toHaveText(
    "本轮执行结束",
  );
  const artifactsBefore = await (
    await request.get(taskPath + "/artifacts?current=false")
  ).json();
  expect(artifactsBefore).toHaveLength(1);

  await page.getByRole("button", { name: "当前成果", exact: true }).click();
  const artifacts = page.getByRole("dialog", { name: "任务成果" });
  await artifacts.getByRole("button", { name: "发起独立复核" }).click();
  const dialog = page.getByRole("dialog", { name: "发起独立复核" });
  await expect(
    dialog.getByRole("option", { name: author.name, exact: true }),
  ).toHaveCount(0);
  await dialog
    .getByLabel("复核智能体", { exact: true })
    .selectOption(reviewer.id);
  await dialog
    .getByLabel("复核智能体版本", { exact: true })
    .selectOption(reviewer.version_id);
  const question = "核对报价中的金额和范围";
  const constraints = ["只引用提供的材料", "未提供的事实标为待确认"];
  await dialog.getByLabel("复核问题").fill(question);
  await dialog
    .getByRole("textbox", { name: "硬约束", exact: true })
    .fill(constraints.join("\n"));
  await dialog.getByText("指定补充资料", { exact: true }).click();
  await dialog.getByRole("checkbox", { name: material.name }).check();

  const prepared = page.waitForResponse((response) =>
    response.url().endsWith(reviewPath + "/preview"),
  );
  await dialog.getByRole("button", { name: "预览复核输入" }).click();
  const preflight = await prepared;
  expect(preflight.ok(), await preflight.text()).toBeTruthy();
  expect(preflight.request().postDataJSON()).toMatchObject({
    agent_version_id: reviewer.version_id,
    artifact_id: artifactsBefore[0].id,
    instruction: question,
    constraints,
    material_ids: [material.id],
  });
  const summary = dialog.getByRole("region", { name: "冻结输入预览" });
  await expect(summary).toContainText(material.name);
  await expect(summary).toContainText("预计输入");
  expect(await (await request.get(reviewPath)).json()).toEqual([]);

  let simulateStale = true;
  await page.route("**" + reviewPath, async (route) => {
    if (simulateStale && route.request().method() === "POST") {
      simulateStale = false;
      await route.fulfill({
        status: 409,
        json: { message: "输入版本有变化，请重新预览" },
      });
    } else await route.continue();
  });
  await dialog.getByRole("button", { name: "确认启动复核" }).click();
  await expect(dialog.getByRole("alert")).toContainText("请重新预览");
  await expect(dialog.getByLabel("复核问题")).toHaveValue(question);
  await expect(
    dialog.getByRole("checkbox", { name: material.name }),
  ).toBeChecked();
  await expect(
    dialog.getByRole("button", { name: "确认启动复核" }),
  ).toHaveCount(0);

  await dialog.getByRole("button", { name: "预览复核输入" }).click();
  const started = page.waitForResponse(
    (response) =>
      response.url().endsWith(reviewPath) &&
      response.request().method() === "POST",
  );
  await dialog.getByRole("button", { name: "确认启动复核" }).click();
  const startedResponse = await started;
  expect(startedResponse.ok(), await startedResponse.text()).toBeTruthy();
  expect(startedResponse.request().headers()["idempotency-key"]).toBeTruthy();
  const receipt = await startedResponse.json();
  await expect(dialog).toHaveCount(0);
  const records = artifacts.getByRole("region", { name: "独立复核记录" });
  await expect(records.getByText(reviewer.name, { exact: true })).toBeVisible();
  await expect(
    records.getByRole("button", { name: "查看复核成果" }),
  ).toBeVisible({
    timeout: 12000,
  });
  const unchanged = await (
    await request.get(taskPath + "/artifacts?current=false")
  ).json();
  expect(unchanged.map(({ id }: { id: string }) => id)).toEqual(
    artifactsBefore.map(({ id }: { id: string }) => id),
  );
  await records.getByRole("button", { name: "引用复核成果" }).click();
  await expect(artifacts).toHaveCount(0);
  await expect(page.locator(".composer-references")).toContainText(
    reviewer.name + "的复核成果",
  );

  await page.getByRole("button", { name: "当前成果", exact: true }).click();
  const child = await (
    await request.get(`/api/conversations/${receipt.review_conversation_id}`)
  ).json();
  await records.getByRole("button", { name: "打开复核子任务" }).click();
  await expect(
    page.getByRole("heading", { name: child.title, exact: true }),
  ).toBeVisible();
});
