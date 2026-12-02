"""HTTPS-only outbound publisher transport; never follows credential redirects."""
import http.client
import json
import socket
import threading
from urllib.parse import urlsplit

from .library import Cancelled
from .relay_protocol import api_url


class RelayError(Exception):
    def __init__(self, message, status=0):
        super().__init__(message)
        self.status = status


class RelayTransport:
    def __init__(self, base, key):
        self.base = urlsplit(api_url(base, secure=True, empty=False))
        self.key = key
        self.lock = threading.Lock()
        self.connections = set()
        self.stopped = threading.Event()

    def _connection(self):
        if self.stopped.is_set():
            raise Cancelled("Relay connection closed")
        factory = http.client.HTTPSConnection if self.base.scheme == "https" else http.client.HTTPConnection
        connection = factory(self.base.hostname, self.base.port, timeout=20)
        with self.lock:
            if self.stopped.is_set():
                connection.close()
                raise Cancelled("Relay connection closed")
            self.connections.add(connection)
        return connection

    def _release(self, connection):
        connection.close()
        with self.lock:
            self.connections.discard(connection)

    def close(self):
        self.stopped.set()
        with self.lock:
            for connection in list(self.connections):
                try:
                    if connection.sock:
                        connection.sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                connection.close()

    def _path(self, path):
        return self.base.path.rstrip("/")+path

    @staticmethod
    def _response(connection):
        response = connection.getresponse()
        if 300 <= response.status < 400:
            raise RelayError("Use the relay's final HTTPS URL. Credential redirects are not followed.", response.status)
        raw = response.read(4*1024*1024+1)
        if len(raw) > 4*1024*1024:
            raise RelayError("The relay response is too large.")
        try:
            result = json.loads(raw)
        except ValueError:
            raise RelayError("The relay did not return a valid API response.", response.status) from None
        if not 200 <= response.status < 300:
            message = result.get("error", "Relay request failed.") if isinstance(result, dict) else "Relay request failed."
            raise RelayError(str(message)[:500], response.status)
        return result

    def json(self, path, data=None):
        connection = self._connection()
        try:
            body = None if data is None else json.dumps(data, ensure_ascii=False).encode()
            connection.request("GET" if body is None else "POST", self._path(path), body=body,
                headers={"Authorization": "Bearer "+self.key, "Content-Type": "application/json"})
            return self._response(connection)
        finally:
            self._release(connection)

    def upload(self, path, handle, length, headers, before_chunk):
        connection = self._connection()
        sent = 0
        try:
            connection.putrequest("POST", self._path(path))
            for key, value in {"Authorization": "Bearer "+self.key, "Content-Type": "application/octet-stream",
                               "Content-Length": str(length), **headers}.items():
                connection.putheader(key, value)
            connection.endheaders()
            while sent < length:
                block = handle.read(min(64*1024, length-sent))
                if not block:
                    raise RelayError("The source file changed during upload. Rescan the library and retry.")
                before_chunk(len(block), sent)
                connection.send(block)
                sent += len(block)
            return self._response(connection), sent
        except (OSError, http.client.HTTPException, Cancelled, RelayError) as error:
            if isinstance(error, (OSError, http.client.HTTPException)):
                try:
                    if connection.sock:
                        connection.sock.settimeout(2)
                    self._response(connection)
                except RelayError as response_error:
                    error = response_error
                except (OSError, http.client.HTTPException):
                    pass
            error.sent = sent
            raise error
        finally:
            self._release(connection)
