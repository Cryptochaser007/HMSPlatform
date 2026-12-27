// Run against the local dist build. All network requests are intercepted.
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const path = require('node:path');


async function run(browser,width) {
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
    if(p.endsWith('/staff'))return send([{id:'desk',category:'FRONT_DESK',full_name:'Test Desk',has_account:true,is_active:true,...flags}]);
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
  await button('Manage login').click();
  const collect=page.locator('[name=collect]');
  assert.equal(await collect.isChecked(),false);
  await collect.check();
  await button('Save cashier permissions').click();
  await page.getByText(/Cashier permissions saved/).waitFor();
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
