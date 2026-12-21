"""只在預覽分支：連 Yahoo 抓近兩個月的 5 分 K，用第 2 版規則實際走一遍，順便確認 GitHub 抓得到 Yahoo。不進 main。"""
import datetime as dt
import time
import unittest

from chips import paper, store
from chips.model import Q_CLOSE, Q_HIGH, Q_LOW, Q_OPEN, Q_VOL


def pnl(w):
    return None if w["entry"] is None else round((w["gain"] - paper.FEE * w["entry"]) * paper.LOT)


class Live(unittest.TestCase):
    def test_live_5m(self):
        days_all = sorted(store.daily_dates(), reverse=True)
        exs = {d: store.load_daily(d) for d in days_all}
        cut = dt.date.today() - dt.timedelta(days=56)
        rows, errs = [], []
        for i, td in enumerate(days_all):
            if td < cut:
                break
            prev = days_all[i + 1:]
            if len(prev) < 21:
                continue
            longs, shorts = paper.candidates(paper.features(prev, exs), 70)
            for lst in (longs, shorts):
                for x in lst[:2]:
                    p = paper._plan_row(x)
                    r = exs[td]["q"].get(p["code"])
                    if not r or None in (r[Q_OPEN], r[Q_HIGH], r[Q_LOW], r[Q_CLOSE]) or not r[Q_VOL]:
                        continue
                    o, hi, lo, c = r[Q_OPEN], r[Q_HIGH], r[Q_LOW], r[Q_CLOSE]
                    bars, good = None, False
                    try:
                        bars = paper.fetch_5m(p["code"], p["market"], td)
                        good = paper.bars_ok(bars, o, hi, lo)
                        if not good:
                            errs.append(f"{td} {p['code']} 對不上：第一根 {bars[:1]}，官方 開{o} 高{hi} 低{lo}，{len(bars)} 根")
                    except Exception as e:  # noqa: BLE001
                        errs.append(f"{td} {p['code']} {type(e).__name__}: {e}"[:200])
                    time.sleep(0.3)
                    day = [("09:00", o, hi, lo, c)]
                    dA, dB = paper.walk(day, p, "LH"), paper.walk(day, p, "HL")
                    up = (c >= o) if p["side"] == "long" else (c <= o)
                    est = {"保守": min(pnl(dA) or 0, pnl(dB) or 0) if dA["entry"] is not None else None,
                           "中間": pnl(dA if up else dB), "樂觀": max(pnl(dA) or 0, pnl(dB) or 0) if dA["entry"] is not None else None}
                    row = {"td": td.isoformat(), "code": p["code"], "name": p["name"], "side": p["side"], "ok": good, "est": est}
                    if good:
                        A, B = paper.walk(bars, p, "LH"), paper.walk(bars, p, "HL")
                        w = A if A["gain"] <= B["gain"] else B
                        row.update(how=w["how"], pnl=pnl(w), amb=round(A["gain"], 4) != round(B["gain"], 4), ev=w["events"])
                    rows.append(row)
        good = [r for r in rows if r["ok"]]
        print(f"\n=== Yahoo 5 分 K：{len(rows)} 筆要抓，{len(good)} 筆抓到且跟官方日 K 對得上 ===", flush=True)
        for e in errs[:12]:
            print("  問題:", e)
        for side in ("long", "short"):
            g = [r for r in good if r["side"] == side]
            f = [r for r in g if r.get("pnl") is not None]
            if not g:
                continue
            w = [r for r in f if r["pnl"] > 0]
            print(f"\n[{'做多' if side == 'long' else '做空'}] 掛 {len(g)}，成交 {len(f)}；5 分 K 結果：勝率 {round(len(w) / len(f) * 100) if f else '-'}%，"
                  f"每筆 {round(sum(r['pnl'] for r in f) / len(f)) if f else '-'}，合計 {sum(r['pnl'] for r in f)}，看不出先後 {sum(1 for r in f if r['amb'])} 筆")
            for k in ("保守", "中間", "樂觀"):
                v = [r["est"][k] for r in f if r["est"][k] is not None]
                print(f"   同樣這些單用日 K 估（{k}）：每筆 {round(sum(v) / len(v)) if v else '-'}，勝率 {round(sum(1 for x in v if x > 0) / len(v) * 100) if v else '-'}%")
            for r in g:
                print("   ", r["td"], r["code"], r["name"], r.get("how"), r.get("pnl"), "日K中間", r["est"]["中間"],
                      " | " + " → ".join(f"{t} {a} {px}" for t, a, px in (r.get("ev") or [])))


if __name__ == "__main__":
    unittest.main()
