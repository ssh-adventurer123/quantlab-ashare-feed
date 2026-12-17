"""One user-scoped generic Windows credential for Quant Lab's HiThink adapter."""
import ctypes as ct
import os
from ctypes import wintypes as wt

TARGET = "QuantLab/HiThinkFinancialAPI"
GENERIC = 1
LOCAL_MACHINE = 2  # Current Windows user, persisted only on this computer.
NOT_FOUND = 1168


class Credential(ct.Structure):
    _fields_ = [
        ("Flags", wt.DWORD), ("Type", wt.DWORD), ("TargetName", wt.LPWSTR),
        ("Comment", wt.LPWSTR), ("LastWritten", wt.FILETIME),
        ("CredentialBlobSize", wt.DWORD), ("CredentialBlob", ct.c_void_p),
        ("Persist", wt.DWORD), ("AttributeCount", wt.DWORD), ("Attributes", ct.c_void_p),
        ("TargetAlias", wt.LPWSTR), ("UserName", wt.LPWSTR),
    ]


def _api():
    if os.name != "nt":
        raise OSError("Windows 凭据管理器不可用")
    api = ct.WinDLL("advapi32.dll", use_last_error=True)
    ptr = ct.POINTER(Credential)
    api.CredReadW.argtypes = (wt.LPCWSTR, wt.DWORD, wt.DWORD, ct.POINTER(ptr))
    api.CredWriteW.argtypes = (ptr, wt.DWORD)
    api.CredDeleteW.argtypes = (wt.LPCWSTR, wt.DWORD, wt.DWORD)
    api.CredFree.argtypes = (ct.c_void_p,)
    api.CredFree.restype = None
    return api


def read():
    api = _api()
    pointer = ct.POINTER(Credential)()
    if not api.CredReadW(TARGET, GENERIC, 0, ct.byref(pointer)):
        if ct.get_last_error() == NOT_FOUND:
            return ""
        raise OSError("无法读取同花顺凭据")
    try:
        entry = pointer.contents
        return ct.string_at(entry.CredentialBlob, entry.CredentialBlobSize).decode("utf-16-le")
    finally:
        api.CredFree(pointer)


def save(key):
    api = _api()
    raw = key.encode("utf-16-le")
    if not 0 < len(raw) <= 2560:
        raise ValueError("密钥长度不符合要求")
    buffer = ct.create_string_buffer(raw)
    entry = Credential(Type=GENERIC, TargetName=TARGET, UserName="QuantLab",
                       Persist=LOCAL_MACHINE, CredentialBlobSize=len(raw),
                       CredentialBlob=ct.addressof(buffer))
    try:
        if not api.CredWriteW(ct.byref(entry), 0):
            raise OSError("无法保存同花顺凭据")
    finally:
        ct.memset(buffer, 0, len(raw))


def remove():
    api = _api()
    if not api.CredDeleteW(TARGET, GENERIC, 0) and ct.get_last_error() != NOT_FOUND:
        raise OSError("无法删除同花顺凭据")
