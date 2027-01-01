// 사이트 기능 점검 (Playwright). 하나라도 실패하면 종료 코드 1.
// 실행: tools/tests/run.sh   (또는 서버를 띄운 뒤 BASE=http://localhost:8765/ node tools/tests/smoke.js)
// 실제 cuts.json 값에 기대는 검사(예: 화법과 언어 73.1점 → 2등급 확정)는 컷이 바뀌면 같이 고쳐야 함
const { chromium } = require('playwright');
const fs = require('fs'), path = require('path');
const BASE = process.env.BASE || 'http://localhost:8765/';
const ROOT = path.join(__dirname, '..', '..');

const results = [];
const check = (name, ok, info = '') => { results.push({ name, ok: !!ok, info }); console.log(`${ok ? '✓' : '✗'} ${name}${info ? ' — ' + info : ''}`); };

// 새 페이지: 저장값을 깨끗이 하고 원하는 값만 넣음
// prep: true → 기말 과목이 아직 없는 '준비 중' 상태로 열기 (기말 목표 계산기 점검용. 실제 cuts.json엔 기말 과목이 들어 있음)
async function open(b, { width = 375, store = {}, scheme = 'light', reduce = 'no-preference', url = '', prep = false, keepDefault = false } = {}) {
  const ctx = await b.newContext({ viewport: { width, height: 900 }, colorScheme: scheme, reducedMotion: reduce, acceptDownloads: true });
  const p = await ctx.newPage(); p.errs = [];
  p.on('pageerror', e => p.errs.push(e.message));
  if (prep) await p.route('**/cuts.json', async r => { const j = JSON.parse(fs.readFileSync(path.join(ROOT, 'cuts.json'), 'utf8')); j.subjects = j.subjects.filter(x => !/기말$/.test(x.exam)); await r.fulfill({ contentType: 'application/json', body: JSON.stringify(j) }); });
  await p.addInitScript(s => { if (!sessionStorage.getItem('__t')) { sessionStorage.setItem('__t', 1); localStorage.clear(); for (const [k, v] of Object.entries(s)) localStorage.setItem(k, v); } }, store);
  await p.goto(BASE + url); await p.waitForSelector(url.includes('updates') ? '.day' : '.row', { state: 'attached' });
  // 첫 화면은 기말이 기본이라, 기존 테스트가 보던 중간 탭으로 맞춰 둠 (keepDefault면 그대로)
  if (!keepDefault && !prep && !url) { await p.click('[data-exam="2026 2학기 중간"]'); await p.waitForTimeout(150); }
  return p;
}
const scores = o => JSON.stringify(Object.fromEntries(Object.entries(o).map(([k, v]) => [k, { my: v }])));
const sel = a => JSON.stringify(a);
const rowOf = (p, name) => p.evaluateHandle(n => [...document.querySelectorAll('.row')].find(e => e.innerText.includes(n)), name);
const scrollW = p => p.evaluate(() => document.documentElement.scrollWidth);

