#!/usr/bin/env node
/*
 * Capture U-NII golden cases from legacy/rf-lab/tools/wifi-unii (status `review`) in headless Chromium.
 *
 * The page has no trace loader: it always simulates. Two kinds of case are captured:
 *   - sim:      the page's own simulation, driven through its controls (sub-band, class, width, channel, power,
 *               shoulder, RBW, gain). The exact JS trace is stored in traces.json.
 *   - injected: a trace built here (exact by construction: integer-kHz grid, fixed levels) is returned in place
 *               of the page's RF.math.simulateSignal result. The page's own measure()/update() then judge it.
 *               Two shapes: `piecewise` (floor + constant segments) and `trapezoid` (flat top, 1 dB per grid
 *               step skirts, clamped at a floor). The spec is stored in traces.json; Python rebuilds it bit-for-bit.
 *
 * Results are read at full precision from the page closure (res, oobLimit, powerLimit) through the Chrome
 * DevTools Protocol: [[Scopes]] of a registered RF.test function. Nothing in legacy/ is modified.
 *
 * Boundary pairs: the case is run, the judged quantity read, and one input (an injected level) shifted so the
 * quantity lands on the limit (pass side) and 0.01 past it. PSD pairs are exact by construction (RBW = the PSD
 * reference bandwidth, so the PSD equals the injected level).
 *
 * Usage:  node scripts/capture_unii.js    (writes tests/golden/unii/{unii,oob_limits,traces}.json and CASES.md)
 * Needs:  npm install && npx playwright install chromium   in legacy/rf-lab
 */
'use strict';
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');

const ROOT = path.resolve(__dirname, '..');
const LEGACY = path.join(ROOT, 'legacy', 'rf-lab');
const { chromium } = require(path.join(LEGACY, 'node_modules', 'playwright'));
const OUT = path.join(ROOT, 'tests', 'golden', 'unii');
const PAGE = 'legacy/rf-lab/tools/wifi-unii/index.html';
const sha = (p) => crypto.createHash('sha256').update(fs.readFileSync(path.join(ROOT, p))).digest('hex');
const SOURCES = Object.fromEntries(
  [PAGE, 'legacy/rf-lab/shared/rfmath.js', 'legacy/rf-lab/shared/limits.js'].map((p) => [p, sha(p)])
);

// limits used to place cases (read from limits.js in Node, the same file the page loads)
const vm = require('vm');
const sandbox = {}; sandbox.window = sandbox; vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(path.join(LEGACY, 'shared', 'rfmath.js'), 'utf8'), sandbox);
vm.runInContext(fs.readFileSync(path.join(LEGACY, 'shared', 'limits.js'), 'utf8'), sandbox);
const U = sandbox.RF.limits.fcc.unii;
const LIMITS_VERSION = sandbox.RF.limits.version;
const centerOf = (ch) => 5000 + 5 * ch;
// the page's channel table (CH in the page script)
const CH = {
  'U-NII-1': { 20: [36, 40, 44, 48], 40: [38, 46], 80: [42] },
  'U-NII-2A': { 20: [52, 56, 60, 64], 40: [54, 62], 80: [58] },
  'U-NII-2C': { 20: [100, 104, 108, 112, 116, 120, 124, 128, 132, 136, 140], 40: [102, 110, 118, 126, 134], 80: [106, 122], 160: [114] },
  'U-NII-3': { 20: [149, 153, 157, 161, 165], 40: [151, 159], 80: [155] }
};

/* ---------------- page instrumentation ---------------- */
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

const DEFAULTS = { sb: 'U-NII-1', bw: 20, pwr: 18, lin: -35, rbw: 1000000, gain: 3 };
const CONTROLS = ['sb', 'cls', 'bw', 'ch', 'pwr', 'lin', 'rbw', 'gain'];
const CARDS = ['mEbw', 'mEbwN', 'mPow', 'mPowN', 'mPsdL', 'mPsd', 'mPsdN', 'mOob', 'mOobN', 'mEirp', 'mEirpN', 'mDfs', 'mDfsN'];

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
    if (names.res && names.oobLimit) return names;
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
  const got = await page.evaluate((ctl) => {
    const $ = (k) => document.getElementById(k);
    $('sb').value = ctl.sb; $('sb').dispatchEvent(new Event('change'));
    $('bw').value = String(ctl.bw); $('bw').dispatchEvent(new Event('change'));
    for (const k of ['cls', 'ch', 'pwr', 'lin', 'rbw', 'gain']) if (k in ctl) $(k).value = String(ctl[k]);
    $('cls').dispatchEvent(new Event('change')); // one update() with every value set
    return Object.fromEntries(['sb', 'cls', 'bw', 'ch', 'pwr', 'lin', 'rbw', 'gain'].map((k) => [k, $(k).value]));
  }, ctl);
  for (const k of CONTROLS) if (k in ctl && String(ctl[k]) !== got[k]) throw new Error(`control ${k}: wanted ${ctl[k]}, page has ${got[k]}`);
}

