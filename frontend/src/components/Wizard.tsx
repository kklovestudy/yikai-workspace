// 首次启动向导：选工作区 → 登记数据源 → 看各应用在本机的可用级别（技术设计 10.3 第 4 步）。
import { useState } from "react";
import { ApiError, api } from "../api/client";
import { useRefreshStatus, useSystemStatus } from "../api/hooks";
import type { WizardResult } from "../api/types";
import { useUi } from "../store/ui";
import { PathPicker } from "./PathPicker";
import { AddObsidianLib, SourceRow } from "./SourceRows";
import { LevelPill } from "./Status";

type Step = 0 | 1 | 2;
const STEP_NAMES = ["工作区", "数据源", "完成"];

export function Wizard() {
  const { data: status } = useSystemStatus();
  const refresh = useRefreshStatus();
  const setWizardOpen = useUi((s) => s.setWizardOpen);
  const [step, setStep] = useState<Step>(status?.workspace ? 1 : 0);
  const [mode, setMode] = useState<"create" | "open">("create");
  const [path, setPath] = useState("");
  const [name, setName] = useState("我的研究");
  const [picking, setPicking] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  // 打开的文件夹还不是工作区时，询问是否就地初始化
  const [offerInit, setOfferInit] = useState<string | null>(null);

  const submitWorkspace = async (asMode: "create" | "open" = mode) => {
    setBusy(true);
    setError(null);
    setOfferInit(null);
    try {
      const r = await api.post<WizardResult>("/api/wizard/workspace", { mode: asMode, path: path.trim(), name });
      setMessage(r.message);
      await refresh();
      setStep(1);
    } catch (e) {
      if (e instanceof ApiError && e.code === "not_workspace") setOfferInit(e.message);
      else setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const canClose = !!status?.workspace;

  return (
    <div className="wz">
      <div className="in">
        <div className="ph">
          <div>
            <h1>首次启动向导</h1>
            <div className="meta" style={{ marginTop: 6 }}>
              工作区放你的研究设置，可以复制到别的电脑；本机路径只记在这台电脑上。
            </div>
          </div>
          {canClose && (
            <button className="ghost" onClick={() => setWizardOpen(false)}>
              关闭向导
            </button>
          )}
        </div>
        <div className="steps">
          {STEP_NAMES.map((n, i) => (
            <span key={n} className={i === step ? "on" : i < step ? "ok" : ""}>
              {i + 1}. {n}
            </span>
          ))}
        </div>

        {step === 0 && (
          <div className="card">
            {status?.workspace_error && (
              <div className="banner err">
                <b>上次的工作区打不开</b>
                <span>{status.workspace_error}</span>
              </div>
            )}
            <div className="grid g2">
              <button className={`opt ${mode === "create" ? "on" : ""}`} onClick={() => setMode("create")}>
                <div>
                  <b>新建工作区</b>
                  <br />
                  <small>选一个新文件夹，或已经放了资料的文件夹，例如 D:\投研工作区。只补上工作台需要的几个文件，原有文件不动。</small>
                </div>
              </button>
              <button className={`opt ${mode === "open" ? "on" : ""}`} onClick={() => setMode("open")}>
                <div>
                  <b>打开已有工作区</b>
                  <br />
                  <small>以前建过、或从其他电脑复制来的工作区（文件夹里有 workspace.yaml）。</small>
                </div>
              </button>
            </div>
            <div className="row">
              <input
                type="text"
                value={path}
                placeholder="工作区文件夹的完整路径"
                onChange={(e) => setPath(e.target.value)}
                onKeyDown={(e) => e.key === "Enter" && path.trim() && !busy && submitWorkspace()}
              />
              <button onClick={() => setPicking(true)}>浏览…</button>
            </div>
            {mode === "create" && (
              <div className="row">
                <small style={{ width: "6em" }}>工作区名称</small>
                <input
                  type="text"
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  onKeyDown={(e) => e.key === "Enter" && path.trim() && !busy && submitWorkspace()}
                />
              </div>
            )}
            {mode === "create" && (
              <small>
                会新增 workspace.yaml、config\pools\、files\、snapshots\，并在 .gitignore 里加上 files/、snapshots/；有 Git
                时开启本机修改历史，原有文件不会自动提交。
              </small>
            )}
            {error && <div className="err-text">{error}</div>}
            {offerInit && (
              <div className="banner warn">
                <span>{offerInit}。要把这个文件夹初始化为工作区吗？原有文件不会被改动。</span>
                <span className="sp">
                  <button onClick={() => setOfferInit(null)}>换一个文件夹</button>
                  <button className="pri" disabled={busy} onClick={() => submitWorkspace("create")}>
                    在这里初始化
                  </button>
                </span>
              </div>
            )}
            <div className="row" style={{ justifyContent: "flex-end" }}>
              <button className="pri" disabled={!path.trim() || busy} onClick={() => submitWorkspace()}>
                {mode === "create" ? "新建并继续" : "打开并继续"}
              </button>
            </div>
          </div>
        )}

        {step === 1 && status && (
          <div className="card">
            {message && <div className="banner info">{message}</div>}
            <div className="ch">
              <h3>登记这台电脑上的数据源</h3>
              <small>没有的可以先跳过，相关应用会降级为只能查看或不可用</small>
            </div>
            <div>
              {status.sources.map((s) => (
                <SourceRow key={s.name} s={s} />
              ))}
              <AddObsidianLib />
            </div>
            <div className="row" style={{ justifyContent: "flex-end" }}>
              <button onClick={() => setStep(0)}>换一个工作区</button>
              <button className="pri" onClick={() => setStep(2)}>
                下一步
              </button>
            </div>
          </div>
        )}

        {step === 2 && status && (
          <div className="card">
            <div className="ch">
              <h3>各应用在这台电脑上的可用级别</h3>
            </div>
            <div className="list">
              {status.apps.map((a) => (
                <div key={a.id}>
                  <b style={{ width: "7em" }}>{a.label}</b>
                  <LevelPill level={a.level} />
                  <small>{a.missing.length ? `缺：${a.missing.join("、")}` : ""}</small>
                </div>
              ))}
            </div>
            <div className="row" style={{ justifyContent: "flex-end" }}>
              <button onClick={() => setStep(1)}>上一步</button>
              <button className="pri" onClick={() => setWizardOpen(false)}>
                开始使用
              </button>
            </div>
          </div>
        )}
      </div>
      {picking && (
        <PathPicker
          mode="dir"
          title={mode === "create" ? "选择或输入新工作区的文件夹" : "选择已有工作区的文件夹"}
          initialPath={path || null}
          onClose={() => setPicking(false)}
          onPick={(p) => {
            setPath(p);
            setPicking(false);
          }}
        />
      )}
    </div>
  );
}
