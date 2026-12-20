"""當沖紙上交易：挑股條件、溫度決定做多或做空、開盤追價上限、停損或收盤出場、計畫不改、晚了不算成績。"""
import datetime as dt
import json
import os
import shutil
import tempfile
import unittest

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

    def test_settle(self):
        plan = {"tradeDate": "2026-12-21", "late": False, "trade": [
            {"code": "A", "name": "強勢", "side": "long", "prevClose": 55, "risk": 1.0, "limit": 56.6},
            {"code": "B", "name": "弱勢", "side": "short", "prevClose": 40, "risk": 1.0, "limit": 38.8},
            {"code": "E", "name": "第三檔", "side": "long", "prevClose": 20, "risk": 0.5, "limit": 20.6}]}
        ex = {"q": {"A": q("強勢", 56, 1, 57, 57.5, 55.5, 5000),       # 開盤 57 > 56.6：跳過
                    "B": q("弱勢", 39, -1, 39.5, 41, 38.9, 5000),      # 做空 39.5，最高 41 ≥ 40.5：停損
                    "E": q("第三檔", 20.4, 0.4, 20.1, 20.5, 19.8, 5000)}}  # 做多 20.1，最低 19.8 > 19.6：收盤出場
        rows = paper.settle(plan, ex)
        self.assertEqual([r["how"] for r in rows], ["開盤超過追價上限，沒做", "停損", "收盤出場"])
        self.assertEqual(rows[1]["pnl"], round((-1.0 - paper.FEE * 39.5) * 1000))
        self.assertEqual(rows[2]["pnl"], round((0.3 - paper.FEE * 20.1) * 1000))

    def test_max_two(self):
        plan = {"tradeDate": "2026-12-21", "trade": [{"code": c, "name": c, "side": "long", "prevClose": 10, "risk": 0.2, "limit": 10.3} for c in "XYZ"]}
        ex = {"q": {c: q(c, 10.1, 0.1, 10, 10.2, 9.9, 100) for c in "XYZ"}}
        self.assertEqual(len(paper.settle(plan, ex)), 2)

    def test_run_plan_fixed_and_late(self):
        days, exs = make_days()
        real = store.load_picks
        store.load_picks = lambda d: {"temp": {"heat": {"score": 20.0, "label": "偏冷"}}}
        try:
            years = {"2026": []}
            paper.run(days, exs, dt.datetime(2026, 12, 19, 2, 21), years, [])
            path = os.path.join(self.dir, "plans", "2026-12-21.json")
            plan = load(path)
            self.assertFalse(plan["late"])
            self.assertEqual(plan["mode"], "short")
            self.assertEqual([x["code"] for x in plan["trade"]], ["B"])
            # 再跑一次（溫度變了）：計畫不改
            store.load_picks = lambda d: {"temp": {"heat": {"score": 80.0, "label": "偏熱"}}}
            paper.run(days, exs, dt.datetime(2026, 12, 19, 7, 50), years, [])
            self.assertEqual(load(path), plan)
            # 交易日當天結算
            d1 = dt.date(2026, 12, 21)
            exs[d1] = {"q": {"B": q("弱勢", 39, -1, 39.8, 40.1, 38.5, 6000)}}
            msg = paper.run([d1] + days, exs, dt.datetime(2026, 12, 21, 22, 10), years, [])
            self.assertIn("2026-12-21 結算 1 筆", msg)
            s = paper.summary({})
            self.assertEqual(s["stats"]["n"], 1)
            self.assertEqual(s["recent"][0]["how"], "收盤出場")
            # 09:00 以後才做的計畫：標成晚了，不算成績
            late = paper.make_plan(d1, dt.date(2026, 12, 22), False, [d1] + days, exs, {"score": 50}, dt.datetime(2026, 12, 22, 9, 28))
            self.assertTrue(late["late"])
        finally:
            store.load_picks = real

    def test_snap(self):
        self.assertEqual(paper.snap(56.65, False), 56.6)
        self.assertEqual(paper.snap(38.81, True), 38.85)
        self.assertEqual(paper.tick(1000), 5)


if __name__ == "__main__":
    unittest.main()
