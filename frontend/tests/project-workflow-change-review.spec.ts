import { expect, test, type APIRequestContext } from "@playwright/test";
import { createAgent } from "./helpers";

async function write(api: APIRequestContext, path: string, data: unknown) {
  const response = await api.post(path, {
    data,
    headers: { "Idempotency-Key": crypto.randomUUID() },
  });
  expect(response.ok(), await response.text()).toBeTruthy();
  return response.json();
}

async function complete(
  api: APIRequestContext,
  runId: string,
  action: "approve" | "accept_with_conditions",
) {
  const endpoint = `/api/project-workflow-runs/${runId}`;
  async function read() {
    const response = await api.get(endpoint);
    expect(response.ok(), await response.text()).toBeTruthy();
    return response.json();
  }
  await expect
    .poll(
      async () =>
        (await read()).nodes.find(({ key }) => key === "accept")?.status,
      { timeout: 12000 },
    )
    .toBe("awaiting_review");
  const { nodes } = await read();
  const accept = nodes.find(({ key }) => key === "accept");
  const output = nodes.find(({ key }) => key === "calculate").output;
  await write(api, endpoint + "/nodes/accept/decision", {
    expected_revision: accept.revision,
    artifact_id: output.id,
    expected_hash: output.content_hash,
    action,
    ...(action === "accept_with_conditions"
      ? {
          note: "先保留已核算部分，待补充凭证后复查。",
          unresolved_items: [
            { key: "receipt", reason: "收集第二份凭证后核实。" },
          ],
        }
      : {}),
  });
  return read();
}

test("inherits baseline materials, preserves stale change-review inputs and compares both real runs", async ({
  page,
  request,
}) => {
  test.setTimeout(60000);
  const title = "资料变更复审-" + Date.now();
  const agent = await createAgent(request, title + "执行者");
  const project = await write(request, "/api/projects", { title });
  const projectPath = `/api/projects/${project.id}`;
  const definition = {
    roles: [{ key: "operator", label: "执行人" }],
    sources: [{ key: "fixture", kind: "material" }],
    nodes: [
      {
        key: "calculate",
        kind: "agent",
        title: "核算明细",
        role_key: "operator",
        instruction: "根据资料交付核算表。",
        output_key: "calculate",
        inputs: { ledger: { source_key: "fixture" } },
      },
      {
        key: "observe",
        kind: "agent",
        title: "检查旁支",
        role_key: "operator",
        instruction: "另行列出记录限制。",
        output_key: "observations",
      },
      {
        key: "accept",
        kind: "review",
        title: "最终确认",
        depends_on: ["calculate", "observe"],
        inputs: {
          candidate: { node_key: "calculate", output_key: "calculate" },
        },
        review_input_key: "candidate",
        final: true,
      },
    ],
  };
  const first = await write(request, projectPath + "/workflows", {
    mode: "empty",
    title,
    definition,
    role_bindings: { operator: agent.version_id },
  });
  const route = "/api/project-workflows/" + first.id;
  const snapshot = await write(
    request,
    `/api/conversations/${first.mapping.calculate}/materials`,
    {
      name: "冻结核算材料",
      content: "三本书，每本 20 元。",
    },
  );
  const baselineParams = {
    expected_revision: first.draft_revision,
    static_bindings: { fixture: { kind: "material", id: snapshot.id } },
  };
  const preview = await write(request, route + "/run-preview", baselineParams);
  expect(preview.valid).toBeTruthy();
  const { run_id: firstId } = await write(request, route + "/runs", {
    ...baselineParams,
    preview_hash: preview.preview_hash,
  });
  await complete(request, firstId, "approve");

  const revisedDefinition = {
    ...definition,
    nodes: definition.nodes.map((node) =>
      node.key === "calculate"
        ? { ...node, instruction: "根据同一份材料重新核算，并逐项说明口径。" }
        : node,
    ),
  };
  const updated = await request.put(route, {
    data: {
      title,
      definition: revisedDefinition,
      expected_revision: first.draft_revision,
      role_bindings: first.role_bindings,
      mapping: first.mapping,
    },
  });
  expect(updated.ok(), await updated.text()).toBeTruthy();
  const revised = await updated.json();
  const url = `/?workflow_project=${project.id}&workflow=${first.id}&workflow_run=${firstId}`;
  await page.goto(url);
  await page.getByRole("button", { name: "发起变更复审", exact: true }).click();
  const launch = page.getByRole("region", { name: "运行预检", exact: true });
  await launch
    .getByRole("button", { name: "预览变更影响", exact: true })
    .click();
  const plan = launch.getByRole("region", { name: "变更影响", exact: true });
  const impact = (title: string) =>
    plan.locator(".workflow-change-list > li").filter({
      has: page
        .locator(".workflow-actions > strong")
        .filter({ hasText: title }),
    });
  await expect(
    launch.getByText("沿用基线冻结版本", { exact: true }),
  ).toBeVisible();
  await expect(impact("核算明细")).toContainText("需要复审");
  await expect(impact("检查旁支")).toContainText("未发现变化");
  await expect(impact("最终确认")).toContainText("需要复审");
  await launch.getByText("另外标记需复审的步骤", { exact: true }).click();
  const marked = launch.getByRole("checkbox", {
    name: "检查旁支",
    exact: true,
  });
  await marked.check();
  await launch
    .getByRole("button", { name: "预览变更影响", exact: true })
    .click();
  await expect(impact("检查旁支")).toContainText("需要复审");

  const changedTitle = title + "已更新";
  const external = await request.put(route, {
    data: {
      title: changedTitle,
      definition: revisedDefinition,
      expected_revision: revised.draft_revision,
      role_bindings: first.role_bindings,
      mapping: first.mapping,
    },
  });
  expect(external.ok(), await external.text()).toBeTruthy();
  await launch.getByRole("button", { name: "开始本轮", exact: true }).click();
  await expect(
    page.getByRole("alert").filter({ hasText: "请重新预检" }),
  ).toBeVisible();
  await expect(marked).toBeChecked();
  await expect(
    page
      .getByRole("combobox", { name: "当前工作流", exact: true })
      .getByRole("option", { name: changedTitle }),
  ).toHaveCount(1);

  await launch
    .getByRole("button", { name: "预览变更影响", exact: true })
    .click();
  await expect(
    launch.getByText("沿用基线冻结版本", { exact: true }),
  ).toBeVisible();
  const launched = page.waitForResponse(
    (response) =>
      response.url().endsWith(route + "/runs") &&
      response.request().method() === "POST",
  );
  await launch.getByRole("button", { name: "开始本轮", exact: true }).click();
  const response = await launched;
  expect(response.ok(), await response.text()).toBeTruthy();
  const secondId = (await response.json()).run_id;
  expect(response.request().postDataJSON()).toMatchObject({
    static_bindings: {},
    change_review: {
      baseline_run_id: firstId,
      force_rerun_node_keys: ["observe"],
    },
  });
  const completed = await complete(request, secondId, "accept_with_conditions");
  expect(
    completed.nodes.find(({ key }) => key === "calculate").inputs[0].id,
  ).toBe(snapshot.id);
  expect(
    completed.nodes.find(({ key }) => key === "observe").execution_id,
  ).toBeTruthy();
  await page.getByRole("button", { name: "比较运行", exact: true }).click();
  const dialog = page.getByRole("dialog", {
    name: "比较工作流运行",
    exact: true,
  });
  await expect(dialog.getByRole("combobox", { name: "基线运行" })).toHaveValue(
    firstId,
  );
  await expect(dialog.getByRole("combobox", { name: "对照运行" })).toHaveValue(
    secondId,
  );
  await dialog.getByRole("button", { name: "查看对比", exact: true }).click();
  await expect(
    dialog
      .getByRole("region", { name: "基线", exact: true })
      .filter({ hasText: "人工决定" }),
  ).toContainText("通过");
  await expect(
    dialog
      .getByRole("region", { name: "对照", exact: true })
      .filter({ hasText: "人工决定" }),
  ).toContainText("带条件采纳");
  await dialog
    .getByRole("button", { name: "查看确认版本", exact: true })
    .last()
    .click();
  await expect(page.getByRole("dialog")).toHaveCount(2);
});

