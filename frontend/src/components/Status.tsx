import type { AppLevel, AppStatus, SourceState } from "../api/types";

const SOURCE_TEXT: Record<SourceState, [string, string]> = {
  ok: ["ok", "可用"],
  busy: ["w", "被 Excel 占用"],
  missing: ["e", "路径不存在"],
  wrong_kind: ["e", "类型不对"],
  unconfigured: ["g", "未登记"],
  error: ["e", "读取失败"],
};

export function SourceBadge({ state, detail }: { state: SourceState; detail?: string | null }) {
  const [cls, text] = SOURCE_TEXT[state];
  return (
    <span className="row" style={{ gap: 6 }}>
      <span className={`dot ${cls}`} />
      <small>
        {text}
        {detail && state === "error" ? `（${detail}，可能是网络盘断开或 U 盘未插）` : ""}
        {detail && state !== "error" ? `（${detail}）` : ""}
      </small>
    </span>
  );
}

// 可用级别只说明“这台电脑的数据源够不够”，不代表应用已经开发完（见 APP_MILESTONE）
const LEVEL_TEXT: Record<AppLevel, [string, string, string]> = {
  full: ["t", "数据源齐全", "本机登记的数据源都能读到，可以刷新、生成"],
  view: ["a", "只能查看", "本机缺数据源，只能看工作区里上次的快照，不能刷新"],
  unavailable: ["c", "不可用", "本机缺数据源，工作区里也没有快照"],
};

/** 应用开发进度：还没做的应用只检测数据源，页面是占位。 */
export const APP_MILESTONE: Record<string, string | null> = { board: null, screen: null, kb: "M3" };

export function LevelPill({ level }: { level: AppLevel }) {
  const [cls, text, tip] = LEVEL_TEXT[level];
  return <span className={`pill ${cls}`} title={tip}>{text}</span>;
}

/** 页面顶部的降级提示条：依据 /api/system/status 的应用可用级别。 */
export function DegradeBanner({ app }: { app: AppStatus | undefined }) {
  if (!app || app.level === "full") return null;
  const what = app.missing.join("、");
  return app.level === "view" ? (
    <div className="banner warn">
      <b>此电脑无法更新</b>
      <span>本机没有配置{what}，下面是工作区里上次的快照。</span>
    </div>
  ) : (
    <div className="banner err">
      <b>此电脑暂不能使用{app.label}</b>
      <span>本机没有配置{what}，也没有可查看的快照。可以在数据中心登记路径。</span>
    </div>
  );
}

/** 应用可用级别清单：级别 + 缺什么 + 尚未开发的提示（首页、向导共用）。 */
export function AppLevelList({ apps }: { apps: AppStatus[] }) {
  return (
    <div className="list">
      {apps.map((a) => {
        const ms = APP_MILESTONE[a.id];
        return (
          <div key={a.id}>
            <span style={{ width: "7em" }}>{a.label}</span>
            <LevelPill level={a.level} />
            <small>
              {a.missing.length ? `缺：${a.missing.join("、")}` : ""}
              {ms ? `${a.missing.length ? "；" : ""}应用本身 ${ms} 开发，现在只检测数据源` : ""}
            </small>
          </div>
        );
      })}
      <small className="muted" style={{ borderBottom: 0 }}>
        级别只看这台电脑的数据源：数据源齐全 = 能刷新、生成；只能查看 = 只能看上次的快照；不可用 = 既没数据源也没快照。
      </small>
    </div>
  );
}
