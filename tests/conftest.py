"""Offline Groq transport stub; integration tests never transmit Moodle data."""
import json
from types import SimpleNamespace

import pytest
import classifier


@pytest.fixture
def routing_provider(monkeypatch):
    monkeypatch.setenv('GROQ_API_KEY', 'test-api-key')
    monkeypatch.setenv('GROQ_MODEL', 'openai/gpt-oss-20b')

    def install(*, intent='general', entity_type='none', entity='',
                enrollment_view='auto', grade_metric='course_grade',
                general_answer=None, content=None, error=None):
        if general_answer is None:
            general_answer = 'A neural network learns patterns from examples.' if intent == 'general' else ''
        if content is None:
            content = json.dumps(dict(intent=intent, entity_type=entity_type, entity=entity,
                enrollment_view=enrollment_view, grade_metric=grade_metric, general_answer=general_answer))
        calls, options = [], []

        class Client:
            def __init__(self, **kwargs):
                options.append(kwargs)
                self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

            def __enter__(self):
                return self

            def __exit__(self, *args):
                pass

            def create(self, **kwargs):
                calls.append(kwargs)
                if error:
                    raise error
                return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])

        monkeypatch.setattr(classifier, 'Groq', Client)
        return SimpleNamespace(calls=calls, options=options)

    return install
