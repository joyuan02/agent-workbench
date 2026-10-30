import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { createServer } from "vite";

let server, types, manifest, cards, profiles;
before(async () => {
  server = await createServer({
    server: { middlewareMode: true, hmr: false },
    appType: "custom",
  });
  types = await server.ssrLoadModule("/src/attachments/types.ts");
  manifest = await server.ssrLoadModule("/src/attachments/manifest.ts");
  cards = await server.ssrLoadModule("/src/attachments/MessageAttachments.tsx");
  profiles = await server.ssrLoadModule(
    "/src/components/ModelCapabilities.tsx",
  );
});
after(async () => {
  await server?.close();
});

const ref = {
  attachment_id: "11111111-1111-4111-8111-111111111111",
  version_id: "22222222-2222-4222-8222-222222222222",
  representation_id: "33333333-3333-4333-8333-333333333333",
  selector: { pages: [2, 4] },
  include_images: false,
  name: "输入文档.pdf",
  version: 1,
  sha256: "a".repeat(64),
};

test("explicit image capability enables the native image transport while preserving the connection", () => {
  const config = {
    vendor: "custom",
    base_url: "https://example.invalid/v1",
    protocol: "chat_completions",
    adapter_id: "native-text",
    adapter_version: "2",
    model_profiles: [
      { model: "chosen", vision: null },
      { model: "other", vision: false },
    ],
  };
  const original = structuredClone(config);
  const updated = profiles.updateModelProfile(config, 0, { vision: true });
  assert.equal(updated.adapter_id, "native-media");
  assert.equal(updated.adapter_version, "3");
  assert.equal(updated.protocol, config.protocol);
  assert.equal(updated.base_url, config.base_url);
  assert.deepEqual(updated.model_profiles[1], config.model_profiles[1]);
  assert.deepEqual(config, original);
});

test("editing non-image capabilities preserves transport selection", () => {
  const config = {
    adapter_id: "native-text",
    adapter_version: "2",
    model_profiles: [{ model: "chosen", vision: null }],
  };
  const updated = profiles.updateModelProfile(config, 0, { tools: true });
  assert.equal(updated.adapter_id, "native-text");
  assert.equal(updated.adapter_version, "2");
  assert.equal(updated.model_profiles[0].vision, null);
});

test("image capability editing never replaces a custom transport", () => {
  const config = {
    adapter_id: "custom-transport",
    adapter_version: "1",
    model_profiles: [{ model: "chosen", vision: null }],
  };
  const updated = profiles.updateModelProfile(config, 0, { vision: true });
  assert.equal(updated.adapter_id, "custom-transport");
  assert.equal(updated.adapter_version, "1");
});

test("page and slide ranges stay bounded and preserve explicit selection", () => {
  assert.deepEqual([...types.parseNumberRange("4,2-3，2")], [2, 3, 4]);
  for (const value of ["0", "3-1", "x", "1-201", "1:5", "1,", "999999"])
    assert.throws(() => types.parseNumberRange(value));
  assert.equal(types.parseNumberRange("1-200").length, 200);
});

test("unknown summary state is retained without treating it as ready", () => {
  const value = types.parseAttachment({
    id: ref.attachment_id,
    version_id: ref.version_id,
    conversation_id: ref.representation_id,
    name: "input.pdf",
    version: 1,
    sha256: "b".repeat(64),
    size: 1024,
    mime: "application/pdf",
    format: "pdf",
    status: "future_status",
    representation: null,
    job: null,
  });
  assert.equal(types.attachmentStatus(value), "future_status");
  assert.equal(types.refFor(value).representation_id, null);
  assert.throws(() => types.parseAttachment({ ...value, sha256: "bad" }));
  assert.throws(() => types.parseAttachment({ ...value, size: Infinity }));
});

test("frozen attachment cards display source ranges without claiming model reading", () => {
  const html = renderToStaticMarkup(
    createElement(cards.MessageAttachments, { value: [ref] }),
  );
  assert.match(html, /输入文档.pdf/);
  assert.match(html, /页 2,4/);
  assert.match(html, /阅读回执未提供/);
  assert.doesNotMatch(html, /模型已读|全部读懂|完成视觉分析/);
});

test("a malformed restrictive selector never silently becomes the whole attachment", () => {
  for (const selector of [
    { pages: ["2"] },
    { pages: [0] },
    { zip_members: [null] },
    { arbitrary_scope: "all" },
  ]) {
    const parsed = cards.parseFrozenCards([{ ...ref, selector }]);
    assert.equal(parsed.cards.length, 0);
    assert.equal(parsed.invalid, true);
  }
  assert.doesNotThrow(() =>
    renderToStaticMarkup(
      createElement(cards.MessageAttachments, { value: [null, {}, ref] }),
    ),
  );
});

test("legacy messages without attachment fields remain unchanged", () => {
  assert.equal(
    renderToStaticMarkup(
      createElement(cards.MessageAttachments, { value: undefined }),
    ),
    "",
  );
  const parsed = cards.parseFrozenCards([{ ...ref, version: undefined }]);
  assert.equal(parsed.cards[0].version, null);
});

test("manifest and content keep locations, opaque cursors and text separate", () => {
  assert.doesNotThrow(() =>
    manifest.assertProjection(
      {
        attachment_id: ref.attachment_id,
        version_id: ref.version_id,
        representation_id: ref.representation_id,
      },
      ref,
    ),
  );
  assert.throws(() =>
    manifest.assertProjection(
      {
        attachment_id: ref.attachment_id,
        version_id: "wrong-version",
        representation_id: ref.representation_id,
      },
      ref,
    ),
  );
  const directory = manifest.parseManifest({
    segments: [
      { id: "page-1", kind: "text", locator: { page: 1 }, text_length: 40 },
    ],
    assets: [],
    warnings: ["只识别部分内容"],
    coverage: { failed_pages: [2] },
  });
  assert.equal(directory.segments[0].text, "");
  const content = manifest.parseContent({
    segments: [
      {
        id: "page-1",
        kind: "text",
        locator: { page: 1 },
        text: "<script>not executed</script>",
      },
    ],
    next_cursor: "opaque-cursor",
    complete: false,
  });
  assert.equal(content.segments[0].text, "<script>not executed</script>");
  assert.equal(content.next_cursor, "opaque-cursor");
  assert.throws(() =>
    manifest.parseContent({ segments: [], next_cursor: 1, complete: true }),
  );
});
