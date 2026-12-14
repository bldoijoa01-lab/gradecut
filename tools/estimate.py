"""
등급컷 아카이브 - 석차/추정 컷 계산기 (불확실성 포함)

방법
1) 과목마다 '알려진 사실'(실제 컷, 점수대 인원, 평균, 응시 인원 등)을 정리한다.
2) 여러 모양의 점수 분포(치우친 정규, 베타, 정규 2개 혼합)에 대해 MCMC로
   그 사실들과 맞는 분포를 수백 개씩 뽑는다 (베이즈 사후분포).
   - 데이터와 크게 안 맞는 모양(최대 로그우도가 최고보다 3 이상 낮음)은 버린다.
3) 뽑힌 분포마다 '가상의 반'을 여러 번 만든다. 알려진 인원 수는 그대로 지키고,
   모르는 부분만 무작위로 채운다.
4) 각 점수에 대해 가상의 반들에서 나온 등수 분포 → 5%/50%/95% 지점 = 90% 범위.
   등수 → 등급(누적 10/34/66/90%, 반올림) 확률도 함께 계산.
5) 컷이 확정되지 않은 등급은 그 등수 자리의 점수 분포로 추정 컷 범위를 낸다.

python3 estimate.py            -> cuts.json에 결과 기록
python3 estimate.py --validate -> 확정 컷을 하나씩 숨기고 맞혀 보는 검증
python3 estimate.py --hist-only -> 분포 그래프(5점 구간 인원)만 갱신
"""
import json, sys, math
import numpy as np
from scipy import special, optimize, stats

RNG = np.random.default_rng(20261019)
Q = [0.10, 0.34, 0.66, 0.90]
FINE = np.linspace(0, 100, 2001)          # CDF 계산용 촘촘한 격자
GRID = np.arange(0, 100.01, 0.5)          # 사이트에 저장하는 점수 격자 (201개)

# ------------------------------------------------------------ 분포 모양들
FAMILIES = {
    # 치우친 정규: xi(위치), omega(폭), alpha(치우침)
    "skewnorm": dict(lo=[0, 5, -12], hi=[130, 70, 12]),
    # 베타: a, b, 하한 lo (상한 100)
    "beta": dict(lo=[0.3, 0.3, 0], hi=[25, 25, 60]),
    # 정규 2개 혼합: w, m1, s1, m2, s2 (m1 > m2)
    "mix2": dict(lo=[0.05, 20, 3, -20, 3], hi=[0.95, 110, 35, 90, 35]),
    # 객관식 전용: '틀린 개수'가 베타이항분포, 점수 = 100 - 틀린 문항 배점 합
    "mcq": dict(lo=[0.1, 0.1], hi=[80, 80]),
    # 객관식 + 두 무리(혼합): w, a1, b1, a2, b2
    "mcq2": dict(lo=[0.05, 0.1, 0.1, 0.1, 0.1], hi=[0.95, 80, 80, 80, 80]),
    # 문항별 배점 + '어려운 문항' 반영: 실력 p~Beta(a,b), 어려운 문항 정답률 = logit(p) - d
    # d는 0.3~1.5로 제한: 1.5면 일반 문항 90% 맞히는 학생이 어려운 문항은 67%, 50%인 학생은 18%
    # (예전엔 5까지 허용 → '거의 아무도 못 맞힘'까지 가능해서 검증에서 크게 틀렸음)
    "irt": dict(lo=[0.1, 0.1, 0.3], hi=[80, 80, 1.5]),
    "irt2": dict(lo=[0.05, 0.1, 0.1, 0.1, 0.1, 0.3], hi=[0.95, 80, 80, 80, 80, 1.5]),
    # 문항별 배점만 반영 (어려운 문항 정보 없음)
    "itm": dict(lo=[0.1, 0.1], hi=[80, 80]),
    "itm2": dict(lo=[0.05, 0.1, 0.1, 0.1, 0.1], hi=[0.95, 80, 80, 80, 80]),
    # 배점–난이도 상관 모형: 고배점 문항일수록 난이도가 높음 (logit(p) - gamma * z_v)
    "itmw": dict(lo=[0.1, 0.1, 0.0], hi=[80, 80, 2.5]),
    "itmw2": dict(lo=[0.05, 0.1, 0.1, 0.1, 0.1, 0.0], hi=[0.95, 80, 80, 80, 80, 2.5]),
}
_IRT = {}   # 미리 계산한 성분(어려운 문항 조합 × 일반 문항 틀린 개수)별 누적분포
_ITMW = {}  # 배점-난이도 상관 모형 캐시


def _irt_setup():
    key = (tuple(CTX["values"]), tuple(CTX.get("hard", [])))
    if _IRT.get("key") == key:
        return _IRT
    vals = np.array(CTX["values"], float)
    hard = [h - 1 for h in CTX.get("hard", [])]
    hv = vals[hard]
    nv = np.delete(vals, hard)
    nN, mN, sN = len(nv), nv.mean(), nv.std()
    subsets = [[j for j in range(len(hv)) if (m >> j) & 1] for m in range(2 ** len(hv))]
    mus, sds, nh = [], [], []
    for sub in subsets:
        Ls = hv[sub].sum() if sub else 0.0
        for k in range(nN + 1):
            mus.append(100 - Ls - k * mN)
            sds.append(max(math.sqrt(k * sN ** 2 * (nN - k) / max(nN - 1, 1)), 0.05))
            nh.append(len(sub))
    mus = np.clip(np.array(mus), 0.1, 99.9)
    sds = np.array(sds)
    PHI = special.ndtr((FINE[None, :] - mus[:, None]) / sds[:, None])
    pg = (np.arange(400) + 0.5) / 400
    _IRT.update(key=key, PHI=PHI, nh=np.array(nh), nH=len(hv), nN=nN, nsub=len(subsets), pg=pg,
                logit=np.log(pg / (1 - pg)),
                kN=np.arange(nN + 1))
    return _IRT


def _irt_weights(pw, d):
    """pw: 실력 격자 가중치(합 1). 반환: 성분별 확률."""
    S = _irt_setup()
    pg, nN, nH = S["pg"], S["nN"], S["nH"]
    q = 1 / (1 + np.exp(-(S["logit"] - d)))                       # 어려운 문항 정답률
    k = S["kN"]
    lbin = (special.gammaln(nN + 1) - special.gammaln(k + 1) - special.gammaln(nN - k + 1))
    PK = np.exp(lbin[None, :] + k[None, :] * np.log1p(-pg)[:, None] + (nN - k)[None, :] * np.log(pg)[:, None])
    W = []
    for m in range(S["nsub"]):
        h = bin(m).count("1")
        Ps = (1 - q) ** h * q ** (nH - h)
        W.append((pw * Ps) @ PK)
    W = np.concatenate(W)
    return W / W.sum()


def _beta_grid(a, b, pg=None):
    if pg is None:
        pg = _irt_setup()["pg"]
    lw = (a - 1) * np.log(pg) + (b - 1) * np.log1p(-pg)
    w = np.exp(lw - lw.max())
    return w / w.sum()


def _itmw_setup():
    key = tuple(CTX["values"])
    if _ITMW.get("key") == key:
        return _ITMW
    vals = np.array(CTX["values"], float)
    z = (vals - vals.mean()) / max(float(vals.std()), 0.1)
    pg60 = (np.arange(60) + 0.5) / 60
    _ITMW.update(key=key, vals=vals, z=z, pg60=pg60, logit60=np.log(pg60 / (1 - pg60)),
                 coarse=np.linspace(0, 100, 201))
    return _ITMW
CTX = {}   # 객관식 과목 정보 (문항 수, 배점 표준편차)


def _bb_pmf(n, a, b):
    k = np.arange(n + 1)
    lp = (special.gammaln(n + 1) - special.gammaln(k + 1) - special.gammaln(n - k + 1)
          + special.betaln(k + a, n - k + b) - special.betaln(a, b))
    p = np.exp(lp - lp.max())
    return p / p.sum()


def _mcq_cdf(pk, x):
    n, sd = CTX["n"], CTX["sd"]
    k = np.arange(n + 1)
    mu = np.clip(100 - k * 100.0 / n, 0.1, 99.9)
    s = np.maximum(sd * np.sqrt(k * (n - k) / max(n - 1, 1)), 0.05)
    return (pk[None, :] * special.ndtr((np.asarray(x, float)[:, None] - mu[None, :]) / s[None, :])).sum(axis=1)


