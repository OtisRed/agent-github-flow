import ssl
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
from urllib.request import HTTPRedirectHandler

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from agf.github import transport


class GitHubTLSTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(transport, "_context", None))

    def test_concurrent_callers_share_one_verified_context(self):
        with patch.object(ssl, "create_default_context", wraps=ssl.create_default_context) as create:
            with ThreadPoolExecutor(max_workers=4) as pool:
                contexts = list(pool.map(lambda _: transport._tls_context(), range(16)))
        create.assert_called_once_with()
        self.assertTrue(all(c is contexts[0] for c in contexts))
        self.assertEqual(contexts[0].verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(contexts[0].check_hostname)

    def test_retry_initialization_after_failure_without_sending(self):
        with patch.object(ssl, "create_default_context", side_effect=OSError()), \
                patch.object(transport, "build_opener") as build:
            with self.assertRaises(transport.GitHubRequestError) as error:
                transport.request("/test", "synthetic")
            self.assertEqual(error.exception.category, "network")
            build.assert_not_called()
        self.assertTrue(transport._tls_context().check_hostname)

    def test_only_context_is_shared_across_credentials(self):
        with patch.object(transport, "HTTPSHandler", wraps=transport.HTTPSHandler) as https, \
                patch.object(transport, "build_opener") as build:
            response = build.return_value.open.return_value.__enter__.return_value
            response.read.return_value = b"{}"
            transport.request("/test", "first")
            transport.request("/graphql", "second", body={"query": "synthetic"})
        self.assertEqual(https.call_count, 2)
        self.assertIs(https.call_args_list[0].kwargs["context"], https.call_args_list[1].kwargs["context"])
        self.assertEqual(build.call_count, 2)
        first, second = build.call_args_list
        self.assertIsNot(first.args[1], second.args[1])
        for call in (first, second):
            redirect = call.args[0]
            self.assertIsInstance(redirect, HTTPRedirectHandler)
            self.assertIsNone(redirect.redirect_request(None, None, 302, "", {}, "https://example.invalid"))
        get, post = build.return_value.open.call_args_list
        self.assertEqual(get.args[0].get_header("Authorization"), "Bearer first")
        self.assertEqual(post.args[0].get_header("Authorization"), "Bearer second")
        self.assertEqual([get.args[0].get_method(), post.args[0].get_method()], ["GET", "POST"])
        self.assertEqual([get.kwargs["timeout"], post.kwargs["timeout"]], [10, 10])
