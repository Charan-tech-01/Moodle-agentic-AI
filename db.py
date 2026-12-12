"""MySQL connections for the imported Moodle database."""
from __future__ import annotations

import os
from contextlib import contextmanager
from pathlib import Path

import pymysql
from dotenv import load_dotenv
from pymysql.cursors import DictCursor

load_dotenv(Path(__file__).resolve().parent / '.env')

DB_CONFIG = {
    'host': os.getenv('DB_HOST', '127.0.0.1'),
    'port': int(os.getenv('DB_PORT', '3376')),
    'user': os.getenv('DB_USER', 'moodle_ai'),
    'password': os.getenv('DB_PASSWORD', ''),
    'database': os.getenv('DB_NAME', 'moodle_ai_fyp'),
    'charset': 'utf8mb4',
    'cursorclass': DictCursor,
    'connect_timeout': 5,
    'read_timeout': 30,
    'write_timeout': 30,
}
if os.getenv('DB_SOCKET'):
    DB_CONFIG['unix_socket'] = os.environ['DB_SOCKET']


@contextmanager
def get_connection(*, write=False):
    conn = pymysql.connect(**DB_CONFIG, autocommit=not write)
    try:
        yield conn
        if write:
            conn.commit()
    except Exception:
        if write:
            conn.rollback()
        raise
    finally:
        conn.close()


def query(sql, params=()):
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(sql, params)
        return list(cur.fetchall())


def one(sql, params=()):
    rows = query(sql, params)
    return rows[0] if rows else None


def test_connection():
    tables = {
        'users': 'mdl_user', 'courses': 'mdl_course',
        'enrolments': 'mdl_user_enrolments', 'grades': 'mdl_grade_grades',
        'attendance_logs': 'mdl_attendance_log',
    }
    return {name: one(f'SELECT COUNT(*) AS count FROM {table}')['count']
            for name, table in tables.items()}


if __name__ == '__main__':
    print(test_connection())
