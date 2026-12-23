// 数据中心“本机 AI 模型网关”：三步引导——连接、绑定模型、实测并启用。检测和测试用页面上的临时值，不要求先保存。
import { useState } from "react";
import {
  useGateway, useProbeGateway, useSaveGateway, useTestGateway,
  type GatewayConn, type GatewayModel, type GatewayPreset, type GatewayView,
} from "../api/gateway";
import { groupModels, isLoopbackUrl, PRESETS, probeAdvice, SLOTS } from "../lib/gateway";
import { shortTime } from "../lib/tasks";

export function GatewayPanel() {
  const { data, error } = useGateway();
  return (
    <div className="card fin">
      <div className="ch">
        <h3>本机 AI 模型网关（可选）</h3>
        {data && <span className={`pill ${data.enabled ? "t" : "b"}`}>{data.enabled ? "已启用" : "已关闭"}</span>}
      </div>
      <small className="muted">
        让工作台通过你电脑上的 Magpie 或其他 OpenAI 兼容网关调用大模型。目前只有连接和测试，还没有功能会用到它。设置和 Key 只存在这台电脑上，不随工作区复制。
      </small>
      {error && <div className="banner err"><span>{(error as Error).message}</span></div>}
      {!data && !error && <small className="muted">读取中…</small>}
      {data && <Chain v={data} />}
      {data && <Steps v={data} />}
    </div>
  );
}

/** 请求走哪条路：工作台 → 网关 → 模型。 */
function Chain({ v }: { v: GatewayView }) {
  const ids = [...new Set(Object.values(v.models).filter(Boolean))];
  return (
    <div className="chain" aria-label="AI 请求的链路">
      <div><b>工作台</b><small>{v.enabled ? "已允许调用" : "已关闭，不会调用"}</small></div>
      <i className={v.enabled ? "on" : ""} />
      <div><b>{v.loopback ? "本机网关" : "远程网关"}</b><small>{v.base_url}</small></div>
      <i className={v.enabled && ids.length ? "on" : ""} />
      <div><b>模型</b><small>{ids.length ? ids.join("、") : "还没有绑定"}</small></div>
    </div>
  );
}

