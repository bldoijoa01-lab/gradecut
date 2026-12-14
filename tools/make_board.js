// 전자칠판용 board.json 만들기: 사이트의 계산 모델로 '수행 만점일 때 중간+기말 합계 컷'을 뽑아 저장
// 실행: node tools/make_board.js   (cuts.json을 바꾼 뒤 다시 실행해서 board.json을 같이 커밋)
const { chromium } = require("playwright");
const { spawn } = require("child_process");
const fs = require("fs"), path = require("path");
const root = path.join(__dirname, "..");
(async () => {
  const port = process.env.PORT || 8766;
  const srv = spawn("python3", ["-m", "http.server", String(port)], { cwd: root, stdio: "ignore" });
  await new Promise(r => setTimeout(r, 800));
  const b = await chromium.launch(), p = await b.newPage();
  try {
    await p.goto(`http://localhost:${port}/index.html`);
    await p.waitForFunction(() => window.gradecutBoardData && document.querySelectorAll("#rows .row").length > 0, null, { timeout: 20000 });
    const data = await p.evaluate(() => window.gradecutBoardData());
    const cuts = JSON.parse(fs.readFileSync(path.join(root, "cuts.json"), "utf8"));
    data.cuts_updated = cuts.updated || null;
    data.generated = new Date().toISOString();
    fs.writeFileSync(path.join(root, "board.json"), JSON.stringify(data, null, 2) + "\n");
    console.log(`board.json: ${data.subjects.length}과목`);
    for (const s of data.subjects) console.log(`${s.subject}(${s.basis}) 1등급 ${s.cuts[0].text} [${s.cuts[0].sum_lo}~${s.cuts[0].sum_hi}]`);
  } finally { await b.close(); srv.kill(); }
})();
