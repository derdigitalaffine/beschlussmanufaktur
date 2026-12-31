'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require('playwright');

// Standalone regression: node tests/editor_source_browser.cjs.
// The real product script runs in Chromium; only the preview HTTP response is
// controlled. No Django, production traffic, publication or persisted write.
const origin = 'https://editor.invalid';
const source = fs.readFileSync(path.join(__dirname, '../backend/static/editor.js'), 'utf8');
const fields = [
  { selector: '#internal', name: 'markdown', text: '7. Erste Zeile\n8. Zweite Zeile\n\n##### Tiefer Abschnitt\n\n  ',
    rendered: '<ol start="7"><li>Erste Zeile</li><li>Zweite Zeile</li></ol><h5>Tiefer Abschnitt</h5>' },
  { selector: '#public', name: 'public_markdown', text: '##### Öffentliche Fassung\n\n  ',
    rendered: '<h5>Öffentliche Fassung</h5>' },
];
const fixture = `<!doctype html><html lang="de"><meta charset="utf-8"><form>
  <input type="hidden" name="csrfmiddlewaretoken" value="fixture">
  <section id="internal"><label for="id_markdown">Vorlagentext</label>
    <textarea id="id_markdown" name="markdown" data-editor></textarea></section>
  <section id="public"><label for="id_public_markdown">Öffentliche Fassung</label>
    <textarea id="id_public_markdown" name="public_markdown" data-editor></textarea></section>
  <button type="submit">Speichern</button>
</form>
<script>
// Mark preview processing after the response's JSON promise settles. This
// gives the test a deterministic wait for ignored as well as applied replies.
window.previewSettled = 0;
const realFetch = window.fetch;
window.fetch = async (...args) => {
  const response = await realFetch(...args);
  const mark = () => setTimeout(() => { window.previewSettled += 1; }, 0);
  if (!response.ok) mark();
  else {
    const json = response.json.bind(response);
    response.json = async () => { const data = await json(); mark(); return data; };
  }
  return response;
};
</script><script src="/backend/static/editor.js" defer></script></html>`;

