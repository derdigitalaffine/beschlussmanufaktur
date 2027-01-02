/* Real internal WSGI review UI; synthetic stale journals only. */
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const {createHash}=require('node:crypto');
const base='http://127.0.0.1:8806';
const server=spawn(process.env.TEST_PYTHON||'python',['tests/session_return_review_fixture.py'],{stdio:['ignore','pipe','pipe']});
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
    const section=document.querySelector('.bm-sensitive-list');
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
        await open(page,data.url);
        await page.getByRole('heading',{name:'Kontrollierte Sitzungsrückgabe',exact:true}).waitFor();
        const article=id=>page.locator('article.bm-return-item').filter({has:page.locator('#return-journal-'+id)});
        const [one,two,accepted]=data.journals.map(j=>article(j.id));
        const first=one.getByRole('textbox'),other=two.getByRole('textbox');
        const submit=one.getByRole('button',{name:/Journal genehmigen und intern übernehmen/});
        const dis=one.locator('summary');
        assert.equal(await page.locator('.bm-return-item').count(),3);
        assert.equal(await page.getByText('Interne Prüfung ausstehend',{exact:true}).count(),2);
        assert.equal(await accepted.getByText('Als intern übernommen gespeichert',{exact:true}).count(),1);
        assert.equal(await accepted.getByText('Gespeicherter Beispielgrund',{exact:true}).count(),1);
        assert.equal(await accepted.locator('form').count(),0);
        await reflow(page,width,enlarged);
        await size(first,'Reason field');await size(submit,'Review action');
        await keyboardFocus(page,first);
        await activate(dis,touch);
        assert.equal(await one.locator('details').getAttribute('open'),'');
        assert((await one.locator('pre').textContent()).includes('Originaljournal '+i+'-1'));
        await reflow(page,width,enlarged);
        await activate(dis,touch);
        await activate(submit,touch);
        assert.equal(await first.evaluate(el=>el.validity.valueMissing),true);
        assert.equal(writes,0,'Native empty reason must block POST');
        const reason='Mein Vorprüftext <Beleg> und & Zeichen';
        await first.fill(reason);
        assert.equal(await other.inputValue(),'');
        const rejected=page.waitForResponse(r=>r.request().method()==='POST'&&r.url()===base+data.url);
        await activate(submit,touch);
        assert.equal((await rejected).status(),200);
        await page.getByRole('alert').filter({hasText:'Rückgabe, Führerschaft oder Basisstand geändert'}).waitFor();
        assert.equal(writes,1);
        assert.equal(await first.inputValue(),reason);
        assert.equal(await other.inputValue(),'');
        assert.equal(await one.locator('#return-rejected-'+data.journals[0].id).count(),1);
        assert.equal(await first.getAttribute('aria-describedby'),'return-rejected-'+data.journals[0].id);
        assert.equal(await other.getAttribute('aria-describedby'),null);
        assert.equal(await accepted.getByText('Gespeicherter Beispielgrund',{exact:true}).count(),1);
        assert.equal(await accepted.locator('form').count(),0);
        assert.equal(await one.locator('input[name=return_id]').getAttribute('value'),data.journals[0].id);
        assert.equal(await two.locator('input[name=return_id]').getAttribute('value'),data.journals[1].id);
        await reflow(page,width,enlarged);
        assert.equal((await (await page.request.get(base+'/__fixture__/unchanged/')).json()).unchanged,true);
        await open(page,data.url);
        assert.equal(await first.inputValue(),'');
        assert.equal(await page.getByText('Der Genehmigungsgrund wurde nicht gespeichert.',{exact:false}).count(),0);
        console.log('Session return review: '+width+'px native empty block, stale POST rejected, same-journal reason only, focus/reflow, stored state unchanged');
      }finally{await ctx.close();}
    }
  }finally{if(browser)await browser.close();server.kill();}
})().catch(err=>{console.error(err.message);if(logs)console.error(logs.slice(-3000));process.exitCode=1;});
