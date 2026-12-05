import socket
import unittest

from scripts.check_ui_port import check_port


class PortCheckTests(unittest.TestCase):
    def test_occupied_port_is_detected_without_stopping_listener(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            port = listener.getsockname()[1]
            with self.assertRaises(OSError):
                check_port(port)
            with socket.create_connection(("127.0.0.1", port), timeout=1):
                pass
        check_port(port)

    def test_invalid_port_is_rejected(self):
        for port in (0, -1, 65536):
            with self.subTest(port=port), self.assertRaises(ValueError):
                check_port(port)
