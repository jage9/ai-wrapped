#!/usr/bin/env node
// AI Wrapped renderer: turns the self-contained deck (wrapped.html) into share cards (PNG) and the film (mp4).
//
//   node render.mjs <deck.html> <outdir> [--stills] [--video] [--check] [--bpm 120] [--fps 30] [--slides 1,3,5]
//                   [--limit ms] [--shots t1,t2,...] [--audio track.mp3 --aoff seconds] [--nogl]
//
// Neither --stills nor --video = both. The video is the film (references/motion.md): the deck opened with
// ?film&bpm=B, driven frame by frame by Playwright's fake clock in whole milliseconds, every Web Animation stepped by hand.
// Output: <outdir>/cards/NN-<id>.png (1080x1920), <outdir>/wrapped.mp4 (master, crf 18), <outdir>/wrapped-share.mp4
// (crf 24, for phones and chat apps), <outdir>/shots/f_<ms>.png with --shots.
// It talks to the deck only through window.__wrapped = {go, forward, S, FILM, BEAT, BPM, t0, draw, cur, beat, total, errors, warnings}.
//
// Exit codes: 0 ok · 1 bad usage / render failure · 3 Playwright missing · 4 no usable browser · 5 the deck reports errors
// (a FILMSPEC/beat count mismatch, an unknown card). The last stdout line is `RESULT {json}`.
import { createRequire } from 'node:module';
import { spawn, spawnSync, execSync } from 'node:child_process';
import { existsSync, mkdirSync, statSync } from 'node:fs';
import { resolve, join, dirname } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import os from 'node:os';

const W = 540, H = 960, DPR = 2;            // 9:16 stage, rendered at 1080x1920
const STILL_HOLD = 2000;                    // stills: last beat + 2 s
const TAIL_MS = 600;                        // video: sum(slide.ms) + 600

// ---------- args ----------
const argv = process.argv.slice(2);
const pos = [], opt = {};
const FLAGS = ['--stills', '--video', '--check', '--nogl', '--no-film'], VALS = ['--fps', '--slides', '--limit', '--bpm', '--shots', '--audio', '--aoff'];
for (let i = 0; i < argv.length; i++) {
  const a = argv[i];
  if (FLAGS.includes(a)) opt[a.slice(2)] = true;
  else if (VALS.includes(a)) opt[a.slice(2)] = argv[++i];
  else if (a === '-h' || a === '--help') usage(0);
  else if (a.startsWith('--')) { console.error(`unknown flag ${a}`); usage(1); }
  else pos.push(a);
}
function usage(code) {
  console.log('usage: node render.mjs <deck.html> <outdir> [--stills] [--video] [--check] [--bpm 120] [--fps 30] [--slides 1,3,5] [--limit ms] [--shots t1,t2] [--audio track --aoff s] [--nogl]');
  process.exit(code);
}
if (pos.length !== 2) usage(1);
const deck = resolve(pos[0]), out = resolve(pos[1]);
if (!existsSync(deck)) { console.error(`deck not found: ${deck}`); process.exit(1); }
let doStills = !!opt.stills, doVideo = !!opt.video;
const doCheck = !!opt.check, SHOTS = opt.shots ? opt.shots.split(',').map(Number).filter(x => x >= 0).sort((a, b) => a - b) : null;
if (!doStills && !doVideo && !doCheck && !SHOTS) doStills = doVideo = true;
const FPS = +(opt.fps || 30), LIMIT = +(opt.limit || 0), BPM = +(opt.bpm || 120), AUDIO = opt.audio ? resolve(opt.audio) : null, AOFF = +(opt.aoff || 0);
const FILM = !opt['no-film'];
const only = opt.slides ? opt.slides.split(',').map(Number).filter(Boolean) : null;
if (!(FPS > 0) || !(BPM > 0)) { console.error('--fps and --bpm must be positive numbers'); process.exit(1); }
if (AUDIO && !existsSync(AUDIO)) { console.error(`audio not found: ${AUDIO}`); process.exit(1); }

