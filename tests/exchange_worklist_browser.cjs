/* Real internal browser worklist/detail GETs with synthetic transfer metadata only. */
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const base='http://127.0.0.1:8785';
const server=spawn(process.env.TEST_PYTHON||'python',['tests/exchange_worklist_fixture.py'],{stdio:['ignore','pipe','pipe']});
let logs='';
server.stderr.on('data',chunk=>{logs+=chunk;});
function ready(){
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
async function reflow(page,width,enlarged,selector){
  if(enlarged)await page.evaluate(()=>document.documentElement.style.setProperty('font-size','200%','important'));
  const sizing=await page.evaluate(selector=>{
    const section=document.querySelector(selector);
    return {viewport:document.documentElement.clientWidth,scroll:document.documentElement.scrollWidth,
      rootFont:parseFloat(getComputedStyle(document.documentElement).fontSize),
      sectionScroll:section.scrollWidth,sectionWidth:section.clientWidth};
  },selector);
  assert(sizing.scroll<=sizing.viewport+1,'Page overflow at '+width+'px '+JSON.stringify(sizing));
  assert(sizing.sectionScroll<=sizing.sectionWidth+1,selector+' overflow at '+width+'px');
  if(enlarged)assert(sizing.rootFont>=32,'Expected 200% root text size');
}
async function size(locator,label){
  const box=await locator.boundingBox();
  assert(box && box.width>=44 && box.height>=44,label+' target '+JSON.stringify(box));
}
async function keyboardFocus(page,target){
  let focused=false;
  for(let i=0;i<100;i++){
    await page.keyboard.press('Tab');
    if(await target.evaluate(node=>document.activeElement===node)){focused=true;break;}
  }
  assert(focused,'Keyboard reaches proposal review');
  assert(await target.evaluate(node=>node.matches(':focus-visible') && getComputedStyle(node).outlineStyle!=='none'),
    'Visible keyboard focus');
}
async function activate(locator,touch){
  if(touch)await locator.tap();else await locator.click();
}
async function login(browser,credentials,options={}){
  const context=await browser.newContext(options);
  await context.addCookies([{name:credentials.cookieName,value:credentials.cookieValue,url:base,httpOnly:true,sameSite:'Strict'}]);
  return context;
}
const status=page=>page.locator('section[aria-labelledby="transfer-status-title"]');
const list=page=>page.locator('section[aria-labelledby="remote-changes-title"]');
async function open(page,path){
  const response=await page.goto(base+path);
  assert.equal(response.status(),200);
  await list(page).waitFor();
}
async function verifyTransfers(page,fixture){
  const section=status(page),cards=section.locator('.bm-record');
  assert.equal(await cards.count(),20);
  assert((await section.textContent()).includes('Bis zu 20 zuletzt angelegte, systemweite Übertragungsaufträge'));
  assert((await section.textContent()).includes('nicht eine aktuelle Erreichbarkeitsprüfung.'));
  assert.deepEqual(await cards.locator('p').evaluateAll(nodes=>nodes.filter(n=>/^Revision /.test(n.textContent)).map(n=>n.textContent)),
    fixture.batches.map(x=>'Revision '+x.revision));
  for(let i=0;i<fixture.batches.length;i++){
    const row=fixture.batches[i],card=cards.nth(i);
    assert.equal(await card.getByRole('heading',{name:row.channel,exact:true}).count(),1);
    assert.equal((await card.locator('.bm-task-status').textContent()).trim(),row.status);
    const text=await card.textContent();
    assert(text.includes('Angelegt: '+row.created+' Uhr · Erfasste Versuche: '+row.attempts));
    if(row.delivered)assert(text.includes('Bestätigte Übertragung: '+row.delivered+' Uhr'));
  }
  assert.equal(await section.getByText('Fiktiver Transportfehler',{exact:true}).count(),1);
  assert.equal(await section.getByText('Fiktiver alter Fehler',{exact:true}).count(),0);
  assert(!(await section.textContent()).includes('FIKTIVER TRANSFERINHALT'));
}
async function verifyRows(page,expected,excluded){
  const section=list(page),cards=section.locator('.bm-record');
  assert.equal(await cards.count(),expected.length);
  assert.deepEqual(await cards.locator('h3').allTextContents(),expected.map(x=>x.label));
  for(let i=0;i<expected.length;i++){
    const row=expected[i],card=cards.nth(i);
    assert.equal(await card.getByText('Prüfung erforderlich',{exact:true}).count(),1);
    assert.equal(await card.getByText('Vorgeschlagen '+row.created+' Uhr',{exact:true}).count(),1);
    assert.equal(await card.getByRole('link',{name:'Vorschlag prüfen →',exact:true}).getAttribute('href'),row.review);
  }
  const html=await section.innerHTML();
  assert(!html.includes('FIKTIVER PLATZHALTER')&&!html.includes('FIKTIVES ENDE'));
  for(const row of excluded)assert(!html.includes(row.label)&&!html.includes(row.review));
  assert.equal(await section.getByRole('heading',{name:'Keine ungeprüften Änderungen',exact:true}).count(),expected.length?0:1);
}
(async()=>{
  let browser;
  try{
    const fixture=await ready();
    browser=await chromium.launch();
    const cases=[[320,false,true,true],[390,true,true,true],[1280,true,false,false]];
    for(const [width,javaScriptEnabled,touch,enlarged] of cases){
      const ctx=await login(browser,fixture.cases[0],{javaScriptEnabled,hasTouch:touch,viewport:{width,height:900}});
      const other=await login(browser,fixture.cases[1]);
      const empty=await login(browser,fixture.cases[2]);
      try{
        const page=await ctx.newPage();
        let writes=0;page.on('request',req=>{if(req.method()==='POST')writes++;});
        await open(page,fixture.url);
        await reflow(page,width,enlarged,'section[aria-labelledby="remote-changes-title"]');
        await verifyTransfers(page,fixture);
        await verifyRows(page,fixture.rows,[fixture.other,fixture.accepted]);
        assert.equal(await page.locator('#transfer-guide-title').textContent(),'Freigabe ist nicht Übertragung');
        const first=fixture.rows[0];
        const link=list(page).locator('a[href="'+first.review+'"]');
        await size(link,'Proposal review');
        await keyboardFocus(page,link);
        await page.keyboard.press('Enter');
        await page.getByRole('heading',{name:'Externen Vorschlag prüfen',exact:true}).waitFor();
        await reflow(page,width,enlarged,'.bm-task-main');
        const content=page.locator('.bm-review-content pre');
        assert.equal(await content.textContent(),'FIKTIVER PLATZHALTER <tag> &\n'+'x'.repeat(99800)+'\nFIKTIVES ENDE');
        assert.equal(await content.locator('tag').count(),0);
        assert.equal(await page.locator('.bm-review-reason p').textContent(),first.label);
        const metadata=await page.locator('.bm-access-meta').textContent();
        assert(metadata.includes(first.resource) && metadata.includes(String(first.version)));
        const actions=page.locator('.bm-review-decisions');
        assert(await actions.locator('[name="csrfmiddlewaretoken"]').inputValue());
        assert.equal(await actions.getByRole('button',{name:'Geprüft übernehmen',exact:true}).count(),1);
        assert.equal(await actions.getByRole('button',{name:'Vorschlag ablehnen',exact:true}).count(),1);
        // No decision, no policy save and no transmission is requested.
        await page.goBack();
        await list(page).waitFor();
        await verifyRows(page,fixture.rows,[fixture.other,fixture.accepted]);
        await verifyTransfers(page,fixture);
        // Exercise the existing native touch/click path too.
        const last=fixture.rows[23];
        await activate(list(page).locator('a[href="'+last.review+'"]'),touch);
        await page.getByRole('heading',{name:'Externen Vorschlag prüfen',exact:true}).waitFor();
        assert.equal(await page.locator('.bm-review-reason p').textContent(),last.label);
        await page.goBack();
        await list(page).waitFor();
        assert.equal(writes,0,'No POST, approval, rejection or transfer');
        const secondary=await other.newPage();
        await open(secondary,fixture.url);
        await verifyTransfers(secondary,fixture);
        await verifyRows(secondary,[fixture.other],[...fixture.rows,fixture.accepted]);
        const third=await empty.newPage();
        await open(third,fixture.url);
        await verifyTransfers(third,fixture);
        await verifyRows(third,[],[...fixture.rows,fixture.other,fixture.accepted]);
        console.log('Transfer worklist '+width+'px '+(enlarged?'200%':'100%')+' '+(javaScriptEnabled?'JS':'no-JS')+
          ': 24/1/0 organization-scoped proposals, 20 of 22 system-wide transfer states, timestamps/ties, 44px/focus/reflow, full targeted synthetic text, native keyboard/touch navigation, GET only.');
      }finally{await ctx.close();await other.close();await empty.close();}
    }
  }finally{if(browser)await browser.close();server.kill();}
})().catch(err=>{console.error(err.stack||err.message);if(logs)console.error(logs.slice(-3000));process.exitCode=1;});
