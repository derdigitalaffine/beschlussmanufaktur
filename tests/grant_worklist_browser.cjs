/* Real grant worklist native read-only acceptance. */
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const base='http://127.0.0.1:8802';
const server=spawn(process.env.TEST_PYTHON||'python',['tests/grant_worklist_fixture.py'],{stdio:['ignore','pipe','pipe']});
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
    const section=document.querySelector('section[aria-labelledby=grant-current-title]');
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
    for(const [i,[width,js,touch,enlarged]] of [[320,false,true,true],[390,true,true,true],[1280,true,false,false],[1280,false,false,false]].entries()){
      const data=fixture.cases[i];
      const ctx=await browser.newContext({javaScriptEnabled:js,hasTouch:touch,viewport:{width,height:900}});
      await ctx.addCookies([{name:data.cookieName,value:data.cookieValue,url:base,httpOnly:true,sameSite:'Strict'}]);
      try{
        const page=await ctx.newPage();let writes=0,external=0;
        page.on('request',req=>{if(req.method()==='POST')writes++;if(!req.url().startsWith(base+'/'))external++;});
        await open(page,fixture.url);
        const section=page.locator('section[aria-labelledby=grant-current-title]'),rows=section.locator('.bm-access-item');
        await page.getByRole('heading',{name:'Einzelrechte und Geltungsbereiche',exact:true}).waitFor();
        const actions=page.locator('input[name=actions]');
        assert.deepEqual(await actions.evaluateAll(nodes=>nodes.map(el=>[el.value,el.labels[0].textContent.trim()])),
          [['read','Lesen'],['edit','Bearbeiten'],['review','Prüfen'],['release','Freigeben'],['publish','Veröffentlichen'],['export','Exportieren'],['delegate','Delegieren']]);
        assert.equal(await page.locator('input[name=actions]:checked').count(),0);
        async function verify(){
          await section.getByRole('heading',{name:'Bestehende Einzelrechte',exact:true}).waitFor();
          assert((await section.textContent()).includes('Ob eine Person tatsächlich zugreifen kann'));
          assert.equal(await rows.count(),data.grants.length);
          for(const d of data.grants){
            const row=rows.filter({has:page.locator('#grant-position-'+d.id)});
            assert.equal(await row.count(),1);
            const pos=(await row.locator('#grant-position-'+d.id).textContent()).trim();
            assert.match(pos,/^Einzelrecht [1-5]$/);
            assert.equal((await row.locator('.bm-task-status').textContent()).trim(),d.status);
            assert.equal((await row.locator('#grant-person-'+d.id).textContent()).trim(),data.email);
            assert.equal((await row.locator('#grant-resource-'+d.id).textContent()).trim(),data.resource);
            assert.equal((await row.locator('#grant-actions-'+d.id).textContent()).trim(),'Lesen, Prüfen, Exportieren');
            assert((await row.textContent()).includes(d.reason));
            if(d.end)await row.getByText(d.end,{exact:true}).first().waitFor();
            else await row.getByText('Keine Befristung hinterlegt',{exact:true}).waitFor();
            if(d.revoked){
              await row.getByText('Entzogen am',{exact:true}).waitFor();
              await row.getByText(d.revoked,{exact:true}).waitFor();
              assert.equal(await row.getByRole('button').count(),0);
            }else{
              const button=row.getByRole('button',{name:'Recht entziehen '+data.email+' '+pos,exact:true});
              assert.equal(await button.count(),1);
              assert.equal(await button.getAttribute('aria-describedby'),'grant-resource-'+d.id+' grant-actions-'+d.id);
              assert.equal(await row.locator('form').getAttribute('action'),d.url);
              assert.equal(await row.locator('form input[name=csrfmiddlewaretoken]').count(),1);
              await size(button,'Revoke target (not activated)');
            }
          }
          for(const other of fixture.cases.filter((_,index)=>index!==i)){
            for(const d of other.grants)assert.equal(await section.locator('#grant-position-'+d.id).count(),0);
          }
          if(!data.grants.length)await section.getByRole('heading',{name:'Keine Einzelrechte vergeben',exact:true}).waitFor();
          await reflow(page,width,enlarged);
        }
        await verify();
        if(data.grants.length){
          const button=section.locator('#grant-revoke-'+data.grants[0].id);
          await keyboardFocus(page,button);
          // No click, key activation, form submission, or rights mutation.
          await page.keyboard.press('Tab');
        }
        await page.reload();await verify();
        assert.equal(writes,0);assert.equal(external,0);
        console.log('Grant worklist browser: '+width+'px '+(enlarged?'200%':'100%')+' JS='+js+' '+data.grants.length+' rows; exact recorded status/expiry/date/actions, distinct accessible names/descriptions, 44px focus/reflow, no foreign rows or POST; frozen display instant.');
      }finally{await ctx.close();}
    }
  }finally{if(browser)await browser.close();server.kill();}
})().catch(err=>{console.error(err.message);if(logs)console.error(logs.slice(-3000));process.exitCode=1;});
