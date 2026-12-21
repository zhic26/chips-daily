"""當沖紙上交易（不下真單）：每天收盤後照固定規則，替下一個交易日定好買點、停損、賣點，隔天收盤後結算。

第 2 版規則（2026-12-21 起；12 年日 K 回測在 config.json 的 paper.backtest，之後不再調）：
- 挑股和多空跟第 1 版一樣：
  - 市場溫度 35 以下只做空、65 以上只做多、中間兩邊都做；不做的那一邊列成「降級觀察」。
  - 強勢（做多）：前一天漲 5% 以上、收在當天高低區間的上 20%、量是前 20 天平均的 2 倍以上；弱勢（做空）反過來。
  - 前 20 天平均量 2,000 張以上、股價 10～150 元；一張的停損（0.5 個 ATR）加成本超過 1,500 元的不做。
- 照量比挑前 2 檔，開盤前掛單、不追價。價位開盤前就固定（做空全部反過來），都往不利的方向對齊升降單位：
  - 買點＝昨收 − 0.5 ATR；停損＝買點 − 0.5 ATR；
  - 賣點一＝買點 + 1.5 倍停損距離，賣一半，剩下的停損移到買進價；賣點二＝買點 + 2.5 倍停損距離，賣剩下的；
  - 都沒碰到就 13:20 出場；13:20 前沒碰到買點就是沒買到；開盤就已經過了停損的不買。
- 結算：收盤後抓當天每 5 分鐘的價格（Yahoo；收盤後才抓，報價延遲不影響）照時間走一遍。
  同一根 5 分 K 看不出先後，所以「先低後高」「先高後低」都算，取比較差的。
  抓不到、或跟官方日 K 對不上，就等隔天再用官方日 K 照同樣的保守算法估，並標明。
- 一張計（賣一半是 500 股；實際做通常是兩張，損益和最多賠都是兩倍）。成本＝手續費 0.1425% 打 5 折、買賣各一次，加當沖證交稅 0.15%。
計畫在交易日 09:00 以前存下來就不再改；09:00 以後才存的標成「晚了」，照樣結算，但不算進成績。
第 1 版（開盤價進場、停損或收盤出場）的計畫照第 1 版結算，成績分開算。
"""
import datetime as dt
import json
import os
import urllib.request

from . import store, tcal
from .model import Q_CLOSE, Q_DIFF, Q_HIGH, Q_LOW, Q_MKT, Q_NAME, Q_OPEN, Q_VOL

PDIR = os.path.join(store.ROOT, "data", "paper")
VERSION = 2
RULE = {"version": VERSION, "move": 0.05, "pos": 0.2, "vr": 2.0, "avg": 2000, "pmin": 10, "pmax": 150, "atr": 0.5, "cap": 1500,
        "n": 2, "cold": 35, "hot": 65, "t1": 1.5, "t2": 2.5, "exit": "13:20"}
RULE_V1 = {"chase": 0.03, "n": 2}
TPE = dt.timezone(dt.timedelta(hours=8))
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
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


def levels(side, prev, r):
    """固定價位 (買點, 停損, 賣點一, 賣點二)，都往不利的方向對齊升降單位。"""
    t1, t2 = RULE["t1"], RULE["t2"]
    if side == "long":
        buy = snap(prev - r, False)
        return buy, snap(buy - r, False), snap(buy + t1 * r, True), snap(buy + t2 * r, True)
    buy = snap(prev + r, True)
    return buy, snap(buy + r, True), snap(buy - t1 * r, False), snap(buy - t2 * r, False)


def _plan_row(x):
    c, r = x["close"], x["risk"]
    buy, stop, t1, t2 = levels(x["side"], c, r)
    return {"code": x["code"], "name": x["name"], "market": x["market"], "side": x["side"], "prevClose": c,
            "move": round(x["move"] * 100, 2), "pos": round(x["pos"], 2), "vr": round(x["vr"], 2), "avg": round(x["avg"]),
            "atr": round(x["atr"], 3), "risk": r, "buy": buy, "stop": stop, "t1": t1, "t2": t2,
            "maxLoss": round((abs(buy - stop) + FEE * buy) * LOT)}


