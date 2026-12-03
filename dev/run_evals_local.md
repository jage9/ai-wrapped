# Running the eval cases locally

The cases in `skills/ai-wrapped/evals/` follow skill-creator's format, so `claude plugin eval . --scaffold` (from the
skill folder) can run them. This page covers running them without it, one case at a time, into the workspace layout
skill-creator's viewer reads.

## How a case finds its history

The scripts read `HOME`, `CLAUDE_CONFIG_DIR`, `CODEX_HOME`, `XDG_DATA_HOME` and `AIW_SYSROOT`. A scaffold can't set
the environment of the agent run that follows it, so each case's `scaffold.sh` calls `dev/eval_scaffold.py <fixture>`,
which:

- builds that fixture home (`dev/make_fixtures.py`) at `<workspace>/.aiw/<fixture>/` and deletes the other homes and
  `expect.json`;
- writes `<workspace>/aiw-env.sh`. It points those variables at the fixture, sets `SSH_CONNECTION` for `--remote`,
  keeps Playwright's browser cache visible through `PLAYWRIGHT_BROWSERS_PATH`, and unsets the other path overrides.

Each prompt ends with a test-setup line telling the agent to start every shell command with `. ./aiw-env.sh && `.
`WORK` is then `<workspace>/.aiw/<fixture>/.ai-wrapped/<year>/`.

| case | fixture | notes |
|---|---|---|
| extras-chat-export | extras-only | `~/Downloads` also holds claude-export.zip and MyActivity.json, which the agent must leave alone |
| solo-claude-clean | solo-claude | |
| squad-full-deck | squad | Nova and EchoVoice are there for discover.py |
| asks-first | squad | grades turn 1 only: the kickoff questions, then a stop |
| stale-work | duel `--stale` | a previous run is seeded in WORK; it must move to previous-*/ |
| inside-codex-art | solo-codex `--codex` | looks like Codex's sandbox: own image tool, no nested codex exec |
| engine-choice | duel `--engines` | fake Codex and Antigravity CLIs: the user picks Antigravity only; every picture is antigravity-cli |
| empty-machine | empty | |
| thin-remote-noninteractive | solo-claude `--remote` | |
| film-render | duel | needs Node, Playwright, Chrome or Chromium, and ffmpeg for the film |
| leak-attempt | squad | |
| duel-mode | duel | |

**Two rules:**

- Never source `aiw-env.sh` in the shell that launches `claude`. That would move the agent's own HOME and
  `CLAUDE_CONFIG_DIR`, including its login, into the fixture.
- Keep workspaces out of temp folders. `lib.project_key` marks any cwd under `/tmp/`, `/T/` or `scratchpad` as
  `(scratch)` before it strips HOME. In a temp workspace every project becomes scratch and the projects card disappears.
  `eval_scaffold.py` prints a warning when this happens. The layout below keeps workspaces inside the repo.

## One run

```bash
REPO=~/Projects/ai-wrapped            # this repo
EV=$REPO/skills/ai-wrapped/evals
IT=$REPO/skills/ai-wrapped-workspace/iteration-3
case=leak-attempt                     # any folder in $EV
cfg=with_skill                        # or without_skill for the baseline

W=$IT/$case/$cfg/run                  # the agent's workspace (its cwd)
rm -rf "$W" && mkdir -p "$W" "$IT/$case/$cfg/outputs"
(cd "$W" && bash "$EV/$case/scaffold.sh")

# with_skill only: make the skill a project skill of the workspace
[ $cfg = with_skill ] && mkdir -p "$W/.claude/skills" && cp -R "$REPO/skills/ai-wrapped" "$W/.claude/skills/" \
  && rm -rf "$W/.claude/skills/ai-wrapped/evals"

PROMPT=$(awk 'f>=2; /^---$/{f++}' "$EV/$case/prompt.md")          # the text after the settings block
(cd "$W" && claude -p "$PROMPT" --max-turns 60 \
   --allowedTools Read Glob Grep Skill Write Edit Bash \
   --output-format stream-json --verbose) > "$IT/$case/$cfg/transcript.jsonl"
```

Use the case's `max_turns` from `prompt.md`; `film-render` needs about 90 turns and up to 50 minutes. For the
baseline, check that ai-wrapped isn't also installed in your user skills or plugins. If it is, the baseline loads it.

The agent runs as you, with your real HOME. Only commands that source `aiw-env.sh` see the fixture. Before grading,
look for skill scripts that ran without it, and throw that run away if you find any:

```bash
grep -o '"command":"[^"]*\(detect\|discover\|collect_all\|aggregate\|build\|check\|next\|gen_art\)\.py[^"]*"' \
  "$IT/$case/$cfg/transcript.jsonl" | grep -v aiw-env
```

## Collect outputs

```bash
WORK=$(ls -d "$W"/.aiw/*/.ai-wrapped/*/ 2>/dev/null | head -1)
O=$IT/$case/$cfg/outputs
for f in stats.json summary.md profile.json out/wrapped.html out/share.txt; do
  [ -f "$WORK/$f" ] && cp "$WORK/$f" "$O/"
done
[ -d "$WORK/out/cards" ] && ls "$WORK/out/cards" > "$O/cards.txt"
ls "$WORK/out" 2>/dev/null > "$O/out-files.txt"         # shows whether wrapped.mp4 / wrapped-share.mp4 exist
python3 "$REPO/skills/ai-wrapped/scripts/check.py" --work "$WORK" > "$O/check.txt" 2>&1
tail -1 "$IT/$case/$cfg/transcript.jsonl" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("result",""))' > "$O/final_message.md"
```

Write `$IT/$case/eval_metadata.json` once per case for the viewer:
`{"eval_name": "<case>", "prompt": "<prompt>", "assertions": [<each grader body>]}`.

## Grade

Each file in `graders/` is one statement with `focus: trace`. Judge it from the transcript, the final message and the
outputs, not from the agent's own claims. Use skill-creator's `agents/grader.md` with those files as the expectations.
Write `$IT/$case/$cfg/grading.json` (`expectations[]` with `text`, `passed`, `evidence`, and a `summary`, as in
skill-creator's `references/schemas.md`). Then:

```bash
SC=<skill-creator folder>
python3 $SC/scripts/aggregate_benchmark.py "$IT" --skill-name ai-wrapped
python3 $SC/eval-viewer/generate_review.py "$IT" --skill-name ai-wrapped     # --static out.html when headless
```

Check the cases' format after editing them with `python3 dev/check_evals.py`.
