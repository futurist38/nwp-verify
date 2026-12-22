"""세 모델 합성이 얼마나 나은지 어림. verify_cloud_thickness.py 가 저장한 vct/ 자료만 쓴다(정기 작업 아님). 대상: GK2A 낮 구름 반사도(0.25° 칸)."""
from pathlib import Path
import sys

import numpy as np
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.isotonic import IsotonicRegression
from sklearn.linear_model import LinearRegression

sys.path.insert(0, str(Path(__file__).resolve().parent))
import verify_cloud_thickness as v  # noqa: E402

M = v.MODELS
cs = []
for p in sorted(v.WORK.glob("SAT_*.npz")):
    tag = p.stem[4:]
    if all((v.WORK / f"{m}_{tag}.npz").exists() for m in M):
        cs.append(dict({m: dict(np.load(v.WORK / f"{m}_{tag}.npz")) for m in ("SAT",) + M}, run=tag[:10], step=int(tag[11:])))
runs = sorted({c["run"] for c in cs})
season = {r: n for n, (rs, _) in v.SEASONS.items() for r in rs}
v.out("시각", len(cs), "런", len(runs))


def smooth(a, k):
    """(시각, y, x) 가장자리는 있는 칸만으로 평균."""
    g, z = np.isfinite(a).astype(float), np.nan_to_num(a)
    f = lambda x: sum(np.pad(x, ((0, 0), (k, k), (k, k)))[:, k + j:k + j + a.shape[1], k + i:k + i + a.shape[2]] for j in range(-k, k + 1) for i in range(-k, k + 1))
    return f(z) / np.maximum(f(g), 1)


Y = v.stack(cs, "SAT", "A")
raw = {(m, n): np.stack([c[m][n] for c in cs])[:, 1:-1, 1:-1] for m in M for n in ("A1", "max")}
F = {m: [raw[m, "A1"], raw[m, "max"], smooth(raw[m, "A1"], 1), smooth(raw[m, "A1"], 3)] for m in M}
T = np.broadcast_to(np.arange(len(cs))[:, None, None], Y.shape)
ok = np.isfinite(Y) & np.all([np.isfinite(raw[q]) for q in raw], 0)
y, t = Y[ok], T[ok]
rid = np.array([runs.index(c["run"]) for c in cs])[t]
sea = np.array([season[c["run"]] for c in cs])[t]
lead = np.array([c["step"] for c in cs])[t]
X = {m: np.stack([f[ok] for f in F[m]], 1) for m in M}
A = {m: X[m][:, 0] for m in M}
# 이어진 날짜끼리 묶어 나눈다 (계절마다 앞뒤로 3~4묶음)
fold = np.zeros(len(runs), int)
n = 0
for s in dict.fromkeys(season[r] for r in runs):
    idx = [i for i, r in enumerate(runs) if season[r] == s]
    for part in np.array_split(idx, 4 if len(idx) > 10 else 3):
        fold[part] = n
        n += 1
fo = fold[rid]
gb = lambda: HistGradientBoostingRegressor(max_iter=150, learning_rate=.05, max_leaf_nodes=15, min_samples_leaf=300, l2_regularization=5, random_state=0)


def cv(fit, folds=None):
    p = np.full(len(y), np.nan)
    for k in np.unique(fo) if folds is None else folds:
        te = fo == k
        p[te] = fit(~te, te)
    return np.clip(p, 0, 1)


def reg(make, Z):
    return lambda tr, te: make().fit(Z[tr], y[tr]).predict(Z[te])


th = float(v.alb(10))


def show(name, p, g=slice(None)):
    a, b = y[g], p[g]
    pod, far, csi = v.score(a, b, th)
    return f"{name}: RMSE {np.sqrt(np.mean((a - b) ** 2)):.3f} MAE {np.mean(abs(a - b)):.3f} 편차 {np.mean(b - a):+.3f} r {np.corrcoef(a, b)[0, 1]:.3f} 퍼짐비 {b.std() / a.std():.2f} | 두꺼운 구름 POD{pod:.2f} FAR{far:.2f} CSI{csi:.2f}"


