"""Allowed LLM routing decisions and validation; no keyword-based routing."""
from typing import Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, ValidationError

Intent = Literal[
    'student_count', 'course_enrollment', 'faculty_list', 'student_profile',
    'grades_average', 'attendance_report', 'mentor_lookup',
    'class_teacher_info', 'backlog_report', 'contact_lookup', 'general',
]
INTENTS = get_args(Intent)


class RoutingDecision(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)

    intent: Intent
    entity_type: Literal['none', 'user', 'course'] = Field(description='none unless the question explicitly contains an account identifier or a specific course name.')
    entity: str = Field(description='Exact user identifier or course reference copied from the question; empty for none.')
    enrollment_view: Literal['auto', 'courses', 'students'] = Field(description='courses or students for course_enrollment requests; auto for every other intent.')
    grade_metric: Literal['course_grade', 'cgpa', 'sgpa'] = Field(description='cgpa only for cumulative GPA; sgpa only for semester GPA. Always course_grade for every other request, including course lists and attendance. Never auto or none.')
    general_answer: str = Field(description='Answer only for general intent; empty for all academic record intents.')


def parse_classification(content, query):
    try:
        decision = RoutingDecision.model_validate_json(content)
        entity = decision.entity.strip()
        answer = decision.general_answer.strip()
        if decision.entity_type == 'none':
            if entity:
                raise ValueError('Unexpected entity.')
            entity = 'general'
        else:
            # An LLM may select a target, but may not invent identifiers.
            if not entity or len(entity) > 255 or entity.casefold() not in query.casefold():
                raise ValueError('Entity must occur in the question.')
            if decision.entity_type == 'course':
                entity = 'course:' + entity
            elif entity == 'general' or entity.startswith('course:'):
                raise ValueError('Reserved identifier.')
        if decision.intent == 'general':
            if not answer or len(answer) > 12000 or decision.entity_type != 'none':
                raise ValueError('Missing general answer or unexpected record target.')
        elif answer:
            raise ValueError('Academic answers must come from MySQL.')
    except (ValidationError, ValueError, TypeError) as exc:
        raise RuntimeError('The AI service returned an invalid routing decision. Please try again.') from exc
    return {
        'query_type': 'general_query' if decision.intent == 'general' else 'organizational_query',
        'intent': decision.intent, 'entity': entity, 'source': 'moodle_mysql',
        'routing_source': 'groq', 'enrollment_view': decision.enrollment_view,
        'grade_metric': decision.grade_metric, 'general_answer': answer,
    }
