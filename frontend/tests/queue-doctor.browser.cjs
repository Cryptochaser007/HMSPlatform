// node tests/queue-doctor.browser.cjs <dist-directory> with Playwright and Chrome.
// Only built static files and synthetic API responses are served.
const assert = require('node:assert/strict');
const path = require('node:path');
const { chromium } = require('playwright');
const dist = path.resolve(process.argv[2] || 'dist');
const origin = 'https://queue-test.invalid';

async function run(browser, width, role) {
  const page = await browser.newPage({viewport:{width, height:900}, serviceWorkers:'block'});
  page.setDefaultTimeout(6000);
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  const visit = {
    id:'walk-in', patient_id:'synthetic', encounter_type:'OPD', priority:'NORMAL',
    token_number:51, doctor_id:'doctor-a', doctor_name:'Dr Synthetic One',
    patient_name:'Walk In',uhid:'UHID-51',department:'General Medicine', status:'CHECKED_IN'
  };
  const items = [
    visit,
    {...visit,id:'booked',token_number:52,status:'IN_PROGRESS',opd_wait_minutes:1,start_time:new Date(Date.now()-300000).toISOString(),doctor_id:'doctor-b',doctor_name:'Dr Synthetic Two'},
    {...visit,id:'legacy',token_number:53,status:'COMPLETED',doctor_id:'doctor-c',doctor_name:null}
  ];
  await page.route('**/*', route => {
    const req=route.request(), url=new URL(req.url());
    if(url.origin!==origin) return route.abort();
    if(!url.pathname.startsWith('/api/')){
      const file = url.pathname.startsWith('/assets/') ? url.pathname.slice(1) : 'index.html';
      return route.fulfill({path:path.join(dist,file)});
    }
    const key = url.pathname.replace(/^\/api\/v1/,'');
    if(req.method()==='POST' && key.endsWith('/resolve-token')){
      const payload=req.postDataJSON();
      if(payload.action!=='NO_SHOW'||payload.reason!=='NOT_PRESENT'||payload.token_number!==91) errors.push(key);
      return route.fulfill({json:{action:'NO_SHOW',status:'CANCELLED'}});
    }
    if(req.method()!=='GET'||key.includes('assignable-doctors')) errors.push(key);
    const respond=json=>route.fulfill({json});
    if(key==='/encounters/walk-in/opd-card.pdf') return route.fulfill({status:200,contentType:'application/pdf',body:'%PDF-1.4'});
    if(key==='/auth/me')return respond({id:role==='DOCTOR'?'doctor-b':'synthetic',hospital_id:'pilot',full_name:'Test Staff',role,is_active:true});
    if(key==='/abdm/status')return respond({integration_enabled:false});
    if(key==='/encounters/'){
      const scope=url.searchParams.get('waiting_scope');
      if(scope){
        const earlier=scope==='earlier';
        const second=url.searchParams.get('page')==='2';
        const row={...visit,patient_name:'Synthetic Tester',uhid:'UHID-TEST',token_number:earlier?(second?91:90):51,
          check_in_time:earlier?'2026-12-21T03:00:00Z':new Date().toISOString(),opd_wait_minutes:earlier?7318:3};
        return respond({items:[row],total:earlier?6:1});
      }
      return respond({items,total:items.length});
    }
    if(key==='/patients/')return respond({items:[],total:0});
    if(key==='/appointments/')return respond({has_more:false,items:[{
      encounter_id:'booked',doctor_id:'prior',doctor_name:'Dr Previous Assignment',patient_name:'Test Patient',
      status:'IN_PROGRESS',visit_type:'FOLLOW_UP',payment_status:'PAID',
      slot_start:'2026-12-16T04:30:00Z',slot_end:'2026-12-16T04:45:00Z'
    }]});
    return respond({});
  });
  const table=page.getByRole('table',{name:'OPD encounters'});
  const cell=token=>table.getByRole('row').filter({has:page.getByRole('button',{name:'Inspect token '+token})})
    .locator('[data-label="Assigned doctor / Department"]');
  await page.goto(origin+'/queue');
  for(const refresh of [false,true]){
    if(refresh)await page.reload();
    assert.match(await cell(51).innerText(),/Dr Synthetic One\s+General Medicine/);
    assert.match(await cell(52).innerText(),/Dr Synthetic Two[\s\S]*follow up · paid/);
    assert.match(await table.innerText(),/Walk In[\s\S]*UHID-51/);
    assert.match(await table.innerText(),/Waited 1 min[\s\S]*Consulting for 5 min/);
    assert.equal(await table.getByText('Resume consultation').count(),role==='DOCTOR'?1:0);
    assert.equal(await table.getByText('Consult',{exact:true}).count(),0);
    const action = {NURSE:'Review vitals',FRONT_DESK:'View status',HOSPITAL_ADMIN:'View visit'}[role];
    if(action) assert.equal(await table.getByText(action,{exact:true}).count(),2);
    const prints = table.getByRole('button',{name:'Print OPD card'});
    assert.equal(await prints.count(),role==='NURSE'?0:role==='DOCTOR'?1:2);
    if(role==='FRONT_DESK'){
      await table.getByLabel('OPD card paper size').first().selectOption('A5');
      const response = page.waitForRequest(r=>r.url().endsWith('/encounters/walk-in/opd-card.pdf?page_size=A5'));
      await prints.first().click();
      assert.equal((await response).method(),'GET');
    }
    await page.getByLabel('Filter doctor').selectOption('doctor-b');
    assert.equal(await cell(51).count(),0);
    await page.getByText('Reset filters').click();
    assert.equal(await cell(53).count(),0);
    await page.getByRole('button',{name:'1 Completed'}).click();
    assert.match(await cell(53).innerText(),/Doctor name unavailable/);
    assert.doesNotMatch(await table.innerText(),/Previous Assignment|doctor-c/);
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));
    await page.getByText('Reset filters').click();
    await page.getByRole('button',{name:'Refresh',exact:true}).click();
    if(width<500) assert.ok(await cell(51).evaluate(el=>el.scrollWidth<=el.clientWidth+1));
  }
  if(role==='HOSPITAL_ADMIN'){
    await page.goto(origin+'/');
    await page.getByText('Longest wait · 3 min').waitFor();
    const panel=page.locator('details').filter({hasText:'Earlier OPD check-ins'});
    await panel.locator('summary').click();
    await panel.getByText(/#90/).waitFor();
    await panel.getByRole('button',{name:'Next'}).click();
    await panel.getByText(/#91/).waitFor();
    await panel.getByLabel('Check-in action').selectOption('NO_SHOW');
    const confirm=panel.getByRole('button',{name:/Confirm/});
    if(await confirm.isEnabled()) errors.push('Missing reason allowed');
    await panel.getByLabel('Reason').selectOption('NOT_PRESENT');
    await confirm.click();
    await page.getByText('No-show recorded.').waitFor();
    assert.doesNotMatch(await page.locator('body').innerText(),/7318/);
  }
  assert.deepEqual(errors,[]);
  await page.close();
  console.log(role, width, 'walk-in, appointment, unavailable doctor and refresh passed');
}

(async()=>{
  const browser=await chromium.launch({channel:'chrome',headless:true});
  try {
    await run(browser,1366,'HOSPITAL_ADMIN');
    await run(browser,390,'NURSE');
    await run(browser,1366,'DOCTOR');
    await run(browser,1366,'FRONT_DESK');
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
