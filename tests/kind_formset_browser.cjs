/* Actual local formset_rows.js against representative Django formset markup.
 * Actual Django GET/POST tests separately cover the server-rendered form. */
const assert = require('node:assert/strict');

function row(prefix, index, title, first = '', second = '', deleted = false, invalid = false) {
  const key = prefix === 'fields' ? 'key' : 'name';
  const label = prefix === 'fields' ? 'label' : 'group';
  const id = 'id_' + prefix + '-' + index;
  return `<fieldset class="bm-kind-fieldset"><legend${index === '__prefix__' ? ' data-formset-legend' : ''}>${title}</legend>
    <p><label for="${id}-${key}">Schlüssel / Name</label><input id="${id}-${key}" name="${prefix}-${index}-${key}" value="${first}" aria-describedby="${id}-${key}_help"><small id="${id}-${key}_help">Eindeutiger Name</small></p>
    ${invalid ? '<ul class="errorlist" id="' + id + '-' + label + '_error"><li>Dieses Feld ist erforderlich.</li></ul>' : ''}
    <p><label for="${id}-${label}">Beschriftung / Gruppe</label><input id="${id}-${label}" name="${prefix}-${index}-${label}" value="${second}"${invalid ? ' aria-invalid="true" aria-describedby="' + id + '-' + label + '_error"' : ''}></p>
    <p><label for="${id}-DELETE">Löschen</label><input type="checkbox" id="${id}-DELETE" name="${prefix}-${index}-DELETE"${deleted ? ' checked' : ''}></p>
  </fieldset>`;
}
function group(prefix, title, malformed = false) {
  return `<section class="bm-task-subsection" data-formset-prefix="${prefix}" data-formset-row-label="${title}">
    <h2>${title}</h2>
    <input type="hidden" name="${prefix}-TOTAL_FORMS" value="${malformed ? 4 : 2}">
    <input type="hidden" name="${prefix}-INITIAL_FORMS" value="2">
    <input type="hidden" name="${prefix}-MIN_NUM_FORMS" value="0">
    <input type="hidden" name="${prefix}-MAX_NUM_FORMS" value="3">
    <div data-formset-rows>
      ${row(prefix, 0, title + ' 1', 'Bisheriger Wert', 'Alt', true)}
      ${row(prefix, 1, title + ' 2', 'Noch nicht gespeichert', '', false, true)}
    </div>
    <template data-formset-empty>${row(prefix, '__prefix__', title)}</template>
    <div class="bm-formset-controls"><button type="button" class="bm-task-secondary" data-formset-add aria-describedby="${prefix}-status" hidden>Weitere Zeile hinzufügen</button>
    <span id="${prefix}-status" role="status" data-formset-status hidden></span></div>
  </section>`;
}
function fixture(malformed = false) {
  return `<!doctype html><html lang="de"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
    ${['app','brand-custom','ux-system','ux-admin-workflows','ux-formset-rows'].map(name =>
      '<link rel="stylesheet" href="/backend/static/' + name + '.css">').join('')}
    <script defer src="/backend/static/formset_rows.js"></script>
    </head><body class="bm-private-ui"><main id="inhalt"><h1>Fiktive Konfiguration</h1>
    <form method="post" class="bm-task-form" id="config">
      <input type="hidden" name="csrfmiddlewaretoken" value="fixture-csrf"><input type="hidden" name="expected" value="fixture-version">
      <label for="id_name">Vorlagenart</label><input id="id_name" name="name" value="Eigene Art">
      ${group('fields', 'Feld', malformed)}
      ${group('steps', 'Prüfschritt')}
      <button class="primary" type="submit">Konfiguration speichern</button>
    </form>
    <details class="bm-kind-counts" open><summary>Erweiterte Zeilenanzahl anpassen</summary>
      <p>Ungespeicherte Eingaben zuvor sichern.</p><form method="get"><input name="felder" value="2">
      <button type="submit">Zeilen neu laden</button></form></details>
    </main></body></html>`;
}

