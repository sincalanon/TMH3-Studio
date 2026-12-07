import { Link } from "react-router-dom";
import { RecentWorks } from "@/components/RecentWorks";
import { Card } from "@/components/ui/Card";
import { useCurrentBatch, useStatus, useVersions } from "@/hooks/queries";

function Check({ ok, label }: { ok: boolean; label: string }) {
  return (
    <div className="row">
      <span className={`chip ${ok ? "ok" : "failed"}`}>{ok ? "就绪" : "缺失"}</span>
      {label}
    </div>
  );
}

export function DashboardPage() {
  const { data: s } = useStatus();
  const { data: v } = useVersions();
  const { data: batch } = useCurrentBatch();
  const active = batch?.items.filter((i) => i.status === "running" || i.status === "queued").length ?? 0;
  return (
    <>
      <h2 className="page-title">🏠 工作台</h2>
      <div className="grid-2">
        <Card title="快速开始">
          <div className="row">
            <Link className="btn primary" to="/image">🎨 图片生成</Link>
            <Link className="btn" to="/video">🎬 视频生成</Link>
            <Link className="btn" to="/swap">🎭 视频换人</Link>
            <Link className="btn" to="/queue">📋 队列（{active}）</Link>
          </div>
        </Card>
        <Card title="运行环境" extra={<span className="muted">客户端 {v?.client ?? "-"} · tela {v?.tela || "未安装"}</span>}>
          {s ? (
            <div style={{ display: "grid", gap: 8 }}>
              <Check ok={s.env.tela_exe_ok} label="tela 主程序" />
              <Check ok={s.env.cublas_ok} label="CUDA 运行库" />
              <Check ok={s.env.ffmpeg_ok} label="FFmpeg" />
              <Check ok={!!s.models.exists} label={`模型目录 ${s.config.models_dir || "（未配置）"}`} />
              <Check ok={s.llm_enabled} label="AI 辅助（可选）" />
            </div>
          ) : (
            <div className="muted">检测中…</div>
          )}
        </Card>
      </div>
      <div style={{ marginTop: 16 }}>
        <RecentWorks />
      </div>
    </>
  );
}
