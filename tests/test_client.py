import asyncio
import gc
import warnings
from unittest.mock import Mock

import pytest

from cpgqls_client import CPGQLSClient


class MockCPGQLTransportConnection:
    def __init__(self, first_recv_msg, second_recv_msg):
        self._num_recv_msgs = 0
        self._first_recv_msg = first_recv_msg
        self._second_recv_msg = second_recv_msg

    def __await__(self):
        return self
        yield None # pylint: disable=unreachable

    async def recv(self):
        await asyncio.sleep(0)

        lock = asyncio.Lock()
        async with lock:
            msg = None
            if self._num_recv_msgs == 0:
                msg = self._first_recv_msg
            elif self._num_recv_msgs == 1:
                msg = self._second_recv_msg
            self._num_recv_msgs += 1
        return msg

    async def __aenter__(self):
        return await self

    async def __aexit__(self, exc_type, exc, transport):
        pass


class MockCPGQLSTransport:
    def __init__(self, conn, get_response, post_response):
        self._conn = conn
        self._get_response = get_response
        self._post_response = post_response

    def connect(self, *args, **kwargs):
        return self._conn

    def post(self, *args, **kwargs):
        return self._post_response

    def get(self, *args, **kwargs):
        return self._get_response


class ReturnParamsMockCPGQLSTransport:
    def __init__(self, conn):
        self._conn = conn
        self._last_post_response = None
        self._last_get_response = None

    def connect(self, *args, **kwargs):
        return self._conn

    def post(self, *args, **kwargs):
        other_params = {'json.return_value': {'uuid': 'one'}}
        self._last_post_response = Mock(status_code=200, kwargs=kwargs, **other_params)
        return self._last_post_response

    def get(self, *args, **kwargs):
        other_params = {'json.return_value': {'success': True}}
        self._last_get_response = Mock(status_code=200, kwargs=kwargs, **other_params)
        return self._last_get_response

    def last_get_response(self):
        return self._last_get_response

    def last_post_response(self):
        return self._last_post_response


def test_basic_execution():
    event_loop = asyncio.new_event_loop()
    conn = MockCPGQLTransportConnection("connected", "received")
    get_args = {'json.return_value':  {'uuid': 'one'}}
    get_response_mock = Mock(status_code=200, **get_args)
    post_args = {'json.return_value':  {'uuid': 'one'}}
    post_response_mock = Mock(status_code=200, **post_args)
    transport = MockCPGQLSTransport(conn, get_response_mock, post_response_mock)
    endpoint = "localhost:8080"
    client = CPGQLSClient(endpoint, event_loop=event_loop, transport=transport)
    result = client.execute("val a = 1")
    assert result == post_response_mock.json()


def test_get_response_not_200():
    event_loop = asyncio.new_event_loop()
    conn = MockCPGQLTransportConnection("connected", "received")
    get_args = {'json.return_value':  {'uuid': 'one'}}
    get_response_mock = Mock(status_code=400, **get_args)
    post_args = {'json.return_value':  {'uuid': 'one'}}
    post_response_mock = Mock(status_code=200, **post_args)
    transport = MockCPGQLSTransport(conn, get_response_mock, post_response_mock)
    endpoint = "localhost:8080"
    client = CPGQLSClient(endpoint, event_loop=event_loop, transport=transport)
    with pytest.raises(Exception):
        client.execute("val a = 1")


def test_basic_auth():
    event_loop = asyncio.new_event_loop()
    conn = MockCPGQLTransportConnection("connected", "received")
    transport = ReturnParamsMockCPGQLSTransport(conn)
    endpoint = "localhost:8080"
    auth_username = "username"
    auth_password = "password"
    client = CPGQLSClient(endpoint,
                          event_loop=event_loop,
                          transport=transport,
                          auth_credentials=(auth_username, auth_password))
    client.execute("val a = 1")

    # transport functions are called
    get_res = transport.last_get_response()
    post_res = transport.last_post_response()
    assert get_res is not None
    assert post_res is not None

    # correct auth args are set
    assert get_res.kwargs is not None
    assert post_res.kwargs is not None

    assert get_res.kwargs['auth'] is not None
    assert post_res.kwargs['auth'] is not None


    assert get_res.kwargs['auth'][0] is not None
    assert get_res.kwargs['auth'][1] is not None
    assert get_res.kwargs['auth'][0] is auth_username
    assert get_res.kwargs['auth'][1] is auth_password

    assert post_res.kwargs['auth'][0] is not None
    assert post_res.kwargs['auth'][1] is not None
    assert post_res.kwargs['auth'][0] is auth_username
    assert post_res.kwargs['auth'][1] is auth_password


