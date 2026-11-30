#!/usr/bin/env node
/*
 * Capture LTE golden cases from legacy/rf-lab/tools/lte-mask (status `review`) in headless Chromium.
 *
 * The page has no trace loader: it always simulates. Two kinds of case are captured:
 *   - sim:      the page's own simulation, driven through its controls (band, bandwidth, position, power,
 *               shoulder, PAPR, gain, loss). The exact JS trace is stored in traces.json.
 *   - injected: a piecewise-constant trace built here (exact by construction: integer-kHz grid, fixed
 *               levels) is returned in place of the page's RF.math.simulateSignal result. The page's own
 *               measure()/update() then judge it. Used for exact mask boundaries and short spans.
 *               The trace spec is stored in traces.json; Python rebuilds it bit-for-bit.
 *
 * Results are read at full precision from the page's closure (res) through the Chrome DevTools
 * Protocol: [[Scopes]] of a registered RF.test function. Nothing in legacy/ is modified.
 *
 * Boundary pairs are calibrated: the case is run, the judged quantity read, and one input (antenna
 * gain, or an injected level) shifted so the quantity lands on the limit (pass side) and 0.01 past it.
 *
 * Usage:  node scripts/capture_lte.js    (writes tests/golden/lte/{lte_mask,traces}.json and CASES.md)
 * Needs:  npm install && npx playwright install chromium   in legacy/rf-lab
 */
'use strict';
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');

const ROOT = path.resolve(__dirname, '..');
const LEGACY = path.join(ROOT, 'legacy', 'rf-lab');
const { chromium } = require(path.join(LEGACY, 'node_modules', 'playwright'));
const OUT = path.join(ROOT, 'tests', 'golden', 'lte');
const PAGE = 'legacy/rf-lab/tools/lte-mask/index.html';
const sha = (p) => crypto.createHash('sha256').update(fs.readFileSync(path.join(ROOT, p))).digest('hex');
const SOURCES = Object.fromEntries(
  [PAGE, 'legacy/rf-lab/shared/rfmath.js', 'legacy/rf-lab/shared/limits.js'].map((p) => [p, sha(p)])
);

// limits used to place cases (read from limits.js in Node, the same file the page loads)
const vm = require('vm');
const sandbox = {}; sandbox.window = sandbox; vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(path.join(LEGACY, 'shared', 'rfmath.js'), 'utf8'), sandbox);
vm.runInContext(fs.readFileSync(path.join(LEGACY, 'shared', 'limits.js'), 'utf8'), sandbox);
const LT = sandbox.RF.limits.fcc.lte;
const LIMITS_VERSION = sandbox.RF.limits.version;
const BANDS = Object.keys(LT.bands);
const maxBw = (band) => LT.bands[band].bwsMHz[LT.bands[band].bwsMHz.length - 1];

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

const DEFAULTS = { band: 'B66', bw: 20, pos: 'mid', pwr: 23, lin: -38, papr: 8, gain: 2, loss: 0.5 };
const CONTROL_ORDER = ['band', 'bw', 'pos', 'pwr', 'lin', 'papr', 'gain', 'loss'];
const CARDS = ['mObw', 'mObwN', 'mPow', 'mPowN', 'mRadL', 'mRad', 'mRadN', 'mMask', 'mMaskN', 'mPapr', 'mPaprN', 'mPart', 'mPartN', 'bandNote'];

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
    if (names.res && names.measure && names.windowPower) return names;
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
    const band = document.getElementById('band');
    band.value = String(ctl.band);
    band.dispatchEvent(new Event('change')); // fillBw() for the band
    for (const k of order) {
      if (k === 'band' || !(k in ctl)) continue;
      document.getElementById(k).value = String(ctl[k]);
    }
    document.getElementById('bw').dispatchEvent(new Event('change')); // one update() with every value set
  }, { ctl, order: CONTROL_ORDER });
  const got = await page.evaluate((order) => Object.fromEntries(order.map((k) => [k, document.getElementById(k).value])), CONTROL_ORDER);
  for (const k of CONTROL_ORDER) if (k in ctl && String(ctl[k]) !== got[k] && +ctl[k] !== +got[k]) throw new Error(`control ${k}: set ${ctl[k]}, page has ${got[k]}`);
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
/** Same, reading only the page result (used inside calibration loops). */
async function runLight(ctx, ctl, inject) {
  await ctx.page.evaluate((inj) => { window.__inject = inj; }, inject || null);
  await setControls(ctx.page, { ...DEFAULTS, ...ctl });
  return { res: await readRes(ctx.cdp) };
}