def raw_cdf(fam, th, x):
    x = np.asarray(x, float)
    if fam == "skewnorm":
        xi, om, al = th
        z = (x - xi) / om
        return special.ndtr(z) - 2 * special.owens_t(z, al)
    if fam == "beta":
        a, b, lo = th
        u = np.clip((x - lo) / (100 - lo), 0, 1)
        return special.betainc(a, b, u)
    if fam == "mix2":
        w, m1, s1, m2, s2 = th
        return w * special.ndtr((x - m1) / s1) + (1 - w) * special.ndtr((x - m2) / s2)
    if fam == "mcq":
        return _mcq_cdf(_bb_pmf(CTX["n"], th[0], th[1]), x)
    if fam == "mcq2":
        w, a1, b1, a2, b2 = th
        return _mcq_cdf(w * _bb_pmf(CTX["n"], a1, b1) + (1 - w) * _bb_pmf(CTX["n"], a2, b2), x)
    if fam in ("irt", "irt2", "itm", "itm2"):
        assert x is FINE
        if fam in ("irt", "itm"):
            pw = _beta_grid(th[0], th[1]); d = th[2] if fam == "irt" else 0.0
        else:
            w, a1, b1, a2, b2 = th[:5]
            d = th[5] if fam == "irt2" else 0.0
            pw = w * _beta_grid(a1, b1) + (1 - w) * _beta_grid(a2, b2)
        return _irt_weights(pw, d) @ _irt_setup()["PHI"]
    if fam in ("itmw", "itmw2"):
        S = _itmw_setup()
        pg = S["pg60"]
        if fam == "itmw":
            pw = _beta_grid(th[0], th[1], pg); gamma = th[2]
        else:
            w, a1, b1, a2, b2, gamma = th
            pw = w * _beta_grid(a1, b1, pg) + (1 - w) * _beta_grid(a2, b2, pg)
        p_mat = special.expit(S["logit60"][:, None] - gamma * S["z"][None, :])
        mu = p_mat @ S["vals"]
        sd = np.maximum(np.sqrt((p_mat * (1 - p_mat)) @ (S["vals"] ** 2)), 0.5)
        cdf_coarse = pw @ special.ndtr((S["coarse"][None, :] - mu[:, None]) / sd[:, None])
        return np.interp(x, S["coarse"], cdf_coarse)
    raise ValueError(fam)


class Model:
    """0~100점으로 잘린(truncated) 분포. top(x) = x점 이상 비율."""

    def __init__(self, fam, th):
        self.fam, self.th = fam, np.asarray(th, float)
        F = raw_cdf(fam, th, FINE)
        F = np.maximum.accumulate(np.nan_to_num(F, nan=0.0))
        z = F[-1] - F[0]
        self.ok = bool(z > 1e-6)
        self.cdf = (F - F[0]) / z if self.ok else F
        if self.ok:
            pdf = np.diff(self.cdf)
            mids = (FINE[1:] + FINE[:-1]) / 2
            self.mean = float(np.sum(pdf * mids))
            self.sd = float(math.sqrt(max(np.sum(pdf * mids ** 2) - self.mean ** 2, 1e-9)))
            self.dens = pdf / (FINE[1] - FINE[0])
            self.mids = mids

    def F(self, x):                       # 잘린 분포의 누적확률 P(S < x)
        return np.interp(x, FINE, self.cdf)

    def mass(self, lo, hi):
        return np.maximum(self.F(hi) - self.F(lo), 0.0)

    def inv(self, p):                     # 누적확률 → 점수
        return np.interp(p, self.cdf, FINE)

    def top_quantile(self, q):            # 위에서 q 비율 지점의 점수
        return float(self.inv(1 - q))

    def shape_dens(self):
        """봉우리 판단용 밀도. 문항 배점 모형은 점수가 띄엄띄엄(약 4점 간격)이라
        그대로 두면 점수마다 뾰족한 봉우리가 생김 → 2.5점 폭으로 부드럽게 편 뒤 판단."""
        if self.fam in ("mcq", "mcq2", "irt", "irt2", "itm", "itm2", "itmw", "itmw2"):
            k = np.exp(-0.5 * (np.arange(-150, 151) * (FINE[1] - FINE[0]) / 2.5) ** 2)
            return np.convolve(self.dens, k / k.sum(), mode="same")
        return np.convolve(self.dens, np.ones(9) / 9, mode="same")

    def peaks_in(self, ranges):
        """밀도 봉우리가 각 점수 구간 안에 하나씩 있는지 (예: 30~40, 70~80)."""
        d = self.shape_dens()
        idx = np.where((d[1:-1] >= d[:-2]) & (d[1:-1] > d[2:]) & (d[1:-1] > 1e-4))[0] + 1
        xs = self.mids[idx]
        return all(((xs >= a) & (xs <= b)).any() for a, b in ranges)

    def bimodal(self):
        """가운데 봉우리 두 개(사이 골짜기가 낮은 봉우리의 75% 이하)가 있는지.
        분포 끝에 몰린 것(100점 근처 쏠림, 베타 하한의 뾰족한 끝)은 봉우리로 안 침 —
        예전엔 이것도 봉우리로 쳐서 화학이 'U자 + 한 봉우리'로 나왔음."""
        d = self.shape_dens()
        x = self.mids
        sup = x[d > 1e-4]
        if not len(sup):
            return False
        lo_edge, hi_edge = sup[0] + 4, min(sup[-1], 100) - 4
        idx = np.where((d[1:-1] >= d[:-2]) & (d[1:-1] > d[2:]) & (d[1:-1] > 1e-4))[0] + 1
        peaks = [i for i in idx if lo_edge < x[i] < hi_edge]
        if len(peaks) < 2:
            return False
        best = None
        for a in range(len(peaks)):
            for b in range(a + 1, len(peaks)):
                i, j = peaks[a], peaks[b]
                if abs(self.mids[j] - self.mids[i]) < 15:
                    continue
                valley = d[i:j + 1].min()
                ratio = valley / min(d[i], d[j])
                best = ratio if best is None else min(best, ratio)
        return best is not None and best <= 0.75


# ------------------------------------------------------------ 사실 → 구간(piece)
def rk(q, N):
    return int(math.floor(q * N + 0.5))


def realize_spec(spec, rng, fixed=False):
    """한 '가상 세계'에서 쓸 사실값 확정 (응시 인원, 애매한 컷 점수/인원 등)."""
    N = spec["N"] if isinstance(spec["N"], int) else (spec["N"][2] if fixed else int(rng.integers(spec["N"][0], spec["N"][1] + 1)))
    anchors = []
    for a in spec.get("cuts", []):          # 실제 컷: (점수 또는 [lo,hi], q)
        s = a[0]
        if isinstance(s, list):
            s = (s[0] + s[1]) / 2 if fixed else float(rng.uniform(s[0], s[1]))
        anchors.append((float(s), rk(a[1], N)))
    for a in spec.get("counts", []):        # 인원: (점수, 그 점수 이상 인원 또는 [lo,hi])
        c = a[1]
        if isinstance(c, list):
            c = int(round((c[0] + c[1]) / 2)) if fixed else int(rng.integers(c[0], c[1] + 1))
        if c == "N":
            c = N
        anchors.append((float(a[0]), int(c)))
    # 성적표 석차 (점수 s, 석차 r, 동석차 수 t) = 사실 두 개:
    #   s점 이상 = 나보다 높은 r-1명 + 같은 점수 t명,  '바로 다음으로 나올 수 있는 점수' 이상 = 나보다 높은 r-1명
    # (점수는 문항 배점 합으로만 나오므로 s와 그 다음 점수 사이엔 s점인 사람만 있음)
    for a in spec.get("ranks", []):
        s, r, t = float(a[0]), int(a[1]), int(a[2])
        nx = next_score(spec, s)
        if nx is None:      # 나올 수 있는 점수를 모르는 과목: s점이 r등이 되게 'r명 이상'만 (동점은 따로 못 셈)
            anchors.append((s, r))
            continue
        anchors.append((s, r + t - 1))
        anchors.append((nx, r - 1))
    # 같은 점수의 사실이 여러 번 나오면 하나로 (서로 다르면 사실끼리 모순 → 데이터를 다시 확인할 것)
    merged = {}
    for sc, c in anchors:
        k = round(sc, 4)
        if k in merged and merged[k] != c:
            raise ValueError(f"사실끼리 모순: {sc}점 이상 인원이 {merged[k]}명이기도 하고 {c}명이기도 함")
        merged[k] = c
    return N, sorted(merged.items(), key=lambda t: -t[0])


def build_pieces(spec, N, anchors):
    """점수축을 구간으로 나눔. 각 구간은 인원 고정(fixed) 또는 그룹(합계만 앎)."""
    bounds = [100.0001] + [s for s, _ in anchors] + [0.0]
    counts = [0] + [c for _, c in anchors] + [N]
    pieces, groups = [], []
    for j in range(len(bounds) - 1):
        hi, lo = bounds[j], bounds[j + 1]
        if hi <= lo:
            continue
        seg_n = counts[j + 1] - counts[j]
        if seg_n < 0:
            raise ValueError(f"inconsistent anchors {anchors}")
        bands = [b for b in spec.get("bands", []) if b[0] >= lo - 1e-9 and b[1] <= hi + 1e-9]
        cuts = sorted({lo, hi} | {b[0] for b in bands} | {b[1] for b in bands} |
                      {s for s in spec.get("splits", []) if lo < s < hi}, reverse=True)
        sub = [(cuts[i + 1], cuts[i]) for i in range(len(cuts) - 1) if cuts[i] - cuts[i + 1] > 1e-9]
        band_n = sum(b[2] for b in bands)
        left = [p for p in sub if not any(abs(p[0] - b[0]) < 1e-9 and abs(p[1] - b[1]) < 1e-9 for b in bands)]
        if len(sub) == 1 and not bands:
            pieces.append(dict(lo=lo, hi=hi, n=seg_n, g=None))
            continue
        gid = None
        if left:
            if seg_n - band_n < 0:
                raise ValueError("bands exceed segment")
            if len(left) == 1:
                pass
            else:
                gid = len(groups)
                groups.append(dict(total=seg_n - band_n, idx=[]))
        for p in sub:
            b = next((b for b in bands if abs(p[0] - b[0]) < 1e-9 and abs(p[1] - b[1]) < 1e-9), None)
            if b is not None:
                pieces.append(dict(lo=p[0], hi=p[1], n=b[2], g=None))
            elif gid is None:
                pieces.append(dict(lo=p[0], hi=p[1], n=seg_n - band_n, g=None))
            else:
                groups[gid]["idx"].append(len(pieces))
                pieces.append(dict(lo=p[0], hi=p[1], n=None, g=gid))
    return pieces, groups