async function checkKindFormsets(browser, base) {
  for (const [width, zoom, touch] of [[320, true, true], [390, false, true], [1366, false, false]]) {
    const context = await browser.newContext({ viewport: { width, height: 900 }, isMobile: touch, hasTouch: touch });
    try {
      const page = await context.newPage();
      const url = base + '/formset-' + width;
      await page.route(url, route => route.fulfill({ contentType: 'text/html', body: fixture() }));
      await page.goto(url);
      if (zoom) {
        await page.evaluate(() => document.documentElement.style.setProperty('font-size', '200%', 'important'));
        assert.equal(await page.locator('html').evaluate(node => getComputedStyle(node).fontSize), '32px');
      }
      const fields = page.locator('[data-formset-prefix="fields"]');
      const steps = page.locator('[data-formset-prefix="steps"]');
      let navigations = 0;
      page.on('request', request => { if (request.isNavigationRequest()) navigations++; });
      await page.locator('#id_name').fill('Bearbeitete Art');
      await page.locator('#id_fields-0-key').fill('Bearbeiteter Schlüssel');
      await page.locator('#id_steps-0-name').fill('Bearbeitete Prüfung');
      for (const [section, prefix, key, label] of [[fields, 'fields', 'key', 'Feld'], [steps, 'steps', 'name', 'Prüfschritt']]) {
        const button = section.getByRole('button', { name: 'Weitere Zeile hinzufügen' });
        await button.waitFor({ state: 'visible' });
        assert.ok((await button.boundingBox()).height >= 44, 'Touch-sized add control');
        assert.equal(await section.locator('[data-formset-status]').innerText(), '2 von 3 Zeilen');
        await button.scrollIntoViewIfNeeded();
        const before = await page.evaluate(() => window.scrollY);
        if (touch) await button.tap(); else await button.press('Enter');
        const added = page.locator('#id_' + prefix + '-2-' + key);
        assert.equal(await section.locator('[data-formset-rows] > fieldset').count(), 3);
        assert.equal(await added.evaluate(node => node === document.activeElement), true, 'Focus on the new first field');
        assert.equal(await added.getAttribute('aria-describedby'), 'id_' + prefix + '-2-' + key + '_help');
        assert.equal(await section.locator('label[for="id_' + prefix + '-2-' + key + '"]').count(), 1);
        assert.equal(await section.locator('[data-formset-rows] > fieldset').last().locator('legend').innerText(), label + ' 3');
        const scroll = await page.evaluate(() => ({ y: window.scrollY, height: window.innerHeight }));
        assert.ok(Math.abs(scroll.y - before) <= scroll.height && (before < 80 || scroll.y > 0), 'No page-start or excessive scroll jump');
        const rect = await added.boundingBox();
        assert.ok(rect.y >= -1 && rect.y + rect.height <= scroll.height + 1, 'New first field remains visible');
        assert.equal(await section.locator('[data-formset-rows]').evaluate(node => node.scrollWidth <= node.clientWidth + 2), true, 'Rows fit viewport');
        assert.equal(await section.locator('.bm-formset-controls').evaluate(node => node.scrollWidth <= node.clientWidth + 2), true, 'Controls fit viewport');
        assert.equal(await section.locator('[data-formset-status]').innerText(), '3 von 3 Zeilen · Maximum erreicht');
        assert.equal(await button.isDisabled(), true);
        await button.evaluate(node => node.click());
        assert.equal(await section.locator('[data-formset-rows] > fieldset').count(), 3);
        assert.equal(await page.locator('#id_' + prefix + '-0-DELETE').isChecked(), true);
        assert.equal(await section.locator('[aria-invalid="true"]').count(), 1);
        assert.equal(await section.locator('.errorlist').innerText(), 'Dieses Feld ist erforderlich.');
        await added.fill('Neu ' + label);
        const data = await page.locator('#config').evaluate(form => Object.fromEntries(new FormData(form)));
        assert.equal(data[prefix + '-TOTAL_FORMS'], '3');
        assert.equal(data[prefix + '-INITIAL_FORMS'], '2');
        assert.equal(data[prefix + '-MAX_NUM_FORMS'], '3');
        assert.equal(data[prefix + '-0-DELETE'], 'on');
        assert.equal(data[prefix + '-2-' + key], 'Neu ' + label);
        assert.equal(data.csrfmiddlewaretoken, 'fixture-csrf');
        assert.equal(data.expected, 'fixture-version');
        assert.equal(data.name, 'Bearbeitete Art');
        assert.equal(data['fields-0-key'], 'Bearbeiteter Schlüssel');
        assert.equal(data['steps-0-name'], 'Bearbeitete Prüfung');
        assert.equal(data['fields-TOTAL_FORMS'], '3');
        assert.equal(data['steps-TOTAL_FORMS'], prefix === 'fields' ? '2' : '3');
        assert.ok(Object.keys(data).every(key => !key.includes('__prefix__')));
      }
      assert.equal(navigations, 0, 'No reload or form submission while adding rows');
      assert.equal(page.url(), url);
      const ids = await page.locator('#config [id]').evaluateAll(nodes => nodes.map(n => n.id));
      assert.equal(new Set(ids).size, ids.length, 'Unique controls and associated labels after both additions');
    } finally { await context.close(); }
  }
  const noJs = await browser.newContext({ javaScriptEnabled: false, viewport: { width: 390, height: 900 } });
  try {
    const page = await noJs.newPage();
    const url = base + '/formset-no-js';
    await page.route(url, route => route.fulfill({ contentType: 'text/html', body: fixture() }));
    await page.goto(url);
    assert.equal(await page.locator('[data-formset-add]:visible').count(), 0);
    assert.equal(await page.getByRole('button', { name: 'Zeilen neu laden' }).isVisible(), true);
    assert.equal(await page.locator('[data-formset-rows] > fieldset').count(), 4);
  } finally { await noJs.close(); }
  const page = await browser.newPage();
  try {
    const url = base + '/formset-invalid-count';
    await page.route(url, route => route.fulfill({ contentType: 'text/html', body: fixture(true) }));
    await page.goto(url);
    await page.locator('[data-formset-prefix="steps"] [data-formset-add]').waitFor({ state: 'visible' });
    assert.equal(await page.locator('[data-formset-prefix="fields"] [data-formset-add]').isVisible(), false);
    assert.equal(await page.locator('[name="fields-TOTAL_FORMS"]').inputValue(), '4');
  } finally { await page.close(); }
  console.log('Formset row addition: local JS, independent prefixes, existing DELETE/error/input, MAX, management data, keyboard/touch, no-JS and 320px/200% passed.');
}
module.exports = { checkKindFormsets };
