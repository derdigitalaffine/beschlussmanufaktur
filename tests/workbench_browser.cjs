/* Browser validation of the global Mantine workspace and public CSS boundary.
 * Fixture is representative rather than a claim of production E2E login. */
const assert = require('node:assert/strict');
const { chromium } = require('playwright');
const { spawn } = require('node:child_process');

const server = spawn('python3', ['-m', 'http.server', '8799', '--bind', '127.0.0.1', '--directory', '.'],
  { stdio: 'ignore' });
const base = 'http://127.0.0.1:8799';
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function ensureServer() {
  for (let i = 0; i < 45; i += 1) {
    try {
      if ((await fetch(`${base}/tests/fixtures/workbench.html`)).ok) return;
    } catch { /* server starting */ }
    await sleep(100);
  }
  throw Error('Workbench fixture HTTP server did not start');
}
function luminance(color) {
  const values = color.match(/\d+/g).slice(0, 3).map((part) => +part / 255)
    .map((value) => value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4);
  return values[0] * 0.2126 + values[1] * 0.7152 + values[2] * 0.0722;
}
function contrast(a, b) {
  const values = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (values[0] + 0.05) / (values[1] + 0.05);
}
async function checkShellContrast(page) {
  const colors = await page.locator('.topbar').evaluate((header) => {
    const css = (selector) => getComputedStyle(header.querySelector(selector));
    const input = css('.global-search input');
    return {
      shell: getComputedStyle(header).backgroundColor,
      nav: css('.global-nav a').color,
      activeText: css('.global-nav a[aria-current="location"]').color,
      activeBg: css('.global-nav a[aria-current="location"]').backgroundColor,
      inputBg: input.backgroundColor,
      inputEdge: input.borderTopColor,
      placeholder: getComputedStyle(header.querySelector('.global-search input'), '::placeholder').color,
      buttonText: css('.global-search button').color,
      buttonBg: css('.global-search button').backgroundColor,
    };
  });
  assert.equal(colors.shell, 'rgb(0, 55, 98)', 'Private header uses the shared VG navy');
  for (const [text, bg] of [['nav','shell'], ['activeText','activeBg'], ['placeholder','inputBg'], ['buttonText','buttonBg']]) {
    assert.ok(contrast(colors[text], colors[bg]) >= 4.5, `${text} contrast`);
  }
  assert.ok(contrast(colors.inputEdge, colors.inputBg) >= 3, 'Search field outline remains visible');
  await page.locator('.global-search input').focus();
  const focus = await page.locator('.global-search input').evaluate((node) => getComputedStyle(node).outlineColor);
  assert.ok(contrast(focus, colors.shell) >= 3, 'Keyboard focus contrasts against the header');
}
async function noHorizontalOverflow(page, name) {
  const size = await page.evaluate(() => ({
    actual: document.documentElement.scrollWidth, allowed: window.innerWidth,
  }));
  assert.ok(size.actual <= size.allowed + 2,
    `${name} must fit viewport, got ${JSON.stringify(size)}`);
}

