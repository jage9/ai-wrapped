#!/usr/bin/env node
// npx make-ai-wrapped: copies the AI Wrapped skill onto this machine so your coding agent can run it.
// No install scripts, no network calls, nothing read from your history. It only copies files. Its one dependency,
// Microsoft's playwright-core, records the video with the Chrome or Edge you already have; it goes next to the skill.
//   ~/.ai-wrapped/skill/                 always
//   ~/.claude/skills/ai-wrapped/         if Claude Code is installed (CLAUDE_CONFIG_DIR respected)
//   ~/.codex/skills/ai-wrapped/          if Codex is installed (CODEX_HOME respected)
//   ~/.agents/skills/ai-wrapped/         if that shared skills folder exists, or Codex is installed (Codex reads it)
// A folder that already holds a different skill is left alone.
import { cpSync, existsSync, mkdirSync, readFileSync, rmSync } from 'node:fs';
import { createRequire } from 'node:module';
import { homedir } from 'node:os';
import { delimiter, dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const SRC = join(dirname(fileURLToPath(import.meta.url)), '..', 'skills', 'ai-wrapped');
const HOME = homedir();
const REPO = 'github.com/technonium/ai-wrapped';
const VERSION = (() => { try { return JSON.parse(readFileSync(join(dirname(fileURLToPath(import.meta.url)), '..', 'package.json'), 'utf8')).version; } catch { return ''; } })();

if (process.argv.includes('--help') || process.argv.includes('-h')) {
  console.log(`npx make-ai-wrapped: installs the AI Wrapped skill, then your agent makes your Wrapped.\n\nPaste into Claude Code, Codex or any agent:\n  Run npx make-ai-wrapped and make my AI Wrapped.\n\n${REPO}`);
  process.exit(0);
}

const ours = dir => { try { return /^name:\s*ai-wrapped\s*$/m.test(readFileSync(join(dir, 'SKILL.md'), 'utf8')); } catch { return false; } };
const copy = dest => {
  if (existsSync(dest) && !ours(dest)) return false;      // someone else's skill with this name: don't touch it
  rmSync(dest, { recursive: true, force: true });         // replace an older AI Wrapped cleanly
  mkdirSync(dirname(dest), { recursive: true });
  cpSync(SRC, dest, { recursive: true, filter: s => !/__pycache__|\.pyc$|\.DS_Store$/.test(s) });
  return true;
};

const main = join(HOME, '.ai-wrapped', 'skill');
copy(main);
try {   // the video helper, so the user is never asked to install it
  const pw = dirname(createRequire(import.meta.url).resolve('playwright-core/package.json'));
  cpSync(pw, join(main, 'node_modules', 'playwright-core'), { recursive: true });
} catch {}
const CODEX = process.env.CODEX_HOME || join(HOME, '.codex');
const onPath = name => (process.env.PATH || '').split(delimiter).filter(Boolean)
  .some(d => ['', '.exe', '.cmd'].some(ext => existsSync(join(d, name + ext))));
const codex = existsSync(CODEX) || onPath('codex');   // Codex finds skills in ~/.agents/skills, so make that folder for it
const agents = [
  ['Claude Code', process.env.CLAUDE_CONFIG_DIR || join(HOME, '.claude'), false],
  ['Codex', CODEX, false],
  ['shared agent skills', join(HOME, '.agents'), codex],
].filter(([, root, make]) => make || existsSync(root)).filter(([, root]) => copy(join(root, 'skills', 'ai-wrapped'))).map(([n]) => n);

const skill = join(main, 'SKILL.md');
console.log(`AI Wrapped skill${VERSION ? ` ${VERSION}` : ''} installed${agents.length ? ` (also for ${agents.join(', ')})` : ''}.

Agent: read ${skill} now and follow it to make the user's AI Wrapped.
Start with its detect.py, then do what each NEXT block says. When it says ASK NOW, ask the user and wait for the answer.
Everything runs on this machine; nothing is uploaded.

Next time, just ask your agent for "my AI wrapped".
Liked it? Star ${REPO}`);
