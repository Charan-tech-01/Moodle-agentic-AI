"""Route each academic intent to the MySQL application tools."""
from dataclasses import dataclass
from mcp_mysql_server import call_tool


@dataclass
class DataAgentResult:
    agent: str
    action: str
    detail: str
    retrieved: dict


def route_data_agent(*, intent, entity, user_id, query='', enrollment_view='auto', grade_metric='course_grade'):
    return DataAgentResult(
        agent=intent.replace('_', '-') + '-data-agent', action='query_moodle_mysql',
        detail='Retrieved authorized Moodle data from MySQL.',
        retrieved=call_tool('retrieve_data', {'intent': intent, 'entity': entity, 'user_id': user_id,
            'query': query, 'enrollment_view': enrollment_view, 'grade_metric': grade_metric}),
    )
