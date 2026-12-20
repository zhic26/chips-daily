"""再測三個常見的當沖型態（事先決定好，不再調參數）。開盤價進場多扣 0.1% 滑價（開盤後才下單，成交價會差一點）。"""
import json
import numpy as np
import pandas as pd
exec(open('daytrade_bt.py', encoding='utf-8').read().split("up_set = ")[0])  # 共用資料與函式
SLIP = 0.001
gap = O / P_c - 1
lim_up = P_c * 1.095
lim_dn = P_c * 0.905
dtr = sh(np.where(V > 0, DTV / np.where(V > 0, V, 1), np.nan))

def trade2(mask, side):
    m = mask & liquid & np.isfinite(R) & (R > 0) & cap_ok
    t_idx, j_idx = np.nonzero(m)
    o, h, l, c, r = O[t_idx, j_idx], H[t_idx, j_idx], L[t_idx, j_idx], C[t_idx, j_idx], R[t_idx, j_idx]
    if side == 1:
        pnl = np.where(l <= o - r, -r, c - o)
    else:
        pnl = np.where(h >= o + r, -r, o - c)
    cost = (FEE + SLIP) * o
    return t_idx, j_idx, (pnl - cost) * LOTS, (r + cost) * LOTS

TEMPm = np.repeat(np.isfinite(P_temp)[:, None], N, axis=1)
more = {
    "開盤跳空漲 3% 以上（沒鎖漲停）就空，收盤補": ((gap >= 0.03) & (O < lim_up) & TEMPm, -1),
    "開盤跳空跌 3% 以上（沒鎖跌停）就買，收盤賣": ((gap <= -0.03) & (O > lim_dn) & TEMPm, 1),
    "前一天當沖比率 50% 以上的熱門股，開盤空、收盤補": ((dtr >= 0.5) & TEMPm, -1),
}
out = {}
for name, (mask, side) in more.items():
    t_idx, j_idx, pnl, risk = trade2(mask, side)
    key = np.abs(gap)
    out[name] = {"每筆": summary(t_idx, j_idx, pnl, risk), "每天最多 2 筆": summary(t_idx, j_idx, pnl, risk, 2, np.nan_to_num(key))}
    s = out[name]["每筆"]; s2 = out[name]["每天最多 2 筆"]
    print(name, {k: s[k] for k in ("筆數", "每筆平均（元）", "勝率%", "每筆平均（R）", "12 年合計（元）", "賺錢的年份")})
    print("   每天 2 筆：", {k: s2[k] for k in ("筆數", "每筆平均（元）", "勝率%", "12 年合計（元）", "最大回落（元）", "賺錢的年份")}, s2["逐年（千元）"])
d = json.load(open('out/daytrade.json', encoding='utf-8')); d.update(out)
json.dump(d, open('out/daytrade.json', 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
