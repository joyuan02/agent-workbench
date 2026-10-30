import { useEffect, useRef, useState } from "react";
import { ArrowUpRight } from "lucide-react";
import { request } from "../api";
import { ErrorNote } from "../components/ui";
import {
  isUuid,
  parseNavigationResponse,
  useNavigation,
} from "./NavigationContext";
import { readNavigationCards } from "./operationData";
export function NavigationCards({
  operationId,
  cards,
}: {
  operationId: string;
  cards: unknown;
}) {
  const navigation = useNavigation();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();
  const pending = useRef<AbortController | null>(null);
  useEffect(() => () => pending.current?.abort(), [operationId]);
  const safeCards = isUuid(operationId)
    ? (readNavigationCards(cards) ?? [])
    : [];
  if (!safeCards.length) return null;
  return (
    <div
      className="navigation-cards"
      aria-label="平台导航"
      data-operation-id={operationId}
    >
      {safeCards.map((card) => (
        <button
          key={card.id}
          className="button secondary navigation-card"
          disabled={busy || !navigation}
          onClick={async () => {
            const controller = new AbortController();
            pending.current?.abort();
            pending.current = controller;
            setBusy(true);
            setError(undefined);
            try {
              const response = await request<unknown>(
                `/capability-operations/${operationId}/navigation/destination`,
                { signal: controller.signal },
              );
              if (!controller.signal.aborted && pending.current === controller)
                navigation?.navigate(parseNavigationResponse(response));
            } catch (cause) {
              if (!controller.signal.aborted && pending.current === controller)
                setError(cause instanceof Error ? cause.message : "导航失败");
            } finally {
              if (
                !controller.signal.aborted &&
                pending.current === controller
              ) {
                pending.current = null;
                setBusy(false);
              }
            }
          }}
        >
          <span>
            <strong>{card.title}</strong>
            <small>{card.description}</small>
          </span>
          <ArrowUpRight size={15} aria-hidden="true" />
        </button>
      ))}
      <ErrorNote message={error} />
    </div>
  );
}
