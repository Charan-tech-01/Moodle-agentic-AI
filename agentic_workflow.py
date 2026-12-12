"""Academic workflow using Moodle identities and MySQL data tools."""
import asyncio
from dataclasses import dataclass
from data_agents import route_data_agent
from data_retriever import get_user_context
from intent_agent import run_intent_agent


@dataclass
class AgentResult:
    answer: str
    role: str
    classification: dict
    user_context: dict
    trace: list


def display(value, suffix=''):
    return 'Unavailable' if value is None else str(value) + suffix


def _structured_answer(query, role, payload):
    intent, summary = payload['intent'], payload['summary']
    if summary.get('available') is False:
        return summary['message']
    if intent == 'student_count':
        return f"There are {summary['count']} students in {summary['course']}."
    if intent == 'course_enrollment':
        if 'enrolled_courses' in summary:
            courses = summary['enrolled_courses']
            return f"{summary.get('student_name', 'You')} — {summary['count']} Moodle courses:\n" + ('\n'.join(f"{c['fullname']} ({c['shortname']})" for c in courses[:30]) or 'No course enrolments were found.')
        people = summary.get('students', [])
        return f"{summary['count']} students in {summary['course']}.\n" + '\n'.join(f"{p['name']} ({p['username']})" for p in people[:30])
    if intent == 'faculty_list':
        assignments = summary.get('course_assignments', [])
        if assignments:
            by_course = {}
            for assignment in assignments:
                course = f"{assignment['course']} ({assignment['shortname']})"
                by_course.setdefault(course, [])
                if assignment['name'] not in by_course[course]:
                    by_course[course].append(assignment['name'])
            return 'Faculty by course:\n' + '\n'.join(
                f"{course}: {', '.join(names)}" for course, names in by_course.items())
        scope = summary.get('course')
        if scope and scope not in {'your Moodle courses', 'the Moodle database'}:
            return f'No instructors are assigned to {scope} in Moodle.'
        return 'No teaching assignments were found in your Moodle course scope.'
    if intent == 'grades_average':
        rows = summary.get('course_averages', [])
        if not rows:
            return 'No visible, recorded course-total grades were found in your scope.'
        return f"Average recorded course grade: {display(summary.get('average_grade'), '%')} across {summary['grade_count']} course-grade records.\n" + '\n'.join(f"{r['course']} ({r['shortname']}): {r['avg_grade']}%" for r in rows[:20]) + '\nThis is a course-grade percentage, not CGPA.'
    if intent == 'attendance_report':
        if not summary['total_sessions']:
            return 'No recorded attendance marks were found in your Moodle course scope.'
        return (f"Attendance for {summary.get('student_name', summary['course'])}: {display(summary['attendance_percent'], '%')}.\n"
                f"Recorded marks: {summary['total_sessions']}; present: {summary['present']}; absent: {summary['absent']}; "
                f"late: {summary['late']}; excused: {summary['excused']}; other: {summary['other']}.\n"
                + summary['attendance_basis'])
    if intent == 'student_profile':
        courses = summary.get('course_details') or summary.get('enrolled_courses', [])
        result = (f"{summary['name']} ({summary['username']})\nDepartment: {summary.get('department') or 'Unavailable'}\n"
                  f"Average recorded course grade: {display(summary.get('average_course_grade_percent'), '%')}\n"
                  f"Attendance: {display(summary.get('avg_attendance', summary.get('attendance_percent')), '%')}\n"
                  f"Courses: {', '.join(c['shortname'] for c in courses) or 'No course assignments found'}\n"
                  f"Contact: {summary.get('email') or 'Unavailable'}, {summary.get('phone') or 'Unavailable'}\n"
                  'CGPA, semester, section and university backlog status are not included in this export.')
        if 'student_count' in summary:
            result += f"\nStudents in scope: {summary['student_count']}"
        if summary.get('mentor'):
            result += '\nMentor: ' + summary['mentor']['name']
        return result
    if intent == 'mentor_lookup':
        mentor = summary.get('mentor')
        return (f"Mentor for {summary['name']}: {mentor['name']}; {mentor['email']}; {mentor['phone']}."
                if mentor else f"No mentor assignment has been stored for {summary['name']}.")
    if intent == 'contact_lookup':
        contact = summary['student_contact']
        return f"Contact for {summary['name']}: {contact['email'] or 'Unavailable'}; {contact['phone'] or 'Unavailable'}."
    return summary.get('message', 'No matching academic data was found.')


async def run_agentic_workflow(*, user_id, query, classify_query):
    context = await asyncio.to_thread(get_user_context, user_id=user_id)
    print(f"User context for '{user_id}': {context}")
    print(f"classify query {classify_query}")
    classification, detail = await run_intent_agent(query, classify_query)
    general_answer = classification.pop('general_answer')
    trace = [{'agent': 'role-guard', 'action': 'resolve_moodle_identity', 'status': 'completed', 'detail': 'Resolved account and role from MySQL.'},
             {'agent': 'intent-agent', 'action': 'classify', 'status': 'completed', 'detail': detail}]
    if classification['intent'] == 'general':
        answer = general_answer
        trace.append({'agent': 'knowledge-agent', 'action': 'answer_concept', 'status': 'completed', 'detail': 'Answered in the same Groq call used for routing.'})
    else:

        print(f"Routing query '{query}' for user '{user_id}' with classification: {classification}")
        result = await asyncio.to_thread(route_data_agent, intent=classification['intent'],
                                         entity=classification['entity'], user_id=user_id,
                                         #------
                                         query=query,
                                         #--------
                                         enrollment_view=classification['enrollment_view'],
                                         grade_metric=classification['grade_metric'])
        print(f"Retrieved data from MySQL: {result.retrieved}")

        answer = _structured_answer(query, context['role'], result.retrieved)
        trace.append({'agent': result.agent, 'action': result.action, 'status': 'completed', 'detail': result.detail})
    return AgentResult(answer, context['role'], classification, context, trace)
