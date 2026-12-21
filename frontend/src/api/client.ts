// 所有请求都走这里：写操作和 /api/os/* 自动带上启动令牌（技术设计第 11 节）。

const TOKEN_HEADER = "X-Workbench-Token";
let tokenPromise: Promise<string> | null = null;

function readToken(): Promise<string> {
  if (!tokenPromise) {
    const meta = document.querySelector<HTMLMetaElement>('meta[name="workbench-token"]');
    tokenPromise = meta?.content
      ? Promise.resolve(meta.content)
      : // 开发模式：页面由 Vite 托管，没有注入的令牌，向后端的开发接口取
        fetch("/api/dev/token")
          .then((r) => (r.ok ? r.json() : { token: "" }))
          .then((d: { token?: string }) => d.token ?? "")
          .catch(() => "");
  }
  const p = tokenPromise;
  // 开发模式下后端还没起来时取到空令牌：不缓存，下次请求再取
  void p.then((t) => {
    if (!t && tokenPromise === p) tokenPromise = null;
  });
  return p;
}

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
    public code?: string,
  ) {
    super(message);
  }
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  const headers: Record<string, string> = { Accept: "application/json" };
  if (method !== "GET" || path.startsWith("/api/os/")) {
    headers[TOKEN_HEADER] = await readToken();
  }
  if (body !== undefined) headers["Content-Type"] = "application/json";
  let res: Response;
  try {
    res = await fetch(path, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new ApiError(0, "连不上工作台后端，可能已经退出。请重新运行 start.bat");
  }
  const data = await res.json().catch(() => null);
  if (!res.ok) {
    const detail = data?.detail;
    if (detail && typeof detail === "object" && typeof detail.message === "string") {
      throw new ApiError(res.status, detail.message, detail.code);
    }
    const msg = typeof detail === "string" ? detail : `请求失败（${res.status}）`;
    throw new ApiError(res.status, msg);
  }
  return data as T;
}

export const api = {
  get: <T>(path: string) => request<T>("GET", path),
  post: <T>(path: string, body?: unknown) => request<T>("POST", path, body ?? {}),
  put: <T>(path: string, body: unknown) => request<T>("PUT", path, body),
  patch: <T>(path: string, body: unknown) => request<T>("PATCH", path, body),
  del: <T>(path: string) => request<T>("DELETE", path),
};

/** 上传文件原始字节（文档库暂存）：请求体就是文件内容，文件名放查询参数。 */
export async function uploadRaw<T>(path: string, file: Blob): Promise<T> {
  let res: Response;
  try {
    res = await fetch(path, {
      method: "POST",
      headers: { [TOKEN_HEADER]: await readToken(), "Content-Type": "application/octet-stream", Accept: "application/json" },
      body: file,
    });
  } catch {
    throw new ApiError(0, "连不上工作台后端，可能已经退出。请重新运行 start.bat");
  }
  const data = await res.json().catch(() => null);
  if (!res.ok) throw new ApiError(res.status, typeof data?.detail === "string" ? data.detail : `上传失败（${res.status}）`);
  return data as T;
}
