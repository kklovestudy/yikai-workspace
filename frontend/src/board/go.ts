// 看板里“点一下看那张图”：目标可能在别的页签，由看板页决定是直接滚过去还是先换页签。
import { createContext } from "react";
import { focusPanel } from "./focus";

export interface GoOptions {
  /** 八段罗盘要选中的段 */
  stage?: string;
  /** 目标图要切到的纵轴口径 */
  ymode?: string;
}

export const GoContext = createContext<(panel: string, opts?: GoOptions) => void>((id) => focusPanel(id));
