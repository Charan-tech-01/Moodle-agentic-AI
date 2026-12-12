"""Parameterized, course-scoped queries against the Moodle SQL export.

No CSV, workbook, or generated academic records are used here.
The one application-owned table stores explicit mentor assignments.
"""
from __future__ import annotations
import os
from db import query, one, get_connection

SOURCE = 'moodle_mysql'
USER_FIELDS = """u.id, u.username, u.idnumber, CONCAT_WS(' ', u.firstname, u.lastname) AS name,
    u.email, COALESCE(NULLIF(u.phone1, ''), u.phone2) AS phone, u.department, u.institution"""
ACTIVE_USER = 'u.deleted = 0 AND u.suspended = 0'
STUDENT_PREDICATE = """(EXISTS (
    SELECT 1 FROM mdl_role_assignments sr JOIN mdl_role r ON r.id = sr.roleid
    WHERE sr.userid = u.id AND r.archetype = 'student'
) OR EXISTS (
    SELECT 1 FROM mdl_user_info_data ud JOIN mdl_user_info_field uf ON uf.id = ud.fieldid
    WHERE ud.userid = u.id AND LOWER(uf.shortname) = 'user_role'
      AND LOWER(TRIM(ud.data)) = 'student'
))"""
TEACHER_ROLES = ('editingteacher', 'teacher', 'coursecreator')


def placeholders(values):
    return ','.join(['%s'] * len(values))


def get_user(identifier, *, include_password=False):
    value = str(identifier or '').strip()
    if not value or value.lower() == 'general':
        return None
    fields = USER_FIELDS + (', u.password, u.auth' if include_password else '')
    # Username takes precedence over numeric Moodle IDs.
    return one(f"""SELECT {fields} FROM mdl_user u WHERE {ACTIVE_USER}
        AND (u.username = %s OR (u.idnumber <> '' AND u.idnumber = %s)
             OR u.email = %s OR CAST(u.id AS CHAR) = %s)
        ORDER BY CASE WHEN u.username = %s THEN 0 WHEN u.idnumber = %s THEN 1 ELSE 2 END
        LIMIT 1""", (value, value, value, value, value, value))


def user_role(user_id):
    records = query("""SELECT r.archetype, r.shortname, ctx.contextlevel
        FROM mdl_role_assignments ra JOIN mdl_role r ON r.id = ra.roleid
        JOIN mdl_context ctx ON ctx.id = ra.contextid WHERE ra.userid = %s""", (user_id,))
    # Site administrators are stored in mdl_config, absent from the slim export.
    # An explicit allowlist is therefore also supported; ID prefixes confer no permissions.
    username = one('SELECT username FROM mdl_user WHERE id = %s', (user_id,))['username']
    admin_names = {v.strip().lower() for v in os.getenv('APP_ADMIN_USERNAMES', '').split(',') if v.strip()}
    if username.lower() in admin_names or any(r['archetype'] == 'manager' and r['contextlevel'] == 10 for r in records):
        return 'admin'
    if any(r['archetype'] in TEACHER_ROLES for r in records):
        return 'faculty'
    custom = one("""SELECT LOWER(TRIM(d.data)) AS role FROM mdl_user_info_data d
        JOIN mdl_user_info_field f ON f.id = d.fieldid
        WHERE d.userid = %s AND LOWER(f.shortname) = 'user_role' LIMIT 1""", (user_id,))
    if custom and custom['role'] == 'faculty':
        return 'faculty'
    if (custom and custom['role'] == 'student') or any(r['archetype'] == 'student' for r in records):
        return 'student'
    return 'unknown'


def is_student(user_id):
    return bool(one(f'SELECT u.id FROM mdl_user u WHERE u.id = %s AND {ACTIVE_USER} AND {STUDENT_PREDICATE}', (user_id,)))

def enrolled_course_ids(user_id):
    return [r['courseid'] for r in query("""SELECT DISTINCT e.courseid FROM mdl_user_enrolments ue
        JOIN mdl_enrol e ON e.id = ue.enrolid
        WHERE ue.userid = %s AND ue.status = 0 AND e.status = 0 AND e.courseid <> 1""", (user_id,))]


