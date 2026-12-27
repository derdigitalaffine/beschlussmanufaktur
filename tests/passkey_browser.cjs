const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const server=spawn(process.env.TEST_PYTHON||'python',['tests/passkey_fixture.py'],{stdio:['ignore','pipe','pipe']});
let logs='';server.stderr.on('data',d=>{logs+=d;});
// Guest contrast is checked in the actual server-rendered sign-in page, not a CSS fixture.
function contrast(a,b){
 const light=rgb=>rgb.match(/\d+(?:\.\d+)?/g).slice(0,3).map(Number).map(v=>v/255).map(v=>v<=.04045?v/12.92:((v+.055)/1.055)**2.4).reduce((sum,v,i)=>sum+v*[.2126,.7152,.0722][i],0);
 const [lo,hi]=[light(a),light(b)].sort((x,y)=>x-y);return (hi+.05)/(lo+.05);
}
async function guestContrast(browser){
 const context=await browser.newContext({viewport:{width:390,height:844},isMobile:false,hasTouch:true});
 const page=await context.newPage();
 try {
  for(const [width,large] of [[390,false],[320,true],[1280,false]]){
   await page.setViewportSize({width,height:844});
   await page.goto('http://localhost:8766/anmelden/');
   if(large)await page.evaluate(()=>{document.documentElement.style.fontSize='200%'});
   await page.locator('.bm-auth-progress-step:not(.bm-auth-progress-current)').waitFor();
   const colors=await page.evaluate(()=>{
    const step=document.querySelector('.bm-auth-progress-step:not(.bm-auth-progress-current)');
    const progress=document.querySelector('.bm-auth-progress');
    const card=document.querySelector('.bm-auth-card');
    const help=document.querySelector('.bm-auth-footlinks .help');
    const field=document.querySelector('[name=email]');
    const css=node=>getComputedStyle(node);
    return {step:css(step).color,progress:css(progress).backgroundColor,help:css(help).color,card:css(card).backgroundColor,
            edge:css(field).borderTopColor,field:css(field).backgroundColor,viewport:document.documentElement.clientWidth,scroll:document.documentElement.scrollWidth};
   });
   assert(contrast(colors.step,colors.progress)>=4.5, 'Inactive step must remain legible at '+width+'px');
   assert(contrast(colors.help,colors.card)>=4.5, 'Account help must remain legible at '+width+'px');
   assert(contrast(colors.edge,colors.field)>=3, 'Visible field edge at '+width+'px');
   assert(contrast(colors.edge,colors.card)>=3, 'Visible edge against card at '+width+'px');
   assert(colors.scroll<=colors.viewport+1, 'Sign-in horizontal overflow at '+width+'px: '+JSON.stringify(colors));
   let focused=false;
   for(let i=0;i<20;i++){
    await page.keyboard.press('Tab');
    if(await page.evaluate(()=>document.activeElement?.name==='email')){focused=true;break;}
   }
   assert(focused, 'Email control must be reachable by keyboard');
   const focus=await page.locator('[name=email]').evaluate(el=>{const s=getComputedStyle(el);return {color:s.outlineColor,width:s.outlineWidth,style:s.outlineStyle,matches:el.matches(':focus-visible')}});
   assert(focus.matches&&focus.style!=='none'&&parseFloat(focus.width)>=2,'Visible keyboard focus');
   assert(contrast(focus.color,colors.card)>=3,'Keyboard focus contrast at '+width+'px');
  }
  await page.emulateMedia({forcedColors:'active'});
  await page.setViewportSize({width:320,height:844});
  await page.goto('http://localhost:8766/anmelden/');
  await page.evaluate(()=>{document.documentElement.style.fontSize='200%'});
  let forcedFocused=false;
  for(let i=0;i<20;i++){
   await page.keyboard.press('Tab');
   if(await page.evaluate(()=>document.activeElement?.name==='email')){forcedFocused=true;break;}
  }
  assert(forcedFocused,'Email remains keyboard reachable in forced colors');
  const forced=await page.locator('[name=email]').evaluate(el=>({active:matchMedia('(forced-colors: active)').matches,style:getComputedStyle(el).outlineStyle,width:getComputedStyle(el).outlineWidth}));
  assert(forced.active&&forced.style!=='none'&&parseFloat(forced.width)>=2,'Focus outline remains in forced colors');
  console.log('Guest sign-in: actual contrast, keyboard focus, 390/320 (200%)/1280px reflow and forced colors passed.');
 }finally{await context.close()}
}
(async()=>{
 let browser;
 try {
  await new Promise((resolve,reject)=>{const timer=setTimeout(()=>reject(new Error('Fixture startup: '+logs)),20000);server.stdout.on('data',d=>{if(String(d).includes('READY')){clearTimeout(timer);resolve();}});server.on('exit',code=>reject(new Error('Fixture exit '+code+': '+logs)));});
  browser=await chromium.launch();await guestContrast(browser);const context=await browser.newContext();const page=await context.newPage();
  const cdp=await context.newCDPSession(page);await cdp.send('WebAuthn.enable');await cdp.send('WebAuthn.addVirtualAuthenticator',{options:{protocol:'ctap2',transport:'internal',hasResidentKey:true,hasUserVerification:true,isUserVerified:true,automaticPresenceSimulation:true}});
  await page.goto('http://localhost:8766/anmelden/');await page.locator('[name=email]').fill('browser@example.invalid');await page.locator('[name=password]').fill('Browser-test-password-2026');await page.locator('button[type=submit]').click();
  const {code}=await (await context.request.get('http://localhost:8766/fixture-code/')).json();await page.locator('[name=code]').fill(code);await page.locator('button[type=submit]').click();await page.waitForURL('http://localhost:8766/');
  await page.goto('http://localhost:8766/sicherheit/passkeys/');await page.locator('[name=password]').fill('Browser-test-password-2026');await page.locator('[data-passkey=register]').click();await page.waitForFunction(()=>document.getElementById('passkey-recovery').textContent.length>100,{},{timeout:15000});
  assert.equal((await page.locator('#passkey-recovery').textContent()).trim().split('\n').length,10);
  await page.locator('form[action="/abmelden/"] button').click();await page.waitForURL('**/anmelden/');await page.locator('[data-passkey=login]').click();await page.waitForURL('http://localhost:8766/',{timeout:15000});
  await page.goto('http://localhost:8766/sicherheit/passkeys/');assert.equal(await page.locator('[data-passkey-remove]').count(),1);
  console.log('Real WebAuthn registration and passwordless authentication passed with UV and resident key.');
 } finally {if(browser) await browser.close();server.kill();}
})().catch(error=>{console.error(error,logs);process.exitCode=1;});
