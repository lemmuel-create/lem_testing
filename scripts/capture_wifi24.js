#!/usr/bin/env node
/*
 * Capture Wi-Fi 2.4 GHz golden cases from legacy/rf-lab/tools/wifi-24 (status `review`) in headless Chromium.
 *
 * Two kinds of case are captured:
 *   - sim:   the page's own simulation, driven through its controls (mode, channel, power, shoulder, RBW, gain,
 *            band-edge requirement). The exact JS trace is stored in traces.json.
 *   - paste: a piecewise-constant trace built here (exact by construction: integer-kHz grid, fixed levels) is
 *            pasted into the page's own "Load trace" pane, with the page's units, RBW and offset fields. The
 *            page parses, measures and judges it. traces.json stores the spec; Python rebuilds it bit-for-bit.
 *
 * Results are read at full precision from the page closure (`res`, `trace`) through the Chrome DevTools
 * Protocol: [[Scopes]] of a registered RF.test function. Nothing in legacy/ is modified.
 *
 * Boundary pairs are exact where the arithmetic allows (RBW 3 kHz makes PSD = trace level; RBW 1 MHz and
 * 0 dBi make EIRP = trace level; dBc pairs use exact decimal levels), and calibrated otherwise: one input
 * (the page's offset field, or the antenna gain) is shifted until the judged quantity sits on the limit
 * (pass side); the 0.01-past case adds 0.01 to that input.
 *
 * Usage:  node scripts/capture_wifi24.js   (writes tests/golden/wifi24/{wifi24,traces}.json and CASES.md)
 * Needs:  npm install && npx playwright install chromium   in legacy/rf-lab
 */
'use strict';
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');

const ROOT = path.resolve(__dirname, '..');
const LEGACY = path.join(ROOT, 'legacy', 'rf-lab');
const { chromium } = require(path.join(LEGACY, 'node_modules', 'playwright'));
const OUT = path.join(ROOT, 'tests', 'golden', 'wifi24');
const PAGE = 'legacy/rf-lab/tools/wifi-24/index.html';
const sha = (p) => crypto.createHash('sha256').update(fs.readFileSync(path.join(ROOT, p))).digest('hex');
const SOURCES = Object.fromEntries(
  [PAGE, 'legacy/rf-lab/shared/rfmath.js', 'legacy/rf-lab/shared/limits.js'].map((p) => [p, sha(p)])
);

// limits and math used to place cases (the same files the page loads)
const vm = require('vm');
const sandbox = {}; sandbox.window = sandbox; vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(path.join(LEGACY, 'shared', 'rfmath.js'), 'utf8'), sandbox);
vm.runInContext(fs.readFileSync(path.join(LEGACY, 'shared', 'limits.js'), 'utf8'), sandbox);
const L = sandbox.RF.limits.fcc.wifi24, G = sandbox.RF.limits.fcc.generalLimits15209, M = sandbox.RF.math;
const LIMITS_VERSION = sandbox.RF.limits.version;
const RESTRICT_EIRP = M.fieldDbuvToEirp(G.above960MHz.avgDbuvPerM, G.distanceM);

/* ---------------- page access ---------------- */
const SIM_DEFAULTS = { mode: 1, ch: 6, pwr: 20, lin: -35, rbwSim: 100000, gain: 2, beLim: 20 };
const CSV_DEFAULTS = { units: 'auto', rbwCsv: 100, offset: 0, gain: 2, beLim: 20 };
const CARDS = ['mBw', 'mBwN', 'mPow', 'mPowN', 'mPsd', 'mPsdN', 'mBe', 'mBeN', 'mRu', 'mRuN', 'mRl', 'mRlN', 'gainNote', 'csvErr'];

async function openPage(browser) {
  const page = await browser.newPage({ viewport: { width: 1300, height: 1000 } });
  const errors = [];
  page.on('pageerror', (e) => errors.push(e.message));
  page.on('console', (m) => { if (m.type() === 'error') errors.push(m.text()); });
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
    if (names.res && names.centerOf) return names;
  }
  throw new Error('page closure not found');
}

async function callOn(cdp, obj, fn) {
  const r = await cdp.send('Runtime.callFunctionOn', { objectId: obj.objectId, returnByValue: true, functionDeclaration: fn });
  return r.result.value;
}

