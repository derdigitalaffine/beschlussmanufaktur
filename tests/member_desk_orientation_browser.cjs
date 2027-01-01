/* Real protected-role WSGI/browser reading and authorized synthetic downloads. */
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const {createHash}=require('node:crypto');
const base='http://127.0.0.1:8794';
const server=spawn(process.env.TEST_PYTHON||'python',['tests/member_desk_orientation_fixture.py'],{stdio:['ignore','pipe','pipe']});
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
    const section=document.querySelector('.member-desk');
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
    for(const [roleIndex,width,js,touch,enlarged] of [[0,320,false,true,true],[0,390,true,true,true],[0,1280,true,false,false],[1,390,true,true,true]]){
      const data=fixture.cases[roleIndex];
      const ctx=await browser.newContext({javaScriptEnabled:js,hasTouch:touch,viewport:{width,height:900}});
      await ctx.addCookies([{name:data.cookieName,value:data.cookieValue,url:base,httpOnly:true,sameSite:'Strict'}]);
      try{
        const page=await ctx.newPage();let writes=0;page.on('request',req=>{if(req.method()==='POST')writes++;});
        await open(page,fixture.url);
        const desk=page.locator('.member-desk');
        const fav=desk.locator('section[aria-labelledby=fav-heading]'),recent=desk.locator('section[aria-labelledby=recent-heading]');
        const notices=desk.locator('aside[aria-labelledby=member-notices]');
        const resources=desk.locator('section[aria-labelledby=my-resources]');
        const searchForm=desk.getByRole('search',{name:'Meine berechtigten Sitzungen und Vorlagen suchen'});
        const field=searchForm.getByRole('searchbox'),button=searchForm.getByRole('button',{name:'Suchen',exact:true});
        await reflow(page,width,enlarged);
        await size(field,'Search box');await size(button,'Search submit');
        await keyboardFocus(page,field);
        async function links(section,expected){
          const a=section.locator('.member-compact-list a');
          assert.deepEqual(await a.evaluateAll(nodes=>nodes.map(el=>el.getAttribute('href'))),expected);
          for(const link of await a.all())await size(link,'Compact link');
        }
        async function search(q,count){
          await field.fill(q);
          await Promise.all([page.waitForURL(url=>url.searchParams.get('q')===q&&url.hash==='#my-resources'),activate(button,touch)]);
          assert.equal(await page.evaluate(()=>document.activeElement.id),'my-resources');
          assert((await resources.locator('[aria-live=polite]').textContent()).includes(count+' Treffer'));
          assert.equal(await resources.locator('ul.ui-list .ui-item').count(),count);
          await reflow(page,width,enlarged);
        }
        assert((await recent.textContent()).includes('Bis zu 8 Vorgänge'));
        assert((await notices.textContent()).includes('Bis zu 20 ungelesene Hinweise'));
        if(roleIndex===1){
          await links(fav,[]);await links(recent,[]);
          assert.equal(await notices.locator('.member-notice').count(),0);
          await search('Gleichnamige Beratung',2);
          assert.equal(await fav.locator('.member-compact-list a').count(),0);
          assert.equal(await recent.locator('.member-compact-list a').count(),0);
          assert(!(await notices.textContent()).includes('Ungelesener Hinweis'));
          console.log('Member desk browser: member context reads two authorized meetings; no other user favorites/recent/notices; GET only.');
        }else{
          await links(fav,fixture.meetings.slice(0,2));await links(recent,fixture.meetings.slice(0,8));
          assert.equal(await notices.locator('.member-notice').count(),20);
          assert(!(await notices.textContent()).includes('Gelesener Hinweis'));
          for(const part of [fav,recent]){
            for(const [index,room] of ['Raum A','Raum B'].entries()){
              const link=part.getByRole('link',{name:new RegExp('Gleichnamige Beratung Sitzung · '+(20+index)+'.12.2026, 11:00 Uhr · Rat · '+room,'i')});
              assert.equal(await link.count(),1,'Contextual compact link '+room);
              assert.equal(await link.getAttribute('href'),fixture.meetings[index]);
            }
          }
          await search('Gleichnamige Beratung',2);
          assert((await recent.textContent()).includes('Bis zu 8 Vorgänge in dieser Suche'));
          await links(fav,fixture.meetings.slice(0,2));await links(recent,fixture.meetings.slice(0,2));
          assert.equal(await resources.locator('input[name=q][value="Gleichnamige Beratung"]').count(),2);
          await search('Kein Beispieltreffer',0);
          await links(fav,[]);await links(recent,[]);
          const reset=resources.getByRole('link',{name:'Alle zugänglichen Vorgänge anzeigen',exact:true});
          await size(reset,'Empty results reset');
          await Promise.all([page.waitForURL(url=>!url.search&&url.hash==='#my-resources'),activate(reset,touch)]);
          assert.equal(await resources.locator('ul.ui-list .ui-item').count(),9);
          await links(fav,fixture.meetings.slice(0,2));await links(recent,fixture.meetings.slice(0,8));
          console.log('Member desk browser: '+width+'px '+(enlarged?'200%':'100%')+' JS='+js+' 9 meetings/2 favorites/8 recent/20 notices, same-title date/room context, 2/0 filtered/reset native focus, 44px/reflow; GET only.');
        }
        assert.equal(writes,0,'No favorite/note/prepare POST');
      }finally{await ctx.close();}
    }
  }finally{if(browser)await browser.close();server.kill();}
})().catch(err=>{console.error(err.message);if(logs)console.error(logs.slice(-3000));process.exitCode=1;});
