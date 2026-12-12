#!/bin/sh
set -eu
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then
    echo 'Create .venv and install requirements.txt first; see README.md.'
    exit 1
fi
if [ -f .mysql-admin.json ]; then
    .venv/bin/python scripts/local_mysql.py start
fi
exec .venv/bin/python -m uvicorn main:app --host 127.0.0.1 --port 8000