async function snapshot(page, cdp) {
  const vars = await closure(cdp);
  const res = vars.res.type === 'object' && vars.res.subtype !== 'null' ? JSON.parse(await callOn(cdp, vars.res, 'function(){ return JSON.stringify(this) }')) : null;
  const tr = vars.trace.type === 'object' && vars.trace.subtype !== 'null'
    ? await callOn(cdp, vars.trace, 'function(){ return { f: Array.from(this.f), a: Array.from(this.a), rbw: this.rbw, source: this.source } }') : null;
  const display = await page.evaluate((ids) => Object.fromEntries(ids.map((k) => {
    const el = document.getElementById(k);
    const cls = el.classList.contains('pass') ? 'pass' : el.classList.contains('fail') ? 'fail' : null;
    return [k, cls ? { text: el.textContent, cls } : el.textContent];
  })), CARDS);
  const controls = await page.evaluate(() => {
    const ids = ['mode', 'ch', 'pwr', 'lin', 'rbwSim', 'units', 'rbwCsv', 'offset', 'gain', 'beLim'];
    const o = Object.fromEntries(ids.map((k) => [k, document.getElementById(k).value]));
    o.tab = document.getElementById('tabCsv').classList.contains('on') ? 'csv' : 'sim';
    return o;
  });
  return { res, trace: tr, display, controls };
}

/** Simulation case: set every control, then one update(). */
async function runSim(ctx, ctl) {
  const c = { ...SIM_DEFAULTS, ...ctl };
  await ctx.page.evaluate((c) => {
    document.getElementById('tabSim').click();
    const $ = (k) => document.getElementById(k);
    $('mode').value = String(c.mode); $('mode').dispatchEvent(new Event('change')); // fillChannels()
    for (const k of ['ch', 'pwr', 'lin', 'rbwSim', 'gain', 'beLim']) $(k).value = String(c[k]);
    $('gain').dispatchEvent(new Event('change'));
  }, c);
  return snapshot(ctx.page, ctx.cdp);
}

/** Paste case: fill the Load-trace pane and press "Load pasted data". */
async function runPaste(ctx, text, ctl) {
  const c = { ...CSV_DEFAULTS, ...ctl };
  await ctx.page.evaluate(({ text, c }) => {
    const $ = (k) => document.getElementById(k);
    $('tabCsv').click();
    for (const k of ['units', 'rbwCsv', 'offset', 'gain', 'beLim']) $(k).value = String(c[k]);
    $('paste').value = text;
    $('loadPaste').click();
  }, { text, c });
  return snapshot(ctx.page, ctx.cdp);
}

/* ---------------- injected traces ---------------- */
/**
 * Piecewise-constant trace on an integer-kHz grid. spec: {startK, stopK, stepK, floor, segments:[{fromK, toK, level}]}
 * (inclusive, later segments win), plus optional `ramps` [{centerK, flatK, slopeDbPerK, peak}] that set
 * a = max(a, peak − slope·max(0, |k − center| − flat/2)). f[i] = (startK + stepK·i) / 1000 exactly.
 */
function buildTrace(spec) {
  const n = (spec.stopK - spec.startK) / spec.stepK + 1;
  if (!Number.isInteger(n)) throw new Error('grid does not divide');
  const f = new Array(n), a = new Array(n);
  for (let i = 0; i < n; i++) {
    const k = spec.startK + spec.stepK * i;
    f[i] = spec.unitsHz ? (k * 1000) * 1e-6 : k / 1000; // Hz column: the page multiplies by 1e-6
    let lv = spec.floor;
    for (const r of spec.ramps || []) lv = Math.max(lv, r.peak - r.slopeDbPerK * Math.max(0, Math.abs(k - r.centerK) - r.flatK / 2));
    for (const s of spec.segments) if (k >= s.fromK && k <= s.toK) lv = s.level;
    a[i] = lv;
  }
  return { f, a };
}
/** Paste text: "f,a" per line, f in MHz (or integer Hz when spec.unitsHz), numbers as String(number). */
function toText(spec) {
  const t = buildTrace(spec), lines = new Array(t.f.length);
  for (let i = 0; i < t.f.length; i++) lines[i] = `${spec.unitsHz ? (spec.startK + spec.stepK * i) * 1000 : t.f[i]},${t.a[i]}`;
  return lines.join('\n');
}
const kHz = (mhz) => Math.round(mhz * 1000);
const FLOOR = -100; // dBm per RBW
/** 20 MHz rectangle at `level` centred on fc (MHz), on a span lo..hi at stepK. */
function rectSpec(fc, level, lo, hi, stepK, extra = [], width = 20) {
  return { kind: 'piecewise', startK: kHz(lo), stopK: kHz(hi), stepK, floor: FLOOR,
    segments: [{ fromK: kHz(fc - width / 2), toK: kHz(fc + width / 2), level, role: 'in-band' },
      ...extra.map((s) => ({ fromK: kHz(s.fromMHz), toK: kHz(s.toMHz), level: s.level, role: s.role }))] };
}

