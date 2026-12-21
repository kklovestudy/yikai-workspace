"""任务 docs.import（技术设计 6.6、7）：把上传暂存区里的文件逐个登记进文档库。

每个文件单独成败：校验元数据（类型必填，公司和行业至少一项）→ 再查一次指纹去重 → 复制进 files/ →
写 docs_index.json → 删暂存。重复文件跳过并说明已在库里的是哪一份。
"""

from __future__ import annotations

from pydantic import ValidationError

from workbench.modules.docs import library as lib

TASK_TYPE = "docs.import"


def docs_import(ctx) -> None:
    from workbench.tasks import TaskBlocked
    from workbench.workspace import runtime_dir

    items = ctx.params.get("items") or []
    if not isinstance(items, list) or not items:
        raise TaskBlocked("没有要导入的文件")
    ws = ctx.workspace
    if not ws or not ctx.workspace_id:
        raise TaskBlocked("还没有打开工作区")
    runtime = runtime_dir(ctx.workspace_id)
    ok, skipped, failed = [], [], []
    for i, it in enumerate(items):
        ctx.check_cancel()
        uid = (it or {}).get("upload_id", "")
        try:
            src, info = lib.get_upload(runtime, uid)
        except lib.DocError as e:
            failed.append(f"{(it or {}).get('name') or uid}：{e}")
            continue
        name = info["name"]
        try:
            meta = lib.DocMeta.model_validate((it or {}).get("meta") or {})
        except ValidationError as e:
            failed.append(f"{name}：{'；'.join(x['msg'].removeprefix('Value error, ') for x in e.errors())}")
            continue
        try:
            d = lib.add(ws, src, name, info["sha256"], meta)
        except lib.DocError as e:
            (skipped if "重复" in str(e) else failed).append(f"{name}：{e}")
            if "重复" in str(e):
                lib.drop_upload(runtime, uid)
            continue
        lib.drop_upload(runtime, uid)
        ok.append(d["title"])
        ctx.log(f"已导入 {name} → {d['path']}（{meta.type}，{meta.company_name or meta.industry}）")
        ctx.progress(100 * (i + 1) / len(items), f"导入 {name}")
    for s in skipped:
        ctx.log(s, "warn")
    for f in failed:
        ctx.log(f, "error")
    if not ok and failed:
        raise TaskBlocked(f"{len(failed)} 个文件没有导入", failed)
    parts = [f"导入 {len(ok)} 份"]
    if skipped:
        parts.append(f"跳过重复 {len(skipped)} 份")
    if failed:
        parts.append(f"失败 {len(failed)} 份")
    ctx.set_summary("，".join(parts))
    ctx.progress(100, "完成")