// ---------- dependency ladder: playwright ----------
const here = dirname(fileURLToPath(import.meta.url));
function globalRoot() { try { return execSync('npm root -g', { stdio: ['ignore', 'pipe', 'ignore'] }).toString().trim(); } catch { return null; } }
function loadPlaywright() {
  // WORK (where `npm i playwright` goes), the skill folder, NODE_PATH, then the global root: never the current folder,
  // where a planted node_modules/playwright would run
  const bases = [dirname(dirname(deck)), join(here, '..'), here, join(os.homedir(), '.ai-wrapped', 'skill')];   // the last: where `npx make-ai-wrapped` puts its bundled playwright-core
  for (const p of (process.env.NODE_PATH || '').split(process.platform === 'win32' ? ';' : ':')) if (p) bases.push(p);
  bases.push(null);   // marks the global root: `npm root -g` runs only if nothing local resolved
  for (let base of bases) {
    if (base === null) { base = globalRoot(); if (!base) continue; }
    const req = createRequire(join(base, 'noop.js'));
    for (const name of ['playwright', 'playwright-core']) {
      try { const at = req.resolve(name, { paths: [base] }); return { pw: req(at), from: dirname(at), name }; } catch {}
    }
  }
  return null;
}
const found = loadPlaywright();
if (!found) {
  console.error('PLAYWRIGHT_MISSING: the video helper is missing. Run `npx make-ai-wrapped` again (it bundles it), or ask the user before running `npm i playwright-core` in the work dir, then re-run this command. wrapped.html still works on its own.');
  process.exit(3);
}
const { chromium } = found.pw;

// ---------- dependency ladder: browser ----------
const ARGS = ['--enable-gpu', '--ignore-gpu-blocklist', ...(process.platform === 'darwin' ? ['--use-angle=metal'] : [])];
async function launch() {
  const tries = [{ channel: 'chrome', label: 'Google Chrome' }, { channel: 'msedge', label: 'Microsoft Edge' }, { label: 'bundled Chromium' }];
  let last;
  for (const t of tries) {
    try { const b = await chromium.launch({ args: ARGS, ...(t.channel ? { channel: t.channel } : {}) }); return { b, label: t.label }; }
    catch (e) { last = e; }
  }
  console.error('NO_BROWSER: neither Google Chrome nor Playwright\'s Chromium could start. Ask the user before running '
    + '`npx playwright install chromium` (~150 MB), then re-run. wrapped.html still works on its own.\n' + String(last?.message || last).split('\n')[0]);
  process.exit(4);
}

// ---------- dependency ladder: ffmpeg ----------
const FFMPEG = process.env.FFMPEG_PATH || 'ffmpeg';
function haveFfmpeg() { try { return spawnSync(FFMPEG, ['-version'], { stdio: 'ignore' }).status === 0; } catch { return false; } }
function ffmpegHint() {
  if (process.platform === 'darwin') return 'brew install ffmpeg';
  if (process.platform === 'win32') return 'winget install Gyan.FFmpeg   (or: choco install ffmpeg)';
  return 'sudo apt install ffmpeg   (Fedora: sudo dnf install ffmpeg · Arch: sudo pacman -S ffmpeg · Alpine: apk add ffmpeg)';
}

const result = { deck, out, browser: null, bpm: BPM, cards: [], video: null, share: null, shots: [], film: null, skipped: [], errors: [], warnings: [] };
const pad = n => String(n).padStart(2, '0');
const slug = s => String(s).toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '').slice(0, 40);
const q = s => s + (opt.nogl ? '&nogl' : '');
const url = s => pathToFileURL(deck).href + q(s);
const sleep = ms => new Promise(r => setTimeout(r, ms));

async function newPage(b) {
  const p = await b.newPage({ viewport: { width: W, height: H }, deviceScaleFactor: DPR });
  p.on('pageerror', e => result.errors.push(e.message));
  p.on('console', m => m.type() === 'error' && result.errors.push(m.text()));
  return p;
}
async function waitForDeck(p) {
  await p.waitForFunction(() => window.__wrapped && Array.isArray(window.__wrapped.S) && window.__wrapped.cur >= 0, null, { timeout: 30000 });
  return p.evaluate(() => window.__wrapped.S.map((s, i) => ({ id: s.id ?? null, ms: +s.ms || 0, beats: Array.isArray(s.beats) && s.beats.length ? s.beats.map(Number) : [0], i })));
}

