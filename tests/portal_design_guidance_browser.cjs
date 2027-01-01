/* Real internal portal design guidance. */
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const base='http://127.0.0.1:8800';
const server=spawn(process.env.TEST_PYTHON||'python',['tests/portal_design_guidance_fixture.py'],{stdio:['ignore','pipe','pipe']});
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
    for(const [i,[width,js,touch,enlarged]] of [[320,false,true,true],[390,true,true,true],[1280,true,false,false],[1280,false,false,false]].entries()){
      const data=fixture.cases[i];
      const ctx=await browser.newContext({javaScriptEnabled:js,hasTouch:touch,viewport:{width,height:900}});
      await ctx.addCookies([{name:data.cookieName,value:data.cookieValue,url:base,httpOnly:true,sameSite:'Strict'}]);
      try{
        const page=await ctx.newPage();let writes=0,external=0;
        page.on('request',req=>{if(req.method()==='POST'&&new URL(req.url()).pathname===fixture.url)writes++;if(!req.url().startsWith(base+'/'))external++;});
        await open(page,fixture.url);
        const form=page.locator('.bm-task-main form'),guide=page.locator('.bm-task-aside');
        const color=form.locator('#id_color'),title=form.locator('#id_title'),domains=form.locator('#id_domains_text'),scope=form.locator('input[name=scope]');
        const save=form.getByRole('button',{name:'Speichern',exact:true});
        async function verifyGuide(context,pass,expected){
          await guide.getByRole('heading',{name:'Portal-Einstellungen prüfen',exact:true}).waitFor();
          await guide.getByRole('heading',{name:'Kontrast der Hauptfarbe',exact:true}).waitFor();
          await guide.getByText(context,{exact:true}).waitFor();
          const phrase=pass===null?'Kein Kontrastwert ermittelbar. Geben Sie die Farbe als #RRGGBB an.':pass?'Mindestkontrast 4,5 : 1 erfüllt.':'Mindestkontrast 4,5 : 1 unterschritten. Wählen Sie eine dunklere Hauptfarbe.';
          await guide.getByText(phrase,{exact:true}).waitFor();
          const ratio=guide.locator('section strong');
          if(expected===null)assert.equal(await ratio.count(),0);
          else{
            const value=Number((await ratio.textContent()).split(':')[0].trim().replace(',','.'));
            if(expected!==undefined)assert(Math.abs(value-expected)<.001,'Rounded ratio mismatch: '+value);
            if(pass)assert(value>=4.5); else assert(value<4.5);
          }
          assert((await guide.textContent()).includes('keine vollständige Barrierefreiheitsprüfung oder Live-Vorschau'));
          assert((await guide.textContent()).includes('DNS, Routing und TLS zusätzlich einrichten'));
          assert((await guide.textContent()).includes('Fachliche Veröffentlichungsfreigaben bleiben gesondert erforderlich.'));
          await reflow(page,width,enlarged);await size(color,'Color input');await size(save,'Save');
        }
        const originalContext=data.saved?'Gespeicherte Hauptfarbe':'Vorgabewert für neue Konfiguration';
        const version=form.locator('input[name=expected_version]');
        await verifyGuide(originalContext,true,undefined);
        assert.equal(await color.inputValue(),data.color);assert.equal(await title.inputValue(),data.title);
        assert.equal(await scope.count(),1);assert.equal(await scope.inputValue(),data.organization);assert(await scope.isChecked());
        assert.equal(await version.inputValue(),'1');
        await keyboardFocus(page,color);
        for(const [bad,expected,error] of [['#777777',4.478,'Farbe benötigt mindestens 4,5:1 Kontrast zu Weiß.'],['#ffffff',1,'Farbe benötigt mindestens 4,5:1 Kontrast zu Weiß.'],['badhex',null,'Farbe als #RRGGBB angeben.']]){
          await color.fill(bad);await title.fill('Nicht gespeicherter Test '+i);await domains.fill(data.domain);
          // Not a live preview: even with JS the previous server diagnosis remains until POST.
          await guide.getByText(originalContext,{exact:true}).waitFor();
          const rejected=await Promise.all([page.waitForResponse(r=>r.request().method()==='POST'&&new URL(r.url()).pathname===fixture.url),activate(save,touch)]);
          assert.equal(rejected[0].status(),200);
          await form.getByRole('alert').filter({hasText:error}).waitFor();
          assert.equal(await color.inputValue(),bad);assert.equal(await title.inputValue(),'Nicht gespeicherter Test '+i);assert.equal(await domains.inputValue(),data.domain);
          await verifyGuide('Übermittelter, nicht gespeicherter Farbwert',expected===null?null:false,expected);
          await open(page,fixture.url);await verifyGuide(originalContext,true,undefined);
          assert.equal(await color.inputValue(),data.color);assert.equal(await title.inputValue(),data.title);assert.equal(await version.inputValue(),'1');
        }
        await color.fill('#767676');await title.fill('Fiktiv intern gespeichert '+i);await domains.fill(data.domain);
        const accepted=await Promise.all([page.waitForResponse(r=>r.request().method()==='POST'&&new URL(r.url()).pathname===fixture.url),activate(save,touch)]);
        assert.equal(accepted[0].status(),302);
        await page.waitForLoadState('domcontentloaded');
        await verifyGuide('Gespeicherte Hauptfarbe',true,4.542);
        assert.equal(await color.inputValue(),'#767676');assert.equal(await title.inputValue(),'Fiktiv intern gespeichert '+i);
        assert.equal(await domains.inputValue(),data.domain);assert.equal(await version.inputValue(),'2');
        await page.reload();await verifyGuide('Gespeicherte Hauptfarbe',true,4.542);
        assert.equal(await version.inputValue(),'2');
        assert.equal(writes,4);assert.equal(external,0,'No external service or portal contacted');
        console.log('Portal design browser: '+width+'px '+(enlarged?'200%':'100%')+' JS='+js+' initial='+originalContext+'; three invalid CSRF POSTs retained input and unchanged storage, threshold pass #767676 internal version 2 after reload, accurate server diagnosis and 44px focus/reflow; no external request.');
      }finally{await ctx.close();}
    }
  }finally{if(browser)await browser.close();server.kill();}
})().catch(err=>{console.error(err.message);if(logs)console.error(logs.slice(-3000));process.exitCode=1;});
