"""AI-provider regressions: usable model selection and clear failures."""
import time
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from groq import AuthenticationError, PermissionDeniedError, NotFoundError, RateLimitError, APIConnectionError, InternalServerError, BadRequestError

import main
import agentic_workflow


@pytest.fixture
def concept_client(monkeypatch):
    monkeypatch.setenv('GROQ_API_KEY', 'test-api-key')
    monkeypatch.setenv('GROQ_MODEL', 'openai/gpt-oss-20b')
    identity = SimpleNamespace(username='test-user', role='student')
    monkeypatch.setattr(main, 'resolve_identity', lambda username: identity)
    monkeypatch.setattr(agentic_workflow, 'get_user_context', lambda **kwargs: {'role': 'student', 'source': 'moodle_mysql', 'private_record': 'PRIVATE-MOODLE-RECORD'})
    token = 'test-concept-session'
    monkeypatch.setitem(main._sessions, token, {'username': identity.username, 'expires': time.time() + 60})
    monkeypatch.setitem(main._chat_history, identity.username, [{'role': 'assistant', 'content': 'PRIVATE-ACADEMIC-HISTORY'}])
    with TestClient(main.app) as client:
        client.cookies.set(main.COOKIE_NAME, token)
        yield client
    main._chat_history.pop(identity.username, None)


def provider_error(error_type, status):
    request = httpx.Request('POST', 'https://api.groq.com/openai/v1/chat/completions')
    response = httpx.Response(status, request=request)
    return error_type('Private provider details', response=response, body={'error': {'message': 'Private provider details'}})


def test_general_query_uses_one_call_without_private_context(concept_client, routing_provider, monkeypatch):
    provider = routing_provider()
    def no_record_query(**kwargs):
        raise AssertionError("General question must use the answer in the routing response.")
    monkeypatch.setattr(agentic_workflow, "route_data_agent", no_record_query)
    response = concept_client.post('/ask', json={'query': 'Explain neural networks'})
    assert response.status_code == 200
    assert response.json()['answer']
    assert len(provider.calls) == 1
    assert provider.calls[0]['model'] == 'openai/gpt-oss-20b'
    assert 'PRIVATE-' not in str(provider.calls[0]['messages'])
    assert provider.calls[0]['messages'][-1]['content'] == 'Explain neural networks'


@pytest.mark.parametrize('error_type,status,message', [
    (NotFoundError, 404, 'GROQ_MODEL'),
    (PermissionDeniedError, 403, 'unavailable'),
    (AuthenticationError, 401, 'API key'),
    (RateLimitError, 429, 'limit'),
    (InternalServerError, 500, 'HTTP 500'),
    (BadRequestError, 400, 'strict JSON schema'),
])
def test_provider_errors_are_actionable_json(concept_client, routing_provider, error_type, status, message):
    provider = routing_provider(error=provider_error(error_type, status))
    response = concept_client.post('/ask', json={'query': 'Explain neural networks'})
    assert response.status_code == 503
    assert message in response.json()['detail']
    assert 'Private provider details' not in response.text
    assert len(provider.calls) == 1


def test_network_failure_returns_clear_error(concept_client, routing_provider):
    error = APIConnectionError(request=httpx.Request('POST', 'https://api.groq.com'))
    provider = routing_provider(error=error)
    response = concept_client.post('/ask', json={'query': 'Explain neural networks'})
    assert response.status_code == 503
    assert 'could not be reached' in response.json()['detail']
    assert len(provider.calls) == 1


def test_missing_api_key_does_not_call_provider(concept_client, routing_provider, monkeypatch):
    provider = routing_provider()
    monkeypatch.setenv('GROQ_API_KEY', '')
    response = concept_client.post('/ask', json={'query': 'Explain neural networks'})
    assert response.status_code == 503
    assert 'GROQ_API_KEY' in response.json()['detail']
    assert not provider.calls


def test_empty_answer_returns_clear_error(concept_client, routing_provider):
    provider = routing_provider(content='')
    response = concept_client.post('/ask', json={'query': 'Explain neural networks'})
    assert response.status_code == 503
    assert 'empty answer' in response.json()['detail']
    assert len(provider.calls) == 1


def test_invalid_route_returns_503_without_using_mysql(concept_client, routing_provider, monkeypatch):
    provider = routing_provider(content='{"intent":"made_up"}')
    def no_record_query(**kwargs):
        raise AssertionError('Invalid routing must fail before a data tool runs.')
    monkeypatch.setattr(agentic_workflow, 'route_data_agent', no_record_query)
    response = concept_client.post('/ask', json={'query': 'show my attendance'})
    assert response.status_code == 503
    assert 'invalid routing decision' in response.json()['detail']
    assert len(provider.calls) == 1
