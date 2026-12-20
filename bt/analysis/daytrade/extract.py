"""一次把回測分支 12 年盤後資料（bt/raw）轉成 numpy 寬表，之後的回測都讀這個快取。"""
import glob, gzip, json, os, sys
from multiprocessing import Pool
import numpy as np

RAW = os.environ.get('BT_RAW', '../../raw') + '/*.json.gz'

def one(p):
    with gzip.open(p, 'rt', encoding='utf-8') as fh:
        ex = json.load(fh)
    q = {c: (v[1], v[0], v[4], v[5], v[6], v[2], v[7], v[3]) for c, v in ex['q'].items()}
    dt = {c: v[0] for c, v in (ex.get('dt') or {}).items()}
    ix = ex.get('indices') or {}
    tw = (ix.get('加權指數') or {}).get('close')
    ot = (ix.get('櫃買指數') or {}).get('close')
    inst = {c: (v[0], v[1]) for c, v in (ex.get('inst') or {}).items()}
    return ex['date'], q, dt, tw, ot, inst, bool(ex.get('light'))

if __name__ == '__main__':
    paths = sorted(glob.glob(RAW))
    with Pool(2) as pool:
        res = pool.map(one, paths, chunksize=20)
    res = [r for r in res if not r[6]]
    dates = [r[0] for r in res]
    codes = sorted({c for r in res for c in r[1]})
    ci = {c: i for i, c in enumerate(codes)}
    D, C = len(dates), len(codes)
    f = lambda: np.full((D, C), np.nan, dtype=np.float32)
    O, H, L, Cl, V, DIFF, DTV, FOR, TRU = f(), f(), f(), f(), f(), f(), f(), f(), f()
    mkt = np.zeros(C, dtype=np.int8); name = [''] * C
    tw = np.full(D, np.nan); ot = np.full(D, np.nan)
    for i, (d, q, dt, t, o, inst, _) in enumerate(res):
        tw[i] = t if t else np.nan; ot[i] = o if o else np.nan
        for c, (m, nm, op, hi, lo, cl, vol, diff) in q.items():
            j = ci[c]; mkt[j] = 0 if m == '上市' else 1; name[j] = nm
            if cl is None or not vol:
                continue
            O[i, j] = op if op is not None else np.nan; H[i, j] = hi if hi is not None else np.nan
            L[i, j] = lo if lo is not None else np.nan; Cl[i, j] = cl; V[i, j] = vol
            DIFF[i, j] = diff if diff is not None else np.nan
        for c, v in dt.items():
            if c in ci and v is not None: DTV[i, ci[c]] = v
        for c, (a, b) in inst.items():
            if c in ci:
                FOR[i, ci[c]] = a if a is not None else np.nan; TRU[i, ci[c]] = b if b is not None else np.nan
    np.savez_compressed('out/ohlcv.npz', dates=np.array(dates), codes=np.array(codes), mkt=mkt, name=np.array(name),
                        O=O, H=H, L=L, C=Cl, V=V, DIFF=DIFF, DTV=DTV, FOR=FOR, TRU=TRU, tw=tw, ot=ot)
    print(D, 'days', C, 'codes', dates[0], dates[-1])
