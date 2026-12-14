#!/usr/bin/env python3
"""학기말 예측 사후 검증(Backtesting) 도구 — 실제 성적표 또는 데모 데이터로 Brier Score · ECE · 석차 90% 적중률 측정.

사용법:
  python tools/backtest.py --demo
  python tools/backtest.py --file actual_results.csv   # subject_id,mid_score,fin_score,actual_rank,actual_grade
"""
import argparse, csv, json, os, subprocess, sys
import numpy as np


NODE_EVAL = r"""
const fs = require('fs');
const SemCore = require('./sem_core.js');
const cuts = JSON.parse(fs.readFileSync('cuts.json', 'utf8'));
const rows = JSON.parse(fs.readFileSync(0, 'utf8'));
const binsOf = d => d && Array.isArray(d.hist) && d.hist.length ? d.hist.map((n, i) => ({ lo: i * 5, n })) : null;
for (const f of cuts.subjects) {
  if ((f.diff || f.perfect) && SemCore.PAIR[f.exam]) {
    const m = cuts.subjects.find(x => x.exam === SemCore.PAIR[f.exam] && x.subject === f.subject);
    if (m) { if (f.diff) m.fdiff = f.diff; if (f.perfect) m.fperfect = parseInt(f.perfect) || 0; }
  }
}
const out = [];
for (const row of rows) {
  const fin = cuts.subjects.find(x => x.id === row.subject_id);
  const mid = fin ? cuts.subjects.find(x => x.exam === SemCore.PAIR[fin.exam] && x.subject === fin.subject) : null;
  if (!mid || !fin) continue;
  const M = SemCore.semModel(mid, binsOf(fin) ? fin : null, { binsOf });
  if (!M) continue;
  const tot = row.mid_score + row.fin_score;
  const gp = SemCore.semProbs(M, tot);
  const rk = SemCore.semRankForScore(M, tot);
  out.push({ ...row, p1: gp[0], gp, lo: rk.lo, mid: rk.mid, hi: rk.hi, N: M.N });
}
console.log(JSON.stringify(out));
"""


def make_demo_rows(cuts_path="cuts.json", seed=2026):
    rng = np.random.default_rng(seed)
    cuts = json.load(open(cuts_path, encoding="utf-8"))
    rows = []
    for sub in ["english", "bio", "physics"]:
        fin = next(x for x in cuts["subjects"] if x["id"] == f"2026-2fin-{sub}")
        mid = next(x for x in cuts["subjects"] if x["id"] == f"2026-2mid-{sub}")
        N = int(mid["n"])
        R = [int(np.floor(q * N + 0.5)) for q in (0.10, 0.34, 0.66, 0.90)]
        z1 = rng.normal(0, 1, N)
        z2 = 0.8 * z1 + 0.6 * rng.normal(0, 1, N)
        mu_m = float(mid.get("avg") or 60)
        dx = float((fin.get("diff") or {}).get("dx") or 0)
        m_sc = np.clip(mu_m + 18 * z1, 0, 100)
        f_sc = np.clip(mu_m + dx + 18 * z2, 0, 100)
        tot = m_sc + f_sc
        order = np.argsort(-tot)
        ranks = np.empty(N, int)
        ranks[order] = np.arange(1, N + 1)
        for i in range(N):
            gr = 1 + sum(ranks[i] > r for r in R)
            rows.append(dict(
                subject_id=fin["id"],
                mid_score=round(float(m_sc[i]), 1),
                fin_score=round(float(f_sc[i]), 1),
                actual_rank=int(ranks[i]),
                actual_grade=int(gr),
            ))
    return rows


def evaluate(preds):
    n = len(preds)
    if not n:
        print("평가할 데이터가 없습니다.")
        return
    brier1 = np.mean([(p["p1"] - (1.0 if p["actual_grade"] == 1 else 0.0)) ** 2 for p in preds])
    brier5 = np.mean([
        sum((p["gp"][g] - (1.0 if p["actual_grade"] == g + 1 else 0.0)) ** 2 for g in range(5))
        for p in preds
    ])
    cov = np.mean([1.0 if p["lo"] <= p["actual_rank"] <= p["hi"] else 0.0 for p in preds])
    mae = np.mean([abs(p["mid"] - p["actual_rank"]) for p in preds])

    # 10-bin ECE for Grade 1 probability
    ece = 0.0
    for b in range(10):
        lo, hi = b / 10, (b + 1) / 10
        grp = [p for p in preds if (lo <= p["p1"] < hi) or (b == 9 and p["p1"] == 1.0)]
        if grp:
            acc = np.mean([1.0 if p["actual_grade"] == 1 else 0.0 for p in grp])
            conf = np.mean([p["p1"] for p in grp])
            ece += (len(grp) / n) * abs(acc - conf)

    print(f"Backtest ({n}건):")
    print(f"  1등급 Brier Score : {brier1:.4f}")
    print(f"  5등급 Brier Score : {brier5:.4f}")
    print(f"  1등급 ECE         : {ece:.4f}")
    print(f"  석차 90% 적중률   : {cov * 100:.1f}%")
    print(f"  석차 MAE          : {mae:.2f}등")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", help="CSV or JSON file with actual results")
    ap.add_argument("--demo", action="store_true", help="Run synthetic backtest demo")
    args = ap.parse_args()
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    os.chdir(root)
    if args.demo:
        rows = make_demo_rows("cuts.json")
    elif args.file:
        if args.file.endswith(".json"):
            rows = json.load(open(args.file, encoding="utf-8"))
        else:
            with open(args.file, encoding="utf-8") as f:
                rows = [
                    dict(
                        subject_id=r["subject_id"],
                        mid_score=float(r["mid_score"]),
                        fin_score=float(r["fin_score"]),
                        actual_rank=int(r["actual_rank"]),
                        actual_grade=int(r["actual_grade"]),
                    )
                    for r in csv.DictReader(f)
                ]
    else:
        ap.print_help()
        sys.exit(1)

    res = subprocess.check_output(
        ["node", "-e", NODE_EVAL],
        input=json.dumps(rows).encode("utf-8"),
    )
    preds = json.loads(res.decode("utf-8"))
    evaluate(preds)


if __name__ == "__main__":
    main()
