// 退出工作台：只有后台确实停了才显示“已退出”，否则用户可能在它还写着数据时去复制财务数据库。
import { ApiError, api } from "../api/client";

const POLL_MS = 500;
const POLLS = 90; // 后台收任务最多 30 秒，这里等 45 秒

const real = {
  post: (): Promise<unknown> => api.post("/api/system/shutdown"),
  ping: (): Promise<unknown> => api.get("/api/health"),
  sleep: (ms: number): Promise<unknown> => new Promise((done) => setTimeout(done, ms)),
};

/** 返回 null 表示已经退出，否则是没能退出的原因。 */
export async function requestExit(deps = real): Promise<string | null> {
  try {
    await deps.post();
  } catch (e) {
    // 连不上说明后台已经不在了；令牌失效（403）、出错（500）说明它还在
    if (e instanceof ApiError && e.status === 0) return null;
    return `没能退出，后台可能还在运行。${(e as Error).message}`;
  }
  // 接口先返回、后台再收尾，连不上了才算真的退出
  for (let i = 0; i < POLLS; i++) {
    try {
      await deps.ping();
    } catch {
      return null;
    }
    await deps.sleep(POLL_MS);
  }
  return "后台还没有停下来，请稍后再点一次退出。现在先不要复制财务数据库。";
}
