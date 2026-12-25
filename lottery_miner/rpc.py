"""Bitcoin Core JSON-RPC transport with cookie rotation and bounded responses.

Only loopback HTTP endpoints are accepted by Settings. Proxy environment
variables are ignored and redirects are refused so credentials stay local.
The miner never needs a wallet password, seed phrase, or private key.
"""

from __future__ import annotations

import base64
import http.client
import json
import os
from pathlib import Path
import re
import urllib.error
import urllib.request
import uuid

from .config import Settings


MAX_RESPONSE_BYTES = 32 * 1024 * 1024


class RPCError(RuntimeError):
    """Readable RPC failure. ``code`` is set for Bitcoin Core RPC errors."""

    def __init__(self, message: str, code: int | None = None):
        super().__init__(message)
        self.code = code


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class BitcoinRPC:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())

    def _credentials(self) -> tuple[str, str]:
        if self.settings.rpc_cookie:
            try:
                with Path(self.settings.rpc_cookie).open("r", encoding="utf-8") as handle:
                    cookie = handle.read(65537).strip()
            except (OSError, UnicodeError):
                raise RPCError("could not read RPC cookie; check the configured path and that Bitcoin Core is running") from None
            if len(cookie) > 65536 or ":" not in cookie or "\n" in cookie or "\r" in cookie:
                raise RPCError("RPC cookie has an invalid format")
            user, password = cookie.split(":", 1)
            if not user or not password:
                raise RPCError("RPC cookie has an invalid format")
            return user, password
        user = self.settings.rpc_user
        password = os.environ.get(self.settings.rpc_password_env)
        if not user or not password:
            raise RPCError("configure rpc_cookie, or rpc_user and its password environment variable")
        return user, password

    @staticmethod
    def _safe_message(message: object, credentials: tuple[str, str], auth: str) -> str:
        if not isinstance(message, str):
            return "Bitcoin Core returned an RPC error"
        # Errors can contain user-supplied data. Never repeat our credentials.
        for secret in sorted((*credentials, ":".join(credentials), auth, "Basic " + auth), key=len, reverse=True):
            if secret:
                message = message.replace(secret, "[redacted]")
        message = re.sub(r"https?://[^\s]+", "[RPC endpoint]", message)
        return " ".join(message.split())[:500] or "Bitcoin Core returned an RPC error"

    def call(self, method: str, params: list | None = None):
        """Call one Core RPC method; return its result or raise RPCError.

        A fresh cookie is read for each request because restarting Core rotates
        it. Calls have independent IDs and may be made from separate threads.
        """
        if not isinstance(method, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", method):
            raise RPCError("RPC method must be an identifier")
        if params is None:
            params = []
        if not isinstance(params, list):
            raise RPCError("RPC params must be a list")
        credentials = self._credentials()
        auth = base64.b64encode(":".join(credentials).encode("utf-8")).decode("ascii")
        request_id = uuid.uuid4().hex
        try:
            body = json.dumps({"jsonrpc": "1.0", "id": request_id, "method": method, "params": params}, allow_nan=False).encode("utf-8")
        except (TypeError, ValueError):
            raise RPCError("RPC params must contain JSON values") from None
        request = urllib.request.Request(
            self.settings.rpc_url,
            data=body,
            headers={"Authorization": "Basic " + auth, "Content-Type": "application/json", "Accept": "application/json"},
            method="POST",
        )
        status = 200
        try:
            with self._opener.open(request, timeout=self.settings.rpc_timeout) as response:
                raw = response.read(MAX_RESPONSE_BYTES + 1)
        except urllib.error.HTTPError as exc:
            status = exc.code
            if status in (401, 403):
                exc.close()
                raise RPCError("Bitcoin Core rejected RPC authentication; check your cookie or password environment variable") from None
            if 300 <= status < 400:
                exc.close()
                raise RPCError("RPC redirects are refused; configure the node's direct loopback endpoint") from None
            try:
                raw = exc.read(MAX_RESPONSE_BYTES + 1)
            except (OSError, ValueError, http.client.HTTPException):
                raise RPCError(f"Bitcoin Core returned HTTP {status}") from None
            finally:
                exc.close()
        except (OSError, ValueError, urllib.error.URLError, http.client.HTTPException):
            raise RPCError("could not reach Bitcoin Core RPC; check that Core is running, its port, and the RPC timeout") from None
        if len(raw) > MAX_RESPONSE_BYTES:
            raise RPCError("Bitcoin Core RPC response exceeded the 32 MiB limit")
        try:
            reply = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeError):
            raise RPCError(f"Bitcoin Core returned invalid JSON (HTTP {status})") from None
        if not isinstance(reply, dict) or reply.get("id") != request_id:
            raise RPCError("Bitcoin Core returned an invalid or mismatched RPC response")
        error = reply.get("error")
        if error is not None:
            if not isinstance(error, dict):
                raise RPCError("Bitcoin Core returned a malformed RPC error")
            code = error.get("code")
            if type(code) is not int:
                code = None
            message = self._safe_message(error.get("message"), credentials, auth)
            raise RPCError(f"Bitcoin Core: {message}", code=code)
        if status != 200:
            raise RPCError(f"Bitcoin Core returned HTTP {status}")
        if "result" not in reply:
            raise RPCError("Bitcoin Core RPC response omitted result")
        return reply["result"]
