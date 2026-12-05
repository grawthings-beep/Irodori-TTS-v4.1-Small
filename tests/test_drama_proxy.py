import os
import unittest
from unittest.mock import patch

import gradio as gr
from fastapi import FastAPI
from fastapi.testclient import TestClient

from drama import app


class PublicUrlTests(unittest.TestCase):
    def test_runpod_direct_connection_uses_https(self):
        with patch.dict(os.environ, {"RUNPOD_POD_ID": "testpod"}, clear=True):
            self.assertEqual(app.public_root(7862), "https://testpod-7862.proxy.runpod.net")

    def test_nginx_front_port_is_distinct_from_application_port(self):
        with patch.dict(
            os.environ, {"RUNPOD_POD_ID": "testpod", "DRAMA_PUBLIC_PORT": "7861"}, clear=True
        ):
            self.assertEqual(app.public_root(7860), "https://testpod-7861.proxy.runpod.net")

    def test_explicit_root_is_preserved_and_local_launch_needs_no_override(self):
        with patch.dict(os.environ, {"GRADIO_ROOT_PATH": "https://voice.example/app/"}, clear=True):
            self.assertEqual(app.public_root(7860), "https://voice.example/app")
        with patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(app.public_root(7862))

    def test_login_config_stays_https_behind_http_proxy_and_auth_still_works(self):
        public_url = "https://testpod-7861.proxy.runpod.net"
        demo = app.build_ui()
        mounted = gr.mount_gradio_app(
            FastAPI(),
            demo,
            path="/",
            root_path=public_url,
            auth=("fixture-user", "fixture-password"),
            max_file_size="50mb",
        )
        # nginx's internal request is HTTP, although the user is on the HTTPS public address.
        with TestClient(
            mounted,
            base_url="http://testpod-7861.proxy.runpod.net",
            headers={"x-forwarded-proto": "http"},
        ) as client:
            login_page = client.get("/")
            self.assertEqual(login_page.status_code, 200)
            self.assertIn(f'"root":"{public_url}"', login_page.text.replace(" ", ""))
            self.assertNotIn('"root":"http://testpod', login_page.text)
            self.assertEqual(client.get("/config").status_code, 401)
            self.assertEqual(
                client.post(
                    "/login", data={"username": "fixture-user", "password": "wrong"}
                ).status_code,
                400,
            )
            self.assertEqual(
                client.post(
                    "/login", data={"username": "fixture-user", "password": "fixture-password"}
                ).status_code,
                200,
            )
            config = client.get("/config")
            self.assertEqual(config.status_code, 200)
            self.assertEqual(config.json()["root"], public_url)
            self.assertTrue(config.json()["enable_queue"])