def scoped_course_ids(identity):
    if identity.role == 'admin':
        return [r['id'] for r in query('SELECT id FROM mdl_course WHERE id <> 1')]
    if identity.role == 'faculty':
        # Include course/category/system teaching assignments according to context ancestry.
        return [r['id'] for r in query("""SELECT DISTINCT c.id FROM mdl_course c
            JOIN mdl_context cc ON cc.instanceid = c.id AND cc.contextlevel = 50
            JOIN mdl_context assigned ON (cc.id = assigned.id OR cc.path LIKE CONCAT(assigned.path, '/%%'))
            JOIN mdl_role_assignments ra ON ra.contextid = assigned.id
            JOIN mdl_role r ON r.id = ra.roleid
            WHERE ra.userid = %s AND r.archetype IN ('editingteacher','teacher','coursecreator')
              AND assigned.contextlevel IN (10,40,50) AND c.id <> 1""", (identity.moodle_id,))]
    return enrolled_course_ids(identity.moodle_id)


def courses_by_ids(ids):
    if not ids:
        return []
    return query(f"""SELECT id, shortname, fullname, category FROM mdl_course
        WHERE id IN ({placeholders(ids)}) ORDER BY fullname""", tuple(ids))


def select_courses(identity, hint=''):
    ids = scoped_course_ids(identity)
    if not hint or hint.lower() == 'general':
        return ids
    text = hint.removeprefix('course:').strip()
    if not ids:
        raise PermissionError('No courses are assigned to this account in the export.')
    exact = query(f"""SELECT id FROM mdl_course WHERE id IN ({placeholders(ids)})
        AND (shortname = %s OR fullname = %s OR CAST(id AS CHAR) = %s)""", (*ids, text, text, text))
    if exact:
        return [r['id'] for r in exact]
    found = query(f"""SELECT id, shortname FROM mdl_course WHERE id IN ({placeholders(ids)})
        AND (fullname LIKE %s OR shortname LIKE %s) ORDER BY shortname LIMIT 7""", (*ids, '%' + text + '%', '%' + text + '%'))
    if not found:
        raise ValueError('No matching course is available within your Moodle course scope.')
    if len(found) > 1:
        raise ValueError('Several courses match. Use an exact course shortname: ' + ', '.join(r['shortname'] for r in found))
    return [found[0]['id']]


def student_count(identity=None, course_ids=None):
    where = f'{ACTIVE_USER} AND {STUDENT_PREDICATE}'
    params = ()
    if identity and identity.role == 'student':
        where += ' AND u.id = %s'
        params = (identity.moodle_id,)
    elif course_ids is not None:
        if not course_ids:
            return 0
        where += f""" AND EXISTS (SELECT 1 FROM mdl_user_enrolments ue JOIN mdl_enrol e ON e.id = ue.enrolid
            WHERE ue.userid = u.id AND ue.status = 0 AND e.status = 0
              AND e.courseid IN ({placeholders(course_ids)}))"""
        params = tuple(course_ids)
    return one(f'SELECT COUNT(*) AS count FROM mdl_user u WHERE {where}', params)['count']


def list_students(course_ids, *, all_students=False, limit=50):
    if not course_ids and not all_students:
        return []
    where = f'{ACTIVE_USER} AND {STUDENT_PREDICATE}'
    params = []
    if not all_students:
        where += f""" AND EXISTS (SELECT 1 FROM mdl_user_enrolments ue JOIN mdl_enrol e ON e.id = ue.enrolid
            WHERE ue.userid = u.id AND ue.status = 0 AND e.status = 0
            AND e.courseid IN ({placeholders(course_ids)}))"""
        params += course_ids
    return query(f'SELECT {USER_FIELDS} FROM mdl_user u WHERE {where} ORDER BY u.username LIMIT %s', (*params, limit))


def authorized_target(identity, identifier='general'):
    target = get_user(identity.username if not identifier or identifier == 'general' else identifier)
    if not target:
        raise ValueError('No active Moodle account matches the requested user.')
    if target['id'] == identity.moodle_id or identity.role == 'admin':
        return target
    if identity.role != 'faculty':
        raise PermissionError('Students can only view their own academic records.')
    shared = set(scoped_course_ids(identity)) & set(enrolled_course_ids(target['id']))
    if not shared or not is_student(target['id']):
        raise PermissionError('That student is outside your assigned Moodle courses.')
    return target


def target_course_ids(identity, target):
    ids = enrolled_course_ids(target['id'])
    return ids if target['id'] == identity.moodle_id or identity.role == 'admin' else list(set(ids) & set(scoped_course_ids(identity)))


