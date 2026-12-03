#!/usr/bin/env python3
"""Installed AI apps -> rows/apps.json. Presence only (folder/app names): for the "AI apps on this machine" badge.
Encrypted or server-side apps (ChatGPT desktop, Raycast, Granola, Windsurf, Perplexity...) are never opened.
System paths (/Applications/...) are looked up under $AIW_SYSROOT (default /), so tests can fake an installed set."""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from lib import cli, empty_source, log, save, sys_path  # noqa: E402

KNOWN = {  # display name: paths that prove it is installed (any OS)
    'Claude': ['/Applications/Claude.app', '~/Library/Application Support/Claude', '%APPDATA%/Claude'],
    'Claude Code': ['~/.claude'],
    'ChatGPT': ['/Applications/ChatGPT.app', '%LOCALAPPDATA%/Packages/OpenAI.ChatGPT-Desktop_2p2nqsd0c76g0'],
    'Codex': ['~/.codex', '/Applications/Codex.app'],
    'Gemini': ['/Applications/Gemini.app'], 'Gemini CLI': ['~/.gemini/tmp'], 'Antigravity': ['~/.gemini/antigravity', '/Applications/Antigravity.app'],
    'Cursor': ['/Applications/Cursor.app', '~/.cursor'], 'Windsurf': ['/Applications/Windsurf.app', '~/.codeium/windsurf'],
    'OpenCode': ['~/.local/share/opencode'], 'GitHub Copilot': ['~/.copilot', '~/.config/github-copilot'], 'Zed': ['/Applications/Zed.app'],
    'Warp': ['/Applications/Warp.app'], 'Perplexity': ['/Applications/Perplexity.app'], 'Raycast': ['/Applications/Raycast.app'],
    'Granola': ['/Applications/Granola.app'], 'superwhisper': ['/Applications/superwhisper.app', '~/Library/Application Support/superwhisper'],
    'Wispr Flow': ['/Applications/Wispr Flow.app'], 'MacWhisper': ['/Applications/MacWhisper.app'], 'VoiceInk': ['/Applications/VoiceInk.app'],
    'Ollama': ['/Applications/Ollama.app', '~/.ollama'], 'LM Studio': ['/Applications/LM Studio.app', '~/.lmstudio'], 'Jan': ['/Applications/Jan.app'],
    'Aider': ['~/.aider.conf.yml'], 'Goose': ['~/.local/share/goose'], 'Kiro': ['~/.kiro', '/Applications/Kiro.app'], 'Amp': ['~/.amp'],
    'Factory Droid': ['~/.factory'], 'Grok Build': ['~/.grok'], 'Qwen Code': ['~/.qwen'], 'Kimi': ['~/.kimi', '~/.kimi-code'], 'Hermes': ['~/.hermes'], 'OpenClaw': ['~/.openclaw'], 'Cline': ['~/.cline'], 'Continue': ['~/.continue'],
    'Dia': ['/Applications/Dia.app'], 'ChatGPT Atlas': ['/Applications/ChatGPT Atlas.app'], 'Comet': ['/Applications/Comet.app'],
}


def exists(p):
    p = os.path.expandvars(p.replace('%APPDATA%', '$APPDATA').replace('%LOCALAPPDATA%', '$LOCALAPPDATA'))
    if '$' in p:
        return False
    return (sys_path(p) if p.startswith('/') else Path(os.path.expanduser(p))).exists()


def main():
    a = cli()
    src = empty_source('apps', 'AI apps installed')
    found = sorted(n for n, ps in KNOWN.items() if any(exists(p) for p in ps))
    src['extra']['apps'] = found
    src['found'] = bool(found)
    p = save(a.work, 'apps', src)
    log(f'apps: {len(found)} AI apps -> {p}')


if __name__ == '__main__':
    main()
