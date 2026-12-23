"""固定的研究流程。同一份步骤既是 MCP 提示词，也能用 get_workflow 当工具取：不是每个 AI 工具都支持提示词。"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable

from workbench.modules.assistant.scope import AssistantError

REVIEW_PROMPT = """\
请核查{target}已经到期的催化剂，写一份供我确认的草稿。
1. 用 catalyst_evidence 取清单，next_offset 不为空就继续取完。
2. 对每条，在笔记和公告里找实际结果。公告只看标题不够，要用 read_filing 读到相关页。
3. 每条写明：事件和原定日期；当时的预期（出处）；实际发生了什么（出处和日期）；和预期差在哪；\
建议写进“验证状态”的一句话。
4. 找不到证据就写“现有笔记和公告里没有找到结果”，不要用你自己的记忆或推测补上。\
笔记里没写过预期，就写“没有记录预期”，不要倒推。
5. 事件类型相近但期次不同的（例如去年的三季报）不能当证据。
最后按“需要我改判断的”“只需补状态的”“证据不足的”分成三组。不要改任何文件。
"""


CHANGE_PROMPT = """\
请根据公告起草“边际变化”条目，供我确认。要处理的公告：{target}。
1. 用 list_filings 找到公告，用 read_filing 读完；再用 get_research 读这家公司现有的观点和最近的边际变化。
2. 只写相对现有观点有变化的内容。已经记过的不重复写；没有实质变化就直说，不要硬凑。
3. 数字照公告原文抄，带单位、报告期和页码。公告里没有的不要补。
4. 每条用下面的格式，方便我直接贴进“边际变化.md”。影响方向只能填 正面、中性、负面 之一：

## {today}（资料日期 公告日期）

- **事件：**
- **影响方向：**
- **证据：** 《公告标题》第几页
- **对原有逻辑的修正：**
- **后续验证点：**

5. “对原有逻辑的修正”是你的推断，要写清依据的是我哪一条旧观点。不要建议改评级或目标价的具体数值。不要改任何文件。
"""


def review_catalysts(target: str, today: dt.date) -> str:
    return REVIEW_PROMPT.format(target=f" {target} " if target else "全部公司")


def draft_change(target: str, today: dt.date) -> str:
    if not target:
        raise AssistantError("起草边际变化要在 target 里写明公告标题或公司代码")
    return CHANGE_PROMPT.format(target=target, today=today.isoformat())


WORKFLOWS: dict[str, tuple[str, Callable[[str, dt.date], str]]] = {
    "review_catalysts": ("核查到期催化剂", review_catalysts),
    "draft_change": ("从公告起草边际变化", draft_change),
}


def steps(name: str, target: str, today: dt.date) -> str:
    if name not in WORKFLOWS:
        raise AssistantError(f"没有这个流程：{name}（可选 {'、'.join(WORKFLOWS)}）")
    return WORKFLOWS[name][1](target.strip(), today)
