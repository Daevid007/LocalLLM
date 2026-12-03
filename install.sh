#!/usr/bin/env bash
# Make llmctl and the local-llm skill usable from every repo on this machine.
#
# Symlinks, not copies, so `git pull` in this repo updates both.
# Works the same on macOS and on Linux/ARM (Raspberry Pi): no downloads, no
# package manager, nothing but ln and mkdir.
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BIN="${BIN:-$HOME/.local/bin}"
SKILLS="$HOME/.claude/skills"
CONF="$HOME/.config/localllm.env"

mkdir -p "$BIN" "$SKILLS" "$(dirname "$CONF")"

ln -sfn "$REPO/llmctl.py" "$BIN/llmctl"
chmod +x "$REPO/llmctl.py"
echo "linked $BIN/llmctl -> $REPO/llmctl.py"

ln -sfn "$REPO/.claude/skills/local-llm" "$SKILLS/local-llm"
echo "linked $SKILLS/local-llm -> $REPO/.claude/skills/local-llm"

if [ -f "$CONF" ]; then
  echo "kept $CONF (already there)"
else
  cat > "$CONF" <<'EOF'
# Read by llmctl from any directory. Values here are NOT secret to the machine,
# so keep this file at mode 600 and out of any repo.
LOCAL_LLM_URL=https://your-domain.ngrok-free.dev
LOCAL_LLM_TOKEN=the-PROXY_TOKEN-you-chose
LLM_MODEL=qwen3.8:27b-q4_K_M
EOF
  chmod 600 "$CONF"
  echo "wrote $CONF — fill in your domain and token"
fi

case ":$PATH:" in
  *":$BIN:"*) ;;
  *) echo "NOTE: $BIN is not on your PATH. Add it:"
     echo "      echo 'export PATH=\"\$HOME/.local/bin:\$PATH\"' >> ~/.bashrc" ;;
esac

echo
echo "done. check with:  llmctl status"
