import { expect, test, type Page } from "@playwright/test";
import { mkdir, readFile, writeFile } from "node:fs/promises";
import { execFileSync } from "node:child_process";
import { resolve } from "node:path";

async function openSkills(page: Page) {
  await page.goto("/");
  await page
    .getByRole("navigation")
    .getByRole("button", { name: "智能体", exact: true })
    .click();
  await page.getByRole("button", { name: "Skills", exact: true }).click();
}
const document = (name: string) =>
  "---\nname: " +
  name +
  "\ndescription: Imported review method\n---\n# Review method\n\nCheck references/guide.md.\n";

test("Markdown upload reads metadata, deduplicates and binds to a new agent", async ({
  page,
  request,
}) => {
  const name = "md-import-" + Date.now();
  await openSkills(page);
  await page.getByRole("button", { name: "导入 Skill", exact: true }).click();
  const input = page.getByLabel("选择文件", { exact: true });
  await input.setInputFiles({
    name: "SKILL.md",
    mimeType: "text/markdown",
    buffer: Buffer.from(document(name)),
  });
  const saved = page.waitForResponse(
    (r) =>
      r.url().endsWith("/skills/import/upload") &&
      r.request().method() === "POST",
  );
  await page.getByRole("button", { name: "导入", exact: true }).click();
  expect((await saved).ok()).toBeTruthy();
  await expect(page.getByRole("status")).toContainText("已新增 1 个 Skill");
  await page.getByRole("button", { name: "完成", exact: true }).click();
  await page.locator(".skill-card").filter({ hasText: name }).click();
  await expect(
    page.getByRole("dialog").getByRole("heading", { name: "Review method" }),
  ).toBeVisible();
  await page.getByRole("button", { name: "关闭", exact: true }).click();
  await page.getByRole("button", { name: "导入 Skill", exact: true }).click();
  await page.getByLabel("选择文件", { exact: true }).setInputFiles({
    name: "SKILL.md",
    mimeType: "text/markdown",
    buffer: Buffer.from(document(name)),
  });
  await page.getByRole("button", { name: "导入", exact: true }).click();
  await expect(page.getByRole("status")).toContainText(
    "已新增 0 个 Skill，1 个相同版本已存在",
  );
  await page.getByRole("button", { name: "完成", exact: true }).click();
  await page
    .locator(".inline-tabs")
    .getByRole("button", { name: "智能体", exact: true })
    .click();
  await page.getByRole("button", { name: "创建智能体", exact: true }).click();
  await page
    .getByLabel("角色名称", { exact: true })
    .fill("绑定导入Skill" + Date.now());
  await page.getByLabel("角色指令", { exact: true }).fill("审查证据");
  await page.getByLabel(name, { exact: false }).check();
  const agentSaved = page.waitForResponse(
    (r) => r.url().endsWith("/api/agents") && r.request().method() === "POST",
  );
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "创建智能体", exact: true })
    .click();
  const agent = await (await agentSaved).json();
  const skills = await (await request.get("/api/skills")).json();
  expect(agent.config.skill_version_ids).toContain(
    skills.find((s: { name: string }) => s.name === name).id,
  );
});

