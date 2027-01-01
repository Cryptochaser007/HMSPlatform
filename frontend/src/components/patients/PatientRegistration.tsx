import { useRef, useState, type FormEvent, type ReactNode } from 'react';
import { Camera, ChevronRight, ScanLine } from 'lucide-react';
import { isAxiosError } from 'axios';
import { patientError, registrationApi, type RegisteredPatient, type RegistrationShare, type RegistrationValues } from '../../api';
import { PatientPhoto } from './PatientPhoto';
import { useAuth } from '../../context/AuthContext';
import { StatusPill } from '../ui/ClinicalUI';

type Draft = Record<string, string>;
type Spec = [key: string, label: string, type?: string | string[], max?: number];
const tabs = ['Basic information', 'Address', 'Guarantor', 'Insurance', 'Kin / emergency contact', 'Photo'];
const schemes = ['General (0%)', 'Senior Citizen (10%)', 'Staff (25%)', 'Corporate', 'Ayushman Bharat / PM-JAY'];
const channels = ['SMS', 'WHATSAPP', 'EMAIL'];
const left: Spec[] = [['first_name','First name *'],['middle_name','Middle name'],['last_name','Last name *']];
const contact: Spec[] = [
  ['phone','Mobile number *','tel',10],['landline_number','Landline number','tel',13],
  ['country','Country *','text',80],['state','State *','text',100],['district','District *','text',100],
  ['address_line1','Street address'],['blood_group','Blood group',['A+','A-','B+','B-','AB+','AB-','O+','O-']],
];
const right: Spec[] = [
  ['gender','Gender *',['MALE','FEMALE','OTHER','UNDISCLOSED']],['membership_scheme','Membership / scheme',schemes],
  ['marital_status','Marital status',['Married','Unmarried']],['email','Email','email'],['pan_number','PAN number','text',10],
  ['previous_last_name','Previous last name'],['occupation','Occupation'],['employer_info','Employer'],
];
const address: Spec[] = [
  ['address_line1','Address line 1'],['address_line2','Address line 2'],['city','City','text',100],
  ['district','District','text',100],['state','State','text',100],['pincode','Pincode','tel',6],['country','Country','text',80],
];
const emergency: Spec[] = [['emergency_contact_name','Contact name'],['emergency_contact_phone','Emergency mobile','tel',10]];
const abha: Spec[] = [['abha_id','ABHA number','text',17],['abha_address','ABHA address']];
const groups: Record<string, Spec[]> = {
  permanent_address: address,
  guarantor_info: [['name','Guarantor name'],['relationship','Relationship'],['phone','Guarantor mobile','tel',10],['address','Address'],['employer','Employer']],
  insurance_info: [['insurer_name','Insurer name','text',120],['tpa_name','TPA name','text',120],['policy_number','Policy number','text',120],
    ['member_id','Member / card ID'],['valid_until','Valid until','date'],['sum_insured','Sum insured (₹)','number'],['preauth_cap','Policy pre-auth cap (₹)','number']],
  emergency_details: [['relationship','Relationship'],['alternate_phone','Alternate mobile','tel',10],['address','Address']],
  additional_demographics: [['ethnicity','Caste / ethnic group'],['race','Race']],
};
const fields = [...new Set([...left, ...contact, ...right, ...address, ...emergency].map(([key]) => key)), 'salutation', 'date_of_birth'];
const dobFormat = new Intl.DateTimeFormat('en-CA', { timeZone:'Asia/Kolkata', year:'numeric', month:'2-digit', day:'2-digit' });
const date = (iso: string) => new Date(iso + 'T00:00:00Z');
const lastDay = (day: Date) => new Date(Date.UTC(day.getUTCFullYear(), day.getUTCMonth()+1, 0)).getUTCDate();
const ageLimit: Record<string,number> = { YEARS:130, MONTHS:1560, DAYS:47500 };

