// Shared statistical & grade-cut calculation core (Browser, Web Worker, Node)
(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.SemCore = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  const PAIR = { "2026 2학기 기말": "2026 2학기 중간" };
  const RHOS = [0.65, 0.8, 0.9], SHIFTS = [-8, 0, 8], SCALES = [0.75, 1, 1.25], DRAWS0 = 4000;   // DRAWS0: 화면 기본 뽑기 수. 정밀한 값이 필요하면(전자칠판용 board.json) opts.draws로 늘림

  const wq = (v, w, q) => {
    const o = v.map((x, i) => [x, w[i]]).sort((a, b) => a[0] - b[0]);
    let a = 0;
    for (const [x, wt] of o) { a += wt; if (a >= q) return x; }
    return o[o.length - 1][0];
  };
  const wmed = (v, w) => wq(v, w, 0.5);
  const wAt = (len, i) => len === 3 ? [0.2, 0.6, 0.2][i] : 1 / len;

  const rng = seed => () => {
    seed = seed + 0x6D2B79F5 | 0;
    let t = Math.imul(seed ^ seed >>> 15, 1 | seed);
    t = t + Math.imul(t ^ t >>> 7, 61 | t) ^ t;
    return ((t ^ t >>> 14) >>> 0) / 4294967296;
  };

  const Phi = z => {
    const x = Math.abs(z) / Math.SQRT2, t = 1 / (1 + 0.3275911 * x);
    const e = 1 - (((((1.061405429 * t - 1.453152027) * t) + 1.421413741) * t - 0.284496736) * t + 0.254829592) * t * Math.exp(-x * x);
    return 0.5 * (1 + (z < 0 ? -e : e));
  };

  // Acklam rational approximation for inverse standard normal CDF
  const PhiInv = p => {
    if (p <= 0) return -8;
    if (p >= 1) return 8;
    const a = [-3.969683028665376e+01, 2.209460984245205e+02, -2.759285104469687e+02, 1.383577518672690e+02, -3.066479806614716e+01, 2.506628277459239e+00];
    const b = [-5.447609879822406e+01, 1.615858368580409e+02, -1.556989798598866e+02, 6.680131188771972e+01, -1.328068155288572e+01];
    const c = [-7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e+00, -2.549732539343734e+00, 4.374664141464968e+00, 2.938163982698783e+00];
    const d = [7.784695709041462e-03, 3.224671290700398e-01, 2.445134137142996e+00, 3.754408661907416e+00];
    const pLo = 0.02425, pHi = 1 - pLo;
    let q, r;
    if (p < pLo) {
      q = Math.sqrt(-2 * Math.log(p));
      return (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) /
             ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1);
    }
    if (p <= pHi) {
      q = p - 0.5; r = q * q;
      return (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5]) * q /
             (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1);
    }
    q = Math.sqrt(-2 * Math.log(1 - p));
    return -(((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) /
            ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1);
  };

  // Exact Student-t(df=5) CDF
  const t5Cdf = t => {
    const th = Math.atan(t / Math.sqrt(5)), s = Math.sin(th), c = Math.cos(th);
    return Math.max(0, Math.min(1, 0.5 + (th + s * c * (1 + (2 / 3) * c * c)) / Math.PI));
  };

  const lfCache = new Float64Array(500);
  let lfLen = 1;
  function lfact(n) {
    for (; lfLen <= n && lfLen < lfCache.length; lfLen++) lfCache[lfLen] = lfCache[lfLen - 1] + Math.log(lfLen);
    return lfCache[n];
  }

  const lrCache = {};
  function binomCdfs(R, n, p) {
    let lr = lrCache[n];
    if (!lr) {
      lr = lrCache[n] = new Float64Array(Math.max(0, n));
      for (let i = 0; i < n; i++) lr[i] = Math.log((n - i) / (i + 1));
    }
    const out = new Array(R.length), r = Math.log(p) - Math.log1p(-p);
    let lp = n * Math.log1p(-p), s = 0, i = 0;
    for (let g = 0; g < R.length; g++) {
      const k = R[g] - 1;
      if (k < 0) { out[g] = 0; continue; }
      if (k >= n || p <= 0) { out[g] = 1; continue; }
      if (p >= 1) { out[g] = 0; continue; }
      for (; i <= k; i++) { s += Math.exp(lp); lp += lr[i] + r; }
      out[g] = Math.min(1, s);
    }
    return out;
  }

  // Exact finite-population stratified binomial convolution PMF of K in [0..N-1]
  function strataPmf(N, ps, ns) {
    let pmf = new Float64Array(1);
    pmf[0] = 1;
    let curLen = 1;
    for (let g = 0; g < ps.length; g++) {
      const ng = ns[g], p = ps[g];
      if (!ng) continue;
      if (p <= 0) continue;
      if (p >= 1) {
        const nxt = new Float64Array(curLen + ng);
        for (let i = 0; i < curLen; i++) nxt[i + ng] = pmf[i];
        pmf = nxt; curLen += ng; continue;
      }
      const b = new Float64Array(ng + 1), lp0 = lfact(ng), lq = Math.log(p), l1q = Math.log1p(-p);
      for (let k = 0; k <= ng; k++) b[k] = Math.exp(lp0 - lfact(k) - lfact(ng - k) + k * lq + (ng - k) * l1q);
      const nxt = new Float64Array(curLen + ng);
      for (let i = 0; i < curLen; i++) {
        const pi = pmf[i];
        if (pi < 1e-15) continue;
        for (let k = 0; k <= ng; k++) nxt[i + k] += pi * b[k];
      }
      pmf = nxt; curLen += ng;
    }
    if (curLen < N) {
      const out = new Float64Array(N);
      out.set(pmf);
      return out;
    }
    return pmf;
  }

  const achCache = {};
  function achievableScores(items) {
    if (!Array.isArray(items) || !items.length) return null;
    const key = items.join(",");
    if (achCache[key]) return achCache[key];
    const vs = items.map(v => Math.round(v * 10)), tot = vs.reduce((a, b) => a + b, 0);
    if (tot <= 0 || tot > 2000) return null;
    const reach = new Uint8Array(tot + 1);
    reach[0] = 1;
    for (const v of vs) for (let s = tot; s >= v; s--) if (reach[s - v]) reach[s] = 1;
    const out = [];
    for (let s = 0; s <= tot; s++) if (reach[s]) out.push(Math.round((1000 - tot + s)) / 10);
    out.sort((a, b) => a - b);
    return achCache[key] = out;
  }

  function snapScore(x, ach) {
    if (!ach || !ach.length) return x;
    if (x <= ach[0]) return ach[0];
    if (x >= ach[ach.length - 1]) return ach[ach.length - 1];
    let a = 0, b = ach.length - 1;
    while (a + 1 < b) { const c = (a + b) >> 1; if (ach[c] <= x) a = c; else b = c; }
    return (x - ach[a] <= ach[b] - x) ? ach[a] : ach[b];
  }

  function binsOfSimple(d) {
    if (!d || !Array.isArray(d.hist) || !d.hist.length) return null;
    return d.hist.map((n, i) => ({ lo: i * 5, n }));
  }

  function invOf(d, col = "r50", binsFn = binsOfSimple) {
    const bins = binsFn(d); if (!bins) return null;
    const N = parseFloat(d.n) || 0, rcol = Array.isArray(d[col]) ? d[col] : d.r50;
    if (Array.isArray(d.rx) && Array.isArray(rcol) && d.rx.length === rcol.length && d.rx.length > 2 && N > 0) {
      const n = d.rx.length, cdf = new Float64Array(n);
      for (let i = 0; i < n; i++) {
        cdf[i] = Math.max(0, Math.min(1, 1 - (rcol[i] - 0.5) / N));
        if (i > 0 && cdf[i] < cdf[i - 1]) cdf[i] = cdf[i - 1];
      }
      if (d.rx[0] <= 0) cdf[0] = 0;
      if (d.rx[n - 1] >= 100) cdf[n - 1] = 1;
      return u => {
        if (u <= cdf[0]) return d.rx[0];
        if (u >= cdf[n - 1]) return d.rx[n - 1];
        let a = 0, b = n - 1;
        while (a + 1 < b) { const c = (a + b) >> 1; if (cdf[c] <= u) a = c; else b = c; }
        const span = cdf[b] - cdf[a];
        return span > 1e-9 ? d.rx[a] + (u - cdf[a]) / span * (d.rx[b] - d.rx[a]) : d.rx[b];
      };
    }
    const tot = bins.reduce((s, b) => s + b.n, 0); if (!tot) return null;
    return u => { let t = u * tot; for (const b of bins) { if (t <= b.n && b.n) return b.lo + t / b.n * 5; t -= b.n; } return 100; };
  }

  const dxqAt = (a, u) => {
    const t = u < 0.5 ? u * 2 : (u - 0.5) * 2;
    return u < 0.5 ? a[0] + (a[1] - a[0]) * t : a[1] + (a[2] - a[1]) * t;
  };

  // Mid-rank exceedance probability: P(S > s) + 0.5 * P(|S - s| <= 0.05)
  function semP(set, s) {
    const eps = 0.05, n = set.length;
    let lo = 0, hi = n;
    while (lo < hi) { const c = (lo + hi) >> 1; if (set[c] < s - eps) lo = c + 1; else hi = c; }
    let lo2 = lo, hi2 = n;
    while (lo2 < hi2) { const c = (lo2 + hi2) >> 1; if (set[c] <= s + eps) lo2 = c + 1; else hi2 = c; }
    const pAbove = (n - lo2) / n, pTie = (lo2 - lo) / n;
    return pAbove + 0.5 * pTie;
  }

  function semRank(N, ps, ws = null) {
    const n = N - 1, cdf = new Float64Array(N), tw = ws ? ws.reduce((a, b) => a + b, 0) : ps.length;
    for (let pi = 0; pi < ps.length; pi++) {
      const item = ps[pi], wt = (ws ? ws[pi] : 1) / tw;
      if (item && item.strataPmf) {
        let s = 0;
        for (let k = 0; k < N; k++) { s += item.strataPmf[k]; cdf[k] += Math.min(1, s) * wt; }
        continue;
      }
      const p = item;
      if (p <= 0) { for (let k = 0; k < N; k++) cdf[k] += wt; continue; }
      if (p >= 1) { cdf[n] += wt; continue; }
      const lp0 = lfact(n), lq = Math.log(p), l1q = Math.log1p(-p);
      let s = 0;
      for (let k = 0; k < N; k++) {
        s += Math.exp(lp0 - lfact(k) - lfact(n - k) + k * lq + (n - k) * l1q);
        cdf[k] += Math.min(1, s) * wt;
      }
    }
    const qAt = q => { for (let k = 0; k < N; k++) if (cdf[k] >= q) return k + 1; return N; };
    return { lo: qAt(0.05), mid: qAt(0.5), hi: qAt(0.95) };
  }

  function semModel(mid, fin, opts = {}) {
    const DRAWS = opts.draws || DRAWS0;
    const binsFn = opts.binsOf || binsOfSimple;
    const pen = opts.pen || null;
    const cache = opts.cache || null;
    const fd = !fin && mid.fdiff ? mid.fdiff : null;
    const fp = !fin && mid.fperfect ? mid.fperfect : 0;
    const finRho = fin && (fin.rho || (fin.diff && fin.diff.rho));
    const rhos = finRho || (fd && fd.rho) || RHOS;
    const shifts = fin ? [0] : fd ? [fd.dx - fd.w, fd.dx, fd.dx + fd.w] : SHIFTS;
    const scales = fin ? [1] : fd ? [fd.k * 0.88, fd.k, fd.k * 1.12] : SCALES;
    const hasMidUnc = Array.isArray(mid.r05) && Array.isArray(mid.r95) && mid.rk_widths && mid.rk_widths[1] >= 0.03;
    const hasFinUnc = !!(fin && Array.isArray(fin.r05) && Array.isArray(fin.r95) && fin.rk_widths && fin.rk_widths[1] >= 0.03);
    const mCols = hasMidUnc ? ["r05", "r50", "r95"] : ["r50"];
    const fCols = hasFinUnc ? ["r05", "r50", "r95"] : ["r50"];
    const key = mid.id + (mid.hiddenEst ? "~" : "") + "|" + (fin ? fin.id : "") + (finRho ? ",fr" + finRho : "") +
      (fd ? `|d${fd.dx},${fd.w},${fd.k}${fd.avg != null ? ",a" + fd.avg : ""}${fd.sd ? ",s" + fd.sd : ""}${fd.rho ? ",r" + fd.rho : ""}${fd.dxq ? ",q" + fd.dxq : ""}${fd.anchors ? ",A" + JSON.stringify(fd.anchors) : ""}` : "") +
      (fp ? "|P" + fp : "") + (hasMidUnc ? "|U" : "") + (opts.draws ? "|n" + opts.draws : "") + (hasFinUnc ? "|FU" : "") + (mid.fsemstat ? "|S" + mid.fsemstat.ab + "/" + mid.fsemstat.cuts + "/" + (mid.fsemstat.at || "") : "") + (pen && pen.on ? `|p${pen.d}x${pen.n}${pen.top ? "t" : ""}` : "");
    if (cache && key in cache) return cache[key];

    const N = parseFloat(mid.n) || 0, im = invOf(mid, "r50", binsFn), jf = fin ? invOf(fin, "r50", binsFn) : im;
    if (!N || !im || !jf) return cache ? (cache[key] = null) : null;
    const jfs = fin ? fCols.map(col => invOf(fin, col, binsFn)) : [im];
    const fb = binsFn(fin || mid), ft = fb.reduce((a, b) => a + b.n, 0);
    const mu = fb.reduce((a, b) => a + b.n * (b.lo + 2.5), 0) / ft;

    // Stratified midterm quantiles (0..DRAWS-1) + random normals for copula & pen
    const r = rng(20261024), Z1 = new Float64Array(DRAWS), Z3 = new Float64Array(DRAWS), Z4 = new Float64Array(DRAWS), U2 = new Float64Array(DRAWS), C2 = new Float64Array(DRAWS), uMid = new Float64Array(DRAWS);
    for (let i = 0; i < DRAWS; i++) {
      uMid[i] = (i + 0.5) / DRAWS;
      Z1[i] = PhiInv(uMid[i]);
      const R1 = Math.sqrt(-2 * Math.log(Math.max(r(), 1e-12))), a1 = 2 * Math.PI * r();
      Z3[i] = R1 * Math.cos(a1); Z4[i] = R1 * Math.sin(a1);
      U2[i] = Math.max(1e-9, Math.min(1 - 1e-9, r()));
      // chi2(5) via sum of 2 gamma/norm + 1 norm^2 using 3 uniform draws
      const R2 = Math.sqrt(-2 * Math.log(Math.max(r(), 1e-12))), a2 = 2 * Math.PI * r();
      const R3 = Math.sqrt(-2 * Math.log(Math.max(r(), 1e-12))), a3 = 2 * Math.PI * r();
      const g1 = R2 * Math.cos(a2), g2 = R2 * Math.sin(a2), g3 = R3 * Math.cos(a3), g4 = R3 * Math.sin(a3), g5 = Z4[i];
      C2[i] = Math.max(0.1, g1 * g1 + g2 * g2 + g3 * g3 + g4 * g4 + g5 * g5);
    }

    const achMid = achievableScores(mid.items), achFin = achievableScores((fin || mid).items);
    const Xs = mCols.map(col => {
      const ic = invOf(mid, col, binsFn), a = new Float64Array(DRAWS);
      for (let i = 0; i < DRAWS; i++) {
        const v = ic(uMid[i]);
        a[i] = achMid ? snapScore(v, achMid) : v;
      }
      return a;
    });

    // Correlated performance penalty: lowest kpen students along zPen = 0.5*Z1 + 0.866*Z4
    const kpen = pen && pen.on ? Math.round(pen.n / N * DRAWS) : 0, sh = pen && pen.on ? (pen.k || 4) * pen.d : 0;
    const penFlag = new Uint8Array(DRAWS);
    if (kpen > 0) {
      // pen.top: 수행이 깎인 학생이 중간 점수가 높은 쪽(상위권)에 몰려 있는 과목 — 기본은 낮은 쪽
      const zPen = Array.from({ length: DRAWS }, (_, i) => [0.5 * Z1[i] + 0.8660254 * Z4[i], i]).sort((a, b) => pen.top ? b[0] - a[0] : a[0] - b[0]);
      for (let j = 0; j < kpen; j++) penFlag[zPen[j][1]] = 1;
    }

    // Finite-population strata sizes summing to N - 1
    const G = Math.min(10, Math.max(1, N - 1));
    const strataN = [];
    // 인원을 고르게 나눔 (예전엔 올림해서 앞 그룹에 몰아주고 남는 걸 맨 위 그룹에 줘서, 중간 상위권 인원이 절반으로 세어졌음)
    for (let g = 0; g < G; g++) strataN.push(Math.round((N - 1) * (g + 1) / G) - Math.round((N - 1) * g / G));

    const cutP = fp > 0 ? 1 - fp / N : 2;
    // 정확히 아는 점수-석차(anchors: [[점수, 석차], ...])에 맞추기: 그 점수의 기말 위치(1 - (석차-0.5)/N)에서 모델 점수가 실제 점수가 되도록
    // 위치에 따라 이어지는 보정값을 더함 (맨 위 anchor보다 위는 같은 보정, 맨 아래 anchor 아래로는 0.3 폭에 걸쳐 0으로 줄임)
    const anch = fd && Array.isArray(fd.anchors) && fd.anchors.length && !fin ? fd.anchors.map(([sc, rk]) => [1 - (rk - 0.5) / N, sc]).sort((a, b) => a[0] - b[0]) : null;
    const anchorShift = (AD, q) => {
      if (q >= AD[AD.length - 1][0]) return AD[AD.length - 1][1];
      if (q < AD[0][0]) return AD[0][1] * Math.max(0, Math.min(1, (q - (AD[0][0] - 0.3)) / 0.3));
      let j = 1; while (AD[j][0] < q) j++;
      const t = (q - AD[j - 1][0]) / (AD[j][0] - AD[j - 1][0] || 1);
      return AD[j - 1][1] + t * (AD[j][1] - AD[j - 1][1]);
    };
    const anchorDeltas = (dx, k) => anch ? anch.map(([qa, sc]) => [qa, sc - (mu + k * (jfs[0](qa) - mu) + dx + (fd.dxq ? dxqAt(fd.dxq, 1 - qa) - fd.dx : 0))]) : null;
    // 표준편차를 아는 과목(diff.sd): 가장 낮은 anchor 점수 sc 아래만 0~sc 안에서 순서를 지킨 채 다시 펴서 평균·표준편차를 맞춤 (sc 위는 그대로)
    let warp = null;
    const logit = t => Math.log(t / (1 - t));
    const makeWarp = (sc, a, b) => y => y >= sc || y <= 0 ? y : sc / (1 + Math.exp(-(a + b * logit(y / sc))));
    const evalY = (Y, PU, Q, dx, k) => {
      const out = new Float64Array(DRAWS); let sum = 0;
      const AD = anchorDeltas(dx, k);
      for (let i = 0; i < DRAWS; i++) {
        let y = Math.max(0, Math.min(100, mu + k * (Y[i] - mu) + dx + (Q ? Q[i] : 0) + (AD ? anchorShift(AD, PU[i]) : 0)));
        if (fp > 0) y = PU[i] >= cutP ? 100 : Math.min(99.5, y);
        if (warp) y = warp(y);
        if (achFin && !fin) y = snapScore(y, achFin);
        out[i] = y; sum += y;
      }
      return { out, mean: sum / DRAWS };
    };

    const lowerTail = !!(fd && fd.dx < -3);
    const sets = [], calByK = {};
    if (anch && fd.sd > 0 && fd.avg != null) {
      const AD = anchorDeltas(fd.dx, fd.k), sc = anch[0][1], base = [];
      for (let r = 1; r <= N; r++) {
        const q = 1 - (r - 0.5) / N;
        const y = Math.max(0, Math.min(100, mu + fd.k * (jfs[0](q) - mu) + fd.dx + (fd.dxq ? dxqAt(fd.dxq, 1 - q) - fd.dx : 0) + anchorShift(AD, q)));
        base.push(fp > 0 ? (r <= fp ? 100 : Math.min(99.5, y)) : y);
      }
      const stat = f => { const v = base.map(f), m = v.reduce((x, y) => x + y, 0) / N; return [m, Math.sqrt(v.reduce((x, y) => x + (y - m) ** 2, 0) / N)]; };
      const aFor = b => { let lo = -8, hi = 8; for (let it = 0; it < 40; it++) { const a = (lo + hi) / 2; if (stat(makeWarp(sc, a, b))[0] < fd.avg) lo = a; else hi = a; } return (lo + hi) / 2; };
      let lo = 0.3, hi = 4;
      for (let it = 0; it < 30; it++) { const b = (lo + hi) / 2; if (stat(makeWarp(sc, aFor(b), b))[1] < fd.sd) lo = b; else hi = b; }
      const b = (lo + hi) / 2;
      warp = makeWarp(sc, aFor(b), b);
    }
    for (let ri = 0; ri < rhos.length; ri++) {
      const rho = rhos[ri], c = Math.sqrt(1 - rho * rho);
      const theta = Math.max(0.2, 2 * rho / Math.max(0.05, 1 - rho));
      const PU = new Float64Array(DRAWS), Q = fd && fd.dxq ? new Float64Array(DRAWS) : null;
      for (let i = 0; i < DRAWS; i++) {
        let pu;
        const m = i & 3;
        if (m === 0) {
          // Student-t(df=5) copula
          const tZ = (rho * Z1[i] + c * Z3[i]) * Math.sqrt(5 / C2[i]);
          pu = t5Cdf(tZ);
        } else if (m === 1) {
          // Asymmetric tail Clayton (lower tail for killer exams, upper tail otherwise)
          const u1 = lowerTail ? uMid[i] : 1 - uMid[i];
          const v = U2[i];
          const u2 = Math.pow(Math.pow(u1, -theta) * (Math.pow(v, -theta / (1 + theta)) - 1) + 1, -1 / theta);
          pu = Math.max(1e-9, Math.min(1 - 1e-9, lowerTail ? u2 : 1 - u2));
        } else {
          // Gaussian copula (50%)
          pu = Phi(rho * Z1[i] + c * Z3[i]);
        }
        PU[i] = pu;
        if (Q) Q[i] = dxqAt(fd.dxq, 1 - pu) - fd.dx;
      }
      for (let fi = 0; fi < fCols.length; fi++) {
        const jfCur = jfs[fi], Y = new Float64Array(DRAWS);
        for (let i = 0; i < DRAWS; i++) {
          const yRaw = jfCur(PU[i]);
          Y[i] = achFin && fin ? snapScore(yRaw, achFin) : yRaw;
        }
        for (let ki = 0; ki < scales.length; ki++) {
          const k = scales[ki];
          let calDelta = 0;
          if (fd && fd.avg != null && !warp) {
            let loD = -25, hiD = 25;
            for (let it = 0; it < 16; it++) {
              const midD = (loD + hiD) / 2;
              if (evalY(Y, PU, Q, fd.dx + midD, k).mean < fd.avg) loD = midD; else hiD = midD;
            }
            calDelta = (loD + hiD) / 2;
          }
          if (!(k in calByK)) calByK[k] = shifts[shifts.length >> 1] + calDelta;
          for (let di = 0; di < shifts.length; di++) {
            const dx0 = shifts[di], dx = dx0 + calDelta, yArr = evalY(Y, PU, Q, dx, k).out;
            for (let xi = 0; xi < Xs.length; xi++) {
              const X = Xs[xi], s = new Float64Array(DRAWS), strata = [];
              const chunk = DRAWS / G;
              for (let g = 0; g < G; g++) {
                const st = new Float64Array(chunk), off = g * chunk;
                for (let j = 0; j < chunk; j++) {
                  const idx = off + j, val = X[idx] + yArr[idx] - (penFlag[idx] ? sh : 0);
                  s[idx] = val; st[j] = val;
                }
                strata.push(st.sort());
              }
              sets.push({
                s: s.sort(), strata, rho, dx, dx0, k, mCol: mCols[xi], fCol: fCols[fi],
                w: wAt(rhos.length, ri) * wAt(fCols.length, fi) * wAt(scales.length, ki) * wAt(shifts.length, di) * wAt(Xs.length, xi)
              });
            }
          }
        }
      }
    }

    // 학기말 실제 분포(mid.fsemstat = {ab:[A,B,C,D,E 비율%], cuts:[A/B,B/C,C/D,D/E]})가 있으면 모형의 모양은 두고 성취도 경계 위치를 실제에 맞춤
    // (남들의 수행 감점까지 반영됨). 합계 눈금으로 바꿔 두므로 내 점수(중간+기말+KW×수행 감점)와 그대로 비교됨
    if (mid.fsemstat && sets.length) {
      const st = mid.fsemstat, K = 200 / ((mid.wt && mid.wt.written) || 50), P = (mid.wt && mid.wt.perf) || 50;
      for (const set of sets) {
        const L = set.s.length, pts = [];
        // [위에서부터의 누적 비율, 그 자리의 학기말 원점수]: 성취도 경계 + 정확히 아는 학기말 석차(st.at = [[원점수, 석차], ...])
        const known = [];
        let cum = 0, prev = 0;
        for (let i = 0; i < 4; i++) {
          cum += st.ab[i] / 100;
          if (cum - prev < 0.005 || cum > 0.995) continue;
          prev = cum;
          known.push([cum, st.cuts[i] - 0.5]);
        }
        for (const [raw, rk] of st.at || []) known.push([(rk - 0.5) / N, raw]);
        known.sort((a, b) => b[0] - a[0]);   // 낮은 점수부터
        for (const [c, raw] of known) pts.push([set.s[Math.min(L - 1, Math.floor((1 - c) * L))], K * (raw - P)]);
        if (!pts.length) continue;
        for (let i = 1; i < pts.length; i++) pts[i][0] = Math.max(pts[i][0], pts[i - 1][0] + 1e-6);
        const lo = pts[0], hi = pts[pts.length - 1];
        const map = x => {
          if (x <= lo[0]) return lo[0] > 0 ? x * lo[1] / lo[0] : x;
          if (x >= hi[0]) return hi[0] >= 200 ? hi[1] : hi[1] + (x - hi[0]) / (200 - hi[0]) * (200 - hi[1]);
          let j = 1; while (pts[j][0] < x) j++;
          return pts[j - 1][1] + (x - pts[j - 1][0]) / (pts[j][0] - pts[j - 1][0]) * (pts[j][1] - pts[j - 1][1]);
        };
        for (const arr of [set.s, ...set.strata]) for (let i = 0; i < arr.length; i++) arr[i] = map(arr[i]);
      }
    }

    const k0 = scales[scales.length >> 1], s0 = shifts[shifts.length >> 1];
    const calDxc = k => (k in calByK ? calByK[k] : s0);
    const mb = binsFn(mid), mt = mb.reduce((a, b) => a + b.n, 0);
    const above = x => {
      if (Array.isArray(mid.rx) && Array.isArray(mid.r50) && mid.rx.length === mid.r50.length && mid.rx.length > 2) {
        const rx = mid.rx, r50 = mid.r50, n = rx.length;
        if (x <= rx[0]) return r50[0];
        if (x >= rx[n - 1]) return r50[n - 1];
        let a = 0, b = n - 1;
        while (a + 1 < b) { const c = (a + b) >> 1; if (rx[c] <= x) a = c; else b = c; }
        const span = rx[b] - rx[a];
        return span > 1e-9 ? r50[a] + (x - rx[a]) / span * (r50[b] - r50[a]) : r50[b];
      }
      return N * mb.reduce((a, b) => a + (x <= b.lo ? b.n : x < b.lo + 5 ? b.n * (b.lo + 5 - x) / 5 : 0), 0) / mt;
    };
    const finScore = (rr, dx = calDxc(k0), k = k0) => {
      if (fp > 0 && rr <= fp) return 100;
      const q = Math.max(0, Math.min(1, 1 - (rr - 0.5) / N));
      const baseQ = jf(q);
      const qAdj = fd && fd.dxq ? dxqAt(fd.dxq, 1 - q) - fd.dx : 0;
      const AD = anchorDeltas(dx, k);
      const aAdj = AD ? anchorShift(AD, q) : 0;
      const y = Math.max(0, Math.min(100, mu + k * (baseQ - mu) + dx + qAdj + aAdj));
      const z = fp > 0 ? Math.min(99.5, y) : y;
      return warp ? warp(z) : z;
    };
    const finRank = (x, dx = calDxc(k0), k = k0) => {
      if (fp > 0 && x >= 99.95) return 1;
      let a = fp > 0 ? fp + 1 : 1, b = N;
      if (a > b) return N;
      if (finScore(a, dx, k) <= x) return a;
      if (finScore(b, dx, k) > x) return b;
      while (a < b) { const c = (a + b) >> 1; if (finScore(c, dx, k) <= x) b = c; else a = c + 1; }
      return a;
    };
    const res = {
      key, sets, strataN, rhos, N, mu, above, finScore, finRank, scoreAtRank: finScore,
      calDxc, shifts, scales, k0, dxc: calDxc(k0), dxc0: s0, fd,
      known: ((mid.fsemstat && mid.fsemstat.at) || []).map(([raw, rk]) => [200 / ((mid.wt && mid.wt.written) || 50) * (raw - ((mid.wt && mid.wt.perf) || 50)), rk]),
      R: [0.10, 0.34, 0.66, 0.90].map(q => Math.floor(q * N + 0.5))
    };
    if (cache) cache[key] = res;
    return res;
  }

  // 아는 학기말 석차(M.known = [[합계, 석차], ...])보다 낮은 점수면 그 석차보다 뒤인 것이 확실함
  const rankFloor = (M, s) => (M.known || []).reduce((f, [v, r]) => (s < v - 0.05 ? Math.max(f, r + 1) : f), 1);

  function semProbs(M, s, sets = M.sets) {
    const out = [0, 0, 0, 0, 0], tw = sets.reduce((a, x) => a + (x.w ?? 1), 0);
    for (const set of sets) {
      const wt = (set.w ?? 1) / tw;
      if (set.strata && M.strataN) {
        const pmf = strataPmf(M.N, set.strata.map(st => semP(st, s)), M.strataN);
        let c = 0, prev = 0, g = 0;
        for (let k = 0; k < M.N; k++) {
          c += pmf[k];
          while (g < 4 && k + 1 === M.R[g]) {
            out[g] += (c - prev) * wt;
            prev = c; g++;
          }
        }
        out[4] += (1 - prev) * wt;
      } else {
        const p = semP(set.s, s), cums = binomCdfs(M.R, M.N - 1, p);
        let prev = 0;
        for (let g = 0; g < 5; g++) {
          const cum = g < 4 ? cums[g] : 1;
          out[g] += (cum - prev) * wt; prev = cum;
        }
      }
    }
    const floor = rankFloor(M, s);
    for (let g = 0; g < 4; g++) if (M.R[g] < floor) { out[g + 1] += out[g]; out[g] = 0; }
    return out;
  }

  function semRankForScore(M, s) {
    const ws = M.sets.map(x => x.w ?? 1);
    const items = M.sets.map(set => set.strata && M.strataN
      ? { strataPmf: strataPmf(M.N, set.strata.map(st => semP(st, s)), M.strataN) }
      : semP(set.s, s));
    const r = semRank(M.N, items, ws), f = rankFloor(M, s);
    return f > 1 ? { ...r, lo: Math.max(f, r.lo), mid: Math.max(f, r.mid), hi: Math.max(f, r.hi) } : r;
  }

  function sensOf(v, ws = null) {
    const tw = ws ? ws.reduce((a, b) => a + b, 0) : v.length;
    const W = ws ? ws.map(w => w / tw) : v.map(() => 1 / v.length);
    const lo = wq(v, W, 0.05), hi = wq(v, W, 0.95);
    return hi - lo >= 0.06 ? [lo, hi] : null;
  }

  // Variance attribution: share of variance in p1 explained by diff (dx0,k), rho, and mid distribution
  function attrOf(sets, p1s) {
    const tw = sets.reduce((a, x) => a + (x.w ?? 1), 0) || 1;
    let mu = 0;
    for (let i = 0; i < sets.length; i++) mu += p1s[i] * (sets[i].w ?? 1) / tw;
    const varBy = keyFn => {
      const grp = {};
      for (let i = 0; i < sets.length; i++) {
        const k = keyFn(sets[i]), w = (sets[i].w ?? 1) / tw;
        if (!grp[k]) grp[k] = [0, 0];
        grp[k][0] += w * p1s[i]; grp[k][1] += w;
      }
      const keys = Object.keys(grp);
      if (keys.length <= 1) return 0;
      let v = 0;
      for (const k of keys) { const m = grp[k][0] / grp[k][1]; v += grp[k][1] * (m - mu) * (m - mu); }
      return v;
    };
    const vDiff = varBy(s => `${s.dx0}|${s.k}|${s.fCol || "r50"}`);
    const vRho = varBy(s => String(s.rho));
    const vMid = varBy(s => String(s.mCol || "r50"));
    const tot = vDiff + vRho + vMid;
    if (tot < 1e-6) return null;
    return {
      diff: Math.round(vDiff / tot * 100),
      rho: Math.round(vRho / tot * 100),
      mid: Math.round(vMid / tot * 100)
    };
  }

  // Correlated cross-subject GPA range (default rhoSub = 0.5)
  function avgRange(graded, weighted, rhoSub = 0.5) {
    if (!graded.some(x => x.dist && !x.dist.fixed)) return null;
    const r = rng(7), K = 3000, out = new Float64Array(K);
    const w = graded.map(x => weighted ? parseFloat(x.d.cr) || 0 : 1), W = w.reduce((a, b) => a + b, 0) || 1;
    const a = Math.sqrt(rhoSub), b = Math.sqrt(1 - rhoSub);
    for (let k = 0; k < K; k++) {
      const zc = PhiInv(Math.max(1e-6, Math.min(1 - 1e-6, r())));
      let sum = 0;
      for (let i = 0; i < graded.length; i++) {
        const x = graded[i], p = x.dist ? x.dist.p : null;
        let gi = 0;
        if (!p) gi = x.g.n - 1;
        else {
          let u = Phi(a * zc + b * PhiInv(Math.max(1e-6, Math.min(1 - 1e-6, r()))));
          while (gi < 4 && u > p[gi]) { u -= p[gi]; gi++; }
        }
        sum += (gi + 1) * w[i];
      }
      out[k] = sum / W;
    }
    out.sort();
    return [out[Math.floor(K * 0.05)], out[Math.floor(K * 0.95)]];
  }

  return {
    PAIR, RHOS, SHIFTS, SCALES, DRAWS: DRAWS0,
    wq, wmed, wAt, rng, Phi, PhiInv, lfact, binomCdfs, strataPmf,
    achievableScores, snapScore, invOf, dxqAt,
    semP, semRank, semModel, semProbs, semRankForScore, sensOf, attrOf, avgRange
  };
});