for (const extension of ["zip", "skill"]) {
  test(
    extension + " package preserves references, scripts and binary downloads",
    async ({ page }, testInfo) => {
      const name = extension + "-import-" + Date.now();
      const archivePath = testInfo.outputPath("review." + extension);
      await mkdir(resolve(archivePath, ".."), { recursive: true });
      const python = resolve(
        "..",
        ".venv",
        process.platform === "win32" ? "Scripts/python.exe" : "bin/python",
      );
      execFileSync(
        python,
        [
          "-c",
          "import sys,zipfile; z=zipfile.ZipFile(sys.argv[1],'w',zipfile.ZIP_DEFLATED); z.writestr('review/SKILL.md',sys.argv[2]); z.writestr('review/references/guide.md','# Evidence guide\\nUse reliable sources.'); z.writestr('review/scripts/check.py','print(123)'); z.writestr('review/assets/data.bin',bytes([0,255,1])); z.close()",
          archivePath,
          document(name),
        ],
        { windowsHide: true },
      );
      await openSkills(page);
      await page
        .getByRole("button", { name: "导入 Skill", exact: true })
        .click();
      await page
        .getByLabel("选择文件", { exact: true })
        .setInputFiles(archivePath);
      await page.getByRole("button", { name: "导入", exact: true }).click();
      await expect(page.getByRole("status")).toContainText("4 个文件");
      await page.getByRole("button", { name: "完成", exact: true }).click();
      await page.locator(".skill-card").filter({ hasText: name }).click();
      await page
        .getByRole("button", { name: "references/guide.md", exact: true })
        .click();
      await expect(page.locator(".skill-file-content")).toContainText(
        "Use reliable sources.",
      );
      await page
        .getByRole("button", { name: "scripts/check.py", exact: true })
        .click();
      await expect(page.locator(".skill-file-content pre")).toHaveText(
        "print(123)",
      );
      const downloaded = page.waitForEvent("download");
      await page
        .getByRole("button", { name: "下载 assets/data.bin", exact: true })
        .click();
      const download = await downloaded;
      expect(await readFile((await download.path())!)).toEqual(
        Buffer.from([0, 255, 1]),
      );
      await page.setViewportSize({ width: 430, height: 900 });
      const widths = await page.evaluate(() => ({
        full: document.documentElement.scrollWidth,
        viewport: window.innerWidth,
      }));
      expect(widths.full).toBeLessThanOrEqual(widths.viewport);
      await page.screenshot({
        path: testInfo.outputPath("skill-files.png"),
        fullPage: true,
      });
    },
  );
}

test("folder import sends relative paths and invalid package leaves no partial Skill", async ({
  page,
}, testInfo) => {
  const name = "folder-import-" + Date.now();
  const directory = testInfo.outputPath("folder-package");
  await mkdir(directory + "/references", { recursive: true });
  await writeFile(directory + "/SKILL.md", document(name));
  await writeFile(
    directory + "/references/guide.md",
    "# Folder guide\nPreserve paths.",
  );
  await openSkills(page);
  await page.getByRole("button", { name: "导入 Skill", exact: true }).click();
  await page.getByRole("tab", { name: "文件夹", exact: true }).click();
  await page.getByLabel("选择文件夹", { exact: true }).setInputFiles(directory);
  await page.getByRole("button", { name: "导入", exact: true }).click();
  await expect(page.getByRole("status")).toContainText("2 个文件");
  await page.getByRole("button", { name: "完成", exact: true }).click();
  await page.locator(".skill-card").filter({ hasText: name }).click();
  await page
    .getByRole("button", { name: "references/guide.md", exact: true })
    .click();
  await expect(page.locator(".skill-file-content")).toContainText(
    "Preserve paths.",
  );
  await page.getByRole("button", { name: "关闭", exact: true }).click();
  await page.getByRole("button", { name: "导入 Skill", exact: true }).click();
  await page.getByLabel("选择文件", { exact: true }).setInputFiles({
    name: "invalid.skill",
    mimeType: "application/octet-stream",
    buffer: Buffer.from("invalid zip"),
  });
  await page.getByRole("button", { name: "导入", exact: true }).click();
  await expect(page.getByRole("alert")).toContainText("无法读取压缩包");
  await expect(
    page.getByRole("button", { name: "导入", exact: true }),
  ).toBeEnabled();
});

test("GitHub import submits the URL and displays errors and results", async ({
  page,
}) => {
  await openSkills(page);
  await page.getByRole("button", { name: "导入 Skill", exact: true }).click();
  await page.getByRole("tab", { name: "GitHub", exact: true }).click();
  await page
    .getByLabel("GitHub 链接", { exact: true })
    .fill("https://untrusted.example/skill");
  await page.getByRole("button", { name: "导入", exact: true }).click();
  await expect(page.getByRole("alert")).toContainText("GitHub");
  const url =
    "https://github.com/anthropics/skills/tree/main/skills/skill-creator";
  let submitted = "";
  await page.route("**/api/skills/import/github", async (route) => {
    submitted = route.request().postDataJSON().url;
    await route.fulfill({
      json: {
        created: 1,
        existing: 0,
        skills: [
          {
            id: "github-result",
            name: "skill-creator",
            file_count: 18,
            status: "created",
          },
        ],
      },
    });
  });
  await page.getByLabel("GitHub 链接", { exact: true }).fill(url);
  await page.getByRole("button", { name: "导入", exact: true }).click();
  await expect(page.getByRole("status")).toContainText("skill-creator");
  expect(submitted).toBe(url);
});

