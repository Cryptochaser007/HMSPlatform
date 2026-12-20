// Run from frontend after npm run build. Every request is intercepted.
const { chromium } = require('playwright');
const assert = require('node:assert/strict');
const path = require('node:path');
const { randomUUID } = require('node:crypto');
const origin = 'https://signup.invalid';
const general = 'General Medicine (Internal Medicine)';
const opd = 'Outpatient Department (OPD)';
const cardiology = 'Cardiology & Cardiothoracic/Vascular Surgery (CTVS)';

async function run(browser, width) {
  const page = await browser.newPage({viewport:{width,height:800},serviceWorkers:'block'});
  page.setDefaultTimeout(5000);
  const errors = [], requests = [];
  const mobile = width < 500;
  let loggedIn = false, attempts = 0;
  page.on('pageerror', e => errors.push(e.message));
  await page.route('**/*', async route => {
    const req=route.request(), url=new URL(req.url());
    if (url.origin !== origin) return route.abort();
    if (!url.pathname.startsWith('/api/')) return route.fulfill({
      path:path.resolve('dist',url.pathname.startsWith('/assets/')?url.pathname.slice(1):'index.html'),
    });
    const send=(json,status=200)=>route.fulfill({json,status});
    if(url.pathname.endsWith('/department-catalog')){
      if(mobile && attempts++===0)return send({},503);
      return send({'Core & General Clinical Departments':[general,opd],'Specialties':[cardiology]});
    }
    if(url.pathname.endsWith('/tenants/register')){
      requests.push(req.postDataJSON());
      if(!mobile && requests.length===1)return send({},409);
      return send({},201);
    }
    if(url.pathname.endsWith('/auth/login')){
      loggedIn=!mobile && req.postDataJSON().portal==='hospital-admin';
      return send({},loggedIn?200:401);
    }
    if(url.pathname.endsWith('/auth/me'))return loggedIn
      ?send({id:'admin',hospital_id:'test',full_name:'Test Admin',role:'HOSPITAL_ADMIN',is_active:true}):send({},401);
    if(url.pathname.endsWith('/wards/setup'))return send({status:'pending'});
    return send({items:[],total:0,integration_enabled:false});
  });
  const button=name=>page.getByRole('button',{name,exact:true});
  const next=()=>button('Continue').click();
  const layout=async()=>{
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    if(process.env.HMS_SCREEN_DIR)await page.screenshot({
      path:path.join(process.env.HMS_SCREEN_DIR,width+'-'+(await page.locator('h1').innerText())+'.png'),
    });
  };
  await page.goto(origin+'/login');
  await page.getByRole('link',{name:'Register Hospital'}).click();
  await page.getByLabel('Hospital or clinic name').fill(mobile?'आरोग्य':'Test Clinic & Hospital');
  await next();
  await page.getByRole('alert').waitFor();
  await page.getByRole('radio',{name:mobile?/No, external/:/Yes, in-house/}).check();
  await layout();
  await next();
  if(mobile)await button('Retry').click();
  await page.getByLabel(opd).check();
  await next();
  await page.getByRole('alert').waitFor();
  await button('Clear all').click();
  await page.getByLabel('Search departments').fill('cardio');
  await button('Select matches').click();
  await page.getByLabel('Search departments').clear();
  await page.getByLabel(general).check();
  await button('Remove '+cardiology).click();
  await layout();
  await next();
  await page.getByLabel('Administrator name').fill('Synthetic Admin');
  await page.getByLabel('Work email').fill('test@example.org');
  for (const weak of ['Abcdefg1!', 'abcdefghi1!', 'ABCDEFGHI1!', 'Abcdefghi!', 'Abcdefgh 1', 'Aa1!'+'a'.repeat(69)]) {
    await page.getByLabel('Password',{exact:true}).fill(weak);
    await page.getByLabel('Confirm password',{exact:true}).fill(weak);
    await button('Create workspace').click();
    await page.getByText(/Check the password requirements/).waitFor();
    assert.equal(requests.length,0);
  }
  const password=randomUUID().slice(0,6)+'Aa1!';
  await page.getByLabel('Password',{exact:true}).fill(password);
  await page.getByLabel('Confirm password',{exact:true}).fill(randomUUID());
  await button('Show password').click();
  await button('Hide password').click();
  await button('Create workspace').click();
  await page.getByText(/passwords do not match/).waitFor();
  assert.equal(requests.length,0);
  await page.getByLabel('Confirm password',{exact:true}).fill(password);
  await button('Edit Facility').click();
  await next();
  await button('Remove '+general).waitFor();
  await next();
  await layout();
  await button('Create workspace').click();
  if(!mobile){
    await page.getByText(/already registered/).waitFor();
    await page.getByLabel('Work email').fill('other@example.org');
    await button('Create workspace').click();
    await page.waitForURL(origin+'/');
    assert(loggedIn);
  }else{
    await page.waitForURL(origin+'/login/hospital-admin');
    await page.getByText(/Hospital registered/).waitFor();
  }
  assert.equal(requests.length,mobile?1:2);
  const last=requests.at(-1);
  assert.equal(requests[0].slug,last.slug);
  assert.match(last.slug,/^[a-z0-9]+(-[a-z0-9]+)*$/);
  assert.equal(last.has_inhouse_pharmacy,!mobile);
  assert.deepEqual(last.departments,[general]);
  assert.equal(last.admin_password,password);
  assert.deepEqual(errors,[]);
  console.log('Passed onboarding at '+width+'px');
  await page.close();
}
(async()=>{
  const browser=await chromium.launch({channel:'chrome'});
  try {for(const width of [360,820,1440])await run(browser,width);}
  finally {await browser.close();}
})().catch(error=>{console.error(error.message.slice(0,500));process.exitCode=1;});