// Exercise the real editor script with separate Django-style field labels.
// Mock only the formatted-preview response; Django tests cover its contract.
async function checkFormattedEditorLabels(browser) {
  const page = await browser.newPage();
  try {
    await page.route(`${base}/editor-fixture`, route => route.fulfill({
      contentType: 'text/html',
      body: `<!doctype html><html lang="de"><meta charset="utf-8"><form>
        <input type="hidden" name="csrfmiddlewaretoken" value="fixture">
        <section id="internal"><label for="id_markdown">Vorlagentext (Markdown) <span class="required" aria-label="Pflichtfeld">*</span></label>
          <textarea id="id_markdown" data-editor="true">Interner Testtext</textarea></section>
        <details id="public" open><summary>Öffentliche Fassung</summary>
          <label for="id_public_markdown">Gesonderte öffentliche Textfassung</label>
          <textarea id="id_public_markdown" data-editor="true">Öffentlicher Testtext</textarea></details>
        </form><script src="/backend/static/editor.js" defer></script></html>`,
    }));
    await page.route(`${base}/vorlagen/vorschau/`, async route => {
      const markdown = new URLSearchParams(route.request().postData() || '').get('markdown')?.trim();
      const html = {
        'Interner Testtext': '<p>Interner Testtext</p>',
        'Öffentlicher Testtext': '<p>Öffentlicher Testtext</p>',
      }[markdown];
      await route.fulfill(html ? { json: { html } } : { status: 400, json: {} });
    });
    await page.goto(`${base}/editor-fixture`);
    for (const [selector, name, text] of [
      ['#internal', 'Vorlagentext (Markdown) Pflichtfeld', 'Interner Testtext'],
      ['#public', 'Gesonderte öffentliche Textfassung', 'Öffentlicher Testtext'],
    ]) {
      const panel = page.locator(selector);
      await panel.getByRole('button', { name: 'Formatiert bearbeiten' }).press('Enter');
      const visible = panel.locator('.formatted-editor');
      await visible.waitFor({ state: 'visible', timeout: 5000 });
      const editor = panel.getByRole('textbox', { name, exact: true });
      assert.equal(await editor.count(), 1, 'Formatted editor must reuse its field name');
      assert.equal(await editor.innerText(), text);
      assert.equal(await editor.evaluate(element => element === document.activeElement), true);
    }
    assert.equal(await page.getByRole('textbox', { name: 'Formatierter Vorlagentext', exact: true }).count(), 0);
    for (const [selector, id] of [['#internal', '#id_markdown'], ['#public', '#id_public_markdown']]) {
      await page.locator(selector).getByRole('button', { name: 'Markdown-Quelle bearbeiten' }).press('Enter');
      assert.equal(await page.locator(id).evaluate(element => element === document.activeElement), true);
    }
  } finally {
    await page.close();
  }
}

