"""國際盤勢：美國股市、利率、美元、新台幣與原物料最近一個交易日的收盤，加上重要事件日曆。

只放在網站上看大環境，不影響名單分數。回測裡，美股前一晚的漲跌在台股隔天開盤價就反映了
（費半當晚漲跌和台股隔天開盤跳空的相關係數 0.63，和開盤後到收盤只有 −0.14），名單又是隔天開盤買，
所以把美股放進分數不會讓名單更準。

資料：
- Yahoo Finance 的走勢圖介面（非官方，可能改版；抓不到時這一區顯示上次的數字並註明，名單照常更新）
- 中央銀行每個工作日下午 4～5 點公布的「新臺幣對美元銀行間成交之收盤匯率」（台北收盤）。
  新台幣那一格用這個：Yahoo 的新台幣日線收在倫敦午夜（台北隔天早上 7～8 點），反映的是隔夜的國際報價，
  2026/11/6～11/11 連四天升貶方向都跟台北收盤相反。Yahoo 的報價只留著算 ADR 溢價（時間比較接近 ADR 收盤）
- 美國聯準會網站的 FOMC 會議日程（每週重抓一次）
- 手動維護的 events.json：美國 CPI、非農就業、台灣央行理監事會（每年底補上隔年的日期）
- 已經過去的事件公布了什麼、市場怎麼動：見 events.py
"""
import datetime as dt
import json
import os
import re
import urllib.parse
from zoneinfo import ZoneInfo

from . import events as E
from . import store
from .checks import DataError
from .net import FetchError, get_json, get_text

TPE = ZoneInfo("Asia/Taipei")

# key, Yahoo 代號, 名稱, 單位, 合理範圍（超出就當作資料有問題）
SYMBOLS = [
    ("sox", "^SOX", "費城半導體", "", (500, 60000)),
    ("ixic", "^IXIC", "那斯達克", "", (2000, 150000)),
    ("spx", "^GSPC", "S&P 500", "", (500, 40000)),
    ("tsm", "TSM", "台積電 ADR", "美元", (10, 5000)),
    ("vix", "^VIX", "VIX 恐慌指數", "", (5, 100)),
    ("tnx", "^TNX", "美國 10 年期公債殖利率", "%", (0.1, 20)),
    ("dxy", "DX-Y.NYB", "美元指數", "", (60, 160)),
    ("usdtwd", "TWD=X", "新台幣國際報價", "元", (20, 45)),
    ("jpy", "JPY=X", "日圓匯率", "日圓", (50, 400)),
    ("wti", "CL=F", "西德州原油", "美元", (-50, 400)),
    ("gold", "GC=F", "黃金", "美元", (300, 20000)),
]
HIDDEN = {"usdtwd"}  # 只用來算 ADR 溢價，網頁上不顯示
# 幾乎 24 小時交易的代號：Yahoo 的日線照交易所當地的日曆天切（到午夜才算走完），
# 但美國白天的交易在紐約下午 5 點就結束了，所以過了那個時間就採用當天那一根。
# 不這樣做的話，台北早上更新時這幾格會停在前一天（2026/11/11 早上黃金還顯示 CPI 公布前的數字）。
ALL_DAY = {"dxy", "usdtwd", "jpy", "wti", "gold"}
NY = ZoneInfo("America/New_York")
DAY_END_HOUR = 17
# 新台幣（台北收盤）：key, 名稱, 單位, 合理範圍；一頁 60 筆、最新的在前面
TWD = ("twd", "新台幣匯率", "元", (20, 45))
CBC_URL = "https://www.cbc.gov.tw/tw/lp-645-1-1-60.html"
TWD_KEEP = 400  # data/meta/twd.json 留幾個交易日
NAMES = dict({k: n for k, _, n, _, _ in SYMBOLS}, **{TWD[0]: TWD[1]})
SPARK = 60
TAIL = 6  # 每一格另外存最近幾天的日期和收盤，Yahoo 漏掉某一天時拿來補
CHART = "https://query1.finance.yahoo.com/v8/finance/chart/{}?range=6mo&interval=1d"
FOMC_URL = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"
EVENTS = os.path.join(store.ROOT, "events.json")
MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
ADR_RATIO = 5  # 1 股台積電 ADR = 5 股台股
# 日圓急升：美元兌日圓 20 個交易日跌超過這個百分比。借日圓買股票的人會賣股還錢（2024/8/5）。
# 1997-07～2026-12 有 18 次，同一段時間加權指數跌 11 次、平均 −3.5%（平常 +0.6%）；之後 20 天漲跌各半，只描述現況，不是預警
YEN_FAST = 6