def make_plan(d0, td, approx, days, exs, heat, now):
    feat = features(days, exs)
    trade, watch = candidates(feat, heat["score"])
    s = heat["score"]
    mode = "short" if s < RULE["cold"] else "long" if s > RULE["hot"] else "both"
    open_at = dt.datetime.combine(td, dt.time(9, 0))
    n = RULE["n"]
    return {"rule": VERSION, "tradeDate": td.isoformat(), "approxDate": approx, "basedOn": d0.isoformat(),
            "createdAt": now.isoformat(timespec="minutes"), "late": now.replace(tzinfo=None) >= open_at,
            "heat": s, "heatLabel": heat.get("label"), "mode": mode,
            "trade": [_plan_row(x) for x in trade[:n]], "alt": [_plan_row(x) for x in trade[n:n + 6]],
            "watch": [_plan_row(x) for x in watch[:6]], "count": {"trade": len(trade), "watch": len(watch)}}


def settle(plan, ex):
    """第 1 版的結算（舊計畫用）：照順序找開盤沒超過追價上限的，開盤價進場，停損或收盤出場，最多做 n 筆。"""
    q = (ex or {}).get("q") or {}
    out, done = [], 0
    for x in plan["trade"]:
        if done >= RULE_V1["n"]:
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


def fetch_5m(code, market, day, timeout=20):
    """Yahoo 的 5 分 K（收盤後抓）。回傳 [(HH:MM, 開, 高, 低, 收)]，時間是台灣時間；抓不到就丟錯。"""
    sym = code + (".TWO" if market == "上櫃" else ".TW")
    t0 = int(dt.datetime(day.year, day.month, day.day, tzinfo=TPE).timestamp())
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?interval=5m&period1={t0}&period2={t0 + 86400}"
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as f:
        js = json.load(f)
    res = ((js.get("chart") or {}).get("result") or [None])[0]
    if not res:
        raise ValueError("Yahoo 沒有資料")
    ts = res.get("timestamp") or []
    qt = ((res.get("indicators") or {}).get("quote") or [{}])[0]
    cols = [qt.get(k) or [None] * len(ts) for k in ("open", "high", "low", "close")]
    bars = []
    for i, t in enumerate(ts):
        v = [col[i] if i < len(col) else None for col in cols]
        tt = dt.datetime.fromtimestamp(t, TPE)
        if None in v or tt.date() != day:
            continue
        bars.append((tt.strftime("%H:%M"),) + tuple(round(float(x), 2) for x in v))
    return bars


def bars_ok(bars, o, hi, lo):
    """5 分 K 要跟官方日 K 對得上：9:10 前有第一根、第一根開盤＝官方開盤，最高最低不超出官方範圍（容許一個升降單位）。"""
    if not bars or bars[0][0] > "09:10":
        return False
    tol = tick(max(o, hi)) * 1.01
    return (abs(bars[0][1] - o) <= tol and max(b[2] for b in bars) <= hi + tol and min(b[3] for b in bars) >= lo - tol)


WORDS = {"long": {"in": "買進", "stop": "停損", "t1": "賣點一，賣一半", "t2": "賣點二，賣剩下的", "be": "剩下的在買進價出場",
                  "time": "13:20 出場", "p1": "賣點一", "p2": "賣點二", "miss": "沒買到"},
         "short": {"in": "先賣出", "stop": "停損", "t1": "買回點一，回補一半", "t2": "買回點二，回補剩下的", "be": "剩下的在賣出價買回",
                   "time": "13:20 買回", "p1": "買回點一", "p2": "買回點二", "miss": "沒賣到"}}


