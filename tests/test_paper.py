"""當沖紙上交易：挑股條件、溫度決定做多或做空、固定的買點停損賣點、5 分 K 照時間結算（看不出先後取保守）、
抓不到 5 分 K 先等、隔天改用日 K、第 1 版的舊計畫照舊結算、計畫不改、晚了不算成績。"""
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

    def test_run_plan_fixed_defer_and_late(self):
        days, exs = make_days()
        real = store.load_picks
        store.load_picks = lambda d: {"temp": {"heat": {"score": 20.0, "label": "偏冷"}}}
        try:
            years = {"2026": []}
            paper.run(days, exs, dt.datetime(2026, 12, 19, 2, 21), years, [])
            path = os.path.join(self.dir, "plans", "2026-12-21.json")
            plan = load(path)
            self.assertFalse(plan["late"])
            self.assertEqual((plan["rule"], plan["mode"]), (2, "short"))
            self.assertEqual([x["code"] for x in plan["trade"]], ["B"])
            b = plan["trade"][0]
            self.assertEqual((b["buy"], b["stop"]), paper.levels("short", 40, b["risk"])[:2])
            # 再跑一次（溫度變了）：計畫不改
            store.load_picks = lambda d: {"temp": {"heat": {"score": 80.0, "label": "偏熱"}}}
            paper.run(days, exs, dt.datetime(2026, 12, 19, 7, 50), years, [])
            self.assertEqual(load(path), plan)
            d1 = dt.date(2026, 12, 21)
            hi = b["buy"] + 0.1
            exs[d1] = {"q": {"B": q("弱勢", 39, -1, 40.2, hi, 38.5, 6000)}}

            def broken(*a):
                raise OSError("Yahoo 擋了")
            msg = paper.run([d1] + days, exs, dt.datetime(2026, 12, 21, 21, 50), years, [], fetch=broken)
            self.assertIn("還抓不到", msg)   # 當天抓不到：等下一次
            self.assertFalse(os.path.exists(os.path.join(self.dir, "results.json")))
            msg = paper.run([d1] + days, exs, dt.datetime(2026, 12, 22, 6, 40), years, [], fetch=broken)
            self.assertIn("2026-12-21 結算 1 筆（用日 K 估）", msg)
            s = paper.summary({})
            self.assertEqual((s["stats"]["n"], s["stats"]["daily"], s["stats"]["orders"]), (1, 1, 1))
            self.assertEqual(s["recent"][0]["src"], "日K")
            # 09:00 以後才做的計畫：標成晚了，不算成績
            late = paper.make_plan(d1, dt.date(2026, 12, 22), False, [d1] + days, exs, {"score": 50}, dt.datetime(2026, 12, 22, 9, 28))
            self.assertTrue(late["late"])
            self.assertLessEqual(len(late["trade"]), 2)
        finally:
            store.load_picks = real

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
