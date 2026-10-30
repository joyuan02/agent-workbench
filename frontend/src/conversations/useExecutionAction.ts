import { useRef, useState } from "react";
import { post } from "../api";
import type { Execution } from "./types";

export function useExecutionAction(executionId: string, onChanged: () => void) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();
  const pending = useRef<{ fingerprint: string; key: string } | undefined>(
    undefined,
  );
  const inFlight = useRef(false);
  const act = async (action: string, stepKey?: string) => {
    if (inFlight.current) return;
    inFlight.current = true;
    setBusy(true);
    setError(undefined);
    const data = { action, step_key: stepKey ?? null };
    const fingerprint = JSON.stringify(data);
    if (pending.current?.fingerprint !== fingerprint)
      pending.current = { fingerprint, key: crypto.randomUUID() };
    try {
      const result = await post<Execution>(
        "/conversation-executions/" + executionId + "/actions",
        data,
        { "Idempotency-Key": pending.current.key },
      );
      pending.current = undefined;
      onChanged();
      return result;
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "操作失败");
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  };
  return { act, busy, error };
}