# ------------------------------------------------------------ 우도 & 사전분포
def logprior(fam, th):
    """약한 정보성 사전분포: 극단적인 꼬리/U자/좁은 봉우리 과적합 억제."""
    if fam == "skewnorm":
        _, om, al = th
        return -0.5 * ((math.log(om) - math.log(18.0)) / 0.7) ** 2 - math.log(om) - 0.5 * (al / 4.0) ** 2
    if fam == "beta":
        a, b, lo = th
        return (-0.5 * ((math.log(a) - math.log(2.0)) / 1.0) ** 2 - math.log(a)
                - 0.5 * ((math.log(b) - math.log(2.0)) / 1.0) ** 2 - math.log(b)
                - 0.5 * (lo / 25.0) ** 2)
    if fam == "mix2":
        w, _, s1, _, s2 = th
        return (math.log(w) + math.log(1 - w)
                - 0.5 * ((math.log(s1) - math.log(12.0)) / 0.6) ** 2 - math.log(s1)
                - 0.5 * ((math.log(s2) - math.log(12.0)) / 0.6) ** 2 - math.log(s2))
    if fam in ("mcq", "itm", "irt", "itmw"):
        lp = (-0.5 * ((math.log(th[0]) - math.log(3.0)) / 1.2) ** 2 - math.log(th[0])
              - 0.5 * ((math.log(th[1]) - math.log(3.0)) / 1.2) ** 2 - math.log(th[1]))
        return lp - 0.5 * (th[2] / 1.2) ** 2 if fam == "itmw" else lp
    if fam in ("mcq2", "itm2", "irt2", "itmw2"):
        lp = math.log(th[0]) + math.log(1 - th[0])
        for x in th[1:5]:
            lp += -0.5 * ((math.log(x) - math.log(3.0)) / 1.2) ** 2 - math.log(x)
        return lp - 0.5 * (th[5] / 1.2) ** 2 if fam == "itmw2" else lp
    return 0.0


def logprior_eb(spec, m):
    """학교·학년 전체 경험적 베이즈 사전분포: 정보가 희소한 과목(컷/석차 <= 1)에 전형적 표준편차(21±6점) 수축."""
    if len(spec.get("cuts", [])) <= 1 and len(spec.get("ranks", [])) <= 1:
        return -0.5 * ((m.sd - 21.0) / 6.0) ** 2
    return 0.0


def loglik(spec, fam, th, N, anchors, pieces, groups):
    lo, hi = FAMILIES[fam]["lo"], FAMILIES[fam]["hi"]
    if any(t < a or t > b for t, a, b in zip(th, lo, hi)):
        return -np.inf
    if fam == "mix2" and th[1] <= th[3]:
        return -np.inf
    if fam in ("mcq2", "irt2", "itm2", "itmw2") and th[1] / (th[1] + th[2]) >= th[3] / (th[3] + th[4]):
        return -np.inf
    m = Model(fam, th)
    if not m.ok:
        return -np.inf
    if spec.get("bimodal") and not m.bimodal():
        return -np.inf
    if spec.get("peaks") and not m.peaks_in(spec["peaks"]):
        return -np.inf
    L = 0.0
    for p in pieces:                                      # 고정 인원 구간
        if p["g"] is None and p["n"]:
            L += p["n"] * math.log(max(float(m.mass(p["lo"], p["hi"])), 1e-300))
    for g in groups:                                      # 합계만 아는 그룹
        if g["total"]:
            pm = sum(float(m.mass(pieces[i]["lo"], pieces[i]["hi"])) for i in g["idx"])
            L += g["total"] * math.log(max(pm, 1e-300))
    if "mean" in spec:                                    # 평균
        se = m.sd / math.sqrt(N)
        L += -0.5 * ((m.mean - spec["mean"]) / se) ** 2 - math.log(se)
    for q, v, sd in spec.get("soft", []):                 # 애매한 컷 (예: '48?')
        L += -0.5 * ((m.top_quantile(q) - v) / sd) ** 2
    for c in spec.get("cond_min", []):                    # 예: 80점대 11명 중 85점 이상 ≥ 6
        a, b, tot, k = c
        p_in = float(m.mass(a, b)) / max(float(m.mass(c_lo(spec, a), b)), 1e-300)
        L += math.log(max(1 - _binom_cdf(k - 1, tot, p_in), 1e-300))
    for a, b, slo, shi, q, above in spec.get("cond_max", []):   # 예: 2컷 ≤ 60점
        k = rk(q, N) - 1 - above
        n_seg = next(g["total"] for g in groups if any(abs(pieces[i]["lo"] - a) < 1e-9 for i in g["idx"]))
        p_in = float(m.mass(a, b)) / max(float(m.mass(slo, shi)), 1e-300)
        L += math.log(max(_binom_cdf(k, n_seg, p_in), 1e-300))
    for alo, ahi, blo, bhi in spec.get("cond_cmp", []):   # 예: 90점대 인원 > 80점대 인원
        L += math.log(max(_cmp_prob(m, alo, ahi, blo, bhi, pieces, groups), 1e-300))
    return L + logprior(fam, th) + logprior_eb(spec, m)


def c_lo(spec, a):
    return spec["cond_seg_lo"]


def _binom_cdf(k, n, p):
    if k < 0:
        return 0.0
    return float(special.bdtr(k, n, min(max(p, 0.0), 1.0)))


def _cmp_parts(lo, hi, pieces):
    """[lo, hi) 안에 완전히 들어가는 구간들: 고정 인원 합, 그룹(합계만 앎) 구간 번호."""
    fixed, idx = 0, []
    for i, p in enumerate(pieces):
        if p["lo"] >= lo - 1e-9 and p["hi"] <= hi + 1e-9:
            if p["g"] is None:
                fixed += p["n"]
            else:
                idx.append(i)
    return fixed, idx


def _cmp_prob(m, alo, ahi, blo, bhi, pieces, groups):
    """P( [alo,ahi) 인원 > [blo,bhi) 인원 ). 모르는 인원은 그룹 안에서 다항분포로 나뉨.
    두 쪽이 같은 그룹이면 다항분포, 다른 그룹이면 서로 독립인 이항분포로 계산."""
    FA, ia = _cmp_parts(alo, ahi, pieces)
    FB, ib = _cmp_parts(blo, bhi, pieces)
    ga = {pieces[i]["g"] for i in ia}
    gb = {pieces[i]["g"] for i in ib}
    if not ga and not gb:
        return 1.0 if FA > FB else 0.0
    mass = lambda ids: sum(float(m.mass(pieces[i]["lo"], pieces[i]["hi"])) for i in ids)
    if len(ga) > 1 or len(gb) > 1:
        # 한쪽이 여러 그룹에 걸치면(점수별 석차를 넣어 구간이 갈라진 경우) 정규 근사:
        # 인원 차이 D = FA-FB + Σ(그룹별 다항분포 몫의 차)의 평균·분산으로 P(D >= 1)
        mu, var = FA - FB, 0.0
        for g in ga | gb:
            gr = groups[g]; tot = max(mass(gr["idx"]), 1e-300)
            pa = min(mass([i for i in ia if pieces[i]["g"] == g]) / tot, 1.0)
            pb = min(mass([i for i in ib if pieces[i]["g"] == g]) / tot, 1.0)
            mu += gr["total"] * (pa - pb)
            var += gr["total"] * (pa + pb - (pa - pb) ** 2)
        if var < 1e-9:
            return 1.0 if mu > 0.5 else 0.0
        return float(stats.norm.cdf((mu - 0.5) / math.sqrt(var)))

    def part(ids, gset):
        if not gset:
            return 0, 0.0
        g = groups[next(iter(gset))]
        return g["total"], min(mass(ids) / max(mass(g["idx"]), 1e-300), 1.0)

    if ga and ga == gb:
        n, pA = part(ia, ga)
        _, pB = part(ib, gb)
        x = np.arange(n + 1)
        px = stats.binom.pmf(x, n, pA)
        q = min(pB / max(1 - pA, 1e-12), 1.0)
        # FA + X > FB + Y  ⇔  Y <= FA + X - FB - 1,  Y | X ~ Bin(n - X, q)
        return float(np.sum(px * stats.binom.cdf(FA + x - FB - 1, n - x, q)))
    nA, pA = part(ia, ga)
    nB, pB = part(ib, gb)
    x = np.arange(nA + 1)
    px = stats.binom.pmf(x, nA, pA)
    return float(np.sum(px * stats.binom.cdf(FA + x - FB - 1, nB, pB)))


