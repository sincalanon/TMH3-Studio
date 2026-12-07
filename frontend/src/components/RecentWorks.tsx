import { useNavigate } from "react-router-dom";
import { Card } from "@/components/ui/Card";
import { useRecentWorks } from "@/hooks/queries";
import { WorkTile } from "./WorkTile";

export function RecentWorks() {
  const { data, refetch } = useRecentWorks();
  const nav = useNavigate();
  return (
    <Card title="最近生成的作品" extra={<button className="btn sm" onClick={() => void refetch()}>刷新</button>}>
      {data?.items.length ? (
        <div className="works-grid">
          {data.items.map((it) => (
            <WorkTile key={it.url} item={it} onOpen={() => nav("/library")} />
          ))}
        </div>
      ) : (
        <div className="empty">还没有作品</div>
      )}
    </Card>
  );
}