// ---------- check: the film plan, before anything is rendered ----------
// FILMSPEC.at must match each card's beats one for one; a mismatch (or an unknown card) is a hard error.
async function check(b) {
  const p = await newPage(b);
  await p.goto(url(`?film&bpm=${BPM}&manual`));
  await waitForDeck(p);
  const f = await p.evaluate(() => ({ errors: window.__wrapped.errors, warnings: window.__wrapped.warnings, total: window.__wrapped.total,
    cards: window.__wrapped.S.map(s => ({ id: s.id, len: s.film && s.film.len, at: s.film && s.film.at, auto: !!s.auto, squeezed: !!s.squeezed })) }));
  await p.close();
  result.film = { seconds: +(f.total / 1000).toFixed(2), cards: f.cards };
  result.warnings.push(...f.warnings);
  for (const w of f.warnings) console.log('warn  ' + w);
  console.log(`film: ${f.cards.length} cards, ${(f.total / 1000).toFixed(1)} s at ${BPM} bpm`);
  if (f.errors.length) { for (const e of f.errors) console.error('DECK_ERROR ' + e); result.errors.push(...f.errors); return false; }
  return true;
}

// ---------- stills ----------
async function stills(b) {
  const dir = join(out, 'cards'); mkdirSync(dir, { recursive: true });
  const p = await newPage(b);
  await p.goto(url('?manual'));
  const S = await waitForDeck(p);
  await p.evaluate(() => document.fonts.ready);
  for (const s of S) {
    const n = s.i + 1;
    if (only && !only.includes(n)) continue;
    const already = await p.evaluate(i => window.__wrapped.cur === i, s.i);   // the deck opens on slide 1 by itself
    if (!already) await p.evaluate(i => window.__wrapped.go(i), s.i);
    await p.waitForTimeout(Math.max(...s.beats) + STILL_HOLD);
    const id = s.id != null ? slug(s.id) : '';
    const file = join(dir, id ? `${pad(n)}-${id}.png` : `${pad(n)}.png`);
    await p.screenshot({ path: file });
    result.cards.push(file);
    console.log(`card ${pad(n)}/${pad(S.length)}  ${file}`);
  }
  await p.close();
}

// ---------- the film ----------
// page.clock owns timers, rAF and performance.now; every Web Animation (CSS transitions + keyframes) is paused and
// stepped by hand, so slow screenshots never desync the motion. The clock advances in whole milliseconds that sum
// exactly (round((i+1)·dt) − round(i·dt)): runFor(33.333) would round up and drift ~2% ahead of the frames.
async function openFilm(b) {
  const p = await newPage(b);
  await p.clock.install({ time: 0 });
  await p.clock.pauseAt(1000);                         // time moves only when we step it
  await p.goto(url(FILM ? `?film&bpm=${BPM}` : '?autoplay'));
  // go(0) runs when the embedded font is ready; film time 0 is that moment (__wrapped.t0)
  let t0 = 0;
  for (let k = 0, end = Date.now() + 60000; Date.now() < end && !t0; k++) {   // up to 60 s of real time: a busy or remote box loads slowly
    t0 = await p.evaluate(() => window.__wrapped && (window.__wrapped.FILM ? window.__wrapped.t0 : (window.__wrapped.cur >= 0 ? performance.now() || 1 : 0)));
    if (!t0) { if (k % 8 === 7) await p.clock.runFor(1); else await sleep(25); }
  }
  if (!t0) throw new Error('the deck never started (window.__wrapped.t0 stayed 0); page errors: ' + JSON.stringify(result.errors.slice(0, 5)));
  const lag = Math.round(await p.evaluate(t => performance.now() - t, t0));
  await p.evaluate(() => {
    const el = new WeakMap();
    window.__step = dt => { for (const a of document.getAnimations()) { if (a.playState === 'finished' && !el.has(a)) continue;
      const t = (el.get(a) ?? 0) + dt; el.set(a, t); a.pause(); a.currentTime = t; }
      window.__wrapped.draw?.(); };   // the background, drawn for this exact frame
  });
  const total = (await p.evaluate(() => window.__wrapped.total)) + TAIL_MS;
  return { p, total, lag };
}
async function advance(p, ms) { if (ms > 0) { await p.clock.runFor(ms); await p.evaluate(s => window.__step(s), ms); } }

async function shots(b) {
  const dir = join(out, 'shots'); mkdirSync(dir, { recursive: true });
  const { p, lag } = await openFilm(b);
  let now = lag;
  for (const t of SHOTS) {
    await advance(p, Math.round(t) - now); now = Math.max(now, Math.round(t));
    const file = join(dir, `f_${String(Math.round(t)).padStart(6, '0')}.png`);
    await p.screenshot({ path: file }); result.shots.push(file);
  }
  console.log(`shots: ${SHOTS.length} frames -> ${dir}`);
  await p.close();
}

function encode(args) { return new Promise((res, rej) => { const f = spawn(FFMPEG, args, { stdio: ['ignore', 'inherit', 'inherit'] }); f.on('error', rej); f.on('close', c => c ? rej(new Error(`ffmpeg exited ${c}`)) : res()); }); }

