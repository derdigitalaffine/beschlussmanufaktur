/* Real authenticated decision worklist GETs, filters, pagination, detail and return. */
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const base='http://127.0.0.1:8777';
const server=spawn(process.env.TEST_PYTHON||'python',['tests/decision_list_projection_fixture.py'],{stdio:['ignore','pipe','pipe']});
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
    const worklist=document.querySelector('.decision-worklist');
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
  const result=page.locator('section[aria-labelledby="decisions-title"]');
  assert.equal(await result.locator('.ui-list .ui-item').count(),count);
  if(data.hidden)assert.equal(await result.locator('a[href^="'+data.hidden+'"]').count(),0);
  assert.equal(await result.locator('a[href^="'+data.outside+'"]').count(),0);
  const html=await result.innerHTML();
  for(const marker of ['Nicht lesbarer fiktiver TOP','Fremde Körperschaft TOP',
    'Nicht projizierter fiktiver Archivinhalt','Nicht projizierte Bekanntmachung',
    'Nicht projizierte Sitzungsregel','Fiktiver historischer Sachstand','Straßenende']){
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
        let result=await assertScope(page,data,25);
        assert((await result.innerText()).includes('Beschlüsse 1–25 von 27'));
        assert((await result.innerText()).includes('Fiktive Zuständigkeit'));
        assert((await result.innerText()).includes('Fassung 3'));
        assert.equal(await result.locator('a[href^="'+data.first+'"]').count(),1);
        assert.equal(await result.locator('a[href^="'+data.last+'"]').count(),0);
        const form=page.getByRole('search',{name:'Beschlüsse suchen und filtern'});
        const query=form.getByLabel('Beschluss, Tagesordnungspunkt oder Sitzung',{exact:true});
        const state=form.getByLabel('Bearbeitungsstand',{exact:true});
        const focus=form.getByLabel('Zuständigkeit und Frist',{exact:true});
        const submit=form.getByRole('button',{name:'Ergebnisse anzeigen',exact:true});
        for(const [locator,label] of [[query,'Search'],[state,'State'],[focus,'Focus'],[submit,'Search submit']])await size(locator,label);
        await keyboardFocus(page,query);
        await page.keyboard.type('STRASSENENDE');
        await page.keyboard.press('Tab');
        assert(await state.evaluate(node=>document.activeElement===node && node.matches(':focus-visible')));
        await state.selectOption('open');
        let writes=0,searches=0;
        page.on('request',req=>{
          if(req.method()==='POST')writes++;
          if(req.isNavigationRequest() && new URL(req.url()).pathname===fixture.list && req.method()==='GET')searches++;
        });
        const expectedQuery=(q,selectedFocus='')=>url=>url.pathname===fixture.list &&
          url.searchParams.get('q')===q && url.searchParams.get('state')==='open' &&
          (url.searchParams.get('focus')||'')===selectedFocus && !url.searchParams.get('page');
        await Promise.all([page.waitForURL(expectedQuery('STRASSENENDE')),activate(submit,touch)]);
        await reflow(page,width,enlarged);
        result=await assertScope(page,data,25);
        assert((await result.innerText()).includes('Beschlüsse 1–25 von 27'));
        assert.equal(await query.inputValue(),'STRASSENENDE');
        assert.equal(await state.inputValue(),'open');
        const overdue=page.getByRole('link',{name:/Überfällige Beschlüsse anzeigen/});
        assert((await overdue.innerText()).includes('2'));
        await size(overdue,'Overdue shortcut');
        await Promise.all([page.waitForURL(expectedQuery('STRASSENENDE','overdue')),activate(overdue,touch)]);
        await reflow(page,width,enlarged);
        result=await assertScope(page,data,2);
        assert((await result.innerText()).includes('2 Beschlüsse angezeigt'));
        assert.equal(await result.locator('a[href^="'+data.first+'"]').count(),1);
        assert.equal(await result.locator('a[href^="'+data.second+'"]').count(),1);
        assert.equal(await focus.inputValue(),'overdue');
        assert.equal(await overdue.getAttribute('aria-current'),'true');
        await focus.selectOption('');
        await Promise.all([page.waitForURL(expectedQuery('STRASSENENDE')),activate(submit,touch)]);
        await reflow(page,width,enlarged);
        const next=page.getByRole('link',{name:'Nächste Seite',exact:true});
        await size(next,'Pagination next');
        await Promise.all([page.waitForURL(url=>url.searchParams.get('page')==='2' &&
          url.searchParams.get('q')==='STRASSENENDE' && url.searchParams.get('state')==='open'),activate(next,touch)]);
        await reflow(page,width,enlarged);
        result=await assertScope(page,data,2);
        assert((await result.innerText()).includes('Beschlüsse 26–27 von 27'));
        assert.equal(await result.locator('a[href^="'+data.secondLast+'"]').count(),1);
        const link=result.locator('a[href^="'+data.last+'"]');
        assert.equal(await link.count(),1);
        await size(link,'Open actual decision');
        await keyboardFocus(page,link);
        await Promise.all([page.waitForURL(url=>url.pathname===data.last &&
          url.searchParams.get('from_list')==='1' && url.searchParams.get('page')==='2' &&
          url.searchParams.get('q')==='STRASSENENDE' && url.searchParams.get('state')==='open'),activate(link,touch)]);
        assert((await page.locator('.decision-wording').innerText()).includes('Straßenende'));
        assert((await page.locator('#inhalt').innerText()).includes('Fassung 3'));
        const back=page.getByRole('link',{name:/Zur vorherigen Ergebnisliste/});
        await Promise.all([page.waitForURL(url=>url.pathname===fixture.list && url.searchParams.get('page')==='2' &&
          url.searchParams.get('q')==='STRASSENENDE' && url.searchParams.get('state')==='open' && url.hash==='#decisions-title'),
          activate(back,touch)]);
        await reflow(page,width,enlarged);
        await assertScope(page,data,2);
        assert.equal(await result.locator('a[href^="'+data.last+'"]').count(),1);
        await query.fill('Unauffindbarer Beschluss');
        await Promise.all([page.waitForURL(expectedQuery('Unauffindbarer Beschluss')),activate(submit,touch)]);
        await reflow(page,width,enlarged);
        result=await assertScope(page,data,0);
        assert.equal(await result.getByRole('heading',{name:'Keine passenden Beschlüsse'}).count(),1);
        const reset=form.getByRole('link',{name:'Filter zurücksetzen',exact:true});
        await size(reset,'Reset');
        await Promise.all([page.waitForURL(base+fixture.list),activate(reset,touch)]);
        await reflow(page,width,enlarged);
        await assertScope(page,data,25);
        assert.equal(await query.inputValue(),'');
        assert.equal(await state.inputValue(),'');
        assert.equal(await writes,0,'No actual decision action here');
        assert(searches>=7,'Real search/pagination/return/reset navigations');
        console.log('Decision worklist '+data.role+' '+width+'px '+(enlarged?'200%':'100%')+' '+(javaScriptEnabled?'JS':'no-JS')
          +': 27 scoped decisions, full-wording search, overdue 2, page 25/2, focus/44px, exact result counts, authorized full original detail, filtered page return and reset verified.');
      }finally{await context.close();}
    }
  }finally{if(browser)await browser.close();server.kill();}
})().catch(error=>{console.error(error,logs);process.exitCode=1;});