/* ---------------- float helpers ---------------- */
const buf = new DataView(new ArrayBuffer(8));
function nextToward(x, dir) {
  if (x === 0) return dir * Number.MIN_VALUE;
  buf.setFloat64(0, x);
  let b = buf.getBigUint64(0);
  b += ((x > 0) === (dir > 0)) ? 1n : -1n;
  buf.setBigUint64(0, b);
  return buf.getFloat64(0);
}

/* ---------------- calibration ---------------- */
/** As in capture_cbrs.js: input v so that metric(v) sits on the limit on the passing side. */
async function calibrate(build, readMetric, lim, sense, slope, v0) {
  const pass = (m) => (sense === 'max' ? m <= lim : m >= lim);
  const dir = (sense === 'max' ? -1 : 1) * Math.sign(slope);
  const at = async (v) => { const snap = await build(v); return { v, snap, m: readMetric(snap) }; };
  let cur = await at(v0);
  for (let i = 0; i < 6; i++) {
    cur = await at(cur.v + (lim - cur.m) / slope);
    if (pass(cur.m) && Math.abs(cur.m - lim) < 1e-9) break;
  }
  let p = pass(cur.m) ? cur : null, f = pass(cur.m) ? null : cur;
  for (let step = 1e-12; !(p && f); step *= 2) {
    const probe = await at(cur.v + (p ? -dir : dir) * step);
    if (pass(probe.m)) p = p || probe; else f = f || probe;
    if (step > 1) throw new Error(`calibration could not bracket the limit (metric ${cur.m}, limit ${lim})`);
  }
  for (let i = 0; i < 200; i++) {
    const mid = (p.v + f.v) / 2;
    if (mid === p.v || mid === f.v) break;
    const probe = await at(mid);
    if (pass(probe.m)) p = probe; else f = probe;
  }
  if (!(pass(p.m) && Math.abs(p.m - lim) < 1e-9)) throw new Error(`calibration failed (metric ${p.m}, limit ${lim})`);
  p.calibration = { limit: lim, passing: p.m, nextFailing: f.m, input: p.v, nextFailingInput: f.v };
  return p;
}

