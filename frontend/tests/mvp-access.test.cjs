// Offline component smoke tests. Render the real TSX with synthetic session hooks.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { compileFunction } = require('node:vm');
const ts = require('typescript');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const { StaticRouter } = require('react-router-dom');

const Session = React.createContext(null);
const fixtures = {
  '../../context/AbdmAvailability': { useAbdmEnabled: () => false, ABHA_UNAVAILABLE: 'ABHA unavailable' },
  '../../context/AuthContext': { useAuth: () => React.useContext(Session) },
  '../services/api': {},
  '../api': {},
};
for (const context of ['AuthContext', 'AbdmAvailability']) {
  fixtures['../context/' + context] = fixtures['../../context/' + context];
}

function load(name, overrides = {}, expose = '', extension = '.tsx') {
  const filename = join(__dirname, '../src', name + extension);
  const { outputText } = ts.transpileModule(readFileSync(filename, 'utf8') + '\n' + expose, {
    fileName: filename,
    compilerOptions: {
      jsx: ts.JsxEmit.ReactJSX, target: ts.ScriptTarget.ES2022,
      module: ts.ModuleKind.CommonJS, esModuleInterop: true,
    },
  });
  const exports = {};
  compileFunction(outputText, ['require', 'exports', 'FormData'], { filename })(
    id => overrides[id] ?? fixtures[id] ?? require(id), exports, overrides.FormData ?? FormData,
  );
  return exports;
}

const palette = load('components/common/CommandPalette');
fixtures['../common/CommandPalette'] = palette;
fixtures['../components/ui/FocusCard'] = load('components/ui/FocusCard');
fixtures['../components/ui/ClinicalUI'] = load('components/ui/ClinicalUI');
const { Header } = load('components/layout/Header');
const { Sidebar } = load('components/layout/Sidebar');
const opd = load('opdDay', {}, '', '.ts');
fixtures['../opdDay'] = opd;
test('OPD changes day at IST midnight and preserves overnight consultations', () => {
  const visit = { encounter_type:'OPD', status:'CHECKED_IN', created_at:'2026-12-20T08:00:00Z',
    check_in_time:'2026-12-24T18:29:59Z' };
  assert.ok(opd.isEarlierWait(visit, '2026-12-25'));
  assert.equal(opd.isEarlierWait({...visit,status:'IN_PROGRESS'}, '2026-12-25'), false);
  assert.equal(opd.isEarlierWait({...visit,encounter_type:'IPD'}, '2026-12-25'), false);
  assert.equal(opd.visitDay({...visit,check_in_time:'2026-12-24T18:30:00Z'}), '2026-12-25');
  assert.equal(opd.visitDay({...visit,check_in_time:null}), '2026-12-20');
});
const { Dashboard } = load('pages/Dashboard');
fixtures['../components/BillingRange'] = load('components/BillingRange');
fixtures['./BillingReports'] = load('pages/BillingReports');
fixtures['../components/common/OpdCardPrint'] = load('components/common/OpdCardPrint', {
  '../../services/api': fixtures['../services/api'],
});
const { Billing } = load('pages/Billing');

function historyPanel(grants = [], timeline = []) {
  let slot = 0;
  const { HIULongitudinalPanel } = load('components/emr/HIULongitudinalPanel', {
    '../ui/ClinicalUI': fixtures['../components/ui/ClinicalUI'],
    '../ui/FocusCard': fixtures['../components/ui/FocusCard'],
    '../../services/api': {},
    react: { ...React, useState(initial) {
      const index = slot++;
      return React.useState(index === 4 ? grants : index === 5 ? timeline : initial);
    }},
  });
  return renderToStaticMarkup(React.createElement(HIULongitudinalPanel, { encounterId: 'synthetic' }));
}

test('HIU consent is encounter-bound, time-limited and starts closed', () => {
  const html = historyPanel();
  assert.match(html, /Care management/);
  assert.match(html, /Erase records by/);
  assert.equal(html.match(/type="datetime-local"/g).length, 3);
  assert.match(html, /disabled="">Request consent/);
  assert.doesNotMatch(html, /patient_abha|type="text"|Fetch records|@sbx/);
});