export function fromAge(age: number, unit: string, today: string) {
  const now = date(today);
  if (unit === 'DAYS') now.setUTCDate(now.getUTCDate()-age);
  else {
    const day = now.getUTCDate();
    now.setUTCDate(1);
    now.setUTCMonth(now.getUTCMonth() - age * (unit === 'YEARS' ? 12 : 1));
    now.setUTCDate(Math.min(day,lastDay(now)));
  }
  return now.toISOString().slice(0,10);
}
export function fromDob(dob: string, unit: string, today: string) {
  const birth = date(dob), now = date(today);
  if (!Number.isFinite(birth.valueOf()) || birth > now) return '';
  if (unit === 'DAYS') return String(Math.floor((+now - +birth)/86400000));
  let months = (now.getUTCFullYear()-birth.getUTCFullYear())*12+now.getUTCMonth()-birth.getUTCMonth();
  if (now.getUTCDate() < birth.getUTCDate() && now.getUTCDate() !== lastDay(now)) months--;
  return String(unit === 'YEARS' ? Math.floor(months/12) : months);
}
function initial(patient: RegisteredPatient | undefined, today: string): Draft {
  const result: Draft = { country:'India', membership_scheme:schemes[0], age_unit:'YEARS' };
  if (!patient) return result;
  for (const key of [...fields,...abha.map(([key])=>key)]) if(typeof patient[key]==='string') result[key]=String(patient[key]);
  for (const [group,specs] of Object.entries(groups)) {
    const record = patient[group] as Record<string,unknown> | null;
    for (const [key] of specs) if(record?.[key]!=null) result[group+'.'+key]=String(record[key]);
  }
  result.age=fromDob(result.date_of_birth,'YEARS',today);
  return result;
}
function targetTab(key: string): number {
  if (key.startsWith('permanent_address') || ['address_line2','city','pincode'].includes(key)) return 1;
  if (key.startsWith('guarantor_info')) return 2;
  if (key.startsWith('insurance_info')) return 3;
  if (key.startsWith('emergency_')) return 4;
  return 0;
}
function serverErrors(error: unknown) {
  const result: Draft = {};
  const detail: unknown = isAxiosError(error) ? error.response?.data?.detail : null;
  if(Array.isArray(detail)) for(const issue of detail) {
    if(Array.isArray(issue.loc) && typeof issue.msg==='string')
      result[issue.loc.slice(1).filter((key: unknown)=>typeof key==='string').join('.') || 'date_of_birth']=issue.msg.replace(/^Value error, /,'');
  }
  return result;
}