# ---------------- 解析 ----------------

def parse_chart(j, now_ts, all_day=False):
    """Yahoo 走勢圖回應 → [(交易所當地日期, 收盤)]，舊到新。
    去掉週末的零星報價、還沒收盤的那一根，同一天只留一筆。
    all_day：幾乎 24 小時交易的代號（期貨、美元指數、匯率），最後一根只要過了那天的紐約下午 5 點就採用。"""
    try:
        r = j["chart"]["result"][0]
        ts = r.get("timestamp") or []
        closes = r["indicators"]["quote"][0]["close"]
        meta = r["meta"]
    except (KeyError, IndexError, TypeError) as e:
        raise DataError(f"Yahoo 走勢圖的回應格式變了（{e!r}）") from e
    try:
        tz = ZoneInfo(meta.get("exchangeTimezoneName") or "UTC")
    except Exception:  # noqa: BLE001  時區名稱看不懂就用 UTC
        tz = dt.timezone.utc
    reg = (meta.get("currentTradingPeriod") or {}).get("regular") or {}
    bars = []
    for t, c in zip(ts, closes):
        if c is None or t > now_ts:
            continue
        d = dt.datetime.fromtimestamp(t, tz).date()
        if d.weekday() < 5:
            bars.append((t, d, float(c)))
    if bars and all_day:
        d = bars[-1][1]
        if now_ts < dt.datetime(d.year, d.month, d.day, DAY_END_HOUR, tzinfo=NY).timestamp():
            bars.pop()  # 那天美國白天的交易還沒結束
    elif bars and reg.get("start") and reg.get("end") and reg["start"] <= now_ts < reg["end"] \
            and bars[-1][0] >= reg["start"] - 12 * 3600:
        bars.pop()  # 正在交易、還沒收盤
    out = {}
    for _, d, c in bars:
        out[d.isoformat()] = c
    return sorted(out.items())


def fill_gap(series, was):
    """Yahoo 偶爾會漏掉中間某一天（2026-12-24 早上漏了 12/22，費半 +1.7% 被算成 −2.9%）：用上次存下來的收盤補回去。
    was：上次存的那一格（tail 是最近幾天的 [日期, 收盤]）。只補頭尾之間缺的日子，不會動到這次抓到的數字。"""
    kept = [tuple(x) for x in was.get("tail") or []]
    if was.get("date") and was.get("last") is not None:
        kept.append((was["date"], was["last"]))
    have = {d for d, _ in series}
    lost = {d: c for d, c in kept if d not in have and series[0][0] < d < series[-1][0]}
    return sorted(series + list(lost.items())) if lost else series


def stats(series):
    """最新收盤、1／5／20 日漲跌（%）、相對 50 日均線（%）、1／20 日變動（點數），以及走勢小圖。"""
    v = [c for _, c in series]
    last = v[-1]

    def chg(k):
        return round((last / v[-1 - k] - 1) * 100, 2) if len(v) > k and v[-1 - k] else None

    def diff(k):
        return round(last - v[-1 - k], 4) if len(v) > k else None

    ma50 = sum(v[-50:]) / 50 if len(v) >= 50 else None
    return {"date": series[-1][0], "last": round(last, 4), "chg1": chg(1), "chg5": chg(5), "chg20": chg(20),
            "d1": diff(1), "d20": diff(20), "avg20": round(sum(v[-20:]) / len(v[-20:]), 4),
            "ma50": round((last / ma50 - 1) * 100, 2) if ma50 else None,
            "spark": [round(x, 4) for x in v[-SPARK:]], "from": series[-SPARK:][0][0],
            "tail": [[d, round(c, 4)] for d, c in series[-TAIL:]]}


