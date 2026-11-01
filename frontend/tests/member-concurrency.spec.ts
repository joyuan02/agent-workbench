import { expect, test } from "@playwright/test";
import { createSpace, openSpace } from "./helpers";

test("unrelated task stage changes do not discard or block a member draft", async ({
  page,
  request,
}) => {
  const room = await createSpace(request, "成员与任务并发" + Date.now(), ["A"]);
  await openSpace(page, room.title);
  await page.getByRole("button", { name: "成员 1", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "成员", exact: true });
  await dialog.locator(".member-roster button").first().click();
  await dialog
    .getByLabel("本次职责", { exact: true })
    .fill("保留当前编辑的成员职责");
  const current = await (
    await request.get(`/api/conversations/${room.id}`)
  ).json();
  expect(
    (
      await request.post(`/api/conversations/${room.id}/stage`, {
        data: { stage: "review", expected_revision: current.revision },
        headers: { "Idempotency-Key": "member-unrelated-stage" },
      })
    ).ok(),
  ).toBeTruthy();
  await dialog.getByRole("button", { name: "保存成员", exact: true }).click();
  await expect(dialog).toHaveCount(0);
  const result = await (
    await request.get(`/api/conversations/${room.id}`)
  ).json();
  expect(result.members[0].instructions).toBe("保留当前编辑的成员职责");
  expect(result.stage).toBe("review");
  expect(result.executions).toHaveLength(0);
});

test("concurrent changes to the same member preserve the local draft and reject overwrite", async ({
  page,
  request,
}) => {
  const room = await createSpace(request, "成员内容冲突" + Date.now(), ["A"]);
  await openSpace(page, room.title);
  await page.getByRole("button", { name: "成员 1", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "成员", exact: true });
  await dialog.locator(".member-roster button").first().click();
  await dialog.getByLabel("本次职责", { exact: true }).fill("未提交的本地职责");
  const current = await (
      await request.get(`/api/conversations/${room.id}`)
    ).json(),
    member = current.members[0];
  const changed = await request.patch(
    `/api/conversations/${room.id}/members/${member.id}`,
    {
      data: {
        agent_version_id: member.agent_version_id,
        alias: member.alias,
        instructions: "另一处保存的职责",
        instruction_mentions: [],
        channel_id: member.channel_id,
        active: true,
        expected_revision: current.revision,
      },
    },
  );
  expect(changed.ok()).toBeTruthy();
  await dialog.getByRole("button", { name: "保存成员", exact: true }).click();
  await expect(dialog.getByRole("alert")).toContainText("已在其他位置修改");
  await expect(dialog.getByLabel("本次职责", { exact: true })).toHaveValue(
    "未提交的本地职责",
  );
  expect(
    (await (await request.get(`/api/conversations/${room.id}`)).json())
      .members[0].instructions,
  ).toBe("另一处保存的职责");
});
