#!/bin/sh
# Start TOTEM Configurator on this machine: http://localhost:8737
set -eu
cd "$(dirname "$0")"

if ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 9))' 2>/dev/null; then
    echo "Python 3.9 or newer is required." >&2
    exit 1
fi
if [ "${TOTEM_BUILDER:-docker}" = docker ] && ! docker info >/dev/null 2>&1; then
    echo "Note: Docker is not running. You can edit keymaps, but start Docker Desktop before building." >&2
fi
exec python3 -m server.app