def grade_summary(course_ids, user_id=None):
    if not course_ids:
        return {'average_grade': None, 'grade_count': 0, 'course_averages': [], 'source': SOURCE}
    where = f"""i.courseid IN ({placeholders(course_ids)}) AND i.itemtype = 'course'
        AND i.hidden = 0 AND g.hidden = 0 AND g.excluded = 0 AND g.finalgrade IS NOT NULL
        AND i.grademax > i.grademin AND {ACTIVE_USER}"""
    params = list(course_ids)
    if user_id is not None:
        where += ' AND g.userid = %s'
        params.append(user_id)
    else:
        where += f' AND {STUDENT_PREDICATE}'
    rows = query(f"""SELECT c.fullname AS course, c.shortname, c.id AS course_id,
        ROUND(AVG(100 * (g.finalgrade-i.grademin) / (i.grademax-i.grademin)), 2) AS avg_grade,
        COUNT(*) AS grade_count FROM mdl_grade_grades g
        JOIN mdl_grade_items i ON i.id = g.itemid JOIN mdl_course c ON c.id = i.courseid
        JOIN mdl_user u ON u.id = g.userid WHERE {where}
        GROUP BY c.id, c.fullname, c.shortname ORDER BY c.fullname""", tuple(params))
    count = sum(r['grade_count'] for r in rows)
    avg = round(sum(float(r['avg_grade']) * r['grade_count'] for r in rows) / count, 2) if count else None
    return {'average_grade': avg, 'grade_count': count, 'course_averages': rows,
            'grade_basis': 'Mean recorded course-total grade as a percentage; not CGPA.', 'source': SOURCE}


def attendance_summary(course_ids, user_id=None):
    empty = {'attendance_percent': None, 'average_attendance_percent': None, 'total_sessions': 0,
             'student_count': 0, 'present': 0, 'absent': 0, 'late': 0, 'excused': 0,
             'other': 0, 'earned_points': 0, 'possible_points': 0, 'source': SOURCE}
    if not course_ids:
        return empty
    where = f'a.course IN ({placeholders(course_ids)}) AND {ACTIVE_USER}'
    params = list(course_ids)
    if user_id is not None:
        where += ' AND al.studentid = %s'
        params.append(user_id)
    else:
        where += f' AND {STUDENT_PREDICATE}'
    result = one(f"""SELECT COUNT(*) AS total_sessions, COUNT(DISTINCT al.studentid) AS student_count,
        SUM(UPPER(st.acronym) = 'P') AS present, SUM(UPPER(st.acronym) = 'A') AS absent,
        SUM(UPPER(st.acronym) = 'L') AS late, SUM(UPPER(st.acronym) = 'E') AS excused,
        SUM(UPPER(st.acronym) NOT IN ('P','A','L','E')) AS other,
        SUM(CASE WHEN maxima.maxgrade > 0 THEN st.grade ELSE 0 END) AS earned_points,
        SUM(CASE WHEN maxima.maxgrade > 0 THEN maxima.maxgrade ELSE 0 END) AS possible_points
        FROM mdl_attendance_log al JOIN mdl_attendance_sessions s ON s.id = al.sessionid
        JOIN mdl_attendance a ON a.id = s.attendanceid
        JOIN mdl_attendance_statuses st ON st.id = al.statusid
        JOIN (SELECT attendanceid, setnumber, MAX(grade) AS maxgrade
              FROM mdl_attendance_statuses GROUP BY attendanceid, setnumber) maxima
          ON maxima.attendanceid = st.attendanceid AND maxima.setnumber = st.setnumber
        JOIN mdl_user u ON u.id = al.studentid WHERE {where}""", tuple(params))
    result = {k: int(v or 0) for k, v in result.items()}
    percent = round(100 * result['earned_points'] / result['possible_points'], 2) if result['possible_points'] else None
    result.update(attendance_percent=percent, average_attendance_percent=percent,
                  attendance_basis='Recorded Moodle status points divided by maximum status points. Missing marks are not counted as absences.', source=SOURCE)
    return result


def faculty_list(course_ids):
    if not course_ids:
        return []
    return query(f"""SELECT DISTINCT {USER_FIELDS} FROM mdl_user u
        JOIN mdl_role_assignments ra ON ra.userid = u.id JOIN mdl_role r ON r.id = ra.roleid
        JOIN mdl_context assigned ON assigned.id = ra.contextid
        JOIN mdl_context cc ON (cc.id = assigned.id OR cc.path LIKE CONCAT(assigned.path, '/%%'))
        WHERE cc.contextlevel = 50 AND cc.instanceid IN ({placeholders(course_ids)})
          AND assigned.contextlevel IN (10,40,50) AND r.archetype IN ('editingteacher','teacher','coursecreator')
          AND {ACTIVE_USER} ORDER BY name LIMIT 100""", tuple(course_ids))


