// Run against the local dist build. All network requests are intercepted.
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const path = require('node:path');
const {randomUUID} = require('node:crypto');

async function run(browser,width) {
  const origin='https://staff.invalid';
  const page=await browser.newPage({viewport:{width,height:850},serviceWorkers:'block'});
  page.setDefaultTimeout(6000);
  const writes=[];
  const rows=[{category:'FRONT_DESK',id:'existing',staff_code:'FD02',full_name:'Test Staff',has_account:false}];
  await page.route('**/*',route=>{
    const req=route.request(), url=new URL(req.url()), p=url.pathname;
    if(url.origin!==origin) return route.abort();
    if(!p.startsWith('/api/')) return route.fulfill({path:path.resolve('dist',p.startsWith('/assets/')?p.slice(1):'index.html')});
    const send=json=>route.fulfill({json});
    if(p.endsWith('/auth/me')) return send({id:'admin',role:'HOSPITAL_ADMIN',full_name:'Test Admin',hospital_id:'test'});
    if(p.endsWith('/wards/setup')) return send({status:'configured'});
    if(p.endsWith('/tenants/departments')) return send(['General Medicine (Internal Medicine)']);
    if(p.endsWith('/staff') && req.method()==='GET') return send(rows);
    if(p.endsWith('/staff') || p.endsWith('/staff/existing')){
      writes.push([req.method(),req.postDataJSON()]);
      return send({id:'existing'});
    }
    return send([]);
  });
  const button=name=>page.getByRole('button',{name,exact:true});
  await page.goto(origin+'/staff');
  await button('Add staff member').click();
  const form=page.locator('form').filter({has:page.locator('[name=staff_code]')});
  const category=form.locator('select').first();
  const password=form.locator('[name=password]');
  await password.fill('temporary');
  await category.selectOption('FRONT_DESK');
  assert.equal(await password.inputValue(),'');
  await category.selectOption('WARD_ATTENDANT');
  assert.equal(await password.count(),0);
  await category.selectOption('FRONT_DESK');
  await form.locator('[name=staff_code]').fill('FD01');
  await form.locator('[name=full_name]').fill('Test Reception');
  const toggle=page.getByLabel('Enable Front Desk login');
  await toggle.uncheck();
  assert.equal(await password.count(),0);
  await toggle.check();
  const fill=async()=>{
    await form.locator('[name=email]').fill('reception@example.org');
    await password.fill(randomUUID()+'Aa1!');
    await button('Save & create account').click();
    await page.getByText(/Front Desk account created/).waitFor();
  };
  await fill();
  assert.equal(writes[0][0],'POST');
  assert.equal(writes[0][1].category,'FRONT_DESK');
  await button('Edit').click();
  assert.equal(await password.count(),0);
  await toggle.check();
  await fill();
  assert.equal(writes[1][0],'PUT');
  assert.equal(writes[1][1].staff_code,'FD02');
  console.log('Front Desk passed at '+width+'px');
  await page.close();
}

(async()=>{
  const browser=await chromium.launch({channel:'chrome'});
  try {for(const width of [390,1440]) await run(browser,width);}
  finally {await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1});
