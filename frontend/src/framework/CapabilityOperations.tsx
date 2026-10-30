import { DateText, ErrorNote } from "../components/ui";
import { post } from "../api";
import { useState } from "react";
import {
  CapabilityOperationProvider,
  useRegisteredOperationRun,
  useRunOperations,
} from "./CapabilityOperationContext";
import { ExecutionNavigation } from "./MessageNavigation";
const labels: Record<string, string> = {
  queued: "排队",
  running: "执行中",
  applied: "已执行",
  denied: "未授权",
  failed: "失败",
  unknown: "结果未知",
};

export function CapabilityOperations({
  runId,
  active = false,
}: {
  runId: string;
  active?: boolean;
}) {
  const registered = useRegisteredOperationRun(runId);
  if (registered) return <OperationAudit runId={runId} />;
  return (
    <CapabilityOperationProvider
      runs={[{ id: runId, active, revision: "standalone" }]}
      messageIds={[]}
    >
      <ExecutionNavigation runId={runId} />
      <OperationAudit runId={runId} />
    </CapabilityOperationProvider>
  );
}

function OperationAudit({ runId }: { runId: string }) {
  const [error, setError] = useState<string>();
  const [busy, setBusy] = useState<string>();
  const query = useRunOperations(runId);
  return (
    <>
      <ErrorNote message={error} />
      {Boolean(query?.operations.length) && (
        <details className="capability-operations">
          <summary>功能调用 · {query?.operations.length}</summary>
          {query?.operations.map((o) => (
            <div className="text-section" key={o.id}>
              <strong>{o.snapshot.name}</strong> ·{" "}
              {labels[o.status] ?? o.status} · v{o.snapshot.version} ·{" "}
              {o.created_at !== null && <DateText value={o.created_at} />}
              {o.status === "unknown" && o.snapshot.reconcilable && (
                <button
                  className="button secondary"
                  disabled={!!busy}
                  onClick={async () => {
                    setBusy(o.id);
                    try {
                      await post(
                        `/capability-operations/${o.id}/reconcile`,
                        {},
                      );
                      query.refresh();
                    } catch (e) {
                      setError(e instanceof Error ? e.message : "核对失败");
                    } finally {
                      setBusy(undefined);
                    }
                  }}
                >
                  核对远端回执
                </button>
              )}
              <details>
                <summary>结果</summary>
                <pre>{JSON.stringify(o.result, null, 2)}</pre>
              </details>
            </div>
          ))}
        </details>
      )}
    </>
  );
}
