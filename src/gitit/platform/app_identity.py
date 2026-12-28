"""Windows taskbar identity (`AppUserModelID`), window icon, and `IPropertyStore` helpers."""

from __future__ import annotations

import ctypes
import locale
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

DEFAULT_APP_USER_MODEL_ID = "Gitit.DevManager.App.1"
FFMPEG_AV_LOG_FATAL = 8

_GWL_EXSTYLE = -20
_WS_EX_APPWINDOW = 0x00040000
_WM_SETICON = 0x0080
_ICON_SMALL = 0
_ICON_BIG = 1
_GCLP_HICON = -14
_GCLP_HICONSM = -34
_IMAGE_ICON = 1
_LR_LOADFROMFILE = 0x0010
_SM_CXICON = 11
_SM_CYICON = 12
_SM_CXSMICON = 49
_SM_CYSMICON = 50
_VT_EMPTY = 0
_VT_LPWSTR = 31


@dataclass(frozen=True)
class WindowsTaskbarBinding:
    """Tracks Win32 icon handles and previous class icons for clean teardown."""

    hwnd: int
    hicon_small: int = 0
    hicon_big: int = 0
    prev_class_small: int = 0
    prev_class_big: int = 0


def set_app_user_model_id(app_id: str = DEFAULT_APP_USER_MODEL_ID) -> bool:
    """Register the Windows AppUserModelID before showing any Qt windows.

    Returns True on Windows when the call succeeded, False otherwise.
    """
    if sys.platform != "win32":
        return False
    try:
        shell32 = ctypes.windll.shell32  # type: ignore[attr-defined]
        result = shell32.SetCurrentProcessExplicitAppUserModelID(str(app_id))
        return int(result) == 0
    except (AttributeError, OSError):
        return False


def _configure_win32_types() -> tuple[object, object]:
    from ctypes import wintypes

    user32 = ctypes.windll.user32  # type: ignore[attr-defined]
    shell32 = ctypes.windll.shell32  # type: ignore[attr-defined]

    user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
    user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
    user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t

    user32.GetClassLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.GetClassLongPtrW.restype = ctypes.c_size_t
    user32.SetClassLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_size_t]
    user32.SetClassLongPtrW.restype = ctypes.c_size_t

    user32.SendMessageW.argtypes = [
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    ]
    user32.SendMessageW.restype = ctypes.c_ssize_t

    user32.LoadImageW.argtypes = [
        wintypes.HINSTANCE,
        wintypes.LPCWSTR,
        wintypes.UINT,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.UINT,
    ]
    user32.LoadImageW.restype = wintypes.HANDLE
    user32.DestroyIcon.argtypes = [wintypes.HANDLE]
    user32.DestroyIcon.restype = wintypes.BOOL
    user32.IsWindow.argtypes = [wintypes.HWND]
    user32.IsWindow.restype = wintypes.BOOL
    user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    user32.GetSystemMetrics.restype = ctypes.c_int
    return user32, shell32


