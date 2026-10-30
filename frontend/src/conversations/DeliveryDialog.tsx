import { useState } from "react";
import { post } from "../api";
import { useQuery } from "../hooks";
import { ErrorNote, Loading, Markdown, Modal } from "../components/ui";
import { InputVersions } from "./InputVersions";
import { EvidencePanel } from "./EvidencePanel";
import type { DeliveryHistory } from "./deliveryTypes";
import { DeliveryResources } from "../resources/DeliveryResources";
export function DeliveryDialog({
  stepId,
  readOnly = false,
  onClose,
  onChanged,
}: {
  stepId: string;
  readOnly?: boolean;
  onClose: () => void;
  onChanged: () => void;
}) {
  const history = useQuery<DeliveryHistory>("/steps/" + stepId + "/deliveries");
  const [selected, setSelected] = useState<string>(),
    [confirm, setConfirm] = useState<string>(),
    [busy, setBusy] = useState(false),
    [error, setError] = useState<string>();
  const data = history.data,
    current = data?.versions.find((v) => v.is_current);
  const choice =
    selected ??
    (current?.id || data?.drafts.find((d) => d.publishable)?.attempt_id);
  const version = data?.versions.find((v) => v.id === choice),
    draft = data?.drafts.find((d) => d.attempt_id === choice);
  const restore = async () => {
    if (!draft) return;
    setBusy(true);
    setError(undefined);
    try {
      await post(
        "/steps/" + stepId + "/deliveries/restore",
        {
          attempt_id: draft.attempt_id,
          expected_artifact_id: current?.id ?? null,
        },
        { "Idempotency-Key": crypto.randomUUID() },
      );
      setConfirm(undefined);
      setSelected(undefined);
      history.refresh();
      onChanged();
    } catch (e) {
      setError(e instanceof Error ? e.message : "确认失败");
    } finally {
      setBusy(false);
    }
  };
  const review = async (accepted: boolean) => {
    if (!version) return;
    setBusy(true);
    try {
      await post("/artifacts/" + version.id + "/review", {
        expected_hash: version.content_hash,
        accepted,
        note: "",
      });
      history.refresh();
      onChanged();
    } catch (e) {
      setError(e instanceof Error ? e.message : "审查失败");
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal title="正文与版本" onClose={onClose} wide>
      <ErrorNote message={error || history.error} />
      {version && <DeliveryResources artifactId={version.id} />}
      {!data ? (
        <Loading />
      ) : (
        <>
          <div
            className="delivery-version-picker"
            role="tablist"
            aria-label="正文版本"
          >
            {data.versions.map((v) => (
              <button
                key={v.id}
                role="tab"
                aria-selected={choice === v.id}
                onClick={() => {
                  setSelected(v.id);
                  setConfirm(undefined);
                }}
              >
                v{v.version}
                {v.is_current ? " · 当前" : " · 历史"}
              </button>
            ))}
            {data.drafts.map((d) => (
              <button
                key={d.attempt_id}
                role="tab"
                aria-selected={choice === d.attempt_id}
                onClick={() => {
                  setSelected(d.attempt_id);
                  setConfirm(undefined);
                }}
              >
                调用 {d.number} · {d.publishable ? "正文草稿" : "记录"}
              </button>
            ))}
          </div>
          {version && (
            <>
              <p className="muted">
                v{version.version} ·{" "}
                {version.is_current ? "当前正式正文" : "历史正文"} · 内容校验{" "}
                {version.content_hash.slice(0, 12)}
              </p>
              {version.stale_inputs.length > 0 && (
                <p className="notice">
                  上游已有新版本，本成果仍引用原版本，需重新审查。
                  {version.stale_inputs
                    .map((s) => " v" + s.version + " → v" + s.latest_version)
                    .join("、")}
                </p>
              )}
              <p className="muted">
                交付：已提交 · 内容验证：
                {String(
                  (
                    version.validation.verification as
                      { status?: string } | undefined
                  )?.status ?? "not_configured",
                )}{" "}
                · 人工审查：
                {version.validation.human_review === "accepted"
                  ? "已通过"
                  : version.validation.human_review === "changes_requested"
                    ? "需修改"
                    : "待审查"}
              </p>
              {!readOnly && version.is_current && (
                <div className="delivery-actions">
                  <button disabled={busy} onClick={() => void review(true)}>
                    人工审查通过
                  </button>
                  <button disabled={busy} onClick={() => void review(false)}>
                    要求修改
                  </button>
                </div>
              )}
              <Markdown content={version.content} />
              <InputVersions ids={version.input_refs} />
              <EvidencePanel
                key={version.id}
                artifactId={version.id}
                readOnly={readOnly}
              />
            </>
          )}
          {draft && (
            <>
              <p className="muted">
                调用 {draft.number} · {draft.status}
                {!draft.publishable
                  ? " · 失败、截断或确认回执不能直接发布"
                  : " · 请审阅正文后确认"}
              </p>
              <Markdown content={draft.content} />
              {draft.publishable &&
                !readOnly &&
                (confirm === draft.attempt_id ? (
                  <div className="notice">
                    <p>
                      将作为新正式版本发布，保留旧版本。已引用旧成果的下游将提示待复核，不自动重跑。
                    </p>
                    <button
                      className="button primary"
                      disabled={busy}
                      onClick={() => void restore()}
                    >
                      确认发布新版本
                    </button>{" "}
                    <button
                      className="button secondary"
                      disabled={busy}
                      onClick={() => setConfirm(undefined)}
                    >
                      取消
                    </button>
                  </div>
                ) : (
                  <button
                    className="button secondary"
                    onClick={() => setConfirm(draft.attempt_id)}
                  >
                    将此草稿确认为正文
                  </button>
                ))}
            </>
          )}
          {!version && !draft && <p className="muted">暂无正文或草稿。</p>}
        </>
      )}
    </Modal>
  );
}
