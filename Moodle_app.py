"""Optional Streamlit client for the same authenticated MySQL-backed API."""
import os
import requests
import streamlit as st

BASE_URL = os.getenv('BACKEND_URL', 'http://127.0.0.1:8000')
st.set_page_config(page_title='Moodle AI — MySQL', page_icon='🎓', layout='wide')
st.title('Moodle AI Assistant')
if 'api' not in st.session_state:
    st.session_state.api = requests.Session()
api = st.session_state.api


def checked(response):
    if not response.ok:
        raise RuntimeError(response.json().get('detail', f'HTTP {response.status_code}'))
    return response


try:
    config = checked(api.get(BASE_URL + '/auth/config', timeout=10)).json()
except (requests.RequestException, RuntimeError) as exc:
    st.error(str(exc))
    st.stop()

if 'username' not in st.session_state:
    if config['mode'] == 'demo':
        st.info('Local snapshot demo: select an imported Moodle account. Passwords are not checked.')
    with st.form('login'):
        username = st.text_input('Moodle username or ID')
        password = st.text_input('Moodle password', type='password') if config['password_required'] else ''
        submitted = st.form_submit_button('Sign in')
    if submitted:
        try:
            data = checked(api.post(BASE_URL + '/login', json={'user_id': username, 'password': password}, timeout=60)).json()
            st.session_state.username = data['user_id']
            st.rerun()
        except (requests.RequestException, RuntimeError) as exc:
            st.error(str(exc))
    st.stop()

username = st.session_state.username
if st.sidebar.button('Sign out'):
    api.post(BASE_URL + '/logout', timeout=10)
    del st.session_state.username
    st.rerun()
try:
    context = checked(api.get(BASE_URL + '/user-context/' + requests.utils.quote(username, safe=''), timeout=60)).json()
except (requests.RequestException, RuntimeError) as exc:
    st.error(str(exc))
    st.stop()
profile = context['profile']
st.sidebar.write(f"Signed in as {profile['name']} ({context['role']})")
st.sidebar.write('Moodle username: ' + username)
for label, value in [('Average course grade (%)', profile.get('average_course_grade_percent')),
                     ('Attendance (%)', profile.get('avg_attendance', profile.get('attendance_percent')))]:
    st.sidebar.metric(label, 'Unavailable' if value is None else value)
st.sidebar.caption('CGPA and university backlog status are not included in this export.')
with st.expander('Moodle profile and courses'):
    st.write({'name': profile['name'], 'email': profile['email'], 'department': profile['department']})
    st.dataframe(profile.get('course_details') or profile.get('enrolled_courses', []))
with st.form('query'):
    question = st.text_area('Ask about your Moodle records or an academic concept')
    output = st.selectbox('Response format', ['text', 'txt', 'pdf', 'excel', 'word'])
    submitted = st.form_submit_button('Ask')
if submitted and question.strip():
    try:
        response = checked(api.post(BASE_URL + '/ask', json={'user_id': username, 'query': question, 'format': output}, timeout=120))
        if output == 'text':
            st.markdown(response.json()['answer'])
        else:
            extension = {'excel': 'xlsx', 'word': 'docx'}.get(output, output)
            st.download_button('Download response', response.content, 'moodle_ai_response.' + extension)
    except (requests.RequestException, RuntimeError) as exc:
        st.error(str(exc))
if context['permissions']['can_assign_mentor']:
    with st.expander('Store mentor assignment'):
        with st.form('mentor'):
            student_id = st.text_input('Student Moodle username or ID')
            mentor_name = st.text_input('Mentor name')
            mentor_email = st.text_input('Mentor email')
            mentor_phone = st.text_input('Mentor phone')
            submitted = st.form_submit_button('Save in MySQL')
        if submitted:
            try:
                result = checked(api.post(BASE_URL + '/mentor/assign', json={'actor_user_id': username,
                    'student_id': student_id, 'mentor_name': mentor_name, 'mentor_email': mentor_email,
                    'mentor_phone': mentor_phone}, timeout=30)).json()
                st.success(result['message'])
            except (requests.RequestException, RuntimeError) as exc:
                st.error(str(exc))