/* ---------------- case recording ---------------- */
const TRACES = {};
const traceKey = (f, a) => crypto.createHash('sha256').update(Buffer.from(Float64Array.from(f).buffer)).update(Buffer.from(Float64Array.from(a).buffer)).digest('hex');
function record(c, snap, spec) {
  if (!snap.trace) throw new Error(`${c.id}: no trace (${JSON.stringify(snap.display.csvErr)})`);
  const key = traceKey(snap.trace.f, snap.trace.a);
  const mode = spec ? 'paste' : 'sim';
  if (spec) {
    const rebuilt = buildTrace(spec);
    const off = +snap.controls.offset || 0;
    if (traceKey(rebuilt.f, rebuilt.a.map((v) => v + off)) !== key) throw new Error(`${c.id}: pasted trace mismatch`);
    const base = traceKey(rebuilt.f, rebuilt.a);
    TRACES[base] = { ...spec, points: rebuilt.f.length };
  } else TRACES[key] = { kind: 'sim', rbw: snap.trace.rbw, f: snap.trace.f, a: snap.trace.a };
  return {
    id: c.id, group: c.group, ...(c.note ? { note: c.note } : {}), ...(c.boundary ? { boundary: c.boundary } : {}),
    ...(c.calibration ? { calibration: c.calibration } : {}),
    mode, controls: snap.controls,
    trace: spec ? { spec: traceKey(buildTrace(spec).f, buildTrace(spec).a), sha256: key, points: snap.trace.f.length, rbw: snap.trace.rbw }
      : { sha256: key, points: snap.trace.f.length, rbw: snap.trace.rbw, source: snap.trace.source },
    res: snap.res, display: snap.display,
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
  const paste = async (ctx, spec, ctl) => runPaste(ctx, toText(spec), ctl);

  // 1. the page's 7 RF.test.add known-answer tests, run in page order on one page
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

  // 2. simulations: every mode at both band-edge channels and mid-band, plus 12/13 and the 1 MHz RBW
  const modes = [[0, '11b', [1, 6, 11, 13]], [1, 'ofdm20', [1, 6, 11, 12, 13]], [2, 'ofdm40', [3, 6, 11]]];
  for (const [mode, name, chs] of modes) {
    const ctx = await fresh();
    for (const ch of chs) cases.push(record({ id: `sim-${name}-ch${ch}`, group: 'mode × channel (defaults)' }, await runSim(ctx, { mode, ch })));
    await done(ctx);
  }
  {
    const ctx = await fresh();
    for (const [mode, name, ch, extra, id, note] of [
      [1, 'ofdm20', 1, { rbwSim: 1e6 }, 'sim-ofdm20-ch1-rbw1mhz', 'restricted-band RBW'],
      [1, 'ofdm20', 11, { rbwSim: 1e6 }, 'sim-ofdm20-ch11-rbw1mhz', 'restricted-band RBW; first state of page test 5'],
      [1, 'ofdm20', 11, { rbwSim: 1e6, pwr: 15 }, 'sim-ofdm20-ch11-15dbm-rbw1mhz', 'second state of page test 5 (margin +5 dB)'],
      [1, 'ofdm20', 11, { rbwSim: 1e6, pwr: 25, lin: -30 }, 'sim-ofdm20-ch11-25dbm-30dbc', 'restricted band above 2483.5 fails'],
      [1, 'ofdm20', 1, { beLim: 30, lin: -30 }, 'sim-ofdm20-ch1-average-method', 'band edge 30 dBc (average method)'],
      [1, 'ofdm20', 6, { gain: 9, pwr: 28 }, 'sim-ofdm20-ch6-9dbi-28dbm', 'antenna 9 dBi: power and PSD limits −3 dB'],
      [0, '11b', 1, { pwr: 30, lin: -25 }, 'sim-11b-ch1-30dbm-25dbc', 'lower band edge fails'],
      [2, 'ofdm40', 3, { rbwSim: 1e6, pwr: 25 }, 'sim-ofdm40-ch3-25dbm-rbw1mhz', '40 MHz at the lowest channel']
    ]) cases.push(record({ id, group: 'simulated settings', note }, await runSim(ctx, { mode, ch, ...extra })));
    await done(ctx);
  }

  // 3. boundary pairs on pasted traces
  const FC = 2437; // channel 6
  const FULL = [2300, 2510]; // covers both restricted bands
  // 3a. 6 dB bandwidth: trapezoid (flat top, 1 dB/kHz skirts) on a 1 kHz grid, so the 6 dB width is
  //     flat + 12 kHz. Pick a centre where the page's float arithmetic gives ≥ 500000 Hz for the 500 kHz design.
  {
    const ctx = await fresh();
    const trap = (centerK, flatK) => ({ kind: 'piecewise', startK: centerK - 2000, stopK: centerK + 2000, stepK: 1, floor: FLOOR, segments: [],
      ramps: [{ centerK, flatK, slopeDbPerK: 1, peak: 0 }] });
    let centerK = kHz(FC);
    for (let i = 0; i < 1000; i++, centerK++) { const t = buildTrace(trap(centerK, 488)); if (M.nDbBandwidth(t.f, t.a, 6).bwHz >= 5e5) break; }
    for (const [flatK, id, b] of [[488, 'bw6-500khz-at-limit', '6 dB BW = 500 kHz (passes)'], [487, 'bw6-499khz-fails', '6 dB BW = 499 kHz, 1 kHz under (edges between grid points)'], [486, 'bw6-498khz-fails', '6 dB BW = 498 kHz']]) {
      const spec = trap(centerK, flatK);
      cases.push(record({ id, group: '6 dB bandwidth boundary', boundary: b }, await paste(ctx, spec, { rbwCsv: 100 }), spec));
    }
    await done(ctx);
  }
  // 3b. conducted power: 20 MHz rectangle, RBW 100 kHz, calibrated with the page's offset field
  for (const [gain, id] of [[2, 'power-2dbi'], [9, 'power-9dbi']]) {
    const ctx = await fresh();
    const lim = L.dts.maxConductedDbm - Math.max(0, gain - L.dts.antennaGainRefDbi);
    const spec = rectSpec(FC, 0, FC - 15, FC + 15, 10);
    const build = (off) => paste(ctx, spec, { rbwCsv: 100, offset: off, gain });
    const { v, snap, calibration } = await calibrate(build, (s) => s.res.pow, lim, 'max', 1, 7);
    cases.push(record({ calibration, id: `${id}-at-limit`, group: 'conducted power boundary', boundary: `channel power = ${lim} dBm limit (passes)` }, snap, spec));
    cases.push(record({ id: `${id}-0p01-over`, group: 'conducted power boundary', boundary: `0.01 dB over ${lim} dBm` }, await build(v + 0.01), spec));
    await done(ctx);
  }
  // 3c. PSD: RBW 3 kHz makes PSD equal the trace level (exact); one calibrated pair at RBW 100 kHz
  {
    const ctx = await fresh();
    for (const [gain, lim] of [[2, 8], [9, 5]]) {
      for (const [lvl, id, b] of [[lim, `psd-${gain}dbi-at-limit`, `PSD = ${lim} dBm/3 kHz (passes)`], [lim + 0.01, `psd-${gain}dbi-0p01-over`, `PSD ${lim + 0.01} dBm/3 kHz`]]) {
        const spec = rectSpec(FC, -20, FC - 15, FC + 15, 10, [{ fromMHz: FC, toMHz: FC, level: lvl, role: 'peak' }]);
        cases.push(record({ id, group: 'PSD boundary', boundary: b }, await paste(ctx, spec, { rbwCsv: 3, gain }), spec));
      }
    }
    const spec = rectSpec(FC, -10, FC - 15, FC + 15, 10, [{ fromMHz: FC, toMHz: FC, level: 0, role: 'peak' }]);
    const build = (off) => paste(ctx, spec, { rbwCsv: 100, offset: off, gain: 2 });
    const { v, snap, calibration } = await calibrate(build, (s) => s.res.psd, 8, 'max', 1, 23);
    cases.push(record({ calibration, id: 'psd-rbw100k-at-limit', group: 'PSD boundary', boundary: 'PSD scaled from 100 kHz = 8 dBm/3 kHz (passes)' }, snap, spec));
    cases.push(record({ id: 'psd-rbw100k-0p01-over', group: 'PSD boundary', boundary: '0.01 dB over' }, await build(v + 0.01), spec));
    await done(ctx);
  }
  // 3d. lower band edge (2390–2400 MHz) dBc, both methods: in-band peak 0 dBm, spur at 2395 MHz
  {
    const ctx = await fresh();
    for (const req of [L.dts.bandEdgeDbc.peakMethod, L.dts.bandEdgeDbc.averageMethod]) {
      for (const [lvl, tag, b] of [[-req, 'at-limit', `${req} dBc exactly (passes)`], [-req + 0.01, '0p01-under', `${req - 0.01} dBc`]]) {
        const spec = rectSpec(2412, -10, FULL[0], FULL[1], 50, [{ fromMHz: 2412, toMHz: 2412, level: 0, role: 'peak' }, { fromMHz: 2394, toMHz: 2396, level: lvl, role: 'spur' }]);
        cases.push(record({ id: `be-low-${req}dbc-${tag}`, group: 'lower band edge boundary', boundary: b }, await paste(ctx, spec, { rbwCsv: 100, beLim: req }), spec));
      }
    }
    // a spur in 2483.5–2500 at −19.99 dBc: the page judges the restricted band only (no dBc check above)
    const spec = rectSpec(2462, -10, FULL[0], FULL[1], 50, [{ fromMHz: 2462, toMHz: 2462, level: 0, role: 'peak' }, { fromMHz: 2488, toMHz: 2490, level: -19.99, role: 'spur' }]);
    cases.push(record({ id: 'be-high-19p99dbc-not-judged', group: 'lower band edge boundary', note: 'spur 19.99 dBc below the peak at 2488–2490 MHz: no page dBc check above 2483.5 MHz' }, await paste(ctx, spec, { rbwCsv: 100, gain: 2 }), spec));
    // a spur below 2390 at −19.99 dBc: outside the page's 2390–2400 window
    const spec2 = rectSpec(2412, -10, FULL[0], FULL[1], 50, [{ fromMHz: 2412, toMHz: 2412, level: 0, role: 'peak' }, { fromMHz: 2385, toMHz: 2387, level: -19.99, role: 'spur' }]);
    cases.push(record({ id: 'be-below2390-19p99dbc-not-judged', group: 'lower band edge boundary', note: 'spur 19.99 dBc at 2385–2387 MHz: outside the page window 2390–2400 MHz' }, await paste(ctx, spec2, { rbwCsv: 100, gain: 2 }), spec2));
    await done(ctx);
  }
  // 3e. restricted bands: RBW 1 MHz, gain 0 makes EIRP = level exactly; gain 2 and RBW 100 kHz calibrated
  {
    const ctx = await fresh();
    for (const [side, spur, fc] of [['above', [2488, 2490], 2462], ['below', [2380, 2382], 2412]]) {
      for (const [lvl, tag, b] of [[RESTRICT_EIRP, 'at-limit', 'EIRP = limit (passes)'], [RESTRICT_EIRP + 0.01, '0p01-over', '0.01 dB over']]) {
        const spec = rectSpec(fc, -30, FULL[0], FULL[1], 50, [{ fromMHz: spur[0], toMHz: spur[1], level: lvl, role: 'spur' }]);
        cases.push(record({ id: `restricted-${side}-0dbi-rbw1m-${tag}`, group: 'restricted band boundary', boundary: `${b}, ${side}` }, await paste(ctx, spec, { rbwCsv: 1000, gain: 0 }), spec));
      }
      for (const [gain, rbw] of [[2, 1000], [2, 100]]) {
        const spec = rectSpec(fc, -30, FULL[0], FULL[1], 50, [{ fromMHz: spur[0], toMHz: spur[1], level: -60, role: 'spur' }]);
        const build = (off) => paste(ctx, spec, { rbwCsv: rbw, gain, offset: off });
        const key = side === 'above' ? 'ru' : 'rl';
        const { v, snap, calibration } = await calibrate(build, (s) => s.res[key].margin, 0, 'min', -1, 15);
        cases.push(record({ calibration, id: `restricted-${side}-${gain}dbi-rbw${rbw}k-at-limit`, group: 'restricted band boundary', boundary: `margin 0 (passes), ${side}` }, snap, spec));
        cases.push(record({ id: `restricted-${side}-${gain}dbi-rbw${rbw}k-0p01-over`, group: 'restricted band boundary', boundary: `0.01 dB over, ${side}` }, await build(v + 0.01), spec));
      }
    }
    // a point exactly at 2483.5 MHz: in band (power, peak) and in the restricted band at once
    const spec = rectSpec(2462, -30, FULL[0], FULL[1], 50, [{ fromMHz: 2483.5, toMHz: 2483.5, level: -35, role: 'spur at 2483.5' }]);
    cases.push(record({ id: 'restricted-point-at-2483p5', group: 'restricted band boundary', note: 'a point exactly at 2483.5 MHz counts in both the band and the restricted band' }, await paste(ctx, spec, { rbwCsv: 1000, gain: 2 }), spec));
    await done(ctx);
  }
  // 3f. §15.215(c)-style containment is not on the page: 20 dB width touching 2400 / 2483.5 (values only)
  {
    const ctx = await fresh();
    for (const [fc, id] of [[2411.5, 'edge-20db-inside-2400'], [2473, 'edge-20db-inside-2483p5'], [2409, 'edge-20db-crosses-2400']]) {
      const spec = { kind: 'piecewise', startK: kHz(FULL[0]), stopK: kHz(FULL[1]), stepK: 50, floor: FLOOR, segments: [], ramps: [{ centerK: kHz(fc), flatK: 18000, slopeDbPerK: 0.01, peak: 0 }] };
      cases.push(record({ id, group: 'channel containment (values only)', note: `trapezoid centred ${fc} MHz, 18 MHz flat top, 10 dB/MHz skirts` }, await paste(ctx, spec, { rbwCsv: 100, gain: 2 }), spec));
    }
    await done(ctx);
  }

  // 4. trace span
  {
    const ctx = await fresh();
    const spans = [
      [[2420, 2455], 'span-inband-only', 'trace inside 2400–2483.5: no band-edge or restricted data'],
      [[2370, 2505], 'span-page-view', 'the page simulation view: 2310–2390 only partly covered'],
      [[2395, 2490], 'span-partial-lower-edge', '2390–2400 only partly covered, 2483.5–2500 partly covered'],
      [[2370, 2505], 'span-page-view-spur-2375-fails', 'partial lower restricted band, violating spur inside the covered part']
    ];
    for (const [[lo, hi], id, note] of spans) {
      const extra = id.endsWith('fails') ? [{ fromMHz: 2375, toMHz: 2376, level: -30, role: 'spur' }] : [];
      const spec = rectSpec(2437, -20, lo, hi, 50, extra);
      cases.push(record({ id, group: 'trace span', note }, await paste(ctx, spec, { rbwCsv: 1000, gain: 2 }), spec));
    }
    // frequency in Hz with auto units, and a reference offset
    const spec = { ...rectSpec(2437, -20, 2380, 2500, 50), unitsHz: true };
    cases.push(record({ id: 'units-hz-offset-2p5', group: 'trace span', note: 'frequency column in Hz (auto units), offset 2.5 dB' }, await paste(ctx, spec, { rbwCsv: 100, offset: 2.5, gain: 2 }), spec));
    await done(ctx);
  }

  await browser.close();

  /* ---------------- write ---------------- */
  const meta = { generator: 'scripts/capture_wifi24.js', page: PAGE, status: 'review', limitsVersion: LIMITS_VERSION, sources: SOURCES,
    captured: 'Playwright, headless Chromium, file://; full-precision values read from the page closure via CDP',
    restrictEirpDbmPerMHz: RESTRICT_EIRP, simDefaults: SIM_DEFAULTS, csvDefaults: CSV_DEFAULTS,
    pastedTrace: 'piecewise: f[i] = (startK + stepK·i)/1000 MHz; a = floor, raised by each ramp (peak − slope·max(0, |k − centerK| − flatK/2)), overridden by each segment whose [fromK, toK] contains k (later wins); pasted as "f,a" lines (String(number)), parsed by the page with its units/offset fields' };
  const write = (name, obj) => fs.writeFileSync(path.join(OUT, name), JSON.stringify(obj, null, 2) + '\n');
  write('wifi24.json', { meta, cases });
  fs.writeFileSync(path.join(OUT, 'traces.json'), '{\n' + Object.keys(TRACES).sort().map((k) => `  ${JSON.stringify(k)}: ${JSON.stringify(TRACES[k])}`).join(',\n') + '\n}\n');
  fs.writeFileSync(path.join(OUT, 'CASES.md'), casesMd(meta, cases));
  console.log(`captured ${cases.length} cases, ${Object.keys(TRACES).length} traces → ${path.relative(ROOT, OUT)}/`);
})().catch((e) => { console.error(e); process.exit(1); });

