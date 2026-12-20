// Run with Node, Playwright and Chrome: node tests/patient-details.browser.cjs <dist-directory>
// All API requests are intercepted. No account, hosted app or real patient is needed.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require('playwright');
const dist = path.resolve(process.argv[2] || 'dist');
assert.ok(fs.existsSync(path.join(dist,'index.html')));
const origin = 'https://patient-test.invalid';
const first = {
  id: 'aaaaaaaa-aaaa-4aaa-aaaa-aaaaaaaaaaaa', first_name: 'Synthetic', middle_name: 'Test', last_name: 'One',
  registration_number: 'UHID-TEST-001', date_of_birth: '1990-03-01', gender: 'OTHER', phone: '9990001122',
  state: 'Maharashtra', district: 'Mumbai', country: 'India', city: 'Mumbai', blood_group: 'O+',
  membership_scheme: 'General (0%)', email: 'synthetic@example.org', allergies: ['Sample allergen'],
  abha_id: 'hidden-1234', created_at: '2026-01-01T01:02:03Z',
};
const second = { ...first, id:'bbbbbbbb-bbbb-4bbb-bbbb-bbbbbbbbbbbb', last_name:'Two',
  registration_number:'UHID-TEST-002', allergies:[], email:null };
const record = id => '/patients/'+id;

async function run(browser, editor) {
  const page = await browser.newPage({ viewport: {width: editor?1280:390, height:850}, serviceWorkers:'block' });
  page.setDefaultTimeout(5000);
  let patient = {...first}, outcome = 200, writes = 0, registrationReads = 0, mismatch = false;
  const failures = [];
  page.on('pageerror', e => failures.push(e.message));
  await page.route('**/*',async route=>{
    const req = route.request(), url = new URL(req.url());
    if(url.origin!==origin) return route.abort();
    const respond = (json,status=200) => route.fulfill({json,status});
    if(!url.pathname.startsWith('/api/')){
      const file = url.pathname.startsWith('/assets/') ? url.pathname.slice(1) : 'index.html';
      return route.fulfill({path:path.join(dist,file)});
    }
    const key = url.pathname.replace(/^\/api\/v1/,'');
    if(key==='/auth/me')return respond({id:'test-user',hospital_id:'test-tenant',full_name:'Synthetic Staff',
      role:editor?'HOSPITAL_ADMIN':'BILLING_CLERK',is_active:true});
    if(key==='/abdm/status')return respond({integration_enabled:false});
    if(key==='/patients/search'){
      const p=Number(url.searchParams.get('page'));
      return respond({page:p,page_size:1,total:2,items:[p===1?second:patient]});
    }
    if(key===record(first.id)+'/registration'){
      registrationReads++;
      return respond(patient);
    }
    if(key===record(first.id) && req.method()==='PUT'){
      writes++;
      const data=req.postDataJSON();
      assert.ok(!('abha_id' in data));
      patient={...patient,...data};
      return respond(patient);
    }
    if(key===record(first.id))return respond(mismatch?second:patient,outcome);
    if(key===record(second.id))return respond(second);
    if(req.method()!=='GET') failures.push(key);
    return respond({});
  });
  const button=name=>page.getByRole('button',{name,exact:true});
  const link=name=>page.getByRole('link',{name});
  const visible=loc=>loc.waitFor({state:'visible'});
  const text=()=>page.locator('main').innerText();
  const heading=()=>page.locator('#patient-title');
  const noLeak=async()=>assert.doesNotMatch(await text(),/ABHA|hidden-1234|•••• 1234/i);
  const fits=async()=>assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));
  await page.goto(origin+'/patients');
  const search=page.locator('#registry-search');
  await search.fill('Synthetic');
  await visible(link(/View Details for Synthetic Test Two/));
  assert.equal(await button('Edit').count(),0);
  await button('Next').click();
  const open=link(/View Details for Synthetic Test One/);
  await open.focus();
  await page.keyboard.press('Enter');
  await visible(page.getByText('Sample allergen'));
  assert.equal(await heading().innerText(),'Synthetic Test One');
  assert.equal(page.url(),origin+record(first.id));
  assert.equal(registrationReads,0);
  await noLeak();
  await fits();
  if(editor){
    await button('Edit').click();
    const name=page.locator('#registration-first_name');
    await name.fill('Discarded');
    const scheme = page.locator('#registration-membership_scheme');
    const senior = scheme.getByRole('option',{name:'Senior Citizen (10%)'});
    assert.ok(await senior.isDisabled());
    await page.locator('#patient-dob').fill('1950-01-01');
    assert.ok(await senior.isEnabled());
    await scheme.selectOption({label:'Staff (25%)'});
    await page.getByLabel('Staff code').fill('D-01');
    const approval = page.getByRole('checkbox',{name:/verified this employee/});
    await approval.check();
    await name.fill('Changed');
    assert.equal(await approval.isChecked(),false);
    await button('Cancel').click();
    await visible(page.getByText('Sample allergen'));
    assert.equal(writes,0);
    assert.equal(await heading().innerText(),'Synthetic Test One');
    await button('Edit').click();
    await name.fill('Updated');
    await button('Save changes').click();
    await visible(page.getByText('Changes saved'));
    await visible(page.getByText('Sample allergen'));
    assert.equal(writes,1);
    assert.equal(registrationReads,2);
    assert.equal(await heading().innerText(),'Updated Test One');
  }else{
    assert.equal(await button('Edit').count(),0);
    assert.equal(registrationReads,0);
  }
  await link('Back to results').click();
  await visible(page.getByText('Page 2 of 2'));
  assert.equal(await search.inputValue(),'Synthetic');
  assert.equal(await button(first.registration_number).getAttribute('aria-pressed'),'true');
  assert.equal(await page.evaluate(()=>document.activeElement.id),'view-'+first.id);
  await button('Previous').click();
  await link(/View Details for Synthetic Test Two/).click();
  await visible(page.getByText('No allergy information recorded'));
  assert.doesNotMatch(await text(),/Sample allergen|UHID-TEST-001/);
  await page.reload();
  await visible(page.getByText('No allergy information recorded'));
  await noLeak();
  await fits();
  for(const bad of [403,404,200]){
    mismatch=bad===200;
    outcome=bad;
    await page.goto(origin+record(first.id));
    await visible(page.getByText(/Unable to open this patient/));
    assert.doesNotMatch(await text(),/UHID-TEST|Sample allergen/);
    assert.equal(await button('Edit').count(),0);
  }
  assert.equal(writes,editor?1:0);
  assert.equal(registrationReads,editor?2:0);
  assert.deepEqual(failures,[]);
  await page.close();
  console.log(editor?'Editor flow passed':'Narrow read-only flow passed');
}
(async()=>{
  const browser=await chromium.launch({channel:'chrome',headless:true});
  try{await run(browser,true);await run(browser,false);}
  finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
