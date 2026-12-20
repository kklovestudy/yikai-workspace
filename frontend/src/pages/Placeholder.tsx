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
