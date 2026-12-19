"""Windows DPAPI encryption (no extra dependency: uses ctypes and crypt32.dll).

DPAPI encrypts with a key derived from the current Windows user's login, so:
* only the same Windows user on the same computer can decrypt;
* there is no password or key for us to store (nothing to leak in Git);
* a modified file fails to decrypt (integrity check).
It does NOT stop malware that runs as the same user.
"""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes

from app.core.errors import SpeakerProfileError

_CRYPTPROTECT_UI_FORBIDDEN = 0x01


class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _blob(data: bytes) -> tuple[_DataBlob, ctypes.Array[ctypes.c_char]]:
    buffer = ctypes.create_string_buffer(data, len(data))
    return _DataBlob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char))), buffer


class DpapiProtector:
    """Implements ``DataProtector``. ``purpose`` is mixed in as extra entropy."""

    def __init__(self, purpose: str = "OPTIMUS PRIME voice profile v1") -> None:
        if sys.platform != "win32":
            raise SpeakerProfileError("DPAPI encryption is only available on Windows")
        self._entropy = purpose.encode("utf-8")
        crypt32 = ctypes.windll.crypt32  # type: ignore[attr-defined]
        self._kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        signature = [ctypes.POINTER(_DataBlob), wintypes.LPCWSTR, ctypes.POINTER(_DataBlob),
                     ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_DataBlob)]
        self._protect = crypt32.CryptProtectData
        self._protect.argtypes = signature
        self._protect.restype = wintypes.BOOL
        self._unprotect = crypt32.CryptUnprotectData
        self._unprotect.argtypes = [ctypes.POINTER(_DataBlob), ctypes.c_void_p] + signature[2:]
        self._unprotect.restype = wintypes.BOOL
        self._kernel32.LocalFree.argtypes = [ctypes.c_void_p]

    def protect(self, data: bytes) -> bytes:
        return self._call(self._protect, data, "OPTIMUS PRIME", "encrypt")

    def unprotect(self, data: bytes) -> bytes:
        return self._call(self._unprotect, data, None, "decrypt")

    def _call(self, function: object, data: bytes, description: str | None, action: str) -> bytes:
        source, _keep1 = _blob(data)
        entropy, _keep2 = _blob(self._entropy)
        output = _DataBlob()
        ok = function(ctypes.byref(source), description, ctypes.byref(entropy),  # type: ignore[operator]
                      None, None, _CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(output))
        if not ok:
            raise SpeakerProfileError(f"DPAPI could not {action} the data (error {ctypes.GetLastError()})")
        try:
            return ctypes.string_at(output.pbData, output.cbData)
        finally:
            self._kernel32.LocalFree(ctypes.cast(output.pbData, ctypes.c_void_p))
