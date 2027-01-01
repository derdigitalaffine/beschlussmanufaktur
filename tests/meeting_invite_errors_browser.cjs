/* Real actual invitation error recovery. */
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const base='http://127.0.0.1:8801';
const server=spawn(process.env.TEST_PYTHON||'python',['tests/meeting_invite_errors_fixture.py'],{stdio:['ignore','pipe','pipe']});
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
    const section=document.querySelector('.bm-task-grid');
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
    for(const [i,[width,js,touch,enlarged]] of [[320,false,true,true],[390,true,true,true],[1280,true,false,false]].entries()){
      const data=fixture.cases[i];
      const ctx=await browser.newContext({javaScriptEnabled:js,hasTouch:touch,viewport:{width,height:900}});
      await ctx.addCookies([{name:data.cookieName,value:data.cookieValue,url:base,httpOnly:true,sameSite:'Strict'}]);
      try{
        const page=await ctx.newPage();let writes=0,external=0;
        page.on('request',req=>{if(req.method()==='POST'&&new URL(req.url()).pathname===data.url)writes++;if(!req.url().startsWith(base+'/'))external++;});
        await open(page,data.url);
        const form=page.locator('section[aria-labelledby="invitation-issue"] form'),version=form.locator('#id_expected_version'),
          reason=form.locator('#id_reason'),confirm=form.locator('#id_confirm'),save=form.getByRole('button',{name:'Einladung ausgeben',exact:true});
        const errors=page.locator('[aria-labelledby="invitation-errors-title"]');
        async function preview(){
          await page.getByRole('heading',{name:'Einladung prüfen',exact:true}).waitFor();
          await page.getByRole('heading',{name:'Vorschau des Anschreibens',exact:true}).waitFor();
          await page.getByText('Fiktiver öffentlicher TOP',{exact:false}).first().waitFor();
          await page.getByText('Fiktiver nichtöffentlicher TOP',{exact:false}).first().waitFor();
          await reflow(page,width,enlarged);await size(save,'Invitation action');
        }
        async function fresh(){
          await preview();assert.equal(await errors.count(),0);assert.equal(await version.inputValue(),String(data.version));
          assert.equal(await reason.inputValue(),'');assert.equal(await confirm.isChecked(),false);
        }
        async function reopen(){
          const link=errors.getByRole('link',{name:'Einladung erneut zur Prüfung öffnen',exact:true});
          assert.equal(await link.getAttribute('href'),data.url);
          await Promise.all([page.waitForNavigation({waitUntil:'domcontentloaded'}),activate(link,touch)]);
          await fresh();
        }
        await fresh();
        // Native checkbox confirmation blocks an ordinary click. The test only
        // proceeds with explicitly malformed/stale versions, never valid issue.
        await activate(save,touch);assert.equal(writes,0);assert(await confirm.evaluate(el=>document.activeElement===el));
        for(const [j,bad] of [null,'0','ungültig'].entries()){
          await reason.fill('Fiktive Notiz '+i+'-'+j);
          await form.evaluate((node,value)=>{node.noValidate=true;const el=node.querySelector('#id_expected_version');if(value===null)el.removeAttribute('name');else el.value=value;},bad);
          const invalid=await Promise.all([page.waitForResponse(r=>r.request().method()==='POST'&&new URL(r.url()).pathname===data.url),activate(save,touch)]);
          assert.equal(invalid[0].status(),200);
          await errors.getByRole('heading',{name:'Einladung wurde nicht ausgegeben',exact:true}).waitFor();
          assert((await errors.textContent()).includes('Sitzungsfassung:'));
          assert.equal(await errors.locator('a[href="#id_expected_version"]').count(),0);
          assert.equal(await reason.inputValue(),'Fiktive Notiz '+i+'-'+j);
          assert.equal(await version.inputValue(),bad??'');assert.equal(await confirm.isChecked(),false);
          assert.equal(await form.locator('#id_confirm_error').count(),1,'Unique native confirmation error ID');
          assert((await confirm.getAttribute('aria-describedby')||'').split(/\s+/).includes('id_confirm_error'),'Native aria-describedby references that unique error');
          await preview();
          const fieldLink=errors.locator('a[href="#id_confirm"]');
          await keyboardFocus(page,fieldLink);await page.keyboard.press('Enter');
          assert.equal(await page.evaluate(()=>document.activeElement.id),'id_confirm');
          const issueLink=errors.locator('a[href="#invitation-issue"]');
          await activate(issueLink,touch);assert.equal(await page.evaluate(()=>document.activeElement.id),'invitation-issue');
          await reopen();
        }
        await reason.fill('Fiktive Notiz zur alten Fassung');
        await confirm.check();
        await version.evaluate((node,value)=>{node.value=value;},String(data.version-1));
        const stale=await Promise.all([page.waitForResponse(r=>r.request().method()==='POST'&&new URL(r.url()).pathname===data.url),activate(save,touch)]);
        assert.equal(stale[0].status(),200);
        await errors.getByRole('heading',{name:'Einladung wurde nicht ausgegeben',exact:true}).waitFor();
        await errors.getByText('Sitzungsstand wurde geändert. Bitte neu laden; der vorherige Versandstand bleibt erhalten.',{exact:true}).waitFor();
        assert.equal(await reason.inputValue(),'Fiktive Notiz zur alten Fassung');assert.equal(await version.inputValue(),String(data.version-1));
        assert(await confirm.isChecked());
        await preview();await reopen();
        assert.equal(writes,4);assert.equal(external,0);
        console.log('Invitation error browser: '+width+'px '+(enlarged?'200%':'100%')+' JS='+js+' native confirmation block, three malformed and one stale CSRF POST, retained draft, correct field/section keyboard focus, explicit new review, unchanged meeting/zero invitation/delivery/audit; no issue.');
      }finally{await ctx.close();}
    }
  }finally{if(browser)await browser.close();server.kill();}
})().catch(err=>{console.error(err.message);if(logs)console.error(logs.slice(-3000));process.exitCode=1;});
