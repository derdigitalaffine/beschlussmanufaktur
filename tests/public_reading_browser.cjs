/* Real public Django page, no JavaScript and synthetic records only. */
const assert = require('node:assert/strict');
const { chromium } = require('playwright');
const { spawn } = require('node:child_process');

const base = 'http://localhost:8772';
const server = spawn(process.env.TEST_PYTHON || 'python', ['tests/public_reading_fixture.py'], {stdio:['ignore','pipe','pipe']});
let logs = '';
server.stderr.on('data', chunk => { logs += chunk; });

function contrast(a, b) {
  function luminance(rgb) {
    const values = rgb.match(/\d+(?:\.\d+)?/g).slice(0,3).map(Number).map(v => v/255);
    return values.map(v=>v<=.04045?v/12.92:((v+.055)/1.055)**2.4)
      .reduce((sum,v,i)=>sum+v*[.2126,.7152,.0722][i],0);
  }
  const [lo, hi] = [luminance(a), luminance(b)].sort((x,y)=>x-y);
  return (hi+.05)/(lo+.05);
}
async function checkContrast(locator, card, label) {
  const pair = await locator.evaluate((node, selector) => ({
    fg:getComputedStyle(node).color,
    bg:getComputedStyle(node.closest(selector)).backgroundColor,
  }), card);
  const ratio = contrast(pair.fg, pair.bg);
  assert(ratio >= 4.5, label + ': contrast ' + ratio.toFixed(3) + ' (' + JSON.stringify(pair) + ')');
  return ratio;
}
async function reflow(page, width, enlarged) {
  if (enlarged) await page.evaluate(()=>{ document.documentElement.style.fontSize='200%'; });
  const result = await page.evaluate(()=>({
    viewport: document.documentElement.clientWidth, scroll:document.documentElement.scrollWidth,
    rootFont:parseFloat(getComputedStyle(document.documentElement).fontSize),
  }));
  assert(result.scroll <= result.viewport+1, 'Horizontal overflow at '+width+'px '+JSON.stringify(result));
  if (enlarged) assert(result.rootFont >= 32, 'Expected 200% root text size');
}
async function ready() {
  await new Promise((resolve,reject)=>{
    const timer=setTimeout(()=>reject(new Error('Fixture startup: '+logs)),25000);
    server.stdout.on('data',chunk=>{
      if(String(chunk).includes('READY')) {clearTimeout(timer);resolve();}
    });
    server.on('exit',code=>{clearTimeout(timer);reject(new Error('Fixture exit '+code+': '+logs));});
  });
}
(async()=>{
  let browser;
  try {
    await ready();
    browser = await chromium.launch();
    const context = await browser.newContext({javaScriptEnabled:false,hasTouch:true,viewport:{width:390,height:844}});
    const page = await context.newPage();
    await page.goto(base+'/');
    const ids = await page.locator('[id^="public-result-"],[id^="public-upcoming-"]').evaluateAll(nodes=>nodes.map(node=>node.id));
    assert.equal(new Set(ids).size, ids.length, 'Result and upcoming record IDs stay unique');
    assert.equal(await page.locator('[id^="public-upcoming-kind-"]').count(),1);
    const cases = [[320,true],[390,true],[1280,false]];
    for (const [width,large] of cases) {
      await page.setViewportSize({width,height:844});
      await page.goto(base+'/?q=Fiktiver+gemeinsamer+Betreff');
      await reflow(page,width,large);
      const results = page.locator('.bm-public-results');
      for (const label of ['Sitzung','Vorlage','Niederschrift','Gremium','Körperschaft','Person']) {
        const name = new RegExp('^Fiktiver gemeinsamer Betreff '+label+'$', 'i');
        assert.equal(await results.getByRole('link',{name}).count(),1,'Link name includes '+label);
      }
      const dated = results.getByRole('link',{name:/^Fiktiver gemeinsamer Betreff Sitzung 15\.01\.2099, 10:15 Uhr.*FiktiverRathausSitzungssaal/i});
      assert.equal(await dated.count(),1,'Dated link preserves existing date/venue plus type');
      const target = results.getByRole('link',{name:/^Fiktiver gemeinsamer Betreff Niederschrift$/i});
      const metaRatio = await checkContrast(results.locator('.bm-public-result-meta time').first(),'.bm-public-result','Date/venue at '+width+'px');
      assert((await target.boundingBox()).height >=44,'44px result link target');
      let focused=false;
      for(let i=0;i<45;i++){
        await page.keyboard.press('Tab');
        if(await target.evaluate(node=>document.activeElement===node)){focused=true;break;}
      }
      assert(focused, 'Keyboard can reach the same uniquely named result');
      const focus = await target.evaluate(node=>({visible:node.matches(':focus-visible'),outline:getComputedStyle(node).outlineStyle}));
      assert(focus.visible && focus.outline!=='none','Visible keyboard focus');
      await target.tap();
      await page.waitForURL(/\/informationen\//);
      await reflow(page,width,large);
      const detailRatio=await checkContrast(page.locator('.bm-public-document-heading p'),'.bm-public-document','Version hint at '+width+'px');
      await page.getByRole('link',{name:/Zurück zu den Suchergebnissen/}).tap();
      await page.waitForURL(/#public-search-return$/);
      await reflow(page,width,large);
      assert.equal(await page.locator('#public-search-return').count(),1,'Exactly one return target');
      assert.equal(await page.getByRole('link',{name:/^Fiktiver gemeinsamer Betreff Niederschrift$/i}).getAttribute('id'),'public-search-return');
      console.log('Public reading '+width+'px '+(large?'200%':'100%')+': date/venue '+metaRatio.toFixed(3)+':1, version hint '+detailRatio.toFixed(3)+':1; named result, keyboard, touch and return passed.');
    }
    await context.close();
  } finally {
    if(browser) await browser.close();
    server.kill();
  }
})().catch(error=>{console.error(error,logs);process.exitCode=1;});