function Steps({ v }: { v: GatewayView }) {
  const [conn, setConn] = useState<GatewayConn>({ preset: v.preset, base_url: v.base_url, allow_remote: v.allow_remote });
  const [key, setKey] = useState("");
  const [models, setModels] = useState(v.models);
  const save = useSaveGateway();
  const probe = useProbeGateway();
  const test = useTestGateway();

  const remote = !!conn.base_url.trim() && !isLoopbackUrl(conn.base_url);
  const blocked = !conn.base_url.trim() || (remote && !conn.allow_remote);
  const connDirty = conn.base_url.trim() !== v.base_url || conn.preset !== v.preset || !!key.trim() || (remote && conn.allow_remote !== v.allow_remote);
  const modelsDirty = SLOTS.some((s) => (models[s.key] ?? "").trim() !== (v.models[s.key] ?? ""));
  const form = { ...conn, ...(key.trim() ? { api_key: key } : {}) };
  const sameUrl = conn.base_url.trim() === v.base_url;

  // 连接参数一变，旧的检测和测试结果就不作数
  const change = (next: Partial<GatewayConn>) => {
    setConn({ ...conn, ...next });
    probe.reset();
    test.reset();
  };
  const pickPreset = (k: GatewayPreset) => {
    const url = PRESETS.find((p) => p.key === k)?.url;
    change({ preset: k, ...(url ? { base_url: url, allow_remote: false } : {}) });
  };
  const saveConn = () =>
    save.mutate({ ...conn, ...(key.trim() ? { api_key: key } : {}) }, {
      onSuccess: (r) => {
        setConn({ preset: r.preset, base_url: r.base_url, allow_remote: r.allow_remote });
        setKey("");
      },
    });
  const saveModels = () => save.mutate({ models }, { onSuccess: (r) => setModels(r.models) });

  const p = probe.data;
  const target = (models.default || models.fast || models.local_only || "").trim();
  const canEnable = !connDirty && !modelsDirty && Object.values(v.models).some(Boolean);

  return (
    <>
      {save.error && <div className="banner err"><span>{(save.error as Error).message}</span></div>}
      {v.key_error && <div className="banner warn"><span>{v.key_error}</span></div>}

      <b>步骤 1 · 连接本机网关</b>
      <div className="row">
        {PRESETS.map((x) => (
          <button key={x.key} className={conn.preset === x.key ? "pri" : ""} aria-pressed={conn.preset === x.key} onClick={() => pickPreset(x.key)}>{x.label}</button>
        ))}
      </div>
      <div className="row">
        <input type="text" aria-label="网关地址" value={conn.base_url} placeholder="http://127.0.0.1:3425/v1" spellCheck={false}
          onChange={(e) => change({ base_url: e.target.value, allow_remote: false })} />
        <button disabled={blocked || probe.isPending} onClick={() => probe.mutate(form)}>{probe.isPending ? "检测中…" : "一键检测连接"}</button>
      </div>
      {remote && (
        <div className="banner err">
          <span><b>这不是本机地址。</b>请求内容{key.trim() || v.has_key ? "和 Key " : ""}会离开这台电脑{/^http:/i.test(conn.base_url.trim()) ? "，而且 http 地址是明文传输" : ""}。</span>
          <label><input type="checkbox" checked={conn.allow_remote} onChange={(e) => change({ allow_remote: e.target.checked })} /> 确认允许连接非本机地址</label>
        </div>
      )}
      {probe.error && <div className="banner err"><span>{(probe.error as Error).message}</span></div>}
      {p && (
        <div className={`banner ${p.status === "ok" ? (p.key_ignored ? "warn" : "info") : p.status === "auth_required" ? "warn" : "err"}`} role="status">
          <span>
            {p.message}{p.status === "ok" ? `（${p.groups} 个路由组、${p.models.length - p.groups} 个模型）` : `。${probeAdvice(p.status, conn.preset)}`}
          </span>
        </div>
      )}
      {!p && v.last_probe && sameUrl && <small className="muted">上次检测 {shortTime(v.last_probe.checked_at)}：{v.last_probe.message}</small>}
      <div className="row">
        <input type="password" aria-label="Gateway Key" autoComplete="new-password" value={key} spellCheck={false}
          placeholder={v.has_key && sameUrl ? "已配置，填写新的会替换" : "Gateway Key（本机 Magpie 和 Ollama 可以留空）"}
          onChange={(e) => { setKey(e.target.value); probe.reset(); test.reset(); }} />
        <button className="pri" disabled={!connDirty || blocked || save.isPending} onClick={saveConn}>保存连接</button>
      </div>
      {v.has_key && sameUrl && (
        <div className="row note">
          <span>已配置（来源：{v.key_source === "env" ? "环境变量 WORKBENCH_GATEWAY_API_KEY" : "本机密钥文件"}，尾号 {v.key_masked}）</span>
          {v.key_source === "env" && <span>环境变量优先于这里填写的 Key，要更换或清除请改环境变量。</span>}
        </div>
      )}
      {v.key_stored && (
        <div className="row note">{!v.has_key && !v.key_error && <span>本机密钥文件里存着另一个地址的 Key，不会发给当前地址。</span>}<button className="ghost" disabled={save.isPending} onClick={() => save.mutate({ clear_key: true }, { onSuccess: () => { probe.reset(); test.reset(); } })}>清除密钥</button></div>
      )}
      {!sameUrl && v.enabled && <small className="muted">换地址保存后网关会先关闭，实测通过再重新启用。</small>}

      <b>步骤 2 · 绑定路由组与模型槽位</b>
      {SLOTS.map((s) => (
        <div key={s.key} className="grid g2" style={{ gap: 6, alignItems: "center" }}>
          <div>{s.label}<br /><small className="muted">{s.hint}</small></div>
          <SlotPicker label={s.label} value={models[s.key] ?? ""} options={p?.status === "ok" ? p.models : []}
            onChange={(x) => { setModels({ ...models, [s.key]: x }); test.reset(); }} />
        </div>
      ))}
      <div className="row">
        <button className="pri" disabled={!modelsDirty || save.isPending} onClick={saveModels}>保存绑定</button>
        {!p && <small className="muted">检测连接成功后可以从列表里选；也可以直接填模型 ID。</small>}
      </div>
      <details>
        <summary>推荐用法</summary>
        <p className="note" style={{ margin: "6px 0 0" }}>
          在 Magpie 中新建一个路由组（如 <code>group/workbench</code>，策略选 <code>smart</code> 或 <code>order</code>），工作台绑定该路由组，即可自动享受多账号额度调度与限流切换，无需在工作台反复改模型。
        </p>
      </details>

      <b>步骤 3 · 实测并启用</b>
      <div className="row">
        <button disabled={!target || blocked || test.isPending} onClick={() => test.mutate({ ...form, target })}>{test.isPending ? "等待回答…" : "发送测试请求"}</button>
        <small className="muted">{target ? `向 ${target} 发送固定的一句“Reply OK only.”，不含任何业务数据` : "先绑定一个模型"}</small>
      </div>
      {test.error && <div className="banner err"><span>{(test.error as Error).message}</span></div>}
      <TestLine v={v} fresh={test.data} show={sameUrl} />
      <div className="banner warn">
        <span>
          <b>注意</b>：本机网关本身运行在你的电脑上，但只要所选模型或 Magpie 路由组里包含云端模型，后续由工作台发起的 AI 请求内容仍会经由 Magpie 发往对应云端服务商；仅绑定纯本地模型（如 Ollama）时数据留在本地。
        </span>
      </div>
      <div className="row">
        <label>
          <input type="checkbox" checked={v.enabled} disabled={save.isPending || (!v.enabled && !canEnable)} onChange={(e) => save.mutate({ enabled: e.target.checked })} />{" "}
          <b>启用本机 AI 网关</b>
        </label>
        {!v.enabled && !canEnable && <small className="muted">{connDirty || modelsDirty ? "先保存上面的改动" : "先绑定至少一个模型"}</small>}
      </div>
      <small className="muted" style={{ wordBreak: "break-all" }}>每次调用的时间、模型、字数和来源记在 {v.audit_log}，不含内容和 Key。</small>
    </>
  );
}

