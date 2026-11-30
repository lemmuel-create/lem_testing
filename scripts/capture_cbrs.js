#!/usr/bin/env node
/*
 * Capture CBRS golden cases from legacy/rf-lab/tools/cbrs-mask (status `review`) in headless Chromium.
 *
 * The page has no trace loader: it always simulates. Two kinds of case are captured:
 *   - sim:      the page's own simulation, driven through its controls (class, bandwidth, position, power,
 *               shoulder, PAPR, gain, loss). The exact JS trace is stored in traces.json.
 *   - injected: a piecewise-constant trace built here (exact by construction: integer-kHz grid, fixed
 *               levels) is returned in place of the page's RF.math.simulateSignal result. The page's own
 *               measure()/update() then judge it. Used for exact mask / ACLR / short-span boundaries.
 *               The trace spec is stored in traces.json; Python rebuilds it bit-for-bit.
 *
 * Results are read at full precision from the page's closure (res, maskLimit) through the Chrome
 * DevTools Protocol: [[Scopes]] of a registered RF.test function. Nothing in legacy/ is modified.
 *
 * Boundary pairs are calibrated: the case is run, the judged quantity read, and one input (antenna
 * gain, or an injected level) shifted so the quantity lands on the limit (pass side) and 0.01 past it.
 *
 * Usage:  node scripts/capture_cbrs.js    (writes tests/golden/cbrs/{cbrs_mask,mask_limits,traces}.json
 *                                         and tests/golden/cbrs/CASES.md)
 * Needs:  npm install && npx playwright install chromium   in legacy/rf-lab
 */
'use strict';
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');

const ROOT = path.resolve(__dirname, '..');
const LEGACY = path.join(ROOT, 'legacy', 'rf-lab');
const { chromium } = require(path.join(LEGACY, 'node_modules', 'playwright'));
const OUT = path.join(ROOT, 'tests', 'golden', 'cbrs');
const PAGE = 'legacy/rf-lab/tools/cbrs-mask/index.html';
const sha = (p) => crypto.createHash('sha256').update(fs.readFileSync(path.join(ROOT, p))).digest('hex');
const SOURCES = Object.fromEntries(
  [PAGE, 'legacy/rf-lab/shared/rfmath.js', 'legacy/rf-lab/shared/limits.js'].map((p) => [p, sha(p)])
);

// limits used to place cases (read from limits.js in Node, the same file the page loads)
const vm = require('vm');
const sandbox = {}; sandbox.window = sandbox; vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(path.join(LEGACY, 'shared', 'rfmath.js'), 'utf8'), sandbox);
vm.runInContext(fs.readFileSync(path.join(LEGACY, 'shared', 'limits.js'), 'utf8'), sandbox);
const C = sandbox.RF.limits.fcc.cbrs;
const LIMITS_VERSION = sandbox.RF.limits.version;

/* ---------------- page instrumentation ---------------- */
// Wrap RF.math.simulateSignal: record the trace the page measures, or return an injected one.
const RECORDER = () => {
  const cap = (window.__cap = { sim: null });
  const RFo = {};
  let math;
  Object.defineProperty(RFo, 'math', {
    configurable: true, enumerable: true, get: () => math,
    set(api) {
      const w = { ...api };
      w.simulateSignal = (o) => {
        const inj = window.__inject;
        const t = inj ? { f: Float64Array.from(inj.f), a: Float64Array.from(inj.a), rbw: inj.rbw } : api.simulateSignal(o);
        cap.sim = { opts: { ...o }, injected: !!inj };
        cap.trace = t;
        return t;
      };
      math = w;
    }
  });
  window.RF = RFo;
};

const DEFAULTS = { cls: 'eud', bw: 20, pos: 'mid', pwr: 20, lin: -40, papr: 8, gain: 2, loss: 0.5 };
const CONTROL_ORDER = ['cls', 'bw', 'pos', 'pwr', 'lin', 'papr', 'gain', 'loss'];
const CARDS = ['mObw', 'mObwN', 'mPow', 'mPowN', 'mEirp', 'mEirpN', 'mMask', 'mMaskN', 'mPaprL', 'mPapr', 'mPaprN', 'mSas', 'mSasN', 'clsNote'];

async function openPage(browser) {
  const page = await browser.newPage({ viewport: { width: 1300, height: 1000 } });
  const errors = [];
  page.on('pageerror', (e) => errors.push(e.message));
  page.on('console', (m) => { if (m.type() === 'error') errors.push(m.text()); });
  await page.addInitScript(RECORDER);
  await page.goto('file://' + path.join(ROOT, PAGE));
  await page.waitForTimeout(150);
  const cdp = await page.context().newCDPSession(page);
  return { page, cdp, errors };
}

