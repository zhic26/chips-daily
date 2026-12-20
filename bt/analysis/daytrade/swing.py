"""名單的進場觸發價、停損、停利（ATR、R 倍數）和均線出場，跟現行參考規則比。12 年（2014/3～2026/7 的名單），第 8 版不含千張大戶。
每筆扣 0.4%（一買一賣）。同一天同時碰到停損和停利，當作先停損（保守）。"""
import gc
import json
import time

import numpy as np
import pandas as pd

import long_setup as S

t0 = time.time()
AO, AH, AL, AC, RK, SC, lock, pk = S.AO, S.AH, S.AL, S.AC, S.RK, S.SC, S.lock, S.pk
T, MAXH, bench, mkt, cols, dates = S.T, S.MAXH, S.bench, S.mkt, S.cols, S.dates
Craw, Hraw, Lraw = S.C.values, S.H.values, S.L.values
COST = 0.004


def atr(h, l, c):
    pc = np.vstack([np.full((1, c.shape[1]), np.nan), c[:-1]])
    tr = np.fmax(h - l, np.fmax(np.abs(h - pc), np.abs(l - pc)))
    return pd.DataFrame(tr).rolling(14, min_periods=10).mean().values.astype(np.float32)


ATR = atr(AH, AL, AC)
ATRraw = atr(Hraw, Lraw, Craw)
MA = {n: pd.DataFrame(AC).rolling(n, min_periods=n).mean().values.astype(np.float32) for n in (5, 10, 20, 60)}
for k in ("P", "r", "vol", "avg", "tot", "inst5d", "days", "madd5", "lockdf", "rv", "rev", "ly", "y3", "Y3", "W0", "adj", "fac", "SBL", "GOOD", "O", "H", "L", "C"):
    if hasattr(S, k):
        delattr(S, k)
del Hraw, Lraw
gc.collect()
print("準備", round(time.time() - t0), "秒", flush=True)

# 名單（每天每個市場前 20 名）＋當天名單裡照分數的名次（網頁預設只列前 10 名）
trades = []
for i in range(S.start, T - MAXH - 2):
    row = np.where(pk.iloc[i].values)[0]
    for m in ("上市", "上櫃"):
        js = [j for j in row if mkt.iloc[j] == m]
        js.sort(key=lambda j: -SC[i, j])
        for p, j in enumerate(js):
            trades.append((i, j, m, p + 1))
print("名單交易", len(trades), flush=True)


def run(i, j, m, entry, plan, trend):
    e = i + 1
    if entry == "open":
        if lock[i, j]:
            return None
        px = AO[e, j]
        if not np.isfinite(px):
            return None
    else:  # 回踩：前一天收盤 − k × ATR 掛限價買，只等隔天一天
        a = ATR[i, j]
        if not np.isfinite(a) or not np.isfinite(AL[e, j]):
            return None
        trig = AC[i, j] - entry * a
        if AL[e, j] > trig:
            return "miss"
        px = min(AO[e, j], trig)
    stop = t1 = t2 = None
    if plan:
        R = 1.5 * ATR[i, j]
        if not np.isfinite(R) or R <= 0:
            return None
        stop, t1, t2 = px - R, px + 2 * R, px + 4 * R
    left, got, xl, ao = 1.0, 0.0, None, False
    t, last = e, min(T - 1, e + MAXH - 1)
    while t <= last:
        lo, hi, op, cl = AL[t, j], AH[t, j], AO[t, j], AC[t, j]
        if not np.isfinite(cl):
            t += 1
            continue
        if plan:
            if lo <= stop:  # 先看停損
                f = op if (t > e and op < stop) else stop
                got += left * (f / px - 1)
                left, xl, ao = 0, t, False
                break
            if t1 is not None and hi >= t1:
                f = op if (t > e and op > t1) else t1
                got += 0.5 * (f / px - 1)
                left, stop, t1 = 0.5, px, None  # 賣一半，停損移到成本
            if hi >= t2:
                f = op if (t > e and op > t2) else t2
                got += left * (f / px - 1)
                left, xl, ao = 0, t, False
                break
        sell = np.isnan(RK[t, j]) or RK[t, j] > 80
        if trend == "ma20" and np.isfinite(MA[20][t, j]) and cl < MA[20][t, j]:
            sell = True
        if trend == "bear":
            v = [MA[n][t, j] for n in (5, 10, 20, 60)]
            if all(np.isfinite(v)) and v[0] < v[1] < v[2] < v[3]:
                sell = True
        if t - e + 1 >= MAXH:
            got += left * (cl / px - 1)
            left, xl, ao = 0, t, False
            break
        if sell:
            u = t + 1
            while u < T and not np.isfinite(AO[u, j]):
                u += 1
            if u >= T:
                return None
            got += left * (AO[u, j] / px - 1)
            left, xl, ao = 0, u, True
            break
        t += 1
    if left > 0:
        return None
    b = bench(m, e, xl, ao)
    return (got - COST, got - b, xl - e + (0 if ao else 1))