async function scenario(browser, field) {
  const page = await browser.newPage();
  page.setDefaultTimeout(5000);
  const waiting = [], pending = [];
  const nextRequest = () => pending.length ? Promise.resolve(pending.shift()) :
    new Promise((resolve, reject) => {
      const timeout = setTimeout(() => reject(new Error('Preview request missing')), 5000);
      waiting.push(route => { clearTimeout(timeout); resolve(route); });
    });
  await page.route('**/*', async route => {
    const url = new URL(route.request().url());
    if (url.origin !== origin) return route.abort();
    if (url.pathname === '/') return route.fulfill({ contentType: 'text/html', body: fixture });
    if (url.pathname === '/backend/static/editor.js') return route.fulfill({ contentType: 'application/javascript', body: source });
    if (url.pathname === '/vorlagen/vorschau/') {
      const wake = waiting.shift();
      if (wake) wake(route); else pending.push(route);
      return;
    }
    return route.abort();
  });
  const panel = page.locator(field.selector);
  const area = panel.locator('textarea');
  const surface = panel.locator('.formatted-editor');
  const counters = fields.filter(f => f !== field);
  const other = page.locator(counters[0].selector + ' textarea');
  const begin = async () => {
    const [route] = await Promise.all([
      nextRequest(), panel.getByRole('button', { name: 'Formatiert bearbeiten', exact: true }).click(),
    ]);
    assert.equal(route.request().method(), 'POST');
    assert.equal(route.request().headers()['x-csrftoken'], 'fixture');
    return route;
  };
  const answer = async (route, rendered, status = 200) => {
    const settled = await page.evaluate(() => window.previewSettled);
    await route.fulfill({ status, json: { html: rendered } });
    await page.waitForFunction(expected => window.previewSettled >= expected, settled + 1);
  };
  const close = async () => panel.getByRole('button', { name: 'Markdown-Quelle bearbeiten' }).click();
  const open = async () => {
    const request = await begin();
    assert.equal(new URLSearchParams(request.request().postData()).get('markdown'), field.text);
    await answer(request, field.rendered);
    await surface.waitFor({ state: 'visible' });
  };
  try {
    await page.goto(origin + '/');
    await page.evaluate(entries => {
      for (const [selector, text] of entries) document.querySelector(selector + ' textarea').value = text;
      const form = document.querySelector('form');
      form.addEventListener('submit', event => {
        event.preventDefault();
        window.submitted = Object.fromEntries(new FormData(form));
      });
    }, fields.map(f => [f.selector, f.text]));
    await open();
    await close();
    assert.equal(await area.inputValue(), field.text, 'no-op toggle preserves source bytes');
    await open();
    await page.getByRole('button', { name: 'Speichern' }).click();
    assert.equal(await page.evaluate(name => window.submitted[name], field.name), field.text, 'submit in rich mode preserves untouched source');
    const originalDOM = await surface.innerHTML();
    // Deliberately change/reinstate the DOM, independent of Chromium's
    // contenteditable selection behaviour inside an existing list.
    await surface.evaluate(node => {
      node.innerHTML = '<p>Neu geändert</p>';
      node.dispatchEvent(new Event('input'));
    });
    assert.equal((await area.inputValue()).trim(), 'Neu geändert', 'changed DOM synchronizes');
    await surface.evaluate((node, html) => {
      node.innerHTML = html;
      node.dispatchEvent(new Event('input'));
    }, originalDOM);
    assert.equal(await area.inputValue(), field.text, 'exactly restored DOM restores original source');
    await close();

    // Exercise a real browser edit separately in a supported simple paragraph.
    // The existing full serializer's behaviour on edited lists or headings is
    // a separate scope (#97), not a claim of this no-op preservation test.
    await area.fill('Einfacher Text');
    const editable = await begin();
    assert.equal(new URLSearchParams(editable.request().postData()).get('markdown'), 'Einfacher Text');
    await answer(editable, '<p>Einfacher Text</p>');
    await surface.waitFor({ state: 'visible' });
    await surface.fill('Neu geändert');
    assert.equal((await area.inputValue()).trim(), 'Neu geändert', 'real paragraph edit synchronizes');
    await close();
    assert.equal((await area.inputValue()).trim(), 'Neu geändert', 'closing keeps actual changed source');
    await area.fill(field.text);

    const outdated = await begin();
    await area.fill(field.text + 'Neu');
    await answer(outdated, field.rendered);
    assert.equal(await surface.isVisible(), false, 'late response cannot open stale source');
    assert.equal(await area.inputValue(), field.text + 'Neu');
    await area.fill(field.text);
    const older = await begin();
    const newer = await begin();
    await answer(newer, field.rendered);
    const expectedDOM = await surface.innerHTML();
    await answer(older, '<p>Veraltet</p>');
    assert.equal(await surface.innerHTML(), expectedDOM, 'out-of-order response cannot overwrite editor');
    await close();
    const olderError = await begin();
    const current = await begin();
    await answer(current, field.rendered);
    await answer(olderError, '', 500);
    assert.equal(await panel.getByRole('button', { name: 'Markdown-Quelle bearbeiten' }).count(), 1, 'stale failure cannot overwrite label');
    await close();
    const olderAfterClose = await begin();
    const latest = await begin();
    await answer(latest, field.rendered);
    await close();
    await answer(olderAfterClose, '<p>Veraltet</p>');
    assert.equal(await surface.isVisible(), false, 'old reply cannot reopen closed editor');
    assert.equal(await area.inputValue(), field.text);
    assert.equal(await other.inputValue(), counters[0].text, 'other text field remains unchanged');
  } finally { await page.close(); }
}

(async () => {
  const browser = await chromium.launch(process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH
    ? { executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH } : {});
  try {
    for (const field of fields) await scenario(browser, field);
    console.log('Formatted editor source regression passed for both fields');
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
