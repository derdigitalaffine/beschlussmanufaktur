/* Real native registry filters and CSRF relation forms through loopback WSGI. */
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const base='http://127.0.0.1:8774';
const server=spawn(process.env.TEST_PYTHON||'python',['tests/registry_record_filters_fixture.py'],{stdio:['ignore','pipe','pipe']});
let logs='';
server.stderr.on('data',chunk=>{logs+=chunk;});

async function ready(){
  return new Promise((resolve,reject)=>{
    let line='';
    const timeout=setTimeout(()=>reject(new Error('Fixture startup timed out')),30000);
    server.stdout.on('data',chunk=>{
      line+=String(chunk);
      const nl=line.indexOf('\n');
      if(nl===-1)return;
      clearTimeout(timeout);
      try{resolve(JSON.parse(line.slice(0,nl)));}
      catch{reject(new Error('Invalid fixture startup metadata'));}
    });
    server.on('exit',code=>{clearTimeout(timeout);reject(new Error('Fixture exited '+code));});
  });
}
async function reflow(page,width,enlarged){
  if(enlarged)await page.evaluate(()=>document.documentElement.style.setProperty('font-size','200%','important'));
  const sizing=await page.evaluate(()=>{
    const form=document.querySelector('#stammdaten .ui-filter');
    return {viewport:document.documentElement.clientWidth,scroll:document.documentElement.scrollWidth,
      rootFont:parseFloat(getComputedStyle(document.documentElement).fontSize),
      filterScroll:form.scrollWidth,filterWidth:form.clientWidth};
  });
  assert(sizing.scroll<=sizing.viewport+1,'Page overflow at '+width+'px '+JSON.stringify(sizing));
  assert(sizing.filterScroll<=sizing.filterWidth+1,'Filter overflow at '+width+'px');
  if(enlarged)assert(sizing.rootFont>=32,'Expected 200% root text size');
}
async function size(locator,label){
  const box=await locator.boundingBox();
  assert(box && box.width>=44 && box.height>=44,label+' target '+JSON.stringify(box));
}
async function keyboardFocus(page,target){
  let focused=false;
  for(let i=0;i<80;i++){
    await page.keyboard.press('Tab');
    if(await target.evaluate(node=>document.activeElement===node)){focused=true;break;}
  }
  assert(focused,'Keyboard can reach '+await target.getAttribute('id'));
  assert(await target.evaluate(node=>node.matches(':focus-visible') && getComputedStyle(node).outlineStyle!=='none'),
    'Visible keyboard focus');
}
async function activate(locator,touch){
  if(touch)await locator.tap();else await locator.click();
}
async function assertScope(page,fixture,archived,active,count){
  const records=page.locator('#stammdaten');
  assert.equal(await records.locator('.ui-list .ui-item').count(),count);
  assert.equal(await records.locator('a[href="'+fixture.archived+'"]').count(),archived?1:0);
  assert.equal(await records.locator('a[href="'+fixture.active+'"]').count(),active?1:0);
  assert.equal(await records.locator('a[href="'+fixture.hidden+'"]').count(),0);
  assert(!(await records.innerText()).includes('Nicht in dieser Körperschaft angebotener Ratssaal'));
  assert.equal(await page.locator('#besetzungen a[href="'+fixture.mandate+'"]').count(),1,'Mandates remain visible');
}

