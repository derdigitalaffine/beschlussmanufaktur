/* Real archived invitation sender geometry downloads. */
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const {readFile}=require('node:fs/promises');
const {spawnSync}=require('node:child_process');
const {createHash}=require('node:crypto');
const base='http://127.0.0.1:8823';
const server=spawn(process.env.TEST_PYTHON||'python',['tests/letter_sender_fixture.py'],{stdio:['ignore','pipe','pipe']});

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
    const section=document.querySelector('#einladungen');
    return {viewport:document.documentElement.clientWidth,scroll:document.documentElement.scrollWidth,
      rootFont:parseFloat(getComputedStyle(document.documentElement).fontSize),
      sectionScroll:section.scrollWidth,sectionWidth:section.clientWidth,overflow:[...section.querySelectorAll("*")].filter(el=>el.getBoundingClientRect().right>section.getBoundingClientRect().right+1 || el.scrollWidth>el.clientWidth+2&&el.clientWidth>0).map(el=>[el.tagName,el.className,el.id,Math.round(el.getBoundingClientRect().right),el.scrollWidth,el.clientWidth]).slice(0,20)};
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
 let browser;let pdfs=0;const metrics=[];
 try{
  const d=await ready();browser=await chromium.launch();
  for(const [i,[width,js,touch,enlarged]] of [[320,false,true,true],[390,true,true,true],[1280,true,false,false]].entries()){
   for(const [j,row] of d.cases[i].entries()){
    const ctx=await browser.newContext({javaScriptEnabled:js,hasTouch:touch,acceptDownloads:true,viewport:{width,height:900}});
    await ctx.addCookies([{name:row.cookieName,value:row.cookieValue,url:base,httpOnly:true,sameSite:'Strict'}]);
    try{
     const p=await ctx.newPage();let writes=0,external=0;
     p.on('request',req=>{if(req.method()==='POST')writes++;if(!req.url().startsWith(base+'/'))external++;});
     await open(p,row.detail);await reflow(p,width,enlarged);
     const cards=p.locator('#einladungen .meeting-invitation');assert.equal(await cards.count(),1);
     let single;
     for(const fmt of ['anschreiben','pdf']){
      const link=cards.locator('a[href="'+row.links[fmt]+'"]');assert.equal(await link.count(),1);
      const event=p.waitForEvent('download');
      if(fmt==='anschreiben'){await keyboardFocus(p,link);await p.keyboard.press('Enter');}else await activate(link,touch);
      const download=await event;
      assert.equal(download.suggestedFilename(),'sitzung-'+row.meetingId+'-r1'+(fmt==='anschreiben'?'-anschreiben.pdf':'.pdf'));
      const bytes=await readFile(await download.path());await download.delete();
      assert.equal(bytes.subarray(0,5).toString(),'%PDF-');
      const parsed=spawnSync(process.env.TEST_PYTHON||'python',['tests/letter_sender_pdf_geometry.py',row.sender,fmt],{input:bytes});
      assert.equal(parsed.status,0,'PDF geometry check: '+parsed.stderr.toString().slice(-1000));
      const data=JSON.parse(parsed.stdout.toString('utf8'));
      if(fmt==='anschreiben')single=data;
      else {assert.equal(single.text,data.text);assert.equal(single.font,data.font);assert.equal(single.top,data.top);assert.equal(single.bottom,data.bottom);assert.equal(single.right,data.right);}
      metrics.push({kind:j,fmt,font:data.font,top:data.top,bottom:data.bottom,right:data.right});pdfs++;
     }
     assert.equal(writes,0);assert.equal(external,0);
    }finally{await ctx.close();}
   }
  }
  assert.equal(pdfs,18);assert((await(await fetch(base+'/__fixture__/state/')).json()).unchanged);
  console.log('Letter sender browser: 18 actual PDF downloads, 3 sender shapes x 3 viewport profiles; complete frozen sender, independent PDF text-show geometry, identical cover/letter, no mutation or dispatch.');
  console.log('Letter sender geometry: '+JSON.stringify(metrics.slice(0,6)));
 }finally{if(browser)await browser.close();server.kill();}
})().catch(err=>{console.error(err.stack||err.message);if(logs) console.error(logs.slice(-3000));process.exitCode=1;});
