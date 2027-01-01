/* Real authenticated list and detail GETs for the projected template worklist. */
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const base='http://127.0.0.1:8776';
const server=spawn(process.env.TEST_PYTHON||'python',['tests/template_worklist_projection_fixture.py'],{stdio:['ignore','pipe','pipe']});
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
    const worklist=document.querySelector('.template-worklist');
    return {viewport:document.documentElement.clientWidth,scroll:document.documentElement.scrollWidth,
      rootFont:parseFloat(getComputedStyle(document.documentElement).fontSize),
      worklistScroll:worklist.scrollWidth,worklistWidth:worklist.clientWidth};
  });
  assert(sizing.scroll<=sizing.viewport+1,'Page overflow at '+width+'px '+JSON.stringify(sizing));
  assert(sizing.worklistScroll<=sizing.worklistWidth+1,'Worklist overflow at '+width+'px');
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
async function assertScope(page,data,count){
  const result=page.locator('section[aria-labelledby="template-results"]');
  assert.equal(await result.locator('.ui-list .ui-item').count(),count);
  assert.equal(await result.locator('a[href="'+data.hidden+'"]').count(),0);
  assert.equal(await result.locator('a[href="'+data.outside+'"]').count(),0);
  const html=await result.innerHTML();
  for(const marker of ['Nicht sichtbarer Fiktiver gemeinsamer Bezug','Fremde Körperschaft Fiktiver gemeinsamer Bezug',
    '2027/99','AZ-VERBORGEN','2027/77','AZ-FREMD','Original-Endmarke vollständig',
    'Synthetische getrennte öffentliche Fassung','Synthetisches Zusatzfeld']){
    assert(!html.includes(marker),'Not projected: '+marker);
  }
  return result;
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
        await page.goto(base+fixture.list);
        await reflow(page,width,enlarged);
        let result=await assertScope(page,data,24);
        assert.equal(await result.locator('a[href="'+data.first+'"]').count(),1);
        assert.equal(await result.locator('a[href="'+data.second+'"]').count(),1);
        assert((await result.innerText()).includes('Fiktiver Fachbereich'));
        assert((await result.innerText()).includes('Fassung 2'));
        const form=page.getByRole('search',{name:'Vorlagen durchsuchen und filtern'});
        const query=form.getByLabel('Betreff, Vorlagennummer oder Aktenzeichen',{exact:true});
        const state=form.getByLabel('Bearbeitungsstand',{exact:true});
        const submit=form.getByRole('button',{name:'Ergebnisse anzeigen',exact:true});
        for(const [locator,label] of [[query,'Search'],[state,'State select'],[submit,'Search submit']])await size(locator,label);
        await keyboardFocus(page,query);
        await page.keyboard.type('Fiktiver gemeinsamer Bezug');
        await page.keyboard.press('Tab');
        assert(await state.evaluate(node=>document.activeElement===node && node.matches(':focus-visible')));
        await state.selectOption(data.state);
        let writes=0,searches=0;
        page.on('request',req=>{
          if(req.isNavigationRequest() && new URL(req.url()).pathname===fixture.list){
            if(req.method()==='POST')writes++;else searches++;
          }
        });
        const expectedQuery=q=>url=>url.searchParams.get('q')===q && url.searchParams.get('state')===data.state && url.hash==='#template-results';
        await Promise.all([page.waitForURL(expectedQuery('Fiktiver gemeinsamer Bezug')),activate(submit,touch)]);
        await reflow(page,width,enlarged);
        result=await assertScope(page,data,2);
        assert.equal(await query.inputValue(),'Fiktiver gemeinsamer Bezug');
        assert.equal(await state.inputValue(),data.state);
        assert((await result.innerText()).includes('2 Vorlagen angezeigt'));
        const nav=page.getByRole('navigation',{name:'Schnellfilter nach Bearbeitungsstand'});
        assert.equal(await nav.locator('[aria-current="page"]').count(),1);
        assert((await nav.locator('[aria-current="page"]').innerText()).includes('2'));
        assert.equal(await result.locator('a[href="'+data.first+'"]').count(),1);
        assert.equal(await result.locator('a[href="'+data.second+'"]').count(),1);
        await query.fill('AZ & 42');
        await Promise.all([page.waitForURL(expectedQuery('AZ & 42')),activate(submit,touch)]);
        await reflow(page,width,enlarged);
        result=await assertScope(page,data,1);
        assert.equal(await result.locator('a[href="'+data.first+'"]').count(),0);
        const link=result.locator('a[href="'+data.second+'"]');
        assert.equal(await link.count(),1);
        assert((await result.innerText()).includes('Aktenzeichen: AZ & 42'));
        assert((await result.innerText()).includes('1 Vorlage angezeigt'));
        await size(link,'Open actual template link');
        await keyboardFocus(page,link);
        const beforeDetail=page.url();
        await Promise.all([page.waitForURL(base+data.second),activate(link,touch)]);
        // The authorized detail still loads its full original text, which
        // was deliberately omitted from the projected worklist.
        assert((await page.locator('#inhalt').innerText()).includes('Original-Endmarke vollständig'));
        assert((await page.locator('#inhalt').innerText()).includes('Fassung 2'));
        await page.goBack();
        await page.waitForURL(beforeDetail);
        await reflow(page,width,enlarged);
        await assertScope(page,data,1);
        await query.fill('AZ-VERBORGEN');
        await Promise.all([page.waitForURL(expectedQuery('AZ-VERBORGEN')),activate(submit,touch)]);
        await reflow(page,width,enlarged);
        result=await assertScope(page,data,0);
        assert.equal(await result.getByRole('heading',{name:'Keine passenden Vorlagen'}).count(),1);
        const reset=form.getByRole('link',{name:'Filter zurücksetzen',exact:true});
        await size(reset,'Reset');
        await Promise.all([page.waitForURL(base+fixture.list+'#template-results'),activate(reset,touch)]);
        await reflow(page,width,enlarged);
        await assertScope(page,data,24);
        assert.equal(await query.inputValue(),'');
        assert.equal(await state.inputValue(),'');
        assert.equal(writes,0,'The list remains GET-only');
        assert(searches>=4,'Real search/reset navigations');
        console.log('Template worklist '+data.role+' '+width+'px '+(enlarged?'200%':'100%')+' '+(javaScriptEnabled?'JS':'no-JS')
          +': 24 large templates scoped, search 2/1/0, focus, 44px controls, exact list counts, authorized full original detail, back/reset verified.');
      }finally{await context.close();}
    }
  }finally{if(browser)await browser.close();server.kill();}
})().catch(error=>{console.error(error,logs);process.exitCode=1;});
