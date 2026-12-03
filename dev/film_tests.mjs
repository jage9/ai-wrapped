#!/usr/bin/env node
// The film premortem (HANDOFF §8 / references/motion.md) as runnable checks, on one built deck.
//
//   NODE_PATH=<dir with playwright> node dev/film_tests.mjs <deck.html> <outdir> [--bpm 120]
//
// Writes <outdir>/sheet-cuts.html + .png (every cut at -400/-150/+100/+350/+600/+900/+1300 ms), sheet-outs.png
// (around every data-out), shots/ (projects pick, the shake) and report.json. Prints PASS/FAIL per test; exit 1 on a FAIL.
// The contact sheets are for a human (or an agent) to look at: no shapes in a cut, only colour; no text over text.
import { createRequire } from 'node:module';
import { mkdirSync, writeFileSync, readFileSync } from 'node:fs';
import { resolve, join } from 'node:path';
import { pathToFileURL } from 'node:url';

const req = createRequire(join(process.cwd(), 'noop.js'));
const { chromium } = req('playwright');
const [deckArg, outArg, ...rest] = process.argv.slice(2);
if (!deckArg || !outArg) { console.log('usage: node dev/film_tests.mjs <deck.html> <outdir> [--bpm 120]'); process.exit(1); }
const BPM = rest.includes('--bpm') ? +rest[rest.indexOf('--bpm') + 1] : 120;
const deck = resolve(deckArg), out = resolve(outArg), shotsDir = join(out, 'shots');
mkdirSync(shotsDir, { recursive: true });
const FPS = 30, dt = 1000 / FPS;
const report = { deck, bpm: BPM, tests: {} };
let failed = 0;
const res = (k, ok, info) => { report.tests[k] = { ok, ...info }; if (!ok) failed++; console.log(`${ok ? 'PASS' : 'FAIL'}  ${k}  ${JSON.stringify(info).slice(0, 300)}`); };

const b = await chromium.launch({ channel: 'chrome', args: ['--enable-gpu', '--ignore-gpu-blocklist', '--use-angle=metal'] }).catch(() => chromium.launch());
const errors = [];

async function openFilm() {
  const p = await b.newPage({ viewport: { width: 540, height: 960 }, deviceScaleFactor: 2 });
  p.on('pageerror', e => errors.push(e.message));
  await p.clock.install({ time: 0 }); await p.clock.pauseAt(1000);
  await p.goto(pathToFileURL(deck).href + `?film&bpm=${BPM}`);
  let t0 = 0;
  for (let k = 0, end = Date.now() + 60000; Date.now() < end && !t0; k++) { t0 = await p.evaluate(() => window.__wrapped?.t0 || 0); if (!t0) { if (k % 8 === 7) await p.clock.runFor(1); else await new Promise(r => setTimeout(r, 25)); } }
  if (!t0) throw new Error('t0 never set: ' + JSON.stringify(errors));
  await p.evaluate(() => { const el = new WeakMap();
    window.__step = d => { for (const a of document.getAnimations()) { if (a.playState === 'finished' && !el.has(a)) continue; const t = (el.get(a) ?? 0) + d; el.set(a, t); a.pause(); a.currentTime = t; } window.__wrapped.draw?.(); }; });
  const info = await p.evaluate(() => ({ BEAT: window.__wrapped.BEAT, total: window.__wrapped.total,
    S: window.__wrapped.S.map(s => ({ id: s.id, ms: s.ms, beats: s.beats, film: s.film, list: !!s.list })) }));
  let i = 0, now = 0;   // frame index; film time in ms (whole ms, as the renderer steps)
  const frame = async () => { const s = Math.round((i + 1) * dt) - Math.round(i * dt); await p.clock.runFor(s); await p.evaluate(x => window.__step(x), s); i++; now = Math.round(i * dt); };
  const stepTo = async t => { while (Math.round((i + 1) * dt) <= t) await frame(); };
  return { p, info, stepTo, frame, get now() { return now; } };
}
const VIS = `(el => { const out = []; const w = document.createTreeWalker(el, NodeFilter.SHOW_TEXT); let n;
  while ((n = w.nextNode())) { const t = n.textContent.trim(); if (!t) continue; let ok = true;
    for (let x = n.parentElement; x && x !== el.parentElement; x = x.parentElement) { const cs = getComputedStyle(x);
      if (cs.display === 'none' || cs.visibility === 'hidden' || +cs.opacity < 0.05) { ok = false; break; } }
    if (ok) out.push(t); }
  return out.join(' ').replace(/\\s+/g, ' ').trim(); })`;

