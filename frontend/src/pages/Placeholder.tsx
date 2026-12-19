import { useParams } from "react-router-dom";
import { useSystemStatus } from "../api/hooks";
import { DegradeBanner } from "../components/Status";

interface Props {
  title: string;
  milestone: string;
  appId?: string;
  note: string;
}

export function Placeholder({ title, milestone, appId, note }: Props) {
  const { data: s } = useSystemStatus();
  const app = appId ? s?.apps.find((a) => a.id === appId) : undefined;
  return (
    <>
      <div className="ph">
        <h1>{title}</h1>
      </div>
      <DegradeBanner app={app} />
      <div className="card">
        <div className="ch">
          <h3>{milestone} 开发</h3>
        </div>
        <p className="muted" style={{ margin: 0 }}>{note}</p>
      </div>
    </>
  );
}

export function StockPage() {
  const { code } = useParams();
  return <Placeholder title={`个股一页通 · ${code ?? ""}`} milestone="M2" note="行情估值、估值分位、财务序列、筛选命中、股票池、评级目标价、筹码、研究。" />;
}
