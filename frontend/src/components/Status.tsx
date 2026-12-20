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

const LEVEL_TEXT: Record<AppLevel, [string, string]> = {
  full: ["t", "可完整运行"],
  view: ["a", "只能查看"],
  unavailable: ["c", "不可用"],
};

export function LevelPill({ level }: { level: AppLevel }) {
  const [cls, text] = LEVEL_TEXT[level];
  return <span className={`pill ${cls}`}>{text}</span>;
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
