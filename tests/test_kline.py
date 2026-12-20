"""K 線圖資料（docs/k）：併入新的日子、只留最近 N 天、沒變的檔案不重寫、整理均線摘要。"""
import datetime as dt
import json
import os
import shutil
import tempfile
import unittest

from chips import kline


def q(name, close, o, hi, lo, vol, mkt="上市"):
    return [name, mkt, close, 0, o, hi, lo, vol, vol * (close or 0), 0]


def day(i):
    return dt.date(2026, 12, 1) + dt.timedelta(days=i)


class Kline(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.data = {}
        for i in range(6):
            self.data[day(i)] = {"q": {"2330": q("台積電", 100 + i, 99 + i, 101 + i, 98 + i, 2_000_000 + i),
                                       "9999": q("停牌股", None, None, None, None, 0)},
                                 "etf": {"0050": q("元大台灣50", 90.5 + i, 90 + i, 91 + i, 89.5 + i, 5_500)}}
        self.data[day(2)]["light"] = True  # 精簡版的日子行情一樣完整

    def tearDown(self):
        shutil.rmtree(self.dir)

    def load(self, d):
        return self.data.get(d)

    def read(self, code):
        with open(os.path.join(self.dir, code + ".json"), encoding="utf-8") as f:
            return json.load(f)

    def test_merge_and_keep(self):
        out = kline.update([day(i) for i in range(4)], self.load, keep=5, kdir=self.dir)
        doc = self.read("2330")
        self.assertEqual(doc["t"], [20261201, 20261202, 20261203, 20261204])
        self.assertEqual(doc["c"], [100, 101, 102, 103])
        self.assertEqual(doc["v"][0], 2000)  # 股 → 張
        self.assertFalse(os.path.exists(os.path.join(self.dir, "9999.json")))  # 沒成交的不收
        self.assertEqual(self.read("0050")["c"][0], 90.5)
        self.assertEqual(out["2330"][-1], 20261204)
        # 之後只給最近兩天（data/daily 舊的被刪掉了），舊的日子要留著，而且只留最近 5 天
        kline.update([day(4), day(5)], self.load, keep=5, kdir=self.dir)
        doc = self.read("2330")
        self.assertEqual(doc["t"], [20261202, 20261203, 20261204, 20261205, 20261206])
        with open(os.path.join(self.dir, kline.INDEX), encoding="utf-8") as f:
            self.assertEqual(len(json.load(f)["dates"]), 5)

    def test_corrections_win_and_unchanged_not_rewritten(self):
        kline.update([day(i) for i in range(3)], self.load, keep=10, kdir=self.dir)
        path = os.path.join(self.dir, "2330.json")
        os.utime(path, (1, 1))
        kline.update([day(1)], self.load, keep=10, kdir=self.dir)  # 同樣的資料：不重寫
        self.assertEqual(os.path.getmtime(path), 1)
        self.data[day(1)]["q"]["2330"] = q("台積電", 111, 99, 112, 98, 3_000_000)  # 之後更正：以新的為準
        kline.update([day(1)], self.load, keep=10, kdir=self.dir)
        self.assertEqual(self.read("2330")["c"], [100, 111, 102])

    def test_summary(self):
        doc = {"t": list(range(70)), "c": [float(x) for x in range(1, 71)]}
        ma5, ma10, ma20, ma60, last = kline.summary(doc)
        self.assertEqual((ma5, ma10, ma20, ma60, last), (68.0, 65.5, 60.5, 40.5, 69))
        self.assertEqual(kline.summary({"t": [1, 2], "c": [1.0, 2.0]})[:4], [None, None, None, None])

    def test_stale_code_removed(self):
        kline.update([day(0)], self.load, keep=2, kdir=self.dir)
        del self.data[day(1)]["q"]["2330"]
        del self.data[day(2)]["q"]["2330"]
        kline.update([day(1), day(2)], self.load, keep=2, kdir=self.dir)
        self.assertFalse(os.path.exists(os.path.join(self.dir, "2330.json")))


if __name__ == "__main__":
    unittest.main()
