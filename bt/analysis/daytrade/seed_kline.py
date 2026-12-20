"""一次性：用回測分支 12 年資料（8/17 以前）＋ data/daily（8/17 以後）產生 K 線圖的初始檔案。"""
import datetime as dt, glob, gzip, json, os, sys, time
sys.path.insert(0, '/home/claude/chips-daily')
from chips import kline, store

OUT = sys.argv[1] if len(sys.argv) > 1 else '/home/claude/kseed'
raw = {dt.date.fromisoformat(os.path.basename(p)[:10]): p for p in glob.glob('/home/claude/cd-bt/bt/raw/*.json.gz')}
daily = set(store.daily_dates())
dates = sorted(set(raw) | daily)[-330:]

def load(d):
    if d in daily:
        return store.load_daily(d)
    with gzip.open(raw[d], 'rt', encoding='utf-8') as fh:
        return json.load(fh)

t0 = time.time()
out = kline.update(dates, load, kdir=OUT)
idx = json.load(open(os.path.join(OUT, kline.INDEX)))
print('codes', len(out), 'days kept', len(idx['dates']), idx['dates'][0], idx['dates'][-1], 'sec', round(time.time() - t0, 1))
print('2330', out.get('2330'), '3706', out.get('3706'), '2308', out.get('2308'), '0050', out.get('0050'))