/* ---------------- geometry and injected traces ---------------- */
function geometry(band, bw, pos) {
  const b = LT.bands[band], W = +bw;
  const fc = pos === 'low' ? b.ulLoMHz + W / 2 : pos === 'high' ? b.ulHiMHz - W / 2 : (b.ulLoMHz + b.ulHiMHz) / 2;
  return { W, fc, lo: fc - W / 2, hi: fc + W / 2 };
}
const FLOOR = -150; // dBm per RBW
const IN_BAND = 20; // dBm per RBW (keeps mask spurs below the 26 dB EBW threshold)
const INJ_RBW = 30e3;
const kHz = (mhz) => Math.round(mhz * 1000);
/**
 * Piecewise-constant trace on an integer-kHz grid. segments: [{fromK, toK, level}]
 * (inclusive, later segments win). f[i] = (startK + stepK·i) / 1000 exactly.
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
function injSpec(g, padLo, padHi, extra = []) {
  return {
    kind: 'piecewise', startK: kHz(g.lo - padLo), stopK: kHz(g.hi + padHi), stepK: 10, rbw: INJ_RBW, floor: FLOOR,
    segments: [{ fromK: kHz(g.lo + 0.5), toK: kHz(g.hi - 0.5), level: IN_BAND, role: 'in-band' },
      ...extra.map((s) => ({ fromK: kHz(s.fromMHz), toK: kHz(s.toMHz), level: s.level, role: s.role }))]
  };
}

/* ---------------- calibration ---------------- */
/**
 * Find input value v so that metric(v) sits on the limit on the passing side.
 * metric moves with v by slope ±1. sense 'max': pass when metric <= lim; 'min': pass when metric >= lim.
 */
async function calibrate(build, readMetric, lim, sense, slope, v0) {
  const pass = (m) => (sense === 'max' ? m <= lim : m >= lim);
  const dir = (sense === 'max' ? -1 : 1) * Math.sign(slope);
  const at = async (v) => { const snap = await build(v); return { v, snap, m: readMetric(snap) }; };
  let cur = await at(v0);
  for (let i = 0; i < 6; i++) {
    cur = await at(cur.v + (lim - cur.m) / slope);
    if (pass(cur.m) && Math.abs(cur.m - lim) < 1e-9) return { ...cur, calibration: { limit: lim, passing: cur.m } };
  }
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
  // Window power is a difference of running prefix sums, so above a strong in-band signal the judged
  // quantity is quantized. When bisection reaches adjacent inputs, the closest passing value the page can
  // produce is accepted; the next failing value is recorded with it.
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
  const k = snap.controls;
  return {
    id: c.id, group: c.group, ...(c.note ? { note: c.note } : {}), ...(c.boundary ? { boundary: c.boundary } : {}),
    ...(c.calibration ? { calibration: c.calibration } : {}),
    mode: spec ? 'injected' : 'sim', controls: k, trace: { sha256: key, points: snap.cap.f.length },
    geometry: geometry(k.band, k.bw, k.pos), res: snap.res, display: snap.display,
    ...(c.knownAnswer ? { knownAnswer: c.knownAnswer } : {})
  };
}

