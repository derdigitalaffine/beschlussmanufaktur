/* Real authenticated link-picker GET/CSRF POST through loopback WSGI. */
const assert = require('node:assert/strict');
const { chromium } = require('playwright');
const { spawn } = require('node:child_process');

const base = 'http://127.0.0.1:8773';
const server = spawn(process.env.TEST_PYTHON || 'python',
  ['tests/template_link_picker_fixture.py'], {stdio:['ignore','pipe','pipe']});
let logs = '';
server.stderr.on('data', chunk => { logs += chunk; });

async function ready() {
  return new Promise((resolve,reject) => {
    let line = '';
    const timeout = setTimeout(()=>reject(new Error('Fixture startup timed out')),30000);
    server.stdout.on('data', chunk => {
      line += String(chunk);
      const nl=line.indexOf('\n');
      if(nl === -1) return;
      clearTimeout(timeout);
      try {resolve(JSON.parse(line.slice(0,nl)));}
      catch {reject(new Error('Invalid fixture startup metadata'));}
    });
    server.on('exit',code=>{clearTimeout(timeout);reject(new Error('Fixture exited '+code));});
  });
}
async function reflow(page, width, enlarged) {
  if(enlarged) await page.evaluate(()=>document.documentElement.style.setProperty('font-size','200%','important'));
  const sizing = await page.evaluate(()=>({
    viewport:document.documentElement.clientWidth, scroll:document.documentElement.scrollWidth,
    rootFont:parseFloat(getComputedStyle(document.documentElement).fontSize),
    mainScroll:document.querySelector('.bm-task-grid').scrollWidth,
    mainWidth:document.querySelector('.bm-task-grid').clientWidth,
  }));
  assert(sizing.scroll <= sizing.viewport+1, 'Page overflow at '+width+'px '+JSON.stringify(sizing));
  assert(sizing.mainScroll <= sizing.mainWidth+1, 'Picker grid overflow at '+width+'px');
  if(enlarged) assert(sizing.rootFont >=32,'Expected 200% root text size');
}
async function targetSize(locator, label) {
  const box=await locator.boundingBox();
  assert(box && box.width >=44 && box.height >=44, label+' target '+JSON.stringify(box));
}
async function keyboardFocus(page, target) {
  let focused=false;
  for(let i=0;i<60;i++){
    await page.keyboard.press('Tab');
    if(await target.evaluate(node=>document.activeElement===node)){focused=true;break;}
  }
  assert(focused, 'Keyboard can reach '+await target.getAttribute('id'));
  assert(await target.evaluate(node=>node.matches(':focus-visible') && getComputedStyle(node).outlineStyle !== 'none'),
    'Visible keyboard focus');
}
async function contents(page, fixture) {
  const main=page.locator('#inhalt');
  const html=await main.innerHTML();
  assert(!html.includes(fixture.hiddenId),'Hidden target ID must not appear');
  for(const text of ['Nicht sichtbares Testziel','2027/99','AZ-VERBORGEN','Nicht sichtbare Beziehungsnotiz']) {
    assert(!html.includes(text),'Hidden target metadata must not appear: '+text);
  }
  return main;
}

