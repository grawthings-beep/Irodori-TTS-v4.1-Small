"""Exercise the real resumable downloader against a local HTTP Range server."""

import hashlib
import shutil
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from drama import bootstrap
from scripts import stop_ui


class SetupStopTests(unittest.TestCase):
    def test_startup_matches_only_this_checkout_and_descendants_stay_in_tree(self):
        self.assertTrue(
            stop_ui.matches(stop_ui.ROOT, ["bash", "scripts/runpod_drama_start.sh"], "drama")
        )
        self.assertFalse(
            stop_ui.matches(stop_ui.ROOT.parent, ["bash", "scripts/runpod_drama_start.sh"], "drama")
        )
        self.assertFalse(
            stop_ui.matches(stop_ui.ROOT, ["bash", "scripts/runpod_start.sh"], "drama")
        )
        parents = {10: 1, 11: 10, 12: 11, 20: 1, 21: 20}
        self.assertEqual(stop_ui.descendants([10], parents), [10, 11, 12])


@unittest.skipUnless(shutil.which("aria2c"), "aria2c required; exercised on Linux CI")
class ParallelDownloadTests(unittest.TestCase):
    def test_continue_existing_sequential_download_and_verify_completed_bytes(self):
        payload = bytes(range(256)) * (256 * 1024)  # 64 MiB, large enough for multiple ranges
        requests = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def serve(self, body):
                start, end = 0, len(payload) - 1
                header = self.headers.get("Range")
                if header:
                    first, last = header.removeprefix("bytes=").split("-")
                    start, end = int(first), int(last) if last else end
                    requests.append((start, end))
                self.send_response(206 if header else 200)
                self.send_header("Content-Length", str(end - start + 1))
                self.send_header("Accept-Ranges", "bytes")
                if header:
                    self.send_header("Content-Range", f"bytes {start}-{end}/{len(payload)}")
                self.end_headers()
                if body:
                    try:
                        self.wfile.write(memoryview(payload)[start : end + 1])
                    except (BrokenPipeError, ConnectionResetError):
                        pass

            def do_HEAD(self):
                self.serve(False)

            def do_GET(self):
                self.serve(True)

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory() as directory:
                partial = Path(directory) / "model.gguf.part"
                prefix = 16 * 1024**2
                partial.write_bytes(payload[:prefix])
                bootstrap.transfer(
                    f"http://127.0.0.1:{server.server_port}/model", partial, parallel=True
                )
                self.assertEqual(bootstrap.sha256(partial), hashlib.sha256(payload).hexdigest())
                self.assertTrue(any(start >= prefix for start, _ in requests))
                self.assertFalse(partial.with_name(partial.name + ".aria2").exists())
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)


if __name__ == "__main__":
    unittest.main()
