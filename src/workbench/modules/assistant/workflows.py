"""固定的研究流程。同一份步骤既是 MCP 提示词，也能用 get_workflow 当工具取：不是每个 AI 工具都支持提示词。"""

from __future__ import annotations

import datetime as dt
import re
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


DIGEST_DAYS = 30  # 摘要新公告默认往前看多少天的导入；读过的不重做，所以放宽一点也不会重复
DIGEST_BATCH = 10  # 一次最多做几份，免得后面几份读得潦草

# “边际变化.md”的一条，两个流程共用；要能被知识库按契约写法读出来
CHANGE_ENTRY = """\
## {today}（资料日期 公告日期）

- **事件：**
- **影响方向：**
- **证据：** 《公告标题》第几页
- **对原有逻辑的修正：**
- **后续验证点：**
"""

DIGEST_PROMPT = """\
请给 {since} 起导入文档库的新公告逐份写摘要{only}，供我确认。
1. 调 list_filings（{args}），next_offset 不为空就继续取完。
2. 下面两种不重做，只在最后列出标题，我点名了再做：read_on 有日期的（以前读到过末页）；\
边际变化的证据里已经写了这份公告《标题》的（已经记过，用 get_research 查，changes 填 50）。
3. 其余的按公告日期从新到旧，逐份用 read_filing 读到 next 为空，读完一份就写完它的摘要，再读下一份。\
超过 {batch} 份时先做 {batch} 份。
4. 每份摘要写：
   - 公司和代码、《公告标题》、公告日期、一句话结论；
   - 关键数字：照原文抄，带单位、币种、报告期和页码；原文没有的不补，也不要自己推算；
   - 和现有观点的关系：用 get_research 读我对这家公司的观点和最近的边际变化。笔记没开放或没有这家公司\
就写明，不要倒推。
5. 只有相对现有观点有实质变化的，才附一条可以直接贴进“边际变化.md”的草稿。影响方向只能填 正面、中性、负面 \
之一；“对原有逻辑的修正”是你的推断，写清依据的是哪一条旧观点；不要建议改评级或目标价的具体数值。格式：

{entry}
6. 读不了的（扫描件、原文不在本机、被判为券商研报等）列出标题和原因，不要凭标题写摘要。
7. 开头写明范围：起始日期、筛选词、清单里几份、这次做了几份、还剩几份。没有新公告就直说。不要改任何文件。
"""


CHANGE_PROMPT = """\
请根据公告起草“边际变化”条目，供我确认。要处理的公告：{target}。
1. 用 list_filings 找到公告，用 read_filing 读完；再用 get_research 读这家公司现有的观点和最近的边际变化。
2. 只写相对现有观点有变化的内容。已经记过的不重复写；没有实质变化就直说，不要硬凑。
3. 数字照公告原文抄，带单位、报告期和页码。公告里没有的不要补。
4. 每条用下面的格式，方便我直接贴进“边际变化.md”。影响方向只能填 正面、中性、负面 之一：

""" + CHANGE_ENTRY + """
5. “对原有逻辑的修正”是你的推断，要写清依据的是我哪一条旧观点。不要建议改评级或目标价的具体数值。不要改任何文件。
"""


def review_catalysts(target: str, today: dt.date) -> str:
    return REVIEW_PROMPT.format(target=f" {target} " if target else "全部公司")


def draft_change(target: str, today: dt.date) -> str:
    if not target:
        raise AssistantError("起草边际变化要在 target 里写明公告标题或公司代码")
    return CHANGE_PROMPT.format(target=target, today=today.isoformat())


def digest_filings(target: str, today: dt.date) -> str:
    """target 里可以有一个起始日期，剩下的当筛选词。"""
    dates = re.findall(r"\d{4}-\d{2}-\d{2}", target)
    query = re.sub(r"\d{4}-\d{2}-\d{2}", "", target).strip(" ，、,")
    wrong = AssistantError("target 里的日期写成 YYYY-MM-DD，只写一个起始日期")
    # 别的日期写法不能当筛选词：那样会一份都匹配不到，看起来像没有新公告
    if len(dates) > 1 or re.search(r"\d{1,4}\s*[-/.月]\s*\d{1,2}", query):
        raise wrong
    try:
        since = dt.date.fromisoformat(dates[0]) if dates else today - dt.timedelta(days=DIGEST_DAYS)
    except ValueError as e:
        raise wrong from e
    args = f'imported_since="{since.isoformat()}"' + (f', query="{query}"' if query else "")
    return DIGEST_PROMPT.format(since=since.isoformat(), only=f"（只要和 {query} 有关的）" if query else "",
                                args=args, batch=DIGEST_BATCH, entry=CHANGE_ENTRY.format(today=today.isoformat()))


WORKFLOWS: dict[str, tuple[str, Callable[[str, dt.date], str]]] = {
    "review_catalysts": ("核查到期催化剂", review_catalysts),
    "draft_change": ("从公告起草边际变化", draft_change),
    "digest_filings": ("摘要新公告", digest_filings),
}


def steps(name: str, target: str, today: dt.date) -> str:
    if name not in WORKFLOWS:
        raise AssistantError(f"没有这个流程：{name}（可选 {'、'.join(WORKFLOWS)}）")
    return WORKFLOWS[name][1](target.strip(), today)
