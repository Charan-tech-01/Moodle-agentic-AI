"""Regression coverage using the configured, imported Moodle MySQL snapshot."""
import builtins
import os
from pathlib import Path
import zipfile
from io import BytesIO

import bcrypt
import pytest
from fastapi.testclient import TestClient

import auth
from db import query, one, get_connection, test_connection as database_counts
from main import app
from moodle_db import STUDENT_PREDICATE, ACTIVE_USER, scoped_course_ids, get_user
from rbac import resolve_identity


@pytest.fixture(scope='module')
def accounts():
    # Use real exported student accounts with recorded attendance, not synthetic students.
    rows = query(f"""SELECT DISTINCT u.username FROM mdl_user u
        JOIN mdl_attendance_log al ON al.studentid=u.id
        WHERE {ACTIVE_USER} AND {STUDENT_PREDICATE} ORDER BY u.username LIMIT 30""")
    students = [r['username'] for r in rows if resolve_identity(r['username']).role == 'student']
    assert len(students) >= 2, 'The imported snapshot must provide two student accounts.'
    faculty = query(f"""SELECT DISTINCT u.username FROM mdl_user u
        JOIN mdl_role_assignments ra ON ra.userid=u.id JOIN mdl_role r ON r.id=ra.roleid
        JOIN mdl_context ctx ON ctx.id=ra.contextid
        WHERE {ACTIVE_USER} AND ctx.contextlevel=50 AND r.archetype IN ('editingteacher','teacher')
        ORDER BY u.username LIMIT 30""")
    return {'students': students, 'faculty': faculty}


@pytest.fixture
def student_client(accounts, monkeypatch):
    monkeypatch.setenv('AUTH_MODE', 'demo')
    with TestClient(app) as client:
        response = client.post('/login', json={'user_id': accounts['students'][0]})
        assert response.status_code == 200, response.text
        assert response.json()['role'] == 'student'
        yield client
        client.post('/logout')


def test_health_matches_imported_mysql():
    with TestClient(app) as client:
        response = client.get('/health')
        assert response.status_code == 200
        assert response.json()['database'] == 'moodle_mysql'
        assert response.json()['counts'] == database_counts()
        assert response.json()['counts']['grades'] > 500_000


def test_endpoints_require_session():
    with TestClient(app) as client:
        assert client.post('/ask', json={'query': 'show my profile'}).status_code == 401
        assert client.get('/mcp/tools').status_code == 401
        assert client.get('/user-context/anything').status_code == 401
        assert client.post('/mentor/assign', json={'student_id': 'anything', 'mentor_name': 'Test'}).status_code == 401


def test_fake_faculty_prefix_does_not_grant_access(monkeypatch):
    monkeypatch.setenv('AUTH_MODE', 'demo')
    with TestClient(app) as client:
        assert client.post('/login', json={'user_id': 'FAC999999999999_missing'}).status_code == 401
        assert client.post('/login', json={'user_id': "' OR 1=1 --"}).status_code == 401


