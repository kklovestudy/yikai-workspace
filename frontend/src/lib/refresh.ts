// 事件流（api/events.ts）让哪些查询失效、什么时候失效。键只写第一段，和各 api/*.ts 里的 *_KEY 对应。
export type Root = readonly string[];

const DATASETS: Root = ["datasets"];
const STATUS: Root = ["system", "status"]; // 应用可用级别跟着数据走
const BOARD: Root = ["board"];
const FIN: Root = ["fin"];
const STOCK: Root = ["stock"];
const KB: Root = ["kb"];
const HOME: Root = ["home"];
const DOCS: Root = ["docs"];
const TASKS: Root = ["tasks"]; // 等待确认的结果可能因此过时，或回滚后又能确认

// 哪个领域的数据会出现在哪些页面上。后端接口新读了别的领域的数据集，要在这里加上
const BY_DOMAIN: Record<string, Root[]> = {
  board: [BOARD, HOME],
  fin: [FIN, STOCK, KB, HOME], // 评级表带财务筛选的交叉信息
  ref: [FIN, STOCK, KB, HOME, DOCS], // 标的主数据：文档库按它认 A/H 两个代码
  kb: [KB, HOME, STOCK], // 行情取数范围、核心跟踪里有覆盖公司
  mkt: [STOCK, HOME, KB], // 现价和空间
  quant: [FIN],
};
const EVERY_DOMAIN: Root[] = [BOARD, FIN, STOCK, KB, HOME, DOCS];

/** 断线重连、后端丢弃过积压事件时整体重取。 */
export const ALL_ROOTS: Root[] = [...EVERY_DOMAIN, DATASETS, STATUS, TASKS, ["assistant"], ["runlog"]];

export function rootsForDataset(datasetId: string): Root[] {
  const domain = datasetId.split(".")[0] ?? "";
  return [DATASETS, STATUS, TASKS, ...(BY_DOMAIN[domain] ?? EVERY_DOMAIN)];
}

/** 一次任务会连着发布好几张表：攒 ms 毫秒，每个键只失效一次。从第一个事件起计时，不会被后来的一直推迟。 */
export function createBatcher(flush: (key: Root) => void, ms = 200) {
  const pending = new Map<string, Root>();
  let timer: ReturnType<typeof setTimeout> | undefined;
  return {
    add(keys: Root[]) {
      for (const k of keys) pending.set(k.join("/"), k);
      timer ??= setTimeout(() => {
        timer = undefined;
        const out = [...pending.values()];
        pending.clear();
        out.forEach(flush);
      }, ms);
    },
    dispose() {
      clearTimeout(timer);
      timer = undefined;
      pending.clear();
    },
  };
}

/** 页面刚打开时各查询正在取数，第一次连上不用再取一遍；断过线（或第一次没连上）的要补。 */
export function createReadyGate() {
  let skip = true;
  return {
    ready(): boolean {
      const resync = !skip;
      skip = false;
      return resync;
    },
    lost() {
      skip = false;
    },
  };
}
