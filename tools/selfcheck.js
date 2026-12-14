// 자체 검증: 사이트 모델이 쓰는 방식(중간 분포 + 상관 + 기말 난이도)으로 가상의 반을 만들어 놓고,
// 모델이 낸 석차 90% 범위·등급 확률이 그 반에서 실제로 맞는지 본다.
//   node tools/selfcheck.js [반 수=30] [반당 학생 수=40]
// (중간 점수는 실제 중간 분포의 분위수 격자로 고정, 기말만 상관을 두고 무작위 — 실제 반과 같은 상황)
// 'in'   : 참값을 모델 자신의 가정(코퓰라 혼합: t 25% · 클레이튼 25% · 가우시안 50%, 허용 범위 안 모수)으로 만듦 → 여기서 안 맞으면 계산 코드 오류
// 'gauss': 같은 모수인데 꼬리 상관이 없는 순수 가우시안 세상 → 코퓰라 혼합 가정이 틀렸을 때의 영향
// 'out'  : 모델 가정대로이되 모수(상관·난이도·퍼짐)가 허용 범위보다 넓음
const fs = require('fs'), path = require('path');
const S = require(path.join(__dirname, '..', 'sem_core.js'));
const cuts = JSON.parse(fs.readFileSync(path.join(__dirname, '..', 'cuts.json'), 'utf8'));
const binsOf = d => d && Array.isArray(d.hist) && d.hist.length ? d.hist.map((n, i) => ({ lo: i * 5, n })) : null;
const nClass = +process.argv[2] || 30, nStu = +process.argv[3] || 40, only = process.argv[4] || '';   // 네 번째 인자: 과목 이름 일부만 검사
const rng = S.rng(777), U = (a, b) => a + (b - a) * rng();
const gauss = () => S.PhiInv(Math.min(1 - 1e-9, Math.max(1e-9, rng())));
for (const f of cuts.subjects) if (S.PAIR[f.exam]) {
  const m = cuts.subjects.find(x => x.exam === S.PAIR[f.exam] && x.subject === f.subject);
  if (m) { if (f.diff) m.fdiff = f.diff; if (f.perfect) m.fperfect = parseInt(f.perfect) || 0; }
}
const res = { in: [], gauss: [], out: [] };
const t5 = t => { const th = Math.atan(t / Math.sqrt(5)), s = Math.sin(th), c = Math.cos(th); return Math.max(0, Math.min(1, 0.5 + (th + s * c * (1 + (2 / 3) * c * c)) / Math.PI)); };
for (const fin of cuts.subjects) {
  if (!S.PAIR[fin.exam] || (only && !fin.subject.includes(only))) continue;
  const mid = cuts.subjects.find(x => x.exam === S.PAIR[fin.exam] && x.subject === fin.subject); if (!mid) continue;
  const real = !!binsOf(fin);
  let M; try { M = S.semModel(mid, real ? fin : null, { binsOf }); } catch { continue; } if (!M) continue;
  const N = M.N, R = M.R, fd = real ? null : mid.fdiff, im = S.invOf(mid, 'r50', binsOf), jf = real ? S.invOf(fin, 'r50', binsOf) : im;
  const mu = (() => { const b = binsOf(real ? fin : mid); const t = b.reduce((a, x) => a + x.n, 0); return b.reduce((a, x) => a + x.n * (x.lo + 2.5), 0) / t; })();
  for (const mode of ['in', 'gauss', 'out']) {
    const widen = mode === 'out' ? 1.8 : 1;
    for (let c = 0; c < nClass; c++) {
      const rho = fd && fd.rho ? U(Math.min(...fd.rho), Math.max(...fd.rho)) : mode !== 'out' ? U(0.65, 0.9) : U(0.45, 0.97);
      const dx = fd ? fd.dx + U(-fd.w, fd.w) * widen : 0, k = fd ? fd.k * U(0.88, 1.12) ** widen : 1;
      const mids = [], fins = [];
      for (let i = 0; i < N; i++) {
        const um = (i + 0.5) / N, z1 = S.PhiInv(um), z3 = gauss(), cc = Math.sqrt(1 - rho * rho);
        let uf = S.Phi(rho * z1 + cc * z3);
        if (mode !== 'gauss') {   // sem_core.js의 코퓰라 혼합과 같은 방식
          const r0 = rng();
          if (r0 < 0.25) { const chi = Array.from({ length: 5 }, gauss).reduce((a, x) => a + x * x, 0); uf = t5((rho * z1 + cc * z3) * Math.sqrt(5 / Math.max(0.1, chi))); }
          else if (r0 < 0.5) { const th = Math.max(0.2, 2 * rho / Math.max(0.05, 1 - rho)), low = !!(fd && fd.dx < -3), u1 = low ? um : 1 - um, v = Math.max(1e-9, Math.min(1 - 1e-9, rng())), u2 = Math.pow(Math.pow(u1, -th) * (Math.pow(v, -th / (1 + th)) - 1) + 1, -1 / th); uf = Math.max(1e-9, Math.min(1 - 1e-9, low ? u2 : 1 - u2)); }
        }
        mids.push(im(um)); fins.push(real ? jf(uf) : Math.max(0, Math.min(100, mu + k * (jf(uf) - mu) + dx)));
      }
      const tot = mids.map((x, i) => x + fins[i]);
      for (let j = 0; j < nStu; j++) {
        const i = Math.floor(rng() * N), t = tot[i], rank = 1 + tot.reduce((a, x) => a + (x > t + 1e-9 ? 1 : 0), 0);
        const gp = S.semProbs(M, t), rk = S.semRankForScore(M, t);
        res[mode].push({ sub: fin.subject, rank, g: rank <= R[0] ? 1 : rank <= R[1] ? 2 : rank <= R[2] ? 3 : rank <= R[3] ? 4 : 5, p1: gp[0], p12: gp[0] + gp[1], cov: rk.lo <= rank && rank <= rk.hi, below: rank < rk.lo, above: rank > rk.hi, mid: rk.mid, err: Math.abs(rk.mid - rank), sg: rk.mid - rank });
      }
    }
  }
}
const ece = (v, pf, yf) => { let e = 0; for (let b = 0; b < 10; b++) { const g = v.filter(x => pf(x) >= b / 10 && (pf(x) < (b + 1) / 10 || b === 9)); if (g.length) e += g.length / v.length * Math.abs(g.reduce((a, x) => a + yf(x), 0) / g.length - g.reduce((a, x) => a + pf(x), 0) / g.length); } return e; };
for (const mode of ['in', 'gauss', 'out']) {
  const v = res[mode], n = v.length, pc = x => (100 * x).toFixed(1) + '%';
  console.log(`\n[${{ in: '모델 가정 그대로(자체 일관성)', gauss: '꼬리 상관 없는 가우시안 세상', out: '모수가 허용 범위보다 넓음' }[mode]}] 예측 ${n}건`);
  console.log(`  석차 90% 범위 적중 ${pc(v.filter(x => x.cov).length / n)} (아래로 벗어남 ${pc(v.filter(x => x.below).length / n)} · 위로 ${pc(v.filter(x => x.above).length / n)}), 가운데 오차 평균 ${(v.reduce((a, x) => a + x.err, 0) / n).toFixed(1)}등`);
  console.log(`  1등급 확률 ECE ${ece(v, x => x.p1, x => +(x.g === 1)).toFixed(3)} · 1~2등급 확률 ECE ${ece(v, x => x.p12, x => +(x.g <= 2)).toFixed(3)}`);
  console.log(`  가운데 등수 − 실제 등수 평균 ${(v.reduce((a, x) => a + x.sg, 0) / n).toFixed(2)}등 (+면 모델이 더 나쁜 등수로 예측)`);
  if (only) { const bk = [[1, 23], [24, 77], [78, 150], [151, 999]]; console.log('  실제 등수 구간별 적중·편향: ' + bk.map(([a, b]) => { const g = v.filter(x => x.rank >= a && x.rank <= b); return g.length ? `${a}~${b}등 ${pc(g.filter(x => x.cov).length / g.length)}(편향 ${(g.reduce((q, x) => q + x.sg, 0) / g.length).toFixed(1)}, 위로 ${pc(g.filter(x => x.above).length / g.length)})` : ''; }).join(' · ')); }
  const by = {}; v.forEach(x => (by[x.sub] ||= []).push(x));
  console.log('  과목별 적중: ' + Object.entries(by).map(([s, a]) => `${s} ${pc(a.filter(x => x.cov).length / a.length)}(편향 ${(a.reduce((q, x) => q + x.sg, 0) / a.length).toFixed(1)})`).join(' · '));
}
