"""Accès direct WinUSB (Windows) par ctypes, sans dépendance externe.

Le périphérique doit utiliser le pilote WinUSB (installé par exemple avec Zadig).
"""
import ctypes
import ctypes.wintypes as wt

VID, PID = 0x0483, 0x5740
EP_CMD_OUT = 0x01   # commandes PC -> STM32
EP_DATA_IN = 0x82   # données STM32 -> PC
EP_DATA_OUT = 0x02  # données PC -> STM32 (écriture rapide)

_setupapi = ctypes.WinDLL("setupapi", use_last_error=True)
_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
try:
    _winusb = ctypes.WinDLL("winusb", use_last_error=True)
except OSError:  # pragma: no cover
    _winusb = None


class GUID(ctypes.Structure):
    _fields_ = [("d1", wt.DWORD), ("d2", wt.WORD), ("d3", wt.WORD), ("d4", ctypes.c_ubyte * 8)]

    @classmethod
    def parse(cls, s):
        import uuid
        u = uuid.UUID(s)
        g = cls()
        g.d1, g.d2, g.d3 = u.fields[0], u.fields[1], u.fields[2]
        g.d4[:] = list(u.bytes[8:])
        return g


class SP_DEVICE_INTERFACE_DATA(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("guid", GUID), ("flags", wt.DWORD), ("reserved", ctypes.c_void_p)]


GUID_DEVINTERFACE_USB_DEVICE = GUID.parse("A5DCBF10-6530-11D2-901F-00C04FB951ED")
DIGCF_PRESENT, DIGCF_DEVICEINTERFACE = 0x02, 0x10
INVALID_HANDLE = wt.HANDLE(-1).value
PIPE_TRANSFER_TIMEOUT = 0x03

_setupapi.SetupDiGetClassDevsW.restype = wt.HANDLE
_setupapi.SetupDiGetClassDevsW.argtypes = [ctypes.POINTER(GUID), wt.LPCWSTR, wt.HWND, wt.DWORD]
_setupapi.SetupDiEnumDeviceInterfaces.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.POINTER(GUID), wt.DWORD,
                                                  ctypes.POINTER(SP_DEVICE_INTERFACE_DATA)]
_setupapi.SetupDiGetDeviceInterfaceDetailW.argtypes = [wt.HANDLE, ctypes.POINTER(SP_DEVICE_INTERFACE_DATA),
                                                       ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD),
                                                       ctypes.c_void_p]
_setupapi.SetupDiDestroyDeviceInfoList.argtypes = [wt.HANDLE]
_k32.CreateFileW.restype = wt.HANDLE
_k32.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p, wt.DWORD, wt.DWORD, wt.HANDLE]
_k32.CloseHandle.argtypes = [wt.HANDLE]


class USBError(Exception):
    pass


def find_device_paths(vid=VID, pid=PID):
    tag = f"vid_{vid:04x}&pid_{pid:04x}"
    hdev = _setupapi.SetupDiGetClassDevsW(ctypes.byref(GUID_DEVINTERFACE_USB_DEVICE), None, None,
                                          DIGCF_PRESENT | DIGCF_DEVICEINTERFACE)
    if hdev == INVALID_HANDLE:
        raise ctypes.WinError(ctypes.get_last_error())
    paths = []
    try:
        i = 0
        while True:
            ifd = SP_DEVICE_INTERFACE_DATA()
            ifd.cbSize = ctypes.sizeof(ifd)
            if not _setupapi.SetupDiEnumDeviceInterfaces(hdev, None, ctypes.byref(GUID_DEVINTERFACE_USB_DEVICE),
                                                         i, ctypes.byref(ifd)):
                break
            i += 1
            need = wt.DWORD()
            _setupapi.SetupDiGetDeviceInterfaceDetailW(hdev, ctypes.byref(ifd), None, 0, ctypes.byref(need), None)
            buf = ctypes.create_string_buffer(need.value)
            # cbSize de SP_DEVICE_INTERFACE_DETAIL_DATA_W : 8 en 64 bits, 6 en 32 bits
            ctypes.memmove(buf, ctypes.byref(wt.DWORD(8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 6)), 4)
            if _setupapi.SetupDiGetDeviceInterfaceDetailW(hdev, ctypes.byref(ifd), buf, need, None, None):
                path = ctypes.wstring_at(ctypes.addressof(buf) + 4)
                if tag in path.lower():
                    paths.append(path)
    finally:
        _setupapi.SetupDiDestroyDeviceInfoList(hdev)
    return paths


class WinUSBDevice:
    def __init__(self, path=None, timeout_ms=2000):
        if _winusb is None:
            raise USBError("winusb.dll introuvable")
        if path is None:
            paths = find_device_paths()
            if not paths:
                raise USBError("Dumper introuvable (VID 0483 / PID 5740). Est-il branché ?")
            path = paths[0]
        self.path = path
        self.h = _k32.CreateFileW(path, 0xC0000000, 0x3, None, 3, 0x40000000, None)  # FILE_FLAG_OVERLAPPED
        if self.h == INVALID_HANDLE:
            err = ctypes.get_last_error()
            raise USBError(f"Impossible d'ouvrir le dumper (erreur Windows {err}). "
                           "Le pilote WinUSB est-il installé (Zadig) ?")
        self.wh = ctypes.c_void_p()
        if not _winusb.WinUsb_Initialize(wt.HANDLE(self.h), ctypes.byref(self.wh)):
            err = ctypes.get_last_error()
            _k32.CloseHandle(self.h)
            raise USBError(f"WinUsb_Initialize a échoué (erreur {err}). Le pilote doit être WinUSB (Zadig).")
        for ep in (EP_CMD_OUT, EP_DATA_IN, EP_DATA_OUT):
            self.set_timeout(ep, timeout_ms)

    def set_timeout(self, ep, ms):
        v = wt.ULONG(ms)
        _winusb.WinUsb_SetPipePolicy(self.wh, ctypes.c_ubyte(ep), wt.ULONG(PIPE_TRANSFER_TIMEOUT),
                                     wt.ULONG(4), ctypes.byref(v))

    def write(self, ep, data):
        data = bytes(data)
        buf = ctypes.create_string_buffer(data, len(data))
        n = wt.ULONG()
        if not _winusb.WinUsb_WritePipe(self.wh, ctypes.c_ubyte(ep), buf, wt.ULONG(len(data)),
                                        ctypes.byref(n), None):
            raise USBError(f"écriture EP 0x{ep:02x} échouée (erreur {ctypes.get_last_error()})")
        return n.value

    def read(self, ep, size=64):
        buf = ctypes.create_string_buffer(size)
        n = wt.ULONG()
        if not _winusb.WinUsb_ReadPipe(self.wh, ctypes.c_ubyte(ep), buf, wt.ULONG(size), ctypes.byref(n), None):
            err = ctypes.get_last_error()
            if err == 121:  # ERROR_SEM_TIMEOUT
                raise TimeoutError(f"pas de réponse sur EP 0x{ep:02x}")
            raise USBError(f"lecture EP 0x{ep:02x} échouée (erreur {err})")
        return buf.raw[:n.value]

    def flush(self, ep=EP_DATA_IN):
        _winusb.WinUsb_FlushPipe(self.wh, ctypes.c_ubyte(ep))

    def close(self):
        if getattr(self, "wh", None):
            _winusb.WinUsb_Free(self.wh)
            self.wh = None
        if getattr(self, "h", None) not in (None, INVALID_HANDLE):
            _k32.CloseHandle(self.h)
            self.h = None

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()
