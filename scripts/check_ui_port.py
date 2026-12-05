"""Check the UI bind address before downloading or compiling anything."""

import argparse
import socket
import sys


def check_port(port):
    if not 1 <= port <= 65535:
        raise ValueError("UI port must be between 1 and 65535.")
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        option = socket.SO_EXCLUSIVEADDRUSE if sys.platform == "win32" else socket.SO_REUSEADDR
        listener.setsockopt(socket.SOL_SOCKET, option, 1)
        listener.bind(("0.0.0.0", port))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("port", type=int)
    args = parser.parse_args()
    try:
        check_port(args.port)
    except (OSError, ValueError) as exc:
        print(f"Cannot bind Drama UI to port {args.port}: {exc}", file=sys.stderr)
        print(f"Check its owner: ss -ltnp '( sport = :{args.port} )'", file=sys.stderr)
        print(
            "Set DRAMA_PORT to a free application port. Keep any existing nginx proxy running.",
            file=sys.stderr,
        )
        sys.exit(1)
