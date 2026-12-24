/* Browser/keyboard check of actual Django-rendered, synthetic error responses.
 * No browser submission: the fixture POSTs have already been rejected. */
const assert = require('node:assert/strict');
const { chromium } = require('playwright');
const { spawn } = require('node:child_process');
const server = spawn(process.env.TEST_PYTHON || 'python',
  ['tests/minutes_rejected_fixture.py'], { stdio: ['ignore', 'pipe', 'pipe'] });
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
    for (const [width, mobile] of [[1440, false], [390, true]]) {
      const context = await browser.newContext({ viewport: { width, height: 900 }, hasTouch: mobile });
      const page = await context.newPage();
      for (const scenario of ['draft', 'checked', 'review']) {
        await page.goto('http://127.0.0.1:8767/fixture/' + scenario + '/');
        const preview = page.locator('.minutes-preview');
        assert.equal((await preview.innerText()).trim(), 'AKTUELL INTERN');
        const form = page.locator('.minutes-form');
        const stored = form.locator('#minutes-textarea');
        assert.equal(await stored.inputValue(), 'AKTUELL INTERN');
        const publicToggle = form.getByText('Öffentliche Fassung gesondert bearbeiten', { exact: true });
        if (!(await form.locator('#minutes-public-text').isVisible())) {
          await publicToggle.focus();
          await publicToggle.press('Enter');
        }
        assert.equal(await form.locator('#minutes-public-text').inputValue(), 'AKTUELL OEFFENTLICH');
        assert.ok(await form.locator('#minutes-public-text').isVisible());
        const copy = page.locator('#minutes-rejected-private');
        if (scenario === 'review') {
          assert.equal(await copy.count(), 0);
          assert.equal(await form.getByRole('button', { name: /Vorsitz bestätigen/ }).count(), 1);
          assert.equal(await form.locator('input[name=version]').inputValue(), '3');
        } else {
          const disclosure = page.getByText('Eigene Eingaben zur Übernahme sichern (nur lesen)', { exact: true });
          assert.equal(await copy.isVisible(), false);
          await disclosure.focus();
          await disclosure.press('Enter');
          assert.equal(await copy.inputValue(), 'ABGELEHNT INTERN');
          assert.equal(await page.locator('#minutes-rejected-public').inputValue(), 'ABGELEHNT OEFFENTLICH');
          await page.keyboard.press('Tab');
          assert.equal(await copy.evaluate(el => el === document.activeElement), true);
          assert.equal(await copy.getAttribute('readonly'), '');
          assert.equal(await copy.getAttribute('name'), null);
          assert.equal(await copy.evaluate(el => el.closest('form')), null);
          const data = await form.evaluate(el => Array.from(new FormData(el).entries()));
          assert.ok(!JSON.stringify(data).includes('ABGELEHNT'));
          assert.equal(await form.locator('input[name=version]').inputValue(), scenario === 'draft' ? '2' : '3');
          assert.ok((await copy.boundingBox()).width <= width);
          if (scenario === 'draft') assert.equal(await form.getByRole('button', { name: 'Entwurf speichern' }).count(), 1);
          else assert.equal(await form.getByRole('button', { name: 'Entwurf speichern' }).count(), 0);
        }
      }
      await context.close();
    }
    console.log('Minutes rejected actions: actual Django HTML, desktop and touch-sized viewport, keyboard, stored text and isolated copy confirmed.');
  } finally {
    if (browser) await browser.close();
    server.kill();
  }
})().catch(error => { console.error(error, logs); process.exitCode = 1; });
