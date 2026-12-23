"""cloud_blend.py 의 보정 학습. verify_day_night.py 가 모아 둔 vct/ 자료(GK2A 낮 구름 두께)로 models/cloud_blend.json 을 만든다."""
import datetime as dt
import json
from pathlib import Path
import sys

import numpy as np
from sklearn.ensemble import HistGradientBoostingRegressor

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]
import cloud_blend as b  # noqa: E402
import verify_day_night as n  # noqa: E402

v, out = n.v, n.out
cut = n.cut


def small():
    return HistGradientBoostingRegressor(max_iter=60, learning_rate=.1, max_leaf_nodes=12, min_samples_leaf=300, l2_regularization=5, random_state=0)


def export(est):
    trees = []
    for (p,) in est._predictors:
        q = p.nodes
        leaf = q["is_leaf"].astype(bool)
        trees.append(dict(f=np.where(leaf, -1, q["feature_idx"]).astype(int).tolist(), t=[0 if e else float(f"{x:.12g}") for x, e in zip(q["num_threshold"], leaf)],
                          l=q["left"].astype(int).tolist(), r=q["right"].astype(int).tolist(), v=[round(float(x), 6) if e else 0 for x, e in zip(q["value"], leaf)]))
    return dict(base=round(float(np.ravel(est._baseline_prediction)[0]), 6), trees=trees)


def main():
    runs = [r for rs, _ in v.SEASONS.values() for r in rs]
    fold, k = {}, 0
    for rs, _ in v.SEASONS.values():
        for part in np.array_split(np.arange(len(rs)), 4 if len(rs) > 10 else 3):
            for i in part:
                fold[rs[i]] = k
            k += 1
    X, Y, F = {"KIML": [], "GFS": []}, [], []
    for rs, days in v.SEASONS.values():
        for r in rs:
            for s in days:
                d = {m: n.load(m, r, s) for m in ("SAT", "KIML", "GFS")}
                if any(q is None for q in d.values()):
                    continue
                for m in X:                       # 학습·검증 때와 같이 가장자리 칸을 뺀 뒤 평활
                    X[m].append(b.features(cut(d[m]["A1"]), cut(d[m]["max"])).reshape(-1, 5))
                Y.append(np.where(cut(d["SAT"]["known"]) > .7, cut(d["SAT"]["A"]), np.nan).ravel())
                F.append(np.full(Y[-1].size, fold[r]))
    X, y, f = {m: np.concatenate(q) for m, q in X.items()}, np.concatenate(Y), np.concatenate(F)
    ok = np.isfinite(y) & np.isfinite(X["KIML"]).all(1) & np.isfinite(X["GFS"]).all(1)
    y, f = y[ok], f[ok]
    Z = {"both": np.concatenate([X["KIML"], X["GFS"]], 1)[ok], "gfs": X["GFS"][ok]}
    res, score = {}, {}
    for name, z in Z.items():
        cv = {}
        for t, make in (("작은 모형", small), ("검증 때 모형", n.gb)):
            p = np.full(len(y), np.nan)
            for q in np.unique(f):
                p[f == q] = np.clip(make().fit(z[f != q], y[f != q]).predict(z[f == q]), 0, 1)
            cv[t] = (float(np.sqrt(np.mean((p - y) ** 2))), float(np.corrcoef(p, y)[0, 1]))
        est = small().fit(z, y)
        m = json.loads(json.dumps(export(est)))
        gap = float(np.abs(b.predict(m, z) - np.clip(est.predict(z), 0, .95)).max())
        out(name, "칸", len(y), "교차검증 오차·상관", {t: tuple(round(x, 4) for x in q) for t, q in cv.items()}, "저장한 식과의 최대 차이", f"{gap:.1e}")
        assert gap < 5e-3, "저장한 식이 학습 결과와 다르다"
        assert cv["작은 모형"][0] < cv["검증 때 모형"][0] + .002, "작은 모형이 나쁘다"
        res[name], score[name] = m, dict(rmse=round(cv["작은 모형"][0], 4), r=round(cv["작은 모형"][1], 3))
    raw = {m: float(np.sqrt(np.mean((X[m][ok][:, 0] - y) ** 2))) for m in X}
    b.MODEL_FILE.parent.mkdir(exist_ok=True)
    b.MODEL_FILE.write_text(json.dumps(dict(made=dt.date.today().isoformat(), target="GK2A DCOEW/COT 낮 구름 반사도 0.25°", runs=len(runs), cells=len(y), cv=score,
                                            raw_rmse={m: round(q, 4) for m, q in raw.items()}, models=res), ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    out("저장", b.MODEL_FILE.stat().st_size, "바이트, 원본 오차", raw)
    consistency(res)


def consistency(res):
    """화면용으로 저장한 격자에서 뽑은 입력이, 학습 때 원자료에서 뽑은 입력과 같은지."""
    import concurrent.futures as cf
    import fetch_kim_nc as k
    d, m = b.newest("column", "KIML")
    gd, gm = b.newest("column", "GFS")
    if not m or not gm:
        out("화면용 격자가 없어 입력 비교 생략")
        return
    key, grid = k._auth_key(), b.cg.LocalGrid()
    with cf.ThreadPoolExecutor(3) as ex, cf.ThreadPoolExecutor(8) as fast:
        for s in (6, 27):
            try:
                a = v.kiml(m["run"], s, k, key, grid, ex)
                g = v.gfs(gm["run"], s, fast)
            except Exception as e:                # noqa: BLE001
                out("입력 비교 실패", type(e).__name__, str(e)[:120])
                continue
            x1, x2 = b.features(a["A1"], a["max"]), b.kiml_features(b.read_frame(d, m, s))
            g1, g2 = b.features(g["A1"], g["max"]), b.gfs_features(b.read_frame(gd, gm, s))
            c = lambda q: q[1:-1, 1:-1]
            p1, p2 = (b.predict(res["both"], np.concatenate(q, -1)) for q in ((x1, g1), (x2, g2)))
            out(f"+{s}h 입력 차이(평균 절대값) 국지", np.abs(c(x1 - x2)).mean((0, 1)).round(4).tolist(), "GFS", np.abs(c(g1 - g2)).mean((0, 1)).round(4).tolist(), "예측 차이", round(float(np.abs(c(p1 - p2)).mean()), 4), "최대", round(float(np.abs(c(p1 - p2)).max()), 3))


if __name__ == "__main__":
    main()