/** Closure variables of the page script, via [[Scopes]] of a registered RF.test function. */
async function closure(cdp) {
  const { result: fn } = await cdp.send('Runtime.evaluate', { expression: 'RF.tests[0].run' });
  const p = await cdp.send('Runtime.getProperties', { objectId: fn.objectId, ownProperties: false });
  const scopes = p.internalProperties.find((x) => x.name === '[[Scopes]]');
  const sp = await cdp.send('Runtime.getProperties', { objectId: scopes.value.objectId, ownProperties: true });
  for (const s of sp.result) {
    if (!s.value || !s.value.objectId) continue;
    const vars = await cdp.send('Runtime.getProperties', { objectId: s.value.objectId, ownProperties: true });
    const names = Object.fromEntries(vars.result.map((v) => [v.name, v.value]));
    if (names.res && names.maskLimit) return names;
  }
  throw new Error('page closure not found');
}

async function readRes(cdp) {
  const vars = await closure(cdp);
  const r = await cdp.send('Runtime.callFunctionOn', {
    objectId: vars.res.objectId, returnByValue: true,
    functionDeclaration: 'function(){ return JSON.stringify(this) }'
  });
  return JSON.parse(r.result.value);
}

async function setControls(page, ctl) {
  await page.evaluate(({ ctl, order }) => {
    for (const k of order) {
      if (!(k in ctl)) continue;
      const el = document.getElementById(k);
      el.value = String(ctl[k]);
    }
    document.getElementById('cls').dispatchEvent(new Event('change')); // one update() with every value set
  }, { ctl, order: CONTROL_ORDER });
}

async function snapshot(page, cdp) {
  const res = await readRes(cdp);
  const display = await page.evaluate((ids) => Object.fromEntries(ids.map((k) => {
    const el = document.getElementById(k);
    const cls = el.classList.contains('pass') ? 'pass' : el.classList.contains('fail') ? 'fail' : null;
    return [k, cls ? { text: el.textContent, cls } : el.textContent];
  })), CARDS);
  const controls = await page.evaluate((order) => Object.fromEntries(order.map((k) => [k, document.getElementById(k).value])), CONTROL_ORDER);
  const cap = await page.evaluate(() => ({ sim: window.__cap.sim, f: Array.from(window.__cap.trace.f), a: Array.from(window.__cap.trace.a), rbw: window.__cap.trace.rbw }));
  return { res, display, controls, cap };
}

/** Run one configuration on an open page and snapshot it. */
async function runConfig(ctx, ctl, inject) {
  await ctx.page.evaluate((inj) => { window.__inject = inj; }, inject || null);
  await setControls(ctx.page, { ...DEFAULTS, ...ctl });
  return snapshot(ctx.page, ctx.cdp);
}

/* ---------------- geometry and injected traces ---------------- */
function geometry(bw, pos) {
  const b = C.band;
  const fc = pos === 'low' ? b.loMHz + bw / 2 : pos === 'high' ? b.hiMHz - bw / 2 : (b.loMHz + b.hiMHz) / 2;
  return { W: bw, fc, lo: fc - bw / 2, hi: fc + bw / 2 };
}
const FLOOR = -150; // dBm per RBW
const IN_BAND = 10; // dBm per RBW (keeps mask spurs outside the 26 dB EBW)
const INJ_RBW = 30e3;
const kHz = (mhz) => Math.round(mhz * 1000);
/**
 * Piecewise-constant trace on an integer-kHz grid (10 kHz step). segments: [{fromMHz, toMHz, level}]
 * (inclusive, later segments win). f[i] = (startK + 10·i) / 1000 exactly.
 */
function buildTrace(spec) {
  const n = (spec.stopK - spec.startK) / spec.stepK + 1;
  const f = new Array(n), a = new Array(n);
  for (let i = 0; i < n; i++) {
    const k = spec.startK + spec.stepK * i;
    f[i] = k / 1000;
    let lv = spec.floor;
    for (const s of spec.segments) if (k >= s.fromK && k <= s.toK) lv = s.level;
    a[i] = lv;
  }
  return { f, a, rbw: spec.rbw };
}
function injSpec(bw, pos, padMHz, extra = []) {
  const g = geometry(bw, pos);
  return {
    kind: 'piecewise', startK: kHz(g.lo - padMHz), stopK: kHz(g.hi + padMHz), stepK: 10, rbw: INJ_RBW, floor: FLOOR,
    segments: [{ fromK: kHz(g.lo + 0.5), toK: kHz(g.hi - 0.5), level: IN_BAND, role: 'in-band' },
      ...extra.map((s) => ({ fromK: kHz(s.fromMHz), toK: kHz(s.toMHz), level: s.level, role: s.role }))]
  };
}

/* ---------------- float helpers ---------------- */
const buf = new DataView(new ArrayBuffer(8));
function nextToward(x, dir) { // dir -1 / +1: adjacent double
  if (x === 0) return dir * Number.MIN_VALUE;
  buf.setFloat64(0, x);
  let b = buf.getBigUint64(0);
  b += ((x > 0) === (dir > 0)) ? 1n : -1n;
  buf.setBigUint64(0, b);
  return buf.getFloat64(0);
}

