#!/usr/bin/env node
/*
 * Capture co-location golden cases from legacy/rf-lab/tools/coloc-im, coloc-mpe and coloc-plan
 * (manifest status `review`) in headless Chromium.
 *
 * The pages take radio parameters, not traces. Each case sets the page's own `radios` list (mutated in
 * place in the page closure) and its DOM controls (harmonics, 5th order, use condition, distance,
 * antenna spacing, mains), runs the page's own update(), and records:
 *   - im:   every product at full precision with the page's "lands in", severity and test-action text;
 *   - mpe:  the exposure result (per-radio rows and sum), the minimum MPE separation and the cards;
 *   - plan: the certification paths, the test-matrix rows, the exposure result and the cards.
 * Values are read from the page closure through the Chrome DevTools Protocol ([[Scopes]] of a
 * registered RF.test function). Nothing in legacy/ is modified.
 *
 * Boundary pairs are calibrated: one input (conducted power, antenna gain, a channel centre) is set so
 * the judged quantity sits on the limit (pass side), and a second case moves it 0.01 dB / 1 kHz past.
 *
 * Usage:  node scripts/capture_coloc.js    (writes tests/golden/coloc/{coloc_im,coloc_mpe,coloc_plan}.json and CASES.md)
 * Needs:  npm install && npx playwright install chromium   in legacy/rf-lab
 */
'use strict';
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');

const ROOT = path.resolve(__dirname, '..');
const LEGACY = path.join(ROOT, 'legacy', 'rf-lab');
const { chromium } = require(path.join(LEGACY, 'node_modules', 'playwright'));
const OUT = path.join(ROOT, 'tests', 'golden', 'coloc');
const PAGES = { im: 'legacy/rf-lab/tools/coloc-im/index.html', mpe: 'legacy/rf-lab/tools/coloc-mpe/index.html', plan: 'legacy/rf-lab/tools/coloc-plan/index.html' };
const sha = (p) => crypto.createHash('sha256').update(fs.readFileSync(path.join(ROOT, p))).digest('hex');
const SOURCES = Object.fromEntries(
  [...Object.values(PAGES), 'legacy/rf-lab/shared/coloc.js', 'legacy/rf-lab/shared/rfmath.js', 'legacy/rf-lab/shared/limits.js'].map((p) => [p, sha(p)])
);

// limits and presets used to place cases (the same files the pages load)
const vm = require('vm');
const sandbox = {}; sandbox.window = sandbox; vm.createContext(sandbox);
for (const f of ['rfmath.js', 'limits.js', 'coloc.js']) vm.runInContext(fs.readFileSync(path.join(LEGACY, 'shared', f), 'utf8'), sandbox);
const RF = sandbox.RF, C = RF.coloc, F = RF.limits.fcc, M = RF.math;
const LIMITS_VERSION = RF.limits.version;

/* ---------------- page access ---------------- */
async function openPage(browser, which) {
  const page = await browser.newPage({ viewport: { width: 1300, height: 1000 } });
  const errors = [];
  page.on('pageerror', (e) => errors.push(e.message));
  page.on('console', (m) => { if (m.type() === 'error') errors.push(m.text()); });
  await page.goto('file://' + path.join(ROOT, PAGES[which]));
  await page.waitForTimeout(150);
  const cdp = await page.context().newCDPSession(page);
  const vars = await closure(cdp, which);
  return { page, cdp, errors, vars, which };
}

const NEEDED = { im: ['radios', 'products', 'update', 'action'], mpe: ['radios', 'res', 'update'], plan: ['radios', 'plan', 'update'] };
/** Closure variables of the page script, via [[Scopes]] of a registered RF.test function. */
async function closure(cdp, which) {
  const { result: fn } = await cdp.send('Runtime.evaluate', { expression: 'RF.tests[0].run' });
  const p = await cdp.send('Runtime.getProperties', { objectId: fn.objectId, ownProperties: false });
  const scopes = p.internalProperties.find((x) => x.name === '[[Scopes]]');
  const sp = await cdp.send('Runtime.getProperties', { objectId: scopes.value.objectId, ownProperties: true });
  for (const s of sp.result) {
    if (!s.value || !s.value.objectId) continue;
    const vars = await cdp.send('Runtime.getProperties', { objectId: s.value.objectId, ownProperties: true });
    const names = Object.fromEntries(vars.result.map((v) => [v.name, v.value]));
    if (NEEDED[which].every((k) => names[k])) return { scope: s.value.objectId, names };
  }
  throw new Error(`page closure not found (${which})`);
}
/** Current value of a closure variable (`let` bindings such as res, plan and products are reassigned by update()). */
async function cvar(ctx, name) {
  const fresh = await closure(ctx.cdp, ctx.which); // [[Scopes]] values are a snapshot: re-read every time
  const v = fresh.names[name];
  if (!v) throw new Error(`closure variable ${name} missing`);
  return v;
}
async function call(ctx, objectId, decl, args = []) {
  const r = await ctx.cdp.send('Runtime.callFunctionOn', { objectId, functionDeclaration: decl, arguments: args, returnByValue: true });
  if (r.exceptionDetails) throw new Error(`page call failed: ${r.exceptionDetails.text} ${JSON.stringify(r.exceptionDetails.exception && r.exceptionDetails.exception.description)}`);
  return r.result.value;
}
// JSON with ±Infinity kept as strings (the exposure ratio is Infinity outside the P_th range)
const STRINGIFY = "function(){ return JSON.stringify(this, (k, v) => (v === Infinity ? 'Infinity' : v === -Infinity ? '-Infinity' : v)) }";
const json = async (ctx, name) => { const v = await cvar(ctx, name); return v.objectId ? JSON.parse(await call(ctx, v.objectId, STRINGIFY)) : v.value; };
const minDistance = async (ctx) => { const r = await cvar(ctx, 'radios'); return call(ctx, r.objectId, 'function(){ return RF.coloc.mpeMinDistance(this) }'); };

/** Replace the page's radio list in place, set DOM controls, then run the page's update(). */
async function setState(ctx, radios, controls = {}) {
  const r = await cvar(ctx, 'radios');
  await call(ctx, r.objectId, 'function(arr){ this.splice(0, this.length, ...arr); }', [{ value: radios }]);
  await ctx.page.evaluate((controls) => {
    for (const [k, v] of Object.entries(controls)) {
      const el = document.getElementById(k);
      if (el.type === 'checkbox') el.checked = !!v; else el.value = String(v);
    }
  }, controls);
  const got = await ctx.page.evaluate((ks) => Object.fromEntries(ks.map((k) => { const el = document.getElementById(k); return [k, el.type === 'checkbox' ? el.checked : el.value]; })), Object.keys(controls));
  for (const [k, v] of Object.entries(controls)) if (got[k] !== v && String(got[k]) !== String(v)) throw new Error(`control ${k}: set ${v}, page has ${got[k]}`);
  const rr = await cvar(ctx, 'renderRows'); // keep the radio table in step with the list
  await call(ctx, rr.objectId, 'function(){ this(); }');
  const u = await cvar(ctx, 'update');
  await call(ctx, u.objectId, 'function(){ this(); }');
}