/* ---------------- run ---------------- */
(async () => {
  fs.mkdirSync(OUT, { recursive: true });
  const browser = await chromium.launch();
  const cases = [];
  const fresh = async () => openPage(browser);
  const done = async (ctx) => { if (ctx.errors.length) throw new Error('JS errors: ' + ctx.errors.join(' | ')); await ctx.page.close(); };

  // 1. the page's RF.test.add known-answer cases, run in page order on one page
  {
    const ctx = await fresh();
    const names = await ctx.page.evaluate(() => RF.tests.map((t) => t.name));
    if (names.length !== 9) throw new Error(`expected 9 page tests, found ${names.length}`);
    for (let i = 0; i < names.length; i++) {
      const r = await ctx.page.evaluate((i) => RF.tests[i].run(), i);
      if (!r.ok) throw new Error(`page test failed: ${names[i]} ${r.detail}`);
      const snap = await snapshot(ctx.page, ctx.cdp);
      cases.push({ ...record({ id: `page-test-${i + 1}`, group: 'page known-answer tests', knownAnswer: names[i] }, snap), pageTest: { name: names[i], ok: r.ok, detail: r.detail } });
    }
    await done(ctx);
  }
  // states inside page tests that restore or move on before returning
  {
    const ctx = await fresh();
    cases.push(record({ id: 'sim-B66-20mhz-low-20dbc-23dbm', group: 'page known-answer tests', note: 'first state of page test 9' }, await runConfig(ctx, { band: 'B66', bw: 20, pos: 'low', lin: -20, pwr: 23 })));
    cases.push(record({ id: 'sim-B66-20mhz-low-20dbc-18dbm', group: 'page known-answer tests', note: 'second state of page test 9 (margin +5 dB)' }, await runConfig(ctx, { band: 'B66', bw: 20, pos: 'low', lin: -20, pwr: 18 })));
    await done(ctx);
  }

  // 2. defaults for every band × bandwidth (mid channel), and every band at its edges (widest bandwidth)
  for (const band of BANDS) for (const bw of LT.bands[band].bwsMHz) {
    const ctx = await fresh();
    cases.push(record({ id: `sim-${band}-${String(bw).replace('.', 'p')}mhz-mid`, group: 'band × bandwidth (defaults)' }, await runConfig(ctx, { band, bw, pos: 'mid' })));
    await done(ctx);
  }
  for (const band of BANDS) for (const pos of ['low', 'high']) {
    const ctx = await fresh();
    const bw = maxBw(band);
    cases.push(record({ id: `sim-${band}-${bw}mhz-${pos}`, group: 'band-edge channels (defaults)' }, await runConfig(ctx, { band, bw, pos })));
    await done(ctx);
  }

  // 3. radiated power boundary pairs: antenna gain (loss 0) tuned so ERP/EIRP = limit
  for (const band of BANDS) {
    const ctx = await fresh();
    const b = LT.bands[band], bw = maxBw(band);
    const build = (gain) => runConfig(ctx, { band, bw, pos: 'mid', pwr: 23, gain, loss: 0 });
    const { v: gain, calibration } = await calibrate((gain) => runLight(ctx, { band, bw, pos: 'mid', pwr: 23, gain, loss: 0 }), (s) => s.res.rad, b.limitDbm, 'max', 1, 0);
    const snap = await build(gain);
    cases.push(record({ calibration, id: `power-${band}-at-limit`, group: 'radiated power boundary', boundary: `${b.limitType} = ${b.limitDbm} dBm (limit, ${b.citePower})` }, snap));
    cases.push(record({ id: `power-${band}-0p01-over`, group: 'radiated power boundary', boundary: `${b.limitType} 0.01 dB over ${b.limitDbm} dBm` }, await build(gain + 0.01)));
    await done(ctx);
  }

  // 4. emission mask boundary pairs: far (reference bandwidth) and near-edge tier for every band,
  //    plus Band 13's public-safety ranges. Injected flat spurs on a 10 kHz grid.
  const tiers = [];
  for (const band of BANDS) {
    const b = LT.bands[band], bw = maxBw(band), above1G = b.maskBwHz >= 1e6;
    const g = geometry(band, bw, 'mid');
    tiers.push({ id: `${band}-far`, band, bw, pos: 'mid', pad: [10, 10], spur: above1G ? [g.hi + 3, g.hi + 5] : [g.hi + 2, g.hi + 2.3], window: 'far',
      tier: `−13 dBm in ${b.maskBwHz / 1e3} kHz beyond the first ${b.nearEdge.widthHz / 1e3} kHz` });
    tiers.push({ id: `${band}-near`, band, bw, pos: 'mid', pad: [10, 10], window: 'near',
      spur: b.nearEdge.rbwFracOfEbw ? [g.hi + 0.3, g.hi + 0.55] : [g.hi + 0.02, g.hi + 0.05],
      tier: b.nearEdge.rbwFracOfEbw ? `−13 dBm in 1 % of the 26 dB EBW within ${b.nearEdge.widthHz / 1e3} kHz of the edge` : `−13 dBm in ${b.nearEdge.minRbwHz / 1e3} kHz within ${b.nearEdge.widthHz / 1e3} kHz of the edge` });
  }
  // lowest and highest channels of a 1 MHz band and a 100 kHz band, spur outside the band edge
  for (const [band, pos] of [['B2', 'low'], ['B2', 'high'], ['B12', 'low'], ['B71', 'high']]) {
    const b = LT.bands[band], bw = maxBw(band), g = geometry(band, bw, pos), above1G = b.maskBwHz >= 1e6;
    const s = above1G ? 3 : 2, w = above1G ? 2 : 0.3;
    tiers.push({ id: `${band}-${pos}-far`, band, bw, pos, pad: [10, 10], window: 'far', spur: pos === 'low' ? [g.lo - s - w, g.lo - s] : [g.hi + s, g.hi + s + w],
      tier: `−13 dBm in ${b.maskBwHz / 1e3} kHz outside the ${pos === 'low' ? 'lower' : 'upper'} band edge` });
  }
  {
    const g = geometry('B13', 10, 'mid');
    tiers.push({ id: 'B13-ps-low', band: 'B13', bw: 10, pos: 'mid', pad: [16, 20], window: 'extra', spur: [770, 770.2], tier: '−35 dBm in 6.25 kHz, 763–775 MHz (§27.53(c)(4))' });
    tiers.push({ id: 'B13-ps-high', band: 'B13', bw: 10, pos: 'mid', pad: [16, 20], window: 'extra', spur: [798, 798.2], tier: '−35 dBm in 6.25 kHz, 793–805 MHz (§27.53(c)(4))' });
    if (g.lo - 16 > 763 || g.hi + 20 < 805) throw new Error('B13 public-safety span');
  }
  for (const t of tiers) {
    const ctx = await fresh();
    const g = geometry(t.band, t.bw, t.pos), [s0, s1] = t.spur;
    const spec = (level) => injSpec(g, t.pad[0], t.pad[1], [{ fromMHz: s0, toMHz: s1, level, role: 'spur' }]);
    const build = async (level) => runConfig(ctx, { band: t.band, bw: t.bw, pos: t.pos }, buildTrace(spec(level)));
    const { v: level, calibration } = await calibrate((level) => runLight(ctx, { band: t.band, bw: t.bw, pos: t.pos }, buildTrace(spec(level))), (s) => s.res.worst.margin, 0, 'min', -1, -60);
    const snap = await build(level);
    const r = snap.res, at = r.worst.at;
    if (at < s0 - 0.6 || at > s1 + 0.6) throw new Error(`${t.id}: worst point ${at} not on the spur`);
    const wantBw = t.window === 'near' ? r.nearBw : t.window === 'far' ? r.farBw : 6250;
    if (r.worst.mbw !== wantBw) throw new Error(`${t.id}: window ${r.worst.mbw}, expected ${wantBw}`);
    cases.push(record({ calibration, id: `mask-${t.id}-at-limit`, group: 'emission mask boundary', boundary: `${t.tier}: worst margin 0 (passes)` }, snap, spec(level)));
    cases.push(record({ id: `mask-${t.id}-0p01-over`, group: 'emission mask boundary', boundary: `${t.tier}: 0.01 dB over` }, await build(level + 0.01), spec(level + 0.01)));
    await done(ctx);
  }

  // 5. short spans: the same emissions with a span that stops before the violating spur
  const spans = [
    { id: 'B66', band: 'B66', bw: 20, spur: (g) => [g.hi + 8, g.hi + 10], level: -10, full: [15, 15], short: [1.5, 1.5], what: '−13 dBm/MHz violated 8–10 MHz above the channel' },
    { id: 'B12', band: 'B12', bw: 10, spur: (g) => [g.lo - 6, g.lo - 5.7], level: -10, full: [10, 10], short: [0.15, 0.15], what: '−13 dBm/100 kHz violated 5.7–6 MHz below the channel' },
    { id: 'B13-ps', band: 'B13', bw: 10, spur: () => [798, 798.2], level: -20, full: [16, 20], short: [5, 5], what: '−35 dBm/6.25 kHz violated at 798 MHz (public safety)' }
  ];
  for (const s of spans) {
    const ctx = await fresh();
    const g = geometry(s.band, s.bw, 'mid'), [a0, a1] = s.spur(g);
    const extra = [{ fromMHz: a0, toMHz: a1, level: s.level, role: 'spur' }];
    const full = injSpec(g, ...s.full, extra), short = injSpec(g, ...s.short, extra);
    cases.push(record({ id: `span-${s.id}-full-fails`, group: 'trace span', note: `${s.what}; span ${g.lo - s.full[0]}–${g.hi + s.full[1]} MHz` },
      await runConfig(ctx, { band: s.band, bw: s.bw, pos: 'mid' }, buildTrace(full)), full));
    cases.push(record({ id: `span-${s.id}-short-not-evaluated`, group: 'trace span', note: `same emissions, span ${g.lo - s.short[0]}–${g.hi + s.short[1]} MHz: the spur is outside the trace; the page still reports a mask result` },
      await runConfig(ctx, { band: s.band, bw: s.bw, pos: 'mid' }, buildTrace(short)), short));
    await done(ctx);
  }

  // 6. PAPR ≤ 13 dB (PCS/AWS); not judged below 1 GHz
  {
    const ctx = await fresh();
    for (const band of ['B2', 'B4', 'B66']) {
      cases.push(record({ id: `papr-${band}-13p00-passes`, group: 'PAPR', boundary: `PAPR exactly ${LT.bands[band].paprDb} dB (${LT.bands[band].citePapr})` }, await runConfig(ctx, { band, bw: maxBw(band), pos: 'mid', papr: 13 })));
      cases.push(record({ id: `papr-${band}-13p01-fails`, group: 'PAPR', boundary: 'PAPR 13.01 dB' }, await runConfig(ctx, { band, bw: maxBw(band), pos: 'mid', papr: 13.01 })));
    }
    for (const band of ['B5', 'B12', 'B13', 'B71']) {
      cases.push(record({ id: `papr-${band}-13p01-not-judged`, group: 'PAPR', boundary: 'no PAPR limit for this band' }, await runConfig(ctx, { band, bw: maxBw(band), pos: 'mid', papr: 13.01 })));
    }
    await done(ctx);
  }

  await browser.close();

  /* ---------------- write ---------------- */
  const meta = { generator: 'scripts/capture_lte.js', page: PAGE, status: 'review', limitsVersion: LIMITS_VERSION, sources: SOURCES,
    captured: 'Playwright, headless Chromium, file://; full-precision values read from the page closure via CDP',
    defaults: DEFAULTS, injectedTrace: 'piecewise-constant: f[i] = (startK + stepK·i)/1000 MHz; a = floor, overridden by each segment whose [fromK, toK] contains k (later wins); rbw Hz' };
  fs.writeFileSync(path.join(OUT, 'lte_mask.json'), JSON.stringify({ meta, cases }, null, 2) + '\n');
  fs.writeFileSync(path.join(OUT, 'traces.json'), '{\n' + Object.keys(TRACES).sort().map((k) => `  ${JSON.stringify(k)}: ${JSON.stringify(TRACES[k])}`).join(',\n') + '\n}\n');
  fs.writeFileSync(path.join(OUT, 'CASES.md'), casesMd(meta, cases));
  console.log(`captured ${cases.length} cases, ${Object.keys(TRACES).length} traces → ${path.relative(ROOT, OUT)}/`);
})().catch((e) => { console.error(e); process.exit(1); });

