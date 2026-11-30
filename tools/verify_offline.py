"""Run a Python test module with non-loopback network access disabled."""

import ipaddress
import os
import runpy
import socket
import sys


def ensure_local(host):
    if host is None or host == "localhost":
        return
    try:
        local = ipaddress.ip_address(host).is_loopback
    except ValueError:
        local = False
    if not local:
        raise RuntimeError("Verification attempted a non-loopback network connection")


def guarded_connect(original):
    def connect(sock, address):
        if sock.family in {socket.AF_INET, socket.AF_INET6}:
            ensure_local(address[0])
        return original(sock, address)
    return connect


if __name__ == "__main__":
    os.environ["PYTHON_DOTENV_DISABLED"] = "1"
    for key in ("GROQ_API_KEY", "DEEPGRAM_API_KEY", "LIVEKIT_URL", "LIVEKIT_API_KEY",
                "LIVEKIT_API_SECRET", "VOICE_WORKER_URL", "ECHOAI_INTERNAL_VOICE_SECRET"):
        os.environ[key] = ""
    original_lookup = socket.getaddrinfo

    def lookup(host, *args, **kwargs):
        ensure_local(host)
        return original_lookup(host, *args, **kwargs)

    socket.socket.connect = guarded_connect(socket.socket.connect)
    socket.socket.connect_ex = guarded_connect(socket.socket.connect_ex)
    socket.getaddrinfo = lookup
    sys.path.insert(0, os.getcwd())
    module = sys.argv.pop(1)
    runpy.run_module(module, run_name="__main__", alter_sys=True)
