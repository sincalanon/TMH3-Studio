export const pct = (n: number | undefined) => `${Math.round(n ?? 0)}%`;

export const gb = (n: number | undefined, digits = 1) => (n ?? 0).toFixed(digits);

export function dateGroupLabel(dateKey: string): string {
  const today = new Date();
  const fmt = (d: Date) =>
    `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  const y = new Date(today);
  y.setDate(today.getDate() - 1);
  if (dateKey === fmt(today)) return "今天";
  if (dateKey === fmt(y)) return "昨天";
  return dateKey;
}

export const kindLabel: Record<string, string> = { image: "图片", video: "视频", swap: "换人" };

export const statusLabel: Record<string, string> = {
  queued: "排队中",
  running: "生成中",
  done: "已完成",
  failed: "失败",
  cancelled: "已取消",
};
