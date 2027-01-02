/* Real authenticated role and invitation history, synthetic GET only. */
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const {createHash}=require('node:crypto');
const base='http://127.0.0.1:8809';
const server=spawn(process.env.TEST_PYTHON||'python',['tests/users_history_fixture.py'],{stdio:['ignore','pipe','pipe']});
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
    const section=document.querySelector('.users-workspace');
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
    for(const [width,js,touch,enlarged] of [[320,false,true,true],[390,true,true,true],[1280,true,false,false]]){
      const ctx=await browser.newContext({javaScriptEnabled:js,hasTouch:touch,viewport:{width,height:900}});
      await ctx.addCookies([{name:fixture.cookieName,value:fixture.cookieValue,url:base,httpOnly:true,sameSite:'Strict'}]);
      try{
        const page=await ctx.newPage();let writes=0;page.on('request',req=>{if(req.method()==='POST')writes++;});
        await open(page,fixture.url);
        await page.getByRole('heading',{name:'Menschen & Rollen',exact:true}).waitFor();
        const search=page.getByRole('search',{name:'Rollen dieser Körperschaft suchen'});
        const input=search.getByRole('searchbox',{name:'Nach Name oder E-Mail suchen'});
        const submit=search.getByRole('button',{name:'Suchen',exact:true});
        const list=page.locator('section[aria-labelledby=users-title] .users-list li');
        const invites=page.locator('.users-invitations .users-list li');
        const heading=page.locator('#users-title');
        async function verifyInvitations(){
          assert.deepEqual(await invites.locator('.ui-item-title').allTextContents(),fixture.invitations.map(x=>x.email));
          assert.equal(await invites.count(),20);
          for(const [i,d] of fixture.invitations.entries()){
            const row=invites.nth(i);
            assert.equal(await row.locator('time').first().getAttribute('datetime'),d.expires);
            if(i<2){
              assert.equal(await row.locator('time').last().getAttribute('datetime'),d.status);
              assert.equal(await row.getByText('Ursprünglicher Linkablauf:',{exact:false}).count(),1);
              assert.equal(await row.getByText(i===0?'Angenommen am:':'Zurückgezogen am:',{exact:false}).count(),1);
              assert.equal(await row.locator('a').count(),0);
            }else if(i===2){
              assert.equal(await row.getByText('Link abgelaufen am:',{exact:false}).count(),1);
            }else assert.equal(await row.getByText('Link gültig bis:',{exact:false}).count(),1);
          }
          assert(!(await page.locator('.users-invitations').textContent()).includes('foreign-history@example.invalid'));
          assert(!(await page.locator('.users-invitations').textContent()).includes('invitation-01@example.invalid'));
        }
        async function go(action){
          await Promise.all([page.waitForNavigation(),activate(action,touch)]);
          assert.equal(await page.evaluate(()=>document.activeElement.id),'users-title');
          await reflow(page,width,enlarged);
          assert(await heading.evaluate(node=>getComputedStyle(node).outlineStyle!=='none'));
        }
        async function query(value){
          await input.fill(value);await go(submit);assert.equal(await input.inputValue(),value);
        }
        await reflow(page,width,enlarged);
        await size(input,'Role search');await size(submit,'Search action');
        await keyboardFocus(page,input);
        await verifyInvitations();
        await query(fixture.query);
        for(let n=0;n<3;n++){
          const expected=fixture.expected.slice(n*20,n*20+20);
          assert.equal(await list.count(),expected.length);
          for(const [i,d] of expected.entries()){
            const row=list.nth(i);
            assert.equal(await row.locator('h3').textContent(),'Übersicht');
            const times=await row.locator('time').evaluateAll(nodes=>nodes.map(el=>el.getAttribute('datetime')));
            assert.deepEqual(times,[d.start,d.end,d.revoked]);
            assert.equal(await row.getByText('Entzogen am:',{exact:false}).count(),1);
            assert.equal(await row.locator('a').count(),0);
          }
          assert.equal(await page.locator('section[aria-labelledby=users-title] p[aria-live]').textContent(),'Rollenzuordnungen '+(n*20+1)+'–'+(n*20+expected.length)+' von 41 zur Suche');
          assert.equal(await page.locator('.users-pagination a[rel=prev]').count(),n>0?1:0);
          if(n<2){const next=page.locator('.users-pagination a[rel=next]');await size(next,'Next page');await go(next);}
          else assert.equal(await page.locator('.users-pagination a[rel=next]').count(),0);
        }
        await verifyInvitations();
        const previous=page.locator('.users-pagination a[rel=prev]');await size(previous,'Previous page');await go(previous);
        assert.equal(await list.count(),20);
        for(const name of fixture.names){
          await query(name.email);
          assert.equal(await list.count(),1);
          assert.equal(await list.locator('h3').textContent(),name.label);
          assert.equal(await list.locator('.ui-item-note').count(),name.label===name.email?0:1);
          assert.equal(await list.locator('a[href="'+name.edit+'"]').count(),1);
        }
        await query('nicht-vorhanden');
        assert.equal(await list.count(),0);
        const reset=page.getByRole('link',{name:'Alle Rollenzuordnungen anzeigen',exact:true});await size(reset,'Empty-result reset');await go(reset);
        assert.equal(await input.inputValue(),'');
        await verifyInvitations();
        assert.equal(writes,0);
        console.log('Users history: '+width+'px 41 exact ordered roles across 20/20/1, dates, three names, scoped 20 invitations, focus and GET-only');
      }finally{await ctx.close();}
    }
  }finally{if(browser)await browser.close();server.kill();}
})().catch(err=>{console.error(err.message);if(logs)console.error(logs.slice(-3000));process.exitCode=1;});
