"""Named application tools backed exclusively by Moodle MySQL."""
from data_retriever import get_user_context, retrieve_data
from query_logic import INTENTS

TOOLS = [
    {'name': 'get_user_context', 'description': 'Load the authenticated Moodle account and scoped course overview from MySQL.',
     'input_schema': {'type': 'object', 'properties': {'user_id': {'type': 'string'}}, 'required': ['user_id']}},
    {'name': 'retrieve_data', 'description': 'Retrieve course-scoped Moodle grades, attendance, profiles and enrolments from MySQL.',
     'input_schema': {'type': 'object', 'properties': {'intent': {'type': 'string', 'enum': list(INTENTS)}, 'entity': {'type': 'string'},
        'user_id': {'type': 'string'}, 'query': {'type': 'string'},
        'enrollment_view': {'type': 'string', 'enum': ['auto', 'courses', 'students']},
        'grade_metric': {'type': 'string', 'enum': ['course_grade', 'cgpa', 'sgpa']}}, 'required': ['intent', 'user_id']}},
]


def list_tools():
    return TOOLS


def call_tool(name, arguments):
    if name == 'get_user_context':
        return get_user_context(user_id=arguments.get('user_id', ''))
    if name == 'retrieve_data':
        return retrieve_data(intent=arguments.get('intent', 'general'), entity=arguments.get('entity', 'general'),
                             user_id=arguments.get('user_id', ''), query=arguments.get('query', ''),
                             enrollment_view=arguments.get('enrollment_view', 'auto'),
                             grade_metric=arguments.get('grade_metric', 'course_grade'))
    raise ValueError('Unknown tool: ' + name)