const CONTROLS = { im: ['hmax', 'im5', 'hitsOnly'], mpe: ['mode', 'dist'], plan: ['name', 'use', 'dist', 'spacing', 'mains'] };
const CARDS = { im: ['mN', 'mNN', 'mR', 'mX'], mpe: ['mSum', 'mSumN', 'mRes', 'mResN', 'mMin', 'mTop', 'mTopN'], plan: ['mCert', 'mCertN', 'mSim', 'mSimN', 'mExp', 'mExpN'] };

async function snapshot(ctx) {
  const which = ctx.which;
  const controls = await ctx.page.evaluate((ks) => Object.fromEntries(ks.map((k) => { const el = document.getElementById(k); return [k, el.type === 'checkbox' ? el.checked : el.value]; })), CONTROLS[which]);
  const display = await ctx.page.evaluate((ids) => Object.fromEntries(ids.map((k) => {
    const el = document.getElementById(k);
    const cls = el.classList.contains('pass') ? 'pass' : el.classList.contains('fail') ? 'fail' : null;
    return [k, cls ? { text: el.textContent, cls } : el.textContent];
  })), CARDS[which]);
  const radios = await json(ctx, 'radios');
  const out = { controls, radios, display };
  if (which === 'im') {
    const prods = await cvar(ctx, 'products');
    out.products = JSON.parse(await call(ctx, prods.objectId, STRINGIFY));
    const action = await cvar(ctx, 'action'), landsIn = await cvar(ctx, 'landsIn');
    out.actions = await call(ctx, action.objectId, 'function(ps){ return ps.map((p) => this(p)); }', [{ objectId: prods.objectId }]);
    out.landsIn = await call(ctx, landsIn.objectId, 'function(ps){ return ps.map((p) => this(p)); }', [{ objectId: prods.objectId }]);
    out.table = await ctx.page.evaluate(() => [...document.querySelectorAll('#prods tr')].map((tr) => [...tr.children].map((td) => td.textContent)));
  } else if (which === 'mpe') {
    out.res = await json(ctx, 'res');
    out.minDistanceCm = await minDistance(ctx);
    out.table = await ctx.page.evaluate(() => [...document.querySelectorAll('#brk tr')].map((tr) => [...tr.children].map((td) => td.textContent)));
  } else {
    out.plan = await json(ctx, 'plan');
    out.minDistanceCm = await minDistance(ctx);
    out.paths = await ctx.page.evaluate(() => [...document.querySelectorAll('#paths tr')].map((tr) => [...tr.children].map((td) => td.textContent)));
    out.matrix = await ctx.page.evaluate(() => [...document.querySelectorAll('#matrix tr')].map((tr) => [...tr.children].map((td) => td.textContent)));
  }
  return out;
}

/** Run one configuration on an open page and snapshot it. */
async function run(ctx, radios, controls) {
  await setState(ctx, radios, controls);
  return snapshot(ctx);
}

/* ---------------- radio rows ---------------- */
// im rows: the fields the intermod page edits
const imR = (tech, o = {}) => { const T = C.TECH[tech]; return { tech, on: !!T.tx, fc: T.fc, bw: T.bw, whole: false, ...o }; };
// mpe rows: RF.coloc.newRadio (as the page's own rows)
const mpeR = (tech, o = {}) => JSON.parse(JSON.stringify(C.newRadio(tech, o)));
// plan rows: the page's mk()
const planR = (tech, o = {}) => ({ ...C.newRadio(tech, { whole: true }), impl: 'module', fccId: '', grantGain: C.TECH[tech].gain + 1, sameType: true, grantExp: 'mobile', ...o });

const IM_DEFAULT = [imR('halow', { fc: 915, bw: 1 }), imR('wifi24', { fc: 2437, bw: 20 }), imR('lteB13', { fc: 782, bw: 10 }), imR('gnss', { on: false })];
const IM_CTL = { hmax: '10', im5: false, hitsOnly: true };
const MPE_DEFAULT = () => [mpeR('halow'), mpeR('wifi24'), mpeR('lteB13', { fc: 782 })];
const PLAN_DEFAULT = () => [planR('halow', { fccId: '2AB12-HLW01' }), planR('wifi24', { fccId: '2AC34-WIFI2' }), planR('lteB13', { fccId: '2AD56-LTE01' })];
const PLAN_CTL = { name: 'Sensor gateway', use: 'mobile', dist: '20', spacing: '5', mains: true };

// Specter example: sensor with HaLow + LTE B13 + GNSS L1 receiver + CBRS EUD
const SPECTER_IM = [imR('halow', { fc: 915, bw: 1 }), imR('lteB13', { fc: 782, bw: 10 }), imR('gnss', { on: false }), imR('cbrs', { fc: 3625, bw: 20 })];
const SPECTER_MPE = () => [mpeR('halow', { fc: 915, bw: 1, pwr: 24, gain: 2, duty: 100 }), mpeR('lteB13', { fc: 782, bw: 10, pwr: 23, gain: 2, duty: 100 }), mpeR('cbrs', { fc: 3625, bw: 20, pwr: 23, gain: 3, duty: 100 })];
const SPECTER_PLAN = () => [
  planR('halow', { fc: 915, bw: 1, pwr: 24, gain: 2, duty: 100, fccId: '2AB12-HLW01', grantGain: 3 }),
  planR('lteB13', { fc: 782, bw: 10, pwr: 23, gain: 2, duty: 100, fccId: '2AD56-LTE01', grantGain: 3 }),
  planR('cbrs', { fc: 3625, bw: 20, pwr: 23, gain: 3, duty: 100, fccId: '2AE78-CBRS1', grantGain: 4 })
];

/* ---------------- calibration ---------------- */
/** Binary search a monotonic input so metric(v) <= lim on the pass side as close as floating point allows. */
async function calibrateMax(build, metric, lim, lo, hi) {
  // metric increases with v; lo passes, hi fails
  let a = await build(lo), b = await build(hi);
  if (!(metric(a.snap) <= lim) || metric(b.snap) <= lim) throw new Error(`calibration bracket: ${metric(a.snap)} / ${metric(b.snap)} vs ${lim}`);
  for (let i = 0; i < 200; i++) {
    const mid = (a.v + b.v) / 2;
    if (mid === a.v || mid === b.v) break;
    const m = await build(mid);
    if (metric(m.snap) <= lim) a = m; else b = m;
  }
  return { pass: a, fail: b, calibration: { limit: lim, passingValue: metric(a.snap), passingInput: a.v, nextFailingValue: metric(b.snap), nextFailingInput: b.v } };
}