def _update_window_property_store(
    hwnd: int,
    entries: Sequence[tuple[int, str | None]],
) -> bool:
    """Set or clear `PKEY_AppUserModel_*` string entries on a window's `IPropertyStore`."""
    from ctypes import wintypes

    class _GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", wintypes.DWORD),
            ("Data2", wintypes.WORD),
            ("Data3", wintypes.WORD),
            ("Data4", ctypes.c_ubyte * 8),
        ]

    class _PROPERTYKEY(ctypes.Structure):
        _fields_ = [("fmtid", _GUID), ("pid", wintypes.DWORD)]

    class _PROPVARIANT(ctypes.Structure):
        _fields_ = [
            ("vt", wintypes.USHORT),
            ("wReserved1", wintypes.USHORT),
            ("wReserved2", wintypes.USHORT),
            ("wReserved3", wintypes.USHORT),
            ("pwszVal", wintypes.LPWSTR),
            ("pad", ctypes.c_void_p),
        ]

    iid_property_store = _GUID(
        0x886D8EEB,
        0x8CF2,
        0x4446,
        (ctypes.c_ubyte * 8)(0x8D, 0x02, 0xCD, 0xBA, 0x1D, 0xBD, 0xCF, 0x99),
    )
    fmtid_app_user_model = _GUID(
        0x9F4C2855,
        0x9F79,
        0x4B39,
        (ctypes.c_ubyte * 8)(0xA8, 0xD0, 0xE1, 0xD4, 0x2D, 0xE1, 0xD5, 0xF3),
    )

    shell32 = ctypes.windll.shell32  # type: ignore[attr-defined]
    shell32.SHGetPropertyStoreForWindow.argtypes = [
        wintypes.HWND,
        ctypes.POINTER(_GUID),
        ctypes.POINTER(ctypes.c_void_p),
    ]
    shell32.SHGetPropertyStoreForWindow.restype = ctypes.HRESULT

    store_ptr = ctypes.c_void_p()
    hr = shell32.SHGetPropertyStoreForWindow(
        hwnd,
        ctypes.byref(iid_property_store),
        ctypes.byref(store_ptr),
    )
    if hr != 0 or not store_ptr.value:
        return False

    vtable = ctypes.cast(store_ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    set_value_proto = ctypes.WINFUNCTYPE(
        ctypes.HRESULT,
        ctypes.c_void_p,
        ctypes.POINTER(_PROPERTYKEY),
        ctypes.POINTER(_PROPVARIANT),
    )
    commit_proto = ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p)
    release_proto = ctypes.WINFUNCTYPE(wintypes.ULONG, ctypes.c_void_p)

    set_value = set_value_proto(vtable[6])
    commit = commit_proto(vtable[7])
    release = release_proto(vtable[2])

    ok = True
    try:
        for pid, value in entries:
            pkey = _PROPERTYKEY(fmtid_app_user_model, pid)
            pv = _PROPVARIANT()
            if value is None:
                pv.vt = _VT_EMPTY
            else:
                pv.vt = _VT_LPWSTR
                pv.pwszVal = value
            if set_value(store_ptr, ctypes.byref(pkey), ctypes.byref(pv)) != 0:
                ok = False
        if commit(store_ptr) != 0:
            ok = False
    finally:
        release(store_ptr)
    return ok


def apply_windows_taskbar_icon(
    hwnd: int,
    ico_path: Path,
    *,
    app_id: str = DEFAULT_APP_USER_MODEL_ID,
    display_name: str = "gitit — Master Dev Manager",
) -> WindowsTaskbarBinding | None:
    """Bind `WS_EX_APPWINDOW`, `IPropertyStore` relaunch icon, and Win32 `HICON`s to `hwnd`."""
    if sys.platform != "win32" or hwnd <= 0 or not ico_path.is_file():
        return None
    try:
        user32, _shell32 = _configure_win32_types()
        resolved = str(ico_path.resolve())

        ex_style = int(user32.GetWindowLongPtrW(hwnd, _GWL_EXSTYLE))  # type: ignore[attr-defined]
        if not (ex_style & _WS_EX_APPWINDOW):
            user32.SetWindowLongPtrW(  # type: ignore[attr-defined]
                hwnd,
                _GWL_EXSTYLE,
                ex_style | _WS_EX_APPWINDOW,
            )

        _update_window_property_store(
            hwnd,
            (
                (5, str(app_id)),  # PKEY_AppUserModel_ID
                (3, f"{resolved},0"),  # PKEY_AppUserModel_RelaunchIconResource
                (4, str(display_name)),  # PKEY_AppUserModel_RelaunchDisplayNameResource
            ),
        )

        sm_w = max(16, int(user32.GetSystemMetrics(_SM_CXSMICON)))  # type: ignore[attr-defined]
        sm_h = max(16, int(user32.GetSystemMetrics(_SM_CYSMICON)))  # type: ignore[attr-defined]
        bg_w = max(32, int(user32.GetSystemMetrics(_SM_CXICON)))  # type: ignore[attr-defined]
        bg_h = max(32, int(user32.GetSystemMetrics(_SM_CYICON)))  # type: ignore[attr-defined]

        hicon_small = int(
            user32.LoadImageW(None, resolved, _IMAGE_ICON, sm_w, sm_h, _LR_LOADFROMFILE) or 0  # type: ignore[attr-defined]
        )
        hicon_big = int(
            user32.LoadImageW(None, resolved, _IMAGE_ICON, bg_w, bg_h, _LR_LOADFROMFILE) or 0  # type: ignore[attr-defined]
        )

        prev_class_small = 0
        prev_class_big = 0
        if hicon_small:
            user32.SendMessageW(hwnd, _WM_SETICON, _ICON_SMALL, hicon_small)  # type: ignore[attr-defined]
            prev_class_small = int(
                user32.SetClassLongPtrW(hwnd, _GCLP_HICONSM, hicon_small) or 0  # type: ignore[attr-defined]
            )
        if hicon_big:
            user32.SendMessageW(hwnd, _WM_SETICON, _ICON_BIG, hicon_big)  # type: ignore[attr-defined]
            prev_class_big = int(
                user32.SetClassLongPtrW(hwnd, _GCLP_HICON, hicon_big) or 0  # type: ignore[attr-defined]
            )

        return WindowsTaskbarBinding(
            hwnd=hwnd,
            hicon_small=hicon_small,
            hicon_big=hicon_big,
            prev_class_small=prev_class_small,
            prev_class_big=prev_class_big,
        )
    except (AttributeError, OSError):
        return None


