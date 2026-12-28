"""Tests for bundled multi-size gitit.ico asset and Windows taskbar identity binding."""

from __future__ import annotations

import struct
import sys
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtGui import QIcon

from gitit.desktop.app_icon import (
    _ICON_SIZES,
    get_app_icon_ico_path,
    render_app_icon_pixmap,
)
from gitit.desktop.main_window import DevManagerWindow
from gitit.workspace import WorkspaceConfig


def test_bundled_ico_has_all_required_resolutions_and_loads(qtbot: Any) -> None:
    ico_path = get_app_icon_ico_path()
    assert ico_path.is_file(), f"Missing bundled icon asset: {ico_path}"
    data = ico_path.read_bytes()
    assert len(data) >= 6 + 16 * len(_ICON_SIZES)

    reserved, icon_type, count = struct.unpack_from("<HHH", data, 0)
    assert reserved == 0
    assert icon_type == 1
    assert count == len(_ICON_SIZES)

    encoded_sizes = set()
    for idx in range(count):
        w, h, _colors, _res, _planes, _bpp, size_bytes, offset = struct.unpack_from(
            "<BBBBHHII",
            data,
            6 + idx * 16,
        )
        encoded_sizes.add((256 if w == 0 else w, 256 if h == 0 else h))
        assert size_bytes > 0
        assert offset + size_bytes <= len(data)
        assert data[offset : offset + 8] == b"\x89PNG\r\n\x1a\n"

    assert encoded_sizes == {(s, s) for s in _ICON_SIZES}

    loaded = QIcon(str(ico_path))
    assert not loaded.isNull()
    assert not loaded.pixmap(32, 32).isNull()


def test_small_and_large_app_icon_pixmaps_keep_transparent_corners(qtbot: Any) -> None:
    for size in (16, 20, 24, 64):
        pm = render_app_icon_pixmap(size)
        assert not pm.isNull()
        assert pm.width() == size
        assert pm.height() == size
        img = pm.toImage()
        assert img.pixelColor(0, 0).alpha() == 0
        assert img.pixelColor(size // 2, size // 2).alpha() > 0


@pytest.mark.skipif(sys.platform != "win32", reason="Windows-only Win32 taskbar binding")
def test_frameless_window_binds_win32_taskbar_icon_and_property_store(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    import ctypes
    from ctypes import wintypes

    window = DevManagerWindow(config=WorkspaceConfig(), config_path=tmp_path / "workspace.json")
    qtbot.addWidget(window)
    window.show()
    qtbot.wait(30)

    binding = window._taskbar_binding
    assert binding is not None
    assert binding.hicon_small != 0
    assert binding.hicon_big != 0

    user32 = ctypes.windll.user32
    user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
    user32.GetClassLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.GetClassLongPtrW.restype = ctypes.c_size_t
    user32.SendMessageW.argtypes = [
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    ]
    user32.SendMessageW.restype = ctypes.c_ssize_t

    ex_style = int(user32.GetWindowLongPtrW(binding.hwnd, -20))
    assert ex_style & 0x00040000  # WS_EX_APPWINDOW

    # Class and window icon handles must point to our loaded .ico, not IDI_APPLICATION (65579)
    assert int(user32.GetClassLongPtrW(binding.hwnd, -14)) == binding.hicon_big
    assert int(user32.GetClassLongPtrW(binding.hwnd, -34)) == binding.hicon_small
    assert int(user32.SendMessageW(binding.hwnd, 0x007F, 1, 0)) == binding.hicon_big
    assert int(user32.SendMessageW(binding.hwnd, 0x007F, 0, 0)) == binding.hicon_small

    # Read PKEY_AppUserModel_RelaunchIconResource back from SHGetPropertyStoreForWindow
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

    iid_store = _GUID(
        0x886D8EEB,
        0x8CF2,
        0x4446,
        (ctypes.c_ubyte * 8)(0x8D, 0x02, 0xCD, 0xBA, 0x1D, 0xBD, 0xCF, 0x99),
    )
    fmtid_aumid = _GUID(
        0x9F4C2855,
        0x9F79,
        0x4B39,
        (ctypes.c_ubyte * 8)(0xA8, 0xD0, 0xE1, 0xD4, 0x2D, 0xE1, 0xD5, 0xF3),
    )
    shell32 = ctypes.windll.shell32
    shell32.SHGetPropertyStoreForWindow.argtypes = [
        wintypes.HWND,
        ctypes.POINTER(_GUID),
        ctypes.POINTER(ctypes.c_void_p),
    ]
    shell32.SHGetPropertyStoreForWindow.restype = ctypes.HRESULT

    store_ptr = ctypes.c_void_p()
    assert (
        shell32.SHGetPropertyStoreForWindow(
            binding.hwnd,
            ctypes.byref(iid_store),
            ctypes.byref(store_ptr),
        )
        == 0
    )

    vtable = ctypes.cast(store_ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    get_value_proto = ctypes.WINFUNCTYPE(
        ctypes.HRESULT,
        ctypes.c_void_p,
        ctypes.POINTER(_PROPERTYKEY),
        ctypes.POINTER(_PROPVARIANT),
    )
    release_proto = ctypes.WINFUNCTYPE(wintypes.ULONG, ctypes.c_void_p)
    pv = _PROPVARIANT()
    pkey_icon = _PROPERTYKEY(fmtid_aumid, 3)
    try:
        assert get_value_proto(vtable[5])(store_ptr, ctypes.byref(pkey_icon), ctypes.byref(pv)) == 0
        assert pv.vt == 31  # VT_LPWSTR
        assert pv.pwszVal is not None
        assert pv.pwszVal.endswith("gitit.ico,0")
    finally:
        release_proto(vtable[2])(store_ptr)

    window.request_quit()
    assert window._taskbar_binding is None