/* ---------------- run ---------------- */
(async () => {
  fs.mkdirSync(OUT, { recursive: true });
  const browser = await chromium.launch();
  const book = { im: [], mpe: [], plan: [] };
  const fresh = async (which) => openPage(browser, which);
  const done = async (ctx) => { if (ctx.errors.length) throw new Error('JS errors: ' + ctx.errors.join(' | ')); await ctx.page.close(); };
  const rec = (which, meta, snap) => { book[which].push({ ...meta, ...snap }); };

  /* ======== coloc-im ======== */
  {
    // page known-answer tests, run in page order on one page
    const ctx = await fresh('im');
    const names = await ctx.page.evaluate(() => RF.tests.map((t) => t.name));
    if (names.length !== 8) throw new Error(`coloc-im: expected 8 page tests, found ${names.length}`);
    for (let i = 0; i < names.length; i++) {
      const r = await ctx.page.evaluate((i) => RF.tests[i].run(), i);
      if (!r.ok) throw new Error(`page test failed: ${names[i]} ${r.detail}`);
      rec('im', { id: `page-test-${i + 1}`, group: 'page known-answer tests', pageTest: { name: names[i], ok: r.ok, detail: r.detail } }, await snapshot(ctx));
    }
    // the state inside page test 8 (Wi-Fi 5 GHz added) before it restores the defaults
    rec('im', { id: 'default-plus-wifi5', group: 'page known-answer tests', note: 'state inside page test 8 (Wi-Fi 5 GHz harmonics stop at 40 GHz)' },
      await run(ctx, [...IM_DEFAULT, imR('wifi5', { fc: 5500, bw: 20 })], IM_CTL));
    await done(ctx);
  }
  {
    const ctx = await fresh('im');
    const G = 'page defaults and options';
    rec('im', { id: 'default', group: G }, await run(ctx, IM_DEFAULT, IM_CTL));
    rec('im', { id: 'default-all-products', group: G, note: '"Only products that land in something" off (display only)' }, await run(ctx, IM_DEFAULT, { ...IM_CTL, hitsOnly: false }));
    rec('im', { id: 'default-im5', group: G }, await run(ctx, IM_DEFAULT, { ...IM_CTL, im5: true }));
    for (const h of ['2', '3', '5']) rec('im', { id: `default-hmax-${h}`, group: G }, await run(ctx, IM_DEFAULT, { ...IM_CTL, hmax: h }));
    rec('im', { id: 'whole-halow-wifi24', group: G, note: 'exercise "Plan for every channel": whole band on HaLow and Wi-Fi 2.4 GHz' },
      await run(ctx, [imR('halow', { fc: 915, bw: 1, whole: true }), imR('wifi24', { fc: 2437, bw: 20, whole: true }), imR('lteB13', { fc: 782, bw: 10 }), imR('gnss', { on: false })], IM_CTL));
    rec('im', { id: 'halow-off', group: G, note: 'HaLow not transmitting: no products from it, its receive band still listed' },
      await run(ctx, [imR('halow', { fc: 915, bw: 1, on: false }), imR('wifi24', { fc: 2437, bw: 20 }), imR('lteB13', { fc: 782, bw: 10 }), imR('gnss', { on: false })], IM_CTL));
    rec('im', { id: 'gnss-only', group: G, note: 'receive-only radio: no transmitters, no products' }, await run(ctx, [imR('gnss', { on: false })], IM_CTL));
    rec('im', { id: 'two-wifi24', group: G, note: 'two radios of one technology are named "#n"' },
      await run(ctx, [imR('wifi24', { fc: 2412, bw: 20 }), imR('wifi24', { fc: 2462, bw: 20 })], IM_CTL));
    rec('im', { id: 'specter', group: G, note: 'Specter sensor: HaLow + LTE B13 + GNSS L1/L5 receiver + CBRS EUD' }, await run(ctx, SPECTER_IM, IM_CTL));
    rec('im', { id: 'specter-whole', group: G, note: 'Specter sensor, every radio across its whole band' },
      await run(ctx, SPECTER_IM.map((r) => (r.tech === 'gnss' ? r : { ...r, whole: true })), IM_CTL));
    rec('im', { id: 'specter-im5', group: G }, await run(ctx, SPECTER_IM, { ...IM_CTL, im5: true }));
    await done(ctx);
  }
  {
    const ctx = await fresh('im');
    const G = 'channels at band edges';
    const edge = (tech, bw) => { const T = C.TECH[tech]; return { low: T.tx[0] + bw / 2, mid: (T.tx[0] + T.tx[1]) / 2, high: T.tx[1] - bw / 2 }; };
    for (const [tech, bw] of [['halow', 1], ['halow', 8], ['wifi24', 20], ['wifi24', 40], ['wifi5', 80], ['lteB13', 10], ['lteB71', 20], ['lteB2', 20], ['cbrs', 20], ['cbrs', 10]]) {
      const e = edge(tech, bw);
      for (const pos of ['low', 'mid', 'high']) {
        rec('im', { id: `edge-${tech}-${bw}mhz-${pos}`, group: G, channel: { tech, bw, pos, fc: e[pos] } }, await run(ctx, [imR(tech, { fc: e[pos], bw }), imR('gnss', { on: false })], IM_CTL));
      }
    }
    // a channel outside its band: the page computes products and never flags it
    rec('im', { id: 'outside-halow-901', group: G, note: 'HaLow channel 900.5–901.5 MHz, below 902 MHz: page does not check containment' },
      await run(ctx, [imR('halow', { fc: 901, bw: 1 }), imR('gnss', { on: false })], IM_CTL));
    rec('im', { id: 'outside-halow-927p501', group: G, note: 'HaLow channel 1 kHz past 928 MHz' },
      await run(ctx, [imR('halow', { fc: 927.501, bw: 1 }), imR('gnss', { on: false })], IM_CTL));
    await done(ctx);
  }
  {
    const ctx = await fresh('im');
    const G = 'product boundary';
    // restricted band: product edge on the band edge (inside: §15.205 bands include their edges) vs 1 kHz clear
    rec('im', { id: 'restricted-sum-touch-3332', group: G, boundary: 'f(HaLow) + f(Wi-Fi) high edge = 3332.000 MHz, restricted 3332–3339 (hit)' },
      await run(ctx, [imR('halow', { fc: 911.5, bw: 1 }), imR('wifi24', { fc: 2410, bw: 20 })], IM_CTL));
    rec('im', { id: 'restricted-sum-clear-3331p999', group: G, boundary: 'same product 1 kHz below 3332 MHz (clear of 3332–3339)' },
      await run(ctx, [imR('halow', { fc: 911.499, bw: 1 }), imR('wifi24', { fc: 2410, bw: 20 })], IM_CTL));
    rec('im', { id: 'restricted-harmonic-touch-5460', group: G, boundary: '6·f(HaLow) low edge = 5460.000 MHz, restricted 5350–5460 (hit)' },
      await run(ctx, [imR('halow', { fc: 910.5, bw: 1 })], IM_CTL));
    rec('im', { id: 'restricted-harmonic-clear-5460p001', group: G, boundary: '6·f(HaLow) low edge ≈ 5460.001 MHz (clear)' },
      await run(ctx, [imR('halow', { fc: 910.5 + 0.001 / 6, bw: 1 })], IM_CTL));
    // host receiver: product edge on GNSS L1's upper edge vs 1 kHz clear
    rec('im', { id: 'rx-l1-touch-1610', group: G, boundary: 'f(HaLow) + f(LTE B71) low edge = 1610.000 MHz, GNSS L1 1559–1610 (receiver hit)' },
      await run(ctx, [imR('halow', { fc: 917.5, bw: 1 }), imR('lteB71', { fc: 695.5, bw: 5 }), imR('gnss', { on: false })], IM_CTL));
    rec('im', { id: 'rx-l1-clear-1610p001', group: G, boundary: 'same product low edge 1610.001 MHz (clear of GNSS L1)' },
      await run(ctx, [imR('halow', { fc: 917.501, bw: 1 }), imR('lteB71', { fc: 695.5, bw: 5 }), imR('gnss', { on: false })], IM_CTL));
    // a radio's own receive band is not a hit for its own IM... but is for its own harmonics
    rec('im', { id: 'rx-own-band', group: G, note: 'two HaLow radios: IM products inside 902–928 hit the other radio\'s receiver' },
      await run(ctx, [imR('halow', { fc: 905, bw: 1 }), imR('halow', { fc: 925, bw: 1 })], IM_CTL));
    // licensed sources: LTE B13 2nd harmonic in 1435–1626.5 and on GNSS L1
    rec('im', { id: 'licensed-b13-harmonic', group: G, note: 'LTE B13 alone: 2·f lands in restricted 1435–1626.5 MHz and on GNSS L1 (licensed-only product)' },
      await run(ctx, [imR('lteB13', { fc: 782, bw: 10 }), imR('gnss', { on: false })], IM_CTL));
    rec('im', { id: 'licensed-lte-cbrs', group: G, note: 'licensed-only IM (LTE B13 + CBRS)' },
      await run(ctx, [imR('lteB13', { fc: 782, bw: 10 }), imR('cbrs', { fc: 3625, bw: 20 })], IM_CTL));
    // 30 MHz floor: difference product high edge = 30 MHz (kept) vs 29.999 (dropped)
    rec('im', { id: 'floor-30mhz-kept', group: G, boundary: 'f(Wi-Fi #2) − f(Wi-Fi #1) high edge = 30.000 MHz (kept, ≥ 30 MHz)' },
      await run(ctx, [imR('wifi24', { fc: 2410, bw: 20 }), imR('wifi24', { fc: 2420, bw: 20 })], IM_CTL));
    rec('im', { id: 'floor-30mhz-dropped', group: G, boundary: 'high edge 29.999 MHz (dropped, below 30 MHz)' },
      await run(ctx, [imR('wifi24', { fc: 2410, bw: 20 }), imR('wifi24', { fc: 2419.999, bw: 20 })], IM_CTL));
    // §15.33 40 GHz cap for Part 15 products: low edge = 40 GHz (kept, clipped) vs 8 kHz past (dropped)
    rec('im', { id: 'cap-40ghz-kept', group: G, boundary: '8·f(Wi-Fi 5 GHz) low edge = 40000.000 MHz (kept, clipped to 40000)' },
      await run(ctx, [imR('wifi5', { fc: 5010, bw: 20 })], IM_CTL));
    rec('im', { id: 'cap-40ghz-dropped', group: G, boundary: '8·f(Wi-Fi 5 GHz) low edge = 40000.008 MHz (dropped)' },
      await run(ctx, [imR('wifi5', { fc: 5010.001, bw: 20 })], IM_CTL));
    rec('im', { id: 'cap-40ghz-straddle', group: G, boundary: '7·f(Wi-Fi 5 GHz) 39928–40068 MHz, clipped to 40000' },
      await run(ctx, [imR('wifi5', { fc: 5714, bw: 20 })], IM_CTL));
    await done(ctx);
  }

  /* ======== coloc-mpe ======== */
  {
    const ctx = await fresh('mpe');
    const names = await ctx.page.evaluate(() => RF.tests.map((t) => t.name));
    if (names.length !== 7) throw new Error(`coloc-mpe: expected 7 page tests, found ${names.length}`);
    for (let i = 0; i < names.length; i++) {
      const r = await ctx.page.evaluate((i) => RF.tests[i].run(), i);
      if (!r.ok) throw new Error(`page test failed: ${names[i]} ${r.detail}`);
      rec('mpe', { id: `page-test-${i + 1}`, group: 'page known-answer tests', pageTest: { name: names[i], ok: r.ok, detail: r.detail } }, await snapshot(ctx));
    }
    rec('mpe', { id: 'default-portable-5cm', group: 'page known-answer tests', note: 'second state of page test 6 (portable, 5 cm: not exempt)' }, await run(ctx, MPE_DEFAULT(), { mode: 'portable', dist: '5' }));
    rec('mpe', { id: 'default-mobile-40cm', group: 'page known-answer tests', note: 'state of page test 5 at 40 cm (1/r²)' }, await run(ctx, MPE_DEFAULT(), { mode: 'mobile', dist: '40' }));
    rec('mpe', { id: 'wifi24-duty100', group: 'page known-answer tests', note: 'page test 7, 100 % duty' }, await run(ctx, [mpeR('wifi24')], { mode: 'mobile', dist: '20' }));
    rec('mpe', { id: 'wifi24-duty50', group: 'page known-answer tests', note: 'page test 7, 50 % duty (ratio halves)' }, await run(ctx, [mpeR('wifi24', { duty: 50 })], { mode: 'mobile', dist: '20' }));
    await done(ctx);
  }
  {
    const ctx = await fresh('mpe');
    const G = 'use conditions and inputs';
    rec('mpe', { id: 'default-mobile-20cm', group: G }, await run(ctx, MPE_DEFAULT(), { mode: 'mobile', dist: '20' }));
    rec('mpe', { id: 'default-portable-20cm', group: G, note: 'portable at 20 cm: page adds "mobile (MPE) rules normally apply"' }, await run(ctx, MPE_DEFAULT(), { mode: 'portable', dist: '20' }));
    rec('mpe', { id: 'default-portable-2p5cm', group: G }, await run(ctx, MPE_DEFAULT(), { mode: 'portable', dist: '2.5' }));
    rec('mpe', { id: 'measured-sar-mix', group: G, note: 'portable 5 cm, Wi-Fi with measured SAR 0.8 W/kg, others by exemption' },
      await run(ctx, [mpeR('halow', { duty: 10 }), mpeR('wifi24', { sar: 0.8 }), mpeR('lteB13', { fc: 782, duty: 25 })], { mode: 'portable', dist: '5' }));
    rec('mpe', { id: 'one-off', group: G, note: 'LTE not transmitting simultaneously: excluded from the sum' },
      await run(ctx, [mpeR('halow'), mpeR('wifi24'), mpeR('lteB13', { fc: 782, on: false })], { mode: 'mobile', dist: '20' }));
    rec('mpe', { id: 'none-on', group: G, note: 'no simultaneous transmitters: sum 0' }, await run(ctx, [mpeR('halow', { on: false })], { mode: 'mobile', dist: '20' }));
    rec('mpe', { id: 'duty0', group: G }, await run(ctx, [mpeR('halow', { duty: 0 }), mpeR('wifi24')], { mode: 'mobile', dist: '20' }));
    rec('mpe', { id: 'every-tx-tech-mobile', group: G, note: 'one of every transmitting preset, mobile 20 cm' },
      await run(ctx, Object.keys(C.TECH).filter((k) => C.TECH[k].tx).map((k) => mpeR(k)), { mode: 'mobile', dist: '20' }));
    rec('mpe', { id: 'every-tx-tech-portable', group: G, note: 'one of every transmitting preset, portable 10 cm' },
      await run(ctx, Object.keys(C.TECH).filter((k) => C.TECH[k].tx).map((k) => mpeR(k)), { mode: 'portable', dist: '10' }));
    rec('mpe', { id: 'specter-mobile-20cm', group: G, note: 'Specter sensor (HaLow + LTE B13 + CBRS EUD), mobile 20 cm' }, await run(ctx, SPECTER_MPE(), { mode: 'mobile', dist: '20' }));
    rec('mpe', { id: 'specter-portable-5cm', group: G, note: 'Specter sensor, portable 5 cm' }, await run(ctx, SPECTER_MPE(), { mode: 'portable', dist: '5' }));
    rec('mpe', { id: 'whole-band-lowest-f', group: G, note: 'whole band: frequency used is the band\'s lowest' },
      await run(ctx, [mpeR('halow', { whole: true }), mpeR('lteB71', { whole: true })], { mode: 'mobile', dist: '20' }));
    await done(ctx);
  }
  {
    const ctx = await fresh('mpe');
    const G = 'exposure boundary';
    const lim = 1;
    // mobile: HaLow conducted power so the sum of three radios sits on 1.0
    {
      const build = async (pwr) => ({ v: pwr, snap: await run(ctx, [mpeR('halow', { pwr }), mpeR('wifi24'), mpeR('lteB13', { fc: 782 })], { mode: 'mobile', dist: '10' }) });
      const c = await calibrateMax(build, (s) => s.res.sum, lim, 0, 40);
      rec('mpe', { id: 'mobile-sum-at-limit', group: G, boundary: 'mobile 10 cm, sum of ratios = 1 (pass side)', calibration: c.calibration }, c.pass.snap);
      rec('mpe', { id: 'mobile-sum-0p01db-over', group: G, boundary: 'HaLow +0.01 dB: sum just over 1' }, (await build(c.pass.v + 0.01)).snap);
    }
    // mobile, one radio: its ratio on 1.0 (per-radio ratio cell turns red above 1)
    {
      const build = async (pwr) => ({ v: pwr, snap: await run(ctx, [mpeR('wifi24', { pwr })], { mode: 'mobile', dist: '5' }) });
      const c = await calibrateMax(build, (s) => s.res.rows[0].ratio, lim, 0, 40);
      rec('mpe', { id: 'mobile-ratio-at-limit', group: G, boundary: 'one Wi-Fi radio at 5 cm: S = MPE (ratio 1)', calibration: c.calibration }, c.pass.snap);
      rec('mpe', { id: 'mobile-ratio-0p01db-over', group: G, boundary: 'ratio 0.01 dB over 1' }, (await build(c.pass.v + 0.01)).snap);
    }
    // portable: SAR exemption sum on 1.0
    {
      const build = async (pwr) => ({ v: pwr, snap: await run(ctx, [mpeR('halow', { pwr }), mpeR('wifi24', { pwr: 10 })], { mode: 'portable', dist: '15' }) });
      const c = await calibrateMax(build, (s) => s.res.sum, lim, -10, 40);
      rec('mpe', { id: 'portable-sum-at-limit', group: G, boundary: 'portable 15 cm, SAR-exemption sum = 1 (exempt)', calibration: c.calibration }, c.pass.snap);
      rec('mpe', { id: 'portable-sum-0p01db-over', group: G, boundary: 'HaLow +0.01 dB: not exempt' }, (await build(c.pass.v + 0.01)).snap);
    }
    // measured SAR at the 1.6 W/kg limit and 0.01 W/kg over
    rec('mpe', { id: 'sar-1p6-at-limit', group: G, boundary: 'measured SAR 1.6 W/kg (ratio 1)' }, await run(ctx, [mpeR('wifi24', { sar: 1.6 })], { mode: 'portable', dist: '5' }));
    rec('mpe', { id: 'sar-1p61-over', group: G, boundary: 'measured SAR 1.61 W/kg' }, await run(ctx, [mpeR('wifi24', { sar: 1.61 })], { mode: 'portable', dist: '5' }));
    // P_th range: 40 cm (formula applies) vs 40.01 cm (no threshold: ratio ∞)
    rec('mpe', { id: 'portable-40cm-in-range', group: G, boundary: 'portable 40 cm: P_th = ERP_20cm' }, await run(ctx, [mpeR('halow')], { mode: 'portable', dist: '40' }));
    rec('mpe', { id: 'portable-40p01cm-out-of-range', group: G, boundary: 'portable 40.01 cm: outside 0.5–40 cm, no exemption threshold' }, await run(ctx, [mpeR('halow')], { mode: 'portable', dist: '40.01' }));
    rec('mpe', { id: 'portable-0p5cm', group: G, boundary: 'portable 0.5 cm (lowest distance of the formula)' }, await run(ctx, [mpeR('halow')], { mode: 'portable', dist: '0.5' }));
    rec('mpe', { id: 'portable-0p4cm-clamped', group: G, boundary: 'distance 0.4 cm: the page clamps to 0.5 cm' }, await run(ctx, [mpeR('halow')], { mode: 'portable', dist: '0.4' }));
    rec('mpe', { id: 'mobile-0cm-becomes-20', group: G, boundary: 'distance 0: the page uses 20 cm (`+dist || 20`)' }, await run(ctx, [mpeR('halow')], { mode: 'mobile', dist: '0' }));
    await done(ctx);
  }

  /* ======== coloc-plan ======== */
  {
    const ctx = await fresh('plan');
    const names = await ctx.page.evaluate(() => RF.tests.map((t) => t.name));
    if (names.length !== 6) throw new Error(`coloc-plan: expected 6 page tests, found ${names.length}`);
    for (let i = 0; i < names.length; i++) {
      const r = await ctx.page.evaluate((i) => RF.tests[i].run(), i);
      if (!r.ok) throw new Error(`page test failed: ${names[i]} ${r.detail}`);
      rec('plan', { id: `page-test-${i + 1}`, group: 'page known-answer tests', pageTest: { name: names[i], ok: r.ok, detail: r.detail } }, await snapshot(ctx));
    }
    const P = PLAN_DEFAULT;
    rec('plan', { id: 'halow-gain-plus3', group: 'page known-answer tests', note: 'state inside page test 3 (HaLow gain = grant + 3 dB)' }, await run(ctx, (() => { const r = P(); r[0].gain = r[0].grantGain + 3; return r; })(), PLAN_CTL));
    rec('plan', { id: 'portable-5cm', group: 'page known-answer tests', note: 'state inside page test 4 (portable, 5 cm)' }, await run(ctx, P(), { ...PLAN_CTL, use: 'portable', dist: '5' }));
    rec('plan', { id: 'wifi-own-design', group: 'page known-answer tests', note: 'state inside page test 5 (Wi-Fi own design)' }, await run(ctx, (() => { const r = P(); r[1].impl = 'own'; return r; })(), PLAN_CTL));
    rec('plan', { id: 'not-mains', group: 'page known-answer tests', note: 'state inside page test 6 (not mains powered)' }, await run(ctx, P(), { ...PLAN_CTL, mains: false }));
    await done(ctx);
  }
  {
    const ctx = await fresh('plan');
    const G = 'plan inputs';
    const P = PLAN_DEFAULT;
    rec('plan', { id: 'default', group: G }, await run(ctx, P(), PLAN_CTL));
    rec('plan', { id: 'halow-other-antenna-type', group: G }, await run(ctx, (() => { const r = P(); r[0].sameType = false; return r; })(), PLAN_CTL));
    rec('plan', { id: 'portable-grant-portable-use', group: G, note: 'portable use, HaLow grant already portable' }, await run(ctx, (() => { const r = P(); r[0].grantExp = 'portable'; return r; })(), { ...PLAN_CTL, use: 'portable', dist: '5' }));
    rec('plan', { id: 'no-fcc-ids', group: G, note: 'empty FCC IDs: label row says XXXXX' }, await run(ctx, P().map((r) => ({ ...r, fccId: '' })), PLAN_CTL));
    rec('plan', { id: 'all-own-design', group: G }, await run(ctx, P().map((r) => ({ ...r, impl: 'own' })), PLAN_CTL));
    rec('plan', { id: 'one-radio', group: G, note: 'one radio: no co-location, no IM pairs' }, await run(ctx, [P()[0]], PLAN_CTL));
    rec('plan', { id: 'lte-off', group: G, note: 'LTE not transmitting simultaneously' }, await run(ctx, (() => { const r = P(); r[2].on = false; return r; })(), PLAN_CTL));
    rec('plan', { id: 'with-wifi5-and-cbrs', group: G }, await run(ctx, [...P(), planR('wifi5'), planR('cbrs')], PLAN_CTL));
    rec('plan', { id: 'every-lte-band', group: G, note: 'one module per LTE band (rule text for each band)' },
      await run(ctx, Object.keys(C.TECH).filter((k) => C.TECH[k].lteBand).map((k) => planR(k, { impl: 'own' })), { ...PLAN_CTL, mains: false }));
    rec('plan', { id: 'specter-mobile', group: G, note: 'Specter sensor (HaLow + LTE B13 + CBRS EUD modules), mobile 20 cm, antennas 5 cm apart, battery' },
      await run(ctx, SPECTER_PLAN(), { ...PLAN_CTL, name: 'Specter sensor', mains: false }));
    rec('plan', { id: 'specter-portable', group: G, note: 'Specter sensor, portable 5 cm' },
      await run(ctx, SPECTER_PLAN(), { ...PLAN_CTL, name: 'Specter sensor', use: 'portable', dist: '5', mains: false }));
    await done(ctx);
  }
  {
    const ctx = await fresh('plan');
    const G = 'plan boundary';
    const P = PLAN_DEFAULT;
    // antenna gain vs grant: equal (covered) vs 0.01 dB above (Class II)
    rec('plan', { id: 'gain-equals-grant', group: G, boundary: 'HaLow host gain = grant gain (3 dBi)' }, await run(ctx, (() => { const r = P(); r[0].gain = r[0].grantGain; return r; })(), PLAN_CTL));
    rec('plan', { id: 'gain-0p01-over-grant', group: G, boundary: 'HaLow host gain 0.01 dB above the grant' }, await run(ctx, (() => { const r = P(); r[0].gain = r[0].grantGain + 0.01; return r; })(), PLAN_CTL));
    // licensed radiated power: B13 ERP on 34.77 dBm, CBRS EUD EIRP on 23 + 10·log10(B/10), B2 EIRP on 33
    for (const [tech, extra, label] of [['lteB13', { fc: 782, bw: 10 }, 'LTE B13 ERP'], ['lteB2', {}, 'LTE B2 EIRP'], ['cbrs', { bw: 20 }, 'CBRS EUD EIRP (20 MHz)'], ['cbrs', { bw: 10 }, 'CBRS EUD EIRP (10 MHz)']]) {
      const T = C.TECH[tech], b = T.lteBand ? F.lte.bands[T.lteBand] : null;
      const bw = extra.bw ?? T.bw;
      const lim = b ? b.limitDbm : F.cbrs.classes.eud.eirpDbmPer10MHz + 10 * Math.log10(Math.max(1, bw / 10));
      const radRead = (s) => { const r = s.radios[0]; return r.pwr + r.gain - (b && b.limitType === 'ERP' ? 2.15 : 0); };
      const build = async (pwr) => ({ v: pwr, snap: await run(ctx, [planR(tech, { ...extra, pwr, grantGain: 10, gain: 2 })], { ...PLAN_CTL, mains: false }) });
      const c = await calibrateMax(build, radRead, lim, 0, 60);
      const id = `${tech}-${bw}mhz`;
      rec('plan', { id: `power-${id}-at-limit`, group: G, boundary: `${label} = ${lim} dBm (module covered)`, calibration: c.calibration }, c.pass.snap);
      rec('plan', { id: `power-${id}-0p01-over`, group: G, boundary: `${label} 0.01 dB over (reduce power first)` }, (await build(c.pass.v + 0.01)).snap);
    }
    // exposure sum with co-location: on 1.0 (covered) vs over (Class II for each simultaneous radio)
    {
      const build = async (pwr) => ({ v: pwr, snap: await run(ctx, (() => { const r = P(); r[0].pwr = pwr; return r; })(), { ...PLAN_CTL, dist: '10' }) });
      const c = await calibrateMax(build, (s) => s.plan.exp.sum, 1, 0, 40);
      rec('plan', { id: 'exposure-sum-at-limit', group: G, boundary: 'mobile 10 cm, co-located (5 cm apart): sum = 1', calibration: c.calibration }, c.pass.snap);
      rec('plan', { id: 'exposure-sum-0p01db-over', group: G, boundary: 'HaLow +0.01 dB: sum over 1, co-located radios need Class II' }, (await build(c.pass.v + 0.01)).snap);
      const over = (await build(c.pass.v + 0.01)).v;
      rec('plan', { id: 'exposure-over-spacing-19p99', group: G, boundary: 'sum over 1, antennas 19.99 cm apart (co-located)' }, (await (async () => ({ snap: await run(ctx, (() => { const r = P(); r[0].pwr = over; return r; })(), { ...PLAN_CTL, dist: '10', spacing: '19.99' }) }))()).snap);
      rec('plan', { id: 'exposure-over-spacing-20', group: G, boundary: 'sum over 1, antennas 20 cm apart (not co-located: no Class II reason)' }, (await (async () => ({ snap: await run(ctx, (() => { const r = P(); r[0].pwr = over; return r; })(), { ...PLAN_CTL, dist: '10', spacing: '20' }) }))()).snap);
    }
    await done(ctx);
  }

  await browser.close();

  /* ---------------- write ---------------- */
  const meta = (which) => ({ generator: 'scripts/capture_coloc.js', page: PAGES[which], status: 'review', limitsVersion: LIMITS_VERSION, sources: SOURCES,
    captured: 'Playwright, headless Chromium, file://; radios set in the page closure, full-precision values read from it via CDP' });
  for (const which of ['im', 'mpe', 'plan']) {
    fs.writeFileSync(path.join(OUT, `coloc_${which}.json`), JSON.stringify({ meta: meta(which), cases: book[which] }, null, 1) + '\n');
  }
  fs.writeFileSync(path.join(OUT, 'CASES.md'), casesMd(meta('im'), book));
  console.log(`captured im ${book.im.length}, mpe ${book.mpe.length}, plan ${book.plan.length} cases → ${path.relative(ROOT, OUT)}/`);
})().catch((e) => { console.error(e); process.exit(1); });

