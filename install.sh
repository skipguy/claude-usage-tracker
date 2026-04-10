#!/bin/bash
# Claude Usage Tracker — installer

set -e
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BIN="$HOME/.local/bin"

echo "Claude Usage Tracker — installing..."

# ── Find Python 3.9+ ────────────────────────────────────────
PYTHON=""
for candidate in python3.12 python3.11 python3.10 python3.9 python3; do
    py=$(command -v "$candidate" 2>/dev/null) || continue
    ok=$("$py" -c "import sys; print(sys.version_info >= (3,9))" 2>/dev/null)
    [[ "$ok" == "True" ]] && { PYTHON="$py"; break; }
done

[[ -z "$PYTHON" ]] && { echo "Error: Python 3.9+ not found."; exit 1; }
echo "  Python : $($PYTHON --version)"

# ── Install rich ─────────────────────────────────────────────
"$PYTHON" -c "import rich" 2>/dev/null || {
    echo "  Installing rich..."
    "$PYTHON" -m pip install --quiet rich
}
echo "  rich   : ok"

# ── Write wrapper ────────────────────────────────────────────
mkdir -p "$BIN"
cat > "$BIN/claude-usage" <<EOF
#!/bin/bash
exec "$PYTHON" "$SCRIPT_DIR/claude_usage_tracker.py" "\$@"
EOF
chmod +x "$BIN/claude-usage"
echo "  binary : $BIN/claude-usage"

# ── Add to PATH in shell configs ─────────────────────────────
add_path_line='export PATH="$HOME/.local/bin:$PATH"'
for rc in "$HOME/.bashrc" "$HOME/.zshrc"; do
    [[ -f "$rc" ]] || continue
    grep -q '.local/bin' "$rc" && continue
    echo "" >> "$rc"
    echo "# claude-usage-tracker" >> "$rc"
    echo "$add_path_line" >> "$rc"
    echo "  PATH   : added to $rc"
done

# Also export for the current shell session
export PATH="$BIN:$PATH"

echo ""
echo "Done! Run: claude-usage"
echo "          claude-usage --daily"
echo "          claude-usage --watch 30"
