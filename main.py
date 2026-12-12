"""FastAPI Moodle AI Assistant backed exclusively by MySQL."""
from __future__ import annotations
import json
import logging
import os
import secrets
import time
from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Literal

import pymysql
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from db import test_connection
from auth import authenticate, auth_mode
from rbac import resolve_identity
from agentic_workflow import run_agentic_workflow
from classifier import classify_query
from data_retriever import get_user_context, assign_mentor
from mcp_mysql_server import list_tools, call_tool
from response_formatter import create_excel, create_pdf, create_word, create_text_file, format_text_response

BASE_DIR = Path(__file__).resolve().parent
logger = logging.getLogger('moodle-ai')
app = FastAPI(title='Moodle AI Assistant — MySQL', version='5.0.0-mysql')
app.mount('/static', StaticFiles(directory=BASE_DIR / 'static'), name='static')
_sessions = {}
_chat_history = defaultdict(list)
SESSION_SECONDS = 8 * 60 * 60
COOKIE_NAME = 'moodle_ai_session'


class DecimalEncoder(json.JSONEncoder):
    def default(self, obj):
        if isinstance(obj, Decimal):
            return float(obj)
        if isinstance(obj, (datetime, date)):
            return obj.isoformat()
        return super().default(obj)


def json_response(value, **kwargs):
    return JSONResponse(json.loads(json.dumps(value, cls=DecimalEncoder)), **kwargs)


@app.exception_handler(pymysql.MySQLError)
async def database_error(request, exc):
    logger.error('MySQL request failed (error code %s)', exc.args[0] if exc.args else 'unknown')
    return JSONResponse(status_code=503, content={'detail': 'Moodle MySQL is unavailable or not initialized. Run the database setup and check the DB settings in .env.'})


@app.exception_handler(PermissionError)
async def forbidden(request, exc):
    return JSONResponse(status_code=403, content={'detail': str(exc)})


@app.exception_handler(ValueError)
async def invalid_request(request, exc):
    return JSONResponse(status_code=400, content={'detail': str(exc)})


def current_identity(request: Request):
    token = request.cookies.get(COOKIE_NAME)
    session = _sessions.get(token)
    if not session or session['expires'] <= time.time():
        if token:
            _sessions.pop(token, None)
        raise HTTPException(401, 'Sign in to a Moodle account first.')
    return resolve_identity(session['username'])


def require_same_user(requested, identity):
    if requested and requested.strip().lower() != identity.username.lower():
        raise HTTPException(403, 'The requested user must match the signed-in Moodle account.')


class LoginRequest(BaseModel):
    user_id: str = Field(min_length=1, max_length=255)
    password: str = Field(default='', max_length=1024)


class AskRequest(BaseModel):
    user_id: str = ''
    query: str = Field(min_length=1, max_length=4000)
    format: Literal['text', 'txt', 'pdf', 'excel', 'word'] = 'text'


class ClearHistoryRequest(BaseModel):
    user_id: str = ''


class MentorAssignmentRequest(BaseModel):
    actor_user_id: str = ''
    student_id: str = Field(min_length=1, max_length=255)
    mentor_name: str = Field(min_length=1, max_length=255)
    mentor_email: str = Field(default='', max_length=255)
    mentor_phone: str = Field(default='', max_length=100)


class McpCallRequest(BaseModel):
    name: str
    arguments: dict = Field(default_factory=dict)


@app.get('/')
def home():
    return FileResponse(BASE_DIR / 'static' / 'index.html')


@app.get('/health')
def health():
    return {'status': 'ok', 'version': '5.0.0-mysql', 'database': 'moodle_mysql', 'counts': test_connection()}


@app.get('/auth/config')
def auth_config():
    mode = auth_mode()
    return {'mode': mode, 'password_required': mode == 'moodle'}


@app.post('/login')
def login(payload: LoginRequest, response: Response):
    username = authenticate(payload.user_id, payload.password)
    if not username:
        raise HTTPException(401, 'Invalid Moodle account or password. This export may omit password hashes; demo mode must be explicitly enabled for a local snapshot.')
    identity = resolve_identity(username)
    context = get_user_context(user_id=username)
    now = time.time()
    for key, session in list(_sessions.items()):
        if session['expires'] <= now:
            _sessions.pop(key, None)
    token = secrets.token_urlsafe(32)
    _sessions[token] = {'username': username, 'expires': now + SESSION_SECONDS}
    response.set_cookie(COOKIE_NAME, token, httponly=True, samesite='lax', max_age=SESSION_SECONDS,
                        secure=os.getenv('COOKIE_SECURE', 'false').lower() == 'true')
    return json.loads(json.dumps({'message': 'Login successful', 'role': identity.role,
                                 'user_id': username, 'user_context': context}, cls=DecimalEncoder))


@app.post('/logout')
def logout(request: Request, response: Response):
    _sessions.pop(request.cookies.get(COOKIE_NAME), None)
    response.delete_cookie(COOKIE_NAME)
    return {'message': 'Signed out.'}


@app.get('/user-context/{user_id}')
def user_context(user_id: str, identity=Depends(current_identity)):
    require_same_user(user_id, identity)
    return json_response(get_user_context(user_id=identity.username))


@app.post('/chat/clear')
def clear_history(payload: ClearHistoryRequest, identity=Depends(current_identity)):
    require_same_user(payload.user_id, identity)
    _chat_history.pop(identity.username, None)
    return {'message': 'History cleared.'}


@app.get('/mcp/tools')
def mcp_tools(identity=Depends(current_identity)):
    return {'tools': list_tools()}


@app.post('/mcp/call')
def mcp_call(payload: McpCallRequest, identity=Depends(current_identity)):
    arguments = dict(payload.arguments)
    require_same_user(arguments.get('user_id', ''), identity)
    arguments['user_id'] = identity.username
    arguments.pop('role', None)
    return json_response({'result': call_tool(payload.name, arguments)})


@app.post('/mentor/assign')
def mentor_assignment(payload: MentorAssignmentRequest, identity=Depends(current_identity)):
    require_same_user(payload.actor_user_id, identity)
    return json_response(assign_mentor(actor_user_id=identity.username, student_id=payload.student_id,
        mentor_name=payload.mentor_name, mentor_email=payload.mentor_email, mentor_phone=payload.mentor_phone))


def _cleanup(path):
    Path(path).unlink(missing_ok=True)


@app.post('/ask')
async def ask(payload: AskRequest, identity=Depends(current_identity)):
    require_same_user(payload.user_id, identity)
    try:
        result = await run_agentic_workflow(user_id=identity.username, query=payload.query,
                                            classify_query=classify_query)
    except RuntimeError as exc:
        raise HTTPException(503, str(exc)) from exc
    history = _chat_history[identity.username]
    history.extend([{'role': 'user', 'content': payload.query}, {'role': 'assistant', 'content': result.answer[:1200]}])
    _chat_history[identity.username] = history[-12:]
    if payload.format == 'text':
        return json_response({'answer': format_text_response(result.answer), 'role': result.role,
                              'classification': result.classification, 'user_context': result.user_context, 'trace': result.trace})
    creators = {'txt': (create_text_file, 'text/plain', 'txt'), 'pdf': (create_pdf, 'application/pdf', 'pdf'),
                'excel': (create_excel, 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', 'xlsx'),
                'word': (create_word, 'application/vnd.openxmlformats-officedocument.wordprocessingml.document', 'docx')}
    creator, media, ext = creators[payload.format]
    path = creator(result.answer)
    return FileResponse(path, media_type=media, filename='moodle_ai_response.' + ext, background=BackgroundTask(_cleanup, path))
