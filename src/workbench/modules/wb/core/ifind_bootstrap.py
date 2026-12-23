"""iFinD 数据接口（HTTP）。只有“更新筹码数据”和“补 PB-ROE 历史”用，都要用户点按钮；首次建库的部分没有搬。

只发送证券代码、日期和指标名。令牌读 Windows 用户环境变量 ifind_api_refresh_token，每次运行换取 access_token，
只留在内存里，不写文件、不打印。也可以用 IFIND_TOKEN_FILE 指向一个 JSON 文件（含 refresh_token / access_token）。
"""
from __future__ import annotations

import datetime as dt
import json
import os
import time

import pandas as pd
import requests

BASE = os.environ.get("IFIND_DATA_API_BASE_URL", "https://quantapi.51ifind.com/api/v1").rstrip("/")
ALL_A_BLOCK = "001005010"      # iFinD 板块：全部A股（已实测 5582 只，含北交所）
CHUNK_CELLS = 150_000           # 单次请求上限 20 万单元格，留余量
MAX_CODES = 600


class IFinDError(RuntimeError):
    pass


def _env(*names):
    for n in names:
        v = os.environ.get(n)
        if v and v.strip() and not v.strip().startswith("your "):
            return v.strip()
    return None


class Client:
    def __init__(self):
        self._access = None
        self.cells_used = 0

    # ------------------------------------------------------------ 鉴权
    def _token_file(self):
        f = os.environ.get("IFIND_TOKEN_FILE")
        if f and os.path.exists(f):
            with open(f, encoding="utf-8-sig") as fh:
                return json.load(fh)
        return {}

    def _refresh(self):
        rt = _env("ifind_api_refresh_token", "IFIND_API_REFRESH_TOKEN") or self._token_file().get("refresh_token")
        if not rt:
            raise IFinDError("没有找到 iFinD 令牌：先设置 Windows 用户环境变量 ifind_api_refresh_token，再退出并重新打开工作台")
        r = requests.post(BASE + "/get_access_token", headers={"Content-Type": "application/json", "refresh_token": rt},
                          timeout=30)
        data = r.json()
        tok = (data.get("data") or {}).get("access_token")
        if not tok:
            raise IFinDError(f"换取 access_token 失败（错误码 {data.get('errorcode')}），请检查 refresh_token 是否过期")
        self._access = tok

    def token(self):
        if not self._access:
            self._access = _env("ifind_api_access_token", "IFIND_API_ACCESS_TOKEN") or self._token_file().get("access_token")
            if not self._access:
                self._refresh()
        return self._access

    def post(self, endpoint, payload, retry=True):
        r = requests.post(f"{BASE}/{endpoint}", headers={"Content-Type": "application/json", "access_token": self.token()},
                          json=payload, timeout=120)
        try:
            data = r.json()
        except ValueError:
            raise IFinDError(f"{endpoint} 返回非 JSON（HTTP {r.status_code}）")
        code = data.get("errorcode")
        if code not in (0, None):
            msg = str(data.get("errmsg", ""))
            if retry and (code in (-1010, -1302, -4302) or "token" in msg.lower()):
                self._refresh()
                return self.post(endpoint, payload, retry=False)
            raise IFinDError(f"{endpoint} 错误 {code}：{msg}")
        return data

    # ------------------------------------------------------------ 基础函数
    def universe(self, date: dt.date):
        d = self.post("data_pool", {"reportname": "p03291",
                                    "functionpara": {"date": date.strftime("%Y%m%d"), "blockname": ALL_A_BLOCK,
                                                     "iv_type": "allcontract"},
                                    "outputpara": "p03291_f001,p03291_f002,p03291_f003,p03291_f004"})
        t = d["tables"][0]["table"]
        return pd.DataFrame({"code": t["p03291_f002"], "name": t["p03291_f003"]})

    def basic(self, codes: list[str], indipara: list[dict]) -> pd.DataFrame:
        """THS_BD；自动分批。返回宽表：code + 各 indicator 列。"""
        n_ind = max(1, len(indipara))
        step = max(1, min(MAX_CODES, CHUNK_CELLS // n_ind))
        frames = []
        for i in range(0, len(codes), step):
            batch = codes[i:i + step]
            d = self.post("basic_data_service", {"codes": ",".join(batch), "indipara": indipara})
            self.cells_used += len(batch) * n_ind
            rows = []
            for t in d.get("tables", []):
                row = {"code": t["thscode"]}
                for k, v in (t.get("table") or {}).items():
                    row[k] = v[0] if isinstance(v, list) and v else None
                rows.append(row)
            frames.append(pd.DataFrame(rows))
            time.sleep(0.12)  # 单函数 QPS 10
        return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()

    def quota_left(self):
        try:
            d = self.post("get_data_volume", {})
            s = d["tables"]["BasicDataStat"]
            return int(s["limit"]) - int(s["usage"])
        except Exception:
            return None
