const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const path = require('node:path');

async function run(browser,width) {
  const origin='https://billing.invalid';
  const page=await browser.newPage({viewport:{width,height:850},serviceWorkers:'block'});
  page.setDefaultTimeout(5000);
  const errors=[], calls=[], refunds=[];
  page.on('pageerror',e=>errors.push(e.message));
  const bill={id:'one',uhid:'UHID-1',patient_name:'Synthetic Test',bill_number:'INV-1',
    created_at:'2026-12-23T15:00:00Z',bill_type:'OPD',payment_status:'PARTIAL',
    total_amount:800,balance_due:400,subtotal:800,discount_amount:0,tax_amount:0,paid_amount:400,visit_at:'2026-12-23T15:00:00Z',visit_doctor:'Synthetic Doctor',
    items:[{id:'test',description:'OPD_CONSULT',quantity:1,unit_price:800,tax_percent:0,total:800}]};
  const ledger={bill,context:{doctor:'Synthetic Doctor',hospital:'Demo Hospital'},payers:[
    {payer:'SELF_PAY',balance_due:100,allocated:200,paid:100,share_bps:2500},
    {payer:'INSURANCE_TPA',balance_due:300,allocated:600,paid:300,share_bps:7500}],
    payments:[
      {id:'p1',payer:'SELF_PAY',receipt_number:'RCP-1',payment_date:'2026-12-23T18:31:00Z',payment_method:'CASH',amount:200},
      {id:'p2',payer:'INSURANCE_TPA',receipt_number:'RCP-2',payment_date:'2026-12-23T18:35:00Z',payment_method:'NEFT',amount:300}],
    refunds:[{id:'r',payment_id:'p1',credit_note_number:'CN-1',refunded_at:'2026-12-23T18:33:00Z',amount:100,credit_amount:0,refund_method:'CASH'}]};
  await page.route('**/*',route=>{
    const req=route.request(),url=new URL(req.url()),p=url.pathname;
    if(url.origin!==origin) return route.abort();
    if(!p.startsWith('/api/'))return route.fulfill({path:path.resolve('dist',p.startsWith('/assets/')?p.slice(1):'index.html')});
    calls.push(url);
    if(req.method()==='POST' && p.endsWith('/bills/one/refund')) {
      const body=req.postDataJSON();
      refunds.push(body);
      ledger.refunds.push({id:'r2',payment_id:body.payment_id,amount:body.amount,credit_amount:body.amount,
        refund_method:body.refund_method,credit_note_number:'CN-2',refunded_at:'2026-12-23T18:40:00Z'});
      return route.fulfill({status:201,json:ledger.refunds[1]});
    }
    if(req.method()!=='GET')errors.push(p);
    const send=json=>route.fulfill({json});
    if(p.endsWith('/auth/me'))return send({id:'admin',hospital_id:'demo',role:'HOSPITAL_ADMIN',is_active:true,full_name:'Test'});
    if(p.endsWith('/invoice-doctors'))return send([{id:'d1',full_name:'Doctor One'}]);
    if(p.endsWith('/bills'))return send({items:[bill,{...bill,id:'two',bill_number:'INV-2'}],total:2,page_size:20});
    if(p.endsWith('/ledger'))return send(ledger);
    return send({});
  });
  await page.goto(origin+'/billing');
  const button=name=>page.getByRole('button',{name,exact:true});
  const filtered=page.waitForResponse(r=>r.url().includes('/bills?')&&r.url().includes('doctor_id=d1'));
  await page.getByLabel('Consulting doctor').selectOption('d1');
  await filtered;
  await button('Export Invoices CSV').click();
  await page.keyboard.press('/');
  assert.equal(await page.evaluate(()=>document.activeElement.type),'search');
  const rows=page.locator('[data-invoice]');
  await rows.first().focus();
  await page.keyboard.press('ArrowDown');
  assert.ok(await rows.last().evaluate(e=>document.activeElement===e));
  await page.keyboard.press('ArrowUp');
  await page.keyboard.press('Enter');
  const modal=page.getByRole('dialog',{name:'Invoice details'});
  await modal.locator('h2').waitFor();
  assert.ok(await modal.evaluate(e=>e.matches(':modal')));
  assert.equal(await modal.getByRole('progressbar').getAttribute('value'),'50');
  assert.equal(await modal.getByText(/Synthetic Doctor/).count(),1);
  assert.match(await modal.innerText(),/OPD consultation/);
  assert.ok(await modal.evaluate(e=>e.scrollWidth<=e.clientWidth+1 && e.querySelector('.invoice-scroll').scrollWidth<=e.clientWidth+1));
  await modal.getByRole('button',{name:'Choose payer'}).click();
  assert.doesNotMatch(await modal.innerText(),/NaN/);
  assert.ok(await page.locator('select[name=payer]').evaluate(e=>document.activeElement===e));
  const full=page.getByRole('button',{name:/Pay full/});
  await full.click();
  const amount=page.locator('input[name=amount]');
  assert.equal(await amount.inputValue(),'100.00');
  await page.locator('select[name=payer]').selectOption('INSURANCE_TPA');
  assert.equal(await amount.inputValue(),'');
  await full.click();
  assert.equal(await amount.inputValue(),'300.00');
  const history=page.getByRole('list',{name:'Payment history'});
  assert.match(await history.innerText(),/RCP-2[\s\S]*RCP-1[\s\S]*CN-1[\s\S]*RCP-1/);
  assert.match(await history.locator('time').first().innerText(),/24 Dec 2026.*IST/);
  await button('Refund').click();
  const save=button('Record refund');
  await amount.fill('101');
  assert.ok(await save.isDisabled());
  await amount.fill('100');
  assert.ok(await save.isEnabled());
  await page.locator('select[name=payment]').selectOption('p2');
  assert.equal(await amount.inputValue(),'');
  await amount.fill('300');
  assert.ok(await save.isEnabled());
  assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));
  assert.equal(refunds.length,0);
  await page.locator('input[name=reason]').fill('Synthetic return');
  await page.locator('select[name=method]').selectOption('NEFT');
  await save.click();
  await history.getByText(/CN-2/).waitFor();
  assert.equal(refunds.length,1);
  assert.equal(refunds[0].payment_id,'p2');
  assert.equal(refunds[0].refund_method,'NEFT');
  assert.equal(Number(refunds[0].amount),300);
  assert.equal(refunds[0].issue_credit,true);
  assert.match(await history.locator('li').first().innerText(),/RCP-2/);
  await page.keyboard.press('Escape');
  await modal.waitFor({state:'hidden'});
  assert.equal(await history.count(),0);
  await page.locator('article').first().getByText('Record payment').click();
  await page.locator('input[name=amount]:focus').waitFor();
  assert.equal(await amount.inputValue(),'');
  await button('Close invoice').click();
  await modal.waitFor({state:'hidden'});
  assert.equal(await page.evaluate(()=>document.activeElement.textContent),'Record payment');
  assert.ok(calls.some(u=>u.pathname.endsWith('/export/csv')&&u.searchParams.get('doctor_id')==='d1'));
  assert.deepEqual(errors,[]);
  await page.close();
  console.log('Billing PASS',width);
}
(async()=>{
  const browser=await chromium.launch({channel:'chrome',headless:true});
  try{for(const width of [390,1440])await run(browser,width);}
  finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
