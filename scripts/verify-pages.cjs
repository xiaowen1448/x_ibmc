/**
 * x_ibmc 控制台逐页验证：console error / pageerror / 4xx-5xx / 页面高度。
 *
 * 用法（playwright 装在 vue-vben-admin 里，用 NODE_PATH 指过去）：
 *   NODE_PATH=D:/xiaowen_1448/vue-vben-admin/node_modules node scripts/verify-pages.cjs [baseUrl]
 *
 * 退出码非 0 表示有页面报错。
 */
const fs = require('node:fs');
const path = require('node:path');

// playwright 可能装在 vue-vben-admin（前端依赖的归属仓库）
const candidates = [
  process.env.NODE_PATH,
  'D:/xiaowen_1448/vue-vben-admin/node_modules',
  path.join(__dirname, '..', 'web-xibmc', 'node_modules'),
].filter(Boolean);

let chromium = null;
for (const dir of candidates) {
  try {
    ({ chromium } = require(path.join(dir, 'playwright')));
    break;
  } catch {
    /* 试下一个 */
  }
}
if (!chromium) {
  console.error('playwright not found; set NODE_PATH to a node_modules that has it');
  process.exit(2);
}

const BASE = process.argv[2] ?? 'http://127.0.0.1:8787';

const ROUTES = [
  'overview',
  'tasks',
  'config',
  'cred',
  'pxe/workbench',
  'pxe/service',
  'pxe/menu',
  'pxe/clients',
  'pxe/remote',
  'images',
  'records',
  'logpull',
  'apitest',
  'gpu',
];

(async () => {
  const browser = await chromium.launch();
  const page = await (
    await browser.newContext({ viewport: { width: 1680, height: 1000 } })
  ).newPage();

  let failures = 0;

  for (const r of ROUTES) {
    const problems = [];
    page.removeAllListeners('console');
    page.removeAllListeners('pageerror');
    page.removeAllListeners('response');
    page.removeAllListeners('requestfailed');

    page.on('console', (m) => {
      if (m.type() === 'error') problems.push(`console.error: ${m.text().slice(0, 200)}`);
    });
    page.on('pageerror', (e) => problems.push(`pageerror: ${e.message.slice(0, 200)}`));
    page.on('response', (res) => {
      if (res.status() >= 400) problems.push(`http ${res.status()}: ${res.url()}`);
    });
    page.on('requestfailed', (req) => {
      // ERR_ABORTED 是自己取消的请求（总览页离开时会 abort 在途的 BMC 状态查询），
      // 对用户不可见，不算失败。
      const err = req.failure()?.errorText ?? '';
      if (!err.includes('ERR_ABORTED')) problems.push(`reqfail: ${req.url()} ${err}`);
    });

    try {
      // 先跳 about:blank，强制整页加载：只差 hash 的 goto 是同一文档导航，
      // 偶发不等 SPA 路由切完就开始断言。
      await page.goto('about:blank');
      await page.goto(`${BASE}/#/xibmc/${r}`, {
        waitUntil: 'load',
        timeout: 20_000,
      });
    } catch (e) {
      problems.push(`goto failed: ${e.message.slice(0, 120)}`);
    }
    await page.waitForTimeout(3500);

    const info = await page.evaluate(() => ({
      h: document.scrollingElement.scrollHeight,
      hash: location.hash,
    }));

    if (problems.length) failures += 1;
    console.log(
      `${problems.length ? 'FAIL' : 'OK  '} /${r.padEnd(16)} height=${String(info.h).padStart(6)} hash=${info.hash}`,
    );
    for (const p of problems) console.log(`       - ${p}`);
  }

  await browser.close();
  console.log(`\n${failures ? `${failures} route(s) with problems` : 'all routes clean'}`);
  process.exit(failures ? 1 : 0);
})();
