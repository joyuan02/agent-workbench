import { useEffect, useRef, useState } from "react";
import { patch } from "../api";
import { useQuery } from "../hooks";
import { Empty, ErrorNote, Loading } from "../components/ui";
import type { Capability } from "../framework/types";

export function CapabilitiesPage({
  focusCapabilityId,
}: {
  focusCapabilityId?: string;
}) {
  const catalog = useQuery<Capability[]>("/capabilities");
  const [error, setError] = useState<string>();
  const [busy, setBusy] = useState<string>();
  const catalogElement = useRef<HTMLElement>(null);
  useEffect(() => {
    if (
      !focusCapabilityId ||
      !catalog.data?.some((capability) => capability.id === focusCapabilityId)
    )
      return;
    const target = catalogElement.current?.querySelector<HTMLElement>(
      '[data-capability-id="' + CSS.escape(focusCapabilityId) + '"]',
    );
    if (!target) return;
    target.scrollIntoView({ behavior: "smooth", block: "center" });
    target.classList.add("artifact-highlight");
    const timer = window.setTimeout(
      () => target.classList.remove("artifact-highlight"),
      1800,
    );
    return () => {
      window.clearTimeout(timer);
      target.classList.remove("artifact-highlight");
    };
  }, [focusCapabilityId, catalog.data]);
  async function configure(
    capability: Capability,
    changes: { enabled?: boolean; provider_version?: string },
  ) {
    setBusy(capability.id);
    setError(undefined);
    try {
      await patch("/capabilities/" + capability.id, {
        enabled: capability.enabled,
        expected_revision: capability.revision,
        ...changes,
      });
      catalog.refresh();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "保存失败");
    } finally {
      setBusy(undefined);
    }
  }
  return (
    <section aria-label="能力目录" ref={catalogElement}>
      <p className="muted">
        全局停用会影响所有智能体；单个智能体的功能权限在智能体页面设置。
      </p>
      <ErrorNote message={catalog.error || error} />
      {catalog.loading ? (
        <Loading />
      ) : catalog.data?.length ? (
        <div className="capability-catalog">
          {catalog.data.map((c) => (
            <article
              className="capability-row"
              key={c.id}
              data-capability-id={c.id}
            >
              <div>
                <strong>{c.name}</strong>
                <span className="quiet-tag">{c.category}</span>
                <p>{c.description}</p>
                <small className="muted">
                  {c.id} · v{c.version}
                </small>
                {(!c.available || c.implementations.length > 1) && (
                  <select
                    aria-label={c.name + "实现版本"}
                    value={c.version}
                    disabled={busy === c.id}
                    onChange={(e) =>
                      void configure(c, { provider_version: e.target.value })
                    }
                  >
                    {!c.available && (
                      <option value={c.version} disabled>
                        v{c.version}（实现不可用）
                      </option>
                    )}
                    {c.implementations.map((p) => (
                      <option key={p.version} value={p.version}>
                        {p.provider_id} · v{p.version}
                      </option>
                    ))}
                  </select>
                )}
              </div>
              <button
                className="button secondary"
                disabled={busy === c.id}
                onClick={() => void configure(c, { enabled: !c.enabled })}
              >
                {c.enabled ? "停用" : "启用"}
              </button>
            </article>
          ))}
        </div>
      ) : (
        <Empty title="暂无已注册能力" />
      )}
    </section>
  );
}