test('HIU renders grant-specific controls, provider and inert narrative text', () => {
  const date = '2026-12-15T00:00:00Z';
  const grant = { request_id:'request', consent_id:'first', status:'GRANTED', hip_id:'Test HIP',
    transfer:'READY', hi_types:['Prescription'], date_range:{ from:date, to:date }, erase_at:date };
  for (const status of ['PENDING', 'REQUESTED', 'REVOKED', 'EXPIRED', 'DENIED', 'FAILED']) {
    assert.doesNotMatch(historyPanel([{ ...grant, status }]), /Fetch records/);
  }
  const html = historyPanel([grant, { ...grant, consent_id:'second', transfer:'RECEIVED' }], [{
    date, consent_id:'second', bundle_id:'bundle', document_type:'Prescription', hip_id:'Test HIP',
    facility_name:'Synthetic facility', practitioner_name:'Test Doctor', notes:['<b>Example</b>'],
    diagnoses:[], medications:[{name:'Example item'}], observations:[], diagnostic_reports:[],
  }]);
  assert.equal(html.match(/Fetch records/g).length, 1);
  assert.match(html, /Synthetic facility/);
  assert.match(html, /Example item/);
  assert.match(html, /&lt;b&gt;Example&lt;\/b&gt;/);
});

const billingRoles = ['SUPER_ADMIN', 'HOSPITAL_ADMIN', 'BILLING_CLERK'];
for (const role of [...billingRoles, 'FRONT_DESK', 'PHARMACIST', 'DOCTOR', 'NURSE', 'LAB_TECHNICIAN', 'RADIOLOGIST']) {
  test('MVP navigation and billing access for ' + role, () => {
    const h = React.createElement;
    const render = (Component, props) => renderToStaticMarkup(
      h(StaticRouter, { location: '/' },
        h(Session.Provider, { value: { user: { role, full_name: 'Synthetic' } } }, h(Component, props))),
    );
    const header = render(Header);
    const sidebar = render(Sidebar);
    const commands = render(palette.CommandPalette, { isOpen: true });
    assert.match(header, /aria-label="Sign out"/);
    assert.equal(header.includes('aria-label="Switch account"'), role === 'HOSPITAL_ADMIN');
    assert.equal(sidebar.includes('href="/rbac"'), role === 'SUPER_ADMIN');
    assert.equal(render(Dashboard).includes('Billing Console'), role === 'BILLING_CLERK');
    assert.equal(render(Dashboard).includes('href="/rbac"'), role === 'SUPER_ADMIN');
    assert.equal(commands.includes('RBAC Permission Matrix'), role === 'SUPER_ADMIN');
    assert.match(sidebar, /ABHA unavailable/);
    assert.doesNotMatch(commands, /Create ABHA ID/);
    assert.equal(sidebar.includes('href="/finance-dashboard"'), ['HOSPITAL_ADMIN','SUPER_ADMIN'].includes(role));
    assert.equal(sidebar.includes('href="/billing"'), billingRoles.includes(role));
    assert.equal(render(Billing).includes('Billing access is restricted'), !billingRoles.includes(role));
  });
}

// Capture the actual submit handler without mounting a browser or opening a socket.
for (const [component, path] of Object.entries({
  InvoiceDrawer: '/bills/synthetic/payments', ConsultationRates: '/consultation-rate',
  UpiSettings: '/upi-settings', TariffMaster: '/tariffs',
})) {
  test(component + ' checks the active session before writing', async () => {
    let submit;
    let verified = false;
    const calls = [];
    const session = { verifySession: async () => { calls.push('verify'); return verified; } };
    const runtime = require('react/jsx-runtime');
    const capture = factory => (tag, props, key) => {
      if (tag === 'form') submit = props.onSubmit;
      return factory(tag, props, key);
    };
    const overrides = {
      'react/jsx-runtime': { ...runtime, jsx: capture(runtime.jsx), jsxs: capture(runtime.jsxs) },
      '../api': { billingApi: {
        write: async (_, url) => { calls.push(url); return {}; },
        read: async () => [],
      } },
    };
    // SSR has no effects. Seed the drawer's initial ledger in place of its async GET.
    if (component === 'InvoiceDrawer') {
      const ledger = {
        bill: { payment_status: 'PENDING', balance_due: 100, items: [] },
        payments: [], refunds: [], payers: [{ payer: 'SELF_PAY', balance_due: 100 }],
      };
      overrides.FormData = class extends FormData {
        constructor() {
          super();
          this.set('payer','SELF_PAY');
          this.set('amount','100.00');
          this.set('method','CASH');
        }
      };
      let seeded = false;
      overrides.react = { ...React, useState(initial) {
        if (!seeded && initial === null) { seeded = true; return React.useState(ledger); }
        return React.useState(initial);
      } };
    }
    const forms = load('pages/Billing', overrides, 'export { ' + component + ' };');
    const h = React.createElement;
    renderToStaticMarkup(h(Session.Provider, { value: session }, h(forms[component], {
      canUpdate: true, isAdmin: true, billId: 'synthetic', onSaved() {}, refreshQueue() {},
    })));
    const event = { preventDefault() {}, currentTarget: undefined };
    await submit(event);
    assert.deepEqual(calls, ['verify']);
    verified = true;
    await submit(event);
    assert.deepEqual(calls, ['verify', 'verify', path]);
  });
}

