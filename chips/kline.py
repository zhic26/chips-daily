"""K 線圖資料：每檔股票（含 ETF）最近 KEEP 個交易日的開高低收和成交量，一檔一個檔案（docs/k/<代號>.json），網頁點「K 線圖」時才讀。

這些檔案本身就是存檔：data/daily 只留 85 天，每次更新把 data/daily 裡的日子併進去（同一天以新的為準），
只留最近 KEEP 個交易日，所以更早的日子靠這裡保存。8/17 以前的日子是用回測分支的 12 年資料一次補進來的。
"""
import json
import os

from . import store

KDIR = os.path.join(store.ROOT, "docs", "k")
INDEX = "_index.json"
KEEP = 300
FIELDS = ("o", "h", "l", "c", "v")
# 盤後資料 q／etf 陣列的欄位：名稱、市場、收盤、漲跌、開、高、低、成交股數
_C, _O, _H, _L, _V = 2, 4, 5, 6, 7


def _ymd(d):
    return int(d.strftime("%Y%m%d"))


def _num(x):
    """價格：整數就存整數（檔案小一點）。"""
    return int(x) if float(x).is_integer() else round(float(x), 2)


def bars_of(ex):
    """一天的盤後資料 → {代號: [開, 高, 低, 收, 成交張數]}。沒成交或開高低收缺一個的不收。"""
    out = {}
    for src in (ex.get("q") or {}, ex.get("etf") or {}):
        for code, q in src.items():
            o, hi, lo, c, v = q[_O], q[_H], q[_L], q[_C], q[_V]
            if None in (o, hi, lo, c) or not v:
                continue
            out[code] = [_num(o), _num(hi), _num(lo), _num(c), int(round(v / 1000))]
    return out


def _read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _dump(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def _ma(xs, n):
    return round(sum(xs[-n:]) / n, 2) if len(xs) >= n else None


def summary(doc):
    """給 prices.json 的技術面摘要：[MA5, MA10, MA20, MA60, 最後一天]。"""
    c = doc["c"]
    return [_ma(c, 5), _ma(c, 10), _ma(c, 20), _ma(c, 60), doc["t"][-1]]


def update(dates, load_daily, keep=KEEP, kdir=KDIR):
    """把 dates 這些交易日的盤後資料併進 kdir 裡的檔案，只留最近 keep 個交易日。
    load_daily(d) 回傳那天的盤後資料（找不到回傳 None）。回傳 {代號: summary}，內容沒變的檔案不會重寫。"""
    os.makedirs(kdir, exist_ok=True)
    idx = _read(os.path.join(kdir, INDEX)) or {}
    new = {}
    for d in dates:
        ex = load_daily(d)  # 精簡版（light）的日子行情也是完整的，一樣收
        if ex:
            new[_ymd(d)] = bars_of(ex)
    days = sorted(set(idx.get("dates") or []) | set(new))[-keep:]
    if not days:
        return {}
    cut = days[0]
    by_code = {}
    for t, bars in new.items():
        for code, b in bars.items():
            by_code.setdefault(code, {})[t] = b
    names = [n[:-5] for n in os.listdir(kdir) if n.endswith(".json") and n != INDEX]
    out = {}
    for code in sorted(set(names) | set(by_code)):
        path = os.path.join(kdir, code + ".json")
        old = _read(path) if code in names else None
        rows = {}
        if old:
            for i, t in enumerate(old["t"]):
                rows[t] = [old[k][i] for k in FIELDS]
        rows.update(by_code.get(code, {}))
        ts = sorted(t for t in rows if t >= cut)
        if not ts:
            if old:
                os.remove(path)
            continue
        doc = {"t": ts}
        for i, k in enumerate(FIELDS):
            doc[k] = [rows[t][i] for t in ts]
        text = _dump(doc)
        if old is None or _dump(old) != text:
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
        out[code] = summary(doc)
    text = _dump({"dates": days})
    if _dump(idx) != text:
        with open(os.path.join(kdir, INDEX), "w", encoding="utf-8") as f:
            f.write(text)
    return out
