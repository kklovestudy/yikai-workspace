"""DCF 反算终局利润 L —— 复刻《【华源邹佩轩】DCF反算终局模板》。

市值 V = Σ_{t=1..3} E_t/(1+r)^(t1+t-1)                     （E1/E2/E3 = 一致预期）
       + Σ_{k=1..N} E_{3+k}/(1+r)^(t1+2+k)                （E3 → L 过渡 N 年）
       + L·(1+g)/(r-g)/(1+r)^(t1+2+N)                     （第 N 年的下一年起稳态永续）
过渡路径：E3>0 且 V>PV(E1~E3) 时按等比 E_{3+k}=E3·(L/E3)^(k/N)，否则按线性 E3+(L-E3)·k/N（模板同规则）。
等比情形模板用 7 次牛顿迭代；这里用二分法解到机器精度（收敛时两者一致）。
"""
from __future__ import annotations

import numpy as np


def solve_L(V, E1, E2, E3, r, g=0.0, N=7, t1=1):
    """向量化求解。返回 (L, mode)；mode: 'geo' 等比 / 'lin' 线性 / '' 无法计算。"""
    V, E1, E2, E3 = (np.asarray(x, dtype=float) for x in (V, E1, E2, E3))
    r = np.broadcast_to(np.asarray(r, dtype=float), V.shape)
    g = np.broadcast_to(np.asarray(g, dtype=float), V.shape)
    ok = np.isfinite(V) & np.isfinite(E1) & np.isfinite(E2) & np.isfinite(E3) & (V > 0) & (r > g)
    k = np.arange(1, N + 1, dtype=float)
    disc_k = (1 + r[:, None]) ** (t1 + 2 + k[None, :])            # (n, N)
    disc_T = (1 + r) ** (t1 + 2 + N)
    pv3 = E1 / (1 + r) ** t1 + E2 / (1 + r) ** (t1 + 1) + E3 / (1 + r) ** (t1 + 2)
    rem = V - pv3
    geo = ok & (E3 > 0) & (rem > 0)
    lin = ok & ~geo

    L = np.full(V.shape, np.nan)
    # ---- 线性（闭式解）
    a = np.sum((1 - k / N)[None, :] / disc_k, axis=1)
    b = np.sum((k / N)[None, :] / disc_k, axis=1) + (1 + g) / (r - g) / disc_T
    with np.errstate(invalid="ignore", divide="ignore"):
        L_lin = (rem - E3 * a) / b
    L[lin] = L_lin[lin]

    # ---- 等比：f(x) = E3·[Σ x^k/disc_k + x^N·(1+g)/(r-g)/disc_T] − rem = 0，x>0 单调递增
    if geo.any():
        idx = np.where(geo)[0]
        e3, rm, dk, dT, rr, gg = E3[idx], rem[idx], disc_k[idx], disc_T[idx], r[idx], g[idx]

        def f(x):
            return e3 * (np.sum(x[:, None] ** k[None, :] / dk, axis=1) + x ** N * (1 + gg) / (rr - gg) / dT) - rm

        lo = np.full(len(idx), 1e-9)
        hi = np.full(len(idx), 2.0)
        for _ in range(200):           # 扩大上界直到 f(hi) > 0
            bad = f(hi) < 0
            if not bad.any():
                break
            hi[bad] *= 2
        for _ in range(200):
            mid = (lo + hi) / 2
            pos = f(mid) > 0
            hi = np.where(pos, mid, hi)
            lo = np.where(pos, lo, mid)
        x = (lo + hi) / 2
        L[idx] = e3 * x ** N

    mode = np.where(geo, "geo", np.where(lin, "lin", ""))
    return L, mode


def path(E3, L, mode, N=7):
    """过渡期逐年利润（用于报告展示）。"""
    k = np.arange(1, N + 1)
    if mode == "geo":
        return E3 * (L / E3) ** (k / N)
    return E3 + (L - E3) * k / N


def value_check(V, E1, E2, E3, L, mode, r, g=0.0, N=7, t1=1):
    """正算市值，用于闭环校验（应等于 V）。"""
    p = path(E3, L, mode, N)
    pv = E1 / (1 + r) ** t1 + E2 / (1 + r) ** (t1 + 1) + E3 / (1 + r) ** (t1 + 2)
    pv += sum(p[i] / (1 + r) ** (t1 + 3 + i) for i in range(N))
    pv += L * (1 + g) / (r - g) / (1 + r) ** (t1 + 2 + N)
    return pv


def dynamic_pe(K, r, N=10):
    """速查表：天花板倍数 K、折现率 r → 合理动态 PE（模板附一）。"""
    t = np.arange(1, N + 1)
    return (np.sum(K ** (t / N) / (1 + r) ** t) + K / r / (1 + r) ** N) / K ** (1 / N)


def narrative(le3, e0, e1, mode, thresholds):
    """叙事类型（基准折现率）。thresholds = [0.6, 0.9, 1.2, 2, 4]"""
    names = ["衰退叙事", "下滑叙事", "平台叙事", "温和成长", "长坡厚雪", "极限叙事"]
    if mode == "":
        return ""
    if mode == "lin" or le3 is None or not np.isfinite(le3):
        return "亏损/特殊（单独建模）"
    # e0 为空是还没有基准年年报（新股），不等于亏损
    if (np.isfinite(e0) and e0 <= 0) or not (np.isfinite(e1) and e1 > 0):
        return "困境反转（当前亏损）"
    i = int(np.searchsorted(np.asarray(thresholds), le3, side="right"))
    return names[i]
