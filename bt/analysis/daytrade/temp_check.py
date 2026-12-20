import numpy as np, pandas as pd
z = np.load('out/ohlcv.npz', allow_pickle=False)
C, DIFF, V, mkt, tw = z['C'], z['DIFF'], z['V'], z['mkt'], z['tw']
dates = pd.to_datetime(z['dates'])
D = len(dates)
# 站上季線：收盤 > 60 日均價（至少 55 天有值），上市、上櫃分開算再平均
cs = pd.DataFrame(C)
ma60 = cs.rolling(60, min_periods=55).mean().values
valid = ~np.isnan(ma60) & ~np.isnan(C)
above = (C > ma60) & valid
br = {}
for m in (0, 1):
    cols = mkt == m
    n = valid[:, cols].sum(1); a = above[:, cols].sum(1)
    br[m] = np.where(n >= 50, a / np.maximum(n, 1) * 100, np.nan)
breadth = (br[0] + br[1]) / 2
# 指數位置：加權對月線、季線，各 50 分，線下 3% 以上 0 分、線上 3% 以上 50 分
t = pd.Series(tw)
m20, m60 = t.rolling(20).mean().values, t.rolling(60).mean().values
part = lambda x, ma: np.clip((x / ma - 1 + 0.03) / 0.06, 0, 1) * 50
idx = part(tw, m20) + part(tw, m60)
# 漲跌家數：近 5 日上漲家數 ÷（上漲＋下跌）的平均
has = ~np.isnan(DIFF) & (V > 0)
up = ((DIFF > 0) & has).sum(1); dn = ((DIFF < 0) & has).sum(1)
adv1 = up / np.maximum(up + dn, 1) * 100
adv = pd.Series(adv1).rolling(5).mean().values
temp = 0.4 * breadth + 0.4 * idx + 0.2 * adv
df = pd.DataFrame({'temp': temp, 'breadth': breadth, 'idx': idx, 'adv': adv, 'tw': tw}, index=dates).dropna()
for k in (5, 20):
    df[f'f{k}'] = (pd.Series(tw, index=dates).shift(-k) / pd.Series(tw, index=dates) - 1).reindex(df.index) * 100
print('days', len(df), df.index[0].date(), df.index[-1].date())
print(df['temp'].describe().round(1).to_dict())
bins = [0, 20, 35, 50, 65, 80, 100]
df['b'] = pd.cut(df['temp'], bins, include_lowest=True)
g = df.groupby('b', observed=True).agg(n=('temp', 'size'), f5=('f5', 'mean'), f20=('f20', 'mean'), up20=('f20', lambda s: (s > 0).mean() * 100))
g['share%'] = g['n'] / len(df) * 100
print(g.round(2))
lab = np.where(df.temp < 35, '偏冷', np.where(df.temp > 65, '偏熱', '中性'))
print(pd.Series(lab).value_counts(normalize=True).round(3).to_dict())
print(df.tail(3).round(1))
df.to_csv('out/temp_series.csv')