VARIANTS = {
    "現行：隔天開盤買，掉出前 80 名或抱滿 60 天賣": ("open", False, None),
    "回踩才買（前一天收盤 − 0.5 ATR，等一天）": (0.5, False, None),
    "開盤買＋停損 1.5 ATR、停利一 2R 賣一半、停利二 4R": ("open", True, None),
    "回踩才買＋停損停利（截圖那種計畫）": (0.5, True, None),
    "同上，但只做一張停損最多賠 1,500 元的": (0.5, True, "cap"),
    "開盤買，收盤跌破月線就賣": ("open", False, "ma20"),
    "開盤買，均線空頭排列就賣": ("open", False, "bear"),
}


def stats(rs):
    if not rs:
        return None
    a = np.array(rs, dtype=float)
    r, ex, hd = a[:, 0], a[:, 1], a[:, 2]
    w = r > 0
    return {"筆數": len(r), "每筆淨報酬%": round(r.mean() * 100, 2), "中位數%": round(float(np.median(r)) * 100, 2),
            "勝率%": round(w.mean() * 100, 1), "平均賺%": round(r[w].mean() * 100, 2) if w.any() else None,
            "平均賠%": round(r[~w].mean() * 100, 2) if (~w).any() else None,
            "超額%（同期同市場，不扣成本）": round(ex.mean() * 100, 2), "平均抱幾天": round(hd.mean(), 1),
            "最差 5%": round(float(np.percentile(r, 5)) * 100, 1)}


out = {}
yrs = dates.year.values
for name, (entry, plan, trend) in VARIANTS.items():
    t1 = time.time()
    rows = {"全部 20 名": [], "前 10 名": [], "2014～2017": [], "2018～2021": [], "2022～2026": []}
    miss = fill = 0
    capped = 0
    for (i, j, m, p) in trades:
        if trend == "cap" and not (np.isfinite(ATRraw[i, j]) and (1.5 * ATRraw[i, j] + 0.004 * Craw[i, j]) * 1000 <= 1500):
            capped += 1
            continue
        res = run(i, j, m, entry, plan, None if trend == "cap" else trend)
        if res == "miss":
            miss += 1
            continue
        if res is None:
            continue
        fill += 1
        rows["全部 20 名"].append(res)
        if p <= 10:
            rows["前 10 名"].append(res)
        y = yrs[i]
        rows["2014～2017" if y <= 2017 else "2018～2021" if y <= 2021 else "2022～2026"].append(res)
    out[name] = {k: stats(v) for k, v in rows.items()}
    if entry != "open":
        out[name]["成交率%"] = round(fill / max(1, fill + miss) * 100, 1)
    if trend == "cap":
        out[name]["因為一張可能賠超過 1,500 被排除%"] = round(capped / len(trades) * 100, 1)
    print(name, out[name]["全部 20 名"], round(time.time() - t1), "秒", flush=True)

json.dump(out, open("out/swing.json", "w"), ensure_ascii=False, indent=1)
print("完成", round(time.time() - t0), "秒")
