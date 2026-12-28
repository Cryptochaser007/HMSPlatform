// Synthetic sessions only. No requests leave the browser.
const { chromium } = require('playwright');
const assert = require('node:assert/strict');
const path = require('node:path');
const roles = [
  ['HOSPITAL_ADMIN','hospital-admin','Hospital Command Center'],
  ['DOCTOR','doctor','Doctor Console'],
  ['NURSE','staff','Nursing Console'],
];

async function check(page, role, title) {
  await page.getByRole('heading',{name:title,exact:true}).waitFor();
  const side = page.locator('aside nav').first();
  assert.equal(await side.locator('a[href="/staff"]').count(), Number(role==='HOSPITAL_ADMIN'));
  assert.equal(await side.locator('a[href="/billing"]').count(), Number(role==='HOSPITAL_ADMIN'));
  assert.equal(await side.locator('a[href="/rbac"]').count(),0);
  if(role==='NURSE'){
    assert.equal(await side.locator('a[href="/emr"]').count(),0);
    await page.getByText('Medication rounds',{exact:true}).waitFor();
    assert.ok(await page.getByRole('button',{name:/Medication rounds/}).isDisabled());
    await page.getByText('ICU observations',{exact:true}).first().waitFor();
  }
  if(role==='HOSPITAL_ADMIN') await page.getByText('Pending dues',{exact:true}).waitFor();
  if(role==='DOCTOR') await page.getByText('My active visits today').waitFor();
}
module.exports={check,roles};

if(require.main===module) (async()=>{
  const browser=await chromium.launch({channel:'chrome'});
  try {
    for (const [role,portal,title] of roles) {
      const page=await browser.newPage();
      page.setDefaultTimeout(6000);
      const errors=[];
      page.on('pageerror',e=>errors.push(e.message));
      const root='https://demo.invalid';
      const visit= {id:'visit',encounter_type:'OPD',check_in_time:new Date().toISOString(),patient_id:'test',doctor_id:portal,status:'CHECKED_IN',department:'General',priority:'NORMAL',token_number:12};
      await page.route('**/*',route=>{
        const url=new URL(route.request().url());
        if(url.origin!==root)return route.abort();
        if(!url.pathname.startsWith('/api/'))return route.fulfill({path:path.resolve(__dirname,'../dist',
          url.pathname.startsWith('/assets/')?url.pathname.slice(1):'index.html')});
        const key=url.pathname.replace('/api/v1','');
        if(key==='/auth/login')assert.equal(route.request().postDataJSON().portal,portal);
        const data={
          '/auth/login':{},'/auth/me':{role,id:portal,full_name:'Test User',hospital_id:'demo',is_active:true},
          '/wards/setup':{status:'configured'},'/wards/occupancy':{occupied:0,available:1,occupancy_rate:0},
          '/billing/summary':{total_collected:'100',total_pending:'200'},'/ipd/beds':[],
          '/clinical/triage':[{id:'visit',patient_id:'test',handover_at:'2026-12-01T09:00:00Z',started_at:visit.status==='IN_PROGRESS'?new Date(Date.now()-600000).toISOString():null,ready:role==='DOCTOR',name:'Synthetic',uhid:'DEMO',token:12,
            doctor_id:'doctor',doctor:'Test Doctor',department:'General',arrived:new Date().toISOString()}],
          '/patients/':{items:[],total:0},'/abdm/status':{integration_enabled:false},
          '/encounters/':url.searchParams.get('waiting_scope')==='earlier'?{items:[],total:0}:{items:[visit,{...visit,id:'other',doctor_id:'other',token_number:99}],total:2}
        };
        if(!(key in data))errors.push(key);
        return route.fulfill({json:data[key]||{}});
      });
      await page.goto(root+'/login/'+portal);
      await page.fill('#login-email',portal+'@example.org');
      await page.fill('#login-password','Example-Only-2026!');
      await page.click('form button[type=submit]');
      await check(page,role,title);
      if(role==='DOCTOR'){
        await page.getByText('Token 12').waitFor();
        await page.getByText('Vitals ready').waitFor();
        assert.equal(await page.getByText('Token 99').count(),0);
      }
      if(role==='NURSE'){
        await page.getByRole('button',{name:'OPD vitals'}).click();
        await page.getByText('Start vitals').click();
        await page.fill('[name=height]','170');
        await page.fill('[name=weight]','65');
        await page.getByText('BMI · 22.5').waitFor();
        await page.getByText('Discard draft').click();
      }
      if(role==='DOCTOR'){
        await page.getByText('Synthetic · DEMO').waitFor();
        await page.getByText(/Vitals ready .* IST/).waitFor();
        visit.status='IN_PROGRESS';
      }
      await page.setViewportSize({width:390,height:844});
      await page.reload();
      await check(page,role,title);
      if(role==='DOCTOR'){
        await page.getByText(/Vitals recorded .* IST/).waitFor();
        await page.getByText(/Consulting · 10 min/).waitFor();
      }
      assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));
      assert.deepEqual(errors,[]);
      console.log(role,'passed');
      await page.close();
    }
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