async function snapshot(page, cdp) {
  const res = await readRes(cdp);
  const display = await page.evaluate((ids) => Object.fromEntries(ids.map((k) => {
    const el = document.getElementById(k);
    const cls = el.classList.contains('pass') ? 'pass' : el.classList.contains('fail') ? 'fail' : null;
    return [k, cls ? { text: el.textContent, cls } : el.textContent];
  })), CARDS);
  const controls = await page.evaluate((order) => Object.fromEntries(order.map((k) => [k, document.getElementById(k).value])), CONTROLS);
  const cap = await page.evaluate(() => ({ sim: window.__cap.sim, f: Array.from(window.__cap.trace.f), a: Array.from(window.__cap.trace.a), rbw: window.__cap.trace.rbw }));
  return { res, display, controls, cap };
}

async function runConfig(ctx, ctl, inject) {
  await ctx.page.evaluate((inj) => { window.__inject = inj; }, inject || null);
  await setControls(ctx.page, { ...DEFAULTS, ...ctl });
  return snapshot(ctx.page, ctx.cdp);
}

/* ---------------- geometry and injected traces ---------------- */
function geometry(bw, ch) {
  const fc = centerOf(+ch), W = +bw;
  return { W, ch: +ch, fc, lo: fc - W / 2, hi: fc + W / 2 };
}
const FLOOR = -150; // dBm per RBW
const kHz = (mhz) => Math.round(mhz * 1000);
/**
 * piecewise: integer-kHz grid, f[i] = (startK + stepK·i)/1000; a = floor, overridden by each segment whose
 *            [fromK, toK] contains k (later wins).
 * trapezoid: same grid; a = max(top − max(|k − centerK| − halfFlatK, 0)·slopeDbPerK, floor).
 */
function buildTrace(spec) {
  const n = (spec.stopK - spec.startK) / spec.stepK + 1;
  const f = new Array(n), a = new Array(n);
  for (let i = 0; i < n; i++) {
    const k = spec.startK + spec.stepK * i;
    f[i] = k / 1000;
    if (spec.kind === 'trapezoid') {
      a[i] = Math.max(spec.top - Math.max(Math.abs(k - spec.centerK) - spec.halfFlatK, 0) * spec.slopeDbPerK, spec.floor);
    } else {
      let lv = spec.floor;
      for (const s of spec.segments) if (k >= s.fromK && k <= s.toK) lv = s.level;
      a[i] = lv;
    }
  }
  return { f, a, rbw: spec.rbw };
}
/** Flat in-band block on channel (bw, ch) from lo+inset to hi−inset, span [lo − padLo, hi + padHi]. */
function injSpec({ bw, ch, level, inset = 0.5, padLo = 30, padHi = 30, rbw = 1e6, stepK = 10, extra = [], spanLo, spanHi }) {
  const g = geometry(bw, ch);
  return {
    kind: 'piecewise', startK: kHz(spanLo ?? g.lo - padLo), stopK: kHz(spanHi ?? g.hi + padHi), stepK, rbw, floor: FLOOR,
    segments: [{ fromK: kHz(g.lo + inset), toK: kHz(g.hi - inset), level, role: 'in-band' },
      ...extra.map((s) => ({ fromK: kHz(s.fromMHz), toK: kHz(s.toMHz), level: s.level, role: s.role }))]
  };
}