/* ---------------- calibration ---------------- */
/**
 * Find input value v so that metric(v) sits on the limit on the passing side.
 * metric moves with v by slope ±1. sense 'max': pass when metric <= lim; 'min': pass when metric >= lim.
 * Returns { v, snap }.
 */
async function calibrate(ctx, build, readMetric, lim, sense, slope, v0) {
  const pass = (m) => (sense === 'max' ? m <= lim : m >= lim);
  const dir = (sense === 'max' ? -1 : 1) * Math.sign(slope); // direction of v that moves toward passing
  const at = async (v) => { const snap = await build(v); return { v, snap, m: readMetric(snap) }; };
  let cur = await at(v0);
  for (let i = 0; i < 6; i++) { // Newton (the metric moves ~1:1 with v)
    cur = await at(cur.v + (lim - cur.m) / slope);
    if (pass(cur.m) && Math.abs(cur.m - lim) < 1e-9) return { ...cur, calibration: { limit: lim, passing: cur.m } };
  }
  // bracket the limit, then bisect to the last passing value
  let p = pass(cur.m) ? cur : null, f = pass(cur.m) ? null : cur;
  for (let step = 1e-9; !(p && f); step *= 2) {
    const probe = await at(cur.v + (p ? -dir : dir) * step);
    if (pass(probe.m)) p = p || probe; else f = f || probe;
    if (step > 1) throw new Error(`calibration could not bracket the limit (metric ${cur.m}, limit ${lim})`);
  }
  let exhausted = false;
  for (let i = 0; i < 200; i++) {
    const mid = (p.v + f.v) / 2;
    if (mid === p.v || mid === f.v) { exhausted = true; break; }
    const probe = await at(mid);
    if (pass(probe.m)) p = probe; else f = probe;
    if (Math.abs(p.m - lim) < 1e-12) break;
  }
  // The page's window power is a difference of running prefix sums, so above a strong in-band signal the
  // judged quantity is quantized (1e-7…1e-5 dB). When bisection reaches adjacent inputs, the closest
  // passing value the page can produce is accepted; the next failing value is recorded with it.
  if (!(pass(p.m) && (Math.abs(p.m - lim) < 1e-9 || exhausted) && Math.abs(p.m - lim) < 1e-3)) {
    throw new Error(`calibration failed (metric ${p.m}, limit ${lim})`);
  }
  p.calibration = { limit: lim, passing: p.m, nextFailing: f.m };
  return p;
}

/* ---------------- case recording ---------------- */
const TRACES = {};
const traceKey = (f, a) => crypto.createHash('sha256').update(Buffer.from(Float64Array.from(f).buffer)).update(Buffer.from(Float64Array.from(a).buffer)).digest('hex');
function record(c, snap, spec) {
  const key = traceKey(snap.cap.f, snap.cap.a);
  if (spec) {
    const rebuilt = buildTrace(spec);
    if (traceKey(rebuilt.f, rebuilt.a) !== key) throw new Error(`${c.id}: injected trace mismatch`);
    TRACES[key] = { ...spec, points: rebuilt.f.length };
  } else TRACES[key] = { kind: 'sim', rbw: snap.cap.rbw, simulateSignal: snap.cap.sim.opts, f: snap.cap.f, a: snap.cap.a };
  return {
    id: c.id, group: c.group, ...(c.note ? { note: c.note } : {}), ...(c.boundary ? { boundary: c.boundary } : {}),
    ...(c.calibration ? { calibration: c.calibration } : {}),
    mode: spec ? 'injected' : 'sim', controls: snap.controls, trace: { sha256: key, points: snap.cap.f.length },
    geometry: geometry(+snap.controls.bw, snap.controls.pos), res: snap.res, display: snap.display,
    ...(c.knownAnswer ? { knownAnswer: c.knownAnswer } : {})
  };
}

