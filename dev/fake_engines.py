"""Fake `codex` and `agy` CLIs for tests and evals: Codex always fails, Antigravity saves a 1024 px PNG.

    install(bin_dir)   writes both as executables; put bin_dir first on PATH.
"""
import sys
from pathlib import Path

FAKE_PNG = r"""
import struct, sys, zlib
def png(path, w=1024, h=1024):
    chunk = lambda t, d: struct.pack('>I', len(d)) + t + d + struct.pack('>I', zlib.crc32(t + d) & 0xffffffff)
    raw = b''.join(b'\x00' + bytes(w) for _ in range(h))
    open(path, 'wb').write(b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 0, 0, 0, 0))
                           + chunk(b'IDAT', zlib.compress(raw)) + chunk(b'IEND', b''))
"""
FAKE_CODEX = FAKE_PNG + r"""
a = sys.argv[1:]
if a[:2] == ['login', 'status']: print('Logged in using ChatGPT'); sys.exit(0)
if a[:1] == ['--version']: print('codex-cli 0.0-test'); sys.exit(0)
print('error: something broke'); sys.exit(1)
"""
FAKE_AGY = FAKE_PNG + r"""
import re
a = sys.argv[1:]
if a[:1] == ['usage']: print('Gemini Models\tWeekly Limit Remaining\t50%'); sys.exit(0)
prompt = a[a.index('-p') + 1]
assert '<prompt>Image brief: ' in prompt and 'No text, no letters' in prompt, 'house prompt missing'
png(re.search(r'save the image as (\S+) ', prompt).group(1))
print('saved')
"""


def install(bin_dir):
    bin_dir = Path(bin_dir)
    bin_dir.mkdir(parents=True, exist_ok=True)
    for name, src in (('codex', FAKE_CODEX), ('agy', FAKE_AGY)):
        (bin_dir / name).write_text('#!' + sys.executable + '\n' + src)
        (bin_dir / name).chmod(0o755)
