# AI Wrapped

Your year with AI, Spotify Wrapped style. Your own coding agent reads your local history and makes you a deck:
share cards, a video and a playable page. It roasts your habits, gives your projects codenames, and names your AI
persona. Everything is computed on your machine. Nothing is uploaded.

![Six cards from an AI Wrapped deck: cover, API bill, top projects, swear curve, AI personality, summary](examples/demo/ai-wrapped-demo.jpg)

*The author's own 2026, made with this skill.*

## Make yours

Paste this into Claude Code, Codex, Antigravity, OpenCode or any agent that can run commands:

```text
Run npx make-ai-wrapped and make my AI Wrapped.
```

That's it. Your agent installs the skill, asks you one question (what to include, how hard to roast), shows you one
review, then makes your cards, video and playable deck.

**What `npx make-ai-wrapped` does:** it copies the skill to `~/.ai-wrapped/skill/`, and into the skills folder of Claude Code,
Codex or `~/.agents` if you have them, so next year you can just ask for "my AI wrapped". No dependencies, no install
scripts, no network calls, and it reads none of your history. It's [under 50 lines](bin/make-ai-wrapped.mjs) if you want to check.

Other ways in:

```bash
npx skills add technonium/ai-wrapped -g
```

```bash
claude plugin marketplace add technonium/ai-wrapped
```

```bash
claude plugin install ai-wrapped@technonium
```

Agents that need a path: the skill is `skills/ai-wrapped/SKILL.md` in this repo.

## What it reads

| Coding agents | Extras |
|---|---|
| Claude Code, Codex (CLI and app), Gemini CLI, Antigravity, OpenCode, Kilo, Cursor, Grok Build | superwhisper and Wispr Flow (word counts, never transcripts), ChatGPT / Claude.ai / Gemini chat exports you hand over, Ollama / LM Studio / Hugging Face models, AI co-authored git commits, GitHub contributions (only if you say yes) |

Other agents it finds on your disk (Copilot CLI, Cline, Roo, Goose, Hermes, OpenClaw, Kiro, Droid, Zed, Continue,
Aider and more) are offered as opt-in: if you say yes, your agent writes a small reader spec for them (no code).

One tool gets a solo deck. Two get a rivalry. Three or more get "the rotation".

## Privacy

- Read-only. Scripts read your history and write only to `~/.ai-wrapped/<year>/` (folder mode 700, files 600).
- Your agent sees counts and aggregates, never your prompts. Prompt text is turned into numbers inside the scripts.
- Real project names never appear in the output. Each project gets a codename, and the build fails if a real name slips through.
- Credential files (`auth.json`, OAuth tokens, keys) are never opened.
- No telemetry. The only network calls are optional and need your yes: GitHub contributions through your own `gh`,
  custom art through your own Codex (only the art prompt is sent), and looking up the official price of a model the
  bundled price table doesn't know yet (only the model's name is searched).

## Requirements

Python 3.9+ (`py` or `python` on Windows). Node 18+ and ffmpeg for cards and video (without them you still get the
playable `wrapped.html`). Uses your installed Chrome when it can, so there's no big browser download.

## Reporting a bug

Paste the output of `python3 skills/ai-wrapped/scripts/detect.py` (folder names, file counts and dates only) and what
went wrong. Please never paste your logs, `summary.md`, `stats.json` or anything from `~/.ai-wrapped/`: they describe
your projects.

## Developing

Tests run only on synthetic homes, never on your own history:

```bash
python3 dev/make_fixtures.py && python3 dev/test_fixtures.py     # collectors, stats, leak scan
python3 dev/film_profiles.py                                      # eight fixture decks
node dev/film_tests.mjs <deck>/wrapped.html <outdir>              # the film tests and contact sheets
python3 dev/release_check.py                                      # nothing personal or secret ships
```

The scripts read system paths (`/Applications`, the word list) under `AIW_SYSROOT` (default `/`), so a test can point
everything at a fixture. Eval cases live in `skills/ai-wrapped/evals/`; `dev/run_evals_local.md` says how to run them.

## Liked it?

Star the repo so other people find it, and tag me when you post yours. I'd love to see what you made:
X [@Technonium](https://x.com/Technonium) · LinkedIn [harshitchaudhari](https://www.linkedin.com/in/harshitchaudhari/) · [harshitchaudhari.com](https://harshitchaudhari.com)

MIT licensed.