(async()=>{
  let browser;
  try{
    const fixture=await ready();
    browser=await chromium.launch();
    const cases=[[320,false,true,true],[390,true,true,true],[1280,true,false,false]];
    for(let i=0;i<cases.length;i++){
      const [width,javaScriptEnabled,touch,enlarged]=cases[i],data=fixture.cases[i];
      const context=await browser.newContext({javaScriptEnabled,hasTouch:touch,viewport:{width,height:900}});
      try{
        await context.addCookies([{name:data.cookieName,value:data.cookieValue,url:base,httpOnly:true,sameSite:'Strict'}]);
        const page=await context.newPage();
        await page.goto(base+fixture.registry);
        await reflow(page,width,enlarged);
        await assertScope(page,data,true,true,8);
        const form=page.getByRole('search',{name:'Stammdaten durchsuchen und filtern'});
        const query=form.getByLabel('Bezeichnung',{exact:true});
        const kind=form.getByLabel('Datensatzart',{exact:true});
        const archive=form.getByLabel('Archivkennzeichen',{exact:true});
        const button=form.getByRole('button',{name:'Stammdaten filtern',exact:true});
        for(const [locator,label] of [[query,'Search'],[kind,'Type select'],[archive,'Archive select'],[button,'Filter submit']]){
          await size(locator,label);
        }
        let writes=0,searches=0;
        page.on('request',req=>{
          if(req.isNavigationRequest() && new URL(req.url()).pathname===fixture.registry){
            if(req.method()==='POST')writes++;else searches++;
          }
        });
        await keyboardFocus(page,query);
        await page.keyboard.type('Ratssaal');
        await page.keyboard.press('Tab');
        assert(await kind.evaluate(node=>document.activeElement===node && node.matches(':focus-visible')));
        // Native select is operated by browser automation; no OS picker claim.
        await kind.selectOption('room');
        await archive.selectOption('archived');
        const urlMatch=url=>url.searchParams.get('record_q')==='Ratssaal'
          && url.searchParams.get('record_kind')==='room' && url.searchParams.get('record_archive')==='archived'
          && url.hash==='#records-title';
        await Promise.all([page.waitForURL(urlMatch),activate(button,touch)]);
        await reflow(page,width,enlarged);
        await assertScope(page,data,true,false,1);
        assert.equal(await query.inputValue(),'Ratssaal');
        assert.equal(await kind.inputValue(),'room');
        assert.equal(await archive.inputValue(),'archived');
        assert((await page.locator('#stammdaten').innerText()).includes('1 von 8 Stammdatensätze angezeigt'));
        assert.equal(await page.locator('#records-title').count(),1,'Existing local focus target');
        assert.equal(writes,0,'Filtering is GET-only');
        const reset=form.getByRole('link',{name:'Filter zurücksetzen',exact:true});
        await size(reset,'Reset');
        await Promise.all([page.waitForURL(base+fixture.registry+'#records-title'),activate(reset,touch)]);
        await reflow(page,width,enlarged);
        await assertScope(page,data,true,true,8);
        assert.equal(await query.inputValue(),'');
        assert.equal(await kind.inputValue(),'');
        assert.equal(await archive.inputValue(),'');
        await query.fill('Unauffindbarer Begriff');
        await Promise.all([page.waitForURL(url=>url.searchParams.get('record_q')==='Unauffindbarer Begriff'),activate(button,touch)]);
        await reflow(page,width,enlarged);
        await assertScope(page,data,false,false,0);
        assert.equal(await page.getByRole('heading',{name:'Keine passenden Stammdatensätze'}).count(),1);
        assert.equal(await page.getByRole('heading',{name:'Das Register ist noch leer'}).count(),0);
        const all=page.getByRole('link',{name:'Alle Stammdatensätze ansehen'});
        await size(all,'All records recovery');
        await Promise.all([page.waitForURL(base+fixture.registry+'#records-title'),activate(all,touch)]);
        await assertScope(page,data,true,true,8);
        await query.fill('Ratssaal');
        await kind.selectOption('room');
        await archive.selectOption('archived');
        await Promise.all([page.waitForURL(urlMatch),activate(button,touch)]);
        await reflow(page,width,enlarged);
        const details=page.locator('.registry-relations');
        if(!await details.evaluate(node=>node.open))await activate(details.locator('summary'),touch);
        const relation=page.locator('#registry-relation-form form');
        await relation.locator('select[name="target"]').selectOption(data.partner);
        await relation.locator('[name="description"]').fill('Fiktive gemeinsame Verwaltung');
        await relation.locator('[name="responsibility"]').fill('Fiktive Teststelle');
        await relation.locator('[name="starts_on"]').fill('2030-07-14');
        await relation.locator('[name="ends_on"]').fill('2030-07-12');
        assert(await relation.locator('[name="csrfmiddlewaretoken"]').inputValue());
        const relationSubmit=relation.getByRole('button',{name:'Beziehung hinzufügen'});
        await Promise.all([page.waitForResponse(resp=>resp.request().method()==='POST' &&
          new URL(resp.url()).pathname===fixture.registry && resp.status()===200),
          activate(relationSubmit,touch)]);
        await page.getByText('Ungültiger Zeitraum.',{exact:true}).waitFor();
        await reflow(page,width,enlarged);
        await assertScope(page,data,true,false,1);
        assert.equal(await relation.locator('[name="description"]').inputValue(),'Fiktive gemeinsame Verwaltung');
        assert.equal(await relation.locator('[name="ends_on"]').inputValue(),'2030-07-12');
        assert.equal(await archive.inputValue(),'archived');
        assert.equal(await details.evaluate(node=>node.open),true);
        assert.equal(writes,1);
        await relation.locator('[name="ends_on"]').fill('2030-07-19');
        await Promise.all([page.waitForURL(url=>url.pathname===fixture.registry && !url.search),activate(relationSubmit,touch)]);
        await reflow(page,width,enlarged);
        await assertScope(page,data,true,true,8);
        assert.equal(writes,2);
        // Activate filter again; saved relation and unrelated mandate remain.
        await query.fill('Ratssaal');
        await kind.selectOption('room');
        await archive.selectOption('archived');
        await Promise.all([page.waitForURL(urlMatch),activate(button,touch)]);
        if(!await details.evaluate(node=>node.open))await activate(details.locator('summary'),touch);
        assert.equal(await details.getByText('Fiktive gemeinsame Verwaltung',{exact:true}).count(),1);
        assert((await details.innerText()).includes('19.07.2030'));
        await assertScope(page,data,true,false,1);
        assert(searches>=6,'Actual browser navigations for filters, resets, and redirect');
        console.log('Registry filters '+width+'px '+(enlarged?'200%':'100%')+' '+(javaScriptEnabled?'JS':'no-JS')
          +': scoped search/type/archive, focus, 44px controls, reset/null result, preserved mandate, actual rejected and corrected relation CSRF POST verified.');
      }finally{await context.close();}
    }
  }finally{if(browser)await browser.close();server.kill();}
})().catch(error=>{console.error(error,logs);process.exitCode=1;});