const identity = load('components/patients/abhaEvidence', {}, '', '.ts');
test('ABHA preview requires returned identity and accepts no invented account', () => {
  for (const result of [{}, {accounts: []}, {accounts: [{}, {}]}, {name: 'Synthetic'}]) {
    assert.throws(() => identity.identityPreview(result));
  }
  const preview = identity.identityPreview({name:'Synthetic Registry', ABHANumber:'00000000000000'});
  assert.equal(preview.year_of_birth, undefined);
  assert.equal(preview.mobile, '');
  assert.equal(identity.evidenceLabel(preview), 'Unverified preview');
});

for (const view of ['PatientRegistration', 'BookingPatient']) {
  test(view + ' replaces stale details and clears consent on a new share', () => {
    let apply, draft, consent, photo, noMobile, review = {};
    const runtime = require('react/jsx-runtime');
    const capture = factory => (tag, props, key) => {
      if (props.apply) apply = props.apply;
      return factory(tag, props, key);
    };
    const stale = { country:'India', age_unit:'YEARS', first_name:'Former', phone:'synthetic',
      abha_id:'00000000000000', 'insurance_info.policy_number':'old' };
    const overrides = {
      'react/jsx-runtime': { ...runtime, jsx: capture(runtime.jsx), jsxs: capture(runtime.jsxs) },
      '../../api': {}, './PatientPhoto': { PatientPhoto: () => null }, '../ui/ClinicalUI': {StatusPill: () => null},
    };
    let index = 0;
    if (view === 'PatientRegistration') {
      overrides.react = { ...React, useState(initial) {
        const slot = index++;
        if (slot === 0) return [stale, value => { draft = value; }];
        if (slot === 1) return [true, value => { noMobile = value; }];
        if (slot === 2) return [{}, value => { review = value; }];
        if (slot === 7) return [true, value => { consent = value; }];
        if (slot === 13) return [{}, value => { photo = value; }];
        return React.useState(initial);
      }};
    } else {
      overrides['../patients/PatientRegistration'] = { ShareStrip: () => null };
    }
    const file = view === 'PatientRegistration' ? 'patients/PatientRegistration' : 'appointments/BookingPatient';
    const Component = load('components/' + file, overrides)[view];
    renderToStaticMarkup(React.createElement(Component, {
      abdmEnabled:true, draft:stale, today:'2026-12-15', consent:true,
      setDraft:value => { draft = value; }, setConsent:value => { consent = value; },
    }));
    const original = global.window;
    try {
      const next = {fields:{first_name:'New', abha_address:'new@sbx', abha_id:null}, share_profile_id:'next'};
      global.window = {confirm:() => false};
      apply(next);
      assert.equal(draft, undefined);
      global.window.confirm = () => true;
      apply(next);
      assert.equal(draft.first_name, 'New');
      for (const key of ['abha_id','phone','insurance_info.policy_number']) assert.equal(draft[key], undefined);
      if (view === 'PatientRegistration') {
        assert.equal(noMobile, false);
        assert.equal(review, undefined);
      }
      assert.equal(consent, false);
      if (view === 'PatientRegistration') assert.equal(photo, null);
    } finally {
      if (original === undefined) delete global.window;
      else global.window = original;
    }
  });
}
test('ABHA simulation and incomplete verification cannot offer linking', () => {
  const valid = {abdm_mode:'SANDBOX', name:'Synthetic Registry', ABHANumber:'00000000000000',
    preferredAbhaAddress:'synthetic@sbx', kycVerified:true, kycStatus:'VERIFIED', verification_id:'opaque'};
  for (const changed of [{abdm_mode:'MOCK'}, {kycVerified:'true'}, {kycStatus:'PENDING'}, {verification_id:''}]) {
    const preview = identity.identityPreview({...valid,...changed});
    assert.equal(preview.verification_id, undefined);
    assert.equal(preview.kycVerified, false);
  }
  assert.equal(identity.identityPreview(valid).verification_id, 'opaque');
});