def faculty_courses(course_ids):
        if not course_ids:
                return []
        return query(f"""SELECT DISTINCT c.id AS course_id, c.fullname AS course, c.shortname,
                {USER_FIELDS} FROM mdl_course c
                JOIN mdl_context cc ON cc.instanceid = c.id AND cc.contextlevel = 50
                JOIN mdl_context assigned ON (cc.id = assigned.id OR cc.path LIKE CONCAT(assigned.path, '/%%'))
                JOIN mdl_role_assignments ra ON ra.contextid = assigned.id
                JOIN mdl_role r ON r.id = ra.roleid
                JOIN mdl_user u ON u.id = ra.userid
                WHERE c.id IN ({placeholders(course_ids)})
                    AND assigned.contextlevel IN (10,40,50)
                    AND r.archetype IN ('editingteacher','teacher','coursecreator')
                    AND {ACTIVE_USER}
                ORDER BY c.fullname, name LIMIT 500""", tuple(course_ids))


def mentor_for(user_id):
    return one("""SELECT mentor_name AS name, mentor_email AS email, mentor_phone AS phone,
        assigned_by, updated_at FROM app_mentor_assignments WHERE student_id = %s""", (user_id,))


def profile(identity, target=None):
    target = target or get_user(identity.username)
    courses = courses_by_ids(target_course_ids(identity, target))
    ids = [c['id'] for c in courses]
    attendance = attendance_summary(ids, target['id'])
    grades = grade_summary(ids, target['id'])
    result = {**target, 'student_id': target['username'], 'usn': target['idnumber'] or target['username'],
              'semester': None, 'section': None, 'cgpa': None, 'backlog_count': None,
              'backlog_courses': [], 'class_teacher': None, 'mentor': mentor_for(target['id']),
              'courses': courses, 'enrolled_courses': courses, 'course_count': len(courses),
              'course': ', '.join(c['shortname'] for c in courses[:3]),
              'attendance_percent': attendance['attendance_percent'],
              'average_course_grade_percent': grades['average_grade'], 'source': SOURCE}
    if target['id'] == identity.moodle_id and identity.role in {'faculty', 'admin'}:
        scope = scoped_course_ids(identity)
        own_courses = courses_by_ids(scope)
        result.update(faculty_id=identity.username, courses=[c['fullname'] for c in own_courses],
                      course_details=own_courses, student_count=student_count(identity, scope if identity.role == 'faculty' else None),
                      mentee_count=None, avg_cgpa=None, backlog_students=None,
                      avg_attendance=attendance_summary(scope)['attendance_percent'],
                      average_course_grade_percent=grade_summary(scope)['average_grade'],
                      sections=[], class_teacher_sections=[])
    return result


def context(identity):
    ids = scoped_course_ids(identity)
    courses = courses_by_ids(ids)
    count = student_count(identity, ids if identity.role == 'faculty' else None)
    return {'role': identity.role, 'user_id': identity.username, 'profile': profile(identity),
            'overview': {'students': count if identity.role != 'unknown' else None,
                         'courses': courses, 'course_count': len(courses)},
            'permissions': {'can_assign_mentor': identity.can('assign_mentor'),
                            'can_view_all_students': identity.role == 'admin'},
            'mentor_directory': [{'name': f['name'], 'email': f['email'], 'phone': f['phone']}
                                 for f in faculty_list(ids)] if identity.can('assign_mentor') else [],
            'source': SOURCE}


def assign_mentor(identity, student_identifier, name, email='', phone=''):
    if not identity.can('assign_mentor'):
        raise PermissionError('Only authorized faculty and administrators can assign mentors.')
    target = authorized_target(identity, student_identifier)
    if not is_student(target['id']):
        raise ValueError('The target Moodle account is not a student.')
    if not name.strip():
        raise ValueError('A mentor name is required.')
    with get_connection(write=True) as conn, conn.cursor() as cur:
        cur.execute("""INSERT INTO app_mentor_assignments
            (student_id, mentor_name, mentor_email, mentor_phone, assigned_by)
            VALUES (%s,%s,%s,%s,%s) AS new
            ON DUPLICATE KEY UPDATE mentor_name=new.mentor_name, mentor_email=new.mentor_email,
              mentor_phone=new.mentor_phone, assigned_by=new.assigned_by""",
            (target['id'], name.strip(), email.strip(), phone.strip(), identity.moodle_id))
    return {'message': 'Mentor assignment saved in MySQL.', 'student_id': target['username'],
            'student_name': target['name'], 'mentor': mentor_for(target['id'])}