def walk(bars, x, order):
    """照時間走一遍。order 是每一根 K 裡的先後："LH" 開→低→高→收，"HL" 開→高→低→收。
    回傳 {"entry", "gain"（每股，已扣掉方向）, "events": [[時間, 動作, 價格]], "how"}；沒買到時 entry 是 None。"""
    s = 1 if x["side"] == "long" else -1
    W = WORDS[x["side"]]
    B, S, T1, T2 = s * x["buy"], s * x["stop"], s * x["t1"], s * x["t2"]
    ev, filled, half, done, e, gain, last = [], False, False, False, None, 0.0, None
    for i, (tm, o, h, l, c) in enumerate(bars):
        if tm >= RULE["exit"]:
            break
        o, c = s * o, s * c
        h, l = (h, l) if s == 1 else (-l, -h)
        last = c
        if i == 0 and o <= S:
            return {"entry": None, "gain": 0.0, "events": [[tm, "開盤就過了停損", s * o]], "how": "開盤就過了停損，沒做"}
        pts = [o, l, h, c] if order == "LH" else [o, h, l, c]
        if not filled and o <= B:
            filled, e = True, o
            ev.append([tm, W["in"], s * o])
        for a, b in zip(pts, pts[1:]):
            if done:
                break
            if b < a:
                if not filled and a > B >= b:
                    filled, e = True, B
                    ev.append([tm, W["in"], s * B])
                if filled and not half and b <= S:
                    px = min(a, S)
                    gain, done = px - e, True
                    ev.append([tm, W["stop"], s * px])
                elif filled and half and b <= e:
                    done = True
                    ev.append([tm, W["be"], s * min(a, e)])
                    gain += 0.5 * (min(a, e) - e)
            elif b > a and filled:
                if not half and b >= T1:
                    half, gain = True, 0.5 * (T1 - e)
                    ev.append([tm, W["t1"], s * T1])
                if half and b >= T2:
                    done, gain = True, gain + 0.5 * (T2 - e)
                    ev.append([tm, W["t2"], s * T2])
        if done:
            break
    if not filled:
        return {"entry": None, "gain": 0.0, "events": [], "how": W["miss"]}
    if not done:
        gain += (0.5 if half else 1.0) * (last - e)
        ev.append([RULE["exit"], W["time"] + ("（剩下的）" if half else ""), s * last])
    names = [v[1] for v in ev]
    if W["stop"] in names:
        how = "停損"
    elif half:
        how = W["p1"] + "＋" + (W["p2"] if W["t2"] in names else "保本" if W["be"] in names else "13:20 出場")
    else:
        how = "13:20 出場"
    return {"entry": s * e, "gain": gain, "events": [[t, a, round(p, 2)] for t, a, p in ev], "how": how}


def settle_v2(plan, ex, fetch=None, fallback=False):
    """第 2 版結算。5 分 K 抓不到或對不上時：fallback=False 回傳 None（之後再試），True 就用官方日 K 保守估。"""
    q = (ex or {}).get("q") or {}
    day = dt.date.fromisoformat(plan["tradeDate"])
    out = []
    for x in plan["trade"][:RULE["n"]]:
        row = {"rule": VERSION, "tradeDate": plan["tradeDate"], "code": x["code"], "name": x["name"], "side": x["side"],
               "prevClose": x["prevClose"], "buy": x["buy"], "stop": x["stop"], "t1": x["t1"], "t2": x["t2"], "risk": x["risk"],
               "late": plan.get("late", False)}
        r = q.get(x["code"])
        if not r or None in (r[Q_OPEN], r[Q_HIGH], r[Q_LOW], r[Q_CLOSE]) or not r[Q_VOL]:
            out.append(dict(row, how="沒有成交"))
            continue
        o, hi, lo, c = r[Q_OPEN], r[Q_HIGH], r[Q_LOW], r[Q_CLOSE]
        try:
            bars = (fetch or fetch_5m)(x["code"], x.get("market"), day)
            src = "5分K"
            if not bars_ok(bars, o, hi, lo):
                bars = None
        except Exception:  # noqa: BLE001 — 網路或格式問題都一樣：之後再試或改用日 K
            bars = None
        if bars is None:
            if not fallback:
                return None
            bars, src = [("09:00", o, hi, lo, c)], "日K"
        A, B = walk(bars, x, "LH"), walk(bars, x, "HL")
        w = A if A["gain"] <= B["gain"] else B
        row.update(src=src, how=w["how"], events=w["events"], ambiguous=round(A["gain"], 4) != round(B["gain"], 4))
        if w["entry"] is None:
            out.append(row)
            continue
        e = w["entry"]
        pnl = round((w["gain"] - FEE * e) * LOT)
        sgn = 1 if x["side"] == "long" else -1
        out.append(dict(row, entry=e, exit=round(e + sgn * w["gain"], 2), pnl=pnl,
                        r=round(pnl / ((abs(x["buy"] - x["stop"]) + FEE * e) * LOT), 2)))
    return out


