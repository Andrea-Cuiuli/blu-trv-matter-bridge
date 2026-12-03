# SPDX-License-Identifier: Apache-2.0
"""Only a complete official model image matching the staged digest permits installation."""

import hashlib
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "custom_components/blu_trv_bridge")
)
from releases import CATALOGUE, verify_model_image


class Response:
    def __init__(self, chunks, status=200):
        self.chunks, self.status = chunks, status
        self.content = self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        pass

    def raise_for_status(self):
        pass

    async def iter_chunked(self, size):
        for chunk in self.chunks:
            yield chunk


class ImageAcquisitionTests(unittest.IsolatedAsyncioTestCase):
    async def test_staged_digest_and_current_catalogue(self):
        build = "20261118-081429/v1.5.2@1cf4e423"
        digest = hashlib.sha256(b"vendor image").hexdigest()
        session = Mock()
        session.get.side_effect = [
            Response([b"vendor ", b"image"]),
            Response([build.encode()]),
        ]
        await verify_model_image(session, build, digest)
        self.assertEqual(
            [call.args[0] for call in session.get.call_args_list],
            [CATALOGUE.removesuffix(".txt") + ".gbl", CATALOGUE],
        )
        self.assertTrue(
            all(
                call.kwargs == {"allow_redirects": False}
                for call in session.get.call_args_list
            )
        )

        for content, status, catalogue in (
            (b"partial", 200, build),
            (b"", 200, build),
            (b"vendor image", 206, build),
            (b"vendor image", 302, build),
            (b"vendor image", 200, build.replace("1.5.2", "1.5.3")),
            (b"x" * (4 * 1024 * 1024 + 1), 200, build),
        ):
            with self.subTest(status=status, length=len(content)):
                session.get.side_effect = [
                    Response([content], status),
                    Response([catalogue.encode()]),
                ]
                with self.assertRaises(ValueError):
                    await verify_model_image(session, build, digest)
