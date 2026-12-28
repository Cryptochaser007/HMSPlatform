// Run after npm run build. No external requests or live sessions.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const crypto = require('node:crypto');
const path = require('node:path');
const {chromium} = require('playwright');
const source = fs.readFileSync('src/data/icd102019syst_codes.txt');
assert.equal(crypto.createHash('sha256').update(source).digest('hex'),
  '6aab2f322ed4277302b17e5ad11e2111d1cd53765d62cfc93ed609a35c1e2c06');
const codes = source.toString().trim().split(/\r?\n/).map(line => line.split(';')[6]);
assert.equal(codes.length,12221);
assert.equal(new Set(codes).size,codes.length);
assert.ok(codes.every(c => /^[A-Z]\d{2}(\.[A-Z0-9]{1,4})?$/.test(c)));
const origin='https://test.invalid';
const context={id:'visit',encounter_type:'OPD',check_in_time:new Date().toISOString(),doctor_id:'doctor',status:'IN_PROGRESS',department:'Synthetic',
  patient:{id:'patient',registration_number:'TEST',first_name:'Synthetic',last_name:'Patient',
    date_of_birth:'1990-01-01',gender:'OTHER',allergies:[]},signed_prescriptions:[]};
(async()=>{
  const browser=await chromium.launch({channel:'chrome'});
  try {
    const page=await browser.newPage({serviceWorkers:'block'});
    page.setDefaultTimeout(7000);
    const errors=[],writes=[];
    page.on('pageerror',err=>errors.push(err.message));
    await page.route('**/*',route=>{
      const req=route.request(),url=new URL(req.url()),key=url.pathname;
      if(url.origin!==origin)return route.abort();
      if(!key.startsWith('/api/'))return route.fulfill({path:path.resolve('dist',key.startsWith('/assets/')?key.slice(1):'index.html')});
      const send=json=>route.fulfill({json});
      if(key.endsWith('/auth/me'))return send({id:'doctor',hospital_id:'hospital',role:'DOCTOR',is_active:true,full_name:'Synthetic'});
      if(key.endsWith('/abdm/status'))return send({integration_enabled:false});
      if(key.endsWith('/check-allergies')){
        const pair=req.postDataJSON().items;
        return send(pair.length===2 && pair[1].drug_id==='test0'
          ? {warnings:[],allergy_review:'a'.repeat(64),overlaps:[{first_id:'current',second_id:'test0',
            first_name:'Synth tablet',second_name:'Example 0',ingredient:'Synthetic',strength:'1 g'}]}
          : {warnings:[],allergy_review:null});
      }
      if(key.endsWith('/drugs/search')){
        const term=url.searchParams.get('q');
        if(term==='Many') return send({has_inhouse_pharmacy:true,items:Array.from({length:15},(_,i)=>({
          id:'test'+i,name:'Example '+i,strength:'1 g',drug_type:'TABLET',stock_status:'EXTERNAL_RX'
        }))});
        if(term==='Synth') return new Promise(resolve=>setTimeout(()=>resolve(send({
          has_inhouse_pharmacy:true,items:[{id:'old',name:'Old result',strength:'1 g'}]})),600));
        return send({has_inhouse_pharmacy:true,items:[{id:'current',name:'Synth tablet',strength:'500 mg',
          drug_type:'TABLET',stock_status:'LOW_STOCK',available_qty:2}]});
      }
      if(key.endsWith('/context'))return send(context);
      if(key.endsWith('/complete')){
        writes.push(req.postDataJSON());
        return send({encounter:{...context,status:'COMPLETED'},note:{...writes.at(-1),finalized_at:'2026-01-01'},prescriptions:[]});
      }
      if(key.includes('/diagnosis-suggestions'))return send([]);
      return send({items:[context],total:1});
    });
    const load=()=>page.goto(origin+'/emr?encounter_id=visit');
    const sign=async()=>{
      await page.getByRole('button',{name:/Complete & sign consultation/i}).click();
      await page.getByText('Signed consultation',{exact:true}).waitFor();
    };
    await load();
    await page.getByText(/No SOAP notes/).waitFor();
    const medicine=page.getByRole('combobox',{name:'Medicine',exact:true});
    const pending=page.waitForRequest(req=>req.url().includes('/drugs/search?'));
    await medicine.fill('Synth');
    await pending;
    await medicine.press('Enter');
    assert.equal(await medicine.inputValue(),'Synth');
    await medicine.fill('Synth 500 mg');
    const option=page.getByRole('option',{name:/Synth tablet/});
    await option.waitFor();
    await page.waitForTimeout(650);
    assert.equal(await page.getByText('Old result').count(),0);
    assert.match(await option.innerText(),/500 mg/);
    await medicine.press('ArrowDown');
    await medicine.press('Enter');
    assert.equal(await medicine.inputValue(),'Synth tablet');
    await page.getByText('Catalog medicine selected.').waitFor();
    await page.getByRole('button',{name:/Add medicine/i}).click();
    await medicine.fill('Synth 500 mg');
    await option.waitFor();
    assert.equal(await option.getAttribute('aria-disabled'),'true');
    const bounds=await option.boundingBox();
    assert.ok(bounds.y>=0 && bounds.y+bounds.height <= (await page.locator('[data-consultation-footer]').boundingBox()).y);
    await medicine.press('ArrowDown');
    await medicine.press('Enter');
    assert.equal(await medicine.inputValue(),'Synth 500 mg');
    await medicine.fill('Many');
    await page.getByText('Example 14',{exact:true}).waitFor();
    for(let i=0;i<15;i++) await medicine.press('ArrowDown');
    const last=await page.getByRole('option',{selected:true,name:/Example 14/}).boundingBox();
    const list=await page.getByRole('listbox',{name:'Medicines'}).boundingBox();
    assert.ok(last.y>=list.y-1 && last.y+last.height<=list.y+list.height+1);
    const full=page.waitForRequest(req=>req.url().includes('quick=false'));
    await page.getByRole('button',{name:'Search full catalogue'}).click();
    await full;
    await medicine.press('Escape');
    assert.equal(await medicine.getAttribute('aria-expanded'),'false');
    const signButton=page.getByRole('button',{name:/Complete & sign consultation/i});
    assert.ok(await signButton.isDisabled());
    await medicine.click();
    await page.getByRole('option',{name:/Example 0/}).click();
    await page.getByRole('button',{name:/Add medicine/i}).click();
    const ack=page.getByRole('checkbox',{name:/I reviewed/});
    await ack.waitFor();
    assert.ok(await ack.isDisabled());
    assert.equal(await page.locator('li.border-amber-500').count(),2);
    for(const [field,value] of Object.entries({dosage:'Test',frequency:'Test',route:'Test',Days:'2',Quantity:'3'})){
      const inputs=page.getByLabel(field,{exact:true});
      for(const input of await inputs.all()) if(await input.evaluate(el=>el.tagName==='INPUT')) await input.fill(value);
    }
    await page.getByLabel(/Clinical justification/).fill('Synthetic rationale');
    await ack.check();
    await page.waitForFunction(()=>!document.querySelector('[data-consultation-footer] .clinical-primary').disabled);
    await page.getByLabel('Quantity',{exact:true}).first().fill('4');
    assert.ok(!await ack.isChecked() && await signButton.isDisabled());
    await page.getByRole('button',{name:'Remove duplicate Example 0'}).click();
    await ack.waitFor({state:'detached'});
    assert.equal(await page.locator('li.border-amber-500').count(),0);
    await load();
    await page.getByText(/No SOAP notes/).waitFor();
    await sign();
    assert.deepEqual(writes[0].icd_codes,[]);
    await load();
    const picker=page.getByRole('combobox',{name:'ICD-10 code'});
    await page.getByLabel('Assessment',{exact:true}).fill('Preserve this note');
    await picker.fill('diabetes');
    await page.getByRole('option',{name:/diabetes/i}).first().waitFor();
    await picker.fill('e119');
    await picker.press('Enter');
    assert.equal(await picker.inputValue(),'E11.9');
    const diagnosis=page.getByLabel('Diagnosis name');
    assert.match(await diagnosis.inputValue(),/diabetes/i);
    await page.getByRole('button',{name:'Clear',exact:true}).click();
    await diagnosis.fill('Manual entry');
    await sign();
    assert.equal(writes[1].assessment,'Manual entry\nPreserve this note');
    assert.deepEqual(writes[1].icd_codes,[]);
    await load();
    await picker.fill('I10');
    await page.getByRole('option',{name:/I10.*hypertension/i}).first().click();
    await sign();
    assert.deepEqual(writes[2].icd_codes,['I10']);
    assert.match(writes[2].assessment,/hypertension/i);
    assert.deepEqual(errors,[]);
    console.log('Catalogue, blank signing, keyboard and click selection, clearing and manual diagnosis passed');
  } finally { await browser.close(); }
})().catch(error=>{console.error(error);process.exitCode=1});