// The Workbench must consume the exact native server-rendered current link,
// including page/location rather than inventing a second navigation hierarchy.
async function checkCanonicalBreadcrumbs(browser) {
  const fixture = require('node:fs').readFileSync('tests/fixtures/workbench.html', 'utf8');
  const scenarios = [
    { route: 'replica_document', href: '/vorlagen/', label: 'Vorlagen & Vorgänge', current: 'location', width: 320, touch: true },
    { route: 'mail_inbox', href: '/benutzer/', label: 'Administration', current: 'location', width: 390, touch: true },
    { route: 'templates', href: '/vorlagen/', label: 'Vorlagen & Vorgänge', current: 'page', width: 1366, touch: false },
    { route: 'security', href: null, label: 'Anmeldesicherheit', current: null, width: 1366, touch: false },
    { route: 'replica_document', href: null, label: 'Bereitstellung', current: null, width: 390, touch: true, noContext: true },
  ];
  for (const [index, scenario] of scenarios.entries()) {
    const { route, href, label, current, width, touch, noContext } = scenario;
    const context = await browser.newContext({ viewport: { width, height: 900 }, hasTouch: touch, isMobile: touch });
    try {
      let html = fixture.replace('data-bm-route="template_detail"', 'data-bm-route="' + route + '"')
        .replace(' aria-current="location"', '');
      if (href === '/vorlagen/') html = html.replace('<a href="/vorlagen/">', '<a href="/vorlagen/" aria-current="' + current + '">');
      if (href === '/benutzer/') html = html.replace('</nav>', '<a href="/benutzer/" aria-current="location">Administration</a></nav>');
      if (noContext) html = html.replace(/<nav class="global-nav"[\s\S]*?<\/nav>/, '');
      const page = await context.newPage();
      const url = base + '/orientation-' + index;
      await page.route(url, route => route.fulfill({ contentType: 'text/html', body: html }));
      await page.goto(url);
      await page.getByTestId('bm-workbench').waitFor();
      if (width === 320) {
        await page.evaluate(() => document.documentElement.style.setProperty('font-size', '200%', 'important'));
        assert.equal(await page.locator('html').evaluate(node => getComputedStyle(node).fontSize), '32px');
      }
      const native = page.locator('.global-nav a[aria-current]');
      const crumbs = page.locator('.bm-workbench-breadcrumbs');
      const marker = crumbs.locator('[aria-current]');
      assert.equal(await native.count(), current ? 1 : 0);
      assert.equal(await marker.count(), current ? 1 : 0);
      assert.equal(await crumbs.getByText(label, { exact: true }).count(), 1);
      if (current) {
        assert.equal(await native.innerText(), label);
        assert.equal(await native.getAttribute('href'), href);
        assert.equal(await marker.getAttribute('aria-current'), current);
        assert.equal(await marker.innerText(), label);
        if (current === 'location') {
          assert.equal(await marker.getAttribute('href'), href);
          assert.ok((await marker.boundingBox()).height >= 44, 'Parent link meets touch target');
          await crumbs.getByRole('link', { name: 'Heute', exact: true }).focus();
          await page.keyboard.press('Tab');
          assert.equal(await marker.evaluate(node => node === document.activeElement && node.matches(':focus-visible')), true);
        } else {
          assert.equal(await crumbs.locator('a[href="' + href + '"]').count(), 0);
        }
      }
      assert.equal(await crumbs.evaluate(node => node.scrollWidth <= node.clientWidth + 2), true, 'Breadcrumb reflow');
      if (noContext) {
        assert.equal(await crumbs.locator('a').count(), 0, 'No invented parent or home URL');
        assert.equal(await page.getByRole('button', { name: /Schnellwechsel/ }).count(), 0);
        assert.equal(await page.getByRole('button', { name: 'Alle für mich verfügbaren Bereiche öffnen' }).count(), 0);
      } else {
        await page.getByRole('button', { name: /Schnellwechsel/ }).click();
        const quick = page.locator('.bm-quick-modal');
        await quick.getByText('Bereich schnell wechseln').waitFor();
        const quickActive = quick.locator('a[aria-current]');
        assert.equal(await quickActive.count(), current ? 1 : 0);
        if (current) {
          assert.equal(await quickActive.getAttribute('href'), href);
          assert.equal(await quickActive.getAttribute('aria-current'), current);
        }
        await page.keyboard.press('Escape');
        await quick.waitFor({ state: 'hidden' });
        await page.getByRole('button', { name: 'Alle für mich verfügbaren Bereiche öffnen' }).click();
        const drawer = page.locator('.bm-area-drawer');
        await drawer.getByText('Bereiche und Aufgaben').waitFor();
        const drawerActive = drawer.locator('a[aria-current]');
        assert.equal(await drawerActive.count(), current ? 1 : 0);
        if (current) {
          assert.equal(await drawerActive.getAttribute('href'), href);
          assert.equal(await drawerActive.getAttribute('aria-current'), current);
        }
        await page.keyboard.press('Escape');
        await drawer.waitFor({ state: 'hidden' });
        if (current === 'location') {
          await page.route(base + href, route => route.fulfill({ contentType: 'text/html', body: '<h1>Fiktiver Elternbereich</h1>' }));
          await Promise.all([page.waitForURL(base + href), touch ? marker.tap() : marker.press('Enter')]);
        }
      }
    } finally { await context.close(); }
  }
  console.log('Canonical workbench orientation: server parent link, page/location, drawer and quick switch, no-context fallback, keyboard/touch and 320px reflow passed.');
}