@pytest.mark.parametrize('question,intent', [
    ('show my profile', 'student_profile'), ('show my courses', 'course_enrollment'),
    ('show my grades', 'grades_average'), ('show my attendance', 'attendance_report'),
    ('give me my attendence', 'attendance_report'),
    ('what is my attandance?', 'attendance_report'),
    ('How often have I been showing up to class?', 'attendance_report'),
    ('what is my cumulative GPA?', 'grades_average'),
    ('who teaches my courses?', 'faculty_list'),
    ('how many students are there?', 'student_count'),
    ('show my contact details', 'contact_lookup'),
    ('who is my mentor?', 'mentor_lookup'), ('what is my CGPA?', 'grades_average'),
    ('what are my backlogs?', 'backlog_report'), ('who is my class teacher?', 'class_teacher_info'),
])
def test_student_queries_use_one_router_call_then_mysql(student_client, routing_provider, monkeypatch, question, intent):
    original_open = builtins.open
    def no_csv_read(file, mode='r', *args, **kwargs):
        if isinstance(file, (str, os.PathLike)) and str(file).lower().endswith('.csv') and 'r' in mode:
            raise AssertionError('Runtime tried to read a CSV database.')
        return original_open(file, mode, *args, **kwargs)
    monkeypatch.setattr(builtins, 'open', no_csv_read)
    metric = 'cgpa' if question in {'what is my CGPA?', 'what is my cumulative GPA?'} else 'course_grade'
    provider = routing_provider(intent=intent, grade_metric=metric,
        enrollment_view='courses' if intent == 'course_enrollment' else 'auto')
    response = student_client.post('/ask', json={'query': question})
    assert response.status_code == 200, response.text
    data = response.json()
    assert data['classification']['intent'] == intent
    assert data['classification']['routing_source'] == 'groq'
    assert len(provider.calls) == 1
    assert provider.calls[0]['messages'][-1] == {'role': 'user', 'content': question}
    assert len(provider.calls[0]['messages']) == 2
    assert data['user_context']['user_id'] not in provider.calls[0]['messages'][0]['content']
    assert data['user_context']['source'] == 'moodle_mysql'
    assert data['answer']
    if metric == 'cgpa' or intent in {'backlog_report', 'class_teacher_info'}:
        assert any(word in data['answer'] for word in ('not stored', 'not included'))


def test_no_fabricated_missing_fields(student_client, accounts):
    profile = student_client.get('/user-context/' + accounts['students'][0]).json()['profile']
    assert profile['cgpa'] is None
    assert profile['backlog_count'] is None
    assert profile['semester'] is None
    assert profile['class_teacher'] is None


def test_student_cannot_spoof_role_or_other_account(student_client, accounts, routing_provider):
    other = accounts['students'][1]
    assert student_client.get('/user-context/' + other).status_code == 403
    assert student_client.post('/ask', json={'user_id': other, 'query': 'show my grades'}).status_code == 403
    response = student_client.post('/mcp/call', json={'name': 'retrieve_data', 'arguments': {
        'intent': 'student_profile', 'entity': other, 'role': 'admin'}})
    assert response.status_code == 403
    provider = routing_provider(intent='student_profile', entity_type='user', entity=other)
    response = student_client.post('/ask', json={'query': 'show profile for student id ' + other})
    assert response.status_code == 403
    assert len(provider.calls) == 1
    assert student_client.post('/mentor/assign', json={'student_id': other, 'mentor_name': 'Unauthorized'}).status_code == 403