// ---------- static: P4 (movement, never light) and film-only class names ----------
{ const html = readFileSync(deck, 'utf8').replace(/data:[a-z/+-]+;base64,[A-Za-z0-9+/=]+/g, '');
  const ALLOW = new Set(['pfp']);   // the summary portrait's one bump: a picture, like the art filter (owner's film.css)
  const light = [...html.matchAll(/@keyframes\s+([\w-]+)\s*\{((?:[^{}]*\{[^{}]*\})*)\s*\}/g)]
    .filter(m => /brightness\(|drop-shadow|box-shadow|glow/.test(m[2]) && !ALLOW.has(m[1])).map(m => m[1]);
  const js = [...html.matchAll(/\.animate\(\[[^\]]*(brightness|drop-shadow|box-shadow)[^\]]*\]/g)].map(m => m[0].slice(0, 80));
  res('3-no-light-hits', !light.length && !js.length, { keyframes: light, animate: js });
  const film = new Set([...html.matchAll(/html\.film[^{]*\{/g)].flatMap(m => [...m[0].matchAll(/\.([a-z][\w-]*)/g)].map(x => x[1])));
  const hooks = new Set([...html.matchAll(/classList\.(?:add|toggle)\('([\w-]+)'/g)].map(m => m[1]));
  const css = html.slice(html.indexOf('<style'), html.indexOf('</style>'));
  const clash = [...hooks].filter(c => film.has(c) && !['on', 'shown', 'gone', 'leave', 'end', 'off', 'dim', 'tickon'].includes(c))
    .filter(c => [...css.matchAll(new RegExp(`(^|[},])\\s*([^{}]*\\.${c}(?![\\w-])[^{}]*)\\{`, 'g'))].some(m => !/html\.film/.test(m[2])));
  res('10-film-class-names', !clash.length, { clash }); }

// ---------- pass 1: walk the whole film frame by frame (no screenshots): cut frames + when every number lands ----------
const A = await openFilm();
const { BEAT, S, total } = A.info;
const starts = S.reduce((a, s) => (a.push(a.at(-1) + s.ms), a), [0]);   // starts[i] = cut into card i; starts[n] = end
{
  const bad = S.filter(s => !s.film || s.ms !== Math.round(s.film.len * BEAT) || s.film.at.length !== s.beats.length).map(s => s.id);
  res('11-length-budget', total <= 100000, { seconds: total / 1000, cards: S.length, ...(total < 60000 ? { warn: 'FILM_SHORT: fine for a thin deck, never padded' } : {}) });
  res('15-spec-shape', !bad.length, { bad, note: 'every card: ms = len×BEAT, one at per beat' });
}
await A.p.evaluate(() => { window.__lands = [];
  new MutationObserver(ms => { for (const m of ms) { const c = m.target.closest?.('data.ct'); if (!c || c.querySelector('.od') || !c.textContent || c.textContent === '0') continue;
    const r = c.getBoundingClientRect(); window.__lands.push({ cur: window.__wrapped.cur, t: performance.now() - window.__wrapped.t0, text: c.textContent, x: r.x, y: r.y, w: r.width, h: r.height }); } })
    .observe(document.getElementById('slides'), { childList: true, subtree: true, characterData: true }); });
const cuts = [], T1 = Date.now();
{ let last = 0; while (A.now < total + 300) { await A.frame(); const c = await A.p.evaluate(() => window.__wrapped.cur); if (c !== last) { cuts.push({ to: c, t: A.now }); last = c; } } }
const drift = cuts.map(c => ({ to: S[c.to].id, at: c.t, want: starts[c.to], off: c.t - starts[c.to] }));
res('1-cuts-on-the-grid', drift.length === S.length - 1 && drift.every(d => Math.abs(d.off) <= dt + 1), { worst: Math.max(0, ...drift.map(d => Math.abs(d.off))), cuts: drift.length });
console.log(`pass 1: ${((Date.now() - T1) / 1000).toFixed(0)} s`);
const lands = (await A.p.evaluate(() => window.__lands)).filter(l => l.w > 0);
await A.p.close();

// ---------- pass 2: shots (contact sheets, number lands, projects pick, the shake, text at ms-BEAT) ----------
const want = [];   // {t, kind, ...}
const CUT_OFF = [-400, -150, 100, 350, 600, 900, 1300];
for (let k = 1; k < S.length; k++) for (const o of CUT_OFF) want.push({ t: starts[k] + o, kind: 'cut', row: k, col: o });
const outs = await (async () => { const p = await b.newPage(); await p.goto(pathToFileURL(deck).href + '?manual');
  await p.waitForFunction(() => window.__wrapped && window.__wrapped.cur >= 0);
  const o = await p.evaluate(() => [...document.querySelectorAll('#slides > *')].map((el, i) => [...new Set([...el.querySelectorAll('[data-out]')].map(n => +n.dataset.out))].map(b => ({ i, b }))).flat());
  await p.close(); return o; })();
for (const { i, b: bb } of outs) for (const o of [-150, 100, 350, 600]) want.push({ t: starts[i] + S[i].beats[bb] + o, kind: 'out', row: `${i}:${bb}`, col: o });
for (const l of lands) for (const o of [-dt, dt]) want.push({ t: Math.round(l.t + o), kind: 'land', land: l, side: o < 0 ? 'before' : 'after' });
S.forEach((s, i) => { want.push({ t: starts[i + 1] - BEAT, kind: 'text', i });
  if (s.id === 'projects' && s.film?.at?.[1] === 0) for (const bt of [1.6, 2.4]) want.push({ t: Math.round(starts[i] + bt * BEAT), kind: 'pick', bt });
  if (s.id === 'archetype') want.push({ t: Math.round(starts[i] + s.beats[1] + 120), kind: 'shake' }); });
const MID = Math.round(total / 2); want.push({ t: MID, kind: 'mid' });
want.sort((x, y) => x.t - y.t);

const B = await openFilm();
const shots = [], texts = {};
let mid = null;
for (const w of want) {
  if (w.t < 0) continue;
  await B.stepTo(w.t);
  if (w.kind === 'text') { texts[w.i] = await B.p.evaluate(`${VIS}(document.querySelectorAll('#slides > *')[${w.i}])`); continue; }
  if (w.kind === 'land') { const l = w.land; w.buf = await B.p.screenshot({ clip: { x: l.x - 4, y: l.y - 4, width: l.w + 8, height: l.h + 8 } }); writeFileSync(join(shotsDir, `land_${Math.round(l.t)}_${w.side}.png`), w.buf); shots.push(w); continue; }
  if (w.kind === 'mid') { mid = await B.p.screenshot(); continue; }
  const name = `${w.kind}_${String(w.t).padStart(6, '0')}.png`; w.file = join(shotsDir, name);
  await B.p.screenshot({ path: w.file, scale: 'css' }); shots.push(w);
}
await B.p.close();

// determinism: the same frame from a second, identical run
{ const C = await openFilm(); await C.stepTo(MID); const again = await C.p.screenshot(); await C.p.close();
  const d = await diff(mid, again); res('13-deterministic', d.mean < 0.002, { t: MID, ...d }); }

// numbers do not jump when the meter hands over to plain text
{ const pairs = {}; for (const s of shots.filter(s => s.kind === 'land')) (pairs[s.land.t + s.land.text] ||= {})[s.side] = s;
  const rows = [];
  for (const [k, v] of Object.entries(pairs)) if (v.before && v.after) rows.push({ text: v.before.land.text, card: S[v.before.land.cur]?.id, ...(await diff(v.before.buf, v.after.buf)) });
  const worst = rows.sort((x, y) => y.mean - x.mean)[0];
  // 0.04: grain alone scores ~0.02; a 1 px easing tail on every digit edge of a narrow crop (3 digits) scores ~0.032. A swap or reflow is far above.
  res('2-numbers-land-still', rows.every(r => r.mean < 0.04), { numbers: rows.length, worst }); }

// the film shows what the stills show: visible text at ms − BEAT vs the still
{ const p = await b.newPage({ viewport: { width: 540, height: 960 } }); await p.goto(pathToFileURL(deck).href + '?manual');
  await p.waitForFunction(() => window.__wrapped && window.__wrapped.cur >= 0); await p.evaluate(() => document.fonts.ready);
  const miss = [], deckBeats = await p.evaluate(() => window.__wrapped.S.map(s => s.beats));   // the deck's timing, not the film's
  const norm = s => s.replace(/\s+/g, '');   // odometer columns and split digits add spaces, not text
  for (let i = 0; i < S.length; i++) {
    if (i) await p.evaluate(x => window.__wrapped.go(x), i);
    await p.waitForTimeout(Math.max(...deckBeats[i]) + 1800);
    const x = norm(await p.evaluate(`${VIS}(document.querySelectorAll('#slides > *')[${i}])`)), y = norm(texts[i] || '');
    if (x !== y) { let k = 0; while (k < x.length && x[k] === y[k]) k++; miss.push({ card: S[i].id, at: k, still: x.slice(Math.max(0, k - 30), k + 80), film: y.slice(Math.max(0, k - 30), k + 80) }); }
  }
  await p.close();
  res('5-film-matches-stills', !miss.length, { cards: S.length, miss }); }

// projects pick: formed and still between beats 1.6 and 2.4 (only the camera push moves)
{ const pk = shots.filter(s => s.kind === 'pick');
  if (pk.length === 2) { const d = await diff(readFileSync(pk[0].file), readFileSync(pk[1].file)); res('6-projects-formed-before-motion', d.mean < 0.06, { ...d, shots: pk.map(s => s.file) }); }
  else report.tests['6-projects-formed-before-motion'] = { ok: true, skipped: 'no projects wall in this deck' }; }

// contact sheets
async function sheet(name, kind, label) {
  const sel = shots.filter(s => s.kind === kind); if (!sel.length) return null;
  const rows = [...new Set(sel.map(s => s.row))], cols = [...new Set(sel.map(s => s.col))].sort((x, y) => x - y);
  const html = `<!doctype html><body style="margin:0;background:#111;color:#ccc;font:12px/1.2 system-ui">
  <table style="border-spacing:4px">${'<tr><td></td>' + cols.map(c => `<td>${c > 0 ? '+' : ''}${c} ms</td>`).join('') + '</tr>'}
  ${rows.map(r => `<tr><td style="width:90px">${label(r)}</td>${cols.map(c => { const s = sel.find(x => x.row === r && x.col === c);
    return `<td>${s ? `<img src="${pathToFileURL(s.file).href}" width="135" height="240" style="display:block">` : ''}</td>`; }).join('')}</tr>`).join('')}</table></body>`;
  const f = join(out, `${name}.html`); writeFileSync(f, html);
  const p = await b.newPage({ viewport: { width: 1100, height: 400 } }); await p.goto(pathToFileURL(f).href);
  await p.screenshot({ path: join(out, `${name}.png`), fullPage: true }); await p.close();
  return join(out, `${name}.png`);
}
report.sheets = [await sheet('sheet-cuts', 'cut', r => `${S[r - 1].id} → ${S[r].id}`), await sheet('sheet-outs', 'out', r => { const [i, bb] = r.split(':'); return `${S[i].id} b${bb}`; })].filter(Boolean);
report.shots = shots.filter(s => s.kind === 'pick' || s.kind === 'shake').map(s => s.file);
res('9-no-page-errors', !errors.length, { errors: errors.slice(0, 5) });

async function diff(a, c) {   // mean and max absolute channel difference, 0..1
  const p = await b.newPage();
  const r = await p.evaluate(async ([x, y]) => { const load = s => new Promise(r => { const i = new Image(); i.onload = () => r(i); i.src = 'data:image/png;base64,' + s; });
    const [i1, i2] = await Promise.all([load(x), load(y)]); const w = Math.min(i1.width, i2.width), h = Math.min(i1.height, i2.height);
    const g = im => { const c = new OffscreenCanvas(w, h).getContext('2d'); c.drawImage(im, 0, 0); return c.getImageData(0, 0, w, h).data; };
    const d1 = g(i1), d2 = g(i2); let s = 0, m = 0; for (let k = 0; k < d1.length; k += 4) for (let j = 0; j < 3; j++) { const v = Math.abs(d1[k + j] - d2[k + j]); s += v; if (v > m) m = v; }
    return { mean: +(s / (w * h * 3 * 255)).toFixed(4), max: +(m / 255).toFixed(3) }; }, [a.toString('base64'), c.toString('base64')]);
  await p.close(); return r;
}
await b.close();
writeFileSync(join(out, 'report.json'), JSON.stringify(report, null, 1));
console.log(`sheets: ${report.sheets.join('  ')}`);
process.exit(failed ? 1 : 0);
