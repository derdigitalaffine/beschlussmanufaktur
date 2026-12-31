/* Frontend integration against explicit transport fixtures. Backend contract is
   covered separately by core.test_offline on SQLite and PostgreSQL. */
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const server=spawn('python3',['-m','http.server','8765','--bind','127.0.0.1','--directory','backend'],{stdio:'ignore'});
const wait=ms=>new Promise(r=>setTimeout(r,ms));
(async()=>{
 let browser;
 try {
  for(let i=0;i<30;i++){try{if((await fetch('http://127.0.0.1:8765/static/offline.html')).ok)break;}catch{}await wait(100);}
  browser=await chromium.launch();const context=await browser.newContext({viewport:{width:390,height:900},hasTouch:true});const page=await context.newPage();const errors=[];page.on('pageerror',e=>errors.push(e.message));page.on('dialog',d=>d.accept());
  let changed=false,syncCount=0;
  const id={user_id:'user-a',context_id:'context-a',label:'Gemeinde · Schriftführung',csrf:'test-csrf',email:'clerk@example.org'};
  const prepared={schema:1,user_id:id.user_id,context_id:id.context_id,label:id.label,meeting_id:'meeting-a',expires_at:new Date(Date.now()+3600000).toISOString(),prepared_at:new Date().toISOString(),version:7,epoch:1,device:'device-a',writer:true,grant:'transport-fixture-only',meeting:{title:'Test-Sitzung',items:[{id:'item-a',position:1,title:'TOP eins',public:true,markdown:'SICHERE VORLAGE <script>window.hacked=true</script>'}]},roster:[{id:'person-a',name:'Person A',present:false,voting:true}],notes:{},personal_note:{markdown:'',version:0},queue:[],packet_url:null};
  await context.route('**/offline/identitaet/',r=>r.fulfill({contentType:'application/json',body:JSON.stringify(changed?{...id,context_id:'context-b'}:id)}));
  await context.route('**/offline/sitzungen/',r=>r.fulfill({contentType:'application/json',body:JSON.stringify({meetings:[{id:'meeting-a',title:'Test-Sitzung'}]})}));
  await context.route('**/offline/sitzungen/meeting-a/',r=>r.fulfill({contentType:'application/json',body:JSON.stringify(prepared)}));
  await context.route('**/offline/abgleich/',r=>{syncCount++;return r.fulfill({status:409,contentType:'application/json',body:JSON.stringify({error:'Zentralstand geändert; lokale Daten bleiben erhalten.'})});});
  await page.goto('http://127.0.0.1:8765/static/offline.html');await page.waitForFunction(()=>document.getElementById('meeting').options.length===1);
  // Real browser orientation and target dimensions. This is text enlargement
  // with synthetic transport fixtures, not a physical-device/AT acceptance.
  for(const width of [320,390]){
   await page.setViewportSize({width,height:900});
   await page.evaluate(()=>document.documentElement.style.setProperty('font-size','200%','important'));
   assert.equal(await page.locator('body').evaluate(node=>getComputedStyle(node).fontSize),'32px');
   const headings=await page.locator('#setup h3').allTextContents();
   assert.deepEqual(headings,['Online vorbereiten','Lokal entsperren']);
   assert(await page.locator('#delete').isHidden());
   const fit=await page.evaluate(()=>({page:document.documentElement.scrollWidth,viewport:document.documentElement.clientWidth}));
   assert(fit.page<=fit.viewport+1,`Offline setup overflows at ${width}px: ${JSON.stringify(fit)}`);
   for(const selector of ['#prepare button','#unlock','#lock','.offline-delete summary']){
    assert((await page.locator(selector).boundingBox()).height>=44,`Target too small: ${selector}`);
   }
   await page.locator('.offline-delete summary').focus();await page.keyboard.press('Enter');
   assert(await page.locator('#delete').isVisible());
   assert(await page.locator('#delete-all').isVisible());
   for(const selector of ['#delete','#delete-all']){
    assert((await page.locator(selector).boundingBox()).height>=44,`Target too small: ${selector}`);
   }
   const expanded=await page.evaluate(()=>({page:document.documentElement.scrollWidth,viewport:document.documentElement.clientWidth}));
   assert(expanded.page<=expanded.viewport+1,`Offline deletion area overflows at ${width}px: ${JSON.stringify(expanded)}`);
   await page.keyboard.press('Enter');assert(await page.locator('#delete').isHidden());
  }
  await page.evaluate(()=>document.documentElement.style.removeProperty('font-size'));
  await page.locator('#password').focus();await page.keyboard.press('Tab');
  assert.equal(await page.evaluate(()=>document.activeElement.id),'meeting');
  console.log('Offline setup: 320/390px at 200% root text, visible focus order, 44px targets and collapsed/expanded deletion area passed.');
  await page.fill('#password','Offline Passphrase ausreichend lang');await page.tap('#prepare button');await page.waitForFunction(()=>!document.getElementById('workspace').hidden);
  const records=await page.evaluate(()=>OfflineStore.list());assert.equal(records.length,1);assert(!JSON.stringify(records).includes('SICHERE VORLAGE'));assert(!JSON.stringify(records).includes('Test-Sitzung'));assert.equal(await page.evaluate(()=>window.hacked),undefined);
  await page.fill('#personal-note','MEINE GEHEIME NOTIZ');await page.click('#save-personal');await page.waitForFunction(()=>document.getElementById('status').textContent.includes('Notiz lokal'));
  await page.fill('#item-note','LOKALE PROTOKOLLNOTIZ');await page.click('#text button');await page.waitForFunction(()=>document.getElementById('queue').textContent.includes('LOKALE PROTOKOLLNOTIZ'));
  await context.setOffline(true);await page.reload();await page.waitForFunction(()=>document.getElementById('local').options.length===1);assert(await page.locator('#workspace').isHidden());
  await page.fill('#password','Offline Passphrase ausreichend lang');await page.tap('#unlock');await page.waitForFunction(()=>!document.getElementById('workspace').hidden);assert.equal(await page.inputValue('#personal-note'),'MEINE GEHEIME NOTIZ');assert((await page.textContent('#queue')).includes('LOKALE PROTOKOLLNOTIZ'));
  await context.setOffline(false);changed=true;await page.click('#sync');await page.waitForFunction(()=>document.getElementById('status').textContent.includes('Anderes Konto'));assert.equal(syncCount,0);
  changed=false;await page.click('#sync');await page.waitForFunction(()=>document.getElementById('status').textContent.includes('Zentralstand geändert'));assert.equal(syncCount,1);assert((await page.textContent('#queue')).includes('LOKALE PROTOKOLLNOTIZ'));
  await page.evaluate(()=>{window.realPut=OfflineStore.put;OfflineStore.put=async()=>{throw Error('quota');};});
  const exported=page.waitForEvent('download');await page.click('#export');const file=await exported;
  assert(require('node:fs').readFileSync(await file.path(),'utf8').includes('LOKALE PROTOKOLLNOTIZ'));
  await page.evaluate(()=>{OfflineStore.put=window.realPut;});
  await page.click('#lock');await page.waitForFunction(()=>document.getElementById('workspace').hidden);assert.equal(await page.inputValue('#personal-note'),'');
  const keys=await page.evaluate(()=>caches.keys());for(const key of keys){const urls=await page.evaluate(async k=>(await (await caches.open(k)).keys()).map(r=>r.url),key);assert(urls.every(url=>new URL(url).pathname.startsWith('/static/')));}
  assert.deepEqual(errors,[]);console.log('Browser: verschlüsselte Vorbereitung, Offline-Neuladen, Notizen, Kontext- und Versionskonflikt, sichere Textausgabe und reine Shell-Caches erfolgreich.');
 } finally {if(browser)await browser.close();server.kill();}
})().catch(error=>{console.error(error);process.exitCode=1;});
