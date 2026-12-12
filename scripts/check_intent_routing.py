"""Opt-in live semantic routing check with synthetic questions only, no MySQL."""
import asyncio
import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from classifier import classify_query

CASES = [
    ('How many students are there?', {'intent': 'student_count'}),
    ('What subjects am I studying?', {'intent': 'course_enrollment', 'enrollment_view': 'courses'}),
    ('List the learners enrolled in Machine Learning', {'intent': 'course_enrollment', 'enrollment_view': 'students', 'entity': 'course:Machine Learning'}),
    ('Who teaches my courses?', {'intent': 'faculty_list'}),
    ('Show my student details', {'intent': 'student_profile'}),
    ('How did I perform in my exams?', {'intent': 'grades_average'}),
    ('What is my cumulative GPA?', {'intent': 'grades_average', 'grade_metric': 'cgpa'}),
    ('What is my semester GPA?', {'intent': 'grades_average', 'grade_metric': 'sgpa'}),
    ('give me my attendence', {'intent': 'attendance_report'}),
    ('what is my attandance?', {'intent': 'attendance_report'}),
    ('How often have I been showing up to class?', {'intent': 'attendance_report'}),
    ('Show my attendence for Machine Learning', {'intent': 'attendance_report', 'entity': 'course:Machine Learning'}),
    ('Who has been assigned to guide me as my mentor?', {'intent': 'mentor_lookup'}),
    ('Who is my homeroom teacher?', {'intent': 'class_teacher_info'}),
    ('Which subjects do I still need to clear?', {'intent': 'backlog_report'}),
    ('What email address is on my account?', {'intent': 'contact_lookup'}),
    ('Show grades for username demo.student@example.test', {'intent': 'grades_average', 'entity': 'demo.student@example.test'}),
    ('What is attendance?', {'intent': 'general'}),
    ('Explain CGPA', {'intent': 'general'}),
    ('give me a presentation about neural networks', {'intent': 'general'}),
]


async def main(offset=0, interval=12):
    failed = 0
    cases = CASES[offset:]
    for index, (question, expected) in enumerate(cases):
        if index:
            await asyncio.sleep(interval)
        try:
            actual = await classify_query(question)
        except RuntimeError as exc:
            print('Provider check failed:', str(exc), flush=True)
            return 1
        passed = all(actual[field] == value for field, value in expected.items())
        failed += not passed
        print(('PASS' if passed else 'FAIL') + ': ' + question, flush=True)
        if not passed:
            print('  Expected:', expected, 'Actual:', {field: actual[field] for field in expected}, flush=True)
    print(f'{len(cases) - failed}/{len(cases)} synthetic routing checks passed.', flush=True)
    return int(bool(failed))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--offset', type=int, default=0, help='Skip cases already checked in a previous run.')
    parser.add_argument('--interval', type=float, default=12, help='Seconds between requests to respect provider rate limits.')
    args = parser.parse_args()
    if not 0 <= args.offset < len(CASES) or args.interval < 0:
        parser.error('offset must select a case and interval must be nonnegative.')
    sys.exit(asyncio.run(main(args.offset, args.interval)))
