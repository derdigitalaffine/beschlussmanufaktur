/* Real person profile worklist native acceptance. */
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const base='http://127.0.0.1:8803';
const server=spawn(process.env.TEST_PYTHON||'python',['tests/person_profile_worklist_fixture.py'],{stdio:['ignore','pipe','pipe']});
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
    const section=document.querySelector('section[aria-labelledby=profiles-title]');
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
        const page=await ctx.newPage();let writes=0,external=0,portraits=0;
        page.on('request',req=>{if(req.method()==='POST')writes++;if(!req.url().startsWith(base+'/'))external++;if(new URL(req.url()).pathname.includes('/foto/'))portraits++;});
        await open(page,fixture.url);
        const section=page.locator('section[aria-labelledby=profiles-title]'),rows=section.locator('article');
        const form=page.locator('section[aria-labelledby=person-heading] form');
        const name=form.locator('#id_name'),reason=form.locator('#id_reason'),version=form.locator('#id_expected_version');
        async function verify(){
          await section.getByRole('heading',{name:'Personen im Überblick',exact:true}).waitFor();
          assert((await section.textContent()).includes('nicht den aktuellen Stand im Bürgerportal'));
          assert.equal(await rows.count(),data.profiles.length);
          assert.deepEqual(await rows.locator('a').evaluateAll(nodes=>nodes.map(el=>el.getAttribute('href'))),data.profiles.map(d=>d.url+'#person-heading'));
          for(const [index,d] of data.profiles.entries()){
            const row=rows.nth(index);
            assert.equal((await row.locator('.bm-task-status').textContent()).trim(),d.published?'Zur Veröffentlichung freigegeben':'Nur intern');
            const desc=d.function+' · '+d.faction+' · Amtszeit: ab 01.01.2025 bis 31.12.2029';
            assert.equal((await row.locator('#profile-context-'+d.id).textContent()).trim(),desc);
            const link=row.getByRole('link',{name:'Gleicher Name – Profil prüfen '+desc,exact:true});
            assert.equal(await link.count(),1);
            await size(link,'Profile link');
            assert(!(await row.textContent()).includes(d.contact));
            assert.equal(await row.locator('img').count(),0);
          }
          for(const other of fixture.cases.filter((_,index)=>index!==i)){
            for(const d of other.profiles)assert.equal(await section.locator('#profile-link-'+d.id).count(),0);
          }
          if(!data.profiles.length)await section.getByRole('heading',{name:'Keine Personen erfasst',exact:true}).waitFor();
          await reflow(page,width,enlarged);
        }
        await page.getByRole('heading',{name:'Neue Person erfassen',exact:true}).waitFor();
        await verify();assert.equal(await name.inputValue(),'');
        const newLink=section.getByRole('link',{name:'Neue Person anlegen',exact:true});
        await size(newLink,'New profile');
        if(data.profiles.length){
          const d=data.profiles.find(p=>p.published);
          const link=section.locator('#profile-link-'+d.id);
          // Keyboard reaches the first native profile link; touch/click then
          // chooses a specific same-name profile by its unique labelled context.
          await keyboardFocus(page,section.locator('#profile-link-'+data.profiles[0].id));
          await Promise.all([page.waitForURL(u=>u.pathname===d.url&&u.hash==='#person-heading'),activate(link,touch)]);
          await page.getByRole('heading',{name:'Person bearbeiten',exact:true}).waitFor();
          assert.equal(await page.evaluate(()=>document.activeElement.id),'person-heading');
          assert.equal(await name.inputValue(),'Gleicher Name');
          assert.equal(await form.locator('#id_function').inputValue(),d.function);
          assert.equal(await form.locator('#id_contact').inputValue(),d.contact);
          assert(await form.locator('#id_published').isChecked());assert.equal(await version.inputValue(),'1');
          await name.fill('Nicht gespeicherter Test');
          await form.locator('#id_starts_on').fill('2027-01-02');await form.locator('#id_ends_on').fill('2027-01-01');
          await reason.fill('   ');
          const save=form.getByRole('button',{name:'Geprüft speichern',exact:true});
          await size(save,'Save');
          const rejected=await Promise.all([page.waitForResponse(r=>r.request().method()==='POST'&&new URL(r.url()).pathname===d.url),activate(save,touch)]);
          assert.equal(rejected[0].status(),200);
          await form.getByText('Änderungen nicht gespeichert. Bitte korrigieren Sie:',{exact:true}).waitFor();
          await form.getByText('Amtszeitende liegt vor Beginn.',{exact:true}).waitFor();
          assert.equal(await name.inputValue(),'Nicht gespeicherter Test');assert.equal(await version.inputValue(),'1');
          const errLink=form.locator('a[href="#id_reason"]');
          await activate(errLink,touch);assert.equal(await page.evaluate(()=>document.activeElement.id),'id_reason');
          const cancel=form.getByRole('link',{name:'Bearbeitung verlassen',exact:true});
          await size(cancel,'Leave edit');
          await Promise.all([page.waitForURL(u=>u.pathname===fixture.url&&u.hash==='#profiles-title'),activate(cancel,touch)]);
          await page.getByRole('heading',{name:'Neue Person erfassen',exact:true}).waitFor();
          assert.equal(await page.evaluate(()=>document.activeElement.id),'profiles-title');
          await verify();assert.equal(await name.inputValue(),'');
          await open(page,d.url);assert.equal(await name.inputValue(),'Gleicher Name');assert(await form.locator('#id_published').isChecked());assert.equal(await version.inputValue(),'1');
          assert.equal(writes,1);
        }else assert.equal(writes,0);
        assert.equal(portraits,0);assert.equal(external,0);
        console.log('Person profile browser: '+width+'px '+(enlarged?'200%':'100%')+' JS='+js+' '+data.profiles.length+' exact profiles; single narrow list SELECT, distinguishable labels/status, no photo request/contact listing, 44px focus/reflow'+(data.profiles.length?', native edit/invalid CSRF/return with unchanged profile/publication/audit':'')+'.');
      }finally{await ctx.close();}
    }
  }finally{if(browser)await browser.close();server.kill();}
})().catch(err=>{console.error(err.message);if(logs)console.error(logs.slice(-3000));process.exitCode=1;});
