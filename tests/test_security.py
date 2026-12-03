import unittest

from backend.app.security import mutation_is_authorized


class MutationAuthorizationTests(unittest.TestCase):
    def test_reads_are_always_allowed(self):
        self.assertTrue(self._allowed(method="GET", host="203.0.113.7"))

    def test_loopback_write_is_allowed_without_configured_token(self):
        self.assertTrue(self._allowed(host="127.0.0.1"))
        self.assertTrue(self._allowed(host="::1"))

    def test_remote_write_is_denied_without_configured_token(self):
        self.assertFalse(self._allowed(host="203.0.113.7"))

    def test_loopback_write_is_allowed_with_configured_token(self):
        # Local schedulers/scripts call the API directly; tunnelled traffic is
        # never loopback because uvicorn resolves X-Forwarded-For.
        self.assertTrue(self._allowed(host="127.0.0.1", token="secret"))

    def test_remote_write_requires_matching_token(self):
        self.assertFalse(self._allowed(host="203.0.113.7", token="secret"))
        self.assertFalse(
            self._allowed(host="203.0.113.7", token="secret", headers={"x-api-key": "wrong"})
        )
        self.assertTrue(
            self._allowed(host="203.0.113.7", token="secret", headers={"x-api-key": "secret"})
        )
        self.assertTrue(
            self._allowed(
                host="203.0.113.7",
                token="secret",
                headers={"authorization": "Bearer secret"},
            )
        )

    def test_proxied_loopback_write_requires_token(self):
        # Traffic arriving via Cloudflare Tunnel -> Vite proxy -> uvicorn has
        # client_host=127.0.0.1, but forwarding headers prove it is remote.
        self.assertFalse(
            self._allowed(
                host="127.0.0.1",
                token="",
                headers={"x-forwarded-for": "203.0.113.7"},
            )
        )
        self.assertFalse(
            self._allowed(
                host="127.0.0.1",
                token="secret",
                headers={"cf-connecting-ip": "203.0.113.7"},
            )
        )
        self.assertFalse(
            self._allowed(
                host="127.0.0.1",
                token="secret",
                headers={"cf-ray": "8f1234567890abcd-TPE"},
            )
        )
        self.assertTrue(
            self._allowed(
                host="127.0.0.1",
                token="secret",
                headers={"cf-connecting-ip": "203.0.113.7", "x-api-key": "secret"},
            )
        )
        self.assertTrue(
            self._allowed(
                host="127.0.0.1",
                token="secret",
                headers={"x-forwarded-for": "127.0.0.1"},
            )
        )

    def _allowed(
        self,
        *,
        method="POST",
        host="127.0.0.1",
        token="",
        headers=None,
    ):
        return mutation_is_authorized(
            method=method,
            path="/api/data/reload",
            client_host=host,
            headers=headers or {},
            configured_token=token,
        )