test("cross-platform duplicate packages are reused and real file changes explain the new version", async ({
  page,
  request,
}, testInfo) => {
  const name = "cross-platform-review-" + Date.now();
  const directory = testInfo.outputPath("package-variants");
  await mkdir(directory, { recursive: true });
  const python = resolve(
    "..",
    ".venv",
    process.platform === "win32" ? "Scripts/python.exe" : "bin/python",
  );
  execFileSync(
    python,
    [
      "-X",
      "utf8",
      "-c",
      String.raw`
import pathlib,sys,zipfile
for variant in ['lf','crlf','changed']:
    files={'review/SKILL.md':sys.argv[2], 'review/references/guide.md':'Trace evidence.\n', 'review/scripts/check.py':"print('original')\n"}
    if variant=='changed':files['review/scripts/check.py']="print('changed')\n"
    if variant=='crlf':files={p:text.replace('\n','\r\n') for p,text in files.items()}
    with zipfile.ZipFile(pathlib.Path(sys.argv[1])/(variant+'.zip'),'w',zipfile.ZIP_DEFLATED) as archive:
        for path,text in files.items():archive.writestr(path,text.encode('utf-8'))
`,
      directory,
      document(name),
    ],
    { windowsHide: true },
  );
  await openSkills(page);
  const importZip = async (variant: string) => {
    await page.getByRole("button", { name: "导入 Skill", exact: true }).click();
    await page
      .getByLabel("选择文件", { exact: true })
      .setInputFiles(resolve(directory, variant + ".zip"));
    const response = page.waitForResponse(
      (r) =>
        r.url().endsWith("/skills/import/upload") &&
        r.request().method() === "POST",
    );
    await page.getByRole("button", { name: "导入", exact: true }).click();
    const saved = await response;
    expect(saved.ok()).toBeTruthy();
    return await saved.json();
  };
  const original = await importZip("lf");
  await page.getByRole("button", { name: "完成", exact: true }).click();
  const reused = await importZip("crlf");
  expect(reused.skills[0].id).toBe(original.skills[0].id);
  await expect(page.getByRole("status")).toContainText(
    "已新增 0 个 Skill，1 个相同版本已存在",
  );
  await expect(page.getByRole("status")).toContainText("仅文本换行不同");
  await expect(page.getByRole("status")).toContainText("已复用");
  await page.getByRole("button", { name: "完成", exact: true }).click();
  await expect(page.getByRole("status")).toContainText("仅文本换行不同");
  const cards = page.locator(".skill-card").filter({ hasText: name });
  await expect(cards).toHaveCount(1);
  const changed = await importZip("changed");
  expect(changed.skills[0].id).not.toBe(original.skills[0].id);
  await expect(page.getByRole("status")).toContainText(
    "正文相同，包内文件有变化",
  );
  await expect(page.getByRole("status")).toContainText(
    "差异文件：scripts/check.py",
  );
  await page.getByRole("button", { name: "完成", exact: true }).click();
  await expect(page.getByRole("status")).toContainText(
    "现有智能体绑定保持原版本",
  );
  await expect(cards).toHaveCount(2);
  await expect(cards.first()).toContainText("同名 2 项");
  const skills = await (await request.get("/api/skills")).json();
  const versions = skills.filter((s: { name: string }) => s.name === name);
  expect(versions[0].content_hash).toBe(versions[1].content_hash);
  expect(versions[0].package_hash).not.toBe(versions[1].package_hash);
  await expect(cards.first().locator("footer")).toContainText(
    "包 " + versions[0].package_hash.slice(0, 10),
  );
  await page.screenshot({
    path: testInfo.outputPath("skill-dedup-desktop.png"),
    fullPage: true,
  });
  await page.setViewportSize({ width: 430, height: 900 });
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    ),
  ).toBeTruthy();
  await page.screenshot({
    path: testInfo.outputPath("skill-dedup-mobile.png"),
    fullPage: true,
  });
  await cards.first().click();
  await page.getByText("版本与指纹", { exact: true }).click();
  await expect(page.getByRole("dialog")).toContainText(
    versions[0].package_hash,
  );
});
