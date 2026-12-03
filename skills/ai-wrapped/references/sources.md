# Sources

Where each AI tool keeps its history, what the bundled collectors read, and how to add a tool that has no collector.
Paths are macOS first. Linux is usually the same under `~`. On Windows, `~` is `%USERPROFILE%`.

## Contents
- Bundled collectors (Tier 1 agents, extras)
- Coverage audit: proving the scripts read what is there
- Long tail: detected, no collector yet
- Discovery: tools nobody listed
- Reading a discovered tool (spec)
- Never open
- Adding a collector by hand (when a spec can't express it)
- Retention: why the year may look short

## Bundled collectors

| Collector | Reads | Format | Notes |
|---|---|---|---|
| `claude` | `$CLAUDE_CONFIG_DIR/projects`, `~/.claude/projects/*/*.jsonl`, `~/.config/claude/projects`, plus `*/subagents/*.jsonl`; `history.jsonl` next to `projects/` | JSONL, one entry per line (`type` user/assistant, `timestamp`, `sessionId`, `cwd`, `message.usage`) | Usage is de-duplicated on `message.id`+`requestId`. `history.jsonl` keeps every typed prompt after transcripts are cleaned up (30 days): read for sessions with no transcript. Backfill: Claude Desktop `claude-code-sessions/**/*.json` (session metadata only). |
| `codex` | `$CODEX_HOME` or `~/.codex`: `state_*.sqlite` table `threads`, `sessions/YYYY/MM/DD/rollout-*.jsonl[.zst\|.gz]`, `archived_sessions/`, `history.jsonl` | SQLite + JSONL (`session_meta`, `turn_context`, `event_msg`, `response_item`) | `.zst` is read with Python 3.14+, the `zstd` CLI or Node 22.15+. `history.jsonl` (`session_id`, `ts`, `text`) fills in prompts for sessions whose logs are gone or unreadable. |
| `gemini_cli` | `$GEMINI_CLI_HOME/.gemini/tmp/<project>/chats/session-*.json(l)`, `tmp/<project>/logs.json`, `projects.json` | JSON or JSONL with `$set` / `$patch` / `$rewindTo` | `logs.json` keeps your messages after chats are cleaned up. Gemini CLI is being retired in favour of Antigravity; expect old data only. |
| `antigravity` | `~/.gemini/antigravity{,-cli,-ide}/conversation_summaries.db`, brain step folders, IDE `state.vscdb` | SQLite + protobuf | Message times are approximate (from step folders). |
| `opencode` | `$XDG_DATA_HOME/opencode/opencode.db` (`~/.local/share/opencode`), older `storage/{session,message,part}` | SQLite: `session`, `message`, `part`; older installs JSON files | Has real `cost`. `parent_id` marks sub-agent sessions. JSON storage is read for sessions not in the database. |
| `kilo` | `$XDG_DATA_HOME/kilo/kilo.db` | same schema as OpenCode (it's a fork) | `kilo.py` calls `opencode.main('kilo', 'Kilo')`. Other OpenCode forks work the same way. |
| `cursor` | `Cursor/User/globalStorage/state.vscdb` (`cursorDiskKV`), `~/.cursor/projects/*/agent-transcripts` | SQLite key-value + JSONL | `composerData:*` (older versions keep messages inline in `conversation`) and `bubbleId:*`; a message without its own time takes its conversation's. Undocumented and changes often. No token counts locally. |
| `grok` | `$GROK_HOME/sessions` or `~/.grok/sessions/<url-encoded cwd>/<session id>/summary.json` | JSON | Session level only: counts, models, message counts, sub-agents (`parent_session_id`). Prompts live in `updates.jsonl` (format undocumented; extend with `probe.py`). Never open the rest of `~/.grok` (it holds MCP OAuth tokens). |
| `voice` | superwhisper `database/superwhisper.sqlite` (`recording_stat_lines` or `recording`), else `~/superwhisper/recordings/*/meta.json`; Wispr Flow `flow.sqlite` `History` | SQLite | Numeric columns only. MacWhisper and VoiceInk: presence only. |
| `local_models` | `~/.ollama/models`, `~/.lmstudio`, HF cache `*.gguf`, Jan | files | Names and sizes only. |
| `git_coauthor` | `git log` in repos found under `~/Projects`, `~/Code`, `~/dev` and similar (depth 3) | git | Counts commits by the user's global `user.email` and `Co-authored-by` trailers that name an AI. No network. |
| `github` | `gh api graphql` contributionsCollection | network | **Opt-in.** Runs only with `--github` after the user says yes. Uses their own `gh` login. |
| `chat_export` | files the user hands over: ChatGPT / Claude.ai export (zip or `conversations.json`), Google Takeout Gemini `MyActivity.json` | JSON | **Opt-in**, via `collect_all.py --chat FILE`. Counts only. |
| `apps` | a fixed list of app folders | presence | For the "AI apps on this machine" card. Encrypted stores (ChatGPT desktop, Windsurf, Raycast, Granola) are never opened. |

All collectors write `rows/<tool>.json` with the same shape (`lib.empty_source`):
`prompts[{t, s, proj, w, p, img, k, f, sw, bro, no, pol, q, h, hit?}]`, `sessions[{s, proj, start, end, active, sub}]`,
`usage{day:{model:[in, out, cache_read, cache_write]}}`, `tools{name:n}`, `events{name:n}`, `extra{}`, `notes[]`.
Prompt text never reaches the rows: `lib.features()` turns it into counts and a content-word list.

The collector names in the first column are the keys the kickoff's `sources` answer and `collect_all.py --only` use.

## Coverage audit: proving the scripts read what is there

Run it in step 2, before you trust any number. Put `summary.md`'s `Coverage per tool` line next to `detect.py`'s files,
size and dates for each source that is in, and flag:
- a lot on disk but little read: hundreds of MB or more, or 100+ files, yet a few hundred prompts or fewer;
- tokens per prompt above about 1M (token logs were read, the prompts were not);
- `detect.py` dates reaching months that the coverage dates don't;
- a `Notes:` line saying something was skipped, or a source with 0 prompts.

For each flag, find the cause before moving on: run `probe.py` on one or two of that tool's biggest and newest files
(key and column names only) and compare with the tool's row above. A missing decompressor or tool: ask in one plain
line to install it. Prompts in files the bundled reader doesn't read: write a spec for just those files under a new
tool key (`cursor_chat`; never read a file twice) and rerun `collect_all.py`. Two rounds at most. Whatever is still
short gets one honest line in the receipt ("Cursor looks undercounted: its newer chats use a format I can't read
yet").

## Long tail: detected, no collector yet

`detect.py` reports these when present. Write a mini collector only if the user uses one heavily (see below).

| Tool | Where |
|---|---|
| GitHub Copilot CLI | `~/.copilot/session-state/*/events.jsonl` |
| Cline / Roo / Kilo Code (any VS Code-family editor; `discover.py` finds them) | `<Editor>/User/globalStorage/{saoudrizwan.claude-dev, rooveterinaryinc.roo-cline, kilocode.kilo-code}/tasks/*/ui_messages.json`: one JSON list per task, so a spec with `"format": "json"`, `"records": ""` and no `session` (one session per file) |
| Goose | `$XDG_DATA_HOME/goose/sessions/sessions.db` |
| Qwen Code | `$QWEN_HOME/projects/*/chats/*.jsonl` (older: `~/.qwen/tmp/*/chats/session-*.json`, Gemini CLI's format, so `gemini_cli.py` is a good base) |
| Kimi CLI / Kimi Code | `~/.kimi/sessions/<cwd>/<session>/context.jsonl`, `~/.kimi-code/sessions/<cwd>/<session>/agents/<agent>/wire.jsonl` |
| Amp | `$AMP_DATA_DIR` or `~/.local/share/amp/threads/*.json` (newer versions keep threads on the server; local data may be stubs) |
| Hermes | `~/.hermes/state.db` (never `~/.hermes/auth.json`) |
| OpenClaw | `~/.openclaw/agents/*` |
| Kiro | `~/.kiro/sessions/` |
| Factory Droid | `~/.factory/sessions/**/*.jsonl` |
| Zed AI | `Zed/threads/threads.db` |
| Continue | `~/.continue/sessions/*.json` |
| Aider | `.aider.chat.history.md` inside each repo |
| Ollama app chats | `Ollama/db.sqlite` |

Each of these can be read with a spec (below) once the user says yes. Don't hand-search the disk for others:
`discover.py` does that, by metadata only.

## Discovery: tools nobody listed

`discover.py` walks `~/.<dir>`, `~/.config`, `~/.local/share`, `~/Library/Application Support` and
`%APPDATA%` / `%LOCALAPPDATA%` (shallow, about 10 s; never `~/Documents` or `~/Desktop`) and reports a folder when:
- its name looks AI-related (agent, voice, whisper, transcribe, chat, model names, known tool names; CamelCase split), and
  it has history-shaped content (a `sessions/`, `chats/`, `recordings/` folder, JSONL files, or a SQLite table named
  like messages, sessions, transcriptions, recordings); or
- it is a CLI folder (`~/.<dir>`, `~/.config`, `~/.local/share`) with clearly chat-shaped content, whatever its name;
- it is an AI-looking extension inside any VS Code-family editor (Code, Cursor, Windsurf, Antigravity, VSCodium, ...)
  with history in it, or that editor's own per-workspace chat sessions (Copilot Chat) when no bundled collector reads them;
- and something in it changed this year.

It reads names, counts, sizes, dates and table names only. It never enters messaging, mail, browser, password-manager or
photo stores (`lib.APP_DENY`), skips sources the bundled collectors read, and marks encrypted stores as unreadable.
Many hits are not AI history (a tool's own debug logs). Judge from the name and shape; offer only what plausibly is.

## Reading a discovered tool (spec)

After the user says yes (a discovered tool gets its own yes/no line at the kickoff):
1. `python3 SKILL/scripts/probe.py <one file>` prints its key or column names and types, never values.
2. Write `WORK/specs/<tool>.json`. `SKILL/scripts/collect/generic.py` has the full format; the common shapes:

```json
{"tool": "nova", "label": "Nova", "kind": "agent", "format": "jsonl",
 "files": "~/.nova/sessions/*/*.jsonl", "match": {"type": "message"},
 "fields": {"time": "ts", "role": "role", "user_role": "user", "text": "content.*.text", "cwd": "cwd",
            "model": "model", "tokens_in": "usage.input_tokens", "tokens_out": "usage.output_tokens"}}
```
```json
{"tool": "echo", "label": "EchoVoice", "kind": "voice", "format": "sqlite",
 "files": "~/Library/Application Support/EchoVoice/echo.sqlite", "table": "transcriptions",
 "fields": {"time": "created_at", "words": "words", "seconds": "seconds", "app": "app"}}
```

- `kind`: `agent` (coding or chat agent: joins tally, prime time, projects, on repeat...), `voice` (adds to the voice
  card; several dictation apps are summed), `chat` (a chat app: adds to the chat-year card).
- Field values are dot paths; `*` walks a list and joins its strings; a JSON string inside a column is parsed. For
  SQLite the first part is a column name, and only the named columns are selected.
- For voice, prefer a numeric word-count column. Name a text column only if there is no count (it's split for a count
  and dropped).
- No session field? Each file becomes one session. No cwd? Prompts go under one project named after the tool.
3. Rerun `collect_all.py`. It prints one line per spec (`nova (agent): 119 prompts, 31 sessions`). Zero records
   usually means a wrong `time` path or `match`; probe again rather than guessing.

A spec pointed at a credential file or a messaging/mail/browser store reads nothing.

## Never open

`auth.json`, `oauth_creds.json`, `google_accounts.json`, anything named token, secret, cookie, key, password or
credential, `~/.codex/accounts/`, `~/.codex/private/`, `~/.ssh/`, keychains, `config.toml`. `lib.denied()` and
`probe.py` refuse these. Some databases mix numbers with private text in the same file. Name the numeric columns;
never `SELECT *`. Known text columns: superwhisper `recording_fts`, Wispr `asrText` / `screenshot` / `axText`,
Antigravity `raw_summary`, Codex `first_user_message`, OpenCode `session.title`.

## Adding a collector by hand (when a spec can't express it)

Joins across tables, protobuf, or counts spread over several files need code. Most tools don't.

1. Find the store: the user tells you, or `detect.py` / `discover.py` lists it.
2. Run `python3 SKILL/scripts/probe.py <file>`. It prints key and column **names** and types, never values.
3. Write `<work>/collect_<tool>.py` that imports `lib` (`sys.path.insert(0, '<skill>/scripts')`), builds
   `empty_source('<tool>', '<Label>')`, fills `prompts` with `dict(t=<epoch>, s=<session>, proj=project_key(cwd), **features(text))`,
   `sessions` and `usage`, then calls `save(work, '<tool>', src)`. Open SQLite with `ro()`; pick columns by name.
4. For a coding agent, put `src['extra']['kind'] = 'agent'` in the rows; `aggregate.py` then treats it like the bundled
   agents. Otherwise put its numbers in `extra` and mention them in the copy.
5. Rerun `aggregate.py`. Never paste raw prompt text into the conversation while doing this.

## Retention: why the year may look short

- **Claude Code** deletes transcripts after 30 days by default (`cleanupPeriodDays` in `~/.claude/settings.json`).
  Older months survive only as Claude Desktop session metadata (counted as estimated turns). Tell the user once, and
  suggest `"cleanupPeriodDays": 400` so next year's Wrapped has the full year.
- **Gemini CLI** keeps 30 days by default (`general.sessionRetention`).
- **Codex**, **OpenCode**, **Antigravity** keep everything unless the user deleted it.
- History lives where the agent ran. Work done on another laptop, a server or a cloud sandbox is not here; see `remote.md`.
