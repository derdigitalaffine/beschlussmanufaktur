/* Native form validation, actual Django synthetic GETs, no production data. */
const assert = require('node:assert/strict');
const { chromium } = require('playwright');
const { spawn } = require('node:child_process');
const server = spawn(process.env.TEST_PYTHON || 'python',
  ['tests/template_kind_guard_fixture.py'], { stdio: ['ignore', 'pipe', 'pipe'] });
let logs = '';
server.stderr.on('data', data => { logs += data; });
(async () => {
  let browser;
  try {
    await new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(Error('Fixture startup: ' + logs)), 30000);
      server.stdout.on('data', data => {
        if (String(data).includes('READY')) { clearTimeout(timer); resolve(); }
      });
      server.on('exit', code => { clearTimeout(timer); reject(Error('Fixture exit ' + code + ': ' + logs)); });
    });
    browser = await chromium.launch();
    const base = 'http://127.0.0.1:8769/vorlagen/neu/';
    for (const [width, javaScriptEnabled, touch] of [[320, false, true], [390, true, true], [1440, true, false]]) {
      const context = await browser.newContext({
        viewport: { width, height: 900 }, javaScriptEnabled, hasTouch: touch, isMobile: touch,
      });
      try {
        const page = await context.newPage();
        await page.goto(base);
        let switches = [];
        page.on('request', request => {
          if (request.isNavigationRequest() && request.url().startsWith(base)) switches.push(request.url());
        });
        if (width < 400) await page.evaluate(() => document.documentElement.style.setProperty('font-size', '200%', 'important'));
        await page.locator('#id_subject').fill('Mein nicht gespeicherter Betreff');
        await page.locator('#id_markdown').fill('Mein nicht gespeicherter Vorlagentext');
        const publicEditor = page.locator('#public-draft-editor');
        await publicEditor.locator('summary').click();
        await page.locator('#id_public_markdown').fill('Mein gesonderter öffentlicher Entwurf');
        const disclosure = page.locator('.template-kind-choice');
        await disclosure.locator('summary').focus();
        await page.keyboard.press('Enter');
        const form = disclosure.locator('.template-kind-form');
        const select = form.getByLabel('Vorlagenart', { exact: true });
        const confirm = form.getByRole('checkbox', { name: 'Meine Eingaben sind gesichert oder dürfen verworfen werden.' });
        const button = form.getByRole('button', { name: 'Vorlagenart wechseln und Eingaben verwerfen' });
        await select.selectOption({ label: 'Andere Fachvorlage' });
        const selected = await select.inputValue();
        assert.equal(await confirm.isChecked(), false);
        assert.equal(await confirm.evaluate(el => el.validity.valueMissing), true);
        await select.focus();
        await page.keyboard.press('Tab');
        assert.equal(await confirm.evaluate(el => el === document.activeElement && el.matches(':focus-visible')), true);
        assert.equal(await form.evaluate(el => el.scrollWidth <= el.clientWidth + 1), true);
        assert.ok((await confirm.locator('..').boundingBox()).height >= 44);
        assert.ok((await button.boundingBox()).height >= 44);
        if (touch) await button.tap(); else await button.click();
        assert.equal(await confirm.evaluate(el => el === document.activeElement), true);
        assert.equal(switches.length, 0, 'Unchecked submission must not navigate');
        assert.equal(page.url(), base);
        assert.equal(await page.locator('#id_subject').inputValue(), 'Mein nicht gespeicherter Betreff');
        assert.equal(await page.locator('#id_markdown').inputValue(), 'Mein nicht gespeicherter Vorlagentext');
        assert.equal(await page.locator('#id_public_markdown').inputValue(), 'Mein gesonderter öffentlicher Entwurf');
        await page.keyboard.press('Space');
        assert.equal(await confirm.isChecked(), true);
        assert.deepEqual(await form.evaluate(el => [...new FormData(el).entries()]), [['kind', selected]]);
        await page.keyboard.press('Tab');
        assert.equal(await button.evaluate(el => el === document.activeElement), true);
        await Promise.all([page.waitForURL(url => url.searchParams.get('kind') === selected), page.keyboard.press('Enter')]);
        assert.equal(switches.length, 1);
        assert.deepEqual([...new URL(switches[0]).searchParams.entries()], [['kind', selected]]);
        assert.equal(await page.locator('#id_subject').inputValue(), '');
        assert.equal(await page.locator('#id_markdown').inputValue(), 'Neue Vorgabe');
        assert.equal(await page.locator('#template-kind-confirm').isChecked(), false);
      } finally { await context.close(); }
    }
    console.log('Template kind switch: actual Django GET, unchecked native submission blocked, drafts retained until explicit discard, kind-only query, 320/390px and no-JS passed.');
  } finally {
    if (browser) await browser.close();
    server.kill();
  }
})().catch(error => { console.error(error, logs); process.exitCode = 1; });