def adr_premium(tsm, twd, tw_close):
    """台積電 ADR 溢價（%）：ADR 收盤 ÷（台股收盤 × 5 ÷ 匯率）− 1。
    同一個日曆日的 ADR 與台股收盤；匯率用當天或之前最近一天。回傳 [(日期, 溢價)]。"""
    if not tsm or not twd or not tw_close:
        return []
    t, fx = dict(tsm), sorted(twd)
    out = []
    for d, c in sorted(tw_close.items()):
        rate = [r for x, r in fx if x <= d]
        if d in t and c and rate:
            out.append((d, round((t[d] / (c * ADR_RATIO / rate[-1]) - 1) * 100, 2)))
    return out[-SPARK:]


def parse_cbc(html):
    """中央銀行「新臺幣/美元 銀行間收盤匯率」頁 → [(日期, 收盤匯率)]，舊到新。
    表格一列兩格：<td>2026/11/12</td><td>32.889</td>。"""
    if "NTD/USD" not in html:
        raise DataError("央行收盤匯率頁找不到 NTD/USD 這一欄，網頁可能改版")
    rows = {}
    for tr in re.findall(r"<tr\b[^>]*>(.*?)</tr>", html, flags=re.S | re.I):
        cells = [re.sub(r"<[^>]+>", "", c).strip() for c in re.findall(r"<td\b[^>]*>(.*?)</td>", tr, flags=re.S | re.I)]
        if len(cells) != 2:
            continue
        m = re.fullmatch(r"(\d{4})/(\d{1,2})/(\d{1,2})", cells[0])
        if not m or not re.fullmatch(r"\d{1,3}(?:\.\d+)?", cells[1]):
            continue
        try:
            d = dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            continue
        rows[d.isoformat()] = float(cells[1])
    if len(rows) < 15:
        raise DataError(f"央行收盤匯率頁只讀到 {len(rows)} 筆（平常一頁 60 筆），網頁可能改版")
    return sorted(rows.items())


def taipei_twd(fetch_text):
    """抓央行公布的台北收盤匯率，併進 data/meta/twd.json（自己累積，網頁哪天只給比較少筆也不怕）。回傳 [(日期, 匯率)]，舊到新。"""
    new = parse_cbc(fetch_text(CBC_URL))
    lo, hi = TWD[3]
    bad = [(d, v) for d, v in new if not lo <= v <= hi]
    if bad:
        raise DataError(f"央行收盤匯率出現不合理的數字：{bad[0][0]} {bad[0][1]}")
    saved = (store.load_meta("twd", {}) or {}).get("rates") or {}
    merged = dict(saved, **dict(new))
    keep = dict(sorted(merged.items())[-TWD_KEEP:])
    if keep != saved:
        store.save_meta("twd", {"rates": keep})
    return sorted(keep.items())


def parse_fomc(html):
    """聯準會會議日程頁 → [{"date": 決策日, "sep": 是否公布經濟預測}]。只收定期會議（不含 notation vote）。"""
    heads = [(m.start(), int(m.group(1))) for m in re.finditer(r"(\d{4}) FOMC Meetings", html)]
    out = []
    for pos, year in heads:
        end = min([p for p, _ in heads if p > pos], default=len(html))
        month = None
        for kind, txt in re.findall(r'class="[^"]*fomc-meeting__(month|date)[^"]*"[^>]*>(.*?)</div>', html[pos:end], flags=re.S):
            txt = re.sub(r"<[^>]+>", "", txt).strip()
            if kind == "month":
                month = txt
                continue
            m = re.fullmatch(r"(\d{1,2})(?:-(\d{1,2}))?(\*?)", txt)
            if not month or not m:
                continue  # 例如「22 (notation vote)」、臨時會議
            first, last = int(m.group(1)), int(m.group(2) or m.group(1))
            names = month.lower().split("/")
            name = names[-1] if last < first and len(names) > 1 else names[0]
            mi = MONTHS.get(name[:3])
            if not mi:
                continue
            try:
                out.append({"date": dt.date(year, mi, last).isoformat(), "sep": m.group(3) == "*"})
            except ValueError:
                continue
    if not out:
        raise DataError("聯準會會議日程頁看不懂，網站可能改版")
    return sorted({x["date"]: x for x in out}.values(), key=lambda x: x["date"])