/* ---------------- calibration (as scripts/capture_cbrs.js) ---------------- */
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
    mode: spec ? 'injected' : 'sim', controls: snap.controls, trace: { sha256: key, points: snap.cap.f.length, rbw: snap.cap.rbw },
    geometry: geometry(+snap.controls.bw, +snap.controls.ch), res: snap.res, display: snap.display,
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
  const SBS = Object.keys(U.subbands);

  // 1. the page's 8 RF.test.add known-answer cases, run in page order on one page
  {
    const ctx = await fresh();
    const names = await ctx.page.evaluate(() => RF.tests.map((t) => t.name));
    if (names.length !== 8) throw new Error(`expected 8 page tests, found ${names.length}`);
    for (let i = 0; i < names.length; i++) {
      const r = await ctx.page.evaluate((i) => RF.tests[i].run(), i);
      if (!r.ok) throw new Error(`page test failed: ${names[i]} ${r.detail}`);
      const snap = await snapshot(ctx.page, ctx.cdp);
      cases.push({ ...record({ id: `page-test-${i + 1}`, group: 'page known-answer tests', knownAnswer: names[i] }, snap), pageTest: { name: names[i], ok: r.ok, detail: r.detail } });
    }
    await done(ctx);
  }

  // 2. page simulations: every sub-band × class × width at its first channel; 20 MHz lowest and highest channel
  for (const sb of SBS) for (const cls of Object.keys(U.subbands[sb].classes)) for (const bw of Object.keys(CH[sb])) {
    const ctx = await fresh();
    const ch = CH[sb][bw][0];
    cases.push(record({ id: `sim-${sb}-${cls}-${bw}mhz-ch${ch}`, group: 'sub-band × class × width (page simulation)' }, await runConfig(ctx, { sb, cls, bw, ch })));
    await done(ctx);
  }
  for (const sb of SBS) for (const pos of ['lowest', 'highest']) {
    const ctx = await fresh();
    const list = CH[sb][20], ch = pos === 'lowest' ? list[0] : list[list.length - 1];
    cases.push(record({ id: `sim-${sb}-20mhz-${pos}-ch${ch}`, group: 'band-edge channels (page simulation)' }, await runConfig(ctx, { sb, bw: 20, ch })));
    await done(ctx);
  }

  // 3a. conducted power boundary pairs: in-band level tuned so pow − powLim = 0 (page passes pow <= powLim + 1e-9)
  const powerPairs = [
    { id: 'unii1-client', sb: 'U-NII-1', cls: 'client', bw: 20, ch: 36, what: 'U-NII-1 client 24 dBm' },
    { id: 'unii1-apIndoor', sb: 'U-NII-1', cls: 'apIndoor', bw: 20, ch: 40, what: 'U-NII-1 indoor AP 30 dBm' },
    { id: 'unii1-apOutdoor', sb: 'U-NII-1', cls: 'apOutdoor', bw: 40, ch: 38, what: 'U-NII-1 outdoor AP 30 dBm' },
    { id: 'unii2a-b10', sb: 'U-NII-2A', cls: 'any', bw: 20, ch: 52, inset: 5, what: 'U-NII-2A, B ≈ 10 MHz: 11 + 10·log10(B) binds' },
    { id: 'unii2a-cap', sb: 'U-NII-2A', cls: 'any', bw: 20, ch: 56, inset: 0, what: 'U-NII-2A 20 MHz, B > 19.95 MHz: 24 dBm (250 mW) binds' },
    { id: 'unii2c-cap', sb: 'U-NII-2C', cls: 'any', bw: 40, ch: 110, inset: 0, what: 'U-NII-2C 40 MHz: 24 dBm' },
    { id: 'unii3', sb: 'U-NII-3', cls: 'any', bw: 20, ch: 157, what: 'U-NII-3 30 dBm' },
    { id: 'unii1-client-gain9', sb: 'U-NII-1', cls: 'client', bw: 20, ch: 44, gain: 9, what: 'U-NII-1 client at 9 dBi: 24 − 3 = 21 dBm' }
  ];
  for (const t of powerPairs) {
    const ctx = await fresh();
    const spec = (level) => injSpec({ bw: t.bw, ch: t.ch, level, inset: t.inset ?? 0.5 });
    const ctl = { sb: t.sb, cls: t.cls, bw: t.bw, ch: t.ch, ...(t.gain !== undefined ? { gain: t.gain } : {}) };
    const build = (level) => runConfig(ctx, ctl, buildTrace(spec(level)));
    const { v, snap, calibration } = await calibrate(build, (s) => s.res.pow - s.res.powLim, 0, 'max', 1, 0);
    cases.push(record({ calibration, id: `power-${t.id}-at-limit`, group: 'conducted power boundary', boundary: `${t.what}: power = limit (passes)` }, snap, spec(v)));
    cases.push(record({ id: `power-${t.id}-0p01-over`, group: 'conducted power boundary', boundary: `${t.what}: 0.01 dB over` }, await build(v + 0.01), spec(v + 0.01)));
    await done(ctx);
  }

  // 3b. PSD boundary pairs, exact: RBW = PSD reference bandwidth, so PSD = injected peak level
  const psdPairs = [
    { id: 'unii2a-11', sb: 'U-NII-2A', cls: 'any', bw: 20, ch: 60, lim: 11, rbw: 1e6, what: '11 dBm/MHz (U-NII-2A)' },
    { id: 'unii1-client-11', sb: 'U-NII-1', cls: 'client', bw: 20, ch: 48, lim: 11, rbw: 1e6, what: '11 dBm/MHz (U-NII-1 client)' },
    { id: 'unii1-apIndoor-17', sb: 'U-NII-1', cls: 'apIndoor', bw: 20, ch: 36, lim: 17, rbw: 1e6, what: '17 dBm/MHz (U-NII-1 indoor AP)' },
    { id: 'unii3-30-per-500khz', sb: 'U-NII-3', cls: 'any', bw: 20, ch: 161, lim: 30, rbw: 5e5, what: '30 dBm/500 kHz (U-NII-3)' },
    { id: 'unii2c-gain9-8', sb: 'U-NII-2C', cls: 'any', bw: 20, ch: 120, lim: 8, rbw: 1e6, gain: 9, what: '11 − 3 = 8 dBm/MHz (U-NII-2C at 9 dBi)' }
  ];
  for (const t of psdPairs) {
    const ctx = await fresh();
    const ctl = { sb: t.sb, cls: t.cls, bw: t.bw, ch: t.ch, ...(t.gain !== undefined ? { gain: t.gain } : {}) };
    for (const [suffix, level, b] of [['at-limit', t.lim, `PSD = ${t.what} (passes)`], ['0p01-over', t.lim + 0.01, `PSD 0.01 dB over ${t.what}`]]) {
      const spec = injSpec({ bw: t.bw, ch: t.ch, level, rbw: t.rbw });
      const snap = await runConfig(ctx, ctl, buildTrace(spec));
      if (suffix === 'at-limit' && !(snap.res.psd === snap.res.psdLim)) throw new Error(`psd-${t.id}: psd ${snap.res.psd} != limit ${snap.res.psdLim}`);
      cases.push(record({ id: `psd-${t.id}-${suffix}`, group: 'PSD boundary', boundary: b }, snap, spec));
    }
    await done(ctx);
  }

  // 3c. U-NII-3 6 dB bandwidth ≥ 500 kHz (§15.407(e)): trapezoid on a 1 kHz grid, width = 2·(halfFlat + 6) kHz
  {
    const ctx = await fresh();
    const ctl = { sb: 'U-NII-3', bw: 20, ch: 157 };
    const trap = (halfFlatK, centerK) => ({ kind: 'trapezoid', startK: centerK - 2000, stopK: centerK + 2000, stepK: 1, rbw: 1e5, centerK, halfFlatK, top: 0, slopeDbPerK: 1, floor: -60 });
    let found = null;
    for (let shift = 0; shift < 40 && !found; shift++) {
      const spec = trap(244, kHz(centerOf(157)) + shift);
      const snap = await runConfig(ctx, ctl, buildTrace(spec));
      if (snap.res.bw6.bwHz >= 5e5) found = { spec, snap, shift };
    }
    if (!found) throw new Error('no grid placement gives a 6 dB width >= 500 kHz');
    cases.push(record({ id: 'bw6-unii3-500khz-passes', group: 'U-NII-3 6 dB bandwidth boundary', boundary: `6 dB BW 500 kHz by construction (page: ${found.snap.res.bw6.bwHz} Hz) passes`, note: found.shift ? `centre shifted ${found.shift} kHz so float interpolation lands ≥ 500 kHz` : undefined }, found.snap, found.spec));
    const spec = trap(243.5, found.spec.centerK);
    cases.push(record({ id: 'bw6-unii3-499khz-fails', group: 'U-NII-3 6 dB bandwidth boundary', boundary: '6 dB BW 499 kHz fails' }, await runConfig(ctx, ctl, buildTrace(spec)), spec));
    await done(ctx);
  }

  // 3d. out-of-band EIRP per MHz: RBW 1 MHz, gain 0, so EIRP = level. Spur level tuned to worst margin 0.
  const oob = [
    { id: 'unii2c-below-flat', sb: 'U-NII-2C', bw: 20, ch: 100, spur: [5462, 5468], span: [5450, 5530], in: 0, tier: '−27 dBm/MHz below 5470 (5460–5470, not restricted)' },
    { id: 'unii2c-above-flat', sb: 'U-NII-2C', bw: 20, ch: 140, spur: [5730, 5734], span: [5680, 5760], in: 0, tier: '−27 dBm/MHz above 5725' },
    { id: 'unii1-below-restricted', sb: 'U-NII-1', bw: 20, ch: 36, spur: [5140, 5144], span: [5120, 5200], in: 0, tier: 'restricted 4500–5150 (54 dBµV/m at 3 m ≈ −41.23 dBm/MHz)' },
    { id: 'unii2a-above-restricted', sb: 'U-NII-2A', bw: 20, ch: 64, spur: [5360, 5364], span: [5300, 5380], in: 0, tier: 'restricted 5350–5460' }
  ];
  for (const d of [2.5, 15, 50, 100]) {
    const tag = String(d).replace('.', 'p');
    oob.push({ id: `unii3-below-${tag}mhz`, sb: 'U-NII-3', bw: 20, ch: 149, spur: [5725 - d, 5725 - d], span: [5725 - d - 5, 5765], in: 28, tier: `U-NII-3 mask ${d} MHz below 5725` });
    oob.push({ id: `unii3-above-${tag}mhz`, sb: 'U-NII-3', bw: 20, ch: 165, spur: [5850 + d, 5850 + d], span: [5805, 5850 + d + 5], in: 28, tier: `U-NII-3 mask ${d} MHz above 5850` });
  }
  for (const t of oob) {
    const ctx = await fresh();
    const spec = (level) => injSpec({ bw: t.bw, ch: t.ch, level: t.in, spanLo: t.span[0], spanHi: t.span[1], extra: [{ fromMHz: t.spur[0], toMHz: t.spur[1], level, role: 'spur' }] });
    const ctl = { sb: t.sb, bw: t.bw, ch: t.ch, gain: 0 };
    const build = (level) => runConfig(ctx, ctl, buildTrace(spec(level)));
    const { v, snap, calibration } = await calibrate(build, (s) => s.res.oob.margin, 0, 'min', -1, -60);
    const at = snap.res.oob.at;
    if (at < t.spur[0] - 0.011 || at > t.spur[1] + 0.011) throw new Error(`${t.id}: worst point ${at} not on the spur`);
    cases.push(record({ calibration, id: `oob-${t.id}-at-limit`, group: 'out-of-band EIRP boundary', boundary: `${t.tier}: worst margin 0 (passes)` }, snap, spec(v)));
    cases.push(record({ id: `oob-${t.id}-0p01-over`, group: 'out-of-band EIRP boundary', boundary: `${t.tier}: 0.01 dB over` }, await build(v + 0.01), spec(v + 0.01)));
    await done(ctx);
  }

  // 3e. TPC (EIRP ≥ 27 dBm in U-NII-2A/2C) and DFS low-power threshold (EIRP < 23 dBm and PSD + gain < 10 dBm/MHz)
  {
    const ctx = await fresh();
    const spec = (level) => injSpec({ bw: 20, ch: 100, level });
    const ctl = { sb: 'U-NII-2C', bw: 20, ch: 100, gain: 3 };
    const build = (level) => runConfig(ctx, ctl, buildTrace(spec(level)));
    const { v, snap, calibration } = await calibrate(build, (s) => s.res.eirp, U.tpc.requiredAtEirpDbm, 'min', 1, 10);
    cases.push(record({ calibration, id: 'tpc-unii2c-eirp-27', group: 'TPC and DFS', boundary: 'EIRP = 27 dBm (smallest the page produces ≥ 27): TPC required, page shows the EIRP card as fail' }, snap, spec(v)));
    cases.push(record({ id: 'tpc-unii2c-eirp-26p99', group: 'TPC and DFS', boundary: 'EIRP 26.99 dBm: TPC not required' }, await build(v - 0.01), spec(v - 0.01)));
    await done(ctx);
  }
  {
    const ctx = await fresh();
    const spec = (level) => injSpec({ bw: 80, ch: 106, level });
    const ctl = { sb: 'U-NII-2C', bw: 80, ch: 106, gain: 0 };
    const build = (level) => runConfig(ctx, ctl, buildTrace(spec(level)));
    const { v, snap, calibration } = await calibrate(build, (s) => s.res.eirp, U.dfs.lowPowerCondition.eirpBelowDbm, 'min', 1, 0);
    if (!(snap.res.psd + snap.res.gain < U.dfs.lowPowerCondition.psdBelowDbmPerMHz)) throw new Error('DFS case: PSD condition not met');
    cases.push(record({ calibration, id: 'dfs-unii2c-eirp-23', group: 'TPC and DFS', boundary: 'EIRP = 23 dBm (PSD + gain < 10): threshold −64 dBm' }, snap, spec(v)));
    cases.push(record({ id: 'dfs-unii2c-eirp-22p99', group: 'TPC and DFS', boundary: 'EIRP 22.99 dBm (PSD + gain < 10): threshold −62 dBm' }, await build(v - 0.01), spec(v - 0.01)));
    await done(ctx);
  }

  // 4. span
  {
    const ctx = await fresh();
    const inside = injSpec({ bw: 20, ch: 120, level: 0, spanLo: 5585, spanHi: 5615 });
    cases.push(record({ id: 'span-inside-subband-oob-na', group: 'trace span', note: 'trace 5585–5615 MHz lies inside 5470–5725: the page shows n/a for out-of-band' },
      await runConfig(ctx, { sb: 'U-NII-2C', bw: 20, ch: 120 }, buildTrace(inside)), inside));
    const partial = injSpec({ bw: 20, ch: 36, level: 0, spanLo: 5140, spanHi: 5200 });
    cases.push(record({ id: 'span-partial-restricted-judged', group: 'trace span', note: 'trace starts at 5140 MHz: covers only 5140–5150 of the 4500–5150 restricted band; the page judges the covered points (pass)' },
      await runConfig(ctx, { sb: 'U-NII-1', bw: 20, ch: 36 }, buildTrace(partial)), partial));
    await done(ctx);
  }

  // 5. oobLimit(f, sb) and powerLimit(sbKey, cls, B) called through the closure
  const oobRows = [], powRows = [];
  {
    const ctx = await fresh();
    const vars = await closure(ctx.cdp);
    const callOob = async (f, sb) => (await ctx.cdp.send('Runtime.callFunctionOn', {
      objectId: vars.oobLimit.objectId, returnByValue: true,
      functionDeclaration: 'function(f, k){ const v = this(f, RF.limits.fcc.unii.subbands[k]); return v === null ? null : v; }',
      arguments: [{ value: f }, { value: sb }]
    })).result.value;
    const callPow = async (sb, cls, B) => (await ctx.cdp.send('Runtime.callFunctionOn', {
      objectId: vars.powerLimit.objectId, returnByValue: true,
      functionDeclaration: 'function(k, c, B){ return this(k, c, B); }',
      arguments: [{ value: sb }, { value: cls }, { value: B }]
    })).result.value;
    for (const sb of SBS) {
      const s = U.subbands[sb], [olo, ohi] = s.oob.outsideMHz;
      const pts = [];
      const add = (f, what) => { if (!pts.some((p) => p[0] === f)) pts.push([f, what]); };
      for (const [x, nm] of [[s.loMHz, 'sub-band low edge'], [s.hiMHz, 'sub-band high edge'], [olo, 'out-of-band region low edge'], [ohi, 'out-of-band region high edge']]) {
        add(x, nm); add(+(x - 0.001).toFixed(3), `${nm} − 1 kHz`); add(+(x + 0.001).toFixed(3), `${nm} + 1 kHz`);
      }
      for (const [lo, hi] of U.restricted) for (const [x, nm] of [[lo, `restricted ${lo}–${hi} low edge`], [hi, `restricted ${lo}–${hi} high edge`]]) {
        add(x, nm); add(+(x - 0.001).toFixed(3), `${nm} − 1 kHz`); add(+(x + 0.001).toFixed(3), `${nm} + 1 kHz`);
      }
      if (s.oob.type === 'mask') for (const d of [0, 2.5, 5, 15, 25, 50, 75, 100]) {
        add(olo - d, `mask ${d} MHz below ${olo}`); add(ohi + d, `mask ${d} MHz above ${ohi}`);
      }
      pts.sort((p, q) => p[0] - q[0]);
      for (const [f, what] of pts) oobRows.push({ subband: sb, fMHz: f, what, limitDbmPerMHz: await callOob(f, sb) });
      for (const cls of Object.keys(s.classes)) for (const B of [5, 10, 19.9526, 20, 22, 40]) powRows.push({ subband: sb, cls, B, limitDbm: await callPow(sb, cls, B) });
    }
    await done(ctx);
  }

  await browser.close();

  /* ---------------- write ---------------- */
  const meta = { generator: 'scripts/capture_unii.js', page: PAGE, status: 'review', limitsVersion: LIMITS_VERSION, sources: SOURCES,
    captured: 'Playwright, headless Chromium, file://; full-precision values read from the page closure via CDP',
    defaults: DEFAULTS,
    injectedTrace: 'integer-kHz grid f[i] = (startK + stepK·i)/1000 MHz; piecewise: a = floor, overridden by each segment whose [fromK, toK] contains k (later wins); trapezoid: a = max(top − max(|k − centerK| − halfFlatK, 0)·slopeDbPerK, floor); rbw Hz' };
  const write = (name, obj) => fs.writeFileSync(path.join(OUT, name), JSON.stringify(obj, null, 2) + '\n');
  write('unii.json', { meta, cases });
  write('oob_limits.json', { meta: { ...meta, functions: 'oobLimit(f, sb) (null = inside the out-of-band region) and powerLimit(sbKey, cls, B) from the page script' }, oobLimit: oobRows, powerLimit: powRows });
  fs.writeFileSync(path.join(OUT, 'traces.json'), '{\n' + Object.keys(TRACES).sort().map((k) => `  ${JSON.stringify(k)}: ${JSON.stringify(TRACES[k])}`).join(',\n') + '\n}\n');
  fs.writeFileSync(path.join(OUT, 'CASES.md'), casesMd(meta, cases, oobRows, powRows));
  console.log(`captured ${cases.length} cases, ${oobRows.length} oobLimit rows, ${powRows.length} powerLimit rows, ${Object.keys(TRACES).length} traces → ${path.relative(ROOT, OUT)}/`);
})().catch((e) => { console.error(e); process.exit(1); });

