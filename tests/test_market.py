"""大盤體溫新增的兩項：櫃買指數月表、外資台指期未平倉（期交所 CSV），以及描述文字。"""
import datetime as dt
import os
import unittest

from chips import model
from chips import sources as S
from chips.checks import DataError
from tests.helpers import FIX, fake_web


def taifex_text():
    with open(os.path.join(FIX, "taifex_fut.csv"), "rb") as f:
        return f.read().decode("cp950")


class Sources(unittest.TestCase):
    def test_taifex(self):
        got = S.parse_taifex_fut(taifex_text())
        self.assertEqual(len(got), 21)
        self.assertEqual(got["2026-10-22"], {"net": -87297, "long": 8126, "short": 95423})
        for v in got.values():
            self.assertEqual(v["long"] - v["short"], v["net"])

    def test_taifex_changed(self):
        with self.assertRaises(DataError):
            S.parse_taifex_fut(taifex_text().replace("多空未平倉口數淨額", "淨額"))
        self.assertEqual(S.parse_taifex_fut(taifex_text().splitlines()[0]), {})  # 只有表頭（還沒公布）

    def test_taifex_html(self):
        real = S.fetch
        S.fetch = lambda url, data=None, **kw: "<html><body>系統維護中</body></html>".encode()
        try:
            with self.assertRaises(DataError):
                S.taifex_foreign_oi(dt.date(2026, 10, 1), dt.date(2026, 10, 22))
        finally:
            S.fetch = real

    def test_otc_month(self):
        with fake_web():
            m = S.tpex_index_month(dt.date(2026, 9, 15))
            one = S.tpex_index(dt.date(2026, 9, 2))
        self.assertEqual(len(m), 20)
        self.assertEqual(m["2026-09-01"]["close"], 410.77)
        self.assertEqual(one, {"close": 406.96, "chg": -3.81, "chgPct": -0.93})


class Read(unittest.TestCase):
    def base(self):
        return {"value": {"ratio": None}, "taiexChg": None, "margin": {"chg": None}, "breadth": {"上市": {"pct": None}}}

    def test_sentences(self):
        t = dict(self.base(), otc={"today": -3.47, "taiex": -1.81, "rel20": -4.2}, futures={"net": -87297, "chg": -1225})
        s = "".join(model.temp_read(t))
        self.assertIn("櫃買指數 −3.47%、加權指數 −1.81%", s)
        self.assertIn("櫃買比加權弱 4.2 個百分點，資金偏向權值股", s)
        self.assertIn("外資台指期淨空單 87,297 口，比前一天增加 1,225 口", s)
        t["futures"] = {"net": -80000, "chg": 7297}
        self.assertIn("比前一天減少 7,297 口", "".join(model.temp_read(t)))


if __name__ == "__main__":
    unittest.main()


class RealData(unittest.TestCase):
    """用 repo 裡的每日資料實際算一次大盤體溫（之前改版時變數撞名，只有用真資料跑才抓得到）。"""

    def test_market_temp(self):
        from chips import store
        dates = store.daily_dates()
        if len(dates) < 25:
            self.skipTest("每日資料不夠")
        exs = {d: store.load_daily(d) for d in dates}
        d0 = next(d for d in dates if not exs[d].get("light"))
        days = [d for d in dates if d <= d0]
        t = model.market_temp(d0, exs, model.History(days, exs))
        self.assertIsInstance(t["value"]["ratio"], (float, type(None)))
        self.assertEqual(len(t["otc"]["series"]), 20)
        self.assertEqual(len(t["futures"]["series"]), 20)
        self.assertTrue(t["read"])
        x = t["heat"]
        if x:  # 市場溫度：資料夠 80 天才有
            self.assertTrue(0 <= x["score"] <= 100)
            self.assertIn(x["label"], ("偏冷", "正常", "偏熱"))
            self.assertEqual(len(x["series"]), 20)
            self.assertEqual(x["series"][-1], x["score"])
            p = x["parts"]
            self.assertAlmostEqual(x["score"], 0.4 * p["breadth"] + 0.4 * p["index"] + 0.2 * p["adv"], delta=0.2)


class Heat(unittest.TestCase):
    def test_position(self):
        self.assertEqual(model._heat_pos(97, 100), 0)      # 線下 3%：0 分
        self.assertEqual(model._heat_pos(103, 100), 50)    # 線上 3%：50 分
        self.assertAlmostEqual(model._heat_pos(100, 100), 25)
        self.assertEqual(model._heat_pos(80, 100), 0)
        self.assertEqual(model._heat_pos(130, 100), 50)

    def test_adv_share(self):
        ex = {"q": {"a": ["", "上市", 10, 1, 0, 0, 0, 5, 0, 0], "b": ["", "上市", 10, -1, 0, 0, 0, 5, 0, 0],
                    "c": ["", "上櫃", 10, 1, 0, 0, 0, 5, 0, 0], "d": ["", "上櫃", 10, 0, 0, 0, 0, 5, 0, 0],
                    "e": ["", "上市", None, 0, 0, 0, 0, 0, 0, 0]}}
        self.assertAlmostEqual(model._adv_share(ex), 200 / 3)
