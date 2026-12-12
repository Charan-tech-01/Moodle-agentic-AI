"""Moodle password verification or explicit local snapshot demonstration mode."""
import os
import bcrypt
from moodle_db import get_user


def auth_mode():
    value = os.getenv('AUTH_MODE', 'moodle').lower()
    if value not in {'moodle', 'demo'}:
        raise RuntimeError('AUTH_MODE must be moodle or demo.')
    return value


def authenticate(username, password=''):
    user = get_user(username, include_password=True)
    if not user:
        return None
    if auth_mode() == 'demo':
        return user['username']
    # External auth and scrubbed/empty export passwords are deliberately unsupported.
    encoded = user.get('password') or ''
    if not encoded.startswith(('$2y$', '$2b$', '$2a$')) or not password:
        return None
    try:
        return user['username'] if bcrypt.checkpw(password.encode(), encoded.encode()) else None
    except ValueError:
        return None
