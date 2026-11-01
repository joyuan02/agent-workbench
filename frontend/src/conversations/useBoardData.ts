import { useEffect, useState } from "react";
import { request } from "../api";
import type { SearchPage, TaskAncestor } from "../projects/types";
import type { Conversation, TaskStage } from "./types";

const stages: TaskStage[] = ["prepare", "running", "review", "completed"];
const initialPages = { prepare: 1, running: 1, review: 1, completed: 1 };
const pageSize = 30;

export function useBoardData(query: string | undefined, revision: number) {
  const [pages, setPages] = useState(initialPages);
  const [data, setData] = useState<{
    items: Conversation[];
    counts: Record<string, number>;
    ancestors: TaskAncestor[];
  }>();
  const [error, setError] = useState<string>();
  const [loading, setLoading] = useState(false);
  useEffect(() => {
    if (query === undefined) return;
    let active = true,
      pending = false;
    const controller = new AbortController();
    const load = async () => {
      if (pending) return;
      pending = true;
      setLoading(true);
      try {
        const columns = await Promise.all(
          stages.map(async (stage) => {
            const params = new URLSearchParams(query);
            if (params.get("stage") && params.get("stage") !== stage)
              return { stage, total: 0, items: [], ancestors: [] };
            params.set("stage", stage);
            params.set("limit", String(pageSize));
            params.set("sort", "activity");
            const firstParams = new URLSearchParams(params);
            firstParams.set("offset", "0");
            const first = await request<SearchPage>(
              "/task-search?" + firstParams,
              { signal: controller.signal },
            );
            const rest = await Promise.all(
              Array.from(
                {
                  length: Math.max(
                    0,
                    Math.min(pages[stage], Math.ceil(first.total / pageSize)) -
                      1,
                  ),
                },
                (_, index) => {
                  const next = new URLSearchParams(params);
                  next.set("offset", String((index + 1) * pageSize));
                  return request<SearchPage>("/task-search?" + next, {
                    signal: controller.signal,
                  });
                },
              ),
            );
            return {
              stage,
              total: first.total,
              items: [first, ...rest].flatMap((p) => p.items),
              ancestors: [first, ...rest].flatMap((p) => p.ancestors),
            };
          }),
        );
        if (active) {
          setData({
            items: [
              ...new Map(
                columns.flatMap((c) => c.items).map((t) => [t.id, t]),
              ).values(),
            ],
            counts: Object.fromEntries(columns.map((c) => [c.stage, c.total])),
            ancestors: columns.flatMap((c) => c.ancestors),
          });
          setError(undefined);
        }
      } catch (cause) {
        if (
          active &&
          !(cause instanceof DOMException && cause.name === "AbortError")
        )
          setError(cause instanceof Error ? cause.message : "读取看板失败");
      } finally {
        pending = false;
        if (active) setLoading(false);
      }
    };
    void load();
    const timer = window.setInterval(() => void load(), 5000);
    return () => {
      active = false;
      controller.abort();
      clearInterval(timer);
    };
  }, [query, pages, revision]);
  return {
    items: data?.items ?? [],
    ancestors: data?.ancestors ?? [],
    counts: data?.counts,
    loading,
    error,
    loadMore: (stage: TaskStage) =>
      setPages((old) => ({ ...old, [stage]: old[stage] + 1 })),
  };
}
