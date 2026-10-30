"""External network tripwire for self-owned E2E processes."""

import ipaddress
import json
import os
import socket


def install(directory):
    connect, connect_ex = socket.socket.connect, socket.socket.connect_ex

    def check(address):
        if not isinstance(address, tuple):
            return
        host = address[0]
        try:
            allowed = host == "localhost" or ipaddress.ip_address(host).is_loopback
        except ValueError:
            allowed = False
        if not allowed:
            (directory / ("external-attempt-" + str(os.getpid()) + ".json")).write_text(
                json.dumps({"host": host})
            )
            raise OSError("External connection forbidden in isolated E2E")

    def guarded(self, address):
        check(address)
        return connect(self, address)

    def guarded_ex(self, address):
        check(address)
        return connect_ex(self, address)

    socket.socket.connect, socket.socket.connect_ex = guarded, guarded_ex
