import { lazy, type ComponentType } from "react";

/** 页面脚本没加载到：多半是窗口开着时更新了程序，旧文件已经不在。要整页重新加载，原地重试没用。 */
export class ChunkError extends Error {
  name = "ChunkError";
}

export function lazyPage(load: () => Promise<ComponentType>) {
  return lazy(() =>
    load().then(
      (c) => ({ default: c }),
      () => {
        throw new ChunkError("页面文件没有加载到，可能是程序刚更新过，或后台服务已经退出");
      },
    ),
  );
}