/* ---------------- CASES.md ---------------- */
function casesMd(meta, cases) {
  const n = (v, d = 4) => (v === null || v === undefined ? '—' : typeof v === 'number' ? (Number.isInteger(v) ? String(v) : v.toFixed(d)) : String(v));
  const verdict = (x) => (typeof x === 'string' ? (x === 'n/a' ? 'n/a' : 'not judged') : x.cls.toUpperCase());
  const L = [];
  L.push('# Wi-Fi 2.4 GHz golden cases (legacy `tools/wifi-24`)', '');
  L.push(`Generated by \`${meta.generator}\` from \`${meta.page}\` (manifest status \`${meta.status}\`), limits ${meta.limitsVersion}. Do not edit by hand; rerun the script.`, '');
  L.push('Full-precision values are in `wifi24.json`; this file shows them to 4 decimals. Traces are in `traces.json` (`sim` = the page simulation, stored exactly; `piecewise` = pasted into the page\'s Load-trace pane, rebuilt exactly from the spec).', '');
  L.push('## What the page judges', '',
    '| Card | Value | Verdict |', '|---|---|---|',
    '| 6 dB bandwidth | `nDbBandwidth(f, a, 6)` over the whole trace | PASS if `bwHz ≥ 500 kHz` |',
    '| Conducted power vs limit | `channelPower` over 2400–2483.5 MHz | PASS if `pow ≤ 30 − max(0, gain − 6)` |',
    '| Peak PSD (3 kHz) | highest trace point in 2400–2483.5 scaled from RBW to 3 kHz | PASS if `psd ≤ 8 − max(0, gain − 6)` |',
    '| Lower band edge (2390–2400 MHz) | in-band peak − highest point in 2390–2400 | PASS if ≥ 20 dBc (peak method) or 30 dBc (average); n/a if no point there |',
    '| Restricted band above 2483.5 MHz | worst of −41.23 − (level + 10·log10(1 MHz / RBW) + gain) over points in 2483.5–2500 | PASS if margin ≥ 0; n/a if no point there |',
    '| Restricted band below 2390 MHz | same over 2310–2390 | same |', '');
  L.push('## Gaps', '',
    '- **§15.247(d) is judged only in 2390–2400 MHz.** The rule covers any 100 kHz outside 2400–2483.5 MHz. The page has no dBc check above 2483.5 MHz (`be-high-19p99dbc-not-judged`) or below 2390 MHz (`be-below2390-19p99dbc-not-judged`).',
    '- **Partial coverage passes.** Restricted bands and the 2390–2400 window are judged on whatever points the trace has. The page\'s own simulation view (2370–2505 MHz) covers only 2370–2390 of the 2310–2390 restricted band (`span-page-view`), and `span-partial-lower-edge` covers 2395–2400 only.',
    '- **No channel-containment check.** The page never checks that the emission (or the 20 dB bandwidth, §15.215(c)) stays inside 2400–2483.5 MHz. `channel containment (values only)` records 20 dB widths near both edges, with no page verdict.',
    '- **Fixed point-to-point gain rule not modelled.** §15.247(c)(1)(i) (1 dB per 3 dB above 6 dBi) is only shown as a note; the page always reduces dB for dB.',
    '- **99% OBW is shown, not judged.**',
    '- **Restricted bands use the §15.209 average limit only.** The trace is treated as an average measurement; the peak limit (20 dB higher, §15.35(b)) is not judged.',
    '- **Antenna gain defaults to 2 dBi on the page.** Every case records the gain it used.',
    '- **Page tests restore their settings** before returning (tests 3–7 end on channel 6, 20 dBm, RBW 100 kHz), so their snapshots all show that state. The states they assert on are captured as simulations: test 5 = `sim-ofdm20-ch11-rbw1mhz` and `sim-ofdm20-ch11-15dbm-rbw1mhz`, test 6 = `sim-ofdm20-ch6`, test 7 = `sim-ofdm20-ch13`.',
    '- **Display rounding.** Band edge and restricted margins show 1 decimal, power and PSD 2. Verdicts use full precision, so `be-low-20dbc-0p01-under` shows "20.0 dBc" with a Fail.', '');
  const groups = [...new Set(cases.map((c) => c.group))];
  for (const gname of groups) {
    L.push(`## ${gname[0].toUpperCase() + gname.slice(1)}`, '');
    L.push('| Case | Mode | Inputs | 6 dB BW (kHz) | OBW (MHz) | Power / limit | PSD / limit | Lower edge dBc @ MHz | Restricted ↑ margin @ MHz | Restricted ↓ margin @ MHz | BW | Pow | PSD | Edge | R↑ | R↓ |');
    L.push('|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|');
    for (const c of cases.filter((x) => x.group === gname)) {
      const r = c.res, k = c.controls, d = c.display;
      const inputs = k.tab === 'sim' ? `mode ${k.mode}, ch ${k.ch}, ${k.pwr} dBm, shoulder ${k.lin}, RBW ${+k.rbwSim / 1e3} kHz, gain ${k.gain}, req ${k.beLim}`
        : `RBW ${k.rbwCsv} kHz, offset ${n(+k.offset, 6)}, gain ${n(+k.gain, 6)}, req ${k.beLim}`;
      const w = (m) => (m ? `${n(m.margin)} @ ${n(m.at)}` : '—');
      L.push(`| \`${c.id}\` | ${c.mode} | ${inputs} | ${n(r.bw.bwHz / 1e3, 3)} | ${n(r.ob.bwHz / 1e6)} | ${n(r.pow)} / ${n(r.powLim)} | ${n(r.psd)} / ${n(r.psdLim)} | ${r.beDbc === null ? '—' : `${n(r.beDbc)} @ ${n(r.beAt)}`} | ${w(r.ru)} | ${w(r.rl)} | ${verdict(d.mBw)} | ${verdict(d.mPow)} | ${verdict(d.mPsd)} | ${verdict(d.mBe)} | ${verdict(d.mRu)} | ${verdict(d.mRl)} |`);
    }
    L.push('');
    const notes = cases.filter((x) => x.group === gname && (x.boundary || x.note || x.knownAnswer || x.calibration));
    if (notes.length) {
      for (const c of notes) {
        const cal = c.calibration ? `calibrated: input ${c.calibration.input} → ${c.calibration.passing} (next ${c.calibration.nextFailingInput} → ${c.calibration.nextFailing})` : null;
        L.push(`- \`${c.id}\`: ${[c.knownAnswer && `page test "${c.knownAnswer}" → ${c.pageTest.ok ? 'ok' : 'FAIL'} (${c.pageTest.detail})`, c.boundary, c.note, cal].filter(Boolean).join('; ')}`);
      }
      L.push('');
    }
  }
  return L.join('\n');
}