/* ---------------- run ---------------- */
(async () => {
  fs.mkdirSync(OUT, { recursive: true });
  const browser = await chromium.launch();
  const cases = [];
  const classes = Object.keys(C.classes); // eud, catA, catB
  const lim10 = (cls) => C.classes[cls].eirpDbmPer10MHz;
  const psdLim = (cls) => C.classes[cls].psdDbmPerMHz;
  const fresh = async () => openPage(browser);
  const done = async (ctx) => { if (ctx.errors.length) throw new Error('JS errors: ' + ctx.errors.join(' | ')); await ctx.page.close(); };

  // 1. the page's 7 RF.test.add known-answer cases, run in page order on one page
  {
    const ctx = await fresh();
    const names = await ctx.page.evaluate(() => RF.tests.map((t) => t.name));
    if (names.length !== 7) throw new Error(`expected 7 page tests, found ${names.length}`);
    for (let i = 0; i < names.length; i++) {
      const r = await ctx.page.evaluate((i) => RF.tests[i].run(), i);
      if (!r.ok) throw new Error(`page test failed: ${names[i]} ${r.detail}`);
      const snap = await snapshot(ctx.page, ctx.cdp);
      cases.push({ ...record({ id: `page-test-${i + 1}`, group: 'page known-answer tests', knownAnswer: names[i] }, snap), pageTest: { name: names[i], ok: r.ok, detail: r.detail } });
    }
    await done(ctx);
  }

  // 2. defaults for every class × bandwidth (mid channel), and every class at the band edges (20 MHz)
  for (const cls of classes) for (const bw of C.bwsMHz) {
    const ctx = await fresh();
    cases.push(record({ id: `sim-${cls}-${bw}mhz-mid`, group: 'class × bandwidth (defaults)' }, await runConfig(ctx, { cls, bw, pos: 'mid' })));
    await done(ctx);
  }
  for (const cls of classes) for (const pos of ['low', 'high']) {
    const ctx = await fresh();
    cases.push(record({ id: `sim-${cls}-20mhz-${pos}`, group: 'band-edge channels (defaults)' }, await runConfig(ctx, { cls, bw: 20, pos })));
    await done(ctx);
  }
  {
    const ctx = await fresh();
    cases.push(record({ id: 'sim-catA-20mhz-low-30dbm-35dbc', group: 'band-edge channels (defaults)', note: 'state inside page test 7 (mask fails)' },
      await runConfig(ctx, { cls: 'catA', bw: 20, pos: 'low', pwr: 30, lin: -35 })));
    await done(ctx);
  }

  // 3. EIRP per 10 MHz boundary pairs: antenna gain (loss 0) tuned so max EIRP in any 10 MHz = limit
  for (const cls of classes) for (const bw of C.bwsMHz) {
    const ctx = await fresh();
    const lim = lim10(cls), pwr = Math.min(45, Math.round((lim - 6) * 2) / 2);
    const build = (gain) => runConfig(ctx, { cls, bw, pos: 'mid', pwr, gain, loss: 0 });
    const { v: gain, snap, calibration } = await calibrate(ctx, build, (s) => s.res.e10, lim, 'max', 1, 0);
    cases.push(record({ calibration, id: `eirp-${cls}-${bw}mhz-at-limit`, group: 'EIRP per 10 MHz boundary', boundary: `max EIRP in any 10 MHz = ${lim} dBm (limit), passes the EIRP part` }, snap));
    const over = await build(gain + 0.01);
    cases.push(record({ id: `eirp-${cls}-${bw}mhz-0p01-over`, group: 'EIRP per 10 MHz boundary', boundary: `0.01 dB over ${lim} dBm` }, over));
    await done(ctx);
  }

  // 4. PSD per MHz boundary pairs (CBSD), and EUD (PSD shown nowhere, not judged)
  for (const cls of ['catA', 'catB']) {
    const ctx = await fresh();
    const lim = psdLim(cls), pwr = Math.min(45, Math.round((lim + 6) * 2) / 2);
    const build = (gain) => runConfig(ctx, { cls, bw: 20, pos: 'mid', pwr, gain, loss: 0 });
    const { v: gain, snap, calibration } = await calibrate(ctx, build, (s) => s.res.e1, lim, 'max', 1, 0);
    cases.push(record({ calibration, id: `psd-${cls}-20mhz-at-limit`, group: 'PSD per MHz boundary', boundary: `max EIRP in any 1 MHz = ${lim} dBm/MHz` }, snap));
    cases.push(record({ id: `psd-${cls}-20mhz-0p01-over`, group: 'PSD per MHz boundary', boundary: `0.01 dB over ${lim} dBm/MHz` }, await build(gain + 0.01)));
    await done(ctx);
  }
  {
    const ctx = await fresh();
    cases.push(record({ id: 'psd-eud-20mhz-not-judged', group: 'PSD per MHz boundary', note: 'EUD: page computes e1 but has no PSD limit' },
      await runConfig(ctx, { cls: 'eud', bw: 20, pos: 'mid', pwr: 30, gain: 10, loss: 0 })));
    await done(ctx);
  }

  // 5. Emission mask boundary pairs at every tier (injected spurs: 2 MHz plateaus measured in 1 MHz,
  //    or a 0.25 MHz plateau in the first MHz measured in 1 % of the 26 dB EBW)
  const tiers = [
    { id: 'catA-20-mid-near', cls: 'catA', bw: 20, pos: 'mid', spur: (g) => [g.hi + 5, g.hi + 7], tier: '−13 dBm/MHz within 10 MHz (CBSD)' },
    { id: 'catA-20-mid-far', cls: 'catA', bw: 20, pos: 'mid', spur: (g) => [g.lo - 22, g.lo - 20], tier: '−25 dBm/MHz beyond 10 MHz' },
    { id: 'catA-20-low-near', cls: 'catA', bw: 20, pos: 'low', spur: (g) => [g.lo - 6, g.lo - 4], tier: '−13 dBm/MHz within 10 MHz, lowest channel' },
    { id: 'catA-20-low-below3540', cls: 'catA', bw: 20, pos: 'low', spur: () => [3533, 3535], tier: '−25 dBm/MHz below 3540 MHz' },
    { id: 'catA-20-low-below3530', cls: 'catA', bw: 20, pos: 'low', spur: () => [3520, 3522], tier: '−40 dBm/MHz below 3530 MHz' },
    { id: 'catA-20-high-near', cls: 'catA', bw: 20, pos: 'high', spur: (g) => [g.hi + 4, g.hi + 6], tier: '−13 dBm/MHz within 10 MHz, highest channel' },
    { id: 'catA-20-high-above3710', cls: 'catA', bw: 20, pos: 'high', spur: () => [3713, 3715], tier: '−25 dBm/MHz above 3710 MHz' },
    { id: 'catA-20-high-above3720', cls: 'catA', bw: 20, pos: 'high', spur: () => [3726, 3728], tier: '−40 dBm/MHz above 3720 MHz' },
    { id: 'eud-5-mid-near', cls: 'eud', bw: 5, pos: 'mid', spur: (g) => [g.lo - 4, g.lo - 2], tier: '−13 dBm/MHz within B = 5 MHz (EUD)' },
    { id: 'eud-5-mid-beyond-B', cls: 'eud', bw: 5, pos: 'mid', spur: (g) => [g.lo - 9.5, g.lo - 7.5], tier: '−25 dBm/MHz beyond B (EUD; a CBSD would get −13 here)' },
    { id: 'eud-20-low-below3540', cls: 'eud', bw: 20, pos: 'low', spur: () => [3534, 3536], tier: '−25 below 3540 inside the EUD near zone (near rule alone would give −13)' },
    { id: 'eud-20-low-below3530', cls: 'eud', bw: 20, pos: 'low', spur: () => [3524, 3526], tier: '−40 dBm/MHz below 3530 MHz (EUD)' },
    { id: 'eud-20-high-above3710', cls: 'eud', bw: 20, pos: 'high', spur: () => [3714, 3716], tier: '−25 above 3710 inside the EUD near zone' },
    { id: 'catA-20-mid-first-mhz', cls: 'catA', bw: 20, pos: 'mid', spur: (g) => [g.hi + 0.2, g.hi + 0.45], tier: '−13 dBm/MHz in the first 1 MHz, measured in 1 % of the 26 dB EBW (§96.41(e)(3))', firstMhz: true }
  ];
  for (const t of tiers) {
    const ctx = await fresh();
    const g = geometry(t.bw, t.pos), [s0, s1] = t.spur(g);
    const spec = (level) => injSpec(t.bw, t.pos, 35, [{ fromMHz: s0, toMHz: s1, level, role: 'spur' }]);
    const build = async (level) => runConfig(ctx, { cls: t.cls, bw: t.bw, pos: t.pos }, buildTrace(spec(level)));
    // margin = limit − level; raising the spur level by x lowers the margin by x
    const { v: level, snap, calibration } = await calibrate(ctx, build, (s) => s.res.worst.margin, 0, 'min', -1, -60);
    const at = snap.res.worst.at;
    if (at < Math.min(s0, s1) - 0.6 || at > Math.max(s0, s1) + 0.6) throw new Error(`${t.id}: worst point ${at} not on the spur`);
    if (t.firstMhz && snap.res.worst.mbw !== snap.res.nearBw) throw new Error(`${t.id}: first-MHz window not used`);
    cases.push(record({ calibration, id: `mask-${t.id}-at-limit`, group: 'emission mask boundary', boundary: `${t.tier}: worst margin 0 (passes)` }, snap, spec(level)));
    const over = await build(level + 0.01);
    cases.push(record({ id: `mask-${t.id}-0p01-over`, group: 'emission mask boundary', boundary: `${t.tier}: 0.01 dB over` }, over, spec(level + 0.01)));
    await done(ctx);
  }

  // 6. short span: the far mask cannot be evaluated
  {
    const ctx = await fresh();
    const g = geometry(20, 'low');
    const spur = [{ fromMHz: 3520, toMHz: 3522, level: -40, role: 'spur' }]; // far over −40 dBm/MHz below 3530
    const full = injSpec(20, 'low', 35, spur), short = injSpec(20, 'low', 5, spur);
    cases.push(record({ id: 'span-full-far-spur-fails', group: 'trace span', note: '−40 tier violated at 3521 MHz; span 3515–3605 MHz' },
      await runConfig(ctx, { cls: 'catA', bw: 20, pos: 'low' }, buildTrace(full)), full));
    cases.push(record({ id: 'span-short-far-mask-not-evaluated', group: 'trace span', note: `same emissions, span ${g.lo - 5}–${g.hi + 5} MHz: the 3521 MHz spur is outside the trace; the page still reports a mask result` },
      await runConfig(ctx, { cls: 'catA', bw: 20, pos: 'low' }, buildTrace(short)), short));
    await done(ctx);
  }

  // 7. EUD ACLR ≥ 30 dB boundary pair (adjacent same-width channel above)
  {
    const ctx = await fresh();
    const g = geometry(20, 'mid');
    const spec = (level) => injSpec(20, 'mid', 35, [{ fromMHz: g.hi + 0.5, toMHz: g.hi + 20 - 0.5, level, role: 'adjacent channel' }]);
    const build = (level) => runConfig(ctx, { cls: 'eud', bw: 20, pos: 'mid' }, buildTrace(spec(level)));
    const { v: level, snap, calibration } = await calibrate(ctx, build, (s) => s.res.aclr, C.mask.eudAclrDb, 'min', -1, IN_BAND - 40);
    cases.push(record({ calibration, id: 'aclr-eud-20mhz-at-limit', group: 'EUD ACLR boundary', boundary: `ACLR = ${C.mask.eudAclrDb} dB (passes)` }, snap, spec(level)));
    cases.push(record({ id: 'aclr-eud-20mhz-0p01-under', group: 'EUD ACLR boundary', boundary: `ACLR 0.01 dB under ${C.mask.eudAclrDb} dB` }, await build(level + 0.01), spec(level + 0.01)));
    await done(ctx);
  }

  // 8. PAPR ≤ 13 dB (CBSD only)
  {
    const ctx = await fresh();
    for (const [id, cls, papr, b] of [
      ['papr-catA-13p00-passes', 'catA', 13, 'PAPR exactly 13.00 dB'], ['papr-catA-13p01-fails', 'catA', 13.01, 'PAPR 13.01 dB'],
      ['papr-catB-13p01-fails', 'catB', 13.01, 'PAPR 13.01 dB'], ['papr-eud-13p01-not-judged', 'eud', 13.01, 'EUD: PAPR not judged (card shows ACLR)']
    ]) cases.push(record({ id, group: 'PAPR', boundary: b }, await runConfig(ctx, { cls, bw: 20, pos: 'mid', papr })));
    await done(ctx);
  }

  // 9. maskLimit(f, g) at every frequency step (page-local helper, called through the closure)
  const maskRows = [];
  {
    const ctx = await fresh();
    const vars = await closure(ctx.cdp);
    const call = async (f, g, cls) => (await ctx.cdp.send('Runtime.callFunctionOn', {
      objectId: vars.maskLimit.objectId, returnByValue: true,
      functionDeclaration: 'function(f, lo, hi, W, cls){ return this(f, { lo, hi, W, cls: RF.limits.fcc.cbrs.classes[cls] }); }',
      arguments: [{ value: f }, { value: g.lo }, { value: g.hi }, { value: g.W }, { value: cls }]
    })).result.value;
    const near = (cls, W) => (C.classes[cls].cbsd ? C.mask.nearWithinMHz.cbsd : W);
    for (const cls of ['catA', 'eud']) for (const W of [5, 20]) for (const pos of ['low', 'mid', 'high']) {
      const g = geometry(W, pos), n = near(cls, W);
      const pts = [
        [g.lo, 'lower channel edge (inside)'], [g.hi, 'upper channel edge (inside)'],
        [g.lo - 0.001, '1 kHz below lower edge'], [g.hi + 0.001, '1 kHz above upper edge'],
        [g.lo - n, `exactly ${n} MHz below (near zone limit)`], [g.lo - n - 0.001, `${n} MHz + 1 kHz below`],
        [g.hi + n, `exactly ${n} MHz above`], [g.hi + n + 0.001, `${n} MHz + 1 kHz above`],
        [3540, '3540 MHz'], [3539.999, '3539.999 MHz'], [3530, '3530 MHz'], [3529.999, '3529.999 MHz'],
        [3710, '3710 MHz'], [3710.001, '3710.001 MHz'], [3720, '3720 MHz'], [3720.001, '3720.001 MHz']
      ];
      for (const [f, what] of pts) maskRows.push({ cls, bwMHz: W, pos, lo: g.lo, hi: g.hi, fMHz: f, what, limitDbmPerMHz: await call(f, { ...g }, cls) });
    }
    await done(ctx);
  }

  await browser.close();

  /* ---------------- write ---------------- */
  const meta = { generator: 'scripts/capture_cbrs.js', page: PAGE, status: 'review', limitsVersion: LIMITS_VERSION, sources: SOURCES,
    captured: 'Playwright, headless Chromium, file://; full-precision values read from the page closure via CDP',
    defaults: DEFAULTS, injectedTrace: 'piecewise-constant: f[i] = (startK + stepK·i)/1000 MHz; a = floor, overridden by each segment whose [fromK, toK] contains k (later wins); rbw Hz' };
  const write = (name, obj) => fs.writeFileSync(path.join(OUT, name), JSON.stringify(obj, null, 2) + '\n');
  write('cbrs_mask.json', { meta, cases });
  write('mask_limits.json', { meta: { ...meta, function: 'maskLimit(f, g) from the page script (null = inside the channel)' }, rows: maskRows });
  fs.writeFileSync(path.join(OUT, 'traces.json'), '{\n' + Object.keys(TRACES).sort().map((k) => `  ${JSON.stringify(k)}: ${JSON.stringify(TRACES[k])}`).join(',\n') + '\n}\n');
  fs.writeFileSync(path.join(OUT, 'CASES.md'), casesMd(meta, cases, maskRows));
  console.log(`captured ${cases.length} cases, ${maskRows.length} maskLimit rows, ${Object.keys(TRACES).length} traces → ${path.relative(ROOT, OUT)}/`);
})().catch((e) => { console.error(e); process.exit(1); });

