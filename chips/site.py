"""把 data/picks 的結果整理成網頁資料，嵌進 site/template.html，輸出 docs/index.html。"""
import json
import os

from . import exits, kline, paper, store, tcal, track
from .model import BENCH, Q_OPEN
from .perf import BENCH_ETF, avg as _avg, etf_hold, hold as _hold, universe as _universe

TEMPLATE = os.path.join(store.ROOT, "site", "template.html")
DOCS = os.path.join(store.ROOT, "docs")


def history(cfg):
    """之前的名單：隔天開盤買進後 5 日、20 日（以及到最新收盤）的報酬，和同市場合格股票等權平均比較。"""
    dates = store.picks_dates()[:cfg["history_days"]]
    stored = sorted(store.daily_dates())  # 舊到新
    if not stored:
        return []
    cache = {}

    def exf(d):
        if d not in cache:
            cache[d] = store.load_daily(d)
        return cache[d]

    out = []
    for d in dates:
        doc = store.load_picks(d)
        after = [x for x in stored if x > d]
        n = len(after)
        rows = []
        for p in doc["picks"]:
            r = {"code": p["code"], "name": p["name"], "market": p["market"], "sector": p.get("sector"),
                 "rank": p["rank"], "score": p["score"], "close": p["close"], "tags": p.get("tags", [])}
            if n:
                r["entry"] = (exf(after[0])["q"].get(p["code"]) or [None] * 10)[Q_OPEN]
                r["retNow"] = _hold(p["code"], after, exf, n)
                r["ret5"] = _hold(p["code"], after, exf, 5) if n >= 5 else None
                r["ret20"] = _hold(p["code"], after, exf, 20) if n >= 20 else None
            rows.append(r)
        summary = {}
        uni = _universe(d, stored, exf, cfg) if n and d in stored else {mk: [] for mk in BENCH}
        for mk in BENCH:
            grp = [r for r in rows if r["market"] == mk]
            s = {"n": len(grp), "days": n}
            for key, k in (("Now", n), ("5", 5), ("20", 20)):
                if n and n >= k:
                    b = _avg(_hold(c, after, exf, k) for c in uni[mk])
                    rets = [r["ret" + key] for r in grp if r.get("ret" + key) is not None]
                    s["avg" + key], s["bench" + key] = _avg(rets), b
                    s["beat" + key] = round(sum(1 for x in rets if b is not None and x > b) / len(rets) * 100) if rets and b is not None else None
            summary[mk] = s
        # 0050 用一樣的買法（隔天開盤買）當對照：名單比的是同市場的一般股票，但真正的替代選擇常常是直接買 0050
        etf = None
        if n:
            etf = {"code": BENCH_ETF, "now": etf_hold(after, exf, n)}
            for k in (5, 20):
                if n >= k:
                    etf[str(k)] = etf_hold(after, exf, k)
        out.append({"date": doc["date"], "next": after[0].isoformat() if n else None, "days": n,
                    "latest": stored[-1].isoformat(), "model": doc.get("model"), "summary": summary, "etf": etf, "picks": rows})
    return out


def exit_status(cfg):
    """之前名單的股票照參考出場規則的狀態（還在抱的、明天該賣的、最近賣掉的）。"""
    stored = sorted(store.daily_dates())
    if not stored:
        return {}, []
    maxd = (cfg.get("exit") or {}).get("max_days", 60)
    since = stored[-min(len(stored), maxd + 5)]
    dates = [d for d in store.picks_dates() if d >= since]
    cache = {}

    def exf(d):
        if d not in cache:
            cache[d] = store.load_daily(d)
        return cache[d]

    st = exits.evaluate(cfg, dates, stored, exf)
    unis, bcache = {}, {}

    def bench(d, mk, k):
        """同一段期間的同市場對照：d 那天的同市場合格股，一樣隔天開盤買、抱 k 個交易日到收盤的平均報酬（%）。"""
        key = (d, mk, k)
        if key not in bcache:
            after = [x for x in stored if x > d]
            if d not in stored or len(after) < k:
                bcache[key] = None
            else:
                if d not in unis:
                    unis[d] = _universe(d, stored, exf, cfg)
                bcache[key] = _avg(_hold(c, after, exf, k) for c in unis[d].get(mk, []))
        return bcache[key]

    recent = set(x.isoformat() for x in stored[-10:])
    items = []
    for d in dates:
        doc = store.load_picks(d)
        for p in (doc or {}).get("picks", []):
            s = st.get((d.isoformat(), p["code"]))
            if not s or s["state"] == "noentry" or (s["state"] == "sold" and s.get("exit") not in recent):
                continue
            # pos：在當天名單上的名次（網頁預設只列每份名單的前 10 名）；rank 是現在的名次
            it = dict(s, date=d.isoformat(), code=p["code"], name=p["name"], market=p["market"], pos=p.get("rank"))
            if s["state"] == "sell":  # 明天開盤要賣的：附上同一段期間同市場的平均，分得出是挑錯股還是整個市場在跌
                it["bench"] = bench(d, p["market"], s["days"])
            items.append(it)
    return st, items


