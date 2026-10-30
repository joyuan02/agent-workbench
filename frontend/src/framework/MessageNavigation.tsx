import { ErrorNote } from "../components/ui";
import { ErrorBoundary } from "../components/ErrorBoundary";
import {
  useAllRunOperations,
  useRunOperations,
  useLoadedMessageIds,
} from "./CapabilityOperationContext";
import {
  isNavigationOperation,
  readNavigationCards,
  type CapabilityOperation,
} from "./operationData";
import { NavigationCards } from "./NavigationCards";

function OperationNavigation({
  operation,
}: {
  operation: CapabilityOperation;
}) {
  if (!isNavigationOperation(operation)) return null;
  const cards = readNavigationCards(operation.navigation_cards);
  if (operation.navigation_status === "unavailable" || !cards) {
    const malformed = operation.navigation_status === "ready" && !cards;
    return (
      <p className="muted navigation-unavailable" role="status">
        {malformed
          ? "导航卡片数据无效，请刷新后重试。"
          : "此导航当前不可用，请检查功能权限或目标是否仍存在。"}
      </p>
    );
  }
  return (
    <ErrorBoundary
      scope="execution"
      resetKey={operation.id}
      ids={{
        runId: operation.run_id,
        stepId: operation.step_id,
        attemptId: operation.attempt_id,
      }}
    >
      <NavigationCards operationId={operation.id} cards={cards} />
    </ErrorBoundary>
  );
}

export function MessageNavigation({ messageId }: { messageId: string }) {
  const runs = useAllRunOperations();
  const operations = Object.values(runs).flatMap((run) =>
    run.operations.filter((operation) => operation.message_id === messageId),
  );
  return (
    <>
      {operations.map((operation) => (
        <OperationNavigation key={operation.id} operation={operation} />
      ))}
    </>
  );
}

/** Unverifiable legacy provenance remains visible without guessing a reply/version. */
export function ExecutionNavigation({ runId }: { runId: string }) {
  const query = useRunOperations(runId);
  const loaded = useLoadedMessageIds();
  if (!query) return null;
  const operations = query.operations.filter(
    (operation) =>
      (!operation.message_id || !loaded.has(operation.message_id)) &&
      isNavigationOperation(operation),
  );
  return (
    <>
      {query.error && (
        <div className="navigation-query-error">
          <ErrorNote message={query.error} />
          <button className="button ghost" onClick={query.refresh}>
            重试加载导航
          </button>
        </div>
      )}
      {query.invalidCount > 0 && (
        <p className="muted" role="status">
          部分功能调用数据无效，已保留其他可用内容。
        </p>
      )}
      {operations.length > 0 && (
        <div className="execution-navigation" aria-label="本轮导航">
          {operations.map((operation) => (
            <div key={operation.id}>
              <small className="muted">
                {operation.message_id
                  ? "历史正文尚未载入，可加载更早消息查看来源。"
                  : "本轮导航 · 来源未关联到具体正文版本"}
              </small>
              <OperationNavigation operation={operation} />
            </div>
          ))}
        </div>
      )}
    </>
  );
}