(async () => {
  let browser;
  try {
    await ensureServer();
    browser = await chromium.launch(process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH
      ? { executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH } : {});
    await checkFormattedEditorLabels(browser);
    const context = await browser.newContext({ viewport: { width: 1366, height: 900 } });
    const page = await context.newPage();
    const pageErrors = [];
    page.on('pageerror', (error) => pageErrors.push(error.message));
    await page.goto(`${base}/tests/fixtures/workbench.html`, { waitUntil: 'networkidle' });
    await page.getByTestId('bm-workbench').waitFor();
    const glyphs = await page.locator('.bm-workbench svg.svg-inline--fa:visible').evaluateAll(nodes =>
      nodes.map(node => {
        const { width, height } = node.getBoundingClientRect();
        const em = parseFloat(getComputedStyle(node).fontSize);
        return Math.max(width, height) / em;
      }));
    assert.ok(glyphs.length > 0 && glyphs.every(size => size >= 0.75 && size <= 1.5),
      'Workbench icons follow local text size even with automatic Font Awesome CSS disabled');
    await checkShellContrast(page);

    const nativeParent = page.locator('.global-nav a[aria-current="location"]');
    const parent = page.locator('.bm-workbench-breadcrumbs a[aria-current="location"]');
    assert.equal(await parent.innerText(), await nativeParent.innerText());
    assert.equal(await parent.getAttribute('href'), await nativeParent.getAttribute('href'));
    await checkCanonicalBreadcrumbs(browser);
    assert.equal(await page.locator('.bm-workbench-index a[href^="#"]').count(), 5,
      'In-page navigation has links to all real workflow sections');
    assert.equal(await page.getByRole('heading', { name: 'Schulwegsicherung im Ortsbeirat' }).count(), 1,
      'Mantine ribbon never duplicates native page title');
    assert.equal(await page.locator('form[action="/save-step/"] input[name="csrfmiddlewaretoken"]').count(), 1);
    assert.equal(await page.locator('form[action="/save-step/"] input[name="version"]').inputValue(), '13');
    assert.equal(await page.locator('.bm-workbench-actions a[href="/vorlagen/bearbeiten/"]').count(), 1);
    assert.equal(await page.locator('link[href$="/ux-workbench.css"]').count(), 1);
    assert.equal(await page.locator('link[href$="/workspace.css"]').count(), 1);
    await page.locator('.bm-index-link', { hasText: 'Anlagen' }).click();
    assert.equal(new URL(page.url()).hash, '#bm-section-3');

    // CTRL/⌘ K quick switcher must show only routes already emitted by the server.
    assert.equal(await page.locator('.global-nav a[aria-current="location"]').count(), 1);
    await page.keyboard.press('Control+k');
    const quick = page.locator('.bm-quick-modal');
    await quick.getByText('Bereich schnell wechseln').waitFor();
    assert.equal(await quick.locator('a[href="/vorlagen/"]').count(), 1);
    assert.equal(await quick.locator('a[href="/verwaltung/"]').count(), 0);
    await quick.getByRole('textbox', { name: 'Bereich finden' }).fill('Sitz');
    assert.equal(await quick.locator('.bm-quick-results a').count(), 1);
    assert.equal(await quick.locator('.bm-quick-results a[href="/sitzungen/"]').count(), 1);
    await quick.getByRole('textbox', { name: 'Bereich finden' }).fill('Unbekannt');
    await quick.getByText('Kein passender Bereich.').waitFor();
    await page.keyboard.press('Escape');
    await quick.waitFor({ state: 'hidden' });

    await page.getByRole('button', { name: 'Alle für mich verfügbaren Bereiche öffnen' }).click();
    await page.getByText('Bereiche und Aufgaben').waitFor();
    assert.equal(await page.locator('.bm-area-drawer a[href="/vorlagen/"]').count(), 1);
    assert.equal(await page.locator('.bm-area-drawer a[href="/sitzungen/"]').count(), 1);
    assert.equal(await page.locator('.bm-area-drawer a[href="/verwaltung/"]').count(), 0,
      'Workbench must not expose routes outside server-provided global navigation');
    await page.keyboard.press('Escape');
    await page.screenshot({ path: 'workbench-desktop.png', fullPage: true });

    let posted;
    await page.route('**/save-step/', async (route) => {
      posted = new URLSearchParams(route.request().postData());
      await route.fulfill({ status: 200, contentType: 'text/html', body: '<h1>Vom Server bestätigt</h1>' });
    });
    await page.locator('form[action="/save-step/"] textarea').fill('Begründeter Prüfschritt');
    await page.locator('form[action="/save-step/"] button').click();
    await page.waitForURL('**/save-step/');
    assert.equal(posted.get('csrfmiddlewaretoken'), 'test-csrf');
    assert.equal(posted.get('version'), '13');
    assert.equal(posted.get('note'), 'Begründeter Prüfschritt');

    const narrow = await context.newPage();
    await narrow.setViewportSize({ width: 360, height: 800 });
    narrow.on('pageerror', (error) => pageErrors.push(error.message));
    await narrow.goto(`${base}/tests/fixtures/workbench.html`, { waitUntil: 'networkidle' });
    await narrow.getByTestId('bm-workbench').waitFor();
    assert.ok(await narrow.locator(".bm-index-label svg").isVisible(), "Mobile section index keeps its icon");
    await noHorizontalOverflow(narrow, 'Protected workbench 360px');
    for (const selector of ['.global-nav a', '.global-search input', '.global-search button']) {
      assert.ok((await narrow.locator(selector).first().boundingBox()).height >= 44, `Touch target: ${selector}`);
    }
    await narrow.getByRole('button', { name: /Schnellwechsel/ }).click();
    await narrow.locator('.bm-quick-modal').getByRole('textbox', { name: 'Bereich finden' }).waitFor();
    await noHorizontalOverflow(narrow, 'Quick navigation at 360px');
    await narrow.keyboard.press('Escape');
    assert.equal(await narrow.getByRole('heading', { name: 'Schulwegsicherung im Ortsbeirat' }).isVisible(), true);
    await narrow.screenshot({ path: 'workbench-mobile-360.png', fullPage: true });

    const zoom = await context.newPage();
    await zoom.setViewportSize({ width: 860, height: 900 });
    await zoom.goto(`${base}/tests/fixtures/workbench.html`, { waitUntil: 'networkidle' });
    await zoom.addStyleTag({ url: `${base}/tests/fixtures/workbench-zoom.css` });
    await noHorizontalOverflow(zoom, 'Protected workbench at 200% root font');
    assert.equal(await zoom.getByRole('heading', { name: 'Schulwegsicherung im Ortsbeirat' }).isVisible(), true);
    for (const width of [860, 320]) {
      await zoom.setViewportSize({ width, height: 900 });
      if (width === 320) {
        // At double font size on a very narrow screen, check the header
        // independently. Individual workbench sections have their own tests.
        const fits = await zoom.locator('.topbar-main').evaluate((node) =>
          node.scrollWidth <= node.clientWidth + 2);
        assert.equal(fits, true, 'Account actions and context must fit the top bar');
      }
      const account = zoom.locator('.account-actions');
      const security = account.getByRole('link', { name: 'Anmeldesicherheit' });
      const signout = account.getByRole('button', { name: 'Abmelden' });
      for (const control of [security, signout]) {
        assert.equal(await control.isVisible(), true);
        const box = await control.boundingBox();
        assert.ok(box.x >= 0 && box.x + box.width <= width + 2,
          'Account controls must not be clipped horizontally');
      }
      await security.focus();
      await zoom.keyboard.press('Tab');
      assert.equal(await signout.evaluate((node) => node === document.activeElement), true);
    }

    const noJs = await browser.newContext({ javaScriptEnabled: false, viewport: { width: 360, height: 800 } });
    const plain = await noJs.newPage();
    await plain.goto(`${base}/tests/fixtures/workbench.html`);
    assert.equal(await plain.locator('#bm-workbench-root').isHidden(), true);
    assert.equal(await plain.locator('.global-nav a[aria-current="location"]').count(), 1);
    assert.equal(await plain.getByRole('button', { name: /Schnellwechsel/ }).count(), 0);
    assert.equal(await plain.locator('form[action="/save-step/"] button').isVisible(), true);
    assert.equal(await plain.locator('.ui-panel h2').count(), 5);
    await noHorizontalOverflow(plain, 'No-JS protected layout 360px');

    await plain.setViewportSize({ width: 320, height: 800 });
    await plain.evaluate(() => document.documentElement.style.setProperty('font-size', '200%', 'important'));
    assert.equal(await plain.locator('html').evaluate(node => getComputedStyle(node).fontSize), '32px');
    const footer = plain.locator('footer');
    const footerStyles = await footer.evaluate((node) => {
      const css = getComputedStyle(node);
      return { ink: css.color, paper: css.backgroundColor };
    });
    assert.notEqual(footerStyles.paper, 'rgba(0, 0, 0, 0)', 'Private footer pairs text with an opaque surface');
    assert.ok(contrast(footerStyles.ink, footerStyles.paper) >= 4.5, 'Private footer text contrast');
    // Use the real server-shell text, which is longer than the fixture's original label.
    const footerText = require('node:fs').readFileSync('backend/templates/base.html', 'utf8')
      .match(/<footer>([^<]*)<\/footer>/)[1];
    await footer.evaluate((node, text) => {
      node.textContent = text;
      node.style.setProperty('line-height', '1.5', 'important');
      node.style.setProperty('letter-spacing', '.12em', 'important');
      node.style.setProperty('word-spacing', '.16em', 'important');
    }, footerText);
    for (const forcedColors of ['none', 'active']) {
      await plain.emulateMedia({ forcedColors });
      assert.ok(await footer.evaluate((node) => node.scrollWidth <= node.clientWidth),
        `Private footer fits 320px with 200% text and larger spacing (${forcedColors})`);
    }
    await plain.emulateMedia({ forcedColors: 'none' });
    const toolbar = plain.locator('.workspace-toolbar');
    const toolbarFits = await toolbar.evaluate(node => node.scrollWidth <= node.clientWidth + 2);
    assert.ok(toolbarFits, 'Native navigation links and search must fit at 320px and 200% text');
    const destination = toolbar.getByRole('link', { name: 'Mein Arbeitsbereich' });
    const query = toolbar.getByRole('searchbox', { name: 'Sitzungen und Vorlagen im Arbeitskontext suchen' });
    const search = toolbar.getByRole('button', { name: 'Suchen' });
    await destination.focus();
    await plain.keyboard.press('Tab');
    assert.equal(await query.evaluate(node => node === document.activeElement), true);
    await query.fill('Bauausschuss');
    await plain.keyboard.press('Tab');
    assert.equal(await search.evaluate(node => node === document.activeElement), true);
    const inputBox = await query.boundingBox();
    const buttonBox = await search.boundingBox();
    assert.ok(inputBox.x + inputBox.width <= buttonBox.x || inputBox.y + inputBox.height <= buttonBox.y,
      'Search action must not cover the editable query');
    await plain.keyboard.press('Enter');
    await plain.waitForURL(url => url.searchParams.get('q') === 'Bauausschuss');

    const publicPage = await noJs.newPage();
    await publicPage.goto(`${base}/tests/fixtures/public_workbench.html`);
    assert.equal(await publicPage.getByRole('heading', { name: 'Entscheidungen nachvollziehen.' }).isVisible(), true);
    assert.equal(await publicPage.locator('.bm-workbench').count(), 0);
    assert.equal(await publicPage.locator('script[src*="workbench.js"]').count(), 0);
    assert.equal(await publicPage.locator('form[method="get"] [name="organisation"]').count(), 1);
    const publicInput = publicPage.getByRole('searchbox', { name: 'Suchbegriff' });
    const field = await publicInput.evaluate(node => ({fill: getComputedStyle(node).backgroundColor,
      border: getComputedStyle(node).borderTopColor}));
    assert.ok(contrast(field.fill, field.border) >= 3, 'Public search field has a visible outline');
    await publicPage.keyboard.press('Tab');
    await publicPage.keyboard.press('Tab');
    assert.equal(await publicInput.evaluate(node => node.matches(':focus-visible')), true);
    const publicFocus = await publicInput.evaluate(node => getComputedStyle(node).outlineColor);
    assert.ok(contrast(publicFocus, 'rgb(255,255,255)') >= 3, 'Keyboard focus contrasts against the search panel');
    assert.ok((await publicPage.getByRole('link', {name:'Zurücksetzen'}).boundingBox()).height >= 44,
      'Filter reset is large enough for touch');
    await noHorizontalOverflow(publicPage, 'Public search 360px');
    await publicPage.screenshot({ path: 'workbench-public-360.png', fullPage: true });
    // Keep the entire venue and date available at text zoom, including on an
    // intermediate width where the narrow-layout rules no longer apply.
    for (const [width, touch] of [[320, true], [390, true], [531, true], [768, false], [1440, false]]) {
      const context = await browser.newContext({
        javaScriptEnabled: false, viewport: { width, height: 900 }, isMobile: touch, hasTouch: touch,
      });
      try {
        const results = await context.newPage();
        await results.goto(`${base}/tests/fixtures/public_venue_reflow.html`);
        await results.evaluate(() => document.documentElement.style.setProperty('font-size', '200%', 'important'));
        const metadata = results.locator('#public-result-long-venue');
        const fit = await metadata.evaluate((node) => {
          const range = document.createRange();
          range.selectNodeContents(node);
          const { clientWidth: viewport, scrollWidth: page } = document.documentElement;
          const overflow = [];
          if (page > viewport + 1) {
            const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
            while (walker.nextNode() && overflow.length < 8) {
              const text = walker.currentNode;
              if (!text.textContent.trim()) continue;
              const textRange = document.createRange();
              textRange.selectNodeContents(text);
              const right = Math.max(...Array.from(textRange.getClientRects(), part => part.right));
              if (right <= viewport + 1) continue;
              const parent = text.parentElement;
              overflow.push({
                tag: parent.localName, id: parent.id, classes: parent.className,
                right: Math.round(right), font: getComputedStyle(parent).font,
              });
            }
            for (const element of document.body.querySelectorAll('*')) {
              if (overflow.length >= 12) break;
              const right = element.getBoundingClientRect().right;
              if (right <= viewport + 1) continue;
              overflow.push({ tag: element.localName, id: element.id, classes: element.className,
                boxRight: Math.round(right) });
            }
          }
          return {
            viewport, page, overflow,
            left: Math.min(...Array.from(range.getClientRects(), part => part.left)),
            right: Math.max(...Array.from(range.getClientRects(), part => part.right)),
          };
        });
        assert.ok(fit.viewport <= width + 1 && fit.page <= fit.viewport + 1
          && fit.left >= -1 && fit.right <= fit.viewport + 1,
        `Long public venue must remain visible within ${width}px, got ${JSON.stringify(fit)}`);
        assert.equal(await metadata.locator('time').getAttribute('datetime'), '2027-01-13T10:15:00+01:00');
        assert.equal(await results.getByRole('link', { name: /Sitzung zum Haushalt.*13\.01\.2027.*Verbandsgemeindeverwaltungssitzungssaal/ }).isVisible(), true);
      } finally {
        await context.close();
      }
    }
    assert.deepEqual(pageErrors, [], 'No uncaught browser errors');
    console.log('Workbench browser: Mantine navigation, authorized links, CSRF/version POST, 360px/200% font, no-JS and public boundary passed.');
  } finally {
    if (browser) await browser.close();
    server.kill();
  }
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
