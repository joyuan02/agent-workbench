import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { createServer } from "vite";

let server, reading, content;
before(async () => {
  server = await createServer({
    server: { middlewareMode: true, hmr: false },
    appType: "custom",
  });
  reading = await server.ssrLoadModule("/src/attachments/ReadingEvidence.tsx");
  content = await server.ssrLoadModule("/src/conversations/MessageContent.tsx");
});
after(async () => {
  await server?.close();
});
const id = "a".repeat(64),
  href =
    "#attachment/11111111-1111-4111-8111-111111111111/22222222-2222-4222-8222-222222222222/segment-1?start=0&end=10";
const citation = {
  id,
  href,
  name: "实际原件.docx",
  version: 1,
  locator: { block: 4 },
  position_verified: true,
};
test("precise citation buttons use the verified source rather than a generated location label", () => {
  const citations = reading.parseCitations([citation]);
  const html = renderToStaticMarkup(
    createElement(content.MessageContent, {
      content: `[虚构第999页](${href})`,
      targets: [],
      onMention() {},
      citations,
      onCitation() {},
    }),
  );
  assert.match(html, /attachment-citation-link/);
  assert.match(html, /实际原件.docx/);
  assert.match(html, /正文块 4/);
  assert.doesNotMatch(html, /虚构第999页/);
});
test("an unverified citation cannot become an actionable source button", () => {
  const html = renderToStaticMarkup(
    createElement(content.MessageContent, {
      content: `[无法核对](${href})`,
      targets: [],
      onMention() {},
      citations: [],
      onCitation() {},
    }),
  );
  assert.match(html, /位置未核验/);
  assert.doesNotMatch(html, /attachment-citation-link/);
  assert.deepEqual(
    reading.parseCitations([{ ...citation, position_verified: false }]),
    [],
  );
});
test("code examples never render as clickable citations", () => {
  const html = renderToStaticMarkup(
    createElement(content.MessageContent, {
      content: "```md\n" + `[示例](${href})` + "\n```",
      targets: [],
      onMention() {},
      citations: reading.parseCitations([citation]),
      onCitation() {},
    }),
  );
  assert.doesNotMatch(html, /attachment-citation-link/);
  assert.match(html, /<code/);
});
test("Word coverage keeps logical positions and partial parsing separate from understanding", () => {
  const html = renderToStaticMarkup(
    createElement(reading.ParsingCoverage, {
      coverage: { pagination: "logical_blocks_not_rendered_pages" },
      complete: false,
      status: "partial",
    }),
  );
  assert.match(html, /部分解析可用/);
  assert.match(html, /未生成原件页码/);
  assert.match(html, /不能证明已理解全部内容/);
});
test("prepared images and failed requests do not claim completed visual analysis", () => {
  const html = renderToStaticMarkup(
    createElement(reading.ReadingRecord, {
      messageId: "x",
      row: {
        id: "x",
        kind: "input",
        state: "unknown",
        source: { name: "图片.png", version: 1, selector: {} },
        step: { name: "角色", attempt: 1, attempt_status: "failed" },
        payload: { images: [{ asset_id: "image", locator: { page: 2 } }] },
      },
    }),
  );
  assert.match(html, /提交状态未确认/);
  assert.match(html, /本次模型请求失败/);
  assert.doesNotMatch(html, /图像已随请求提交/);
});

test("cached spreadsheet values are distinguished from unexecuted Word formulas", () => {
  const excel = renderToStaticMarkup(
    createElement(reading.ParsingCoverage, {
      coverage: { formulas: "formula_and_stored_cache" },
      status: "ready",
    }),
  );
  const word = renderToStaticMarkup(
    createElement(reading.ParsingCoverage, {
      coverage: { formulas: "not_evaluated" },
      status: "ready",
    }),
  );
  assert.match(excel, /已有缓存值可能不是最新结果/);
  assert.match(word, /公式未执行或重算/);
  assert.doesNotMatch(word, /已有缓存值/);
});
test("malformed ranges and legacy records fail safely without inventing exact citations", () => {
  const page = reading.parseRows({
    items: [
      {
        id: "11111111-1111-4111-8111-111111111111",
        kind: "input",
        state: "unknown",
        source: {
          selector: { pages: { bad: true }, cell_range: {}, sheet: "数据" },
        },
        step: {},
        payload: {},
      },
    ],
    next_cursor: null,
  });
  assert.deepEqual(page.items[0].source.selector, { sheet: "数据" });
  assert.deepEqual(reading.parseCitations([{ source_id: "legacy-file" }]), []);
  assert.throws(() => reading.parseRows({ items: {}, next_cursor: null }));
});