test("opt-in affected-only execution reuses a real independent output and requests new acceptance", async ({
  page,
  request,
}) => {
  test.setTimeout(60000);
  const title = "增量复审-" + Date.now();
  const [author, reviewer, observer] = await Promise.all(
    ["计算", "核验", "独立记录"].map((role) =>
      createAgent(request, title + role),
    ),
  );
  const project = await write(request, "/api/projects", { title });
  const independent = {
    use_shared_parameters: false,
    use_project_background: false,
    required_capability_ids: [],
  };
  const definition = {
    roles: [
      { key: "author", label: "计算" },
      { key: "reviewer", label: "核验" },
      { key: "observer", label: "独立记录" },
    ],
    distinct_roles: [["author", "reviewer"]],
    nodes: [
      {
        ...independent,
        key: "calculate",
        kind: "agent",
        title: "计算结果",
        role_key: "author",
        instruction: "计算四本书，每本二十元的总金额。",
        output_key: "calculate",
      },
      {
        ...independent,
        key: "verify",
        kind: "agent",
        title: "核验结果",
        role_key: "reviewer",
        instruction: "核验计算口径，记录疑问。",
        depends_on: ["calculate"],
        inputs: { formula: { node_key: "calculate", output_key: "calculate" } },
        output_key: "verification",
      },
      {
        ...independent,
        key: "observe",
        kind: "agent",
        title: "独立记录",
        role_key: "observer",
        instruction: "给出纸本登记表中固定的三项表头。",
        output_key: "observations",
      },
      {
        key: "accept",
        kind: "review",
        title: "结果确认",
        depends_on: ["verify", "observe"],
        inputs: {
          candidate: { node_key: "calculate", output_key: "calculate" },
        },
        review_input_key: "candidate",
        final: true,
      },
    ],
  };
  const flow = await write(request, `/api/projects/${project.id}/workflows`, {
    mode: "empty",
    title,
    definition,
    role_bindings: {
      author: author.version_id,
      reviewer: reviewer.version_id,
      observer: observer.version_id,
    },
  });
  const path = `/api/project-workflows/${flow.id}`;
  const params = { expected_revision: flow.draft_revision };
  const first = await write(request, path + "/run-preview", params);
  expect(first.valid).toBeTruthy();
  const { run_id: baselineId } = await write(request, path + "/runs", {
    ...params,
    preview_hash: first.preview_hash,
  });
  const baseline = await complete(request, baselineId, "approve");
  const baselineObserver = baseline.nodes.find(
    (node) => node.key === "observe",
  );
  expect(baselineObserver.execution_id).toBeTruthy();
  expect(baselineObserver.output.id).toBeTruthy();
  const originalAttempts = await (
    await request.get(`/api/project-workflow-runs/${baselineId}/usage`)
  ).json();
  expect(
    originalAttempts.nodes.find((node) => node.node_key === "observe").attempts,
  ).toBeGreaterThan(0);

  const changed = await request.put(path, {
    data: {
      title,
      expected_revision: flow.draft_revision,
      mapping: flow.mapping,
      role_bindings: flow.role_bindings,
      definition: {
        ...definition,
        nodes: definition.nodes.map((node) =>
          node.key === "calculate"
            ? { ...node, instruction: "改为计算五本书，每本二十元的总金额。" }
            : node,
        ),
      },
    },
  });
  expect(changed.ok(), await changed.text()).toBeTruthy();
  await page.goto(
    `/?workflow_project=${project.id}&workflow=${flow.id}&workflow_run=${baselineId}`,
  );
  await page.getByRole("button", { name: "发起变更复审", exact: true }).click();
  const launch = page.getByRole("region", { name: "运行预检", exact: true });
  const inspect = launch.getByRole("button", {
    name: "预览变更影响",
    exact: true,
  });
  const begin = launch.getByRole("button", { name: "开始本轮", exact: true });
  await expect(
    launch.getByRole("radio", { name: "重跑全部步骤" }),
  ).toBeChecked();
  await inspect.click();
  await expect(begin).toBeVisible();
  await launch.getByRole("radio", { name: "仅重跑受影响步骤" }).check();
  await expect(begin).toHaveCount(0);
  await inspect.click();
  const planned = launch.getByRole("region", { name: "变更影响", exact: true });
  const impact = (stepName: string) =>
    planned.locator(".workflow-change-list > li").filter({
      has: page
        .locator(".workflow-actions > strong")
        .filter({ hasText: stepName }),
    });
  await expect(impact("独立记录")).toContainText("沿用既有成果");
  await expect(impact("计算结果")).toContainText("本轮重新处理");
  await expect(impact("结果确认")).toContainText("本轮重新处理");
  const start = page.waitForResponse(
    (response) =>
      response.url().endsWith(path + "/runs") &&
      response.request().method() === "POST",
  );
  await begin.click();
  const started = await start;
  expect(started.ok(), await started.text()).toBeTruthy();
  expect(started.request().postDataJSON().change_review.strategy).toBe(
    "affected_only",
  );
  const { run_id: newId } = await started.json();

  const running = page.getByRole("region", { name: "工作流运行", exact: true });
  await expect(
    running.getByRole("button", { name: "提交决定", exact: true }),
  ).toBeVisible({
    timeout: 12000,
  });
  const runningData = await (
    await request.get(`/api/project-workflow-runs/${newId}`)
  ).json();
  expect(
    runningData.nodes.find((node) => node.key === "accept").submission,
  ).toBeNull();
  const reused = runningData.nodes.find((node) => node.key === "observe");
  expect(reused.execution_id).toBeNull();
  expect(reused.output.id).toBe(baselineObserver.output.id);
  expect(reused.output.content_hash).toBe(baselineObserver.output.content_hash);
  expect(reused.reused_from.run_id).toBe(baselineId);
  await complete(request, newId, "approve");
  await expect(
    running.getByRole("heading", { name: "已验收", exact: true }),
  ).toBeVisible();
  await running.getByText("用量与交接", { exact: true }).click();
  await running.getByText("各步骤用量", { exact: true }).click();
  await expect(
    running.getByText("沿用既有成果 · 本轮 0 次调用", { exact: true }),
  ).toBeVisible();
  const usage = await (
    await request.get(`/api/project-workflow-runs/${newId}/usage`)
  ).json();
  expect(usage.nodes.find((node) => node.node_key === "observe").attempts).toBe(
    0,
  );
  await running
    .getByRole("button", { name: "查看来源运行", exact: true })
    .click();
  await expect
    .poll(() => new URL(page.url()).searchParams.get("workflow_run"))
    .toBe(baselineId);
});
