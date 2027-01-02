/* Real authenticated inbox navigation and synthetic review-only POSTs. */
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const {createHash}=require('node:crypto');
const base='http://127.0.0.1:8812';
const server=spawn(process.env.TEST_PYTHON||'python',['tests/mail_inbox_pagination_fixture.py'],{stdio:['ignore','pipe','pipe']});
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
async function open(page,path){
  const res=await page.goto(base+path);
  assert.equal(res.status(),200);
}
async function reflow(page,width,enlarged){
  if(enlarged)await page.evaluate(()=>document.documentElement.style.setProperty('font-size','200%','important'));
  const sizing=await page.evaluate(()=>{
    const section=document.querySelector('.bm-record-list');
    return {viewport:document.documentElement.clientWidth,scroll:document.documentElement.scrollWidth,
      rootFont:parseFloat(getComputedStyle(document.documentElement).fontSize),
      sectionScroll:section.scrollWidth,sectionWidth:section.clientWidth};
  });
  assert(sizing.scroll<=sizing.viewport+1,'Page overflow at '+width+'px '+JSON.stringify(sizing));
  assert(sizing.sectionScroll<=sizing.sectionWidth+1,'Form overflow at '+width+'px '+JSON.stringify(sizing));
  if(enlarged)assert(sizing.rootFont>=32,'Expected 200% root text size');
}
async function size(locator,label){
  const box=await locator.boundingBox(); assert(box&&box.width>=44&&box.height>=44,label+' target '+JSON.stringify(box));
}
async function activate(locator,touch){if(touch)await locator.tap();else await locator.click();}
async function keyboardFocus(page,target){
  let focused=false;
  for(let i=0;i<100;i++){await page.keyboard.press('Tab');if(await target.evaluate(node=>document.activeElement===node)){focused=true;break;}}
  assert(focused,'Keyboard reaches form field');
  assert(await target.evaluate(node=>node.matches(':focus-visible') && getComputedStyle(node).outlineStyle!=='none'),'Visible keyboard focus');
}
(async()=>{
  let browser;
  try{
    const fixture=await ready();browser=await chromium.launch();
    const reviewed=[];
    for(const [i,[width,js,touch,enlarged]] of [[320,false,true,true],[390,true,true,true],[1280,true,false,false]].entries()){
      const data=fixture.cases[i];
      const ctx=await browser.newContext({javaScriptEnabled:js,hasTouch:touch,viewport:{width,height:900}});
      await ctx.addCookies([{name:data.cookieName,value:data.cookieValue,url:base,httpOnly:true,sameSite:'Strict'}]);
      try{
        const page=await ctx.newPage();let writes=0;page.on('request',req=>{if(req.method()==='POST')writes++;});
        const rows=page.locator('.bm-mail-item');
        const pager=page.getByRole('navigation',{name:'Eingangsseiten'});
        const next=pager.getByRole('link',{name:/Weiter/}),previous=pager.getByRole('link',{name:/Zurück/});
        const rowFor=data=>rows.filter({has:page.getByRole('heading',{name:data.subject,exact:true})});
        async function verify(n){
          const expected=data.rows.slice((n-1)*20,n*20);
          assert.deepEqual(await rows.locator('h3').allTextContents(),expected.map(d=>d.subject));
          assert.equal(await pager.locator('span').textContent(),'Seite '+n+' von 3');
          assert(!(await page.locator('.bm-record-list').textContent()).includes('Fremde Testnachricht'));
          for(const d of expected){
            const row=rowFor(d);
            const status=await row.locator('.bm-task-status').textContent();
            if(reviewed.includes(d.id)){
              assert.equal(status.trim(),'Geprüft');
              assert.equal(await row.locator('form').count(),0);
            }else{
              assert.equal(status.trim(),'Offen');
              assert.equal(await row.locator('input[name=receipt]').getAttribute('value'),d.id);
            }
          }
          await reflow(page,width,enlarged);
          if(n<3)await size(next,'Next page');
          if(n>1)await size(previous,'Previous page');
        }
        async function go(action){
          await Promise.all([page.waitForNavigation(),activate(action,touch)]);
          await page.getByRole('heading',{name:'Posteingang und Rückläufer',exact:true}).waitFor();
        }
        await open(page,fixture.url);await verify(1);
        await keyboardFocus(page,rows.first().getByRole('button',{name:'Als geprüft markieren'}));
        await go(next);await verify(2);
        await go(next);await verify(3);
        await go(previous);await verify(2);
        for(const [value,n] of [['2',2],['999',3],['ungültig',1]]){
          await open(page,fixture.url+'?'+new URLSearchParams({page:value}).toString());
          await verify(n);
          const d=data.rows[(n-1)*20];
          const row=rowFor(d);
          const button=row.getByRole('button',{name:'Als geprüft markieren',exact:true});
          await size(button,'Review action');
          const summary=row.locator('summary');
          await activate(summary,touch);
          assert.equal(await row.locator('pre').textContent(),d.preview);
          await activate(summary,touch);
          const post=page.waitForResponse(r=>r.request().method()==='POST'&&new URL(r.url()).pathname===fixture.url);
          const navigated=page.waitForNavigation();
          await activate(button,touch);
          assert.equal((await post).status(),302);
          await navigated;
          const url=new URL(page.url());
          assert.equal(url.pathname,fixture.url);
          assert.equal(url.searchParams.get('page'),n===1?null:String(n));
          reviewed.push(d.id);
          await verify(n);
          const guard=await (await page.request.get(base+'/__fixture__/reviewed/')).json();
          assert.equal(guard.unchanged,true);
          assert.equal(guard.audits,reviewed.length);
          assert.deepEqual(guard.ids.sort(),reviewed.slice().sort());
        }
        assert.equal(writes,3);
        console.log('Inbox review pagination: '+width+'px 45 ordered receipts 20/20/5, three CSRF reviews preserve canonical page/order/status, exact audit and immutable remaining data, scoped focus/reflow');
      }finally{await ctx.close();}
    }
  }finally{if(browser)await browser.close();server.kill();}
})().catch(err=>{console.error(err.message);if(logs)console.error(logs.slice(-3000));process.exitCode=1;});
