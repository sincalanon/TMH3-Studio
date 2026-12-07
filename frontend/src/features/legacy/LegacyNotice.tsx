/** 尚未迁移的页面：过渡期直接嵌入旧版单文件前端（后端 /legacy/），功能不中断。 */
export function LegacyNotice({ title, phase, anchor }: { title: string; phase: string; anchor?: string }) {
  return (
    <>
      <h2 className="page-title">{title}</h2>
      <div className="hint" style={{ marginBottom: 12 }}>
        这个页面计划在 {phase} 迁移到新界面。过渡期下面嵌入的是旧版界面，功能完全可用、任务同样进入统一队列。
      </div>
      <iframe
        title={title}
        src={`/legacy/index.html${anchor ? `#${anchor}` : ""}`}
        style={{ width: "100%", height: "calc(100vh - 190px)", border: "1px solid var(--border)", borderRadius: 12, background: "var(--bg-card)" }}
      />
    </>
  );
}
