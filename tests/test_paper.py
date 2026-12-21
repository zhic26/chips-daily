"""當沖紙上交易。第 3 版（連兩天急跌反彈）：觀察名單、開盤買進範圍、一天最多 2 檔跌最多的先、收盤鎖跌停隔天開盤賣、
等隔天價格再結算、計畫不改、晚了不算成績。舊版：第 2 版的固定價位和 5 分 K 結算、第 1 版的開盤進場，舊計畫照舊結算。"""
import datetime as dt
import io
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from chips import paper, store


def q(name, close, diff, o, hi, lo, lots, mkt="上市"):
    return [name, mkt, close, diff, o, hi, lo, lots * 1000, 0, 0]


def load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def make_days(n=22):
    """n 個交易日（新到舊）：A 前一天大漲收高、量大；B 大跌收低、量大；C 太貴；D 量不夠。"""
    days = [dt.date(2026, 12, 18) - dt.timedelta(days=i) for i in range(n)]
    exs = {}
    for k, d in enumerate(days):
        if k == 0:
            qq = {"A": q("強勢", 55, 3, 51.5, 55.2, 51, 9000), "B": q("弱勢", 40, -2.5, 42.4, 42.5, 39.8, 8000),
                  "C": q("太貴", 300, 20, 280, 301, 279, 9000), "D": q("量少", 30, 2, 28, 30.1, 27.9, 500)}
        else:
            qq = {"A": q("強勢", 52, 0, 51.5, 52.5, 51.2, 3000), "B": q("弱勢", 42.5, 0, 42.4, 43, 42, 3000),
                  "C": q("太貴", 280, 0, 280, 282, 278, 3000), "D": q("量少", 28, 0, 28, 28.3, 27.8, 400)}
        exs[d] = {"q": qq}
    return days, exs


LONG = {"code": "A", "name": "強勢", "market": "上市", "side": "long", "prevClose": 55, "risk": 1.0,
        "buy": 54.0, "stop": 53.0, "t1": 55.5, "t2": 56.5}
SHORT = {"code": "B", "name": "弱勢", "market": "上櫃", "side": "short", "prevClose": 40, "risk": 1.0,
         "buy": 41.0, "stop": 42.0, "t1": 39.5, "t2": 38.5}