def timeline(fomc, manual):
    """所有事件（Fed 會議＋events.json），at 換算成台北時間；沒寫時間的當作那天 23:59。"""
    ev = [{"date": m["date"], "time": "14:00", "tz": "America/New_York", "kind": "fomc_sep" if m.get("sep") else "fomc",
           "name": "Fed 利率決策"} for m in fomc]
    out = []
    for e in ev + list(manual):
        d = dt.date.fromisoformat(e["date"])
        if e.get("time"):
            hh, mm = (int(x) for x in e["time"].split(":"))
            at = dt.datetime(d.year, d.month, d.day, hh, mm, tzinfo=ZoneInfo(e.get("tz") or "Asia/Taipei")).astimezone(TPE)
        else:
            at = dt.datetime(d.year, d.month, d.day, 23, 59, tzinfo=TPE)
        out.append(dict(e, kind=e.get("kind", ""), at=at, hasTime=bool(e.get("time"))))
    return sorted(out, key=lambda x: x["at"])


def upcoming(now, fomc, manual, days=40, limit=6):
    """接下來 days 天內的事件。時間一過就移到「最近公布的結果」（events.py）。"""
    return [{"at": e["at"].isoformat(timespec="minutes"), "hasTime": e["hasTime"], "name": e["name"], "kind": e["kind"]}
            for e in timeline(fomc, manual) if now < e["at"] <= now + dt.timedelta(days=days)][:limit]


# ---------------- 文字說明 ----------------

def _md(iso):
    return f"{int(iso[5:7])}/{int(iso[8:10])}"


def _s(v, nd=1):
    return ("+" if v > 0 else "−" if v < 0 else "") + f"{abs(v):,.{nd}f}"


def read(t, adr):
    """把數字寫成幾句描述（不做預測、不給建議）。"""
    s = []
    if all(k in t for k in ("sox", "ixic", "spx")) and t["sox"].get("chg1") is not None:
        s.append(f"美股 {_md(t['sox']['date'])} 收盤：費半 {_s(t['sox']['chg1'])}%、那斯達克 {_s(t['ixic']['chg1'])}%、"
                 f"S&P 500 {_s(t['spx']['chg1'])}%。")
        x = t["sox"]
        if x.get("chg20") is not None and x.get("ma50") is not None:
            s.append(f"費半近 20 個交易日{'上漲' if x['chg20'] >= 0 else '下跌'} {abs(x['chg20']):.1f}%，"
                     f"{'在 50 日均線之上' if x['ma50'] >= 0 else '跌破 50 日均線'}（差 {abs(x['ma50']):.1f}%）。")
    if adr:
        avg = sum(v for _, v in adr) / len(adr)
        s.append(f"台積電 ADR 溢價 {adr[-1][1]:.1f}%，近 {len(adr)} 個交易日平均 {avg:.1f}%。")
    v = t.get("vix")
    if v:
        band = "平靜" if v["last"] < 15 else "正常" if v["last"] < 20 else "偏緊張" if v["last"] < 30 else "恐慌"
        s.append(f"VIX {v['last']:.1f}，市場情緒{band}（20 以下算平靜，30 以上是恐慌）。")
    parts = []
    r, dx, tw = t.get("tnx"), t.get("dxy"), t.get("twd")
    if r and r.get("d20") is not None:
        parts.append(f"美國 10 年債殖利率 {r['last']:.3f}%，近 20 日{'上升' if r['d20'] >= 0 else '下降'} {abs(r['d20']):.2f} 個百分點")
    if dx and dx.get("chg20") is not None:
        parts.append(f"美元指數近 20 日 {_s(dx['chg20'])}%")
    if tw and tw.get("chg20") is not None:
        parts.append(f"新台幣近 20 日{'貶值' if tw['chg20'] > 0 else '升值'} {abs(tw['chg20']):.1f}%（台北收盤 1 美元兌 {tw['last']:.3f} 元）")
    if parts:
        s.append("；".join(parts) + "。")
    y = t.get("jpy")
    if y and y.get("chg20") is not None and y["chg20"] <= -YEN_FAST:
        s.append(f"日圓近 20 個交易日升 {abs(y['chg20']):.1f}%（1 美元兌 {y['last']:.1f} 日圓），超過 {YEN_FAST}%，算急升。")
    for k, nm in (("wti", "原油"), ("gold", "黃金")):
        x = t.get(k)
        if x and x.get("chg5") is not None and abs(x["chg5"]) >= 5:
            s.append(f"{nm}近 5 個交易日{'大漲' if x['chg5'] > 0 else '大跌'} {abs(x['chg5']):.1f}%。")
    return s