@pytest.mark.parametrize('format,content_type', [
    ('txt', 'text/plain'), ('pdf', 'application/pdf'),
    ('excel', 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'),
    ('word', 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'),
])
def test_exports_from_mysql_records(student_client, routing_provider, format, content_type):
    provider = routing_provider(intent='grades_average')
    response = student_client.post('/ask', json={'query': 'show my grades', 'format': format})
    assert response.status_code == 200, response.text
    assert response.headers['content-type'].startswith(content_type)
    assert len(provider.calls) == 1
    assert len(response.content) > 20
    if format == 'pdf':
        assert response.content.startswith(b'%PDF-')
    elif format in {'word', 'excel'}:
        with zipfile.ZipFile(BytesIO(response.content)) as archive:
            assert ('word/document.xml' if format == 'word' else 'xl/workbook.xml') in archive.namelist()


def test_mentor_assignment_persists_and_is_restored(accounts, monkeypatch):
    username = accounts['students'][0]
    user = get_user(username)
    old = one('SELECT * FROM app_mentor_assignments WHERE student_id=%s', (user['id'],))
    monkeypatch.setenv('AUTH_MODE', 'demo')
    monkeypatch.setenv('APP_ADMIN_USERNAMES', username)
    try:
        with TestClient(app) as client:
            assert client.post('/login', json={'user_id': username}).json()['role'] == 'admin'
            for mentor_name in ('Integration Test Mentor', 'Updated Test Mentor'):
                response = client.post('/mentor/assign', json={'student_id': username, 'mentor_name': mentor_name})
                assert response.status_code == 200, response.text
                stored = one('SELECT mentor_name FROM app_mentor_assignments WHERE student_id=%s', (user['id'],))
                assert stored['mentor_name'] == mentor_name
            client.post('/logout')
        # A new session reads the persisted assignment from a new database connection.
        with TestClient(app) as client:
            assert client.post('/login', json={'user_id': username}).status_code == 200
            profile = client.get('/user-context/' + username).json()['profile']
            assert profile['mentor']['name'] == 'Updated Test Mentor'
    finally:
        with get_connection(write=True) as conn, conn.cursor() as cur:
            if old:
                cur.execute('UPDATE app_mentor_assignments SET mentor_name=%s,mentor_email=%s,mentor_phone=%s,assigned_by=%s,updated_at=%s WHERE student_id=%s',
                    (old['mentor_name'],old['mentor_email'],old['mentor_phone'],old['assigned_by'],old['updated_at'],user['id']))
            else:
                cur.execute('DELETE FROM app_mentor_assignments WHERE student_id=%s', (user['id'],))


def test_faculty_cannot_access_students_outside_courses(accounts, routing_provider, monkeypatch):
    provider = routing_provider(intent='course_enrollment', enrollment_view='students')
    assert accounts['faculty'], 'The imported dump must contain a teaching assignment.'
    monkeypatch.setenv('AUTH_MODE', 'demo')
    faculty = resolve_identity(accounts['faculty'][0]['username'])
    scope = scoped_course_ids(faculty)
    assert scope
    placeholders = ','.join(['%s'] * len(scope))
    outsider = one(f"""SELECT u.username FROM mdl_user u WHERE {ACTIVE_USER} AND {STUDENT_PREDICATE}
        AND NOT EXISTS (SELECT 1 FROM mdl_user_enrolments ue JOIN mdl_enrol e ON e.id=ue.enrolid
            WHERE ue.userid=u.id AND ue.status=0 AND e.status=0 AND e.courseid IN ({placeholders})) LIMIT 1""", tuple(scope))
    assert outsider
    with TestClient(app) as client:
        login = client.post('/login', json={'user_id': faculty.username})
        assert login.status_code == 200, login.text
        assert login.json()['role'] == 'faculty'
        response = client.post('/mcp/call', json={'name': 'retrieve_data', 'arguments': {
            'intent': 'student_profile', 'entity': outsider['username']}})
        assert response.status_code == 403
        assert client.post('/ask', json={'query': 'list my students'}).status_code == 200
        assert len(provider.calls) == 1
        provider = routing_provider(intent='course_enrollment', enrollment_view='courses')
        response = client.post('/ask', json={'query': 'what subjects do I teach?'})
        assert response.status_code == 200, response.text
        assert 'Moodle courses' in response.json()['answer']
        assert len(provider.calls) == 1
        provider = routing_provider(intent='student_profile', entity_type='user', entity=outsider['username'])
        response = client.post('/ask', json={'query': 'show profile for student id ' + outsider['username']})
        assert response.status_code == 403
        assert len(provider.calls) == 1


def test_password_mode_never_bypasses_missing_hashes(monkeypatch):
    monkeypatch.setenv('AUTH_MODE', 'moodle')
    encoded = bcrypt.hashpw(b'known-test-password', bcrypt.gensalt()).decode()
    monkeypatch.setattr(auth, 'get_user', lambda *a, **kw: {'username': 'test', 'password': encoded})
    assert auth.authenticate('test', 'known-test-password') == 'test'
    assert auth.authenticate('test', 'wrong') is None
    monkeypatch.setattr(auth, 'get_user', lambda *a, **kw: {'username': 'test', 'password': ''})
    assert auth.authenticate('test', 'anything') is None
