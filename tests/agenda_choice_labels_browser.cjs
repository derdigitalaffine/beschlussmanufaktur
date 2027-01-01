/* Real authenticated mixed-agenda form, native select and CSRF POST through WSGI. */
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const base='http://127.0.0.1:8775';
const server=spawn(process.env.TEST_PYTHON||'python',['tests/agenda_choice_labels_fixture.py'],{stdio:['ignore','pipe','pipe']});
let logs='';
server.stderr.on('data',chunk=>{logs+=chunk;});

async function ready(){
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
async function reflow(page,width,enlarged){
  if(enlarged)await page.evaluate(()=>document.documentElement.style.setProperty('font-size','200%','important'));
  const sizing=await page.evaluate(()=>{
    const form=document.querySelector('.meeting-task form.card');
    return {viewport:document.documentElement.clientWidth,scroll:document.documentElement.scrollWidth,
      rootFont:parseFloat(getComputedStyle(document.documentElement).fontSize),
      formScroll:form.scrollWidth,formWidth:form.clientWidth};
  });
  assert(sizing.scroll<=sizing.viewport+1,'Page overflow at '+width+'px '+JSON.stringify(sizing));
  assert(sizing.formScroll<=sizing.formWidth+1,'Planning form overflow at '+width+'px');
  if(enlarged)assert(sizing.rootFont>=32,'Expected 200% root text size');
}
async function size(locator,label){
  const box=await locator.boundingBox();
  assert(box && box.width>=44 && box.height>=44,label+' target '+JSON.stringify(box));
}
async function keyboardFocus(page,target){
  let focused=false;
  for(let i=0;i<80;i++){
    await page.keyboard.press('Tab');
    if(await target.evaluate(node=>document.activeElement===node)){focused=true;break;}
  }
  assert(focused,'Keyboard can reach '+await target.getAttribute('id'));
  assert(await target.evaluate(node=>node.matches(':focus-visible') && getComputedStyle(node).outlineStyle!=='none'),
    'Visible keyboard focus');
}
async function activate(locator,touch){
  if(touch)await locator.tap();else await locator.click();
}
async function option(select,id,label){
  const row=select.locator('option[value="'+id+'"]');
  assert.equal(await row.count(),1,label);
  assert((await row.textContent()).includes(label),label);
}

(async()=>{
  let browser;
  try{
    const fixture=await ready();
    browser=await chromium.launch();
    const cases=[[320,false,true,true],[390,true,true,true],[1280,true,false,false]];
    for(let i=0;i<cases.length;i++){
      const [width,javaScriptEnabled,touch,enlarged]=cases[i],data=fixture.cases[i];
      const context=await browser.newContext({javaScriptEnabled,hasTouch:touch,viewport:{width,height:900}});
      try{
        await context.addCookies([{name:data.cookieName,value:data.cookieValue,url:base,httpOnly:true,sameSite:'Strict'}]);
        const page=await context.newPage();
        await page.goto(base+data.detail);
        for(const label of ['TOP 1 ÖS','TOP 2 ÖS','TOP 1 NÖS','TOP 2 NÖS']){
          assert.equal(await page.getByRole('link',{name:new RegExp('^'+label+' · ')}).count(),1,
            'Actual meeting detail has canonical '+label);
        }
        const add=page.locator('a[href="'+data.add+'"]').first();
        await Promise.all([page.waitForURL(base+data.add),activate(add,touch)]);
        await reflow(page,width,enlarged);
        const form=page.locator('.meeting-task form.card');
        const parent=form.getByLabel('Unterpunkt zu',{exact:true});
        const template=form.getByLabel('Bereitgestellte Vorlage',{exact:true});
        const position=form.getByLabel('Reihenfolge innerhalb des Sitzungsteils',{exact:true});
        const title=form.getByLabel('Interner / öffentlicher Betreff',{exact:true});
        const publicTitle=form.getByLabel('Unverfänglicher Bekanntmachungstitel bei nichtöffentlichem TOP',{exact:true});
        const publicCheck=form.getByLabel('Öffentlicher Teil',{exact:true});
        const body=form.getByLabel('Weitere Sitzungsunterlage (Markdown)',{exact:true});
        const minutes=form.getByLabel('Geplante Minuten',{exact:true});
        const submit=form.getByRole('button',{name:'TOP speichern',exact:true});
        for(const [locator,label] of [[parent,'Parent select'],[template,'Template select'],[title,'Title'],[position,'Position'],[submit,'Save']]){
          await size(locator,label);
        }
        await option(parent,data.first,'TOP 1 ÖS · Öffentlicher Teil · Erster öffentlicher Gegenstand');
        await option(parent,data.public,'TOP 2 ÖS · Öffentlicher Teil · Weiterer öffentlicher Gegenstand');
        await option(parent,data.private,'TOP 1 NÖS · Nichtöffentlicher Teil · Erster nichtöffentlicher Gegenstand');
        await option(parent,data.parent,'TOP 2 NÖS · Nichtöffentlicher Teil · Weiterer nichtöffentlicher Gegenstand');
        assert.equal(await parent.locator('option[value="'+data.removed+'"]').count(),0);
        await option(template,data.visible,'2027/41 · Fassung 3 · Eingeschränkter Personenkreis · AZ AZ-ALPHA');
        await option(template,data.selected,'2027/42 · Fassung 5 · Eingeschränkter Personenkreis · AZ AZ-BETA');
        for(const hidden of [data.hidden,data.draft]){
          assert.equal(await template.locator('option[value="'+hidden+'"]').count(),0);
        }
        const optionText=await template.textContent();
        assert(!optionText.includes('2027/99') && !optionText.includes('2027/88') && !optionText.includes('AZ-VERBORGEN'));
        await keyboardFocus(page,parent);
        // Browser automation chooses native options by the actual values.
        // This is not a physical OS-native picker acceptance claim.
        await parent.selectOption(data.parent);
        await page.keyboard.press('Tab');
        assert(await title.evaluate(node=>document.activeElement===node && node.matches(':focus-visible')));
        await title.fill('Neuer synthetischer nichtöffentlicher TOP');
        await position.fill('80');
        await publicCheck.uncheck();
        await template.selectOption(data.selected);
        await body.fill('Eigene synthetische Sitzungsunterlage');
        await minutes.fill('15');
        assert.equal(await parent.inputValue(),data.parent);
        assert.equal(await template.inputValue(),data.selected);
        assert.equal(await form.locator('[name="expected_version"]').inputValue(),'1');
        assert(await form.locator('[name="csrfmiddlewaretoken"]').inputValue());
        let writes=0;
        page.on('request',req=>{
          if(req.method()==='POST' && new URL(req.url()).pathname===data.add) writes++;
        });
        // Existing server-side requirement for nonpublic TOPs must reject a
        // missing safe title without losing the selected parent/template.
        await Promise.all([
          page.waitForResponse(resp=>resp.request().method()==='POST' && new URL(resp.url()).pathname===data.add && resp.status()===200),
          activate(submit,touch)
        ]);
        await page.getByText('Nichtöffentlicher TOP benötigt einen unverfänglichen Bekanntmachungstitel.',{exact:true}).waitFor();
        await reflow(page,width,enlarged);
        assert.equal(await writes,1);
        assert.equal(await parent.inputValue(),data.parent);
        assert.equal(await template.inputValue(),data.selected);
        assert.equal(await position.inputValue(),'80');
        assert.equal(await title.inputValue(),'Neuer synthetischer nichtöffentlicher TOP');
        assert.equal(await body.inputValue(),'Eigene synthetische Sitzungsunterlage');
        assert.equal(await form.locator('[name="expected_version"]').inputValue(),'1');
        await publicTitle.fill('Fiktiver neutraler neuer Titel');
        await Promise.all([
          page.waitForURL(url=>url.pathname===data.detail && /^#agenda-top-/.test(url.hash)),
          activate(submit,touch)
        ]);
        assert.equal(writes,2);
        const itemId=new URL(page.url()).hash.replace('#agenda-top-','');
        const saved=page.getByRole('link',{name:'TOP 3 NÖS · Neuer synthetischer nichtöffentlicher TOP',exact:true});
        assert.equal(await saved.count(),1);
        assert.equal(await saved.getAttribute('id'),'agenda-top-'+itemId);
        assert.equal(await page.getByRole('link',{name:'TOP 2 ÖS · Weiterer öffentlicher Gegenstand',exact:true}).count(),1);
        const edit=page.getByRole('link',{name:'TOP bearbeiten: TOP 3 NÖS · Neuer synthetischer nichtöffentlicher TOP',exact:true});
        await activate(edit,touch);
        await page.waitForURL(url=>url.pathname.endsWith('/top/'+itemId+'/'));
        await reflow(page,width,enlarged);
        assert.equal(await parent.inputValue(),data.parent);
        assert.equal(await template.inputValue(),data.selected);
        assert.equal(await parent.locator('option[value="'+itemId+'"]').count(),0);
        await option(parent,data.parent,'TOP 2 NÖS · Nichtöffentlicher Teil · Weiterer nichtöffentlicher Gegenstand');
        await option(parent,data.public,'TOP 2 ÖS · Öffentlicher Teil · Weiterer öffentlicher Gegenstand');
        assert.equal(await title.inputValue(),'Neuer synthetischer nichtöffentlicher TOP');
        assert.equal(await publicTitle.inputValue(),'Fiktiver neutraler neuer Titel');
        assert.equal(await publicCheck.isChecked(),false);
        assert.equal(await body.inputValue(),'Eigene synthetische Sitzungsunterlage');
        assert.equal(await minutes.inputValue(),'15');
        assert.equal(await form.locator('[name="expected_version"]').inputValue(),'2');
        console.log('Agenda choice labels '+width+'px '+(enlarged?'200%':'100%')+' '+(javaScriptEnabled?'JS':'no-JS')
          +': canonical ÖS/NÖS, distinct readable options, focus, 44px controls, rejected and corrected actual CSRF POST, saved TOP and preserved choices/version verified.');
      }finally{await context.close();}
    }
  }finally{if(browser)await browser.close();server.kill();}
})().catch(error=>{console.error(error,logs);process.exitCode=1;});