# ------------------------------------------------------------ MCMC
def gelman_rubin(chains_arr):
    """다중 체인 수렴 진단 R-hat (최대값). 1.05 이하이면 잘 수렴."""
    m, n, _ = chains_arr.shape
    if m < 2 or n < 4:
        return 1.0
    means = chains_arr.mean(axis=1)
    W = chains_arr.var(axis=1, ddof=1).mean(axis=0)
    B = n * means.var(axis=0, ddof=1)
    var_hat = ((n - 1) / n) * W + (1 / n) * B
    rhat = np.sqrt(np.where(W > 1e-12, var_hat / W, 1.0))
    return float(np.max(rhat))


def eff_sample_size(chains_arr):
    """체인별 자기상관 기반 유효 표본 크기(ESS) 최소값."""
    m, n, d = chains_arr.shape
    if m < 1 or n < 10:
        return float(m * n)
    ess_min = float(m * n)
    for j in range(d):
        s_list = []
        for c in range(m):
            x = chains_arr[c, :, j] - chains_arr[c, :, j].mean()
            v = float(np.dot(x, x))
            if v < 1e-12:
                continue
            ac = np.correlate(x, x, mode="full")[n - 1:] / v
            tau = 1.0
            for k in range(1, min(len(ac), n // 2)):
                if ac[k] <= 0:
                    break
                tau += 2.0 * float(ac[k])
            s_list.append(n / max(tau, 1.0))
        if s_list:
            ess_min = min(ess_min, sum(s_list))
    return ess_min


def run_family(spec, fam, n_keep=300, iters=6000, chains=6, quiet=False):
    N, anchors = realize_spec(spec, RNG, fixed=True)
    pieces, groups = build_pieces(spec, N, anchors)
    lo, hi = np.array(FAMILIES[fam]["lo"], float), np.array(FAMILIES[fam]["hi"], float)
    f = lambda th: loglik(spec, fam, th, N, anchors, pieces, groups)
    # 시작점: 사전분포에서 무작위로 뽑아 국소 최적화
    starts = []
    tries = 0
    while tries < 60 or (len(starts) < 12 and tries < 900):   # 조건이 까다로우면 시작점을 더 뽑음
        tries += 1
        th = lo + RNG.random(len(lo)) * (hi - lo)
        if fam == "mix2" and th[1] <= th[3]:
            th[1], th[3] = th[3] + 1, th[1]
        if fam == "mix2" and spec.get("peaks"):          # 봉우리 위치 근처에서 시작
            (a1, b1), (a2, b2) = sorted(spec["peaks"], reverse=True)
            th[1], th[3] = RNG.uniform(a1, b1), RNG.uniform(a2, b2)
            th[2], th[4] = RNG.uniform(3, 12), RNG.uniform(3, 12)
        if fam in ("itm2", "irt2", "itmw2") and spec.get("peaks"):   # 두 무리의 실력(정답률)을 봉우리 근처로
            (a2, b2), (a1, b1) = sorted(spec["peaks"], reverse=True)   # 1번 무리 = 낮은 쪽
            m1, m2 = RNG.uniform(a1, b1 + 8) / 100, RNG.uniform(a2, b2 + 8) / 100
            k1, k2 = RNG.uniform(8, 60), RNG.uniform(8, 60)
            th[1], th[2], th[3], th[4] = m1 * k1, (1 - m1) * k1, m2 * k2, (1 - m2) * k2
        if fam in ("mcq2", "irt2", "itm2", "itmw2") and th[1] / (th[1] + th[2]) >= th[3] / (th[3] + th[4]):
            th[1:3], th[3:5] = th[3:5].copy(), th[1:3].copy()
        v = f(th)
        if np.isfinite(v):
            starts.append((v, th))
    if not starts:
        return None
    starts.sort(key=lambda t: -t[0])
    opts = []
    for v, th in starts[:12]:
        def negf(t):
            v = f(t)
            return -v if np.isfinite(v) else 1e12
        r = optimize.minimize(negf, th, method="Nelder-Mead",
                              options=dict(maxiter=3000, xatol=1e-4, fatol=1e-6))
        if np.isfinite(-r.fun) and r.fun < 1e11:
            opts.append((-r.fun, r.x))
    if not opts:
        return None
    opts.sort(key=lambda t: -t[0])
    best = opts[0][0]
    d = len(lo)
    fcs, ths, curs, covs, hists = [], [], [], [], []
    for c in range(chains):
        if c == 0:
            fc = f
        else:
            Nc, anc_c = realize_spec(spec, RNG, fixed=False)
            pc_c, gr_c = build_pieces(spec, Nc, anc_c)
            fc = lambda th, Nc=Nc, anc_c=anc_c, pc_c=pc_c, gr_c=gr_c: loglik(spec, fam, th, Nc, anc_c, pc_c, gr_c)
        th0 = opts[c % len(opts)][1].copy()
        cur0 = fc(th0)
        if not np.isfinite(cur0):
            cur0 = f(th0)
            fc = f
        fcs.append(fc); ths.append(th0); curs.append(cur0)
        covs.append(np.diag(((hi - lo) * 0.01) ** 2))
        hists.append([])
    chain_samples = [[] for _ in range(chains)]
    lls = []
    acc = 0
    gamma_de = 2.38 / math.sqrt(2 * d)
    for it in range(iters):
        if it >= 300 and it % 200 == 0 and it <= iters // 2:
            for c in range(chains):
                H = np.array(hists[c][-1500:])
                covs[c] = (2.38 ** 2 / d) * np.cov(H.T) + np.diag(((hi - lo) * 1e-4) ** 2)
        for c in range(chains):
            if chains >= 3 and it >= 100 and RNG.random() < 0.35:
                others = [j for j in range(chains) if j != c]
                r1, r2 = RNG.choice(others, size=2, replace=False)
                g = 1.0 if (it % 10 == 0) else gamma_de
                prop = ths[c] + g * (ths[r1] - ths[r2]) + RNG.normal(0.0, (hi - lo) * 1e-4)
            else:
                prop = RNG.multivariate_normal(ths[c], covs[c])
            v = fcs[c](prop)
            if np.isfinite(v) and math.log(RNG.random()) < v - curs[c]:
                ths[c], curs[c] = prop, v
                acc += 1
            hists[c].append(ths[c].copy())
            if it >= iters // 2 and (it - iters // 2) % 20 == 0:
                chain_samples[c].append(ths[c].copy()); lls.append(curs[c])
                best = max(best, curs[c])
    ch_arr = np.array(chain_samples)
    rhat = gelman_rubin(ch_arr)
    ess = eff_sample_size(ch_arr)
    samples = ch_arr.reshape(-1, d)
    lls = np.array(lls)
    if not quiet:
        print(f"    {fam:9s} maxLL={best:9.2f}  accept~{acc/(iters*chains):.2f}  Rhat={rhat:.2f}  ESS={ess:.0f}  pool={len(samples)}")
    return dict(fam=fam, best=best, th=samples, ll=lls, rhat=rhat, ess=ess)


def _set_ctx(spec):
    CTX.clear(); CTX.update(spec.get("mcq", {}))
    if "values" not in CTX:
        gv = grid_values(spec)
        if gv:
            CTX["values"] = gv


def posterior(spec, quiet=False, iters=6000):
    _set_ctx(spec)
    fams = spec.get("families", ["skewnorm", "beta", "mix2"])
    res = [r for r in (run_family(spec, f, iters=iters, quiet=quiet) for f in fams) if r is not None]
    N_spec = spec["N"] if isinstance(spec["N"], int) else spec["N"][2]
    scores = [r["best"] - 0.5 * len(FAMILIES[r["fam"]]["lo"]) * math.log(N_spec) for r in res]
    m_sc = max(scores)
    ws = [math.exp(s - m_sc) for s in scores]
    sw = sum(ws)
    ws = [w / sw for w in ws]
    kept = [(r, w) for r, w in zip(res, ws) if w >= 0.01]
    sw = sum(w for _, w in kept)
    kept = [(r, w / sw) for r, w in kept]
    n_total = 300 * len(kept)
    members = []
    for r, w in kept:
        n_f = max(10, round(n_total * w))
        idx = RNG.choice(len(r["th"]), size=n_f, replace=n_f > len(r["th"]))
        for th in r["th"][idx]:
            members.append((r["fam"], th))
    if not quiet:
        print("    kept families:", [(r["fam"], round(w, 3)) for r, w in kept])
    return members, [r["fam"] for r, _ in kept]


# ------------------------------------------------------------ 가상의 반 시뮬레이션
def allocate(rng, total, probs, D, cond=None, plus=None):
    """total명을 확률 probs로 나눔 (D번). plus=j면 그 구간에 본인 1명 추가."""
    probs = np.asarray(probs, float)
    probs = probs / probs.sum() if probs.sum() > 0 else np.ones_like(probs) / len(probs)
    out = rng.multinomial(total, probs, size=D)
    if plus is not None:
        out[:, plus] += 1
    if cond:
        for _ in range(200):
            bad = ~cond(out)
            if not bad.any():
                break
            redo = rng.multinomial(total, probs, size=int(bad.sum()))
            if plus is not None:
                redo[:, plus] += 1
            out[bad] = redo
    return out


def grid_values(spec):
    """그 과목에서 나올 수 있는 점수를 만드는 문항 배점 (모르면 None)."""
    if spec.get("no_items"):
        return None
    return spec.get("items") or (spec.get("discrete") or {}).get("values") or (spec.get("mcq") or {}).get("values")


def disc_of(spec):
    """석차를 '실제로 나올 수 있는 점수' 기준(동점은 같은 등수)으로 셀 때의 설정. 문항 배점을 알면 늘 이 방식."""
    if spec.get("discrete"):
        return spec["discrete"]
    v = grid_values(spec)
    return dict(values=v, top=99.5) if v else None


_ACH = {}


def next_score(spec, s):
    """s점 바로 다음으로 나올 수 있는 점수 (100점이면 만점자 경계 top). 문항 배점을 모르거나 s가 최고점이면 None."""
    d = disc_of(spec)
    if not d:
        return None
    key = tuple(d["values"])
    if key not in _ACH:
        _ACH[key] = achievable_scores(d["values"])
    A = _ACH[key]
    i = int(np.searchsorted(A, s + 1e-6, side="right"))
    if i >= len(A):
        return None
    nx = float(A[i])
    return float(d["top"]) if nx >= 100 - 1e-9 else nx


def achievable_scores(values):
    """문항 배점(0.1점 단위)으로 실제로 나올 수 있는 모든 점수 (오름차순)."""
    vs = [int(round(v * 10)) for v in values]
    reach = np.zeros(sum(vs) + 1, bool)
    reach[0] = True
    for v in vs:
        prev = reach.copy()
        reach[v:] |= prev[:-v]
    return np.round(np.sort(1000 - np.nonzero(reach)[0]) / 10.0, 1)


def xgrid(spec):
    N, anchors = realize_spec(spec, RNG, fixed=True)
    pts = set(np.round(GRID, 2).tolist())
    edges = [a[0] for a in anchors] + [b[0] for b in spec.get("bands", [])] + [b[1] for b in spec.get("bands", [])]
    for c in spec.get("cuts", []):
        if isinstance(c[0], list):
            edges += [c[0][0], c[0][1]]
    for e in edges:
        if 0 < e < 100:
            pts.add(round(e, 2)); pts.add(round(e - 0.05, 2))
    if disc_of(spec):                           # 상위권은 실제로 나올 수 있는 점수마다 석차 계산
        for a in achievable_scores(disc_of(spec)["values"]):
            if a >= 85:
                pts.add(round(float(a), 2))
    return np.array(sorted(pts))


def simulate(spec, members, D=40, want_cuts=(), seed=7):
    _set_ctx(spec)
    rng = np.random.default_rng(seed)
    X = xgrid(spec)
    disc = disc_of(spec)
    if disc:
        # 동점은 같은 등수: 내 위 = '내 점수보다 높은, 실제로 나올 수 있는 다음 점수' 이상인 사람.
        # 연속 분포의 점수는 그 아래 가능한 점수로 내림 → 100점 기준선은 만점자 수를 아는 경계(top, 예 99.5)
        A = achievable_scores(disc["values"])
        T = np.where(A >= 100 - 1e-9, disc["top"], A)
        def disc_next(x):
            if x >= disc["top"] - 1e-9:
                return None
            i = int(np.searchsorted(A, x + 1e-6, side="right"))
            return None if i >= len(A) else float(T[i])
    ranks, grades, Ns = [], [], []
    cut_samples = {k: [] for k in want_cuts}
    for fam, th in members:
        m = Model(fam, th)
        N, anchors = realize_spec(spec, rng)
        pieces, groups = build_pieces(spec, N, anchors)
        P = len(pieces)
        mass = np.array([float(m.mass(p["lo"], p["hi"])) for p in pieces])
        R = [rk(q, N) for q in Q]
        # 조건 (예: 물리 85점 이상이 80점대에서 6명 이상)
        conds = {}
        rules = [(c[0], c[1], ">=", c[3]) for c in spec.get("cond_min", [])] + \
                [(c[0], c[1], "<=", rk(c[4], N) - 1 - c[5]) for c in spec.get("cond_max", [])]
        for a, b, op, k in rules:
            for gi, g in enumerate(groups):
                for jj, pi in enumerate(g["idx"]):
                    if abs(pieces[pi]["lo"] - a) < 1e-9 and abs(pieces[pi]["hi"] - b) < 1e-9:
                        f = (lambda jj, k: (lambda out: out[:, jj] >= k))(jj, k) if op == ">=" else \
                            (lambda jj, k: (lambda out: out[:, jj] <= k))(jj, k)
                        conds.setdefault(gi, []).append(f)
        full_conds = []          # 그룹 여러 개에 걸친 비교 조건 (전체 배정 행렬에 대해 확인)
        for alo, ahi, blo, bhi in spec.get("cond_cmp", []):
            FA, ia = _cmp_parts(alo, ahi, pieces)
            FB, ib = _cmp_parts(blo, bhi, pieces)
            if not ia + ib:
                continue
            if len({pieces[i]["g"] for i in ia + ib}) > 1:
                full_conds.append((lambda ia, ib, FA, FB: (lambda C: FA + C[:, ia].sum(axis=1) > FB + C[:, ib].sum(axis=1)))(ia, ib, FA, FB))
                continue
            gi = pieces[(ia + ib)[0]]["g"]
            ja = [groups[gi]["idx"].index(i) for i in ia]
            jb = [groups[gi]["idx"].index(i) for i in ib]
            conds.setdefault(gi, []).append(
                (lambda ja, jb, FA, FB: (lambda out: FA + out[:, ja].sum(axis=1) > FB + out[:, jb].sum(axis=1)))(ja, jb, FA, FB))
        cond_by_group = {gi: (lambda fs: (lambda out: np.logical_and.reduce([f(out) for f in fs])))(fs)
                         for gi, fs in conds.items()}
        # 본인 없이 채운 기본 배정
        base = np.zeros((D, P), int)
        for p_i, p in enumerate(pieces):
            if p["g"] is None:
                base[:, p_i] = p["n"]
        for gi, g in enumerate(groups):
            al = allocate(rng, g["total"], mass[g["idx"]], D, cond_by_group.get(gi))
            base[:, g["idx"]] = al
        full_ok = (lambda C: np.logical_and.reduce([f(C) for f in full_conds])) if full_conds else None
        if full_ok is not None:
            for _ in range(200):
                bad = np.where(~full_ok(base))[0]
                if not len(bad):
                    break
                for gi, g in enumerate(groups):
                    base[bad[:, None], g["idx"]] = allocate(rng, g["total"], mass[g["idx"]], len(bad), cond_by_group.get(gi))
        if "mean" in spec and groups:
            pm_mu = np.zeros(P)
            pm_var = np.zeros(P)
            for p_i, p in enumerate(pieces):
                lo_p, hi_p = p["lo"], min(p["hi"], 100.0)
                mask = (m.mids >= lo_p) & (m.mids <= hi_p)
                if mask.any() and m.dens[mask].sum() > 0:
                    w_p = m.dens[mask] / m.dens[mask].sum()
                    mu_p = float(np.sum(w_p * m.mids[mask]))
                    pm_mu[p_i] = mu_p
                    pm_var[p_i] = float(np.sum(w_p * (m.mids[mask] - mu_p) ** 2))
                else:
                    pm_mu[p_i] = 0.5 * (lo_p + hi_p)
            mu_dd = (base @ pm_mu) / N
            var_dd = (base @ pm_var) / (N ** 2)
            w_dd = np.exp(-0.5 * ((mu_dd - spec["mean"]) ** 2) / np.maximum(var_dd, 0.25))
            if w_dd.sum() > 1e-12:
                w_dd /= w_dd.sum()
                base = base[rng.choice(D, size=D, replace=True, p=w_dd)]
        above0 = np.cumsum(base, axis=1) - base     # 각 구간 위쪽 인원
        # 점수 x별 등수
        rx = np.zeros((D, len(X)), np.int32)
        for p_i, p in enumerate(pieces):
            sel = (X >= p["lo"] - 1e-9) & (X < p["hi"] - 1e-9) if p["hi"] < 100 else (X >= p["lo"] - 1e-9)
            if not sel.any():
                continue
            xs = X[sel]
            pm = mass[p_i]
            t = (m.F(min(p["hi"], 100)) - m.F(xs)) / pm if pm > 0 else np.full(len(xs), 0.5)
            t = np.clip(t, 0, 1)
            if p["g"] is None:
                others = np.full(D, max(p["n"] - 1, 0))
                above = above0[:, p_i]
            else:
                g = groups[p["g"]]
                jj = g["idx"].index(p_i)
                if g["total"] < 1:
                    others = np.zeros(D, int); above = above0[:, p_i]
                else:
                    al = allocate(rng, g["total"] - 1, mass[g["idx"]], D, cond_by_group.get(p["g"]), plus=jj)
                    cnt = base.copy()
                    cnt[:, g["idx"]] = al
                    if full_ok is not None:
                        for _ in range(200):
                            bad = np.where(~full_ok(cnt))[0]
                            if not len(bad):
                                break
                            cnt[bad[:, None], g["idx"]] = allocate(rng, g["total"] - 1, mass[g["idx"]], len(bad),
                                                                   cond_by_group.get(p["g"]), plus=jj)
                    above = (np.cumsum(cnt, axis=1) - cnt)[:, p_i]
                    others = al[:, jj] - 1
            if not disc:
                within = rng.binomial(others[:, None], t[None, :])
                rx[:, sel] = np.minimum(above[:, None] + within + 1, N)
                continue
            cnt_u = base if (p["g"] is None or groups[p["g"]]["total"] < 1) else cnt
            above_all = np.cumsum(cnt_u, axis=1) - cnt_u
            for ci, x in zip(np.where(sel)[0], xs):
                y = disc_next(float(x))
                if y is None:
                    rx[:, ci] = 1
                    continue
                q = next(i for i, pp in enumerate(pieces)
                         if pp["lo"] - 1e-9 <= y and (y < pp["hi"] - 1e-9 or pp["hi"] >= 100))
                pq, mq = pieces[q], mass[q]
                tq = float(np.clip((m.F(min(pq["hi"], 100)) - m.F(y)) / mq, 0, 1)) if mq > 0 else 0.5
                if q == p_i:
                    rx[:, ci] = np.minimum(above + rng.binomial(others, tq) + 1, N)
                else:
                    rx[:, ci] = np.minimum(above_all[:, q] + rng.binomial(cnt_u[:, q], tq) + 1, N)
        ranks.append(rx)
        gr = 1 + sum((rx > r).astype(np.int8) for r in R)
        grades.append(gr)
        # 추정 컷: R_k 번째 사람의 점수
        for k in want_cuts:
            Rk = R[k]
            cum = np.cumsum(base, axis=1)
            pidx = np.argmax(cum >= Rk, axis=1)
            for dd in range(D):
                pi = pidx[dd]
                n = base[dd, pi]
                j = Rk - (cum[dd, pi] - n)
                if n <= 0:
                    continue
                u = rng.beta(n - j + 1, j)
                plo, phi = pieces[pi]["lo"], min(pieces[pi]["hi"], 100)
                Flo, Fhi = m.F(plo), m.F(phi)
                x = float(m.inv(Flo + u * (Fhi - Flo)))
                if disc:
                    if x >= disc["top"] - 1e-9:
                        x = 100.0
                    else:
                        x = float(A[max(int(np.searchsorted(A, x + 1e-9, side="right")) - 1, 0)])
                cut_samples[k].append(x)
        Ns.append(N)
    ranks = np.concatenate(ranks, axis=0)
    grades = np.concatenate(grades, axis=0)
    return ranks, grades, cut_samples, Ns, X


# ------------------------------------------------------------ 과목별 사실
SPECS = {
    "2026-2fin-bio": dict(
        N=96, mean=60.0, counts=[(99.5, 2)],
        why="기말 평균 60.0점 확정 + 100점 2명 반영 (베이즈 추정)",
        est=[0, 1, 2, 3]),
    "2026-2fin-hwaeon": dict(
        N=227, counts=[(99.5, 9), (96.7, 9)], ranks=[(96.6, 10, 1)], soft=[(.10, 90, 6)],
        no_items=True,
        why="기말 100점 9명 · 96.6점 10등(96.7~99.5점 0명) 반영",
        est=[0, 1, 2, 3]),
    "2026-2fin-physics": dict(
        N=110, counts=[(99.5, [11, 16])], soft=[(.34, 74, 8)],
        why="기말 100점 10명 초과(11~16명) 반영 + 난이도 상승분 약하게 반영",
        est=[0, 1, 2, 3]),
    "2026-2fin-english": dict(
        N=227,
        cuts=[(86.8, .10), (69.1, .34), (44.8, .66), (26, .90)],   # 기말 성적 컷 표(실제): 석차 23·77·150·204
        counts=[(99.5, 1), (6.8, "N")],   # 100점 1명, 최저점 6.8
        ranks=[(88.0, 13, 1)],            # 88점이 13등 (100점 1·1개 틀림 2·2개 틀림 9명)
        # 선택형 26문항 실제 배점(정답표, 합 100)
        mcq=dict(values=[3.5, 4.2, 3.3, 3.8, 4.3, 3.2, 3.1, 4.4, 4.1, 4, 4.1, 3.7, 4.4, 3.7, 3.6, 4.5, 4.4, 3.5, 3.5, 3.6,
                         3.7, 3.8, 3.7, 3.8, 4.3, 3.8], hard=[]),
        families=["itm", "itm2"],
        why="4컷 모두 확정 + 100점 1명 + 88점 13등 + 최저점, 26문항 실제 배점 반영"),
    "2026-2mid-english": dict(
        N=227,
        cuts=[(91.9, .10), (76.2, .34), (53, .66), (29.8, .90)],
        mean=62.4, counts=[(95.5, [16, 20]), (10.2, "N")],   # 1개 틀림 16~17명 + 만점 0~3명, 최저점 10.2
        ranks=[(96.2, 8, 2), (88.1, 31, 3), (83.9, 52, 2), (68.2, 90, 2), (68.1, 92, 2)],   # 성적표: (점수, 석차, 동석차 수)
        # 선택형 26문항 실제 배점.
        # 11·25·26번(외부 지문)을 더 어렵게 두는 모형(irt, hard=[11,25,26]) 검증 결과:
        #   난도 차이를 크게(d≤5) 허용 → 4개 중 1개만 범위 안(평균 오차 7.9점)
        #   현실적인 범위(d≤1.5)로 제한 → 4개 중 4개(평균 오차 2.2점) = 안 쓴 것(2.1점)과 같음 → 영어는 그대로
        mcq=dict(values=[3.8, 3.5, 3.5, 3.8, 3.3, 3.3, 4.2, 4.1, 4.3, 4.1, 3.9, 3.5, 4.2, 4.3, 3.8, 3.7, 3.6,
                         3.7, 3.9, 3.5, 4.1, 3.9, 3.7, 3.8, 4.2, 4.3], hard=[]),
        # 숨긴 컷 맞히기: 문항 배점 모형 4/4(평균 오차 2.1점) vs 연속 분포 모형 3/4(2.7점) → 문항 배점 모형
        families=["itm", "itm2"],
        why="4컷 모두 확정 + 1개 틀린 인원 + 83.9점 52등 + 최저점, 26문항 실제 배점 반영"),
    "2026-2mid-calc": dict(
        items=[4.4, 4.4, 4.5, 4.6, 4.7, 4.8, 4.9, 5.0, 5.0, 5.1, 5.2, 5.3, 5.4, 5.5, 5.6, 5.6, 4.0, 5.0, 5.0, 6.0],
        N=227, cuts=[(88.4, .10), (68.5, .34), (51.8, .66), (19.2, .90)], mean=57.0,   # 4컷은 10/26 제보, 평균 57.0·94.5점 8등: 10/28 성적표
        counts=[(99.5, 4)],   # 100점 4명 (성적표 11/2: 100점 1등 동석차 4명)
        ranks=[(95.1, 5, 1), (94.5, 8, 3), (79.1, 38, 2), (79.0, 40, 1)],   # 성적표: (점수, 석차, 동석차 수)
        # 실제 배점: 선택형 16문항(80점) + 단답형 4문항(20점)
        #   [4.4, 4.4, 4.5, 4.6, 4.7, 4.8, 4.9, 5.0, 5.0, 5.1, 5.2, 5.3, 5.4, 5.5, 5.6, 5.6, 4.0, 5.0, 5.0, 6.0]
        # 숨긴 컷 맞히기: 배점-난이도 상관 모형(itmw/itmw2)이 평균 오차 5.9점 (연속 분포 6.8점) → itmw/itmw2
        families=["itmw", "itmw2"],
        why="1~4컷 확정 + 평균 57.0 + 94.5점 8등", est=[]),
    "2026-2mid-geometry": dict(
        items=[3.8, 4.1, 4.1, 4.4, 4.7, 4.7, 5, 5, 5.1, 5.4, 5.4, 5.5, 5.6, 5.6, 5.8, 5.8, 4.5, 4.5, 5.5, 5.5],
        N=118, cuts=[([88.0, 89.0], .10), (67, .34)], mean=55.8,   # 인원·평균: 10/28 성적표
        ranks=[(89.4, 7, 1), (74.2, 23, 1), (72.0, 32, 1), (53.1, 63, 1)],   # 72.0점 32등은 "72"로만 들어서 72.0으로 봄(소수점 확인 필요)   # 성적표: (점수, 석차, 동석차 수)
        soft=[(.66, 48, 5), (.90, 26, 6)],
        # 실제 배점: 선택형 16문항(80점) + 단답형 4문항(20점)
        #   [3.8, 4.1, 4.1, 4.4, 4.7, 4.7, 5, 5, 5.1, 5.4, 5.4, 5.5, 5.6, 5.6, 5.8, 5.8, 4.5, 4.5, 5.5, 5.5]
        # 숨긴 컷 맞히기: 문항 배점 모형 2/2(평균 오차 5.2점) vs 연속 분포 모형 2/2(3.0점) → 연속 분포 유지
        why="1·2컷 확정, 3·4컷은 친구 추정값(48·26)을 약하게 반영", est=[2, 3]),
    "2026-2mid-chem": dict(
        N=118, cuts=[(95, .10), (79.5, .34)], mean=64.3,   # 2컷 79.5: 성적표에서 79.5점이 40등(118명의 34%=40.1) — 전엔 79로 잘못 알았음                  # 인원·평균: 10/28 성적표. 1컷 95: 118명의 12등(상위 10%)이 95.0점(10/29 정정, 전엔 96)
        counts=[(99.5, 3)],                         # 100점 3명 (다음 점수는 97.5점부터)
        ranks=[(96.5, 5, 5), (95.0, 12, 1), (79.5, 40, 1), (51.0, 80, 1)],   # 성적표: (점수, 석차, 동석차 수)
        splits=[90, 80], cond_cmp=[(90, 99.5, 80, 90)],   # 90점대(90~99점) 인원 > 80점대 인원
        bimodal=True,                                # 선생님: 쌍봉낙타 (봉우리 위치는 모름)
        # 석차는 실제로 나올 수 있는 점수 기준 (100점 다음은 97.5점, 100점 3명은 확정)
        discrete=dict(values=[4.0, 3.0, 3.5, 4.5, 4.0, 3.0, 5.0, 3.0, 3.0, 3.5, 4.0, 2.5, 3.0, 3.5,
                              2.5, 3.5, 3.0, 4.0, 3.5, 3.5, 3.5, 4.0, 4.5, 5.0, 4.0, 3.5, 3.5, 2.5], top=99.5),
        # 실제 배점: 선택형 28문항 (2.5~5.0점)
        #   [4.0, 3.0, 3.5, 4.5, 4.0, 3.0, 5.0, 3.0, 3.0, 3.5, 4.0, 2.5, 3.0, 3.5,
        #    2.5, 3.5, 3.0, 4.0, 3.5, 3.5, 3.5, 4.0, 4.5, 5.0, 4.0, 3.5, 3.5, 2.5]
        # 숨긴 컷 맞히기: 문항 배점 모형 2/2(평균 오차 9.1점) vs 연속 분포 모형 2/2(6.6점) → 연속 분포
        why="1·2컷 확정 + 평균 + 만점자 3명 + 90점대가 80점대보다 많음 + 쌍봉 · 석차는 실제로 나올 수 있는 점수 기준(동점은 같은 등수)", est=[2, 3]),
    "2026-2mid-bio": dict(
        N=96, cuts=[(94.8, .10), (81.6, .34), (64.3, .66)],
        counts=[(99.5, 1)], mean=69.8,   # 100점 1명 · 인원·평균: 10/28 성적표
        ranks=[(96.8, 4, 2), (92.4, 15, 1), (69.1, 51, 1)],   # 성적표: (점수, 석차, 동석차 수)
        # 실제 배점: 선택형 24문항(80점) + 단답형 5문항(각 4점 = 2점짜리 두 부분; 부분점수는 2점 단위로 어느 문항에서든 붙음 — 10/29 확인)
        #   [2.9, 3, 3.1, 3.3, 3.2, 3.6, 3.5, 3.6, 3.8, 2.9, 3.3, 3.7, 4, 3.4, 3.1, 3, 3, 3.3,
        #    3.5, 3.4, 2.9, 3.4, 3.1, 4] + [2.0] * 10
        # 문항 배점 모형(itm/itm2)으로 숨긴 컷 맞히기 → 2/3(평균 오차 3.1점, 1컷 94.8을 91.5로 예측해 범위 밖)
        # 지금의 연속 분포 모형은 3/3(평균 오차 1.4점) → 생명은 연속 분포 모형 유지
        # 석차는 실제로 나올 수 있는 점수 기준 (100점 다음은 98점, 100점 1명은 확정)
        discrete=dict(values=[2.9, 3, 3.1, 3.3, 3.2, 3.6, 3.5, 3.6, 3.8, 2.9, 3.3, 3.7, 4, 3.4, 3.1, 3, 3, 3.3,
                              3.5, 3.4, 2.9, 3.4, 3.1, 4] + [2.0] * 10, top=99.5),
        why="1~3컷 확정 + 평균 + 만점자 수 · 석차는 실제로 나올 수 있는 점수 기준(동점은 같은 등수)", est=[3]),
    "2026-2mid-physics": dict(
        N=110, counts=[(99.5, 1), (90, 6), (80, 17)], mean=51.0,   # 100점 1명, 90점 이상 6명, 80점대 11명 · 인원·평균: 10/28 성적표
        ranks=[(95.8, 2, 1), (84.7, 15, 1), (70.1, 29, 1), (43.7, 62, 2)],   # 성적표: (점수, 석차, 동석차 수) — 100점 1명·95.8점 2등이라 그 사이는 0명
        splits=[85, 70, 60, 50, 40], cond_min=[(85, 90, 11, 6)], cond_seg_lo=80,
        # 50점대가 골짜기: 50점대 < 40점대, 50점대 < 60점대 ('평균 50인데 50점대 별로 없음')
        cond_cmp=[(40, 50, 50, 60), (60, 70, 50, 60)],
        # (예전 '2컷 60 이하' 조건은 뺌: 없어도 1·2컷 차이가 약 24점이라 '갭이 크다'와 맞음 — 사용자 선택)
        bimodal=True, peaks=[(70, 80), (30, 40)],  # 선생님: 쌍봉, 봉우리 30~40·70~80 (50 위·아래 하나씩)
        # 선택형 20문항(80점) + 서답형 5문항(20점 = 21~25번) 실제 배점. 서답형이 더 어려움(사용자 말)
        # 확정 컷이 없어 숨긴 컷 맞히기를 못 함. 다른 과목에선 문항 배점 모형이 이길 때도(영어) 질 때도(생명·기하·화학)
        # 있었음 → 연속 분포(mix2) + 문항 배점(itm2) + 서답형 난도 반영(irt2)을 함께 씀 (셋 다 사실과 맞는 정도 비슷)
        mcq=dict(values=[3.5, 3.5, 3.5, 3.5, 3.5, 3.5, 4.2, 4.5, 4.2, 4.2, 4.2, 3.5, 4.2, 4.2, 4.5, 4.2, 4.2,
                         4.5, 4.2, 4.2, 3.5, 4.5, 3.8, 4.5, 3.7], hard=[21, 22, 23, 24, 25]),
        # 석차는 실제로 나올 수 있는 점수 기준 (100점 다음은 96.5점, 100점 1명은 확정)
        discrete=dict(values=[3.5, 3.5, 3.5, 3.5, 3.5, 3.5, 4.2, 4.5, 4.2, 4.2, 4.2, 3.5, 4.2, 4.2, 4.5, 4.2, 4.2,
                              4.5, 4.2, 4.2, 3.5, 4.5, 3.8, 4.5, 3.7], top=99.5),
        families=["mix2", "itm2", "irt2"],
        why="100점 1명·90점 이상 6명·80점대 11명·평균 확정 + 선생님 말씀(1컷 80 중후반, 쌍봉 30~40·70~80) + 50점대가 40·60점대보다 적음 + 25문항 실제 배점(서답형 어려움) · 석차는 실제로 나올 수 있는 점수 기준(동점은 같은 등수)",
        est=[0, 1, 2, 3]),
    "2026-2mid-earth": dict(
        N=41, cuts=[(80.1, .10), (21, .90)], mean=52.5,     # 평균 '52.x' → 52.5 (±0.5는 평균 오차보다 훨씬 작음)
        why="1·4컷 확정 + 평균(52점대) · 응시 41명", est=[1, 2]),
    "2026-2mid-geo": dict(
        N=50, cuts=[(96, .10)], mean=65.3,   # 평균 65.3: 성적표(10/29)
        ranks=[(97.4, 1, 1)],
        why="1컷 확정 + 평균 65.3 + 97.4점 1등 · 수강 50명", est=[1, 2, 3]),
    "2026-2mid-econ": dict(
        N=82, cuts=[(88, .10)], mean=63.9,   # 인원 82·평균 63.9: 성적표(10/29)
        ranks=[(92.9, 3, 2)],
        why="1컷 확정 + 평균 63.9 + 92.9점 3등 · 수강 82명", est=[1, 2, 3]),
    "2026-2mid-hwaeon": dict(
        N=227, cuts=[(75, .10)], counts=[(95, 1), (90, 3)], mean=51.5,   # 평균 51.5: 10/28 성적표
        ranks=[(80.7, 14, 2), (73.1, 24, 1), (70.0, 30, 1), (69.5, 33, 1), (53.1, 92, 4)],   # 성적표: (점수, 석차, 동석차 수)
        bands=[(70, 75, 8), (65, 70, 24), (45, 50, 38), (40, 45, 30)],
        # 선택형 26문항 실제 배점 (3.4~4.2점, 합 100)
        mcq=dict(values=[3.6, 3.8, 3.8, 3.9, 3.9, 3.7, 4.0, 4.2, 4.2, 3.9, 3.9, 4.2, 4.0, 4.1,
                         4.1, 4.1, 4.1, 3.6, 3.8, 3.8, 3.5, 3.7, 3.8, 3.4, 3.5, 3.4], hard=[]),
        families=["itmw", "itmw2"],
        why="1컷 확정 + 평균 52 + 점수대 인원 6구간, 26문항 실제 배점(배점-난이도 상관) 반영", est=[1, 2, 3]),
}


def summarize(ranks, grades, Ns):
    r05 = np.percentile(ranks, 5, axis=0, method="lower").astype(int)
    r50 = np.percentile(ranks, 50, axis=0, method="nearest").astype(int)
    r95 = np.percentile(ranks, 95, axis=0, method="higher").astype(int)
    gp = np.stack([(grades == g).mean(axis=0) for g in range(1, 6)], axis=1)
    return r05, r50, r95, np.round(gp * 100).astype(int)


def hist_of(members, N):
    """사이트 분포 그래프용 5점 구간 인원: 뽑힌 분포들의 평균(=가운데 값) + 5%/95% 범위.
    점수마다 등수 중앙값을 따로 내서 빼면 봉우리 위치가 다른 분포들이 섞여 골짜기가 메워짐
    (화학 쌍봉이 평평하게 보였던 이유) → 분포별 구간 인원을 구한 뒤 구간마다 요약."""
    edges = np.r_[np.arange(0, 100, 5), 100.01]
    H = []
    for fam, th in members:
        m = Model(fam, th)
        F = np.array([float(m.F(e)) for e in edges])
        H.append(np.diff(F) * N)
    H = np.array(H)
    return dict(hist=np.round(H.mean(0), 1).tolist(),
                hist_lo=np.round(np.percentile(H, 5, axis=0), 1).tolist(),
                hist_hi=np.round(np.percentile(H, 95, axis=0), 1).tolist())


def fmt(v):
    return f"{v:.0f}" if abs(v - round(v)) < 0.05 else f"{v:.1f}"


def write_meta(data):
    """사이트가 불가능한 점수를 걸러 내는 데 쓰는 값만 갱신 (MCMC 안 돌림):
    items = 문항 배점(합 100) → 그 합으로 만들 수 있는 점수만 가능, known = [점수, 그 점수 이상 인원, 그 점수 학생이 실제로 있는지]"""
    for sid, spec in SPECS.items():
        items = grid_values(spec)
        for d in data["subjects"]:
            if d["id"] != sid:
                continue
            for key in ("items", "known"):
                d.pop(key, None)
            if items:
                d["items"] = [round(float(v), 1) for v in items]
            # 확실한 사실: 성적표 석차(이상 인원 = 석차 + 동석차 - 1, 그 점수인 학생 수) + 점수대 인원(그 점수 학생 수는 모름 = 0)
            known = spec.get("known") or ([(a[0], a[1] + a[2] - 1, a[2]) for a in spec.get("ranks", [])] +
                                          [(a[0], a[1], 0) for a in spec.get("counts", []) if isinstance(a[1], (int, float))])
            if known:
                d["known"] = [[float(a), int(b), int(c)] for a, b, c in known]


def main():
    path = sys.argv[sys.argv.index("--cuts") + 1] if "--cuts" in sys.argv else "cuts.json"
    data = json.load(open(path, encoding="utf-8"))
    if "--meta" in sys.argv:
        write_meta(data)
        json.dump(data, open(path, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
        return
    report = {}
    only = sys.argv[sys.argv.index("--only") + 1].split(",") if "--only" in sys.argv else None
    for sid, spec in SPECS.items():
        if only and sid not in only:
            continue
        print("==", sid)
        members, fams = posterior(spec)
        if "--hist-only" in sys.argv:                 # 분포 그래프 값만 갱신 (컷·석차는 그대로)
            for d in data["subjects"]:
                if d["id"] == sid:
                    d.update(hist_of(members, float(d["n"])))
            continue
        ranks, grades, cs, Ns, X = simulate(spec, members, want_cuts=spec.get("est", []))
        r05, r50, r95, gp = summarize(ranks, grades, Ns)
        est = {}
        for k, v in cs.items():
            a = np.array(v)
            est[k] = (float(np.percentile(a, 50)), float(np.percentile(a, 5)), float(np.percentile(a, 95)))
            print(f"   {k+1}컷 추정 {est[k][0]:.1f} (90%: {est[k][1]:.1f}~{est[k][2]:.1f})")
        report[sid] = dict(est=est, fams=fams, models=len(members))
        for d in data["subjects"]:
            if d["id"] != sid:
                continue
            for key in ("tab", "tab_min", "rk_conf", "rk_low_below"):
                d.pop(key, None)
            d["rx"] = [round(float(x), 2) for x in X]
            d["r05"], d["r50"], d["r95"] = r05.tolist(), r50.tolist(), r95.tolist()
            d["gp"] = gp.tolist()
            d["rk_why"] = spec["why"]
            d["rk_models"] = len(members)
            d["rk_sims"] = 40
            d["rk_widths"] = [round(float(w), 3) for w in np.percentile((r95 - r05) / np.mean(Ns), [10, 50, 90])]
            d["rk_fams"] = fams
            d.update(hist_of(members, float(np.mean(Ns))))
            if est:
                c = list(d.get("c", ["", "", "", ""]))
                ranges = []
                for k, (med, lo5, hi95) in sorted(est.items()):
                    c[k] = fmt(med) + "?"
                    ranges.append(f"{k+1}컷 {fmt(lo5)}~{fmt(hi95)}")
                d["c"] = c
                d["cut_ranges"] = {str(k + 1): [round(v[1], 1), round(v[0], 1), round(v[2], 1)] for k, v in est.items()}
                d["note"] = "추정 컷은 알려진 사실과 맞는 분포를 여러 개 뽑아 계산한 값이에요 · 90% 범위: " + " · ".join(ranges)
    json.dump(data, open(path, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    json.dump(report, open("estimate_report.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)


def validate():
    """확정 컷을 하나씩 숨기고 나머지 사실로 맞혀 보기."""
    tests = [("2026-2mid-english", k) for k in range(4)] + [("2026-2mid-calc", k) for k in range(4)] + \
            [("2026-2mid-bio", k) for k in range(3)] + [("2026-2mid-hwaeon", 0)] + \
            [("2026-2mid-chem", k) for k in range(2)] + [("2026-2mid-earth", k) for k in range(2)] + \
            [("2026-2mid-geometry", k) for k in range(2)]
    if "--only" in sys.argv:
        only = sys.argv[sys.argv.index("--only") + 1].split(",")
        tests = [t for t in tests if t[0] in only]
    rows = []
    for sid, k in tests:
        spec = json.loads(json.dumps(SPECS[sid]))
        spec["cuts"] = [tuple(c) for c in spec["cuts"]]
        actual = spec["cuts"][k][0]
        if isinstance(actual, list):                  # '88점대'처럼 범위로만 아는 컷은 가운데 값과 비교
            actual = (actual[0] + actual[1]) / 2
        gi = min(range(4), key=lambda i: abs(Q[i] - spec["cuts"][k][1]))   # k번째 확정 컷이 몇 등급 컷인지 (지구: [1컷, 4컷])
        spec["cuts"] = [c for i, c in enumerate(spec["cuts"]) if i != k]
        spec["counts"] = [tuple(c) for c in spec.get("counts", [])]
        members, fams = posterior(spec, quiet=True, iters=4000)
        _, _, cs, _, _ = simulate(spec, members, D=30, want_cuts=[gi])
        a = np.array(cs[gi])
        med, lo5, hi95 = np.percentile(a, 50), np.percentile(a, 5), np.percentile(a, 95)
        inside = lo5 <= actual <= hi95
        rows.append(dict(subject=sid, cut=gi + 1, actual=actual, pred=round(float(med), 1),
                         lo=round(float(lo5), 1), hi=round(float(hi95), 1), inside=bool(inside),
                         err=round(float(med - actual), 1)))
        print(f"{sid:20s} {gi+1}컷 실제 {actual:5.1f} | 예측 {med:5.1f} (90%: {lo5:5.1f}~{hi95:5.1f}) {'O' if inside else 'X'}  오차 {med-actual:+.1f}")
    cov = sum(r["inside"] for r in rows)
    mae = float(np.mean([abs(r["err"]) for r in rows]))
    print(f"범위 적중 {cov}/{len(rows)}, 평균 오차 {mae:.1f}점")
    out = sys.argv[sys.argv.index("--out") + 1] if "--out" in sys.argv else "validation.json"
    json.dump(dict(rows=rows, coverage=cov, total=len(rows), mae=round(mae, 1)),
              open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    validate() if "--validate" in sys.argv else main()
