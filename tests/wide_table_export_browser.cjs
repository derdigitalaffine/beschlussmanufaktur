/* Real template and meeting packet table export downloads. */
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const {readFile}=require('node:fs/promises');
const {spawnSync}=require('node:child_process');
const {createHash}=require('node:crypto');
const base='http://127.0.0.1:8824';
const server=spawn(process.env.TEST_PYTHON||'python',['tests/wide_table_export_fixture.py'],{stdio:['ignore','pipe','pipe']});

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
 let browser;let downloads=0;const metrics=[];
 try{
  const d=await ready();browser=await chromium.launch();
  for(const [i,[width,js,touch,enlarged]] of [[320,false,true,true],[390,true,true,true],[1280,true,false,false]].entries()){
   const c=d.cases[i];const opts={javaScriptEnabled:js,hasTouch:touch,acceptDownloads:true,viewport:{width,height:900}};
   async function auth(creds){const ctx=await browser.newContext(opts);await ctx.addCookies([{name:creds.cookieName,value:creds.cookieValue,url:base,httpOnly:true,sameSite:'Strict'}]);return ctx;}
   const owner=await auth(c.author),clerk=await auth(c.clerk);
   try{
    const p=await owner.newPage(),read=await clerk.newPage();let writes=0,external=0;
    for(const page of [p,read])page.on('request',req=>{if(req.method()==='POST')writes++;if(!req.url().startsWith(base+'/'))external++;});
    async function inspect(page,link,fmt,row,fname,key){
     assert.equal(await link.count(),1);
     const event=page.waitForEvent('download');
     if(key){await keyboardFocus(page,link);await page.keyboard.press('Enter');}else await activate(link,touch);
     const dl=await event;assert.equal(dl.suggestedFilename(),fname);
     const bytes=await readFile(await dl.path());await dl.delete();
     if(fmt==='docx')assert.equal(bytes.subarray(0,2).toString(),'PK');else assert.equal(bytes.subarray(0,5).toString(),'%PDF-');
     const parsed=spawnSync(process.env.TEST_PYTHON||'python',['tests/wide_table_export_artifact.py',fmt,String(row.cols),String(row.count)],{input:bytes});
     assert.equal(parsed.status,0,'Artifact check '+fmt+' '+row.cols+' columns: '+parsed.stderr.toString().slice(-1500));
     const data=JSON.parse(parsed.stdout.toString('utf8'));metrics.push({fmt,...data});downloads++;
    }
    for(const row of c.rows){
     await open(p,row.detail);if(enlarged)await p.evaluate(()=>document.documentElement.style.setProperty('font-size','200%','important'));
     const section=p.locator('#ausgaben'),jump=p.getByRole('link',{name:'Ausgaben',exact:true});await activate(jump,touch);
     await p.waitForURL(u=>u.hash==='#ausgaben');assert(await section.evaluate(e=>e.matches(':target')));
     for(const fmt of ['pdf','docx']){
      const link=section.locator('a[href="'+row.exports[fmt]+'"]');
      await inspect(p,link,fmt,row,'vorlage-'+row.templateId+'-v1.'+fmt,fmt==='pdf'&&row.cols===8);
     }
     await open(read,row.meeting);if(enlarged)await read.evaluate(()=>document.documentElement.style.setProperty('font-size','200%','important'));
     const link=read.locator('#einladungen .meeting-invitation a[href="'+row.packet+'"]');
     await inspect(read,link,'packet',row,'sitzung-'+row.meetingId+'-r1.pdf',row.cols===8);
    }
    assert.equal(writes,0);assert.equal(external,0);
   }finally{await owner.close();await clerk.close();}
  }
  assert.equal(downloads,27);assert((await(await fetch(base+'/__fixture__/state/')).json()).unchanged);
  console.log('Wide table export browser: 27 actual downloads; 9 PDF, 9 DOCX, 9 personal meeting packets; exact cell identity/order, ordinal, repeated headers, long tokens, original DOCX tables, archive unchanged, no dispatch.');
  console.log('Wide table document artifact counts: '+JSON.stringify(metrics.slice(0,9)));
 }finally{if(browser)await browser.close();server.kill();}
})().catch(err=>{console.error(err.stack||err.message);if(logs) console.error(logs.slice(-3000));process.exitCode=1;});
