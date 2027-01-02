#!/bin/bash
# Puts ShackPanel in your home folder with its own private Python, and a ShackPanel app in your own Applications folder and on the Desktop.
# Nothing else on the Mac is changed. To remove it, delete ~/ShackPanel, ~/Applications/ShackPanel.app and the Desktop icons.
set -e
FROM="$(cd "$(dirname "$0")" && pwd)"
SRC="$FROM"; [ -d "$SRC/shackpanel" ] || SRC="$(dirname "$FROM")"     # a ready-made copy, or a GitHub download
TO="$HOME/ShackPanel"
[ "$SRC" != "$TO" ] || { echo "Move this folder out of your home folder first, for example into Downloads."; exit 1; }
mkdir -p "$TO/tools"
rm -rf "$TO/shackpanel"
cp -R "$SRC/shackpanel" "$SRC/requirements.txt" "$TO/"
for f in config.json memories.json; do [ -e "$TO/$f" ] || [ ! -e "$FROM/$f" ] || cp "$FROM/$f" "$TO/$f"; done   # keep your own on an update
cd "$TO"
export UV_UNMANAGED_INSTALL="$TO/tools" UV_PYTHON_INSTALL_DIR="$TO/tools/python" UV_CACHE_DIR="$TO/tools/cache"
if [ ! -x tools/uv ]; then
  echo "Fetching the Python installer (uv, from astral.sh)..."
  curl -LsSf https://astral.sh/uv/install.sh | sh
fi
echo "Setting up Python. This takes a minute or two the first time..."
[ -x .venv/bin/python ] || tools/uv venv -q --python 3.12 --python-preference only-managed .venv
tools/uv pip install -q --python .venv/bin/python --only-binary :all: -r requirements.txt
.venv/bin/python -c "import serial, numpy, aiohttp, shackpanel.server; print('Program check: OK')"

# What the icons start. It runs in a Terminal window: closing that window stops ShackPanel.
cat > "$TO/ShackPanel.command" <<'X'
#!/bin/bash
cd "$HOME/ShackPanel" || exit 1
printf '\033]0;ShackPanel - close this window to stop\007'
KEEP=""; command -v caffeinate >/dev/null && KEEP="caffeinate -i"
exec $KEEP .venv/bin/python -m shackpanel --open "$@"
X
cat > "$TO/ShackPanel password.command" <<'X'
#!/bin/bash
cd "$HOME/ShackPanel" && .venv/bin/python -m shackpanel --set-password
X
chmod +x "$TO/ShackPanel.command" "$TO/ShackPanel password.command"

# make_app WHERE: a small app with ShackPanel's own picture, which only opens the file above
make_app() {
  local app="$1/ShackPanel.app"
  mkdir -p "$1" && rm -rf "$app" && mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources" || return 1
  cp "$TO/shackpanel/web/icon.icns" "$app/Contents/Resources/icon.icns" || return 1
  cat > "$app/Contents/Info.plist" <<'X' || return 1
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>ShackPanel</string>
  <key>CFBundleIdentifier</key><string>org.g0fqb.shackpanel</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleExecutable</key><string>ShackPanel</string>
  <key>CFBundleIconFile</key><string>icon</string>
  <key>CFBundleShortVersionString</key><string>1.0</string>
  <key>CFBundleVersion</key><string>1</string>
  <key>LSUIElement</key><true/>
  <key>LSArchitecturePriority</key><array><string>arm64</string><string>x86_64</string></array>
</dict></plist>
X
  printf '#!/bin/bash\nexec /usr/bin/open -a Terminal "$HOME/ShackPanel/ShackPanel.command"\n' > "$app/Contents/MacOS/ShackPanel" || return 1
  chmod +x "$app/Contents/MacOS/ShackPanel" && touch "$app"
}
APPS="$HOME/Applications"; DESK="$HOME/Desktop"; IN_APPS=""; ON_DESK=""
make_app "$APPS" && IN_APPS=1
echo "If the Mac asks whether Terminal may use your Desktop folder, choose Allow."
if make_app "$DESK" 2>/dev/null; then
  ON_DESK=1
  rm -f "$DESK/ShackPanel.command" "$DESK/ShackPanel add radio.command" "$DESK/ShackPanel password.command"       # the icons of earlier versions
fi
echo
if [ -n "$ON_DESK" ]; then
  echo "Done. Double-click ShackPanel on the Desktop. Press RADIOS in it to add, change or remove a radio."
  echo "No icon there? Press Cmd and Space together, type ShackPanel and press Return."
elif [ -n "$IN_APPS" ]; then
  echo "Done, but the Mac did not allow an icon on the Desktop."
  echo "To start ShackPanel, press Cmd and Space together, type ShackPanel and press Return. You can drag it from the window now opening to the Dock."
else
  echo "Done, but without icons. Open the ShackPanel folder in your home folder and double-click ShackPanel.command."
fi
if [ -n "$IN_APPS" ] && [ "$(uname)" = Darwin ]; then open -R "$APPS/ShackPanel.app" 2>/dev/null || true; fi      # shows it in Finder
