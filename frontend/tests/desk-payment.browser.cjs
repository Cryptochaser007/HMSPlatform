// Run against the local dist build. All network requests are intercepted.
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const path = require('node:path');


async function run(browser,width) {
  let emailEnabled=false, emailUpdated=false;
  let archived=false;
  let active=true;
  const origin='https://staff.invalid';
  const page=await browser.newPage({viewport:{width,height:850},serviceWorkers:'block'});
  page.setDefaultTimeout(6000);
  let role='HOSPITAL_ADMIN',flags={desk_collect:false,desk_print:false},paid=false;
  page.on('dialog',d=>d.accept());
  await page.route('**/*',route=>{
    const req=route.request(), url=new URL(req.url()), p=url.pathname;
    if(url.origin!==origin) return route.abort();
    if(!p.startsWith('/api/')) return route.fulfill({path:path.resolve('dist',p.startsWith('/assets/')?p.slice(1):'index.html')});
    const send=json=>route.fulfill({json});

    if(p.endsWith('/auth/me'))return send({id:role,role,full_name:'Synthetic',hospital_id:'test'});
    if(p.endsWith('/staff'))return send([{id:'desk',category:'FRONT_DESK',full_name:'Test Desk',has_account:true,is_active:active,archived_at:archived?"2026-12-01":null,...flags}]);
    if(p.endsWith('/staff/desk/email')){
      const body=req.postDataJSON();
      assert.equal(body.email,'new@example.org');
      assert.ok(body.password);
      if(body.code){assert.equal(body.code,'321456');emailUpdated=true}
      return send({});
    }
    if(p.endsWith('/staff/desk/activity'))return send({items:[{label:'Signed in',actor:'Test Desk',at:'2026-12-01T00:00:00Z'}],more:false,email_enabled:emailEnabled});
    if(p.endsWith('/staff/desk/employment')){
      archived=req.postDataJSON().action==='archive';
      return send({});
    }
    if(p.endsWith('/staff/desk/account')){
      const body=req.postDataJSON();
      active=body.action==='reactivate';
      if(active) flags=body.cashier_review;
      return send({action:body.action});
    }
    if(p.endsWith('/staff/desk/cashier')){flags=req.postDataJSON();return send(flags)}
    if(p.endsWith('/cashier/access'))return send(flags);
    if(p.endsWith('/appointments/filters'))return send({options:[]});
    if(p.endsWith('/appointments/'))return send({items:[]});
    if(p.endsWith('/cashier/lookup'))return send([{id:'bill',number:'INV-test',patient:'Synthetic',issued:'2026-12-27',total:500,due:paid?0:500,status:paid?'PAID':'PENDING',receipts:[]}]);
    if(p.endsWith('/bill/pay')){
      const body=req.postDataJSON();
      assert.equal(body.amount,500);
      assert.equal(body.uhid,'TEST');
      assert.ok(body.payment_id);
      paid=true;
      return send({receipt_number:'RCP-test'});
    }
    return send([]);
  });
  const button=name=>page.getByRole('button',{name,exact:true});
  await page.goto(origin+'/staff');
  await button('Activity').click();
  await page.getByText('Signed in',{exact:true}).waitFor();
  await button('End all sessions').waitFor();
  assert.equal(await button('Change login email').count(),0);
  await button('Close').click();
  emailEnabled=true;
  await button('Activity').click();
  await button('Change login email').click();
  await page.getByLabel('New work email').fill('new@example.org');
  await page.getByLabel('Your administrator password').fill('synthetic');
  await button('Send verification code').click();
  await page.getByLabel('Verification code',{exact:true}).fill('321456');
  assert.equal(await page.getByLabel('Your administrator password').inputValue(),'');
  await page.getByLabel('Your administrator password').fill('synthetic');
  await button('Verify and change').click();
  await page.getByText(/Login email updated/).waitFor();
  assert.ok(emailUpdated);
  emailEnabled=false;
  await button('Manage login').click();
  const collect=page.locator('[name=collect]');
  assert.equal(await collect.isChecked(),false);
  await collect.check();
  await button('Save cashier permissions').click();
  await page.getByText(/Cashier permissions saved/).waitFor();
  assert.deepEqual(flags,{desk_collect:true,desk_print:false});
  await button('Manage login').click();
  const passwords=page.locator('dialog input[type=password]');
  assert.equal(await passwords.count(),0);
  await button('Reset password').click();
  await passwords.first().fill('TemporaryExample2!');
  await button('Cancel').click();
  await button('Reset password').click();
  assert.equal(await passwords.first().inputValue(),'');
  await page.keyboard.press('Escape');
  await button('Manage login').click();
  await button('Deactivate').click();
  await page.getByLabel('Deactivation reason').selectOption('Leave');
  await button('Confirm deactivation').click();
  await page.getByText(/Login deactivated/).waitFor();
  await button('Manage login').waitFor({state:'hidden'});
  await page.getByLabel('Account status').selectOption('Inactive');
  await button('Manage login').click();
  assert.equal(await collect.count(),0);
  await button('Close').click();
  await button('Archive').click();
  await page.getByLabel('Separation reason').selectOption('Retired');
  await button('Confirm archive').click();
  await page.getByText(/Employee archived/).waitFor();
  await page.getByLabel('Account status').selectOption('Archived');
  await button('Restore').waitFor();
  assert.equal(await button('Manage login').count(),0);
  await button('Activity').click();
  await page.getByText('Signed in',{exact:true}).waitFor();
  assert.equal(await button('End all sessions').count(),0);
  await button('Close').click();
  await button('Restore').click();
  await button('Confirm restoration').click();
  await page.getByText(/Employee restored/).waitFor();
  await page.getByLabel('Account status').selectOption('Inactive');
  await button('Manage login').click();
  await button('Review & reactivate').click();
  assert.equal(await collect.isChecked(),false);
  await button('Confirm reactivation').click();
  assert.equal(active,false);
  await page.getByLabel(/I reviewed access/).check();
  await collect.check();
  await button('Confirm reactivation').click();
  await page.getByText(/Login reactivated/).waitFor();
  assert.deepEqual(flags,{desk_collect:true,desk_print:false});
  role='FRONT_DESK';
  await page.goto(origin+'/appointments');
  await page.getByText('OPD cashier',{exact:true}).click();
  await page.getByLabel('Exact patient UHID').fill('TEST');
  await button('Find OPD invoices').click();
  await button('Record payment').waitFor();
  assert.equal(await button('Invoice PDF').count(),0);
  await button('Record payment').click();
  await page.getByText(/Payment recorded/).waitFor();
  assert.equal(paid,true);
  flags.desk_collect=false;
  await page.reload();
  await page.getByText('Book Appointment',{exact:true}).first().waitFor();
  assert.equal(await page.getByText('OPD cashier').count(),0);
  console.log('Desk permissions and collection passed',width);
  await page.close();
}
(async()=>{
  const browser=await chromium.launch({channel:'chrome'});
  try {for(const width of [390,1440]) await run(browser,width);}
  finally {await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1});
