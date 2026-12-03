#!/usr/bin/env python3
"""Local models -> rows/local_models.json. File sizes and model folder names only.

Ollama (~/.ollama/models or $OLLAMA_MODELS; /usr/share/ollama/.ollama/models on Linux services), LM Studio
(~/.lmstudio/models, conversations count), Hugging Face cache GGUF files, Jan (~/Library/Application Support/Jan).
"""
import glob
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from lib import HOME, cli, empty_source, log, read_text, save, sys_path, window  # noqa: E402


def size_of(paths):
    tot = 0
    for p in paths:
        try:
            tot += os.path.getsize(p)
        except OSError:
            pass
    return tot


def main():
    a = cli()
    start, end = window(a.year)
    src = empty_source('local_models', 'Local models')
    apps = {}
    # Ollama: manifests name the models, blobs hold the bytes
    for base in [Path(os.environ['OLLAMA_MODELS'])] if os.environ.get('OLLAMA_MODELS') else [HOME / '.ollama' / 'models', sys_path('/usr/share/ollama/.ollama/models')]:
        if base.is_dir():
            mans = [m for m in glob.glob(str(base / 'manifests' / '**' / '*'), recursive=True) if os.path.isfile(m)]
            names = sorted({'/'.join(Path(m).parts[-2:]).replace('/', ':') for m in mans})
            blobs = glob.glob(str(base / 'blobs' / '*'))
            new = sum(1 for m in mans if start <= os.path.getmtime(m) < end)
            apps['ollama'] = dict(models=len(names), names=names[:12], gb=round(size_of(blobs) / 1e9, 1), pulled_this_year=new)
            hist = HOME / '.ollama' / 'history'
            if hist.exists():
                apps['ollama']['cli_prompts'] = sum(1 for _ in read_text(hist))
            break
    lms = HOME / '.lmstudio'
    if (lms / 'models').is_dir():
        files = [f for f in glob.glob(str(lms / 'models' / '**' / '*'), recursive=True) if os.path.isfile(f) and f.endswith(('.gguf', '.safetensors', '.bin', '.npz'))]
        names = sorted({'/'.join(Path(f).relative_to(lms / 'models').parts[:2]) for f in files})
        convs = glob.glob(str(lms / 'conversations' / '*.conversation.json'))
        apps['lmstudio'] = dict(models=len(names), names=names[:12], gb=round(size_of(files) / 1e9, 1),
                                conversations=sum(1 for c in convs if start <= os.path.getmtime(c) < end))
    hf = Path(os.environ.get('HF_HOME') or HOME / '.cache' / 'huggingface') / 'hub'
    gg = glob.glob(str(hf / '**' / '*.gguf'), recursive=True)
    if gg:
        apps['huggingface'] = dict(models=len({Path(g).parts[len(hf.parts)] for g in gg}), gb=round(size_of(gg) / 1e9, 1))
    jan = HOME / 'Library' / 'Application Support' / 'Jan' / 'data'
    if jan.is_dir():
        th = glob.glob(str(jan / 'threads' / '*'))
        apps['jan'] = dict(threads=len(th), gb=round(size_of(glob.glob(str(jan / 'models' / '**' / '*'), recursive=True)) / 1e9, 1))
    if apps:
        src['extra']['local_models'] = dict(apps=apps, gb=round(sum(v.get('gb', 0) for v in apps.values()), 1),
                                            models=sum(v.get('models', 0) for v in apps.values()))
    src['found'] = bool(apps)
    p = save(a.work, 'local_models', src)
    log(f'local models: {sorted(apps) or "none"} -> {p}')


if __name__ == '__main__':
    main()