P = {f"원본 {m}": A[m] for m in M}
P["원본 셋 단순평균"] = np.mean([A[m] for m in M], 0)
for m in M:
    P[f"{m}만 평활(0.75°)"] = X[m][:, 2]
    P[f"{m}만 학습"] = cv(reg(gb, X[m]))
P["평균+1차 보정"] = cv(lambda tr, te: IsotonicRegression(out_of_bounds="clip").fit(P["원본 셋 단순평균"][tr], y[tr]).predict(P["원본 셋 단순평균"][te]))
three = np.stack([A[m] for m in M], 1)
P["선형 셋"] = cv(reg(LinearRegression, three))
allx = np.concatenate([X[m] for m in M], 1)
P["학습 셋"] = cv(reg(gb, allx))
P["학습 전구+GFS"] = cv(reg(gb, np.concatenate([X["KIM"], X["GFS"]], 1)))
P["학습 국지+GFS"] = cv(reg(gb, np.concatenate([X["KIML"], X["GFS"]], 1)))
# 퍼짐을 되살린 합성: 학습 자료에서 예측 분위 → 관측 분위


def spread(tr, te):
    q = np.linspace(0, 1, 201)
    inner = np.full(len(y), np.nan)
    f = np.unique(fo[tr])
    for k in f:
        a = tr & (fo == k)
        inner[a] = gb().fit(allx[tr & ~a], y[tr & ~a]).predict(allx[a])
    p = gb().fit(allx[tr], y[tr]).predict(allx[te])
    return np.interp(p, np.quantile(inner[tr], q), np.quantile(y[tr], q))


P["학습 셋+퍼짐 복원"] = cv(spread)
v.out("=== 전체", len(y), "칸,", len(np.unique(fo)), "묶음 교차검증 ===")
for k in P:
    v.out(show(k, P[k]))
for s in dict.fromkeys(season.values()):
    g = sea == s
    if g.any():
        v.out(f"--- {s} ---")
        for k in ("원본 GFS", "원본 셋 단순평균", "GFS만 학습", "학습 셋", "학습 셋+퍼짐 복원"):
            v.out(show(k, P[k], g))
v.out("--- 배우지 않은 계절에 적용 ---")
for s in dict.fromkeys(season.values()):
    te = sea == s
    if te.any() and (~te).any():
        p = np.full(len(y), np.nan)
        p[te] = np.clip(gb().fit(allx[~te], y[~te]).predict(allx[te]), 0, 1)
        v.out(s, show("학습 셋", p, te))
for l, g in (("당일", lead < 12), ("다음날", lead > 12)):
    v.out(l, show("원본 GFS", P["원본 GFS"], g), "||", show("학습 셋", P["학습 셋"], g))
v.out("선형 계수", dict(zip(M, LinearRegression().fit(three, y).coef_.round(2).tolist())))
rng, U = np.random.default_rng(1), np.unique(rid)
where = {r: np.where(rid == r)[0] for r in U}
pairs = [("학습 셋", "원본 GFS"), ("학습 셋", "원본 셋 단순평균"), ("학습 셋", "GFS만 학습"), ("학습 셋", "학습 전구+GFS"), ("원본 셋 단순평균", "원본 GFS")]
D = {q: [] for q in pairs}
for _ in range(400):
    i = np.concatenate([where[r] for r in rng.choice(U, len(U))])
    e = {k: np.sqrt(np.mean((y[i] - P[k][i]) ** 2)) for k in {a for q in pairs for a in q}}
    for q in pairs:
        D[q].append((e[q[0]] / e[q[1]] - 1) * 100)
for q in pairs:
    v.out(f"RMSE 변화 {q[0]} ← {q[1]}: {np.mean(D[q]):+.1f}% [95% {np.percentile(D[q], 2.5):+.1f}, {np.percentile(D[q], 97.5):+.1f}]")
cloudy = np.stack([c["SAT"]["low"] for c in cs])[:, 1:-1, 1:-1][ok] >= .8
for k in ("원본 KIML", "원본 KIM", "원본 GFS", "학습 셋"):
    v.out(f"위성 하층 구름 칸 반사도 {k}: {P[k][cloudy].mean():.3f} (위성 {y[cloudy].mean():.3f})")