/* ---------------- CASES.md ---------------- */
function casesMd(meta, book) {
  const n = (v, d = 4) => (v === null || v === undefined ? '—' : v === 'Infinity' ? '∞' : typeof v === 'number' ? (Number.isInteger(v) ? String(v) : v.toFixed(d)) : String(v));
  const card = (x) => (typeof x === 'string' ? x : `${x.text} (${x.cls})`);
  const rname = (r) => `${C.TECH[r.tech].label}${C.TECH[r.tech].tx ? (r.on === false ? ' off' : r.whole ? ' whole band' : ` ${+r.fc.toFixed(6)}/${r.bw}`) : ''}`;
  const L = [];
  L.push('# Co-location golden cases (legacy `tools/coloc-im`, `coloc-mpe`, `coloc-plan`)', '');
  L.push(`Generated by \`${meta.generator}\` (manifest status \`review\` for all three pages), limits ${meta.limitsVersion}. Do not edit by hand; rerun the script.`, '');
  L.push('Full-precision values are in `coloc_im.json`, `coloc_mpe.json` and `coloc_plan.json`; this file shows them to 4 decimals. Each case is a radio list plus page controls, set in the page closure; the page computes everything itself.', '');
  L.push('## What the pages judge', '',
    '| Page | Card / column | Value | Verdict on the page |', '|---|---|---|---|',
    '| coloc-im | Severity per product | range vs §15.205 restricted bands (from 30 MHz, edges inclusive) and the host receive bands | "FCC: restricted" / "Desense" / "Clear" (classification) |',
    '| coloc-im | In restricted bands | count of products with a restricted hit | red if > 0, green if 0 |',
    '| coloc-im | On host receivers | count of products on a receiver | green if 0, otherwise neutral |',
    '| coloc-im | Products computed | count | not judged |',
    '| coloc-mpe | Ratio column | S / MPE (mobile), max(conducted, ERP) / P_th or SAR / 1.6 (portable) | red if > 1 |',
    '| coloc-mpe | Sum of ratios, Result | Σ ratios | PASS if ≤ 1 |',
    '| coloc-mpe | Minimum separation, Largest contributor | √(sum at 1 cm), top ratio | not judged |',
    '| coloc-plan | Path per radio | own design → full; module: gain > grant, other antenna type, portable use with a mobile grant, co-located with exposure sum > 1, LTE/CBRS radiated power > limit → Class II | one path per radio (merged reasons) |',
    '| coloc-plan | Radios needing certification work | count of non-"ok" paths | red if > 0 |',
    '| coloc-plan | RF exposure | Σ ratios (whole bands) | PASS if ≤ 1 |',
    '| coloc-plan | Test matrix | rows of text | not judged |', '');
  L.push('## Checklist', '',
    '- [x] Every judged check has a boundary pair. Restricted band: product edge on the band edge (hit) and 1 kHz clear (`restricted-*`, harmonic and IM). Host receiver: on GNSS L1\'s edge and 1 kHz clear (`rx-l1-*`). The 30 MHz floor and the §15.33 40 GHz cap (`floor-30mhz-*`, `cap-40ghz-*`). Exposure sum and a single ratio on 1.0 and 0.01 dB over, mobile and portable (`*-at-limit`, `*-0p01db-over`); measured SAR 1.6 / 1.61 W/kg; the P_th distance range 40 / 40.01 cm. Plan: gain equal to the grant and 0.01 dB over, LTE B13 ERP / B2 EIRP / CBRS EUD EIRP (10 and 20 MHz) on the limit and 0.01 dB over, exposure sum on 1 and over, antenna spacing 19.99 / 20 cm.',
    '- [x] Every technology, bandwidth class and band the pages distinguish: every transmitting preset (`every-tx-tech-*`, `edge-*` for HaLow 1/8 MHz, Wi-Fi 2.4 20/40 MHz, Wi-Fi 5 GHz 80 MHz, LTE B13, B71, B2, CBRS 10/20 MHz), every LTE band in the plan (`every-lte-band`), mobile and portable, module and own design, mains and not.',
    '- [x] Channels at both band edges plus mid-band (`edge-*-low|mid|high`), and channels outside the band (`outside-halow-*`).',
    '- [x] Span too short: not applicable (no traces). The equivalent "data not covered" cases are the P_th range (`portable-40p01cm-out-of-range`) and the clamped distances (`portable-0p4cm-clamped`, `mobile-0cm-becomes-20`).',
    '- [x] Every page known-answer test: coloc-im 8, coloc-mpe 7, coloc-plan 6 (`page-test-*`), plus the states inside them.',
    '- [x] Gaps listed below.', '');
  L.push('## Gaps', '',
    '- **Channel containment is never checked.** The pages accept any channel centre (`outside-halow-901`, `outside-halow-927p501` compute products for channels outside 902–928 MHz). The Wi-Fi 5 GHz preset spans 5150–5850 MHz, including 5350–5470 MHz where no U-NII device may transmit.',
    '- **§15.205 is applied to licensed-only products.** LTE/CBRS harmonics and LTE + CBRS intermod are flagged "FCC: restricted" and counted red (`licensed-b13-harmonic`, `licensed-lte-cbrs`, every LTE/CBRS `edge-*` case). §15.205 is a Part 15 rule; licensed spurious emissions are judged against the −13 dBm masks (§2.1051, §2.1053).',
    '- **Licensed products are not cut at 40 GHz.** The page continues LTE/CBRS-only products to the 10th harmonic; §2.1057(a)(1) also stops at 40 GHz below 10 GHz. Not reachable: with harmonics ≤ 10 no LTE/CBRS-only product exceeds 37 GHz.',
    '- **Restricted bands below 30 MHz are not modelled.** Products under 30 MHz are dropped (`floor-30mhz-dropped`); §15.205 lists bands from 90 kHz.',
    '- **The GNSS receiver always has L1 and L5.** There is no way to say a product has an L1-only receiver.',
    '- **Distances are clamped.** Below 0.5 cm the page uses 0.5 cm; 0 or empty becomes 20 cm (`portable-0p4cm-clamped`, `mobile-0cm-becomes-20`).',
    '- **Duty cycle, power and gain default to preset values.** Every radio row starts from typical module values (duty 100 %).',
    '- **Outside the P_th range the ratio is ∞** (`portable-40p01cm-out-of-range`): "SAR evaluation needed". The page does not offer the §1.1307(b)(3)(i)(A) 1 mW or (C) Table 1 ERP exemptions.',
    '- **MPE below 300 MHz cannot be reached from the pages** (GitHub issue #2): no preset transmits below 663 MHz.',
    '- **The plan merges verdicts.** One path per radio folds antenna gain, antenna type, use condition, co-location exposure and licensed power into one label. Own designs skip the licensed power check. The LTE limit is always the band\'s portable value and CBRS always EUD.',
    '- **Plan inputs default.** Grant gain = preset gain + 1 dB, same antenna type, mobile grant, mains powered.',
    '- **Display rounding.** Ranges to 0.1 MHz, sums to 3 decimals, ratios to 3; verdicts use full precision.', '');
  const groups = (list) => [...new Set(list.map((c) => c.group))];
  L.push('## coloc-im', '');
  for (const g of groups(book.im)) {
    L.push(`### ${g[0].toUpperCase() + g.slice(1)}`, '');
    L.push('| Case | Radios (MHz centre/bw) | Harmonics, 5th | Products | In restricted (card) | On receivers | First restricted hit |', '|---|---|---|---|---|---|---|');
    for (const c of book.im.filter((x) => x.group === g)) {
      const hit = c.products.find((p) => p.sev === 2);
      L.push(`| \`${c.id}\` | ${c.radios.map(rname).join(', ')} | ${c.controls.hmax}${c.controls.im5 ? ', yes' : ''} | ${c.products.length} | ${card(c.display.mR)} | ${card(c.display.mX)} | ${hit ? `${hit.label} ${n(hit.rng[0], 3)}–${n(hit.rng[1], 3)}` : '—'} |`);
    }
    L.push('');
    const notes = book.im.filter((x) => x.group === g && (x.boundary || x.note || x.pageTest));
    for (const c of notes) L.push(`- \`${c.id}\`: ${[c.pageTest && `page test "${c.pageTest.name}" → ok (${c.pageTest.detail})`, c.boundary, c.note].filter(Boolean).join('; ')}`);
    if (notes.length) L.push('');
  }
  L.push('## coloc-mpe', '');
  for (const g of groups(book.mpe)) {
    L.push(`### ${g[0].toUpperCase() + g.slice(1)}`, '');
    L.push('| Case | Radios (pwr/gain/duty) | Use, cm | Ratios | Sum | Result card | Min. separation |', '|---|---|---|---|---|---|---|');
    for (const c of book.mpe.filter((x) => x.group === g)) {
      const rs = c.radios.map((r) => `${C.TECH[r.tech].label}${r.on ? '' : ' off'} ${n(r.pwr, 4)}/${r.gain}/${r.duty}${r.sar ? `, SAR ${r.sar}` : ''}`).join('; ');
      L.push(`| \`${c.id}\` | ${rs} | ${c.controls.mode}, ${c.controls.dist} | ${c.res.rows.map((x) => n(x.ratio)).join(', ') || '—'} | ${n(c.res.sum, 6)} | ${card(c.display.mRes)} | ${c.display.mMin} |`);
    }
    L.push('');
    const notes = book.mpe.filter((x) => x.group === g && (x.boundary || x.note || x.pageTest || x.calibration));
    for (const c of notes) L.push(`- \`${c.id}\`: ${[c.pageTest && `page test "${c.pageTest.name}" → ok (${c.pageTest.detail})`, c.boundary, c.note, c.calibration && `calibrated: passing value ${c.calibration.passingValue}, next failing ${c.calibration.nextFailingValue}`].filter(Boolean).join('; ')}`);
    if (notes.length) L.push('');
  }
  L.push('## coloc-plan', '');
  for (const g of groups(book.plan)) {
    L.push(`### ${g[0].toUpperCase() + g.slice(1)}`, '');
    L.push('| Case | Radios | Use, cm, spacing, mains | Paths | Exposure sum | Co-located | IM pairs | Matrix rows |', '|---|---|---|---|---|---|---|---|');
    for (const c of book.plan.filter((x) => x.group === g)) {
      const k = c.controls;
      L.push(`| \`${c.id}\` | ${c.radios.map((r) => C.TECH[r.tech].label + (r.impl === 'own' ? ' (own)' : '')).join(', ')} | ${k.use}, ${k.dist}, ${k.spacing}, ${k.mains ? 'mains' : 'no mains'} | ${c.plan.paths.map((p) => p.kind).join(', ')} | ${n(c.plan.exp.sum, 6)} | ${c.plan.coloc ? 'yes' : 'no'} | ${c.plan.pairs} | ${c.plan.rows.length} |`);
    }
    L.push('');
    const notes = book.plan.filter((x) => x.group === g && (x.boundary || x.note || x.pageTest || x.calibration));
    for (const c of notes) L.push(`- \`${c.id}\`: ${[c.pageTest && `page test "${c.pageTest.name}" → ok (${c.pageTest.detail})`, c.boundary, c.note, c.calibration && `calibrated: passing value ${c.calibration.passingValue}, next failing ${c.calibration.nextFailingValue}`].filter(Boolean).join('; ')}`);
    if (notes.length) L.push('');
  }
  return L.join('\n');
}
