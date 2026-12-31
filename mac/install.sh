#!/bin/bash
# Puts ShackPanel in your home folder with its own private Python, and an icon on the Desktop.
# Nothing else on the Mac is changed. To remove it, delete ~/ShackPanel and the Desktop icon.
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
ICON="$HOME/Desktop/ShackPanel.command"
mkdir -p "$HOME/Desktop"
cat > "$ICON" <<'X'
#!/bin/bash
cd "$HOME/ShackPanel" || exit 1
printf '\033]0;ShackPanel - close this window to stop\007'
KEEP=""; command -v caffeinate >/dev/null && KEEP="caffeinate -i"
exec $KEEP .venv/bin/python -m shackpanel --open "$@"
X
chmod +x "$ICON"
ADD="$HOME/Desktop/ShackPanel add radio.command"
cat > "$ADD" <<'X'
#!/bin/bash
cd "$HOME/ShackPanel" && .venv/bin/python -m shackpanel --add-radio
X
chmod +x "$ADD"
PASS="$HOME/Desktop/ShackPanel password.command"
cat > "$PASS" <<'X'
#!/bin/bash
cd "$HOME/ShackPanel" && .venv/bin/python -m shackpanel --set-password
X
chmod +x "$PASS"
echo
echo "Done. Double-click \"ShackPanel add radio\" on the Desktop to set up a radio on the network, then ShackPanel."
