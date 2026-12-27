// Run against the local dist build. All network requests are intercepted.
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const path = require('node:path');
const {randomUUID} = require('node:crypto');

async function run(browser,width) {
  const origin='https://staff.invalid';
  const page=await browser.newPage({viewport:{width,height:850},serviceWorkers:'block'});
  page.setDefaultTimeout(6000);
  const calls=[];
  const receipt={receipt_number:'RCP-20261224-0001',payment_method:'CASH',amount:500};
  await page.route('**/*',route=>{
    const req=route.request(), url=new URL(req.url()), p=url.pathname;
    if(url.origin!==origin) return route.abort();
    if(!p.startsWith('/api/')) return route.fulfill({path:path.resolve('dist',p.startsWith('/assets/')?p.slice(1):'index.html')});
    const send=json=>route.fulfill({json});

    calls.push(p);
    if(p.endsWith('/auth/me')) return send({id:'clerk',role:'BILLING_CLERK',full_name:'Test Clerk',hospital_id:'test'});
    if(p.endsWith('/receipts')) return send({items:[receipt], total:1});
    if(p.endsWith('/bills')) return send({items:[], total:0,page_size:20});
    if(p.endsWith('/summary')) return send({active_ipd_bills:2,total_collected:500,total_pending:0});
    if(p.endsWith('/eod-summary')) return send({net_collections:500,received:500,refunds:0,modes:[]});
    return send([]);
  });
  await page.goto(origin);
  await page.getByText(receipt.receipt_number).waitFor();
  assert.equal(await page.getByText('Hospital overview').count(),0);
  assert.equal(await page.locator('a[href="/finance-dashboard"]').count(),0);
  assert.equal(await page.getByText('Collect payment').getAttribute('href'),'/billing?status=OUTSTANDING');
  await page.getByText('Find receipt').click();
  await page.getByRole('button',{name:'Export Receipts CSV'}).waitFor();
  assert(!calls.some(p=>p.includes('/analytics/')));
  console.log('Cashier passed at '+width+'px');
  await page.close();
}
(async()=>{
  const browser=await chromium.launch({channel:'chrome'});
  try {for(const width of [768,1440]) await run(browser,width);}
  finally {await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1});
