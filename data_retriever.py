"""Moodle MySQL retrieval and mentor persistence for every academic intent."""
from __future__ import annotations
import moodle_db as database
from rbac import resolve_identity
from query_logic import INTENTS


def get_user_context(user_id='', role=None):
    return database.context(resolve_identity(user_id))


def retrieve_data(*, intent='general', entity='general', role=None, user_id='', query='',
                  enrollment_view='auto', grade_metric='course_grade'):
    if intent not in INTENTS or enrollment_view not in {'auto', 'courses', 'students'} or grade_metric not in {'course_grade', 'cgpa', 'sgpa'}:
        raise ValueError('Unsupported academic routing option.')
    identity = resolve_identity(user_id)
    is_course = entity.startswith('course:')
    course_ids = database.select_courses(identity, entity if is_course else '')
    explicit_user = entity not in {'', 'general'} and not is_course
    target = database.authorized_target(identity, entity) if explicit_user else None
    result = {'intent': intent, 'entity': entity, 'records': [], 'summary': {}, 'source': database.SOURCE}
    scope_label = entity.removeprefix('course:') if is_course else ('your Moodle courses' if identity.role != 'admin' else 'the Moodle database')

    if intent == 'student_count':
        if identity.role == 'unknown':
            raise PermissionError('This account has no student or staff role in the Moodle export.')
        count = database.student_count(identity, course_ids if is_course or identity.role == 'faculty' else None)
        summary = {'count': count, 'course': 'your own account' if identity.role == 'student' else scope_label}
    elif intent == 'course_enrollment':
        if identity.role in {'student', 'unknown'} or target or enrollment_view == 'courses':
            person = target or database.authorized_target(identity)
            ids = database.target_course_ids(identity, person)
            if is_course:
                ids = list(set(ids) & set(course_ids))
            if identity.role == 'faculty' and not target:
                ids = course_ids
            courses = database.courses_by_ids(ids)
            summary = {'student_name': person['name'], 'enrolled_courses': courses,
                       'count': len(courses), 'course': scope_label}
        else:
            all_students = identity.role == 'admin' and not is_course
            people = database.list_students(course_ids, all_students=all_students)
            summary = {'course': scope_label, 'students': people,
                       'count': database.student_count(identity, None if all_students else course_ids)}
            result['records'] = people
    elif intent == 'faculty_list':
        assignments = database.faculty_courses(course_ids)
        faculty = list(dict.fromkeys(person['name'] for person in assignments))
        summary = {'course': scope_label, 'faculty': faculty,
                   'course_assignments': assignments, 'count': len(faculty)}
    elif intent == 'student_profile':
        person = target or database.authorized_target(identity)
        summary = database.profile(identity, person)
        result['records'] = [summary]
    elif intent == 'grades_average':
        if grade_metric in {'cgpa', 'sgpa'}:
            summary = {'available': False, 'message': 'CGPA/SGPA is not stored in this Moodle export. Recorded course grades are available; a college credit and grade-point policy is needed to calculate GPA.'}
        else:
            person = target or (database.authorized_target(identity) if identity.role not in {'faculty', 'admin'} else None)
            ids = database.target_course_ids(identity, person) if person else course_ids
            if is_course:
                ids = list(set(ids) & set(course_ids))
            summary = database.grade_summary(ids, person['id'] if person else None)
            summary['course'] = scope_label
    elif intent == 'attendance_report':
        person = target or (database.authorized_target(identity) if identity.role not in {'faculty', 'admin'} else None)
        ids = database.target_course_ids(identity, person) if person else course_ids
        if is_course:
            ids = list(set(ids) & set(course_ids))
        summary = database.attendance_summary(ids, person['id'] if person else None)
        summary['course'] = scope_label
        if person:
            summary['student_name'] = person['name']
    elif intent == 'mentor_lookup':
        if target or identity.role in {'student', 'unknown'}:
            person = target or database.authorized_target(identity)
            summary = {'name': person['name'], 'mentor': database.mentor_for(person['id'])}
        else:
            summary = {'available': False, 'message': 'The Moodle dump has no mentor relationships. Explicit assignments can be saved through the mentor form in MySQL.'}
    elif intent == 'class_teacher_info':
        summary = {'available': False, 'message': 'Class teacher assignments are not included in this Moodle export. Course instructors are available through the faculty list.'}
    elif intent == 'backlog_report':
        summary = {'available': False, 'message': 'Backlog status is not included in this Moodle export. Course grades alone do not establish university backlogs.'}
    elif intent == 'contact_lookup':
        person = target or database.authorized_target(identity)
        summary = {'name': person['name'], 'student_contact': {'email': person['email'], 'phone': person['phone']}}
    else:
        summary = {'message': 'The Moodle MySQL database is connected.'}
    summary['source'] = database.SOURCE
    result['summary'] = summary
    return result


def assign_mentor(*, actor_user_id, student_id, mentor_name, mentor_email='', mentor_phone='', **_):
    return database.assign_mentor(resolve_identity(actor_user_id), student_id, mentor_name, mentor_email, mentor_phone)
