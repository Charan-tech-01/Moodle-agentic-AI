#!/usr/bin/env python3
"""Manage a private project MySQL instance using the installed mysqld binary.

Existing system MySQL and its passwords are never modified. Imported records
live in mysql-data; generated credentials live in ignored, owner-only files.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import time

import pymysql
from dotenv import dotenv_values, set_key

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / 'mysql-data'
STATE = ROOT / '.mysql-admin.json'
LOG = DATA / 'server.log'
SOCKET = '/tmp/moodle-ai-' + hashlib.sha256(str(ROOT).encode()).hexdigest()[:12] + '.sock'
DATABASE = 'moodle_ai_fyp'
APP_USER = 'moodle_ai'


def read_state():
    return json.loads(STATE.read_text()) if STATE.exists() else {}


def save_state(state):
    STATE.write_text(json.dumps(state))
    STATE.chmod(0o600)


def connect(state, database=None):
    return pymysql.connect(unix_socket=SOCKET, user='root', password=state.get('root_password', ''),
                           database=database, charset='utf8mb4', autocommit=True,
                           cursorclass=pymysql.cursors.DictCursor, connect_timeout=3)


def validate_instance(conn):
    with conn.cursor() as cur:
        cur.execute('SELECT @@datadir AS path')
        if Path(cur.fetchone()['path']).resolve() != DATA.resolve():
            raise RuntimeError('The socket does not belong to this project MySQL instance.')


def start(state):
    try:
        conn = connect(state)
        validate_instance(conn)
        conn.close()
        return
    except pymysql.OperationalError:
        pass
    binary = shutil.which('mysqld')
    if not binary:
        raise RuntimeError('mysqld is not installed. Install MySQL, or connect to an existing database using .env.')
    DATA.mkdir(mode=0o700, exist_ok=True)
    if not (DATA / 'mysql').exists():
        print('Initializing private MySQL data directory...', flush=True)
        subprocess.run([binary, '--no-defaults', '--initialize-insecure', '--datadir=' + str(DATA)],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    with (DATA / 'process.log').open('ab') as log:
        process = subprocess.Popen([binary, '--no-defaults', '--datadir=' + str(DATA), '--socket=' + SOCKET,
                          '--skip-networking', '--mysqlx=OFF', '--log-error=' + str(LOG),
                          '--pid-file=' + str(DATA / 'server.pid'), '--innodb-buffer-pool-size=128M'],
                         stdout=log, stderr=log, start_new_session=True)
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError('Private MySQL exited during startup. Check mysql-data/server.log.')
        try:
            conn = connect(state)
            validate_instance(conn)
            conn.close()
            return
        except pymysql.OperationalError:
            time.sleep(0.25)
    raise RuntimeError('Private MySQL did not start. Check mysql-data/server.log.')


def stop(state):
    try:
        conn = connect(state)
        validate_instance(conn)
        with conn.cursor() as cur:
            cur.execute('SHUTDOWN')
        conn.close()
        print('Private project MySQL stopped.')
    except pymysql.OperationalError as exc:
        if exc.args[0] not in {2002, 2003, 2013}:
            raise


def import_dump(state, dump):
    if not dump.is_file():
        raise RuntimeError('SQL dump not found: ' + str(dump))
    client = shutil.which('mysql')
    if not client:
        raise RuntimeError('The MySQL client binary is required to import the dump.')
    conn = connect(state)
    validate_instance(conn)
    with conn.cursor() as cur:
        cur.execute('CREATE DATABASE IF NOT EXISTS moodle_ai_fyp CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci')
    conn.close()
    config = ROOT / '.mysql-import.cnf'
    config.write_text('[client]\nuser=root\npassword=' + state['root_password'] + '\nsocket=' + SOCKET + '\n')
    config.chmod(0o600)
    try:
        print('Importing Moodle records into the private database...', flush=True)
        with dump.open('rb') as source:
            subprocess.run([client, '--defaults-extra-file=' + str(config), '--max-allowed-packet=128M', DATABASE],
                           stdin=source, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    finally:
        config.unlink(missing_ok=True)
    conn = connect(state, DATABASE)
    with conn.cursor() as cur:
        cur.execute((ROOT / 'scripts/mentor_schema.sql').read_text())
        cur.execute("CREATE USER IF NOT EXISTS 'moodle_ai'@'localhost' IDENTIFIED BY %s", (state['app_password'],))
        cur.execute("ALTER USER 'moodle_ai'@'localhost' IDENTIFIED BY %s", (state['app_password'],))
        cur.execute("GRANT SELECT ON moodle_ai_fyp.* TO 'moodle_ai'@'localhost'")
        cur.execute("GRANT INSERT, UPDATE, DELETE ON moodle_ai_fyp.app_mentor_assignments TO 'moodle_ai'@'localhost'")
    conn.close()
    state['imported'] = True
    save_state(state)
    env = ROOT / '.env'
    existing = dotenv_values(env) if env.exists() else {}
    for key, value in {'DB_HOST': '127.0.0.1', 'DB_PORT': '3376', 'DB_SOCKET': SOCKET,
                       'DB_NAME': DATABASE, 'DB_USER': APP_USER, 'DB_PASSWORD': state['app_password']}.items():
        set_key(env, key, value)
    # Explicit local demo mode permits account selection when exported hashes are missing.
    for key, value in {'AUTH_MODE': 'demo', 'APP_ADMIN_USERNAMES': '', 'GROQ_API_KEY': '',
                       'GROQ_MODEL': 'openai/gpt-oss-20b'}.items():
        if key not in existing:
            set_key(env, key, value)
    env.chmod(0o600)
    print('Moodle import complete. App credentials saved privately in .env. Local demo sign-in is enabled.')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['setup', 'start', 'stop', 'status'])
    parser.add_argument('--dump', type=Path)
    args = parser.parse_args()
    state = read_state()
    if args.action == 'setup':
        start(state)
        if not state.get('root_password'):
            state['root_password'] = secrets.token_urlsafe(32)
            state['app_password'] = secrets.token_urlsafe(32)
            conn = connect({})
            with conn.cursor() as cur:
                cur.execute("ALTER USER 'root'@'localhost' IDENTIFIED BY %s", (state['root_password'],))
            conn.close()
            save_state(state)
        if state.get('imported'):
            print('Moodle was already imported; existing project records are preserved.')
        else:
            if not args.dump:
                raise RuntimeError('Provide --dump /absolute/path/to/moodle_slim.sql for the first setup.')
            import_dump(state, args.dump)
    elif args.action == 'start':
        if not state.get('imported'):
            raise RuntimeError('Run setup with --dump before starting the app.')
        start(state)
        print('Private project MySQL is running.')
    elif args.action == 'stop':
        stop(state)
    else:
        conn = connect(state, DATABASE)
        validate_instance(conn)
        with conn.cursor() as cur:
            for table in ('mdl_user', 'mdl_course', 'mdl_grade_grades', 'mdl_attendance_log'):
                cur.execute('SELECT COUNT(*) AS count FROM ' + table)
                print(table + ': ' + str(cur.fetchone()['count']))
        conn.close()


if __name__ == '__main__':
    try:
        main()
    except subprocess.CalledProcessError as exc:
        print((exc.stderr or b'').decode(errors='replace')[-2000:], file=sys.stderr)
        sys.exit(1)
    except (RuntimeError, pymysql.MySQLError) as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)