(async () => {
  const b = await chromium.launch();

  // 1. 데이터 파일
  const cuts = JSON.parse(fs.readFileSync(path.join(ROOT, 'cuts.json'), 'utf8'));
  const upd = JSON.parse(fs.readFileSync(path.join(ROOT, 'updates.json'), 'utf8'));
  check('cuts.json: 과목마다 id·exam·subject·c(4칸)', cuts.subjects.every(s => s.id && s.exam && s.subject && Array.isArray(s.c) && s.c.length === 4));
  check('cuts.json: 추정 컷(?)마다 90% 범위', cuts.subjects.every(s => s.c.every((v, i) => !String(v).includes('?') || (s.cut_ranges || {})[i + 1])));
  check('updates.json: 항목마다 시각·종류·제목', upd.items.every(i => !isNaN(new Date(i.at)) && ['data', 'feature'].includes(i.kind) && i.title));
  check('updates.json: 미래 시각 없음', upd.items.every(i => new Date(i.at) <= new Date(Date.now() + 5 * 60e3)));

  // 2. 화면 폭마다 오류·가로 넘침·말풍선
  for (const width of [360, 375, 414]) {
    const p = await open(b, { width, store: { 'gradecut-my-electives': sel(['물질과 에너지', '역학과 에너지', '경제']), 'gradecut-my-scores': scores({ '2026-2mid-chem': '48', '2026-2mid-calc': '88.4', '2026-2mid-hwaeon': '73.1' }) } });
    await p.waitForTimeout(2900);
    let worst = await scrollW(p);
    for (const el of await p.$$('[data-tip]')) { if (!(await el.isVisible())) continue; await el.focus(); worst = Math.max(worst, await scrollW(p)); }
    check(`${width}px: 가로 넘침 없음(말풍선 포함)`, worst <= width, `최대 ${worst}`);
    check(`${width}px: 콘솔 오류 없음`, !p.errs.length, p.errs.join(' / '));
    await p.context().close();
  }

  // 3. 등급 확률·확정·입력 검사
  {
    const p = await open(b, { reduce: 'reduce', store: { 'gradecut-my-electives': sel(['물질과 에너지']), 'gradecut-my-scores': scores({ '2026-2mid-chem': '52', '2026-2mid-hwaeon': '73.1' }) } });
    const chem = await rowOf(p, '물질과'), hw = await rowOf(p, '화법과');
    check('화학 52점(3·4등급 사이): 등급 확률 표시', /\d+%\s*\d등급일 확률/.test(await chem.$eval('.gprob', e => e.innerText.replace(/\n/g, ' '))));
    const q = await (await rowOf(p, '미적분')).$eval('.quota', e => e.textContent.replace(/\s+/g, ' ')).catch(() => '');
    const mr = await rowOf(p, '미적분');
    check('카드: 자세히 보기는 처음에 접힘(막대·등급별 인원·분포 숨김)', await mr.$eval('details.more', e => !e.open) && await mr.$eval('.strip', e => !e.checkVisibility({ contentVisibilityAuto: true, visibilityProperty: true })) && await chem.$eval('.gprob', e => e.offsetHeight > 0));
    await mr.$eval('details.more > summary', e => e.click()); await p.waitForTimeout(200);
    check('카드: 펼치면 막대·등급별 인원 보임', await mr.$eval('.strip', e => e.checkVisibility({ contentVisibilityAuto: true, visibilityProperty: true })) && await mr.$eval('.quota', e => e.checkVisibility({ contentVisibilityAuto: true, visibilityProperty: true })));
    await p.fill('#my-2026-2mid-calc', '90'); await p.press('#my-2026-2mid-calc', 'Enter'); await p.waitForTimeout(500);
    check('카드: 점수를 바꿔도(다시 그려도) 펼침 유지', await (await rowOf(p, '미적분')).$eval('details.more', e => e.open));
    check('등급별 인원: 227명 → 1등급 1~23등 · 5등급 205~227등', /1등급 1~23등/.test(q) && /2등급 24~77등/.test(q) && /4등급 151~204등/.test(q) && /5등급 205~227등/.test(q), q.slice(0, 120));
    check('화법과 언어 73.1점: 2등급 확정', /2등급\s*확정/.test(await hw.$eval('.gprob', e => e.innerText.replace(/\n/g, ' '))));
    check('확정에도 확률 막대(100%)', (await hw.$$('.gprob .sp-bar i')).length === 5);
    await p.fill('#my-2026-2mid-chem', '150'); await p.press('#my-2026-2mid-chem', 'Enter'); await p.waitForTimeout(150);
    check('150점: 빨간 칸 + 계산 안 함', await p.$eval('#my-2026-2mid-chem', e => e.classList.contains('bad')) && !(await (await rowOf(p, '물질과')).$('.gprob')));
    await p.fill('#my-2026-2mid-chem', '-5'); await p.press('#my-2026-2mid-chem', 'Enter'); await p.waitForTimeout(150);
    check('-5점: 5점으로 읽지 않음', await p.$eval('#my-2026-2mid-chem', e => e.classList.contains('bad')));
    check('요약 카드: 평균 등급', await p.$eval('#summary', e => !e.hidden && /평균 등급/.test(e.innerText)));
    await p.context().close();
  }

  // 3b. 나올 수 없는 점수: 문항 배점의 합으로 못 만드는 점수, 알려진 인원과 안 맞는 점수
  {
    const p = await open(b, { store: { 'gradecut-my-electives': sel(['물질과 에너지', '역학과 에너지']), 'gradecut-my-scores': scores({ '2026-2mid-chem': '52.1', '2026-2mid-physics': '96.3', '2026-2mid-calc': '94.5' }) } });
    const bad = id => p.$eval(`#my-${id}`, e => e.classList.contains('bad'));
    const msg = async name => (await (await rowOf(p, name)).$eval('.badmsg', e => e.textContent).catch(() => ''));
    check('물질과 에너지 52.1점: 배점으로 못 만드는 점수는 빨간 칸', await bad('2026-2mid-chem') && /나올 수 없는 점수/.test(await msg('물질과')) && /52 · 52\.5/.test(await msg('물질과')), await msg('물질과'));
    check('역학과 에너지 96.3점: 100점 1명·95.8점 2등이면 그 사이는 없음', await bad('2026-2mid-physics') && /95\.8점과 99\.5점 사이에는 아무도 없어요/.test(await msg('역학')), await msg('역학'));
    check('미적분I 94.5점(실제 점수)은 그대로 통과', !(await bad('2026-2mid-calc')));
    check('나올 수 없는 점수는 계산에 안 씀(요약에 없음)', await p.$eval('#summary', e => e.hidden || !/물질|역학/.test(e.innerText)));
    await p.fill('#my-2026-2mid-physics', '95.8'); await p.press('#my-2026-2mid-physics', 'Enter'); await p.waitForTimeout(300);
    check('역학과 에너지 95.8점(실제 2등 점수)은 통과', !(await bad('2026-2mid-physics')));
    await p.context().close();
  }

  // 3c. 성적표로 확실히 아는 점수는 학교 석차 그대로 (계산에 안 맡김): 동석차 있어도 학교 표시와 같게
  {
    const p = await open(b, { reduce: 'reduce', store: { 'gradecut-my-electives': sel(['물질과 에너지', '세포와 물질대사']), 'gradecut-my-scores': scores({ '2026-2mid-chem': '95', '2026-2mid-english': '83.9', '2026-2mid-bio': '96.8', '2026-2mid-calc': '94.5' }) } });
    const rk = async name => (await (await rowOf(p, name)).$eval('.rk', e => e.innerText.replace(/\s+/g, ' ')));
    const r1 = await rk('물질과'), r2 = await rk('영어'), r3 = await rk('세포'), r4 = await rk('미적분');
    check('확실한 석차: 물질과 에너지 95.0점 = 12등, 영어 83.9점 = 52등', /^12등/.test(r1) && /^52등/.test(r2), r1 + ' | ' + r2);
    check('확실한 석차: 세포와 물질대사 96.8점 = 4등(동석차 2), 미적분I 94.5점 = 8등(동석차 3)', /^4등/.test(r3) && /^8등/.test(r4), r3 + ' | ' + r4);
    await p.context().close();
  }

  // 3e. 아깝다!/턱걸이: 확정 컷 기준으로 다음 등급까지 모자란 점수, 지금 등급 컷에서 아슬아슬한 점수
  {
    const p = await open(b, { store: { 'gradecut-my-electives': sel(['물질과 에너지']), 'gradecut-my-scores': scores({ '2026-2mid-hwaeon': '74.6', '2026-2mid-english': '76.5', '2026-2mid-chem': '95.5' }) } });
    const near = await p.$eval('.sum-near', e => e.innerText.replace(/\s+/g, ' ')).catch(() => '');
    check('아깝다!: 화법과 언어 74.6점 → 1등급까지 0.4점', /화법과 언어 1등급까지 0\.4점/.test(near), near);
    check('턱걸이: 영어 76.5점(2컷 76.2) → 2등급 컷 +0.3점', /영어II 2등급 컷 \+0\.3점/.test(near), near);
    await p.context().close();
  }

  // 4. 값이 바뀌면 이어서 움직임 (확률 막대 칸 합 100%, 중간값 존재)
  {
    const p = await open(b, { width: 390, store: { 'gradecut-my-electives': '[]', 'gradecut-my-scores': scores({ '2026-2mid-hwaeon': '73.1' }) } });
    await p.waitForTimeout(2900);
    // 화면을 그릴 때마다(rAF) 페이지 안에서 재서, 느린 CI에서도 움직이는 중간값을 놓치지 않음
    await p.evaluate(() => { window.__seq = []; const tick = () => {
      const bar = [...document.querySelectorAll('.row')].find(e => e.innerText.includes('화법'))?.querySelector('.gprob .sp-bar'), W = bar?.getBoundingClientRect().width;
      if (W) window.__seq.push([...bar.children].map(i => i.getBoundingClientRect().width / W * 100));
      if (window.__seq.length < 600) requestAnimationFrame(tick); }; tick(); });
    await p.fill('[data-score="2026-2mid-hwaeon"]', '56'); await p.press('[data-score="2026-2mid-hwaeon"]', 'Enter');
    await p.waitForTimeout(1500);
    const seq = await p.evaluate(() => window.__seq);
    const end = seq[seq.length - 1], mids = seq.filter(x => x[1] < 99 && x[1] > end[1] + 1);
    check('확률 막대: 움직이는 중에도 합 100%', seq.every(x => Math.abs(x.reduce((a, b) => a + b, 0) - 100) < 1.5));
    check('확률 막대: 2등급 100% → 중간값 → 끝값', mids.length > 0, `중간 ${mids.map(x => Math.round(x[1])).join(',')} 끝 ${Math.round(end[1])}`);
    await p.context().close();
  }

  // 6. 기말 데이터가 들어온 경우(가짜 데이터): 중간 → 기말 비교
  {
    const ctx = await b.newContext({ viewport: { width: 375, height: 900 } }); const p = await ctx.newPage();
    const j = JSON.parse(JSON.stringify(cuts)); const m = j.subjects.find(s => s.id === '2026-2mid-calc');
    j.subjects = j.subjects.filter(x => x.id !== '2026-2fin-calc');   // 실제 cuts.json에 이미 빈 기말 칸이 있으므로 가짜 점수 칸으로 바꿔 넣음
    j.subjects.push({ ...m, id: '2026-2fin-calc', exam: '2026 2학기 기말' });
    await p.route('**/cuts.json', r => r.fulfill({ contentType: 'application/json', body: JSON.stringify(j) }));
    await p.addInitScript(s => { localStorage.setItem('gradecut-my-electives', '[]'); localStorage.setItem('gradecut-my-scores', s); }, scores({ '2026-2mid-calc': '70', '2026-2fin-calc': '90' }));
    await p.goto(BASE); await p.waitForSelector('.row', { state: 'attached' });
    await p.click('[data-exam="2026 2학기 기말"]'); await p.waitForTimeout(200);
    check('가짜 기말: 중간 → 기말 비교(▲)', /▲/.test(await p.$eval('.cmp', e => e.innerText).catch(() => '')));
    await ctx.close();
  }

  // 6b. 기말 컷이 아직 없을 때: 기말 점수만 넣어도 이번 기말 등수·학기말 등수가 크게 나옴
  {
    const p = await open(b, { store: { 'gradecut-my-electives': '[]', 'gradecut-my-scores': scores({ '2026-2mid-calc': '94.5', '2026-2fin-calc': '100' }) } });
    await p.click('[data-exam="2026 2학기 기말"]'); await p.waitForTimeout(600);
    const h = await p.evaluate(() => { const r = [...document.querySelectorAll('.row')].find(e => e.innerText.includes('미적분')); const q = s => r.querySelector(s); const big = q('.finhero .sp-big b'); return { a: big?.innerText, ins: [...r.querySelectorAll('.finhero .semin label')].map(l => l.innerText.replace(/\s+/g, ' ')).join('|'), bar: !!q('.finhero .sp-bar'), t: r.innerText, tc: r.textContent, sz: big && parseFloat(getComputedStyle(big).fontSize) }; });
    check('기말 컷 없음: 학기말 1등급 확률(%)이 큰 숫자로 + 확률 막대', /^(\d+%|99% 이상|1% 미만)$/.test((h.a || '').replace(/\s+/g, ' ').trim()) && h.sz >= 30 && h.bar, `${h.a} / ${h.sz}px / bar ${h.bar}`);
    check('기말 탭에서 중간 점수·수행 점수를 같이 고칠 수 있음', /중간 점수/.test(h.ins) && /수행/.test(h.ins), h.ins);
    check('기말 컷 없음: 등수·범위는 접힌 근거 안에, 불필요한 \'?\'·빈 컷 박스는 숨김', /이번 기말 약 \d+등( \(범위 \d+~\d+등\))? · 227명 중 상위/.test(h.tc) && /학기말 약 \d+등/.test(h.tc) && !/아직 등급컷이 없어요/.test(h.t) && !/기말\s*\?/.test(h.t) && !/기말이 승부처|기말에서 (크게|충분히|한 번)/.test(h.t), h.t.slice(0, 200).replace(/\n/g, ' '));
    check('기말 컷 없음 화면 콘솔 오류 없음', !p.errs.length, p.errs.join(' / '));
    await p.context().close();
  }

  // 6b2. 처음 열면 기말 탭이 기본으로 뜸
  {
    const p = await open(b, { store: { 'gradecut-my-electives': '[]' }, keepDefault: true });
    const on = await p.evaluate(() => document.querySelector('.chip[aria-pressed="true"]')?.innerText || '');
    check('첫 화면은 기말 탭', /기말/.test(on), on);
    await p.context().close();
  }

  // 6c. 시험지 비교로 정한 기말 난이도(diff)가 예상에 반영됨: 기말이 쉽다고 할수록 같은 점수의 이번 기말 등수가 밀림
  {
    const run = async diff => {
      const ctx = await b.newContext({ viewport: { width: 375, height: 900 } }); const p = await ctx.newPage(); p.errs = [];
      p.on('pageerror', e => p.errs.push(e.message));
      const j = JSON.parse(JSON.stringify(cuts)); const f = j.subjects.find(s => s.id === '2026-2fin-calc'); if (diff) f.diff = diff; else delete f.diff;
      await p.route('**/cuts.json', r => r.fulfill({ contentType: 'application/json', body: JSON.stringify(j) }));
      await p.addInitScript(s => { localStorage.setItem('gradecut-my-electives', '[]'); localStorage.setItem('gradecut-my-scores', s); }, scores({ '2026-2mid-calc': '94.5', '2026-2fin-calc': '90' }));
      await p.goto(BASE); await p.waitForSelector('.row', { state: 'attached' });
      await p.click('[data-exam="2026 2학기 기말"]'); await p.waitForTimeout(500);
      const t = await p.evaluate(() => { const r = [...document.querySelectorAll('.row')].find(e => e.innerText.includes('미적분')); return r.querySelector('.finhero').textContent; });
      const n = +t.match(/기말 약\s*(\d+)\s*등/)[1]; const err = p.errs.join(' / '); await ctx.close(); return { n, t, err };
    };
    const base = await run(null), easy = await run({ dx: 10, w: 5, k: 1, why: '테스트' }), hard = await run({ dx: -10, w: 5, k: 1, why: '테스트' });
    check('난이도 보정: 기말이 쉬울수록 같은 점수의 기말 등수가 뒤로', easy.n > base.n && base.n > hard.n, `쉬움 ${easy.n} · 기본 ${base.n} · 어려움 ${hard.n}`);
    check('난이도 보정: 근거 문구가 보임', /테스트/.test(easy.t));
    check('난이도 보정 화면 콘솔 오류 없음', !base.err && !easy.err && !hard.err, base.err + easy.err + hard.err);
  }

  // 6d. 시험이 끝난 과목(end 지남)은 기말 목표(등급별 기말 목표)를 숨기고, 아직 안 끝난 과목은 그대로 보임
  {
    const run = async end => {
      const ctx = await b.newContext({ viewport: { width: 375, height: 900 } }); const p = await ctx.newPage(); p.errs = [];
      p.on('pageerror', e => p.errs.push(e.message));
      const j = JSON.parse(JSON.stringify(cuts)); j.subjects.find(s => s.id === '2026-2fin-calc').end = end;
      await p.route('**/cuts.json', r => r.fulfill({ contentType: 'application/json', body: JSON.stringify(j) }));
      await p.addInitScript(s => { localStorage.setItem('gradecut-my-electives', '[]'); localStorage.setItem('gradecut-my-scores', s); }, scores({ '2026-2mid-calc': '94.5', '2026-2fin-calc': '90' }));
      await p.goto(BASE); await p.waitForSelector('.row', { state: 'attached' });
      await p.click('[data-exam="2026 2학기 기말"]'); await p.waitForTimeout(500);
      const t = await p.evaluate(() => [...document.querySelectorAll('.row')].find(e => e.innerText.includes('미적분')).textContent);
      const err = p.errs.join(' / '); await ctx.close(); return { t, err };
    };
    const over = await run('2000-01-01T00:00:00+09:00'), live = await run('2999-01-01T00:00:00+09:00');
    check('끝난 시험: 등급별 기말 목표 숨김', !/등급별 기말 목표/.test(over.t) && /이번 기말 약 \d+등/.test(over.t));
    check('기말 점수를 넣으면(안 끝난 시험이어도) 등급별 기말 목표는 숨김', !/등급별 기말 목표/.test(live.t));
    check('시험 끝남 표시 화면 콘솔 오류 없음', !over.err && !live.err, over.err + live.err);
    check('cuts.json: 기말 과목마다 end(시험 종료 시각)', cuts.subjects.filter(s => /기말$/.test(s.exam)).every(s => !isNaN(Date.parse(s.end))));
  }

  // 7. 다른 기기로 옮기기·테마·추정 숨김
  {
    const p = await open(b, { store: { 'gradecut-my-electives': sel(['경제']), 'gradecut-my-scores': scores({ '2026-2mid-calc': '77' }) } });
    await p.click('#moveBtn'); const link = await p.$eval('#moveLink', e => e.value);
    const q = await (await b.newContext()).newPage(); await q.goto(link); await q.waitForSelector('.row', { state: 'attached' }); await q.click('[data-exam="2026 2학기 중간"]'); await q.waitForSelector('#my-2026-2mid-calc', { state: 'attached' });
    check('옮기기 링크로 점수 복원', await q.$eval('#my-2026-2mid-calc', e => e.value) === '77');
    await q.context().close();
    await p.click('[data-theme-set="dark"]'); await p.waitForTimeout(600); await p.reload(); await p.waitForSelector('.row', { state: 'attached' }); await p.click('[data-exam="2026 2학기 중간"]'); await p.waitForTimeout(500);
    check('다크 테마 기억', await p.evaluate(() => document.documentElement.dataset.theme) === 'dark');
    const econ = await rowOf(p, '경제');
    check('경제: 추정 숨김 기본', /추정 컷 보기/.test(await econ.$eval('.acts', e => e.innerText)));
    await p.context().close();
  }

  // 8. 업데이트 내역 페이지·링크 미리보기·앱 설치
  {
    const p = await open(b, { url: 'updates.html' });
    check('내역 페이지: 항목 표시', (await p.$$('.day li')).length === upd.items.length);
    await p.click('[data-k="data"]'); check('내역 페이지: 등급컷 필터', (await p.$$('.day li')).length === upd.items.filter(i => i.kind === 'data').length);
    await p.context().close();
    const q = await open(b, {});
    const og = await q.$$eval('meta[property="og:image"], meta[property="og:title"]', ms => ms.length);
    check('링크 미리보기 태그(og:title·og:image)', og === 2);
    const cdp = await q.context().newCDPSession(q); const man = await cdp.send('Page.getAppManifest');
    check('앱 manifest 오류 없음', !man.errors.length && JSON.parse(man.data || '{}').icons?.length >= 2, JSON.stringify(man.errors));
    for (const f of ['og.png', 'icon-192.png', 'icon-512.png', 'apple-touch-icon.png']) check(`${f} 있음`, (await q.request.get(BASE + f)).ok());
    await q.context().close();
  }

  // 9. 글씨 색 대비 4.5:1 이상 (WCAG AA) — 색 토큰 조합, 밝은·어두운 화면
  for (const scheme of ['light', 'dark']) {
    const p = await open(b, { scheme });
    const pairs = [['--on-fill', '--omr'], ['--on-fill', '--me'], ['--omr', '--omr-soft'], ['--muted', '--omr-soft'], ['--omr', '--bg'],
      ['--me', '--surface'], ['--muted', '--surface'], ['--ok', '--surface'], ['--warn', '--surface'], ['--bad', '--surface']];
    const worst = await p.evaluate(pairs => {
      const rgb = v => { const e = document.createElement('i'); e.style.color = `var(${v})`; document.body.append(e);
        const c = getComputedStyle(e).color.match(/[\d.]+/g).slice(0, 3).map(Number); e.remove(); return c; };
      const L = c => { const [r, g, b] = c.map(x => { x /= 255; return x <= 0.04045 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4; }); return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
      const cr = (a, b) => { const [x, y] = [L(rgb(a)), L(rgb(b))].sort((m, n) => n - m); return (x + 0.05) / (y + 0.05); };
      return pairs.map(([f, g]) => [f + ' / ' + g, cr(f, g)]).sort((a, b) => a[1] - b[1])[0];
    }, pairs);
    check(`${scheme === 'light' ? '밝은' : '어두운'} 화면: 글씨 색 대비 4.5 이상`, worst[1] >= 4.5, `가장 낮은 ${worst[0]} = ${worst[1].toFixed(2)}`);
    await p.context().close();
  }

  // 10. 전자칠판용 board.json: 모델 출력과 같은 형식, 등급이 높을수록 합계 컷도 높음, 저장된 파일도 정상
  {
    const p = await open(b);
    const live = await p.evaluate(() => window.gradecutBoardData && window.gradecutBoardData());
    check('전자칠판 데이터: 과목별 1~4등급 합계 컷이 나옴', !!live && live.subjects.length > 0 && live.subjects.every(s => s.cuts.length === 4));
    check('전자칠판 데이터: 1등급 컷 > 2등급 > 3등급 > 4등급 (합계 기준)', !!live && live.subjects.every(s => s.cuts[0].sum > s.cuts[1].sum && s.cuts[1].sum > s.cuts[2].sum && s.cuts[2].sum > s.cuts[3].sum));
    check('전자칠판 데이터: 합계는 0~200 안', !!live && live.subjects.every(s => s.cuts.every(c => c.sum >= 0 && c.sum <= 200 && c.sum_lo <= c.sum && c.sum <= c.sum_hi)));
    check('전자칠판 데이터: 안정권(safe) ≥ 가운데 ≥ 경계(edge), 등급 4개 모두', !!live && live.subjects.every(s => s.cuts.every(c => c.safe >= c.sum && c.sum >= c.edge)));
    check('전자칠판 데이터: 학기말 원점수(raw) 기준 — 등급이 높을수록 컷도 높고 안정권 ≥ 가운데 ≥ 경계, 문구에 \'학기말\' (원점수 컷 과목 raw_subjects 포함)', !!live && live.subjects.concat(live.raw_subjects || []).every(s => s.cuts.every((c, i) => c.safe_raw >= c.raw && c.raw >= c.edge_raw && /학기말/.test(c.text) && (i === 0 || s.cuts[i - 1].raw > c.raw))));
    const r = await p.request.get(BASE + 'board.json');
    const file = r.ok() ? await r.json() : null;
    check('board.json 있음 · 과목 수가 지금 계산과 같음', !!file && !!live && file.subjects.length === live.subjects.length, file ? `${file.subjects.length} vs ${live && live.subjects.length}` : '없음');
    check('board.json: 지금 계산과 합계 컷이 같음 (cuts.json 바꾸면 node tools/make_board.js 다시 실행)', !!file && !!live && live.subjects.every(s => { const f = file.subjects.find(x => x.id === s.id); return f && f.cuts.every((c, i) => c.sum === s.cuts[i].sum && c.raw === s.cuts[i].raw); }));
    await p.context().close();
  }

  await b.close();
  const bad = results.filter(r => !r.ok);
  console.log(`\n${results.length - bad.length}/${results.length} 통과`);
  process.exit(bad.length ? 1 : 0);
})().catch(e => { console.error(e); process.exit(1); });
