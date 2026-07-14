#!/usr/bin/env bash
# Wrapper so IDE "External Tool" / "Task" configs stay short and don't
# hardcode the venv path in two places. Usage:
#   run-test-agent.sh <spring-boot-project-root> [extra test-agent args...]
set -euo pipefail

AGENT_HOME="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PROJECT_ROOT="${1:?Usage: run-test-agent.sh <project-root> [extra args...]}"
shift

# If the target project's pom.xml pins a Java version and a matching JDK is
# installed, use it — a JAVA_HOME newer than what the project targets is a
# common source of build failures that have nothing to do with this agent
# (e.g. Lombok's annotation processor hooking into javac internals that
# change between JDK versions; a project targeting 17 will often fail to
# even compile under a much newer default JDK with a cryptic
# ExceptionInInitializerError, long before any tests run).
if [[ -f "$PROJECT_ROOT/pom.xml" ]] && command -v /usr/libexec/java_home >/dev/null 2>&1; then
  REQUIRED_JAVA_VERSION="$(grep -oE '<(java\.version|maven\.compiler\.release|maven\.compiler\.target)>[[:space:]]*[0-9]+' "$PROJECT_ROOT/pom.xml" | head -1 | grep -oE '[0-9]+$')"
  if [[ -n "$REQUIRED_JAVA_VERSION" ]]; then
    MATCHING_JAVA_HOME="$(/usr/libexec/java_home -v "$REQUIRED_JAVA_VERSION" 2>/dev/null || true)"
    if [[ -n "$MATCHING_JAVA_HOME" && "$MATCHING_JAVA_HOME" != "${JAVA_HOME:-}" ]]; then
      echo "pom.xml targets Java $REQUIRED_JAVA_VERSION; using $MATCHING_JAVA_HOME instead of the default JAVA_HOME." >&2
      export JAVA_HOME="$MATCHING_JAVA_HOME"
      export PATH="$JAVA_HOME/bin:$PATH"
    fi
  fi
fi

CONFIG_FILE="${TEST_AGENT_CONFIG:-$AGENT_HOME/config/default_config.yaml}"
BRIDGE_URL="$(grep -E '^\s*copilot_bridge_url:' "$CONFIG_FILE" | head -1 | sed -E 's/.*copilot_bridge_url:[[:space:]]*"?([^"[:space:]]+)"?.*/\1/')"
BRIDGE_URL="${BRIDGE_URL:-http://127.0.0.1:4319}"

if ! curl -sf -m 3 "$BRIDGE_URL/v1/health" >/dev/null 2>&1; then
  echo "The Copilot Test Bridge doesn't appear to be reachable at $BRIDGE_URL." >&2
  echo "Make sure VS Code is running with the 'Copilot Test Bridge' extension active (see vscode-extension/copilot-test-bridge/README.md)." >&2
  exit 1
fi

exec "$AGENT_HOME/.venv/bin/test-agent" --project-root "$PROJECT_ROOT" "$@"
