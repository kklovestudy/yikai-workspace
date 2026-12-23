// 自选入池和分组：财务筛选表的勾选工具条、单只股票的分组下拉。自选只有一份，存在工作区 workspace.yaml。
import { useState } from "react";
import type { FinView } from "../api/fin";
import { useMktSettings, useWatch, useWatchBatch } from "../api/mkt";
import { NO_GROUP, WATCH_GROUPS, addedText, defaultGroup, togglePick, type Picked } from "../lib/watch";
import { useListCtx } from "../store/listctx";

const NONE: Picked = {};

/** 名单表勾选框要用的状态。勾选跨页签保留，进个股页看一眼再回来也还在。 */
export function usePick() {
  const picked = useListCtx((s) => (s.views.pick as Picked | undefined) ?? NONE);
  const save = useListCtx((s) => s.saveView);
  const settings = useMktSettings();
  const watched = new Set(settings.data?.watchlist ?? []);
  return {
    picked,
    ready: !!settings.data,
    toggle: (code: string, name: string) => save("pick", togglePick(picked, code, name)),
    clear: () => save("pick", NONE),
    /** 已在自选时返回分组名（没有分组返回“未分组”），不在自选返回 null */
    groupOf: (code: string) => (watched.has(code) ? settings.data?.groups[code] || NO_GROUP : null),
  };
}
export type Pick = ReturnType<typeof usePick>;

export function PickBar({ view, pick }: { view: FinView | "quant"; pick: Pick }) {
  const [group, setGroup] = useState(defaultGroup(view));
  const add = useWatchBatch();
  const [done, setDone] = useState("");
  const names = Object.entries(pick.picked);
  if (!pick.ready) return null;
  const submit = () =>
    add.mutate({ codes: names.map(([c]) => c), group }, {
      onSuccess: (r) => {
        setDone(addedText(r, group));
        pick.clear();
      },
    });
  return (
    <div className="pickbar">
      {names.length === 0 ? (
        <small className="muted">{done || "勾选股票名前的方框，可以一次把几只加进自选；换页签、进个股页再回来，勾选都还在。"}</small>
      ) : (
        <>
          <b>已选 {names.length} 只</b>
          <span className="names">
            {names.map(([c, n]) => <button key={c} className="ghost" title={`${c}，点一下取消勾选`} onClick={() => pick.toggle(c, n)}>{n} ✕</button>)}
          </span>
          <select value={group} aria-label="加入哪个分组" onChange={(e) => setGroup(e.target.value)}>
            {WATCH_GROUPS.map((g) => <option key={g}>{g}</option>)}
          </select>
          <button className="pri" disabled={add.isPending} onClick={submit}>+ 自选</button>
          <button className="ghost" onClick={pick.clear}>清空</button>
        </>
      )}
      {add.error && <span className="err-text">{(add.error as Error).message}</span>}
    </div>
  );
}

/** 加自选 / 移出自选。用的地方要给 key={code}：换股时出错提示跟着清掉。 */
export function WatchButton({ code, watched, onText, offText, title }: { code: string; watched: boolean; onText: string; offText: string; title?: string }) {
  const watch = useWatch();
  return (
    <>
      <button disabled={watch.isPending} title={title} onClick={() => watch.mutate({ code, on: !watched })}>{watched ? onText : offText}</button>
      {watch.error && <small className="err-text">{(watch.error as Error).message}</small>}
    </>
  );
}

/** 已在自选的股票改分组。 */
export function GroupSelect({ code, group }: { code: string; group: string }) {
  const watch = useWatch();
  const known = !group || WATCH_GROUPS.includes(group);
  return (
    <>
      <select value={group} aria-label={`${code} 的自选分组`} disabled={watch.isPending} onChange={(e) => watch.mutate({ code, on: true, group: e.target.value })}>
        <option value="">{NO_GROUP}</option>
        {WATCH_GROUPS.map((g) => <option key={g}>{g}</option>)}
        {!known && <option>{group}</option>}
      </select>
      {watch.error && <span className="err-text">{(watch.error as Error).message}</span>}
    </>
  );
}
