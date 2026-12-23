// 研究档案里的公司名，点了进个股页“研究”标签。
import type { ReactNode } from "react";
import { Link } from "react-router-dom";

/** 文件夹名里没写代码的公司进不了个股页：只显示名字，不给打不开的链接。 */
export function CompanyLink({ code, children }: { code: string | null | undefined; children: ReactNode }) {
  return code ? <Link to={`/stock/${encodeURIComponent(code)}?tab=res`}>{children}</Link> : <>{children}</>;
}
