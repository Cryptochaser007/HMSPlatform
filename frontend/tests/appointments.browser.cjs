// Local production bundle with network interception and synthetic data only.
const { chromium } = require('playwright');
const path = require('node:path');
const assert = require('node:assert/strict');

async function check(browser, width) {
  const page = await browser.newPage({viewport:{width,height:850},serviceWorkers:'block'});
  page.setDefaultTimeout(6000);
  const origin='https://clinic.invalid';
  const doctors=['one','two'].map(id=>({id,doctor_name:id,department_id:'dept',department:'Test',unit_price:500,gst_percentage:0}));
  let fails=true, cancelled=false;
  const visit={id:'test',patient_id:'p',preferred_date:'2030-01-01',patient_name:'Synthetic',status:'BOOKED',
    payment_status:'PARTIAL',balance_due:100,visit_type:'FOLLOW_UP',uhid:'TEST',doctor_name:'one',department:'Test'};
  await page.route('**/*',async route=>{
    const req=route.request(),url=new URL(req.url()),p=url.pathname;
    if(url.origin!==origin)return route.abort();
    if(!p.startsWith('/api/'))return route.fulfill({path:path.resolve('dist',p.startsWith('/assets/')?p.slice(1):'index.html')});
    const send=json=>route.fulfill({json});
    if(p.endsWith('/auth/me'))return send({role:'HOSPITAL_ADMIN',hospital_id:'demo',id:'admin',full_name:'Admin'});
    if(p.endsWith('/abdm/status'))return send({integration_enabled:false});
    if(p.endsWith('/eligible-doctors'))return send(doctors);
    if(p.endsWith('/registration'))return send({id:'p',first_name:'Synthetic',last_name:'Patient',uhid:'TEST'});
    if(p.endsWith('/filters'))return send({options:[]});
    if(p.endsWith('/referrers'))return send({internal:[],external:[]});
    if(p.endsWith('/slots'))return send({slots:[{status:'AVAILABLE',remaining_capacity:1,start_time:'2030-01-01T08:00:00Z',end_time:'2030-01-01T08:15:00Z'}]});
    if(p.endsWith('/follow-up')){
      if(fails){fails=false;return route.fulfill({status:503,json:{detail:'Unavailable'}});}
      const free=url.searchParams.get('doctor_id')==='two';
      if(!free)await new Promise(resolve=>setTimeout(resolve,750));
      return send({eligible:true,free,expires_on:'2030-01-02',preview_key:'a'.repeat(64),tariff:{unit_price:100,gst_percentage:0}});
    }
    if(p.endsWith('/test/cancel')){cancelled=req.postDataJSON().reason==='PATIENT_REQUEST';return send(visit);}
    if(p.endsWith('/appointments/'))return send({items:[visit],counts:{BOOKED:51,COMPLETED:1}});
    return send({});
  });
  await page.goto(origin+'/appointments?patient=p');
  await page.getByText('Synthetic Patient',{exact:true}).first().waitFor();
  await page.getByLabel('Department *').selectOption('dept');
  const doctor=page.getByLabel('Doctor *');
  await doctor.selectOption('one');
  await page.getByText('1 available').first().click();
  const submit=page.locator('button[type=submit].clinical-primary');
  await page.getByText(/Eligibility unavailable/).waitFor();
  assert.ok(await submit.isDisabled());
  await page.getByText(/Eligibility unavailable/).click();
  assert.ok(await submit.isDisabled());
  await doctor.selectOption('two');
  await page.getByText('Free follow-up',{exact:true}).waitFor();
  await page.waitForTimeout(800);
  assert.equal(await page.getByText('Paid follow-up',{exact:true}).count(),0);
  await doctor.selectOption('one');
  await page.getByText('Paid follow-up',{exact:true}).waitFor();
  await page.getByText(/Fee \u20b9100/).waitFor();
  await page.goto(origin+'/appointments');
  await page.getByText(/Day total \u00b7 52/).waitFor();
  await page.getByText(/\u20b9100.00 due/).waitFor();
  await page.getByRole('button',{name:'Cancel',exact:true}).click();
  const confirm=page.getByRole('button',{name:'Confirm',exact:true});
  assert.ok(await confirm.isDisabled());
  await page.getByLabel(/Cancellation reason/).selectOption('PATIENT_REQUEST');
  await confirm.click();
  await page.getByText(/Appointment cancelled/).waitFor();
  assert.ok(cancelled);
  await page.close();
  console.log('PASS appointment quote, counts and cancellation',width);
}
(async()=>{
  const browser=await chromium.launch({channel:'chrome'});
  try{for(const width of [390,1440])await check(browser,width);}
  finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1});
