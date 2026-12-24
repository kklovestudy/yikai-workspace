"""工作台目录约定。

财务工作台/
├─ 启动工作台.bat      唯一入口（菜单）
├─ 工作台.xlsx         看结果
├─ Wind取数表.xlsx     在 Wind 插件里刷新
├─ 报告/  导出/  收件箱/
├─ 使用说明.md
└─ _系统/              程序、数据库、参数、日志、已入库（平时不用打开）
"""
import os
import re
from pathlib import Path

# 唯一和原程序不同的地方：文件夹由投研工作台传入，不再按本文件的位置推算；没传就报错，不猜
ROOT = Path(os.environ["WB_ROOT"])
SYS = ROOT / "_系统"

def file_name(stem: str) -> str:
    """证券简称等拼进文件名前用：Windows 不许的字符换成全角（*ST → ＊ST），控制字符去掉。

    不换成下划线：报告列表按下划线拆名称和代码。
    """
    return re.sub(r"[\x00-\x1f]", "", stem).translate(str.maketrans('\\/:*?"<>|', "＼／：＊？＂＜＞｜"))


# 日常会用到的（根目录）
WORKBENCH = ROOT / "工作台.xlsx"
TEMPLATE_FILE = ROOT / "Wind取数表.xlsx"
# 也可以拆成两份：日常那份小，每次更新都刷新；财报那份大，财报季才刷新
TEMPLATE_DAILY = ROOT / "Wind取数表-日常.xlsx"
TEMPLATE_FIN = ROOT / "Wind取数表-财报.xlsx"
TEMPLATES = (TEMPLATE_FILE, TEMPLATE_DAILY, TEMPLATE_FIN)  # 导入顺序
REPORTS = ROOT / "报告"
EXPORTS = ROOT / "导出"
INBOX = ROOT / "收件箱"            # 放 Wind 导出 Excel，更新时自动识别导入
OUTPUT = ROOT                     # 工作台被占用时另存的位置

# 系统内部（_系统/）
PROGRAM = SYS / "程序"
CONFIG = SYS / "配置"
PARAM_FILE = CONFIG / "参数设置.xlsx"
DATA = SYS / "数据"
# 只读的功能（报告）直接读用户的数据库，不复制；写数据库的仍然只在副本上做
DB_FILE = Path(os.environ.get("WB_DB") or DATA / "finance.duckdb")
ARCHIVE = SYS / "已入库"           # 导入成功后自动移入，文件名加日期前缀
LOGS = SYS / "更新日志"


def ensure_dirs():
    for p in (INBOX, REPORTS, EXPORTS, CONFIG, DATA, ARCHIVE, LOGS):
        p.mkdir(parents=True, exist_ok=True)