async function video(b) {
  mkdirSync(out, { recursive: true });
  const file = join(out, 'wrapped.mp4'), share = join(out, 'wrapped-share.mp4');
  const { p, total, lag } = await openFilm(b);
  const dur = LIMIT ? Math.min(LIMIT, total) : total, dt = 1000 / FPS, n = Math.round(dur / dt);
  const a = ['-y', '-loglevel', 'error', '-f', 'image2pipe', '-framerate', String(FPS), '-c:v', 'mjpeg', '-i', '-'];
  if (AUDIO) a.push('-ss', String(AOFF), '-i', AUDIO);
  a.push('-vf', 'scale=in_range=pc:out_range=tv', '-c:v', 'libx264', '-preset', 'slow', '-crf', '18', '-maxrate', '16M', '-bufsize', '32M', '-pix_fmt', 'yuv420p', '-color_range', 'tv', '-r', String(FPS));   // JPEG frames are full range; video is TV range
  if (AUDIO) a.push('-map', '0:v', '-map', '1:a', '-c:a', 'aac', '-b:a', '192k', '-af', `afade=t=out:st=${Math.max(0, dur / 1000 - 1.6).toFixed(2)}:d=1.6`, '-shortest');
  a.push('-movflags', '+faststart', file);
  const ff = spawn(FFMPEG, a, { stdio: ['pipe', 'inherit', 'inherit'] });
  let ffErr = null; ff.on('error', e => { ffErr = e; });
  const done = new Promise(r => ff.on('close', r));
  const t0 = Date.now();
  console.log(`film: ${n} frames @ ${FPS} fps = ${(dur / 1000).toFixed(1)} s of ${(total / 1000).toFixed(1)} s, ${BPM} bpm${lag ? `, started ${lag} ms late` : ''}`);
  for (let i = 0; i < n; i++) {
    if (ffErr) throw ffErr;
    const buf = await p.screenshot({ type: 'jpeg', quality: 93 });
    if (!ff.stdin.write(buf)) await new Promise(r => ff.stdin.once('drain', r));
    await advance(p, Math.round((i + 1) * dt) - Math.round(i * dt));   // whole ms that sum exactly: the clock never drifts from the frames
    if (i % 300 === 0) console.log(`frame ${i}/${n}  ${((Date.now() - t0) / 1000).toFixed(0)}s`);
  }
  ff.stdin.end();
  const code = await done;
  if (code !== 0) throw new Error(`ffmpeg exited ${code}`);
  await p.close();
  result.video = file;
  console.log(`film done: ${n} frames in ${((Date.now() - t0) / 1000).toFixed(0)} s  ${file} (${(statSync(file).size / 1e6).toFixed(1)} MB)`);
  // the share copy: same frames, smaller file for phones and chat apps
  await encode(['-y', '-loglevel', 'error', '-i', file, '-c:v', 'libx264', '-preset', 'slow', '-crf', '24', '-pix_fmt', 'yuv420p', '-color_range', 'tv',
    ...(AUDIO ? ['-c:a', 'copy'] : []), '-movflags', '+faststart', share]);
  result.share = share;
  console.log(`share copy: ${share} (${(statSync(share).size / 1e6).toFixed(1)} MB)`);
}

// ---------- main ----------
if (doVideo && !haveFfmpeg()) {
  console.error(`NO_FFMPEG: ffmpeg not found, so no video this time (stills only). Install it with: ${ffmpegHint()}. `
    + 'wrapped.html?film plays the film live in any browser meanwhile.');
  result.skipped.push('video: ffmpeg missing');
  doVideo = false; doStills = true;
}
const { b, label } = await launch();
result.browser = `${label} via ${found.name} (${found.from})${opt.nogl ? ' · no WebGL' : ''}`;
console.log(`browser: ${result.browser} · ${os.platform()}`);
let failed = false, deckErr = false;
try {
  if (!(await check(b))) deckErr = true;
  else {
    if (SHOTS) await shots(b);
    if (doStills) await stills(b);
    if (doVideo) await video(b);
  }
} catch (e) { failed = true; result.errors.push(String(e?.message || e)); console.error(e); }
finally { await b.close(); }
if (result.errors.length) console.log(`page errors: ${JSON.stringify(result.errors.slice(0, 10))}`);
console.log('RESULT ' + JSON.stringify(result));
process.exit(deckErr ? 5 : failed ? 1 : 0);
