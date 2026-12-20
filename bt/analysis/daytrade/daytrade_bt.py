"""當沖規則的粗略回測（12 年日資料 2014/4～2026/10）。只有每天的開高低收，所以：
開盤進場、收盤出場（代替 13:20 前平倉）；停損用當天最低（做空用最高）判斷，碰到就當作停損成交。
停利沒有用：日 K 看不出同一天是先碰停損還是先碰停利。一張一張算，成本＝手續費 0.1425% 打 5 折 × 2＋當沖證交稅 0.15%。"""
import json

import numpy as np
import pandas as pd

z = np.load('out/ohlcv.npz', allow_pickle=False)
O, H, L, C, V, DIFF, DTV = (z[k].astype(np.float64) for k in ('O', 'H', 'L', 'C', 'V', 'DIFF', 'DTV'))
dates = pd.to_datetime(z['dates'])
D, N = C.shape
temp = pd.read_csv('out/temp_series.csv', index_col=0, parse_dates=True)['temp'].reindex(dates).values
FEE = 0.001425 * 0.5 * 2 + 0.0015
LOTS = 1000

prev = C - DIFF                       # 證交所的參考價（已調整除權息）
r1 = DIFF / prev                      # 當天漲跌幅
rng = H - L
pos = np.where(rng > 0, (C - L) / np.where(rng > 0, rng, 1), 0.5)
lots = V / 1000
avg20 = pd.DataFrame(lots).rolling(20, min_periods=15).mean().shift(1).values   # 不含當天
vr = lots / avg20
pc = np.vstack([np.full((1, N), np.nan), C[:-1]])
tr = np.fmax(H - L, np.fmax(np.abs(H - pc), np.abs(L - pc)))
ATR = pd.DataFrame(tr).rolling(14, min_periods=10).mean().values

# t 天交易用 t−1 天收盤後的資料
def sh(x):
    return np.vstack([np.full((1, N), np.nan), x[:-1]])

P_r1, P_pos, P_vr, P_avg, P_atr, P_c, P_temp = sh(r1), sh(pos), sh(vr), sh(avg20), sh(ATR), sh(C), np.concatenate([[np.nan], temp[:-1]])
liquid = (P_avg >= 2000) & (P_c >= 10) & (P_c <= 150) & np.isfinite(O) & np.isfinite(C) & (V > 0)
R = 0.5 * P_atr
cap_ok = (R + FEE * P_c) * LOTS <= 1500


def trade(mask, side, stop=True, chase=0.03):
    """回傳每筆的 (t, j, 損益元, R 元)。side=1 做多、-1 做空。"""
    m = mask & liquid & np.isfinite(R) & (R > 0)
    if stop:
        m &= cap_ok
    if chase is not None:
        gap = O / P_c - 1
        m &= (gap <= chase) if side == 1 else (gap >= -chase)
    t_idx, j_idx = np.nonzero(m)
    o, h, l, c, r = O[t_idx, j_idx], H[t_idx, j_idx], L[t_idx, j_idx], C[t_idx, j_idx], R[t_idx, j_idx]
    if side == 1:
        pnl = np.where(stop & (l <= o - r), -r, c - o) if stop else c - o
    else:
        pnl = np.where(stop & (h >= o + r), -r, o - c) if stop else o - c
    cost = FEE * o
    return t_idx, j_idx, (pnl - cost) * LOTS, (r + cost) * LOTS


def summary(t_idx, j_idx, pnl, risk, per_day=None, key=None):
    if per_day:  # 每天最多做 per_day 筆：照 key（前一天量比）由大到小挑
        df = pd.DataFrame({"t": t_idx, "k": key[t_idx, j_idx], "pnl": pnl, "risk": risk})
        df = df.sort_values(["t", "k"], ascending=[True, False]).groupby("t").head(per_day)
        t_idx, pnl, risk = df["t"].values, df["pnl"].values, df["risk"].values
    if not len(pnl):
        return None
    win = pnl > 0
    daily = pd.Series(pnl).groupby(dates[t_idx]).sum()
    eq = daily.cumsum()
    dd = (eq - eq.cummax()).min()
    yr = pd.Series(pnl).groupby(dates[t_idx].year).sum()
    mon = daily.groupby(daily.index.to_period("M")).sum()
    return {"筆數": int(len(pnl)), "有交易的天數": int(daily.size), "每筆平均（元）": round(float(pnl.mean())), "中位數（元）": round(float(np.median(pnl))),
            "勝率%": round(float(win.mean()) * 100, 1), "平均賺（元）": round(float(pnl[win].mean())) if win.any() else None,
            "平均賠（元）": round(float(pnl[~win].mean())) if (~win).any() else None,
            "每筆平均（R）": round(float((pnl / risk).mean()), 3), "12 年合計（元）": round(float(pnl.sum())),
            "最大回落（元）": round(float(dd)), "賺錢的月份%": round(float((mon > 0).mean()) * 100, 1),
            "賺錢的年份": f"{int((yr > 0).sum())}/{len(yr)}", "逐年（千元）": {int(k): round(v / 1000, 1) for k, v in yr.items()}}


up_set = (P_r1 >= 0.05) & (P_pos >= 0.8) & (P_vr >= 2)
dn_set = (P_r1 <= -0.05) & (P_pos <= 0.2) & (P_vr >= 2)
warm = P_temp >= 35
cold = P_temp < 35
hot = P_temp > 65
TEMP = np.repeat(np.isfinite(P_temp)[:, None], N, axis=1)
ALL = np.ones_like(liquid)
variants = {
    "對照：所有流動性夠的股票，開盤買收盤賣（不停損）": (ALL & TEMP, 1, False, None),
    "對照：所有流動性夠的股票，開盤空收盤補（不停損）": (ALL & TEMP, -1, False, None),
    "強勢做多：前一天漲 5% 以上、收在高點附近、量 2 倍": (up_set & TEMP, 1, True, 0.03),
    "強勢做多，只在溫度 35 以上": (up_set & warm[:, None], 1, True, 0.03),
    "弱勢做空：前一天跌 5% 以上、收在低點附近、量 2 倍": (dn_set & TEMP, -1, True, 0.03),
    "弱勢做空，只在溫度 35 以下（偏冷主攻做空）": (dn_set & cold[:, None], -1, True, 0.03),
    "強勢做多，不停損": (up_set & TEMP, 1, False, 0.03),
    "弱勢做空，不停損": (dn_set & TEMP, -1, False, 0.03),
}
out = {}
for name, (mask, side, stop, chase) in variants.items():
    t_idx, j_idx, pnl, risk = trade(mask, side, stop, chase)
    out[name] = {"每筆": summary(t_idx, j_idx, pnl, risk), "每天最多 2 筆": summary(t_idx, j_idx, pnl, risk, 2, P_vr)}
    s = out[name]["每筆"]
    print(name, {k: s[k] for k in ("筆數", "每筆平均（元）", "勝率%", "每筆平均（R）", "12 年合計（元）")} if s else None, flush=True)
json.dump(out, open('out/daytrade.json', 'w'), ensure_ascii=False, indent=1)
