import asyncio
import os

import requests
import websockets


class CPGQLSTransport:

    def __init__(self):
        self._ws_conn = None

    def connect(self, endpoint):
        self._ws_conn = websockets.connect(endpoint, ping_interval=None)
        return self._ws_conn

    async def recv(self):
        await self._ws_conn.recv()

    def post(self, uri, **kwargs):
        return requests.post(uri, **kwargs)

    def get(self, uri, **kwargs):
        return requests.get(uri, **kwargs)


class CPGQLSClient:
    """Client for a CPGQL server, e.g. one started with `joern --server`.

    The server requires authentication by default. Pass the server's token as
    `auth_token` (sent as `Authorization: Bearer <token>`), or basic auth
    credentials as `auth_credentials=(username, password)`. If neither is given,
    the token is read from the `JOERN_SERVER_AUTH_TOKEN` environment variable.

    `server_endpoint` is `host:port`, optionally prefixed with `http://` or
    `https://`. Use `https://` for a server behind a TLS reverse proxy.
    """

    CPGQLS_MSG_CONNECTED = "connected"
    DEFAULT_TIMEOUT = 3600
    AUTH_TOKEN_ENV_VAR = "JOERN_SERVER_AUTH_TOKEN"

    def __init__(self, server_endpoint, event_loop=None, transport=None, auth_credentials=None, auth_token=None):
        if server_endpoint is None:
            raise ValueError("server_endpoint cannot be None")
        if not isinstance(server_endpoint, str):
            raise ValueError("server_endpoint parameter has to be a string")
        if auth_credentials is not None and auth_token is not None:
            raise ValueError("pass either auth_credentials or auth_token, not both")

        if auth_credentials is None and auth_token is None:
            auth_token = os.environ.get(self.AUTH_TOKEN_ENV_VAR)
        auth_token = auth_token.strip() if auth_token else None

        self._loop = self._default_event_loop() if not event_loop else event_loop
        self._transport = CPGQLSTransport() if not transport else transport
        self._http_scheme, self._ws_scheme, self._endpoint = self._split_scheme(server_endpoint)
        self._auth_creds = auth_credentials
        self._auth_headers = {"Authorization": "Bearer " + auth_token} if auth_token else {}

    def execute(self, query, timeout=DEFAULT_TIMEOUT):
        return self._loop.run_until_complete(self._send_query(query, timeout=timeout))

    async def _send_query(self, query, timeout=DEFAULT_TIMEOUT):
        endpoint = self.connect_endpoint()
        async with self._transport.connect(endpoint) as ws_conn:
            connected_msg = await ws_conn.recv()
            if connected_msg != self.CPGQLS_MSG_CONNECTED:
                exception_msg = """Received unexpected first message
                on websocket endpoint"""
                raise Exception(exception_msg)
            endpoint = self.post_query_endpoint()
            post_res = self._transport.post(
                endpoint, json={"query": query}, auth=self._auth_creds, headers=self._auth_headers
            )
            self._check_response(post_res, "post query to the HTTP endpoint of the server")
            await asyncio.wait_for(ws_conn.recv(), timeout=timeout)
            endpoint = self.get_result_endpoint(post_res.json()["uuid"])
            get_res = self._transport.get(endpoint, auth=self._auth_creds, headers=self._auth_headers)
            self._check_response(get_res, "retrieve query result via the HTTP endpoint of the server")
            return get_res.json()

    def connect_endpoint(self):
        return self._ws_scheme + "://" + self._endpoint + "/connect"

    def post_query_endpoint(self):
        return self._http_scheme + "://" + self._endpoint + "/query"

    def get_result_endpoint(self, uuid):
        return self._http_scheme + "://" + self._endpoint + "/result/" + uuid

    @staticmethod
    def _default_event_loop():
        # Python 3.14+ no longer creates an event loop implicitly.
        try:
            return asyncio.get_event_loop()
        except RuntimeError:
            return asyncio.new_event_loop()

    @staticmethod
    def _split_scheme(server_endpoint):
        endpoint = server_endpoint.strip().rstrip("/")
        for prefix, schemes in (("https://", ("https", "wss")), ("http://", ("http", "ws"))):
            if endpoint.lower().startswith(prefix):
                return schemes + (endpoint[len(prefix):],)
        return "http", "ws", endpoint

    @classmethod
    def _check_response(cls, response, action):
        if response.status_code == 200:
            return
        if response.status_code == 401:
            exception_msg = ("Authentication failed. Pass the server's token as auth_token, as basic auth password "
                             "via auth_credentials, or via the " + cls.AUTH_TOKEN_ENV_VAR + " environment variable")
        else:
            exception_msg = "Could not " + action + " (HTTP " + str(response.status_code) + ")"
        reason = cls._server_error_message(response)
        if reason:
            exception_msg += ": " + reason
        raise Exception(exception_msg)

    @staticmethod
    def _server_error_message(response):
        try:
            body = response.json()
        except ValueError:
            return None
        if isinstance(body, dict) and isinstance(body.get("err"), str):
            return body["err"]
        return None
