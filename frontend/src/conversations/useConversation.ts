import { useCallback, useEffect, useRef, useState } from "react";
import { request } from "../api";
import type { ConversationDetail } from "./types";
type Draft = NonNullable<ConversationDetail["stream_drafts"]>[number];
type Update = {
  cursor: string;
  metadata_changed: boolean;
  snapshot: ConversationDetail | null;
  drafts: (Draft & {
    mode: "append" | "replace";
    offset: number;
    offset_utf16: number;
  })[];
  draft_ids: string[];
};
export function useConversation(id: string) {
  const [data, setData] = useState<ConversationDetail>();
  const [error, setError] = useState<string>();
  const [revision, setRevision] = useState(0);
  const [metadataRevision, setMetadataRevision] = useState(0);
  const cursor = useRef<string | undefined>(undefined);
  const generation = useRef(0);
  const currentData = useRef<ConversationDetail | undefined>(undefined);
  const currentId = useRef(id);
  const refresh = useCallback(() => {
    cursor.current = undefined;
    setRevision((v) => v + 1);
  }, []);
  const refreshNow = useCallback(async () => {
    refresh();
  }, [refresh]);
  useEffect(() => {
    let active = true;
    let pending = false;
    const controller = new AbortController();
    const token = ++generation.current;
    if (currentId.current !== id) {
      currentData.current = undefined;
      setData(undefined);
      currentId.current = id;
    }
    cursor.current = undefined;
    const load = async () => {
      if (pending) return;
      pending = true;
      try {
        const update = await request<Update>(
          "/conversations/" +
            id +
            "/updates" +
            (cursor.current
              ? "?cursor=" + encodeURIComponent(cursor.current)
              : ""),
          { signal: controller.signal },
        );
        if (!active || generation.current !== token) return;
        let gap = false;
        {
          const previous = currentData.current;
          const base = update.snapshot ?? previous;
          if (!base) {
            cursor.current = undefined;
            return;
          }
          const drafts = new Map(
            (previous?.stream_drafts ?? [])
              .filter((d) => update.draft_ids.includes(d.attempt_id))
              .map((d) => [d.attempt_id, d]),
          );
          for (const patch of update.drafts) {
            const prior = drafts.get(patch.attempt_id);
            if (
              patch.mode === "append" &&
              (!prior || prior.content.length !== patch.offset_utf16)
            ) {
              gap = true;
              continue;
            }
            drafts.set(patch.attempt_id, {
              ...patch,
              content:
                patch.mode === "append"
                  ? prior!.content + patch.content
                  : patch.content,
            });
          }
          currentData.current = {
            ...base,
            stream_drafts: [...drafts.values()],
          };
          setData(currentData.current);
        }
        cursor.current = gap ? undefined : update.cursor;
        if (update.metadata_changed) setMetadataRevision((v) => v + 1);
        setError(undefined);
      } catch (e) {
        if (active && !controller.signal.aborted)
          setError(e instanceof Error ? e.message : "刷新失败");
      } finally {
        pending = false;
      }
    };
    void load();
    const timer = window.setInterval(() => void load(), 800);
    return () => {
      active = false;
      controller.abort();
      clearInterval(timer);
    };
  }, [id, revision]);
  return { data, error, loading: !data, refresh, refreshNow, metadataRevision };
}
