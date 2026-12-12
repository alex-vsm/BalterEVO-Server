#!/usr/bin/env bash
# Balter EVO server (Linux). ./start_evo.sh [ondemand|always]
set -u
cd "$(dirname "$0")"

[ -f evo.env ] && { set -a; . ./evo.env; set +a; }

export EVO_MODE="${1:-${EVO_MODE:-ondemand}}"

PY="$(command -v python3 || command -v python || true)"
[ -z "$PY" ] && { echo "python3 not found" >&2; exit 1; }
if ! command -v openssl >/dev/null 2>&1 && [ ! -f "${EVO_CERT:-secrets/cert.pem}" ]; then
  echo "note: openssl missing and no certificate -> HTTPS API disabled" >&2
fi

echo "Balter EVO server - mode: $EVO_MODE (Ctrl+C to stop)"
export PYTHONPATH="$PWD/src${PYTHONPATH:+:$PYTHONPATH}"
exec "$PY" -m evo
