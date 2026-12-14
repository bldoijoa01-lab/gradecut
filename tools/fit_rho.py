#!/usr/bin/env python3
"""중간 → 기말 상관(rho)을 실제 (중간 등수, 기말 등수) 쌍으로 구해 cuts.json에 넣을 값을 알려 준다.

입력: CSV (머리글 없이 한 줄에 `중간등수,기말등수`) 또는 --pairs "3:5,10:8,..."
  python3 tools/fit_rho.py --pairs "3:5,10:8,25:30,..." [--n 227] [--apply 2026-2fin-bio]

방법: 등수의 스피어만 상관 r_s → 가우시안 코퓰라 상관 rho = 2·sin(π·r_s/6) (사이트 모델과 같은 상관),
      부트스트랩 1000번으로 90% 범위 → 사이트에 넣을 `rho=[낮은, 가운데, 높은]`.
주의: 잘 본 사람만 말해 주면 편향됨 → 되도록 아무나(전원에서 무작위로) 받은 쌍만 쓸 것.
      쌍이 8개 미만이면 범위가 너무 넓어서 쓰지 말 것(기본 rho 유지).
--apply <기말 문서 id>: 그 문서의 diff.rho를 바꿈 (diff가 없으면 만들지 않고 알려만 줌).
"""
import sys, json, math, random

def spearman(xs, ys):
    def rank(v):
        o = sorted(range(len(v)), key=lambda i: v[i]); r = [0.0] * len(v); i = 0
        while i < len(o):
            j = i
            while j + 1 < len(o) and v[o[j + 1]] == v[o[i]]: j += 1
            for k in range(i, j + 1): r[o[k]] = (i + j) / 2 + 1
            i = j + 1
        return r
    a, b = rank(xs), rank(ys); n = len(a); ma, mb = sum(a) / n, sum(b) / n
    num = sum((x - ma) * (y - mb) for x, y in zip(a, b)); den = math.sqrt(sum((x - ma) ** 2 for x in a) * sum((y - mb) ** 2 for y in b))
    return num / den if den else 0.0

def to_rho(rs): return 2 * math.sin(math.pi * rs / 6)

def fit(pairs, boots=1000, seed=1):
    xs, ys = [p[0] for p in pairs], [p[1] for p in pairs]
    mid = to_rho(spearman(xs, ys)); rnd = random.Random(seed); bs = []
    for _ in range(boots):
        s = [rnd.randrange(len(pairs)) for _ in pairs]
        bs.append(to_rho(spearman([xs[i] for i in s], [ys[i] for i in s])))
    bs.sort()
    return mid, bs[int(boots * 0.05)], bs[int(boots * 0.95)]

def main():
    a = sys.argv[1:]
    if "--pairs" in a: pairs = [tuple(map(float, t.split(":"))) for t in a[a.index("--pairs") + 1].split(",")]
    else:
        path = next((x for x in a if not x.startswith("--") and "." in x), None)
        if not path: sys.exit(__doc__)
        pairs = [tuple(map(float, l.split(","))) for l in open(path) if l.strip()]
    if len(pairs) < 8: sys.exit(f"쌍이 {len(pairs)}개뿐이에요. 8개 이상 모이면 다시 돌리세요.")
    mid, lo, hi = fit(pairs)
    # 사이트는 세 가지 경우를 0.2·0.6·0.2 비중으로 섞음: 범위의 양 끝과 가운데 (0.3~0.97로 제한)
    clip = lambda v: round(min(0.97, max(0.3, v)), 2)
    out = [clip(lo), clip(mid), clip(hi)]
    print(f"쌍 {len(pairs)}개 → rho 가운데 {mid:.2f} (90% 범위 {lo:.2f}~{hi:.2f})\n사이트에 넣을 값: rho={out}")
    if "--apply" in a:
        sid = a[a.index("--apply") + 1]; p = "cuts.json"; d = json.load(open(p, encoding="utf-8"))
        doc = next((x for x in d["subjects"] if x["id"] == sid), None)
        if not doc: sys.exit("그 문서 id를 찾지 못했어요.")
        if "diff" in doc: doc["diff"]["rho"] = out
        else: doc["rho"] = out
        json.dump(d, open(p, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
        print("cuts.json에 반영했어요.")

if __name__ == "__main__": main()
