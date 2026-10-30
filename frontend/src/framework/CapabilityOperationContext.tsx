import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { useQuery } from "../hooks";
import {
  readCapabilityOperations,
  type CapabilityOperation,
} from "./operationData";

type RunOperations = {
  operations: CapabilityOperation[];
  loading: boolean;
  error?: string;
  invalidCount: number;
  refresh: () => void;
};
type Run = { id: string; active: boolean; revision: string };
const Context = createContext<Record<string, RunOperations>>({});
const MessageIdsContext = createContext<ReadonlySet<string>>(new Set());
const RunIdsContext = createContext<ReadonlySet<string>>(new Set());

function RunLoader({
  run,
  onChange,
}: {
  run: Run;
  onChange: (id: string, value: RunOperations) => void;
}) {
  const query = useQuery<unknown>(
    "/capability-operations?run_id=" + run.id,
    run.active ? 1500 : 0,
  );
  const previousRevision = useRef(run.revision);
  useEffect(() => {
    if (previousRevision.current !== run.revision) {
      previousRevision.current = run.revision;
      query.refresh();
    }
  }, [run.revision, query.refresh]);
  const value = useMemo<RunOperations>(() => {
    try {
      const parsed =
        query.data === undefined
          ? { operations: [], invalidCount: 0 }
          : readCapabilityOperations(query.data, run.id);
      return {
        ...parsed,
        error: query.error,
        loading: query.loading,
        refresh: query.refresh,
      };
    } catch {
      return {
        operations: [],
        invalidCount: 0,
        loading: false,
        error: "功能调用数据格式无效，请刷新后重试",
        refresh: query.refresh,
      };
    }
  }, [query.data, query.error, query.loading, query.refresh, run.id]);
  useEffect(() => onChange(run.id, value), [onChange, run.id, value]);
  return null;
}

/** One read per run, shared by replies, fallback navigation and the folded audit. */
export function CapabilityOperationProvider({
  runs,
  messageIds,
  children,
}: {
  runs: Run[];
  messageIds: string[];
  children: ReactNode;
}) {
  const [values, setValues] = useState<Record<string, RunOperations>>({});
  const onChange = useCallback((id: string, value: RunOperations) => {
    setValues((previous) => ({ ...previous, [id]: value }));
  }, []);
  const grouped = new Map<string, Run[]>();
  for (const run of runs)
    grouped.set(run.id, [...(grouped.get(run.id) ?? []), run]);
  const uniqueRuns = [...grouped].map(([id, group]) => ({
    id,
    active: group.some((run) => run.active),
    revision: JSON.stringify(group.map((run) => run.revision).sort()),
  }));
  const idsKey = uniqueRuns
    .map((run) => run.id)
    .sort()
    .join(",");
  useEffect(() => {
    const ids = new Set(idsKey.split(","));
    setValues((previous) =>
      Object.keys(previous).some((id) => !ids.has(id))
        ? Object.fromEntries(
            Object.entries(previous).filter(([id]) => ids.has(id)),
          )
        : previous,
    );
  }, [idsKey]);
  const loadedMessages = useMemo(() => new Set(messageIds), [messageIds]);
  const current = Object.fromEntries(
    uniqueRuns.flatMap((run) =>
      values[run.id] ? [[run.id, values[run.id]]] : [],
    ),
  );
  return (
    <Context.Provider value={current}>
      <RunIdsContext.Provider value={new Set(uniqueRuns.map((run) => run.id))}>
        <MessageIdsContext.Provider value={loadedMessages}>
          {uniqueRuns.map((run) => (
            <RunLoader key={run.id} run={run} onChange={onChange} />
          ))}
          {children}
        </MessageIdsContext.Provider>
      </RunIdsContext.Provider>
    </Context.Provider>
  );
}

export const useRunOperations = (runId: string) => useContext(Context)[runId];
export const useAllRunOperations = () => useContext(Context);
export const useLoadedMessageIds = () => useContext(MessageIdsContext);
export const useRegisteredOperationRun = (runId: string) =>
  useContext(RunIdsContext).has(runId);
