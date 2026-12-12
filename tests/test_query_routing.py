"""One-call transport, schema validation and preservation of LLM decisions."""
import asyncio
import json

import pytest

from classifier import classify_query, ROUTING_PROMPT
from agentic_workflow import _structured_answer
from intent_agent import run_intent_agent
from query_logic import INTENTS, RoutingDecision, parse_classification


def decision(**overrides):
    values = dict(intent='attendance_report', entity_type='none', entity='',
        enrollment_view='auto', grade_metric='course_grade', general_answer='')
    values.update(overrides)
    return json.dumps(values)


def test_schema_allows_exactly_existing_categories():
    assert set(INTENTS) == {'student_count', 'course_enrollment', 'faculty_list',
        'student_profile', 'grades_average', 'attendance_report', 'mentor_lookup',
        'class_teacher_info', 'backlog_report', 'contact_lookup', 'general'}
    schema = RoutingDecision.model_json_schema()
    assert schema['additionalProperties'] is False
    assert set(schema['required']) == set(schema['properties'])
    assert set(schema['properties']['intent']['enum']) == set(INTENTS)


@pytest.mark.parametrize('intent', INTENTS)
def test_one_structured_call_preserves_provider_intent(routing_provider, intent):
    provider = routing_provider(intent=intent)
    # Deliberately unrelated text proves there is no keyword override after the call.
    result, detail = asyncio.run(run_intent_agent('a presentation about attendance', classify_query))
    assert result['intent'] == intent
    assert result['routing_source'] == 'groq'
    assert intent in detail
    assert len(provider.calls) == 1
    assert provider.options[0]['max_retries'] == 0
    request = provider.calls[0]
    assert request['messages'] == [
        {'role': 'system', 'content': ROUTING_PROMPT},
        {'role': 'user', 'content': 'a presentation about attendance'}]
    assert request['response_format']['type'] == 'json_schema'
    assert request['response_format']['json_schema']['strict'] is True


@pytest.mark.parametrize('entity_type,entity,expected', [
    ('none', '', 'general'), ('course', 'Machine Learning', 'course:Machine Learning'),
    ('user', 'demo.student@example.test', 'demo.student@example.test'),
    ('user', '12345', '12345'),
])
def test_entity_conversion_without_guessing(entity_type, entity, expected):
    result = parse_classification(decision(entity_type=entity_type, entity=entity),
        'show attendance for ' + entity)
    assert result['entity'] == expected


@pytest.mark.parametrize('overrides', [
    {'intent': 'new_category'}, {'entity_type': 'admin'}, {'entity': 'unexpected'},
    {'entity_type': 'user', 'entity': 'invented-user'},
    {'entity_type': 'user', 'entity': 'general'},
    {'entity_type': 'user', 'entity': 'course:Machine Learning'},
    {'general_answer': 'Your attendance is 100%'},
    {'intent': 'general', 'general_answer': ''},
    {'intent': 'general', 'entity_type': 'course', 'entity': 'Machine Learning', 'general_answer': 'Definition'},
    {'grade_metric': 'gpa_guess'}, {'enrollment_view': 'all_admin_data'},
    {'role': 'admin'},
])
def test_unsafe_or_invalid_decisions_are_rejected(overrides):
    with pytest.raises(RuntimeError, match='invalid routing decision'):
        parse_classification(decision(**overrides), 'show general attendance for course:Machine Learning')


@pytest.mark.parametrize('content', ['not JSON', '{}', '[]', '{"intent": null}'])
def test_malformed_response_fails_once_without_keyword_fallback(routing_provider, content):
    provider = routing_provider(content=content)
    with pytest.raises(RuntimeError, match='invalid routing decision'):
        asyncio.run(classify_query('show my attendance'))
    assert len(provider.calls) == 1


def test_routing_metadata_is_preserved():
    route = parse_classification(decision(intent='grades_average', grade_metric='cgpa'), 'what is my cumulative GPA?')
    assert route['grade_metric'] == 'cgpa'
    route = parse_classification(decision(intent='course_enrollment', enrollment_view='courses'), 'what am I studying?')
    assert route['enrollment_view'] == 'courses'


def test_faculty_answer_keeps_each_instructor_with_their_course():
    answer = _structured_answer('which faculty takes which subject?', 'student', {
        'intent': 'faculty_list',
        'summary': {'course_assignments': [
            {'course': 'Algorithms', 'shortname': 'CS201', 'name': 'Dr Ada'},
            {'course': 'Networks', 'shortname': 'CS301', 'name': 'Dr Grace'},
            {'course': 'Algorithms', 'shortname': 'CS201', 'name': 'Dr Alan'},
        ]},
    })

    assert answer == ('Faculty by course:\n'
        'Algorithms (CS201): Dr Ada, Dr Alan\n'
        'Networks (CS301): Dr Grace')
