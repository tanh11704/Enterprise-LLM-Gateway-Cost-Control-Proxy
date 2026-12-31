#!/bin/sh
# Usage: .mentor/new-ticket.sh TICKET-05
set -eu
id="${1:-}"
echo "$id" | grep -Eq '^(TICKET|INF)-[0-9]{2}$' || { echo "Usage: $0 TICKET-05 (or INF-02)" >&2; exit 1; }
cd "$(git rev-parse --show-toplevel)"
note="docs/decisions/$id.md"
git switch "ticket/$id" 2>/dev/null || git switch -c "ticket/$id"
mkdir -p docs/decisions
if [ -e "$note" ]; then echo "Kept existing $note"; else
  sed "s/TICKET_ID/$id/" .mentor/decision-template.md > "$note"; echo "Created $note"; fi
echo "Next: fill in the note, then run /ticket-start $id in Claude Code."