class Paper(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.real = paper.PDIR
        paper.PDIR = self.dir

    def tearDown(self):
        paper.PDIR = self.real
        shutil.rmtree(self.dir)

    def test_candidates_by_heat(self):
        days, exs = make_days()
        f = paper.features(days, exs)
        self.assertAlmostEqual(f["A"]["move"], 3 / 52)
        self.assertAlmostEqual(f["A"]["vr"], 3.0)
        self.assertNotIn("D", [x["code"] for x in paper.candidates(f, 50)[0]])
        trade, watch = paper.candidates(f, 20)   # 偏冷：只做空
        self.assertEqual([x["code"] for x in trade], ["B"])
        self.assertEqual([x["code"] for x in watch], ["A"])
        trade, watch = paper.candidates(f, 70)   # 偏熱：只做多
        self.assertEqual([x["code"] for x in trade], ["A"])
        trade, watch = paper.candidates(f, 50)   # 中間：兩邊都做，照量比
        self.assertEqual([x["code"] for x in trade], ["A", "B"])
        self.assertEqual(watch, [])

    def test_levels(self):
        self.assertEqual(paper.levels("long", 55, 1.0), (54.0, 53.0, 55.5, 56.5))
        self.assertEqual(paper.levels("short", 40, 1.0), (41.0, 42.0, 39.5, 38.5))
        # 往不利的方向對齊：買點往下、停損往下、賣點往上（升降單位 0.05）
        self.assertEqual(paper.levels("long", 27.2, 0.568), (26.6, 26.0, 27.5, 28.05))

    def test_walk_long(self):
        stop = [("09:00", 55, 55.2, 54.5, 54.6), ("09:05", 54.6, 54.7, 53.8, 54.0), ("09:10", 54.0, 54.2, 52.9, 53.1)]
        w = paper.walk(stop, LONG, "LH")
        self.assertEqual((w["how"], w["entry"], w["gain"]), ("停損", 54.0, -1.0))
        self.assertEqual(w["events"], [["09:05", "買進", 54.0], ["09:10", "停損", 53.0]])
        be = [("09:00", 54.5, 54.6, 53.9, 54.2), ("09:30", 54.2, 55.6, 54.1, 55.4), ("10:00", 55.4, 55.5, 53.9, 54.0)]
        for order in ("LH", "HL"):
            w = paper.walk(be, LONG, order)
            self.assertEqual(w["how"], "賣點一＋保本")
            self.assertAlmostEqual(w["gain"], 0.75)
        both = [("09:00", 53.8, 54.2, 53.5, 54.1), ("09:20", 54.1, 56.6, 54.0, 56.4)]
        w = paper.walk(both, LONG, "LH")   # 開盤就在買點以下：用開盤價買到
        self.assertEqual((w["how"], w["entry"]), ("賣點一＋賣點二", 53.8))
        self.assertAlmostEqual(w["gain"], 0.5 * 1.7 + 0.5 * 2.7)
        self.assertEqual(paper.walk([("09:00", 55, 55.5, 54.2, 55.3)], LONG, "LH")["how"], "沒買到")
        self.assertEqual(paper.walk([("09:00", 52.8, 53.5, 52.5, 53.2)], LONG, "LH")["how"], "開盤就過了停損，沒做")
        late = [("09:00", 54.5, 54.6, 53.9, 54.2), ("13:15", 54.4, 54.7, 54.3, 54.6), ("13:25", 54.6, 60, 54.6, 59)]
        w = paper.walk(late, LONG, "LH")   # 13:20 以後的不算
        self.assertEqual((w["how"], w["events"][-1][0]), ("13:20 出場", "13:20"))
        self.assertAlmostEqual(w["gain"], 0.6)

    def test_walk_short(self):
        bars = [("09:00", 40.5, 41.2, 40.4, 41.1), ("09:30", 40.9, 40.95, 39.4, 39.6), ("10:00", 39.6, 39.7, 38.4, 38.6)]
        for order in ("LH", "HL"):
            w = paper.walk(bars, SHORT, order)
            self.assertEqual((w["how"], w["entry"]), ("買回點一＋買回點二", 41.0))
            self.assertAlmostEqual(w["gain"], 2.0)
            self.assertEqual([e[2] for e in w["events"]], [41.0, 39.5, 38.5])
        # 同一根裡先碰賣點一、又漲回買進價以上：看不出先後，「先高後低」會在買進價保本出場
        amb = [("09:00", 40.5, 41.2, 40.4, 41.1), ("09:30", 41.1, 41.15, 39.4, 39.6)]
        self.assertEqual(paper.walk(amb, SHORT, "HL")["how"], "買回點一＋保本")
        self.assertEqual(paper.walk(amb, SHORT, "LH")["how"], "買回點一＋13:20 出場")
        self.assertEqual(paper.walk(amb, SHORT, "LH")["events"][0][1], "先賣出")

    def test_settle_v2(self):
        plan = {"rule": 2, "tradeDate": "2026-12-21", "late": False, "trade": [LONG, SHORT]}
        ex = {"q": {"A": q("強勢", 55.0, 0, 53.9, 55.6, 52.9, 5000), "B": q("弱勢", 38.6, -1.4, 40.5, 41.2, 38.4, 5000, "上櫃")}}
        bars = {"A": [("09:00", 53.9, 55.6, 52.9, 55.0)],   # 同一根裡碰到停損也碰到賣點一：看不出先後，取保守
                "B": [("09:00", 40.5, 41.2, 40.4, 41.1), ("09:30", 40.9, 40.95, 39.4, 39.6), ("10:00", 39.6, 39.7, 38.4, 38.6)]}
        seen = []

        def fetch(code, market, day):
            seen.append((code, market, day))
            return bars[code]
        rows = paper.settle_v2(plan, ex, fetch)
        self.assertEqual(seen[1], ("B", "上櫃", dt.date(2026, 12, 21)))
        a, b = rows
        self.assertEqual((a["how"], a["src"], a["ambiguous"]), ("停損", "5分K", True))
        self.assertEqual(a["pnl"], round((-0.9 - paper.FEE * 53.9) * 1000))
        self.assertEqual((b["how"], b["exit"], b["ambiguous"]), ("買回點一＋買回點二", 39.0, False))
        self.assertEqual(b["pnl"], round((2.0 - paper.FEE * 41.0) * 1000))

        def broken(*a):
            raise OSError("網路斷了")
        self.assertIsNone(paper.settle_v2(plan, ex, broken))   # 當天抓不到：先不結算
        rows = paper.settle_v2(plan, ex, broken, fallback=True)   # 隔天：用日 K 保守估
        self.assertEqual([r["src"] for r in rows], ["日K", "日K"])
        self.assertEqual(rows[0]["how"], "停損")
        # 5 分 K 跟官方日 K 對不上（第一根開盤不一樣）：當成抓不到
        self.assertIsNone(paper.settle_v2(plan, ex, lambda c, m, d: [("09:00", 50.0, 55.6, 50.0, 55.0)] if c == "A" else bars[c]))

    def test_v1_plan_still_settles(self):
        plan = {"tradeDate": "2026-12-21", "late": False, "trade": [
            {"code": "A", "name": "強勢", "side": "long", "prevClose": 55, "risk": 1.0, "limit": 56.6},
            {"code": "B", "name": "弱勢", "side": "short", "prevClose": 40, "risk": 1.0, "limit": 38.8},
            {"code": "E", "name": "第三檔", "side": "long", "prevClose": 20, "risk": 0.5, "limit": 20.6}]}
        ex = {"q": {"A": q("強勢", 56, 1, 57, 57.5, 55.5, 5000),
                    "B": q("弱勢", 39, -1, 39.5, 41, 38.9, 5000),
                    "E": q("第三檔", 20.4, 0.4, 20.1, 20.5, 19.8, 5000)}}
        rows = paper.settle(plan, ex)
        self.assertEqual([r["how"] for r in rows], ["開盤超過追價上限，沒做", "停損", "收盤出場"])
        self.assertEqual(rows[1]["pnl"], round((-1.0 - paper.FEE * 39.5) * 1000))

    def test_limits_and_watchlist(self):
        self.assertEqual(paper.limits(32.6), (29.55, 30.95))   # 低 5%～9.5%，往不利的方向對齊升降單位
        self.assertEqual(paper.limits(100), (90.6, 95.0))      # 剛好 −9.5% 的不算
        days, exs = make_days()
        wl = paper.watchlist(days, exs)                        # 只有 B 今天跌 5% 以上、量夠、10 元以上
        self.assertEqual([x["code"] for x in wl], ["B"])
        self.assertEqual((wl[0]["lo"], wl[0]["hi"], wl[0]["lot"], wl[0]["r5"], wl[0]["focus"]), (36.25, 38.0, 40000, -5.88, True))
        exs[days[0]]["q"]["F"] = q("太便宜", 9.0, -1.0, 9.9, 9.9, 9.0, 9000)
        self.assertNotIn("F", [x["code"] for x in paper.watchlist(days, exs)])
        # 照前 5 天跌最多排：G 5 天前 40 元、今天 30 元（−25%），排在 B（−5.9%）前面；前 3 檔才標 focus
        for k, d in enumerate(days):
            exs[d]["q"]["G"] = q("急跌", 30, -2, 32, 32, 30, 9000) if k == 0 else q("急跌", 40, 0, 40, 40.5, 39.5, 3000)
        for c in "HIJ":   # 再多幾檔，第 4 檔以後不標 focus
            for k, d in enumerate(days):
                exs[d]["q"][c] = q(c, 20, -1.1, 21, 21, 20, 9000) if k == 0 else q(c, 21.5, 0, 21.5, 22, 21, 3000)
        wl = paper.watchlist(days, exs)
        self.assertEqual(wl[0]["code"], "G")
        self.assertEqual([x["rank"] for x in wl], list(range(1, len(wl) + 1)))
        self.assertEqual(sum(x["focus"] for x in wl), 3)

    def test_settle_v3(self):
        plan = {"rule": 3, "tradeDate": "2026-12-21", "late": False, "watch": [   # 已照排名排好，前 3 檔 focus
            {"code": c, "name": c, "drop": -6.0, "focus": c in "ABC"} for c in "ABCD"]}
        ex = {"q": {"A": q("A", 47.5, -2.5, 47.0, 48, 46.5, 5000),     # 參考價 50，開 −6%：買，收盤賣
                    "B": q("B", 45.2, -4.8, 45.1, 45.5, 45.0, 5000),   # 開 −9.8%：跌停附近，不買
                    "C": q("C", 45.25, -4.75, 46.5, 46.8, 45.25, 5000),  # 開 −7%：買，收盤鎖跌停
                    "D": q("D", 47.0, -3.0, 46.0, 47.2, 45.8, 5000)}}  # 開 −8% 在範圍內，但不是前 3 檔：不買
        rows, day = paper.settle_v3(plan, ex, lambda code: (dt.date(2026, 12, 22), 44.0))
        self.assertEqual([r["code"] for r in rows], ["A", "C"])   # 照排名，不是照開盤跌幅
        self.assertEqual(day, {"watch": 4, "inRange": 2, "others": 1, "traded": 2})
        a, c = rows
        self.assertEqual((a["how"], a["exit"], a["pnl"]), ("收盤賣", 47.5, round((0.5 - paper.FEE * 47.0) * 1000)))
        self.assertEqual((c["how"], c["exit"], c["exitDate"]), ("收盤鎖跌停，隔天開盤賣", 44.0, "2026-12-22"))
        self.assertEqual(c["pnl"], round((-2.5 - paper.FEE_HOLD * 46.5) * 1000))
        self.assertIsNone(paper.settle_v3(plan, ex, lambda code: None))   # 隔天的價格還沒出來：先不結算

    def test_run_v3_fixed_wait_and_late(self):
        days, exs = make_days()
        real = store.load_picks
        store.load_picks = lambda d: {"temp": {"heat": {"score": 20.0, "label": "偏冷"}}}
        try:
            years = {"2026": []}
            paper.run(days, exs, dt.datetime(2026, 12, 19, 2, 21), years, [])
            path = os.path.join(self.dir, "plans", "2026-12-21.json")
            plan = load(path)
            self.assertEqual((plan["rule"], plan["late"], [x["code"] for x in plan["watch"]]), (3, False, ["B"]))
            paper.run(days, exs, dt.datetime(2026, 12, 19, 7, 50), years, [])   # 再跑一次：計畫不改
            self.assertEqual(load(path), plan)
            d1, d2 = dt.date(2026, 12, 21), dt.date(2026, 12, 22)
            exs[d1] = {"q": {"B": q("弱勢", 36.1, -3.9, 37.0, 37.3, 36.1, 9000)}}   # 開 −7.5% 買，收盤鎖跌停
            msg = paper.run([d1] + days, exs, dt.datetime(2026, 12, 21, 21, 50), years, [])
            self.assertIn("等隔天開盤價", msg)
            self.assertFalse(os.path.exists(os.path.join(self.dir, "results.json")))
            exs[d2] = {"q": {"B": q("弱勢", 37.5, 1.4, 35.0, 37.6, 34.9, 9000)}}    # 隔天開 35 賣掉
            msg = paper.run([d2, d1] + days, exs, dt.datetime(2026, 12, 22, 21, 50), years, [])
            self.assertIn("2026-12-21 結算 1 筆", msg)
            self.assertIn("2026-12-22 結算 0 筆", msg)   # 12/22 開 −3%：不在範圍內
            s = paper.summary({})
            self.assertEqual((s["stats"]["n"], s["stats"]["stuck"], s["stats"]["watchDays"], s["stats"]["tradeDays"]), (1, 1, 2, 1))
            self.assertEqual(s["recent"][0]["pnl"], round((-2.0 - paper.FEE_HOLD * 37.0) * 1000))
            self.assertEqual(s["days"][0], ["2026-12-22", {"watch": 1, "inRange": 0, "others": 0, "traded": 0}])
            late = paper.make_plan(d2, dt.date(2026, 12, 23), False, [d2, d1] + days, exs, None, dt.datetime(2026, 12, 23, 9, 5))
            self.assertTrue(late["late"])
        finally:
            store.load_picks = real

    def test_v2_plan_still_builds(self):
        days, exs = make_days()
        plan = paper.make_plan_v2(days[0], dt.date(2026, 12, 21), False, days, exs, {"score": 20.0, "label": "偏冷"}, dt.datetime(2026, 12, 19, 2, 21))
        self.assertEqual((plan["rule"], plan["mode"], [x["code"] for x in plan["trade"]]), (2, "short", ["B"]))

    def test_fetch_5m_parse(self):
        t0 = int(dt.datetime(2026, 12, 21, 9, 0, tzinfo=paper.TPE).timestamp())
        js = {"chart": {"result": [{"timestamp": [t0 - 86400, t0, t0 + 300, t0 + 600],
                                    "indicators": {"quote": [{"open": [1, 27.2, None, 27.3], "high": [1, 27.35, 27.4, 27.45],
                                                              "low": [1, 27.1, 27.2, 27.25], "close": [1, 27.300000001, 27.3, 27.4]}]}}]}}
        fake = mock.MagicMock()
        fake.__enter__.return_value = io.BytesIO(json.dumps(js).encode())
        with mock.patch("urllib.request.urlopen", return_value=fake) as op:
            bars = paper.fetch_5m("2352", "上市", dt.date(2026, 12, 21))
            self.assertIn("2352.TW?", op.call_args[0][0].full_url)
        self.assertEqual(bars, [("09:00", 27.2, 27.35, 27.1, 27.3), ("09:10", 27.3, 27.45, 27.25, 27.4)])
        with mock.patch("urllib.request.urlopen", return_value=fake) as op:
            fake.__enter__.return_value = io.BytesIO(json.dumps(js).encode())
            paper.fetch_5m("6488", "上櫃", dt.date(2026, 12, 21))
            self.assertIn("6488.TWO?", op.call_args[0][0].full_url)

    def test_snap(self):
        self.assertEqual(paper.snap(56.65, False), 56.6)
        self.assertEqual(paper.snap(38.81, True), 38.85)
        self.assertEqual(paper.tick(1000), 5)


if __name__ == "__main__":
    unittest.main()
