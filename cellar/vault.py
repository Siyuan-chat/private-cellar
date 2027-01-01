"""OS-only secret storage. Never put a password in argv or diagnostics."""

import ctypes as c
import subprocess
import sys
from .domain import Error
from .identity import require, valid_id

SERVICE = "org.private-cellar.owner"


class SystemVault:
    def __getitem__(self, key):
        return self.access(key, None)

    def __setitem__(self, key, value):
        self.access(key, value)

    def access(self, key, value):
        valid_id(key)
        try:
            if sys.platform == "darwin":
                return keychain(key.encode(), value)
            require(sys.platform == "linux")
            action = ["store", "--label=Private Cellar"] if value else ["lookup"]
            proc = subprocess.run(
                ["/usr/bin/secret-tool", *action, "service", SERVICE, "owner", key],
                input=(value or "").encode(),
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                check=True,
                timeout=15,
            )
            return proc.stdout.decode().strip()
        except Exception:
            raise Error("FORBIDDEN") from None


def keychain(key, value):
    lib = c.CDLL("/System/Library/Frameworks/Security.framework/Security")
    name = SERVICE.encode()
    args = (None, len(name), name, len(key), key)
    if value:
        require(
            lib.SecKeychainAddGenericPassword(*args, len(value), value.encode(), None)
            == 0
        )
        return
    length = c.c_uint32()
    ptr = c.c_void_p()
    require(
        lib.SecKeychainFindGenericPassword(*args, c.byref(length), c.byref(ptr), None)
        == 0
    )
    try:
        return c.string_at(ptr, length.value).decode()
    finally:
        lib.SecKeychainItemFreeContent(None, ptr)