def release_windows_taskbar_icon(binding: WindowsTaskbarBinding | None) -> None:
    """Clear `IPropertyStore` entries, restore class icons, and free loaded `HICON` handles."""
    if binding is None or sys.platform != "win32":
        return
    try:
        user32, _shell32 = _configure_win32_types()
        if user32.IsWindow(binding.hwnd):  # type: ignore[attr-defined]
            _update_window_property_store(
                binding.hwnd,
                ((3, None), (4, None), (5, None)),
            )
            if binding.prev_class_small:
                user32.SetClassLongPtrW(  # type: ignore[attr-defined]
                    binding.hwnd,
                    _GCLP_HICONSM,
                    binding.prev_class_small,
                )
            if binding.prev_class_big:
                user32.SetClassLongPtrW(  # type: ignore[attr-defined]
                    binding.hwnd,
                    _GCLP_HICON,
                    binding.prev_class_big,
                )
        if binding.hicon_small:
            user32.DestroyIcon(binding.hicon_small)  # type: ignore[attr-defined]
        if binding.hicon_big:
            user32.DestroyIcon(binding.hicon_big)  # type: ignore[attr-defined]
    except (AttributeError, OSError):
        pass


def set_bundled_ffmpeg_log_level(level: int = FFMPEG_AV_LOG_FATAL) -> bool:
    """Lower the log level of PySide6's bundled FFmpeg `avutil` library.

    Suppresses benign codec-probing and demux info stderr spam while leaving
    fatal FFmpeg errors enabled. Returns True when applied, False otherwise.
    """
    try:
        import PySide6

        pyside_file = getattr(PySide6, "__file__", None)
        if not pyside_file:
            return False
        pyside_dir = Path(pyside_file).parent
        lib_path: Path | None = None
        search_dirs = (pyside_dir, pyside_dir / "Qt" / "lib")
        for search_dir in search_dirs:
            if not search_dir.is_dir():
                continue
            for pattern in ("avutil-*.dll", "libavutil*.so*", "libavutil*.dylib"):
                matches = sorted(p for p in search_dir.glob(pattern) if p.is_file())
                if matches:
                    lib_path = matches[0]
                    break
            if lib_path is not None:
                break
        if lib_path is None:
            return False

        lib = ctypes.CDLL(str(lib_path))
        set_level = lib.av_log_set_level
        set_level.argtypes = [ctypes.c_int]
        set_level.restype = None
        set_level(int(level))
        return True
    except (ImportError, OSError, AttributeError):
        return False


def get_console_fallback_encoding() -> str:
    """Return the OS console OEM codepage (e.g. `cp950` on zh-TW Windows) for fallback decoding."""
    if sys.platform == "win32":
        try:
            kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
            oem_cp = int(kernel32.GetOEMCP())
            if oem_cp and oem_cp != 65001:
                return f"cp{oem_cp}"
            acp = int(kernel32.GetACP())
            if acp and acp != 65001:
                return f"cp{acp}"
        except (AttributeError, OSError, ValueError):
            pass
    return locale.getpreferredencoding(False) or "utf-8"
