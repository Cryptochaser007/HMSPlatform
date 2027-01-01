// Isolated synthetic counter journey. Intercept every request, including static files.
const assert = require('node:assert/strict');
const path = require('node:path');
const { chromium } = require('playwright');
const origin='https://counter.invalid';
const dist=path.resolve(process.argv[2]||'dist');

(async()=>{
  const browser=await chromium.launch({channel:'chrome',headless:true});
  try {
    const page=await browser.newPage();
    page.setDefaultTimeout(6000);
    const people=['One','Two'].map((last_name,i)=>({first_name:'Synthetic',last_name,
      id:'patient'+i,registration_number:'TEST-'+i,phone:'9990001122',date_of_birth:'1989-01-01'}));
    const doctor={id:'doctor',full_name:'Test Clinician',department:'General Medicine'};
    const visit={doctor_id:doctor.id,doctor:doctor.full_name,department:doctor.department};
    const writes=[];
    const prints=[];
    await page.route('**/*',route=>{
      const req=route.request();
      const url=new URL(req.url());
      if(url.origin!==origin)return route.abort();
      if(!url.pathname.startsWith('/api/'))return route.fulfill({path:path.join(dist,
        url.pathname.startsWith('/assets/')?url.pathname.slice(1):'index.html')});
      const key=url.pathname.slice('/api/v1'.length);
      const send=json=>route.fulfill({json});
      if(key==='/auth/me')return send({id:'desk',hospital_id:'trial',role:'FRONT_DESK',full_name:'Synthetic Desk',is_active:true});
      if(key==='/abdm/status')return send({integration_enabled:false});
      if(key==='/patients/search'){
        const items=['9990001122','Synthetic'].includes(req.postDataJSON().query)?people:[];
        return send({items,page:1,total:items.length,page_size:20});
      }
      if(key==='/encounters/assignable-doctors')return send([doctor]);
      if(key==='/encounters/counter/patient1/today')return send([]);
      if(key==='/encounters/counter/patient0/today')return send([{...visit,status:'SCHEDULED',appointment_id:'a',id:'e'}]);
      if(key.endsWith('/opd-card.pdf')){
        prints.push(key);
        return route.fulfill({status:prints.length===1?503:200,contentType:'application/pdf',body:'%PDF-1.4'});
      }
      if(key==='/encounters/'){
        writes.push(req.postDataJSON());
        return send({...req.postDataJSON(),id:'walk'});
      }
      if(key==='/appointments/a/check-in'){
        writes.push('booked');
        return send({patient_id:'patient0',encounter_id:'e'});
      }
      return route.fulfill({status:404});
    });
    await page.goto(origin+'/patients');
    await page.locator('#registry-search').fill('Synthetic');
    await page.getByText(/2 matches/).waitFor();
    await page.locator('#registry-search').fill('9990001122');
    const button=name=>page.getByRole('button',{name,exact:true});
    await button('OPD check-in').nth(1).click();
    await page.getByLabel('Walk-in doctor').selectOption('doctor');
    await Promise.all([page.waitForResponse(r=>r.status()===503),button('Check in & print').click()]);
    await Promise.all([page.waitForResponse(r=>r.url().includes('/walk/opd-card.pdf')),button('Print OPD card').click()]);
    assert.equal(writes.length,1);
    assert.equal(writes[0].patient_id,'patient1');
    assert.equal(writes[0].counter_walk_in,true);
    assert.deepEqual(prints,['/encounters/walk/opd-card.pdf','/encounters/walk/opd-card.pdf']);
    await button('Close').click();
    await button('OPD check-in').first().click();
    await Promise.all([page.waitForResponse(r=>r.url().includes('/e/opd-card.pdf')),button('Check in & print').click()]);
    assert.equal(writes.length,2);
    assert.equal(writes[1],'booked');
    await button('Close').click();
    await page.locator('#registry-search').fill('9990001133');
    await button('Register with this mobile').click();
    await page.locator('input[value="9990001133"]').waitFor();
    await page.getByLabel('No mobile available').check();
    assert.ok(await page.locator('#registration-phone').isDisabled());
    assert.equal(await page.locator('#registration-phone').inputValue(),'');
    await page.getByLabel('No mobile available').uncheck();
    assert.ok(await page.locator('#registration-phone').isEnabled());
    console.log('PASS name, no mobile, shared mobile, reprint recovery, appointment and registration prefill');
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