export function PatientRegistration({ quickCounter, initialPhone, patient, abdmEnabled, canIssueToken, onDone, onWorking, onCancel }: {
  quickCounter?: boolean; initialPhone?: string; patient?: RegisteredPatient; abdmEnabled:boolean; canIssueToken:boolean;
  onCancel?: () => void;
  onDone:(patient:RegisteredPatient, createOpd:boolean)=>void; onWorking:(busy:boolean)=>void;
}) {
  const auth=useAuth();
  const dateFields=Object.fromEntries(dobFormat.formatToParts(new Date()).map(part=>[part.type,part.value]));
  const today=[dateFields.year,dateFields.month,dateFields.day].join('-');
  const [draft,setDraft]=useState<Draft>(()=>initialPhone && !patient
    ? {...initial(patient,today), phone:initialPhone} : initial(patient,today));
  const [noMobile,setNoMobile]=useState(Boolean(patient && !patient.phone));
  const [review,setReview]=useState<{key:string;matches:RegisteredPatient[];total:number;confirmed:boolean}>();
  const identity=JSON.stringify([draft.first_name,draft.middle_name,draft.last_name,draft.date_of_birth]);
  const [active,setActive]=useState(0);
  const [errors,setErrors]=useState<Draft>({});
  const [notice,setNotice]=useState('');
  const [busy,setBusy]=useState(false);
  const [consent,setConsent]=useState(false);
  const [estimated,setEstimated]=useState(Boolean(patient?.date_of_birth_estimated));
  const [sameAddress,setSameAddress]=useState(false);
  const [dialysis,setDialysis]=useState(Boolean(patient?.is_dialysis_patient));
  const [notify,setNotify]=useState(Boolean(patient?.notifications_enabled));
  const [chosen,setChosen]=useState<string[]>(Array.isArray(patient?.notification_channels) ? patient.notification_channels : []);
  const [photo,setPhoto]=useState<File|null>(null);
  const [shareId,setShareId]=useState<string|null>(null);
  const [saved,setSaved]=useState<{patient:RegisteredPatient; opd:boolean}|null>(null);
  const [staffCode,setStaffCode]=useState('');
  const [approved,setApproved]=useState(false);
  const admin=auth?.user?.role==='HOSPITAL_ADMIN';
  const seniorEligible=!estimated && Number(fromDob(draft.date_of_birth,'YEARS',today))>=60;
  const staffSelected=draft.membership_scheme===schemes[2];
  const existingStaff=patient?.membership_scheme===schemes[2];
  const form=useRef<HTMLFormElement>(null);
  const tabNodes=useRef<(HTMLButtonElement|null)[]>([]);
  const inputClass='clinical-field w-full tabular-nums';
  const update=(key:string,value:string)=>{
    if(['membership_scheme','first_name','middle_name','last_name','phone','email'].includes(key))setApproved(false);
    setDraft(current=>({...current,[key]:value})); setErrors(current=>({...current,[key]:''}));
  };
  function birthChanged(value:string){
    setDraft(current=>({...current,date_of_birth:value,age:fromDob(value,current.age_unit,today)}));
    setApproved(false);setEstimated(false);setErrors(current=>({...current,date_of_birth:'',age:''}));
  }
  function ageChanged(value:string){
    const valid=/^\d+$/.test(value)&&Number(value)<=ageLimit[draft.age_unit];
    setDraft(current=>({...current,age:value,date_of_birth:valid?fromAge(Number(value),draft.age_unit,today):''}));
    setApproved(false);setEstimated(valid);setErrors(current=>({...current,date_of_birth:'',age:''}));
  }
  function collect(){
    const trim=(key:string)=>draft[key]?.trim()||null;
    const data:RegistrationValues=Object.fromEntries(fields.map(key=>[key,trim(key)]));
    Object.assign(data,{age_unit:draft.age_unit,date_of_birth_estimated:estimated,is_dialysis_patient:dialysis,
      notifications_enabled:notify,notification_channels:notify?chosen:[]});
    if(staffSelected && admin && approved){
      data.staff_discount_code=staffCode.trim();
      data.approve_staff_discount=true;
    }
    if(draft.age) data.age=Number(draft.age);
    if(!patient) data.privacy_consent=consent;
    if(noMobile){
      delete data.phone;
      if(!patient)data.no_mobile=true;
    }
    if(abdmEnabled&&shareId&&!patient){
      for(const [key] of abha)data[key]=trim(key);
      data.share_profile_id=shareId;
    }
    for(const [group,spec] of Object.entries(groups)){
      const nested=Object.fromEntries(spec.map(([key])=>[key,trim(group==='permanent_address'&&sameAddress?key:group+'.'+key)]));
      data[group]=Object.values(nested).some(Boolean)?nested:null;
    }
    return data;
  }
  function check(){
    const invalid:Draft={};
    for(const key of ['first_name','last_name','gender','phone','country','state','district'])
      if(!(key==='phone'&&noMobile)&&!draft[key]?.trim())invalid[key]='This field is required.';
    if(!draft.date_of_birth)invalid.date_of_birth='Enter a date of birth or valid age.';
    else if(draft.date_of_birth>today || draft.date_of_birth<fromAge(130,'YEARS',today))invalid.date_of_birth='Enter a date within the last 130 years.';
    for(const key of ['phone','guarantor_info.phone','emergency_contact_phone','emergency_details.alternate_phone'])
      if(draft[key]&&!/^[6-9]\d{9}$/.test(draft[key]))invalid[key]='Enter a 10-digit Indian mobile number.';
    if(draft.pan_number&&!/^[A-Z]{5}\d{4}[A-Z]$/i.test(draft.pan_number))invalid.pan_number='Use the format AAAAA9999A.';
    if(draft.email&&!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(draft.email))invalid.email='Enter a valid email.';
    if(!draft.membership_scheme)invalid.membership_scheme='Choose a membership scheme.';
    if(draft.membership_scheme===schemes[1]&&!seniorEligible)
      invalid.membership_scheme='Select General or enter an exact date of birth showing age 60 or older.';
    if(staffSelected && (!existingStaff || staffCode || approved) && (!admin || !approved || !staffCode.trim() || !draft.email))
      invalid.membership_scheme='Enter the employee email and staff code, then confirm administrator approval.';
    if(!patient&&!consent)invalid.privacy_consent='Confirm the privacy notice before registering.';
    if(notify&&!chosen.length)invalid.notifications='Choose at least one channel.';
    if(notify&&chosen.includes('EMAIL')&&!draft.email)invalid.email='Enter an email address for email notifications.';
    return invalid;
  }
  function invalid(values:Draft){
    setErrors(values);setActive(targetTab(Object.keys(values)[0]));
    setNotice('Review the highlighted fields before saving.');
    requestAnimationFrame(()=>form.current?.querySelector<HTMLElement>('[aria-invalid="true"]')?.focus());
  }
  async function save(event:FormEvent<HTMLFormElement>){
    event.preventDefault();
    if(busy)return;
    if(!saved){
      const problems=check();
      if(Object.keys(problems).length){invalid(problems);return;}
    }
    setBusy(true);onWorking(true);setNotice('');
    try{
      if((patient || noMobile) && !await auth.verifySession())return;
      if(!patient && noMobile && !saved && !(review?.key===identity && review.confirmed)){
        const found=await registrationApi.search(draft.first_name.trim()+' '+draft.last_name.trim(),1);
        if(found.total){
          setReview({key:identity,matches:found.items,total:found.total,confirmed:false});
          return;
        }
      }
      const record=saved??{patient:await registrationApi.save(collect(),patient?.id),
        opd:(event.nativeEvent as SubmitEvent).submitter?.getAttribute('value')==='opd'};
      if(patient && record.patient.id!==patient.id){
        setNotice('The saved patient could not be verified. Reopen the record before continuing.');
        return;
      }
      setSaved(record);
      if(photo){
        try{await registrationApi.uploadPhoto(record.patient.id,photo);}
        catch(failure){setActive(5);setNotice(patientError(failure));return;}
      }
      onDone(record.patient,record.opd);
    }catch(failure){
      const problems=serverErrors(failure);
      if(Object.keys(problems).length)invalid(problems);else setNotice(patientError(failure));
    }finally{setBusy(false);onWorking(false);}
  }
  function renderInput(spec:Spec,group?:string){
    const [field,label,type,max]=spec;
    const key=group?group+'.'+field:field,error=errors[key],id='registration-'+key;
    const common={id,value:draft[key]||'',className:inputClass,'aria-invalid':Boolean(error),
      'aria-describedby':error?id+'-error':undefined,required:label.endsWith('*') && !(key==='phone'&&noMobile)};
    return <div key={key} className="min-w-0">
      <label htmlFor={id} className="text-sm font-medium text-slate-800">{key==='phone'&&noMobile?'Mobile number':label}</label>
      {Array.isArray(type)?<select {...common} onChange={e=>update(key,e.target.value)}>
        <option value="" disabled={key==='membership_scheme'}>Select {label.replace(' *','').toLowerCase()}</option>
        {type.map(option=><option key={option} disabled={key==='membership_scheme' && (
          (option===schemes[1]&&!seniorEligible)||(option===schemes[2]&&!admin)
        )}>{option}</option>)}
      </select>:<input {...common} disabled={key==='phone'&&noMobile} type={type||'text'} maxLength={max??255} onChange={e=>update(key,e.target.value)}
        inputMode={type==='tel'?'numeric':undefined} min={type==='number'?0:undefined} step={type==='number'?'0.01':undefined}/>}
      {key==='phone'&&!patient?.phone&&<label className="mt-2 flex items-center gap-2 text-sm">
        <input type="checkbox" checked={noMobile} onChange={e=>{
          setNoMobile(e.target.checked);setReview(undefined);
          if(e.target.checked){
            update('phone','');
            setChosen(chosen.filter(c=>c==='EMAIL'));
            if(!chosen.includes('EMAIL'))setNotify(false);
          }
        }}/> No mobile available
      </label>}
      {key==='phone'&&noMobile&&<p className="mt-1 text-xs text-slate-600">Use the UHID or name for future visits. A mobile can be added later.</p>}
      {key==='membership_scheme'&&<div className="mt-2 space-y-2 text-sm text-slate-600">
        {!seniorEligible&&<p>Senior discount requires an exact date of birth and age 60 or older.</p>}
        {!admin&&<p>Only a hospital administrator can approve the staff discount.</p>}
        {patient?.membership_review_required&&<p className="text-amber-800">Previous discount needs review. General pricing applies until eligible.</p>}
        {staffSelected&&admin&&<>
          <p>Match the patient's full name and email to an active staff account at this hospital.</p>
          <label className="block">Staff code
            <input className="clinical-field mt-1 w-full" value={staffCode} maxLength={64}
              onChange={e=>{setStaffCode(e.target.value);setApproved(false);}}/>
          </label>
          <label className="flex items-center gap-2"><input type="checkbox" checked={approved}
            onChange={e=>setApproved(e.target.checked)}/>I verified this employee and approve the 25% staff discount.</label>
        </>}
      </div>}
      {error&&<small id={id+'-error'} className="mt-1 block text-rose-700">{error}</small>}
    </div>;
  }
  const tabErrors=new Set(Object.keys(errors).filter(key=>errors[key]).map(targetTab));
  const renderGroup=(name:string)=>groups[name].map(spec=>renderInput(spec,name));
  return <form onSubmit={save} noValidate ref={form} className="space-y-4">
    <div className="clinical-surface z-20 flex flex-wrap items-center justify-between gap-2 p-3 sm:sticky sm:top-16">
      <div role="tablist" aria-label="Patient registration sections" className="flex min-w-0 max-w-full flex-1 gap-1 overflow-x-auto p-1">
        {tabs.map((label,index)=><button type="button" key={label} role="tab" id={'registration-tab-'+index}
          ref={node=>{tabNodes.current[index]=node;}} aria-controls={'registration-panel-'+index}
          aria-selected={active===index} tabIndex={active===index?0:-1} disabled={Boolean(saved)}
          className={'min-h-11 shrink-0 rounded-lg px-3 text-sm font-semibold transition-colors duration-200 '+(active===index?'bg-sky-100 text-sky-950':'text-slate-600 hover:bg-slate-100')}
          onClick={()=>setActive(index)} onKeyDown={event=>{
            const target=event.key==='ArrowRight'?(index+1)%tabs.length:event.key==='ArrowLeft'?(index+tabs.length-1)%tabs.length:event.key==='Home'?0:event.key==='End'?tabs.length-1:-1;
            if(target>=0){event.preventDefault();setActive(target);tabNodes.current[target]?.focus();}
          }}>
          {index===5&&<Camera className="mr-1 inline h-4 w-4" aria-hidden/>}{label}
          {tabErrors.has(index)&&<span className="ml-1 text-rose-700" aria-label="has errors">●</span>}
        </button>)}
      </div>
      {noMobile && review?.key===identity && !saved && <div role="alert" className="rounded-xl border border-amber-300 bg-amber-50 p-4 text-sm text-amber-950">
        <strong>{review.total} possible name matches. Check before creating a new UHID.</strong>
        <ul className="my-2 max-h-36 overflow-auto">{review.matches.map(m=><li key={m.id}>
          {[m.first_name,m.middle_name,m.last_name].filter(Boolean).join(' ')} · {m.date_of_birth} · {m.registration_number}
        </li>)}</ul>
        <p>Use Search Patient to reopen an existing record{review.total>review.matches.length?' or see all matches':''}.</p>
        <label className="mt-2 flex items-center gap-2"><input type="checkbox" checked={review.confirmed}
          onChange={e=>setReview({...review,confirmed:e.target.checked})}/> I checked the matches and this is a different patient.</label>
      </div>}
      <div className="flex flex-wrap gap-2">
        {patient&&onCancel&&!saved&&<button type="button" className="clinical-button" disabled={busy} onClick={onCancel}>Cancel</button>}
        {canIssueToken&&!patient&&!saved&&<button type="submit" value="opd" className="clinical-button" disabled={busy}>{quickCounter?'Register & continue to OPD':'Save & create OPD visit'}</button>}
        <button type="submit" value="save" className="clinical-primary" disabled={busy}>{busy?'Saving…':saved?'Retry photo':patient?'Save changes':'Register patient'}</button>
      </div>
    </div>
    {notice&&<p role="status" className="rounded-xl bg-slate-100 p-3 text-sm text-slate-800">{notice}</p>}
    {saved&&<div className="flex flex-wrap items-center justify-between gap-2 rounded-xl bg-emerald-50 p-3 text-sm">
      <strong>Patient saved · {saved.patient.registration_number}</strong>
      <button type="button" className="clinical-button" disabled={busy} onClick={()=>onDone(saved.patient,saved.opd)}>Continue without new photo</button>
    </div>}
    {abdmEnabled&&!patient&&!saved&&<ShareStrip apply={match=>{
      if (busy) return;
      if ((photo || consent || Object.keys(draft).some(k=>draft[k] && draft[k]!==initial(undefined,today)[k]))
          && !window.confirm('Replace this draft with the shared profile? This clears unsaved details, the photo and consent.')) return;
      const values=Object.fromEntries(Object.entries(match.fields).filter((entry):entry is [string,string]=>Boolean(entry[1])));
      setDraft({...initial(undefined,today),...values,...(values.date_of_birth?{age:fromDob(values.date_of_birth,'YEARS',today)}:{})});
      setConsent(false); setEstimated(false); setPhoto(null); setApproved(false); setStaffCode(""); setNotify(false); setChosen([]);
      setDialysis(false); setSameAddress(false); setErrors({});
      setNoMobile(false);setReview(undefined);setShareId(match.share_profile_id);setActive(0);setNotice('Shared fields added. Review them with the patient.');
    }}/>}
    <section role="tabpanel" id={'registration-panel-'+active} aria-labelledby={'registration-tab-'+active} className="clinical-surface p-4 sm:p-6">
      {active===0&&<div className="grid gap-5 lg:grid-cols-2">
        <Group title="Identity and contact">
          <fieldset className="sm:col-span-2"><legend className="mb-2 text-sm font-medium">Salutation</legend>
            <div className="flex flex-wrap gap-2">{['Mr','Ms','Mrs','Dr'].map(label=><label key={label} className="flex min-h-11 items-center gap-2 rounded-lg border border-slate-200 px-3 text-sm has-[:checked]:bg-sky-50">
              <input type="radio" name="salutation" checked={draft.salutation===label} onChange={()=>update('salutation',label)}/>{label}
            </label>)}</div>
          </fieldset>
          {left.map(spec=>renderInput(spec))}
          <div><label htmlFor="patient-dob" className="text-sm font-medium">Date of birth</label>
            <input type="date" id="patient-dob" max={today} value={draft.date_of_birth||''} className={inputClass} aria-invalid={Boolean(errors.date_of_birth)}
              aria-describedby={errors.date_of_birth?'patient-dob-error':undefined} onChange={e=>birthChanged(e.target.value)}/>
            {errors.date_of_birth&&<small id="patient-dob-error" className="text-rose-700">{errors.date_of_birth}</small>}
            {estimated&&<small className="block text-slate-600">Estimated from age</small>}
          </div>
          <div><label htmlFor="patient-age" className="text-sm font-medium">Age</label><div className="flex gap-1">
            <input id="patient-age" type="number" min={0} className={inputClass} value={draft.age||''} onChange={e=>ageChanged(e.target.value)}/>
            <select aria-label="Age unit" className="clinical-field min-w-24" value={draft.age_unit} onChange={e=>{
              const unit=e.target.value;setDraft(current=>({...current,age_unit:unit,age:fromDob(current.date_of_birth,unit,today)}));
            }}><option value="YEARS">Years</option><option value="MONTHS">Months</option><option value="DAYS">Days</option></select>
          </div></div>
          {contact.map(spec=>renderInput(spec))}
        </Group>
        <Group title="Coverage and preferences">
          {right.map(spec=>renderInput(spec))}
          <div className="flex min-h-11 items-center justify-between gap-2 rounded-lg bg-slate-50 p-2 sm:col-span-2">
            <label className="text-sm font-medium"><input type="checkbox" className="mr-2" checked={dialysis} onChange={e=>setDialysis(e.target.checked)}/>Dialysis patient</label>
            {dialysis&&<StatusPill tone="info">Dialysis</StatusPill>}
          </div>
          <div className="rounded-lg bg-slate-50 p-3 sm:col-span-2">
            <label className="flex min-h-10 items-center gap-2 text-sm"><input type="checkbox" checked={notify} aria-invalid={Boolean(errors.notifications)} onChange={e=>setNotify(e.target.checked)}/>Opt in to patient notifications</label>
            {notify&&<div className="flex flex-wrap gap-3">{channels.map(channel=><label key={channel} className="flex min-h-9 items-center gap-2 text-sm">
              <input type="checkbox" disabled={noMobile&&channel!=='EMAIL'} checked={chosen.includes(channel)} onChange={e=>setChosen(current=>e.target.checked?[...current,channel]:current.filter(choice=>choice!==channel))}/>{channel==='WHATSAPP'?'WhatsApp':channel==='EMAIL'?'Email':'SMS'}
            </label>)}</div>}
            {errors.notifications&&<small className="text-rose-700">{errors.notifications}</small>}
          </div>
          {abdmEnabled&&(patient||shareId)&&<div className="sm:col-span-2 rounded-lg bg-sky-50 p-3 text-sm">
            <p className="font-semibold text-sky-950">ABHA identity</p>
            <p>{draft.abha_address || 'No address linked'} {draft.abha_id && '· ending ' + draft.abha_id.slice(-4)}</p>
            {shareId && !patient ? <button type="button" className="clinical-button mt-2" onClick={()=>{
              setShareId(null);setDraft(current=>({...current,abha_id:'',abha_address:''}));
              setNotice('Review patient details before registering without ABHA.');
            }}>Continue without ABHA</button> : <p>Use the ABHA portal to verify and link an existing UHID.</p>}
          </div>}
          <details className="rounded-lg border border-slate-200 p-3 sm:col-span-2" open={Object.keys(errors).some(key=>key.startsWith('additional_demographics')&&errors[key])||undefined}>
            <summary className="cursor-pointer text-sm font-medium">Additional demographics (optional)</summary>
            <div className="mt-3 grid gap-3 sm:grid-cols-2">{renderGroup('additional_demographics')}</div>
          </details>
        </Group>
      </div>}
      {active===1&&<div className="grid gap-6 lg:grid-cols-2">
        <Group title="Residential address">{address.map(spec=>renderInput(spec))}</Group>
        <Group title="Permanent address">
          <label className="flex min-h-11 items-center gap-2 text-sm sm:col-span-2"><input type="checkbox" checked={sameAddress} onChange={e=>setSameAddress(e.target.checked)}/>Same as basic information</label>
          {sameAddress?<p className="rounded-lg bg-slate-50 p-3 text-sm sm:col-span-2">{address.map(([key])=>draft[key]).filter(Boolean).join(', ')}</p>:renderGroup('permanent_address')}
        </Group>
      </div>}
      {active===2&&<Group title="Financial guarantor">{renderGroup('guarantor_info')}</Group>}
      {active===3&&<Group title="Primary insurance and TPA">
        <p className="text-sm text-slate-600 sm:col-span-2">The billing team confirms pre-authorization separately.</p>{renderGroup('insurance_info')}
      </Group>}
      {active===4&&<Group title="Emergency contact">{emergency.map(spec=>renderInput(spec))}{renderGroup('emergency_details')}</Group>}
      {active===5&&<PatientPhoto patientId={patient?.id} photo={photo} onPhoto={setPhoto}/>}
    </section>
    {!patient&&!saved&&<div className="rounded-xl border border-slate-200 bg-white p-4">
      <label className="flex min-h-11 items-start gap-3 text-sm font-semibold"><input type="checkbox" className="mt-1" checked={consent}
        aria-invalid={Boolean(errors.privacy_consent)} aria-describedby="patient-privacy-notice" onChange={e=>setConsent(e.target.checked)} required/>
        I confirm the patient or authorised representative received the privacy notice and agreed to this registration.
      </label>
      <p id="patient-privacy-notice" className="ml-7 text-sm text-slate-600">The hospital uses these details to identify the patient, deliver care, manage billing, and contact their nominated person in emergencies. Record optional details only when relevant. Contact the hospital registration desk to request a correction or withdraw consent.</p>
      {errors.privacy_consent&&<small className="ml-7 text-rose-700">{errors.privacy_consent}</small>}
    </div>}
    {active<tabs.length-1&&!saved&&<button type="button" className="clinical-button" onClick={()=>setActive(active+1)}>Next · {tabs[active+1]} <ChevronRight className="h-4 w-4" aria-hidden/></button>}
  </form>;
}
function Group({title,children}:{title:string;children:ReactNode}){
  return <div className="grid min-w-0 content-start gap-4 sm:grid-cols-2">
    <h2 className="font-semibold sm:col-span-2">{title}</h2>{children}
  </div>;
}
export function ShareStrip({apply}:{apply:(match:Awaited<ReturnType<typeof registrationApi.autofill>>)=>void}){
  const [profiles,setProfiles]=useState<RegistrationShare[]|null>(null);
  const [selection,setSelection]=useState('');
  const [address,setAddress]=useState('');
  const [error,setError]=useState('');
  const [processing,setProcessing]=useState(false);
  async function lookup(input:{share_id:string}|{abha_address:string}){
    setProcessing(true);setError('');
    try{apply(await registrationApi.autofill(input));}
    catch(failure){setError(patientError(failure));}
    finally{setProcessing(false);}
  }
  return <details className="rounded-xl border border-sky-200 bg-sky-50 p-3">
    <summary className="cursor-pointer text-sm font-semibold text-sky-950"><ScanLine className="mr-1 inline h-4 w-4" aria-hidden/> Autofill from ABHA / Scan &amp; Share</summary>
    <p className="mt-2 text-sm text-slate-700">Ask the patient to share their profile with this hospital first.</p>
    <div className="mt-3 flex flex-wrap items-end gap-2">
      <button type="button" className="clinical-button" onClick={()=>void registrationApi.shares().then(setProfiles).catch(failure=>setError(patientError(failure)))}>Load shared profiles</button>
      {profiles&&<><select aria-label="Shared profiles" className="clinical-field max-w-full" value={selection} onChange={e=>setSelection(e.target.value)}>
        <option value="">{profiles.length?'Select checked-in patient':'No active shared profiles'}</option>
        {profiles.map(profile=><option key={profile.id} value={profile.id}>{profile.token_number} · {profile.patient_name}</option>)}
      </select><button type="button" className="clinical-button" disabled={!selection||processing} onClick={()=>void lookup({share_id:selection})}>Use shared details</button></>}
      <label className="text-sm font-medium">ABHA address<input className="clinical-field w-full" value={address} onChange={e=>setAddress(e.target.value)} maxLength={255}/></label>
      <button type="button" className="clinical-button" disabled={!address.trim()||processing} onClick={()=>void lookup({abha_address:address.trim()})}>Find shared profile</button>
    </div>
    {error&&<p role="alert" className="mt-2 text-sm text-rose-700">{error}</p>}
  </details>;
}
