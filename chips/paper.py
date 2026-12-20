"""當沖紙上交易（不下真單）：每天收盤後照固定規則，挑下一個交易日最多 2 筆當沖，隔天收盤後用那天的開高低收結算。

規則（2026-12 用 2014/4～2026/10 回測過，之後不再調；回測結果在 config.json 的 paper.backtest）：
- 市場溫度 35 以下只做空、65 以上只做多、中間兩邊都做；不做的那一邊列成「降級觀察」。
- 強勢（做多）：前一天漲 5% 以上、收在當天高低區間的上 20%、成交量是前 20 天平均的 2 倍以上。
  弱勢（做空）：前一天跌 5% 以上、收在下 20%、量 2 倍以上。
- 前 20 天平均量 2,000 張以上、股價 10～150 元；一張的停損（0.5 個 ATR）加成本超過 1,500 元的不做。
- 照量比由大到小排；隔天開盤照順序找，最多做 2 筆。做多開盤比昨收高 3% 以上、做空開盤比昨收低 3% 以上就跳過。
- 開盤價進場；停損＝進場價 ∓ 0.5 ATR，當天最低（做空看最高）碰到就算停損出場；沒碰到就用收盤價出場（代替 13:20 前平倉）。
- 一張計，成本＝手續費 0.1425% 打 5 折、買賣各一次，加當沖證交稅 0.15%。
計畫在交易日 09:00 以前存下來就不再改；09:00 以後才存的標成「晚了」，照樣結算，但不算進成績。
"""
import datetime as dt
import json
import os

from . import store, tcal
from .model import Q_CLOSE, Q_DIFF, Q_HIGH, Q_LOW, Q_MKT, Q_NAME, Q_OPEN, Q_VOL

PDIR = os.path.join(store.ROOT, "data", "paper")
RULE = {"move": 0.05, "pos": 0.2, "vr": 2.0, "avg": 2000, "pmin": 10, "pmax": 150, "atr": 0.5, "cap": 1500,
        "chase": 0.03, "n": 2, "cold": 35, "hot": 65}
FEE = 0.001425 * 0.5 * 2 + 0.0015
LOT = 1000


def _p(*a):
    return os.path.join(PDIR, *a)