function TestLine({ v, fresh, show }: { v: GatewayView; fresh?: GatewayView["last_test"]; show: boolean }) {
  const t = fresh ?? (show ? v.last_test : null);
  if (!t) return null;
  if (!t.ok) return <div className="banner err" role="status"><span>测试 {t.requested_model} 失败：{t.error}</span></div>;
  return (
    <div className="banner info" role="status">
      <span>
        {fresh ? "测试通过" : `上次测试通过（${shortTime(t.checked_at)}）`}，耗时 {t.elapsed_ms} 毫秒。请求 <code>{t.requested_model}</code>，
        {t.actual_model ? <>实际命中 <code>{t.actual_model}</code></> : "网关没有说明实际用了哪个模型"}
      </span>
    </div>
  );
}

const MANUAL = "\u0000manual";

function SlotPicker({ label, value, options, onChange }: { label: string; value: string; options: GatewayModel[]; onChange: (v: string) => void }) {
  const [manual, setManual] = useState(false);
  const input = (
    <input type="text" aria-label={`${label} 模型 ID`} value={value} spellCheck={false} placeholder="例如 group/workbench" onChange={(e) => onChange(e.target.value)} />
  );
  if (options.length === 0) return <div className="row">{input}</div>;
  if (manual) return <div className="row">{input}<button onClick={() => setManual(false)}>从列表选</button></div>;
  return (
    <select aria-label={label} value={value} onChange={(e) => (e.target.value === MANUAL ? setManual(true) : onChange(e.target.value))}>
      <option value="">不绑定</option>
      {value && !options.some((m) => m.id === value) && <option value={value}>{value}（不在当前列表里）</option>}
      {groupModels(options).map((g) => (
        <optgroup key={g.label} label={g.label}>
          {g.ids.map((id) => <option key={id} value={id}>{id}</option>)}
        </optgroup>
      ))}
      <option value={MANUAL}>手动输入模型 ID…</option>
    </select>
  );
}
