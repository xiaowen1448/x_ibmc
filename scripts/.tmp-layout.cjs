const { chromium } = require('D:/xiaowen_1448/vue-vben-admin/node_modules/playwright');
const ok = (c, l) => console.log((c ? 'PASS' : 'FAIL') + '  ' + l);
(async () => {
  const b = await chromium.launch();
  const p = await (await b.newContext({ viewport: { width: 1680, height: 1400 } })).newPage();
  const errors = [];
  p.on('console', (m) => { if (m.type() === 'error') errors.push(m.text()); });
  p.on('pageerror', (e) => errors.push(e.message));
  await p.goto('http://127.0.0.1:8787/#/xibmc/pxe/clients', { waitUntil: 'networkidle' });
  await p.getByText('真实客户端（实时）').waitFor({ timeout: 20000 });
  await p.waitForTimeout(2500);

  const dirCard = p.locator('.ant-card').filter({ has: p.locator('.ant-card-head-title', { hasText: '文件分发目录' }) }).last();
  const trCard = p.locator('.ant-card').filter({ has: p.locator('.ant-card-head-title', { hasText: '传输与带宽' }) }).last();
  const dirBox = await dirCard.boundingBox();
  const trBox = await trCard.boundingBox();
  console.log('INFO  目录卡高 ' + Math.round(dirBox.height) + 'px | 传输卡高 ' + Math.round(trBox.height) + 'px');
  const ratio = dirBox.height / trBox.height;
  ok(ratio > 0.55, '两栏高度比 ' + ratio.toFixed(2) + '（>0.55，无明显空白）');

  const dirText = await dirCard.innerText();
  console.log('INFO  目录卡内容 = ' + dirText.replace(/\n/g, ' ').slice(0, 160));
  ok(/images/.test(dirText) && /unattended/.test(dirText) && /tftp/.test(dirText), '三个目录角色统计');
  ok(/个文件/.test(dirText), '文件数与体积');
  ok(/最近修改/.test(dirText), '最近修改文件列表');

  // 点角色切换
  await dirCard.getByText('/pxe/unattended/').first().click();
  await p.waitForTimeout(1500);
  const after = await dirCard.innerText();
  console.log('INFO  切到 unattended 后 = ' + after.replace(/\n/g, ' ').slice(0, 130));
  ok(after.includes('/pxe/unattended/'), '点击角色瓦片可切换目录');

  // 完整目录子窗体仍在
  await dirCard.getByText('查看完整目录', { exact: false }).first().click();
  const modal = p.locator('.ant-modal-content').filter({ has: p.locator('.ant-modal-title', { hasText: '文件分发目录' }) }).last();
  await modal.waitFor({ timeout: 8000 });
  ok((await modal.locator('tbody tr').count()) > 0, '完整目录子窗体正常');
  console.log('console errors: ' + (errors.length ? errors.join(' | ') : 'none'));
  await b.close();
})().catch((e) => { console.error('SCRIPT ERROR', e); process.exit(1); });