def prices(cfg, d0, years, closed):
    """網頁「我的持股」用的公開資料（docs/prices.json）：最新收盤價（個股和 ETF）、最近每天同市場的前 N 名、休市日。
    使用者的持股只存在他自己的瀏覽器，網頁只來讀這個檔，不會把持股傳出去。"""
    ex = store.load_daily(d0) or {}
    p = {}
    for src in (ex.get("q") or {}, ex.get("etf") or {}):
        for c, r in src.items():
            p[c] = [r[0], 0 if r[1] == "上市" else 1, r[2], r[3]]
    # 當天沒有成交（收盤是空的）：用前幾天最近一次的收盤，最後一欄記是哪一天的
    gone = [c for c, v in p.items() if v[2] is None]
    for d in [x for x in store.daily_dates() if x < d0][:5]:
        if not gone:
            break
        old = store.load_daily(d) or {}
        for c in list(gone):
            r = (old.get("q") or {}).get(c) or (old.get("etf") or {}).get(c)
            if r and r[2] is not None:
                p[c] = [p[c][0], p[c][1], r[2], 0, d.isoformat()]
                gone.remove(c)
    for c in gone:
        del p[c]
    rule = cfg.get("exit") or {}
    lim, maxd = rule.get("rank", 80), rule.get("max_days", 60)
    rank = {"dates": [], "top": []}
    for d in sorted(store.picks_dates())[-(maxd + 5):]:
        rk = (store.load_picks(d) or {}).get("ranking")
        if rk:
            rank["dates"].append(d.isoformat())
            rank["top"].append([" ".join((rk.get(mk) or [])[:lim]) for mk in ("上市", "上櫃")])
    shut = sorted(set(closed) | {x for v in years.values() for x in v})
    return {"date": d0.isoformat(), "p": p, "etf": bool(ex.get("etf")), "rank": rank,
            "cal": {"closed": shut, "known": sorted(years)}, "rule": {"rank": lim, "max_days": maxd}}


def build(cfg, now):
    dates = store.picks_dates()
    if not dates:
        print("還沒有任何選股結果，略過網頁")
        return
    latest = store.load_picks(dates[0])
    # 用名單實際算出的時間，資料沒變時網頁也一字不變，就不會每次都產生新的 commit
    stamp = (latest.get("generatedAt") or now.isoformat(timespec="minutes"))[:16].replace("T", " ")
    data = {
        "site": cfg["site"],
        "generatedAt": stamp,
        "latest": latest,
        "history": history(cfg),
        "backtest": cfg.get("backtest"),
        "heat": cfg.get("heat"),
        "paper": paper.summary(cfg),
        "macro": store.load_meta("macro"),
        "track": track.summary(track.results(cfg), cfg),
    }
    st, items = exit_status(cfg)
    rule = cfg.get("exit") or {}
    years = (store.load_meta("holidays", {}) or {}).get("years") or {}
    closed = (store.load_meta("nontrading", {}) or {}).get("dates") or []
    d0 = dates[0]
    buy, a1 = tcal.nth_trading_day(d0, 1, years, closed)
    last, a2 = tcal.nth_trading_day(d0, rule.get("max_days", 60), years, closed)
    ranking = latest.get("ranking") or {}
    data["exits"] = {"rule": rule, "items": items, "buyDate": buy.isoformat(), "lastDate": last.isoformat(),
                     "approx": a1 or a2,
                     "rankNow": {c: i + 1 for mk in ranking for i, c in enumerate(ranking[mk])}}
    for x in data["history"]:
        for r in x["picks"]:
            s = st.get((x["date"], r["code"]))
            if s:
                r["exit"] = s
    # K 線圖：把 data/daily 還在的日子併進 docs/k（一檔一個檔案，只留最近 300 個交易日）
    kline.update(store.daily_dates(), store.load_daily, kdir=os.path.join(DOCS, "k"))
    with open(TEMPLATE, encoding="utf-8") as f:
        html = f.read()
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    html = html.replace("/*__DATA__*/null", payload).replace("__TITLE__", cfg["site"]["title"])
    os.makedirs(DOCS, exist_ok=True)
    with open(os.path.join(DOCS, "index.html"), "w", encoding="utf-8") as f:
        f.write(html)
    with open(os.path.join(DOCS, "latest.json"), "w", encoding="utf-8") as f:
        json.dump(latest, f, ensure_ascii=False, indent=1)
    with open(os.path.join(DOCS, "prices.json"), "w", encoding="utf-8") as f:
        json.dump(prices(cfg, d0, years, closed), f, ensure_ascii=False, separators=(",", ":"))
    # GitHub Pages 不要用 Jekyll 處理，直接照檔案輸出
    open(os.path.join(DOCS, ".nojekyll"), "w").close()
    print("網頁：docs/index.html")
