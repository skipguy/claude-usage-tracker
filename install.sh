#!/bin/bash
# Claude Usage Tracker for Linux — Installer

set -e
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
INSTALL_DIR="$HOME/.local/bin"

echo "=== Claude Usage Tracker — Installer ==="
echo

# ── Find a usable Python 3.9+ ──────────────────────────────
find_python() {
    for candidate in python3.12 python3.11 python3.10 python3.9 python3; do
        py=$(command -v "$candidate" 2>/dev/null) || continue
        ver=$("$py" -c "import sys; print(sys.version_info >= (3,9))" 2>/dev/null)
        if [[ "$ver" == "True" ]]; then
            echo "$py"
            return 0
        fi
    done
    return 1
}

PYTHON=$(find_python) || {
    echo "Error: Python 3.9+ not found. Please install Python 3.9 or newer."
    exit 1
}
echo "Using Python: $PYTHON ($($PYTHON --version))"

# ── Install rich if missing ─────────────────────────────────
if ! "$PYTHON" -c "import rich" 2>/dev/null; then
    echo "Installing rich..."
    "$PYTHON" -m pip install --quiet rich || {
        echo "Error: Could not install 'rich'. Try: $PYTHON -m pip install rich"
        exit 1
    }
fi
echo "Dependencies: OK"

# ── Create install dir ──────────────────────────────────────
mkdir -p "$INSTALL_DIR"

# ── Write wrapper script ────────────────────────────────────
WRAPPER="$INSTALL_DIR/claude-usage"
cat > "$WRAPPER" <<EOF
#!/bin/bash
exec "$PYTHON" "$SCRIPT_DIR/claude_usage_tracker.py" "\$@"
EOF
chmod +x "$WRAPPER"
echo "Installed: $WRAPPER"

# ── Check PATH ──────────────────────────────────────────────
if [[ ":$PATH:" != *":$INSTALL_DIR:"* ]]; then
    echo
    echo "NOTE: $INSTALL_DIR is not in your PATH."
    echo "Add this line to your ~/.bashrc or ~/.zshrc:"
    echo
    echo "  export PATH=\"\$HOME/.local/bin:\$PATH\""
    echo
    echo "Then run: source ~/.bashrc"
fi

echo
echo "Installation complete!"
echo "Run: claude-usage"
echo "     claude-usage --daily"
echo "     claude-usage --watch 30"