/* ---------------- CASES.md ---------------- */
function casesMd(meta, cases, oobRows, powRows) {
  const n = (v, d = 4) => (v === null || v === undefined ? '—' : typeof v === 'number' ? (Number.isInteger(v) ? String(v) : v.toFixed(d)) : String(v));
  const card = (x) => (typeof x === 'string' ? x : `${x.text} (${x.cls})`);
  const verdict = (x) => (typeof x === 'string' ? (x === 'n/a' ? 'n/a' : 'not judged') : x.cls.toUpperCase());
  const L = [];
  L.push('# U-NII golden cases (legacy `tools/wifi-unii`)', '');
  L.push(`Generated by \`${meta.generator}\` from \`${meta.page}\` (manifest status \`${meta.status}\`), limits ${meta.limitsVersion}. Do not edit by hand; rerun the script.`, '');
  L.push('Full-precision values are in `unii.json`; this file shows them to 4 decimals. Traces are in `traces.json` (`sim` = the page simulation, stored exactly; `piecewise` / `trapezoid` = injected, rebuilt exactly from the spec). `oob_limits.json` tabulates the page functions `oobLimit` and `powerLimit`.', '');
  L.push('## What the page judges', '',
    '| Card | Value | Verdict |', '|---|---|---|',
    '| 26 dB emission bandwidth (B) | `ebw` = n-dB width at 26 dB over the whole trace; note shows 99 % OBW and, in U-NII-3, the 6 dB width | U-NII-3 only: PASS if 6 dB width ≥ 500 kHz; **B itself not judged** |',
    '| Conducted power | channel power integrated over the sub-band [lo, hi] | PASS if `pow ≤ powLim + 1e-9`; `powLim` = class power (U-NII-2A/2C: min(24, 11 + 10·log10(B))) − max(0, gain − 6) |',
    '| Peak PSD | trace peak (`bw6.pk`) scaled from RBW to 1 MHz (500 kHz in U-NII-3) | PASS if `psd ≤ psdLim` (class PSD − max(0, gain − 6)) |',
    '| Out-of-band emissions (EIRP) | worst over every point outside `oob.outsideMHz` of `oobLimit − (level + 10·log10(1 MHz / RBW) + gain)`; restricted −41.23, U-NII-3 mask, else −27 dBm/MHz | PASS if worst margin ≥ 0; `n/a` when no point is outside |',
    '| EIRP and TPC | `eirp = pow + gain` | shown **fail** when U-NII-2A/2C and EIRP ≥ 27 dBm (TPC required); pass otherwise (no class shown) |',
    '| DFS | text: required / not, detection threshold −62 (EIRP < 23 and PSD + gain < 10) or −64 dBm | **not judged** |', '');
  L.push('## Gaps', '',
    '- **No trace loading on the page.** Every case is the page simulation or an *injected* trace returned in place of `RF.math.simulateSignal`, which the page then measures and judges itself. There are no CSV-file cases because the page cannot load one.',
    '- **One merged out-of-band verdict.** The OOB card combines restricted-band points (§15.205 / §15.209, −41.23 dBm/MHz), the −27 dBm/MHz or U-NII-3 mask points (§15.407(b)) and both sides of the band into a single worst margin and verdict. Each boundary case here puts its spur on one side and one tier; `res.oob` records which point and limit was worst.',
    '- **TPC shown as a failure.** At EIRP ≥ 27 dBm in U-NII-2A/2C the EIRP card turns red (`tpc-unii2c-eirp-27`), though §15.407(h)(1) makes TPC a required feature, not a limit on the measured trace.',
    '- **26 dB EBW not judged.** B only feeds the U-NII-2A/2C power formula; the card is neutral except for the U-NII-3 6 dB minimum.',
    '- **No channel containment check.** The page only offers channels from its own table and never checks that the channel (or its emission bandwidth) lies inside the sub-band.',
    '- **Antenna-gain exceptions and elevation limit not modelled.** Above 6 dBi the page always reduces power and PSD dB for dB; the fixed point-to-point exceptions (U-NII-1 up to 23 dBi, §15.407(a)(1)(iii); U-NII-3, §15.407(a)(3)) and the outdoor-AP 125 mW EIRP limit above 30° elevation (§15.407(a)(1)(i)) are text only.',
    '- **Partial span judged on covered points.** If the trace covers only part of a region outside the band (`span-partial-restricted-judged`: 5140–5150 of the 4500–5150 restricted band) the page reports a PASS from the covered points. A trace entirely inside the out-of-band boundary shows `n/a` (`span-inside-subband-oob-na`).',
    '- **Straddle channels omitted.** The page channel table leaves out channels that span two sub-bands (e.g. 20 MHz channel 144, 5710–5730 MHz, listed in `limits.js` U-NII-2C channels; 160 MHz channel 50). None is captured.',
    '- **B follows the global peak.** The 26 dB EBW and the PSD use the whole-trace peak, so a spur within 26 dB of the in-band level widens B: the U-NII-3 mask cases at 2.5 and 15 MHz from the edge (in-band 28 dBm/MHz, spur up to ~21 dBm/MHz) report B of 32–49.5 MHz. Only their OOB verdict is the subject of those cases.',
    '- **Power pass tolerance.** The power card passes up to `powLim + 1e-9`; the PSD and OOB cards compare exactly.',
    '- **Display rounding.** Power and PSD cards show 2 decimals, OOB and EIRP 1 decimal, PSD limit 1 decimal; verdicts use full precision. Boundary cases at the limit read e.g. "+0.0 dB".',
    '- **"At the limit" for calibrated cases** is the closest passing value the page produces for adjacent injected levels; `calibration` in the JSON gives the passing value and, where bisection was needed, the next failing value.',
    '- **Page tests 5–8 change controls** through the page\'s own `set()`; test 8 restores U-NII-1 before returning, so its snapshot shows the restored state.', '');
  const groups = [...new Set(cases.map((c) => c.group))];
  for (const gname of groups) {
    L.push(`## ${gname[0].toUpperCase() + gname.slice(1)}`, '');
    L.push('| Case | Mode | Sub-band / class / W / ch | Gain | RBW | B (26 dB) | 6 dB BW | Power / limit | PSD / limit | OOB worst (margin @ MHz, level / limit) | EIRP | TPC | Power card | PSD card | OOB card | EBW card |');
    L.push('|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|');
    for (const c of cases.filter((x) => x.group === gname)) {
      const r = c.res, k = c.controls, w = r.oob;
      const o = w ? `${n(w.margin)} @ ${n(w.at)}, ${n(w.level)} / ${n(w.limit)}` : '—';
      L.push(`| \`${c.id}\` | ${c.mode} | ${k.sb} / ${k.cls} / ${k.bw} / ${k.ch} | ${k.gain} | ${n(c.trace.rbw / 1e3, 0)} kHz | ${n(r.B)} MHz | ${n(r.bw6.bwHz / 1e3, 3)} kHz | ${n(r.pow)} / ${n(r.powLim)} | ${n(r.psd)} / ${n(r.psdLim)} per ${r.psdRef === 5e5 ? '500 kHz' : 'MHz'} | ${o} | ${n(r.eirp)} | ${r.tpc} | ${verdict(c.display.mPow)} | ${verdict(c.display.mPsd)} | ${verdict(c.display.mOob)} | ${verdict(c.display.mEbw)} |`);
    }
    L.push('');
    const notes = cases.filter((x) => x.group === gname && (x.boundary || x.note || x.knownAnswer || x.pageTest));
    if (notes.length) {
      for (const c of notes) L.push(`- \`${c.id}\`: ${[c.knownAnswer && `page test "${c.knownAnswer}" → ${c.pageTest.ok ? 'ok' : 'FAIL'} (${c.pageTest.detail})`, c.boundary, c.note].filter(Boolean).join('; ')}`);
      L.push('');
    }
    if (['out-of-band EIRP boundary', 'trace span', 'TPC and DFS'].includes(gname)) {
      L.push('Card text:', '');
      for (const c of cases.filter((x) => x.group === gname)) L.push(`- \`${c.id}\`: OOB ${card(c.display.mOob)} — ${c.display.mOobN}; EIRP ${card(c.display.mEirp)} — ${c.display.mEirpN}; DFS ${card(c.display.mDfs)} — ${c.display.mDfsN}`);
      L.push('');
    }
  }
  L.push('## oobLimit(f) at every frequency step', '', 'The page-local `oobLimit(f, sb)` called directly (EIRP dBm/MHz; `null` = inside the out-of-band boundary, not judged).', '');
  L.push('| Sub-band | f (MHz) | Point | Limit |', '|---|---|---|---|');
  for (const m of oobRows) L.push(`| ${m.subband} | ${m.fMHz} | ${m.what} | ${m.limitDbmPerMHz === null ? 'null (inside)' : n(m.limitDbmPerMHz)} |`);
  L.push('', '## powerLimit(sb, cls, B)', '', 'Conducted power limit before antenna-gain reduction (dBm).', '');
  L.push('| Sub-band | Class | B (MHz) | Limit |', '|---|---|---|---|');
  for (const m of powRows) L.push(`| ${m.subband} | ${m.cls} | ${m.B} | ${n(m.limitDbm)} |`);
  L.push('');
  return L.join('\n');
}
