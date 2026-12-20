"""紙上交易要跑的那一套（照截圖的邏輯）：溫度 35 以下只做空弱勢股、65 以上只做多強勢股、中間兩邊都做；每天最多 2 筆，照前一天量比挑。"""
import json
import numpy as np
exec(open('daytrade_bt.py', encoding='utf-8').read().split("up_set = ")[0])
up_set = (P_r1 >= 0.05) & (P_pos >= 0.8) & (P_vr >= 2)
dn_set = (P_r1 <= -0.05) & (P_pos <= 0.2) & (P_vr >= 2)
ok = np.isfinite(P_temp)
lo_t, hi_t = (P_temp < 35) & ok, (P_temp > 65) & ok
L_mask = up_set & ~lo_t[:, None] & ok[:, None]
S_mask = dn_set & ~hi_t[:, None] & ok[:, None]
a = trade(L_mask, 1, True, 0.03)
b = trade(S_mask, -1, True, 0.03)
t_idx = np.concatenate([a[0], b[0]]); j_idx = np.concatenate([a[1], b[1]])
pnl = np.concatenate([a[2], b[2]]); risk = np.concatenate([a[3], b[3]])
res = {"每筆": summary(t_idx, j_idx, pnl, risk), "每天最多 2 筆": summary(t_idx, j_idx, pnl, risk, 2, P_vr)}
for k, s in res.items():
    print(k, {x: s[x] for x in ("筆數", "有交易的天數", "每筆平均（元）", "勝率%", "平均賺（元）", "平均賠（元）", "12 年合計（元）", "最大回落（元）", "賺錢的月份%", "賺錢的年份")})
print(res["每天最多 2 筆"]["逐年（千元）"])
d = json.load(open('out/daytrade.json', encoding='utf-8')); d["紙上交易規則（溫度決定做多或做空，每天最多 2 筆）"] = res
json.dump(d, open('out/daytrade.json', 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
