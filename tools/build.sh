#!/usr/bin/env bash
# Builds dist/setup-android-emu-macos.sh, the single file that installs everything. Needs an Apple silicon Mac with
# the Command Line Tools (clang, python3) and Node.js.
#  1. bundles the browser viewers (src/viewer) with esbuild -> build/viewer.js, build/chromebook.js
#  2. compiles the per-device network filter (src/macos/netfilter.c) -> build/netfilter.dylib
#  3. packs the app files, stamped with the version (VERSION file), behind src/macos/install.sh
#  4. checks the result: bash -n, Python compile, node --check, no leftover markers
set -euo pipefail
cd "$(dirname "$0")/.."

[ "$(uname -s)" = Darwin ] && [ "$(uname -m)" = arm64 ] || { echo "Build this on a Mac with Apple silicon." >&2; exit 1; }
VERSION="$(tr -d '[:space:]' < VERSION)"
REPO_URL="https://github.com/darthrater78/android_emulator"
[[ "$VERSION" =~ ^[0-9]{4}\.[0-9]{2}\.[0-9]{2}(-[0-9]+)?$ ]] || { echo "VERSION must look like 2026.12.15 or 2026.12.15-2" >&2; exit 1; }

[ -d node_modules ] || npm ci --no-fund --no-audit
mkdir -p build dist
npx --no-install esbuild src/viewer/main.js --bundle --format=iife --global-name=AemuVideo \
  --target=chrome110,firefox130,safari17 --minify --legal-comments=eof --log-level=warning --outfile=build/viewer.js
npx --no-install esbuild src/viewer/chromebook.js --bundle --format=esm \
  --target=chrome110,firefox130,safari17 --minify --legal-comments=eof --log-level=warning --outfile=build/chromebook.js
clang -arch arm64 -mmacosx-version-min=13.0 -O2 -Wall -Wextra -Werror -dynamiclib -install_name netfilter.dylib -lobjc -lresolv \
  -o build/netfilter.dylib src/macos/netfilter.c

python3 -I - "$VERSION" "$REPO_URL" <<'PY'
import base64, gzip, io, re, sys, tarfile
from pathlib import Path
version, repo = sys.argv[1], sys.argv[2]


def stamped(path: str) -> str:
    text = Path(path).read_text(encoding="utf-8").replace("@@VERSION@@", version).replace("@@REPO_URL@@", repo)
    if re.search(r"@@[A-Z_]+@@", text):
        sys.exit(f"unreplaced marker in {path}")
    return text


files = {name: stamped(path).encode("utf-8") for name, path in {
    "aemu.py": "src/macos/aemu.py", "server.py": "src/webui/server.py", "updates.py": "src/updates.py",
    "requirements.txt": "src/macos/requirements.txt", "chromebook.sh": "src/macos/chromebook.sh", "web-ui/app.html": "src/webui/app.html",
    "web-ui/app.css": "src/webui/app.css", "web-ui/app.js": "src/webui/app.js", "web-ui/common.js": "src/webui/common.js",
    "web-ui/local.html": "src/webui/local.html", "web-ui/local.js": "src/webui/local.js",
    "web-ui/lock.js": "src/webui/lock.js", "web-ui/art.svg": "src/webui/art.svg", "web-ui/font/OFL.txt": "src/webui/font/OFL.txt"}.items()}
files["web-ui/font/google-sans-flex.woff2"] = Path("src/webui/font/google-sans-flex.woff2").read_bytes()
for name in ("viewer.js", "chromebook.js"):
    files[f"web-ui/{name}"] = Path("build", name).read_bytes()
files["app.icns"] = Path("src/macos/app.icns").read_bytes()
files["netfilter.dylib"] = Path("build/netfilter.dylib").read_bytes()
for name in ("aemu.py", "server.py", "updates.py"):
    Path("build", name).write_bytes(files[name])

raw = io.BytesIO()
with tarfile.open(fileobj=raw, mode="w", format=tarfile.PAX_FORMAT) as t:   # reproducible: fixed order, owner, time
    for folder in ("web-ui", "web-ui/font"):
        info = tarfile.TarInfo(folder); info.type = tarfile.DIRTYPE; info.mode = 0o700; t.addfile(info)
    for name in sorted(files):
        info = tarfile.TarInfo(name); info.size = len(files[name]); info.mode = 0o600
        t.addfile(info, io.BytesIO(files[name]))
b64 = base64.b64encode(gzip.compress(raw.getvalue(), mtime=0)).decode()
body = "\n".join(b64[i:i + 76] for i in range(0, len(b64), 76))
Path("dist/setup-android-emu-macos.sh").write_text(stamped("src/macos/install.sh") + body + "\n", encoding="utf-8")
PY
chmod 755 dist/setup-android-emu-macos.sh

sed '/^__AEMU_PAYLOAD__$/q' dist/setup-android-emu-macos.sh | bash -n
python3 -I -m py_compile build/aemu.py build/server.py build/updates.py
for f in app common local lock; do node --check "src/webui/$f.js"; done
node --check build/viewer.js
node --input-type=module --check < build/chromebook.js
echo "Built dist/setup-android-emu-macos.sh, version $VERSION ($(wc -c < dist/setup-android-emu-macos.sh | tr -d ' ') bytes)"
shasum -a 256 dist/setup-android-emu-macos.sh
