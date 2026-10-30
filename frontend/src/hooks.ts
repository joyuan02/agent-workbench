import { useCallback, useEffect, useRef, useState } from "react";
import { request } from "./api";

export function useQuery<T>(path: string | null, interval = 0) {
  const [data, setData] = useState<T>();
  const [error, setError] = useState<string>();
  const [loading, setLoading] = useState(true);
  const previousPath = useRef(path);
  const generation = useRef(0);
  const refetching = useRef(false);
  const [revision, setRevision] = useState(0);
  const refresh = useCallback(() => setRevision((value) => value + 1), []);
  const refreshNow = useCallback(async () => {
    if (!path) return;
    const token = ++generation.current;
    refetching.current = true;
    try {
      const result = await request<T>(path);
      if (token === generation.current) {
        setData(result);
        setError(undefined);
      }
    } catch (cause) {
      if (token === generation.current)
        setError(cause instanceof Error ? cause.message : "刷新失败");
      throw cause;
    } finally {
      refetching.current = false;
    }
  }, [path]);
  useEffect(() => {
    generation.current += 1;
    if (!path) {
      setData(undefined);
      setLoading(false);
      return;
    }
    let active = true;
    let pending = false;
    const controller = new AbortController();
    if (previousPath.current !== path) setData(undefined);
    previousPath.current = path;
    setLoading(true);
    setError(undefined);
    const load = async () => {
      if (pending || refetching.current) return;
      const token = generation.current;
      pending = true;
      try {
        const result = await request<T>(path, { signal: controller.signal });
        if (active && token === generation.current) {
          setData(result);
          setError(undefined);
        }
      } catch (cause) {
        if (
          active &&
          !(cause instanceof DOMException && cause.name === "AbortError")
        ) {
          setError(cause instanceof Error ? cause.message : "请求失败");
        }
      } finally {
        pending = false;
        if (active) setLoading(false);
      }
    };
    void load();
    const timer = interval
      ? window.setInterval(() => {
          void load();
        }, interval)
      : undefined;
    return () => {
      active = false;
      controller.abort();
      if (timer) clearInterval(timer);
    };
  }, [path, interval, revision]);
  return { data, error, loading, refresh, refreshNow };
}