/* ---------------- CASES.md ---------------- */
function casesMd(meta, cases) {
  const n = (v, d = 4) => (v === null || v === undefined ? '—' : typeof v === 'number' ? (Number.isInteger(v) ? String(v) : v.toFixed(d)) : String(v));
  const card = (x) => (typeof x === 'string' ? x : `${x.text} (${x.cls})`);
  const verdict = (x) => (typeof x === 'string' ? (x === '–' ? 'not set' : 'not judged') : x.cls.toUpperCase());
  const L = [];
  L.push('# LTE golden cases (legacy `tools/lte-mask`)', '');
  L.push(`Generated by \`${meta.generator}\` from \`${meta.page}\` (manifest status \`${meta.status}\`), limits ${meta.limitsVersion}. Do not edit by hand; rerun the script.`, '');
  L.push('Full-precision values are in `lte_mask.json`; this file shows them to 4 decimals. Traces are in `traces.json` (`sim` = the page simulation, stored exactly; `piecewise` = injected, rebuilt exactly from the spec).', '');
  L.push('## What the page judges', '',
    '| Card | Value | Verdict |', '|---|---|---|',
    '| Occupied bandwidth (99%) | OBW; note shows the 26 dB EBW and the near-edge window | **not judged** |',
    '| Conducted power | channel power in [lo, hi] | **not judged** |',
    '| ERP / EIRP vs limit | `rad` = conducted + gain − loss (− 2.15 dB for ERP bands) | PASS if `rad ≤ limitDbm` (portable/mobile value from limits.js) |',
    '| Emission mask (−13 dBm) | worst margin over every out-of-block point: window = 6.25 kHz in a Band 13 public-safety range (limit −35 dBm), else the near-edge window (1 % of the 26 dB EBW, min 1 kHz, or 30 kHz) within the near-edge width, else the reference bandwidth (1 MHz or 100 kHz); points closer to the block than half a window are skipped | PASS if worst margin ≥ 0 (one verdict for −13 dBm and −35 dBm) |',
    '| Peak-to-average ratio | the PAPR input | PCS/AWS: PASS if ≤ 13 dB; other bands not judged |',
    '| Rule part | text | **not judged** |', '');
  L.push('## Checklist', '',
    '- [x] Every judged check has a boundary pair: radiated power for every band (`power-*`), the mask at the reference bandwidth and the near-edge window for every band and at both Band 13 public-safety ranges (`mask-*`), and PAPR for every PAPR band (`papr-*`). Each pair is the limit (passes) and 0.01 dB past it (fails).',
    '- [x] Every band and bandwidth the rule distinguishes: band × bandwidth defaults (`sim-*-mid`). Device classes: the page models only one class (portable limits in Bands 12/13); see Gaps.',
    '- [x] Channels at both band edges plus mid-band: `sim-*-low` / `sim-*-high` for every band, and mask spurs outside the band edge (`mask-B2-low-far`, `mask-B2-high-far`, `mask-B12-low-far`, `mask-B71-high-far`).',
    '- [x] Span too short for every check that needs out-of-channel data: the −13 dBm mask above and below 1 GHz (`span-B66-*`, `span-B12-*`) and the Band 13 public-safety limit (`span-B13-ps-*`).',
    '- [x] Every page known-answer test (`page-test-1` … `page-test-9`), plus the two intermediate states of page test 9.',
    '- [x] Gaps listed below.', '');
  L.push('## Gaps', '',
    '- **No trace loading on the page.** Every case is the page simulation or an *injected* trace: a piecewise-constant trace returned in place of `RF.math.simulateSignal`, which the page then measures and judges itself.',
    '- **Device class is not modelled.** The page applies the portable limit in Bands 12 and 13 (3 W ERP; mobile stations get 30 W ERP, §27.50(b)(9), (c)(9)), and the mobile/portable −35 dBm public-safety limit in Band 13 (fixed stations: 76 + 10 log P = −46 dBm, §27.53(c)(3)). It has no fixed-station limits.',
    '- **One mask verdict for two limits.** In Band 13 the page judges points in 763–775 / 793–805 MHz only against −35 dBm in 6.25 kHz and every other point against −13 dBm; §27.53(c)(2) also applies −13 dBm there.',
    '- **Channel inside the uplink band: not captured.** The page only places channels at the lowest, middle and highest positions inside the band and never checks containment.',
    '- **PAPR is a page input with a default (8 dB).** It is not measured from the trace.',
    '- **Band 13 GNSS limit (§27.53(f)): shown, not judged.** −70 dBW/MHz EIRP in 1559–1610 MHz is note text only.',
    '- **Short spans are not flagged.** With a span that stops before a violating spur (`span-*-short-not-evaluated`) the page still reports a mask PASS. Windows at the trace ends are scaled up from partial coverage.',
    '- **Points within half a window of the block edge are skipped.** The page judges a point only when its whole window lies outside the block.',
    '- **\"At the limit\" means the closest passing value the page can produce.** Window powers are differences of running prefix sums, so above a strong in-band signal the judged level is quantized. `calibration` in the JSON gives the passing value and the next failing value.',
    '- **Display rounding.** The power card shows 2 decimals and the mask card 1 decimal; verdicts use full precision.', '');
  const groups = [...new Set(cases.map((c) => c.group))];
  for (const gname of groups) {
    L.push(`## ${gname[0].toUpperCase() + gname.slice(1)}`, '');
    L.push('| Case | Mode | Band / BW / pos | Inputs | OBW | 26 dB EBW | near window | Conducted | ERP/EIRP | Mask worst (margin @ MHz, level / limit, window) | Power card | Mask card | PAPR card |');
    L.push('|---|---|---|---|---|---|---|---|---|---|---|---|---|');
    for (const c of cases.filter((x) => x.group === gname)) {
      const r = c.res, k = c.controls, w = r.worst;
      const inputs = `pwr ${k.pwr}, shoulder ${k.lin}, PAPR ${k.papr}, gain ${n(+k.gain, 6)}, loss ${k.loss}`;
      const mask = w ? `${n(w.margin)} @ ${n(w.at)}, ${n(w.level)} / ${w.limit}, ${n(w.mbw / 1e3, 2)} kHz` : '—';
      L.push(`| \`${c.id}\` | ${c.mode} | ${k.band} / ${k.bw} / ${k.pos} | ${inputs} | ${n(r.ob.bwHz / 1e6)} MHz | ${n(r.ebw.bwHz / 1e6)} MHz | ${n(r.nearBw / 1e3, 2)} kHz | ${n(r.pow)} | ${n(r.rad)} ${c.display.mRadL.split(' ')[0]} | ${mask} | ${verdict(c.display.mRad)} | ${verdict(c.display.mMask)} | ${verdict(c.display.mPapr)} |`);
    }
    L.push('');
    const notes = cases.filter((x) => x.group === gname && (x.boundary || x.note || x.knownAnswer || x.pageTest));
    if (notes.length) {
      for (const c of notes) L.push(`- \`${c.id}\`: ${[c.knownAnswer && `page test "${c.knownAnswer}" → ${c.pageTest.ok ? 'ok' : 'FAIL'} (${c.pageTest.detail})`, c.boundary, c.note].filter(Boolean).join('; ')}`);
      L.push('');
    }
    if (gname === 'emission mask boundary' || gname === 'trace span') {
      L.push('Card text:', '');
      for (const c of cases.filter((x) => x.group === gname)) L.push(`- \`${c.id}\`: mask ${card(c.display.mMask)} — ${c.display.mMaskN}`);
      L.push('');
    }
  }
  return L.join('\n');
}
