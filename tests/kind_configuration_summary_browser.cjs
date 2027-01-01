/* Real protected-role WSGI/browser reading and authorized synthetic downloads. */
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const {createHash}=require('node:crypto');
const base='http://127.0.0.1:8795';
const server=spawn(process.env.TEST_PYTHON||'python',['tests/kind_configuration_summary_fixture.py'],{stdio:['ignore','pipe','pipe']});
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
    const section=document.querySelector('.bm-task-main,.bm-task-section');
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
        const page=await ctx.newPage();let writes=0;page.on('request',req=>{if(req.method()==='POST')writes++;});
        await open(page,fixture.list);
        await page.getByRole('heading',{name:'Vorlagenarten und Prüfwege',exact:true}).waitFor();
        const rows=page.locator('.bm-record-list article');
        const custom=rows.filter({has:page.locator('a[href="'+data.custom+'"]')});
        const standard=rows.filter({has:page.locator('a[href="'+data.standard+'"]')});
        async function verifySummary(container){
          const dd=await container.locator('dl dd').allTextContents();
          assert.deepEqual(dd,['2','Eigener Prüfweg · 3 konfigurierte Schritte']);
          const details=container.locator('details');
          const summary=details.locator('summary');
          assert.equal(await details.getAttribute('open'),null);
          await size(summary,'Configuration disclosure');
          await activate(summary,touch);
          assert.equal(await details.getAttribute('open'),'');
          assert.deepEqual(await details.locator('ul li').allTextContents(),['Besonderer Bedarf · Pflichtfeld','Hinweis · Optional']);
          assert.deepEqual(await details.locator('ol li').allTextContents(),['Fachprüfung A · Gruppe 1','Fachprüfung B · Gruppe 1 · Bedingt durch Zusatzfeld bedarf','Interne Bereitstellung · Gruppe 3']);
          assert((await details.textContent()).includes('Bedingte Schritte werden nur bei erfüllter Bedingung ausgeführt.'));
          await reflow(page,width,enlarged);
          await activate(summary,touch);
          assert.equal(await details.getAttribute('open'),null);
        }
        await reflow(page,width,enlarged);
        assert.equal(await rows.count(),2);
        assert(!(await page.locator('main').textContent()).includes('Nicht in dieser Liste'));
        assert.deepEqual(await standard.locator('dl dd').allTextContents(),['0','Standardprüfweg']);
        assert.equal(await standard.locator('details').count(),0);
        assert.equal(await custom.locator('.bm-task-status').innerText(),'Vieraugenprinzip aktiv');
        await size(standard.locator('a'),'Open standard');
        await size(custom.locator('a'),'Open own');
        await keyboardFocus(page,custom.locator('summary'));
        await verifySummary(custom);
        const link=custom.locator('a');
        assert.equal(await custom.getByRole('link',{name:'Konfiguration öffnen : Eigene Art',exact:true}).count(),1,'Contextual open link: '+await link.ariaSnapshot());
        console.log('Kind configuration browser checkpoint: '+width+' initial list disclosure passed, opening native editor.');
        await Promise.all([page.waitForURL(url=>url.pathname===data.custom),activate(link,touch)]);
        await page.getByRole('heading',{name:'Vorlagenart konfigurieren',exact:true}).waitFor();
        await reflow(page,width,enlarged);
        const form=page.locator('.bm-task-main form');
        const name=form.locator('input[name=name]'),text=form.locator('[name=initial_markdown]'),eyes=form.locator('[name=four_eyes]');
        assert.equal(await name.inputValue(),'Eigene Art');
        assert.equal(await text.inputValue(),'## Vorlage');
        assert.equal(await eyes.isChecked(),true);
        assert.equal(await form.locator('input[name=expected]').count(),1);
        assert.equal(await form.locator('input[name=csrfmiddlewaretoken]').count(),1);
        if(data.advanced){
          assert.equal(await form.locator('input[name=fields-TOTAL_FORMS]').count(),1);
          assert.equal(await form.locator('input[name=steps-TOTAL_FORMS]').count(),1);
          assert.equal(await page.locator('section[aria-labelledby=kind-summary-title]').count(),0);
          assert.equal(await form.locator('input[name=fields-0-label]').inputValue(),'Besonderer Bedarf');
          assert.equal(await form.locator('input[name=steps-0-name]').inputValue(),'Fachprüfung A');
          console.log('Kind configuration browser: 1280px advanced management fields preserved; no save.');
        }else{
          assert.equal(await form.locator('input[name=fields-TOTAL_FORMS]').count(),0);
          assert.equal(await form.locator('input[name=steps-TOTAL_FORMS]').count(),0);
          const preserved=page.locator('section[aria-labelledby=kind-summary-title]');
          await preserved.waitFor();
          await verifySummary(preserved);
          const save=form.getByRole('button',{name:'Konfiguration speichern',exact:true});
          const cancel=form.getByRole('link',{name:'Abbrechen',exact:true});
          await size(save,'Save configuration');await size(cancel,'Cancel');
          await name.fill('Eigene Art umbenannt');
          console.log('Kind configuration browser checkpoint: '+width+' simple editor summary passed, saving synthetic rename.');
          await Promise.all([page.waitForURL(url=>url.pathname===fixture.list),activate(save,touch)]);
          assert.equal(writes,1);
          assert.equal(await custom.locator('h3').textContent(),'Eigene Art umbenannt');
          await verifySummary(custom);
          console.log('Kind configuration browser checkpoint: '+width+' post-save summary passed, reopening.');
          await Promise.all([page.waitForURL(url=>url.pathname===data.custom),activate(custom.locator('a'),touch)]);
          assert.equal(await name.inputValue(),'Eigene Art umbenannt');
          assert.equal(await text.inputValue(),'## Vorlage');
          assert.equal(await eyes.isChecked(),true);
          await verifySummary(preserved);
          assert.equal(writes,1);
          console.log('Kind configuration browser: '+width+'px 200% JS='+js+' real list/simple editor, 2 fields/3 conditions and native disclosure, one synthetic CSRF rename preserving summary; 44px/reflow/focus.');
        }
      }finally{await ctx.close();}
    }
  }finally{if(browser)await browser.close();server.kill();}
})().catch(err=>{console.error(err.message);if(logs)console.error(logs.slice(-3000));process.exitCode=1;});