# ---------------- 每天更新 ----------------

def _fomc(now, problems):
    """會議日程每週重抓一次，存在 data/meta/fomc.json；抓不到就用上次的。"""
    cache = store.load_meta("fomc", {}) or {}
    age = store.meta_age_days("fomc")
    if cache.get("meetings") and age is not None and age < 7:
        return cache["meetings"]
    try:
        meetings = parse_fomc(get_text(FOMC_URL, retries=2))
        store.save_meta("fomc", {"_saved": now.date().isoformat(), "meetings": meetings})
        return meetings
    except FetchError as e:
        print("  聯準會會議日程下載失敗，先用上次的：", e)
    except DataError as e:
        problems.append(str(e))
    return cache.get("meetings") or []


def _manual(problems):
    try:
        with open(EVENTS, encoding="utf-8") as f:
            ev = json.load(f)["events"]
        for e in ev:
            dt.date.fromisoformat(e["date"])
            if e.get("time"):
                ZoneInfo(e.get("tz") or "Asia/Taipei")
        return ev
    except FileNotFoundError:
        return []
    except Exception as e:  # noqa: BLE001
        problems.append(f"events.json 格式不對：{e!r}")
        return []


def update(now, tw_close, fetch_json=None, taiex=None, fetch_text=None, post_json=None):
    """抓最新資料，整理成網頁要用的數字，存到 data/meta/macro.json。回傳 (資料, 問題清單)。
    tw_close：{日期: 台積電台股收盤}（算 ADR 溢價用）；taiex：{日期: 加權指數漲跌 %}（事件後台股怎麼動）。"""
    fetch_json = fetch_json or (lambda u: get_json(u, retries=2))
    problems = []
    old = store.load_meta("macro", {}) or {}
    old_tiles = old.get("tiles") or {}
    old_aux = old.get("aux") or {}
    raw, older = {}, set()

    def take(key, name, s, prev, source, max_age=7, was=None):
        """檢查一條走勢再收下。prev：上次存下的最新日期（這次反而比較舊就沿用上次的）；was：上次那一格，拿來補中間漏掉的日子。"""
        if len(s) < 25:
            raise DataError(f"{name}只有 {len(s)} 天資料，{source}的回應可能改了")
        if (now.date() - dt.date.fromisoformat(s[-1][0])).days > max_age:
            raise DataError(f"{name}最新資料停在 {s[-1][0]}，{source}可能已經不更新")
        if prev and s[-1][0] < prev:
            # Yahoo 偶爾回傳少了最後一天的資料（10/30、10/31 早上都發生過）：上次的比較新，整格沿用，ADR 溢價也不重算
            older.add(key)
        else:
            raw[key] = fill_gap(s, was or {})

    for key, sym, name, _, (lo, hi) in SYMBOLS:
        try:
            s = parse_chart(fetch_json(CHART.format(urllib.parse.quote(sym))), now.timestamp(), all_day=key in ALL_DAY)
            if s and not lo <= s[-1][1] <= hi:
                raise DataError(f"{name}最新值 {s[-1][1]} 不在合理範圍，資料可能有問題")
            take(key, name, s, old_aux.get(key) if key in HIDDEN else (old_tiles.get(key) or {}).get("date"), "Yahoo ",
                 was=old_tiles.get(key))
        except FetchError as e:
            print(f"  {name}下載失敗：{e}")
        except DataError as e:
            problems.append(str(e))
    key, name, unit, _ = TWD
    try:  # 新台幣：央行公布的台北收盤
        was = old_tiles.get(key) or {}
        take(key, name, taipei_twd(fetch_text or (lambda u: get_text(u, retries=2))),
             was.get("date") if was.get("src") == "cbc" else None, "央行網頁",  # 改版前存的是 Yahoo 的數字，不拿來比新舊
             max_age=16, was=was if was.get("src") == "cbc" else None)  # 農曆年台北外匯市場最長休 11～12 天
    except FetchError as e:
        print(f"  {name}下載失敗：{e}")
    except DataError as e:
        problems.append(str(e))
    tiles = {}
    for key, name, unit in [(k, n, u) for k, _, n, u, _ in SYMBOLS if k not in HIDDEN] + [TWD[:3]]:
        if key in raw:
            tiles[key] = dict(stats(raw[key]), name=name, unit=unit)
            if key == TWD[0]:
                tiles[key]["src"] = "cbc"
            if key == "jpy":  # 今天要跌到這個價位以下，20 日的升幅才會超過 YEN_FAST
                tiles[key]["fastLine"] = round(raw[key][-21][1] * (1 - YEN_FAST / 100), 2)
        elif key in older:
            tiles[key] = old_tiles[key]
        elif key in old_tiles:
            tiles[key] = dict(old_tiles[key], stale=True)  # 這次沒抓到：用上次的，網頁會註明日期
    adr = adr_premium(raw.get("tsm"), raw.get("usdtwd"), tw_close)
    if not adr and old.get("adr"):
        adr = [tuple(x) for x in old["adr"]]
    aux = {k: raw[k][-1][0] if k in raw else old_aux.get(k) for k in HIDDEN}
    manual = _manual(problems)
    if manual and max(e["date"] for e in manual) < (now.date() + dt.timedelta(days=60)).isoformat():
        print("  提醒：events.json 只登記到", max(e["date"] for e in manual), "，記得補上之後的 CPI、非農與央行日期")
    fomc = _fomc(now, problems)
    try:  # 只是補充說明，出錯也不影響上面的行情
        past = E.update(now, timeline(fomc, manual), raw, taiex or {}, fetch_text, problems, post_json)
    except Exception as e:  # noqa: BLE001
        problems.append(f"最近公布的結果：{e!r}")
        past = old.get("past") or []
    m = {"tiles": tiles, "adr": [list(x) for x in adr], "events": upcoming(now, fomc, manual), "past": past,
         "read": read(tiles, adr), "aux": {k: v for k, v in aux.items() if v},
         "missing": [NAMES[k] for k in NAMES if k not in raw and k not in older and k not in HIDDEN]}
    strip = lambda x: {k: v for k, v in x.items() if k not in ("asOf", "_saved")}  # noqa: E731
    same = old.get("asOf") and json.dumps(strip(old), sort_keys=True) == json.dumps(strip(m), sort_keys=True)
    m["asOf"] = old["asOf"] if same else now.isoformat(timespec="minutes")  # 數字沒變就不改時間，網頁才不會每次都變
    store.save_meta("macro", m)
    return m, problems
