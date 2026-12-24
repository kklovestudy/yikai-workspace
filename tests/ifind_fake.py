"""假的 iFinD 和港交所：本机 HTTP 服务，返回合成数据。"""

from __future__ import annotations

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

STOCKS = {"600519.SH": ("样本甲", "食品饮料", 1.8e12), "000333.SZ": ("样本乙", "家用电器", 5e11), "601398.SH": ("样本丙", "银行", 2e12)}
HK = {"0300.HK": ("样本乙H", "样本乙公司", 6e11), "0700.HK": ("样本丁", "样本丁公司", 4e12)}


class Fake:
    """fail_after：处理这么多次取数后开始报错，模拟断网或额度用完。"""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []
        self.fail_after: int | None = None
        self.hk_down = False
        self.glitches: list[tuple[int, str]] = []  # 依次顶替正常回答的（HTTP 状态码, 正文）
        self.no_l2 = False
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a) -> None:
                pass

            def _send(self, body: str, kind: str, status: int = 0) -> None:
                raw = body.encode()
                self.send_response(status or (500 if fake.hk_down and kind == "text/html" else 200))
                self.send_header("Content-Type", f"{kind}; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self) -> None:
                self._send('<input name="__VIEWSTATE" value="x">', "text/html")

            def do_POST(self) -> None:
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
                if self.path == "/hk":
                    return self._send("" if fake.hk_down else fake.hk_page(raw), "text/html")
                name = self.path.rsplit("/", 1)[-1]
                if fake.glitches:
                    status, text = fake.glitches.pop(0)
                    return self._send(text, "application/json", status)
                body = json.loads(raw) if raw else {}
                self._send(json.dumps(fake.answer(name, body), ensure_ascii=False), "application/json")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def hk_page(self, form: str) -> str:
        from urllib.parse import parse_qs

        day = parse_qs(form)["txtShareholdingDate"][0]
        rows = "".join(f"<tr><td>股份代號: {c[:4]}</td><td>名稱: {n}</td><td>持股量: 100,000,000</td><td>百分比: 30.00%</td></tr>" for c, (n, _, _) in HK.items())
        return f'<input name="txtShareholdingDate" value="{day}"><tbody>{rows}</tbody>'

    def answer(self, name: str, body: dict) -> dict:
        if name == "get_access_token":
            return {"errorcode": 0, "data": {"access_token": "t"}}
        self.calls.append((name, body))
        if self.fail_after is not None and len(self.calls) > self.fail_after:
            return {"errorcode": -9999, "errmsg": "额度用完"}
        if name == "get_trade_dates":
            days = ["2026-10-30", "2026-11-30"] if body["functionpara"]["period"] == "M" else ["2026-12-21", "2026-12-22"]
            return {"errorcode": 0, "tables": {"time": days}}
        if name == "data_pool":
            return {"errorcode": 0, "tables": [{"table": {"p03291_f002": list(STOCKS), "p03291_f004": [v[0] for v in STOCKS.values()]}}]}
        if name == "basic_data_service":
            codes = body["codes"].split(",")
            if self.no_l2 and body["indipara"][0]["indiparams"][:1] == ["2"]:
                return {"errorcode": 0, "tables": [{"thscode": c, "table": {"ths_the_sw_industry_stock": [None]}} for c in codes]}
            return {"errorcode": 0, "tables": [{"thscode": c, "table": {i["indicator"]: [self.value(c, i)] for i in body["indipara"]}} for c in codes]}
        assert name == "smart_stock_picking", name
        return {"errorcode": 0, "tables": [{"table": self.pick(body["searchstring"])}]}

    @staticmethod
    def value(code: str, item: dict):
        key = item["indicator"]
        name, second, cap = (STOCKS.get(code) or HK[code])
        if "corp_cn_name" in key:
            return name + "公司" if code in STOCKS else second
        if "sw_industry" in key:
            return second if code in STOCKS else "传媒"
        if "short_name" in key:
            return name
        return {"ths_pb_latest_stock": 2.5, "ths_np_atoopc_stock": 4e9, "ths_total_equity_atoopc_stock": 3e10}.get(key, cap)

    @staticmethod
    def pick(q: str) -> dict:
        codes = re.findall(r"\d{6}\.S[HZ]", q)
        if "大于" in q:
            return {"股票代码": list(STOCKS), "股票简称": [v[0] for v in STOCKS.values()], "总市值[20261222]": [v[2] for v in STOCKS.values()]}
        n = len(codes)
        if "十大流通股东名称" in q:
            return {"股票代码": codes * 2, "流通股东排名": [1] * n + [2] * n, "流通股东名称": ["某某人寿保险股份有限公司"] * n + ["某某集团"] * n,
                    "流通股东类型": ["机构"] * 2 * n, "流通股东持股数量": [5e7] * 2 * n, "流通股东持股比例": [5.0 if "20260930" in q else 4.0] * n + [40.0] * n,
                    "流通股东持股市值": [1e9] * 2 * n, "流通股东持股状态": ["不变"] * 2 * n}
        return {"股票代码": codes, "陆股通持股占流通a股比": [3.0] * n, "总股本": [1e9] * n, "流通a股": [8e8] * n, "香港上市股": [2e8] * n}