def _read(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _write(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)


def tick(p):
    """台股的升降單位。"""
    for top, t in ((10, 0.01), (50, 0.05), (100, 0.1), (500, 0.5), (1000, 1)):
        if p < top:
            return t
    return 5


def snap(p, up):
    """價格對齊到升降單位（up=True 往上取）。"""
    t = tick(p)
    k = p / t
    k = int(k) + (1 if up and k != int(k) else 0)
    return round(k * t, 2)


def features(days, exs):
    """days 新到舊，用 days[0] 收盤後的資料算每檔的漲跌、收盤位置、量比、20 日均量、ATR14。"""
    d0 = days[0]
    q0 = exs[d0]["q"]
    hist = [exs[d]["q"] for d in days[1:21]]
    out = {}
    for code, q in q0.items():
        c, diff, o, hi, lo, v = q[Q_CLOSE], q[Q_DIFF], q[Q_OPEN], q[Q_HIGH], q[Q_LOW], q[Q_VOL]
        if None in (c, diff, o, hi, lo) or not v or c - diff <= 0:
            continue
        vols = [x[code][Q_VOL] / 1000 for x in hist if code in x and x[code][Q_VOL]]
        if len(vols) < 15:
            continue
        avg = sum(vols) / len(vols)
        trs, prev = [], None
        for d in reversed(days[:15]):  # 舊到新，前一天收盤算真實區間
            x = exs[d]["q"].get(code)
            if not x or None in (x[Q_HIGH], x[Q_LOW], x[Q_CLOSE]) or not x[Q_VOL]:
                prev = None
                continue
            if prev is not None:
                trs.append(max(x[Q_HIGH] - x[Q_LOW], abs(x[Q_HIGH] - prev), abs(x[Q_LOW] - prev)))
            prev = x[Q_CLOSE]
        if len(trs) < 10:
            continue
        atr = sum(trs[-14:]) / len(trs[-14:])
        out[code] = {"name": q[Q_NAME], "market": q[Q_MKT], "close": c, "move": diff / (c - diff),
                     "pos": (c - lo) / (hi - lo) if hi > lo else 0.5, "vr": v / 1000 / avg if avg else 0,
                     "avg": avg, "atr": atr}
    return out


def candidates(feat, heat):
    """回傳 (要做的, 降級觀察)，都照量比由大到小。heat 是市場溫度。"""
    R = RULE
    longs, shorts = [], []
    for code, f in feat.items():
        if f["avg"] < R["avg"] or not R["pmin"] <= f["close"] <= R["pmax"] or f["vr"] < R["vr"]:
            continue
        risk = R["atr"] * f["atr"]
        if risk <= 0 or (risk + FEE * f["close"]) * LOT > R["cap"]:
            continue
        row = dict(f, code=code, risk=round(risk, 3))
        if f["move"] >= R["move"] and f["pos"] >= 1 - R["pos"]:
            longs.append(dict(row, side="long"))
        elif f["move"] <= -R["move"] and f["pos"] <= R["pos"]:
            shorts.append(dict(row, side="short"))
    key = lambda x: -x["vr"]  # noqa: E731
    longs.sort(key=key)
    shorts.sort(key=key)
    if heat < R["cold"]:
        return shorts, longs
    if heat > R["hot"]:
        return longs, shorts
    return sorted(longs + shorts, key=key), []


def _plan_row(x):
    c, r, up = x["close"], x["risk"], x["side"] == "long"
    lim = snap(c * (1 + RULE["chase"]), False) if up else snap(c * (1 - RULE["chase"]), True)
    return {"code": x["code"], "name": x["name"], "market": x["market"], "side": x["side"], "prevClose": c,
            "move": round(x["move"] * 100, 2), "pos": round(x["pos"], 2), "vr": round(x["vr"], 2), "avg": round(x["avg"]),
            "risk": r, "limit": lim, "stopAtPrev": snap(c - r, False) if up else snap(c + r, True),
            "maxLoss": round((r + FEE * c) * LOT)}


def make_plan(d0, td, approx, days, exs, heat, now):
    feat = features(days, exs)
    trade, watch = candidates(feat, heat["score"])
    s = heat["score"]
    mode = "short" if s < RULE["cold"] else "long" if s > RULE["hot"] else "both"
    open_at = dt.datetime.combine(td, dt.time(9, 0))
    return {"tradeDate": td.isoformat(), "approxDate": approx, "basedOn": d0.isoformat(),
            "createdAt": now.isoformat(timespec="minutes"), "late": now.replace(tzinfo=None) >= open_at,
            "heat": s, "heatLabel": heat.get("label"), "mode": mode,
            "trade": [_plan_row(x) for x in trade[:8]], "watch": [_plan_row(x) for x in watch[:6]],
            "count": {"trade": len(trade), "watch": len(watch)}}


def settle(plan, ex):
    """用交易日當天的行情結算：照順序找開盤沒超過追價上限的，最多做 n 筆。"""
    q = (ex or {}).get("q") or {}
    out, done = [], 0
    for x in plan["trade"]:
        if done >= RULE["n"]:
            break
        r = q.get(x["code"])
        row = {"tradeDate": plan["tradeDate"], "code": x["code"], "name": x["name"], "side": x["side"],
               "prevClose": x["prevClose"], "risk": x["risk"], "late": plan.get("late", False)}
        if not r or None in (r[Q_OPEN], r[Q_HIGH], r[Q_LOW], r[Q_CLOSE]) or not r[Q_VOL]:
            out.append(dict(row, how="沒有成交"))
            continue
        o, hi, lo, c = r[Q_OPEN], r[Q_HIGH], r[Q_LOW], r[Q_CLOSE]
        up = x["side"] == "long"
        if (up and o > x["limit"]) or (not up and o < x["limit"]):
            out.append(dict(row, how="開盤超過追價上限，沒做", open=o))
            continue
        stop = o - x["risk"] if up else o + x["risk"]
        hit = lo <= stop if up else hi >= stop
        exit_ = stop if hit else c
        gain = (exit_ - o) if up else (o - exit_)
        pnl = round((gain - FEE * o) * LOT)
        out.append(dict(row, how="停損" if hit else "收盤出場", entry=o, exit=round(exit_, 3), high=hi, low=lo, close=c,
                        pnl=pnl, r=round(pnl / ((x["risk"] + FEE * o) * LOT), 2)))
        done += 1
    return out


def run(days, exs, now, years, closed):
    """days 新到舊（days[0] 是最新有收盤資料的交易日）。先結算還沒結算的計畫，再替下一個交易日做計畫（已經有就不動）。"""
    log = []
    res = _read(_p("results.json"), {"settled": [], "trades": []})
    pdir = _p("plans")
    plans = sorted(n[:-5] for n in os.listdir(pdir) if n.endswith(".json")) if os.path.isdir(pdir) else []
    for td in plans:
        d = dt.date.fromisoformat(td)
        if td in res["settled"] or d > days[0]:
            continue
        ex = exs.get(d) or store.load_daily(d)
        if not ex:
            if d < days[0]:  # 後面的日子都有資料了，這天卻沒有：臨時休市（例如颱風假），沒有交易
                res["settled"].append(td)
                log.append(f"{td} 休市，沒有交易")
            continue  # 資料還沒到：之後再結算
        plan = _read(os.path.join(pdir, td + ".json"))
        rows = settle(plan, ex)
        res["trades"].extend(rows)
        res["settled"].append(td)
        log.append(f"{td} 結算 {sum(1 for r in rows if 'pnl' in r)} 筆")
    if log:
        res["settled"].sort()
        _write(_p("results.json"), res)
    d0 = days[0]
    td, approx = tcal.nth_trading_day(d0, 1, years, closed)
    path = os.path.join(pdir, td.isoformat() + ".json")
    heat = ((store.load_picks(d0) or {}).get("temp") or {}).get("heat")
    if not os.path.exists(path) and heat and len(days) >= 21:
        plan = make_plan(d0, td, approx, days, exs, heat, now)
        _write(path, plan)
        log.append(f"{td} 計畫：溫度 {heat['score']}，{len(plan['trade'])} 檔候選" + ("（晚了，不算成績）" if plan["late"] else ""))
    return "；".join(log)


def summary(cfg, keep=30):
    """網頁用：下一份計畫、紙上成績（不含晚了的）、最近的交易。"""
    pdir = _p("plans")
    plans = sorted(n[:-5] for n in os.listdir(pdir) if n.endswith(".json")) if os.path.isdir(pdir) else []
    nxt = _read(os.path.join(pdir, plans[-1] + ".json")) if plans else None
    res = _read(_p("results.json"), {"settled": [], "trades": []})
    done = [t for t in res["trades"] if "pnl" in t and not t.get("late")]
    eq, tot, peak, dd, by = [], 0, 0, 0, {}
    for t in done:
        by[t["tradeDate"]] = by.get(t["tradeDate"], 0) + t["pnl"]
    for d in sorted(by):
        tot += by[d]
        peak = max(peak, tot)
        dd = min(dd, tot - peak)
        eq.append([d, tot])
    wins = [t for t in done if t["pnl"] > 0]
    stats = {"n": len(done), "days": len(by), "pnl": tot, "win": round(len(wins) / len(done) * 100, 1) if done else None,
             "avg": round(tot / len(done)) if done else None, "maxdd": dd, "since": res["settled"][0] if res["settled"] else None,
             "late": sum(1 for t in res["trades"] if t.get("late") and "pnl" in t)}
    return {"rule": RULE, "fee": FEE, "next": nxt, "stats": stats, "equity": eq,
            "recent": res["trades"][-keep:][::-1], "backtest": (cfg.get("paper") or {}).get("backtest")}
