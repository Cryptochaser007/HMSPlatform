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
  const department=form.locator('[name=department]');
  await page.locator('summary').filter({hasText:'Appointment eligibility'}).waitFor();
  assert.equal(await department.evaluate(e=>e.tagName),'SELECT');
  for(const [role,assignment] of Object.entries({
    BILLING_CLERK:'Billing',NURSE:'',PHARMACIST:'Pharmacy',RADIOLOGIST:'Radiology',
    LAB_TECHNICIAN:'Laboratory',HOUSEKEEPING:'Housekeeping',WARD_ATTENDANT:'',OTHER:'',FRONT_DESK:'Reception'
  })){
    await category.selectOption(role);
    assert.equal(await department.inputValue(),assignment);
    assert.equal(await department.evaluate(e=>e.required),['NURSE','WARD_ATTENDANT'].includes(role));
    assert.equal(await page.locator('summary').filter({hasText:'Appointment eligibility'}).count(),0);
    const choices=form.locator('#staff-unit-choice');
    if(role==='FRONT_DESK'){
      assert.deepEqual(await choices.locator('option').allTextContents(),['Unassigned','Reception','Registration','Appointments','Custom assignment']);
      await choices.selectOption('Appointments');
      assert.equal(await department.inputValue(),'Appointments');
    }
    await choices.selectOption('__custom');
    await department.fill('Custom unit');
  }
  await category.selectOption('DOCTOR');
  assert.equal(await department.inputValue(),'');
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
  assert.equal(writes[0][1].department,'Reception');
  assert.equal(writes[1][1].department,null);
  rows.push({category:'BILLING_CLERK',id:'cashier',staff_code:'BC01',full_name:'Test Cashier',
    email:'clerk@example.org',department:'General Medicine (Internal Medicine)',has_account:true,is_active:true});
  await page.reload();
  await page.getByText('Review assignment',{exact:true}).waitFor();
  await page.getByLabel('View category').selectOption('BILLING_CLERK');
  await page.getByLabel('Account status').selectOption('Active');
  await page.getByLabel('Department or unit').selectOption('General Medicine (Internal Medicine)');
  for(const term of ['BC01','CLERK@','cashier']){
    await page.getByLabel('Search staff').fill(term);
    assert.equal(await page.locator('tbody tr').count(),1);
  }
  await page.getByText('Never signed in').waitFor();
  await button('Edit').click();
  assert.equal(await department.inputValue(),'General Medicine (Internal Medicine)');
  const warning=page.getByText(/Review this clinical assignment/);
  await warning.waitFor();
  await form.locator('#staff-unit-choice').selectOption('Billing');
  assert.equal(await warning.count(),0);
  await page.getByText('Unsaved changes').waitFor();
  await form.locator('#staff-unit-choice').selectOption('__custom');
  await warning.waitFor();
  assert.equal(await page.getByText('Unsaved changes').count(),0);
  await button('Cancel').click();
  await page.getByLabel('Account status').selectOption('Inactive');
  assert.equal(await page.locator('tbody tr').count(),0);
  await button('Clear filters').click();
  assert.equal(await page.locator('tbody tr').count(),2);
  await button('View doctors and schedules').click();
  await page.locator('summary').filter({hasText:'Appointment eligibility'}).waitFor();
  console.log('Staff directory and Front Desk passed at '+width+'px');
  await page.close();
}

(async()=>{
  const browser=await chromium.launch({channel:'chrome'});
  try {for(const width of [390,1440]) await run(browser,width);}
  finally {await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1});
