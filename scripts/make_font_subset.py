"""从完整的 Noto Serif SC 裁出界面标题用的子集。只在要换字体或补字时手动运行：

    uv run --no-project --with fonttools --with brotli python scripts/make_font_subset.py C:/Windows/Fonts/NotoSerifSC-VF.ttf

源字体按 SIL OFL 1.1 授权，许可证和产物放在一起。
"""

from __future__ import annotations

import sys
from pathlib import Path

from fontTools import subset
from fontTools.ttLib import TTFont
from fontTools.varLib import instancer

OUT = Path(__file__).resolve().parent.parent / "frontend" / "public" / "fonts" / "serif-sc-subset.woff2"
WEIGHTS = (700, 900)  # 界面里衬线字只用粗体


def charset() -> set[int]:
    """GB2312 的全部汉字和符号，加西文和中文标点。没收的生僻字由系统字体补。"""
    out: set[int] = set()
    for hi in range(0xA1, 0xF8):
        for lo in range(0xA1, 0xFF):
            try:
                out.add(ord(bytes((hi, lo)).decode("gb2312")))
            except UnicodeDecodeError:
                pass
    ranges = [(0x20, 0x7F), (0xA0, 0x100), (0x2010, 0x2060), (0x2190, 0x2194), (0x3000, 0x3040), (0xFF00, 0xFFF0)]
    for a, b in ranges:
        out.update(range(a, b))
    out.update((0x2212, 0x221A, 0x2264, 0x2265))
    return out


def main(source: str) -> None:
    options = subset.Options()
    options.layout_features = ["*"]
    options.name_IDs = ["*"]  # 版权和许可声明要跟着字体走
    font = TTFont(source)
    s = subset.Subsetter(options)
    s.populate(unicodes=charset())
    s.subset(font)  # 先裁字再收字重，快得多
    font = instancer.instantiateVariableFont(font, {"wght": WEIGHTS})
    OUT.parent.mkdir(parents=True, exist_ok=True)
    font.flavor = "woff2"
    font.save(OUT)
    print(OUT.name, OUT.stat().st_size)


if __name__ == "__main__":
    main(sys.argv[1])
