"""Database identities and course-scoped permissions."""
from dataclasses import dataclass, field
from moodle_db import get_user, user_role


@dataclass
class RoleIdentity:
    role: str
    user_id: str
    moodle_id: int
    username: str
    fullname: str
    email: str
    permissions: set = field(default_factory=set)

    def can(self, action):
        return action in self.permissions


_PERMISSIONS = {
    'admin': {'view_own_data', 'view_student_data', 'view_course_data', 'assign_mentor', 'general_query'},
    'faculty': {'view_own_data', 'view_student_data', 'view_course_data', 'assign_mentor', 'general_query'},
    'student': {'view_own_data', 'view_course_data', 'general_query'},
    'unknown': {'view_own_data', 'general_query'},
}


def resolve_identity(user_id):
    user = get_user(user_id)
    if not user:
        raise ValueError('No active Moodle account matches that username or ID.')
    role = user_role(user['id'])
    return RoleIdentity(role, user['username'], user['id'], user['username'],
                        user['name'], user['email'], set(_PERMISSIONS[role]))


def detect_role(user_id):
    return resolve_identity(user_id).role


def check_permission(identity, action):
    if not identity.can(action):
        raise PermissionError('This Moodle account does not have access to that action.')
