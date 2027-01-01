/* Real protected-role WSGI/browser reading and authorized synthetic downloads. */
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const {createHash}=require('node:crypto');
const base='http://127.0.0.1:8789';
const server=spawn(process.env.TEST_PYTHON||'python',['tests/meeting_followup_orientation_fixture.py'],{stdio:['ignore','pipe','pipe']});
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
    const section=document.querySelector('.workpage');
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
        const page=await ctx.newPage();
        let writes=0;page.on('request',req=>{if(req.method()==='POST')writes++;});
        for(const [index,meeting] of fixture.meetings.entries()){
          await open(page,fixture.listing);
          const filter=page.locator('#meeting-state');
          const submit=page.getByRole('button',{name:'Ergebnisse anzeigen',exact:true});
          assert.equal(await filter.locator('option[value="'+meeting.state+'"]').textContent(),meeting.label+' (1)');
          await reflow(page,width,enlarged);await size(filter,'State filter');await size(submit,'Filter button');
          await keyboardFocus(page,filter);
          await filter.selectOption(meeting.state);
          await Promise.all([page.waitForURL(url=>url.searchParams.get('state')===meeting.state),activate(submit,touch)]);
          const rows=page.locator('.meeting-worklist .ui-list .ui-item');
          await rows.first().waitFor();
          assert.equal(await rows.count(),1);
          assert.equal(await rows.locator('.ui-tag').textContent(),meeting.label);
          const link=rows.locator('a[href^="'+meeting.detail+'"]');
          assert((await link.textContent()).includes(meeting.title));
          await Promise.all([page.waitForURL(url=>url.pathname===meeting.detail),activate(link,touch)]);
          await page.getByRole('heading',{name:meeting.title,exact:true}).waitFor();
          assert.equal(await page.locator('.meeting-contextline .ui-tag').textContent(),meeting.label);
          assert((await page.locator('.meeting-contextline').textContent()).includes('Fassung '+meeting.version));
          const stage=page.locator('.meeting-stages li[aria-current=step]');
          assert.equal(await stage.count(),1);
          assert.equal(await stage.locator('.meeting-stage-count').textContent(),'4');
          assert((await stage.textContent()).includes('Nachbereitung'));
          await reflow(page,width,enlarged);
          const hero=page.locator('.meeting-hero .ui-hero-actions .ui-button--primary');
          await size(hero,'Primary next step');
          const minutesLinks=page.locator('.meeting-detail a[href="'+meeting.minutes+'"]');
          if(data.role==='guest'){
            assert.equal(await minutesLinks.count(),0);
            assert.equal(await page.locator('a[href="'+meeting.minutes+'"]').count(),0,'No private minutes route in guest shell');
            assert.equal(await hero.getAttribute('href'),'#tagesordnung');
            assert.equal(await hero.textContent(),'Tagesordnung ansehen');
            assert(!(await page.locator('main').textContent()).includes('GEHEIMER TITEL'));
            await activate(hero,touch);
            await page.waitForURL(url=>url.hash==='#tagesordnung');
            assert.equal(await page.evaluate(()=>document.activeElement.id),'tagesordnung');
          }else{
            assert.equal(await minutesLinks.count(),2,'Exactly hero and workflow links inside canonical detail');
            assert.equal(await hero.getAttribute('href'),meeting.minutes);
            await Promise.all([page.waitForURL(url=>url.pathname===meeting.minutes),activate(hero,touch)]);
            await page.getByRole('heading',{name:'Niederschrift',exact:true}).waitFor();
            const status=await page.locator('.minutes-contextline').textContent();
            if(index===0)assert(status.includes('Noch kein Entwurf'));
            else assert(status.includes('Nicht veröffentlicht'));
            const back=page.getByRole('link',{name:/Zur Sitzung/}).first();
            await Promise.all([page.waitForURL(url=>url.pathname===meeting.detail),activate(back,touch)]);
            assert.equal(await page.locator('.meeting-contextline .ui-tag').textContent(),meeting.label);
          }
          assert.equal(writes,0,'Browser follow-up must remain GET only');
        }
        console.log('Meeting followup browser: '+width+'px '+(enlarged?'200%':'100%')+' JS='+js+' role='+data.role+' 3 actual calendar/detail states, one stage, authorized next action, no guest private links, reflow/focus/44px; GET only.');
      }finally{await ctx.close();}
    }
  }finally{if(browser)await browser.close();server.kill();}
})().catch(err=>{console.error(err.message);if(logs)console.error(logs.slice(-3000));process.exitCode=1;});