def run(days, exs, now, years, closed, fetch=None):
    """days 新到舊（days[0] 是最新有收盤資料的交易日）。先結算還沒結算的計畫，再替下一個交易日做計畫（已經有就不動）。"""
    log, changed = [], False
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
                changed = True
                log.append(f"{td} 休市，沒有交易")
            continue  # 資料還沒到：之後再結算
        plan = _read(os.path.join(pdir, td + ".json"))
        if (plan.get("rule") or 1) >= 2:
            rows = settle_v2(plan, ex, fetch, fallback=now.date() > d)
            if rows is None:
                log.append(f"{td} 5 分 K 還抓不到，下次更新再結算")
                continue
        else:
            rows = settle(plan, ex)
        res["trades"].extend(rows)
        res["settled"].append(td)
        changed = True
        log.append(f"{td} 結算 {sum(1 for r in rows if 'pnl' in r)} 筆" + ("（用日 K 估）" if any(r.get("src") == "日K" for r in rows) else ""))
    if changed:
        res["settled"].sort()
        _write(_p("results.json"), res)
    d0 = days[0]
    td, approx = tcal.nth_trading_day(d0, 1, years, closed)
    path = os.path.join(pdir, td.isoformat() + ".json")
    heat = ((store.load_picks(d0) or {}).get("temp") or {}).get("heat")
    if not os.path.exists(path) and heat and len(days) >= 21:
        plan = make_plan(d0, td, approx, days, exs, heat, now)
        _write(path, plan)
        log.append(f"{td} 計畫：溫度 {heat['score']}，掛 {len(plan['trade'])} 檔（符合 {plan['count']['trade']} 檔）" + ("（晚了，不算成績）" if plan["late"] else ""))
    return "；".join(log)


def summary(cfg, keep=30):
    """網頁用：下一份計畫、第 2 版的紙上成績（不含晚了的）、最近的交易。第 1 版的另外算筆數和合計。"""
    pdir = _p("plans")
    plans = sorted(n[:-5] for n in os.listdir(pdir) if n.endswith(".json")) if os.path.isdir(pdir) else []
    nxt = _read(os.path.join(pdir, plans[-1] + ".json")) if plans else None
    res = _read(_p("results.json"), {"settled": [], "trades": []})
    cur = [t for t in res["trades"] if t.get("rule") == VERSION]
    done = [t for t in cur if "pnl" in t and not t.get("late")]
    eq, tot, peak, dd, by = [], 0, 0, 0, {}
    for t in done:
        by[t["tradeDate"]] = by.get(t["tradeDate"], 0) + t["pnl"]
    for d in sorted(by):
        tot += by[d]
        peak = max(peak, tot)
        dd = min(dd, tot - peak)
        eq.append([d, tot])
    wins = [t for t in done if t["pnl"] > 0]
    orders = [t for t in cur if not t.get("late") and t.get("how") != "沒有成交"]
    since = min((t["tradeDate"] for t in cur), default=None)
    old = [t for t in res["trades"] if t.get("rule") != VERSION and "pnl" in t and not t.get("late")]
    stats = {"n": len(done), "days": len(by), "pnl": tot, "win": round(len(wins) / len(done) * 100, 1) if done else None,
             "avg": round(tot / len(done)) if done else None, "maxdd": dd, "since": since,
             "orders": len(orders), "fill": round(len(done) / len(orders) * 100) if orders else None,
             "daily": sum(1 for t in done if t.get("src") == "日K"),
             "late": sum(1 for t in cur if t.get("late") and "pnl" in t),
             "v1": {"n": len(old), "pnl": sum(t["pnl"] for t in old)} if old else None}
    return {"rule": RULE, "fee": FEE, "next": nxt, "stats": stats, "equity": eq,
            "recent": res["trades"][-keep:][::-1], "backtest": (cfg.get("paper") or {}).get("backtest")}