@pytest.fixture(autouse=True)
def no_token_in_environment(monkeypatch):
    monkeypatch.delenv(CPGQLSClient.AUTH_TOKEN_ENV_VAR, raising=False)


def execute_with_recorded_requests(**client_kwargs):
    conn = MockCPGQLTransportConnection("connected", "received")
    transport = ReturnParamsMockCPGQLSTransport(conn)
    client = CPGQLSClient("localhost:8080", event_loop=asyncio.new_event_loop(), transport=transport, **client_kwargs)
    client.execute("val a = 1")
    return transport.last_post_response().kwargs, transport.last_get_response().kwargs


def execute_with_responses(post_response, get_response):
    conn = MockCPGQLTransportConnection("connected", "received")
    transport = MockCPGQLSTransport(conn, get_response, post_response)
    client = CPGQLSClient("localhost:8080", event_loop=asyncio.new_event_loop(), transport=transport)
    return client.execute("val a = 1")


def test_auth_token_is_sent_as_bearer_header():
    post_kwargs, get_kwargs = execute_with_recorded_requests(auth_token="secret-token")
    for kwargs in (post_kwargs, get_kwargs):
        assert kwargs['headers'] == {'Authorization': 'Bearer secret-token'}
        assert kwargs['auth'] is None


def test_auth_token_is_read_from_environment(monkeypatch):
    monkeypatch.setenv(CPGQLSClient.AUTH_TOKEN_ENV_VAR, "token-from-env\n")
    post_kwargs, get_kwargs = execute_with_recorded_requests()
    assert post_kwargs['headers'] == {'Authorization': 'Bearer token-from-env'}
    assert get_kwargs['headers'] == {'Authorization': 'Bearer token-from-env'}


def test_explicit_credentials_take_precedence_over_environment(monkeypatch):
    monkeypatch.setenv(CPGQLSClient.AUTH_TOKEN_ENV_VAR, "token-from-env")
    post_kwargs, _ = execute_with_recorded_requests(auth_credentials=("joern", "secret"))
    assert post_kwargs['auth'] == ("joern", "secret")
    assert 'headers' not in post_kwargs


def test_no_credentials_sends_no_auth():
    post_kwargs, _ = execute_with_recorded_requests()
    assert post_kwargs['auth'] is None
    assert 'headers' not in post_kwargs


def test_auth_token_and_credentials_are_exclusive():
    with pytest.raises(ValueError):
        CPGQLSClient("localhost:8080", event_loop=asyncio.new_event_loop(),
                     auth_credentials=("joern", "secret"), auth_token="secret")


def test_post_unauthorized_raises_authentication_error():
    post_response = Mock(status_code=401, **{'json.return_value': {'success': False, 'err': 'authentication required'}})
    with pytest.raises(Exception, match="Authentication failed.*authentication required"):
        execute_with_responses(post_response, Mock(status_code=200))


def test_get_unauthorized_raises_authentication_error():
    post_response = Mock(status_code=200, **{'json.return_value': {'uuid': 'one'}})
    get_response = Mock(status_code=401, **{'json.return_value': {}})
    with pytest.raises(Exception, match="Authentication failed"):
        execute_with_responses(post_response, get_response)


def test_refused_request_reports_server_reason():
    reason = "Host 'evil.example' is not allowed."
    post_response = Mock(status_code=403, **{'json.return_value': {'success': False, 'err': reason}})
    with pytest.raises(Exception, match=r"HTTP 403\): Host 'evil\.example' is not allowed\."):
        execute_with_responses(post_response, Mock(status_code=200))


def test_refused_request_without_json_body():
    post_response = Mock(status_code=502, **{'json.side_effect': ValueError("no json")})
    with pytest.raises(Exception, match=r"HTTP 502\)$"):
        execute_with_responses(post_response, Mock(status_code=200))


@pytest.mark.parametrize("endpoint, expected", [
    ("localhost:8080", ("ws://localhost:8080/connect", "http://localhost:8080/query", "http://localhost:8080/result/one")),
    ("http://localhost:8080/", ("ws://localhost:8080/connect", "http://localhost:8080/query", "http://localhost:8080/result/one")),
    ("https://joern.example.com", ("wss://joern.example.com/connect", "https://joern.example.com/query", "https://joern.example.com/result/one")),
])
def test_endpoints(endpoint, expected):
    client = CPGQLSClient(endpoint, event_loop=asyncio.new_event_loop())
    assert (client.connect_endpoint(), client.post_query_endpoint(), client.get_result_endpoint("one")) == expected


