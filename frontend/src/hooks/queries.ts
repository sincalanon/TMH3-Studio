/** 服务端状态 hooks：轮询节奏与旧版一致（性能 3 秒、任务运行中 1 秒）。 */
import { keepPreviousData, useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { batchApi, engineApi, libraryApi, mcpApi, setupApi, systemApi, taskApi, updateApi, workflowApi } from "@/api/endpoints";

export const qk = {
  status: ["status"] as const,
  perf: ["performance"] as const,
  task: ["task"] as const,
  batch: (id = "") => ["batch", id] as const,
  batchList: (p: object) => ["batchList", p] as const,
  library: ["library"] as const,
  recent: ["recent"] as const,
  workflows: ["workflows"] as const,
  mcp: ["mcp"] as const,
  versions: ["versions"] as const,
  engine: ["engineVersion"] as const,
  hardware: ["setupHardware"] as const,
};

export const useStatus = () => useQuery({ queryKey: qk.status, queryFn: systemApi.status, staleTime: 30_000 });

/** tela 版本与能力：启动后很少变化，5 分钟内复用 */
export const useEngineCaps = () => useQuery({ queryKey: qk.engine, queryFn: () => engineApi.version(), staleTime: 300_000 });

/** 首次配置向导 / 视频页：显卡档位与推荐参数（显卡不会变，10 分钟内复用） */
export const useHardware = () => useQuery({ queryKey: qk.hardware, queryFn: setupApi.hardware, staleTime: 600_000 });

export const usePerformance = () =>
  useQuery({ queryKey: qk.perf, queryFn: systemApi.performance, refetchInterval: 3000 });

export const useTask = () =>
  useQuery({
    queryKey: qk.task,
    queryFn: taskApi.state,
    refetchInterval: (q) => (q.state.data?.running ? 1000 : 4000),
  });

export const useCurrentBatch = () =>
  useQuery({
    queryKey: qk.batch(),
    queryFn: () => batchApi.status(),
    refetchInterval: (q) => (q.state.data?.items.some((i) => i.status === "running" || i.status === "queued") ? 1000 : 4000),
  });

export const useBatch = (batchId: string) =>
  useQuery({ queryKey: qk.batch(batchId), queryFn: () => batchApi.status(batchId), enabled: !!batchId });

export const useBatchList = (p: { status?: string; q?: string }) =>
  useInfiniteQuery({
    queryKey: qk.batchList(p),
    queryFn: ({ pageParam }) => batchApi.list({ ...p, page: pageParam, page_size: 30 }),
    initialPageParam: 1,
    getNextPageParam: (last) => (last.has_more ? last.page + 1 : undefined),
    placeholderData: keepPreviousData,
    refetchInterval: 5000,
  });

export const useLibrary = () =>
  useInfiniteQuery({
    queryKey: qk.library,
    queryFn: ({ pageParam }) => libraryApi.page(pageParam, 24),
    initialPageParam: 0,
    getNextPageParam: (last) => (last.offset + last.limit < last.total ? last.offset + last.limit : undefined),
  });

export const useRecentWorks = () => useQuery({ queryKey: qk.recent, queryFn: () => libraryApi.recent(4) });

export const useWorkflows = () => useQuery({ queryKey: qk.workflows, queryFn: workflowApi.list, staleTime: 60_000 });

export const useMcpStatus = () => useQuery({ queryKey: qk.mcp, queryFn: mcpApi.status, refetchInterval: 10_000 });

export const useVersions = () => useQuery({ queryKey: qk.versions, queryFn: updateApi.localVersions, staleTime: Infinity });

/** 任务结束后统一刷新：作品库、最近作品、队列 */
export function useInvalidateAfterTask() {
  const qc = useQueryClient();
  return () => {
    void qc.invalidateQueries({ queryKey: qk.library });
    void qc.invalidateQueries({ queryKey: qk.recent });
    void qc.invalidateQueries({ queryKey: ["batch"] });
    void qc.invalidateQueries({ queryKey: ["batchList"] });
  };
}

export const useCancelTask = () => useMutation({ mutationFn: taskApi.cancel });