(async()=>{
  let browser;
  try {
    const fixture=await ready();
    browser=await chromium.launch();
    const cases=[[320,false,true,true],[390,true,true,true],[1280,true,false,false]];
    for(let i=0;i<cases.length;i++){
      const [width,javaScriptEnabled,touch,enlarged]=cases[i];
      const source=fixture.sources[i];
      const context=await browser.newContext({
        javaScriptEnabled,hasTouch:touch,viewport:{width,height:900}
      });
      try {
        await context.addCookies([{name:fixture.cookieName,value:fixture.cookieValue,url:base,httpOnly:true,sameSite:'Strict'}]);
        const page=await context.newPage();
        await page.goto(base+source.detail);
        const opener=page.getByRole('link',{name:/Vorlagen suchen und verknüpfen/});
        assert.equal(await opener.count(),1);
        if(touch) await opener.tap(); else await opener.click();
        await page.waitForURL(base+source.picker);
        await reflow(page,width,enlarged);
        await contents(page,fixture);
        const search=page.getByLabel('Betreff, Vorlagennummer oder Aktenzeichen',{exact:true});
        const searchButton=page.getByRole('button',{name:'Vorlagen suchen',exact:true});
        await targetSize(search,'Search input');
        await targetSize(searchButton,'Search button');
        await keyboardFocus(page,search);
        await page.keyboard.type('Fiktiver gemeinsamer Bezug');
        await Promise.all([page.waitForURL(url=>url.searchParams.get('q')==='Fiktiver gemeinsamer Bezug' && url.hash==='#link-results'),page.keyboard.press('Enter')]);
        await reflow(page,width,enlarged);
        await contents(page,fixture);
        const select=page.getByLabel('Vorlage auswählen',{exact:true});
        assert.equal(await select.locator('option').count(),3,'Only two authorized matching targets and the placeholder');
        assert.equal(await select.locator('option').filter({hasText:'2027/41'}).count(),1);
        assert.equal(await select.locator('option').filter({hasText:'2027/42'}).count(),1);
        assert.equal(await select.locator('option').filter({hasText:'AZ-BETA'}).count(),1);
        assert.equal(await select.inputValue(),'');
        const submit=page.getByRole('button',{name:'Ausgewählte Vorlage verknüpfen',exact:true});
        const description=page.getByLabel('Beziehung / Anlass (optional)',{exact:true}).filter({visible:true});
        await targetSize(select,'Target select');
        await targetSize(submit,'Submit button');
        let writes=0;
        page.on('request',req=>{
          if(req.method()==='POST' && new URL(req.url()).pathname===source.picker) writes++;
        });
        if(touch) await submit.tap(); else await submit.click();
        assert.equal(writes,0,'Native required selection must prevent empty submission');
        assert.equal(await select.evaluate(node=>node.validity.valueMissing),true);
        // Browser automation chooses the native option by its already visible
        // value. This is not a claim about a physical OS-native picker.
        await select.selectOption(fixture.newId);
        assert.equal(await select.inputValue(),fixture.newId);
        await select.focus();
        await page.keyboard.press('Tab');
        assert(await description.evaluate(node=>document.activeElement===node && node.matches(':focus-visible')));
        await targetSize(description,'Description control');
        await description.fill('Neuer synthetischer Bezug');
        const versionBefore=await select.evaluate(node=>node.form.elements.expected_version.value);
        assert.equal(versionBefore,'3');
        assert.equal(await select.evaluate(node=>node.form.elements.return_picker.value),'1');
        assert(await select.evaluate(node=>Boolean(node.form.elements.csrfmiddlewaretoken.value)));
        await Promise.all([
          page.waitForURL(url=>url.pathname===source.picker && url.search===''),
          touch?submit.tap():submit.click()
        ]);
        assert.equal(writes,1);
        await reflow(page,width,enlarged);
        const main=await contents(page,fixture);
        assert((await main.locator('.page-heading').innerText()).includes('Fassung 4'));
        const stored=main.getByRole('heading',{name:'Aktuell gespeicherte lesbare Verknüpfungen'}).locator('..').locator('..').locator('..');
        assert.equal(await main.locator('.bm-record-list .bm-record').count(),2);
        assert.equal(await main.locator('.bm-record-list').getByText('Neuer synthetischer Bezug',{exact:true}).count(),1);
        const targetLink=main.locator('.bm-record-list a').filter({hasText:/Vorlage 2 öffnen/});
        await targetSize(targetLink,'Stored link');
        await page.reload();
        await reflow(page,width,enlarged);
        assert.equal(await page.locator('.bm-record-list .bm-record').count(),2);
        assert((await page.locator('.page-heading').innerText()).includes('Fassung 4'));
        const back=page.getByRole('link',{name:/Zur Ausgangsvorlage/});
        if(touch) await back.tap(); else await back.click();
        await page.waitForURL(base+source.detail+'#verknuepfung');
        assert.equal(await page.locator('#verknuepfung').count(),1);
        assert((await page.locator('#inhalt').innerText()).includes('Unveränderter Originaltext'));
        console.log('Template-link picker '+width+'px '+(enlarged?'200%':'100%')
          +' '+(javaScriptEnabled?'JS':'no-JS')+': search, focus, 44px controls, native validation, one actual CSRF POST, persisted relationship/version and return verified.');
      } finally {await context.close();}
    }
  } finally {
    if(browser) await browser.close();
    server.kill();
  }
})().catch(error=>{console.error(error,logs);process.exitCode=1;});