/* ---------------- CASES.md ---------------- */
function casesMd(meta, cases, maskRows) {
  const n = (v, d = 4) => (v === null || v === undefined ? '—' : typeof v === 'number' ? (Number.isInteger(v) ? String(v) : v.toFixed(d)) : String(v));
  const card = (x) => (typeof x === 'string' ? x : `${x.text} (${x.cls})`);
  const verdict = (x) => (typeof x === 'string' ? (x === '–' ? 'not set' : 'not judged') : x.cls.toUpperCase());
  const L = [];
  L.push('# CBRS golden cases (legacy `tools/cbrs-mask`)', '');
  L.push(`Generated by \`${meta.generator}\` from \`${meta.page}\` (manifest status \`${meta.status}\`), limits ${meta.limitsVersion}. Do not edit by hand; rerun the script.`, '');
  L.push('Full-precision values are in `cbrs_mask.json`; this file shows them to 4 decimals. Traces are in `traces.json` (`sim` = the page simulation, stored exactly; `piecewise` = injected, rebuilt exactly from the spec).', '');
  L.push('## What the page judges', '',
    '| Card | Value | Verdict |', '|---|---|---|',
    '| Occupied bandwidth (99%) | OBW; note shows the 26 dB EBW and the near-edge RBW (1 % of EBW, min 1 kHz) | **not judged** |',
    '| Conducted power | channel power in [lo, hi]; note shows total EIRP = power + gain − loss | **not judged** (total EIRP is shown, never compared) |',
    '| Max EIRP in any 10 MHz | `e10` = max over a sliding 10 MHz window (every 4th point) of window power + gain − loss | PASS if `e10 ≤ class limit` **and** (CBSD) `e1 ≤ PSD limit`; one verdict for both |',
    '| Emission mask (§96.41(e)) | worst margin over every out-of-channel point (window 1 % of EBW within 1 MHz of the edge, 1 MHz beyond) | PASS if worst margin ≥ 0 |',
    '| PAPR (CBSD) / ACLR (EUD) | CBSD: the PAPR input; EUD: channel power − higher adjacent same-width channel | CBSD PAPR ≤ 13 dB; EUD ACLR ≥ 30 dB |',
    '| SAS and control | text | **not judged** |', '');
  L.push('## Gaps', '',
    '- **No trace loading on the page.** Every case is the page simulation or an *injected* trace: a piecewise-constant trace returned in place of `RF.math.simulateSignal`, which the page then measures and judges itself. There are no CSV-file cases because the page cannot load one.',
    '- **Total EIRP vs 23/30/47 + 10·log10(B/10): not captured as a page verdict.** The page judges the highest 10 MHz window (`e10`), not total EIRP against the bandwidth-scaled limit. Total EIRP (`res.eirpTotal`) is captured for every case but the page does not judge it. The scaled limit is only a page known-answer test (`page-test-1`, EUD 20 MHz = 26.01 dBm) and `tests/golden/core/formulas.json`.',
    '- **EIRP and PSD share one verdict.** On CBSD cases the EIRP card also includes PSD, so the `eirp-catA-*` / `eirp-catB-*` cases at the EIRP limit show FAIL (PSD over). This is structural: the CBSD PSD limit is the per-10 MHz limit minus 10 dB (20 = 30 − 10, 37 = 47 − 10), and a 10 MHz window holds at most 10× the densest 1 MHz, so `e1 ≥ e10 − 10` for any spectrum; at `e10` = limit only a perfectly flat spectrum could pass both. `e10` and `e1` are captured so the two parts can be checked separately (`e10 ≤ limit` holds on every `-at-limit` case).',
    '- **Channel inside 3550–3700 MHz: not captured.** The page only places channels at the lowest, middle and highest positions inside the band and never checks containment.',
    '- **EUD PSD and EUD PAPR: not judged** by the page (no limit); captured as values only (`psd-eud-20mhz-not-judged`, `papr-eud-13p01-not-judged`).',
    '- **Near-edge RBW 1 kHz minimum: not exercised.** `nearBw = max(1 % of the 26 dB EBW, 1 kHz)`; the EBW of every CBRS channel here is several MHz, so the 1 kHz floor never applies.',
    '- **Short spans are not flagged.** With a span ending 5 MHz past the channel (`span-short-far-mask-not-evaluated`) the page still reports a mask PASS although the −25/−40 dBm/MHz regions are not in the trace. Windows at the trace ends are also scaled up from partial coverage.',
    '- **\"At the limit\" means the closest passing value the page can produce.** Its 1 MHz / 10 MHz window powers are differences of running prefix sums, so above a strong in-band signal the judged level is quantized (about 1e-7 dB). For each calibrated \"at limit\" case, `calibration` in the JSON gives the passing value and the next failing value the page produced for adjacent inputs.',
    '- **Display rounding.** The EIRP card shows 2 decimals and the mask card 1 decimal; verdicts use full precision. Boundary cases at the limit read e.g. "+0.0 dB" or a margin of "0.00 dB".',
    '- **Page test 7** restores its settings before returning, so its snapshot shows the restored state; the failing state is captured separately as `sim-catA-20mhz-low-30dbm-35dbc`.', '');
  const groups = [...new Set(cases.map((c) => c.group))];
  for (const gname of groups) {
    L.push(`## ${gname[0].toUpperCase() + gname.slice(1)}`, '');
    L.push('| Case | Mode | Class / BW / pos | Inputs | OBW | 26 dB EBW | near RBW | Conducted | Total EIRP | e10 (EIRP/10 MHz) | e1 (EIRP/MHz) | ACLR | Mask worst (margin @ MHz, level / limit, window) | EIRP card | Mask card | PAPR/ACLR card |');
    L.push('|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|');
    for (const c of cases.filter((x) => x.group === gname)) {
      const r = c.res, k = c.controls, w = r.worst;
      const inputs = `pwr ${k.pwr}, shoulder ${k.lin}, PAPR ${k.papr}, gain ${n(+k.gain, 6)}, loss ${k.loss}`;
      const mask = w ? `${n(w.margin)} @ ${n(w.at)}, ${n(w.level)} / ${w.limit}, ${n(w.mbw / 1e3, 1)} kHz` : '—';
      L.push(`| \`${c.id}\` | ${c.mode} | ${k.cls} / ${k.bw} / ${k.pos} | ${inputs} | ${n(r.ob.bwHz / 1e6)} MHz | ${n(r.ebw.bwHz / 1e6)} MHz | ${n(r.nearBw / 1e3, 1)} kHz | ${n(r.pow)} | ${n(r.eirpTotal)} | ${n(r.e10)} | ${n(r.e1)} | ${n(r.aclr)} | ${mask} | ${verdict(c.display.mEirp)} | ${verdict(c.display.mMask)} | ${c.display.mPaprL}: ${verdict(c.display.mPapr)} |`);
    }
    L.push('');
    const notes = cases.filter((x) => x.group === gname && (x.boundary || x.note || x.knownAnswer || x.pageTest));
    if (notes.length) {
      for (const c of notes) L.push(`- \`${c.id}\`: ${[c.knownAnswer && `page test "${c.knownAnswer}" → ${c.pageTest.ok ? 'ok' : 'FAIL'} (${c.pageTest.detail})`, c.boundary, c.note].filter(Boolean).join('; ')}`);
      L.push('');
    }
    if (gname === 'emission mask boundary' || gname === 'trace span' || gname === 'EUD ACLR boundary') {
      L.push('Card text:', '');
      for (const c of cases.filter((x) => x.group === gname)) L.push(`- \`${c.id}\`: mask ${card(c.display.mMask)} — ${c.display.mMaskN}; ${c.display.mPaprL} ${card(c.display.mPapr)}`);
      L.push('');
    }
  }
  L.push('## maskLimit(f) at every frequency step', '', 'The page-local `maskLimit(f, g)` called directly (dBm/MHz; `null` = inside the channel). Within each class / bandwidth / position the rows step across the channel edges, the near-zone limit (10 MHz CBSD, B MHz EUD), and the §96.41(e)(2) frequencies.', '');
  L.push('| Class | BW | Pos | Channel | f (MHz) | Point | Limit |', '|---|---|---|---|---|---|---|');
  for (const m of maskRows) L.push(`| ${m.cls} | ${m.bwMHz} | ${m.pos} | ${m.lo}–${m.hi} | ${m.fMHz} | ${m.what} | ${m.limitDbmPerMHz === null ? 'null (in channel)' : m.limitDbmPerMHz} |`);
  L.push('');
  return L.join('\n');
}