def test_execute_without_event_loop_leaves_no_loop_open(monkeypatch):
    created = []
    new_event_loop = asyncio.events.new_event_loop

    def recording_new_event_loop():
        loop = new_event_loop()
        created.append(loop)
        return loop

    monkeypatch.setattr(asyncio.events, "new_event_loop", recording_new_event_loop)
    conn = MockCPGQLTransportConnection("connected", "received")
    client = CPGQLSClient("localhost:8080", transport=ReturnParamsMockCPGQLSTransport(conn))
    assert client.execute("val a = 1") == {'success': True}
    gc.collect()
    assert created and all(loop.is_closed() for loop in created)


def test_creating_a_client_does_not_create_an_event_loop(monkeypatch):
    def fail():
        raise AssertionError("unexpected event loop")

    monkeypatch.setattr(asyncio.events, "new_event_loop", fail)
    CPGQLSClient("localhost:8080")


class OldSignatureTransport:
    """A custom transport written before `headers` existed."""

    def __init__(self, conn):
        self._conn = conn

    def connect(self, *args, **kwargs):
        return self._conn

    def post(self, uri, json, auth):
        return Mock(status_code=200, **{'json.return_value': {'uuid': 'one'}})

    def get(self, uri, auth):
        return Mock(status_code=200, **{'json.return_value': {'success': True}})


def test_custom_transport_with_old_signature_works_without_token():
    conn = MockCPGQLTransportConnection("connected", "received")
    client = CPGQLSClient("localhost:8080", event_loop=asyncio.new_event_loop(),
                          transport=OldSignatureTransport(conn), auth_credentials=("joern", "secret"))
    assert client.execute("val a = 1") == {'success': True}


def test_rejected_credentials_are_reported_as_rejected():
    post_response = Mock(status_code=401, **{'json.return_value': {'success': False, 'err': 'Unauthorized'}})
    conn = MockCPGQLTransportConnection("connected", "received")
    transport = MockCPGQLSTransport(conn, Mock(status_code=200), post_response)
    client = CPGQLSClient("localhost:8080", event_loop=asyncio.new_event_loop(), transport=transport,
                          auth_token="wrong")
    with pytest.raises(Exception, match="rejected the credentials: Unauthorized") as error:
        client.execute("val a = 1")
    assert "no credentials given" not in str(error.value)


def test_missing_credentials_are_reported_as_missing():
    post_response = Mock(status_code=401, **{'json.return_value': {'success': False, 'err': 'Unauthorized'}})
    with pytest.raises(Exception, match="no credentials given.*JOERN_SERVER_AUTH_TOKEN"):
        execute_with_responses(post_response, Mock(status_code=200))


@pytest.mark.parametrize("token", ["abc\ndef", "abc\x00def", "abc\tdef", "abc\rdef"])
def test_auth_token_with_control_characters_is_refused(token):
    with pytest.raises(ValueError, match="control characters"):
        CPGQLSClient("localhost:8080", event_loop=asyncio.new_event_loop(), auth_token=token)


def test_environment_token_with_control_characters_is_refused(monkeypatch):
    monkeypatch.setenv(CPGQLSClient.AUTH_TOKEN_ENV_VAR, "abc\ndef")
    with pytest.raises(ValueError, match="control characters"):
        CPGQLSClient("localhost:8080", event_loop=asyncio.new_event_loop())


@pytest.mark.parametrize("endpoint", [
    "joern.example.com:8080",
    "http://10.0.0.5:8080",
    "http://joern.example.com",
])
def test_credentials_over_plain_http_to_remote_host_warn(endpoint):
    with pytest.warns(UserWarning, match="plain http://"):
        CPGQLSClient(endpoint, event_loop=asyncio.new_event_loop(), auth_token="secret")
    with pytest.warns(UserWarning, match="plain http://"):
        CPGQLSClient(endpoint, event_loop=asyncio.new_event_loop(), auth_credentials=("joern", "secret"))


@pytest.mark.parametrize("endpoint, credentials", [
    ("localhost:8080", {"auth_token": "secret"}),
    ("127.0.0.1:8080", {"auth_token": "secret"}),
    ("http://[::1]:8080", {"auth_token": "secret"}),
    ("https://joern.example.com", {"auth_token": "secret"}),
    ("joern.example.com:8080", {}),
])
def test_no_warning_for_local_hosts_https_or_without_credentials(endpoint, credentials):
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        CPGQLSClient(endpoint, event_loop=asyncio.new_event_loop(), **credentials)
