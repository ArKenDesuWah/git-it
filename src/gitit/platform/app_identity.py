"""Windows taskbar identity (`AppUserModelID`) helper."""

from __future__ import annotations

import ctypes
import sys

DEFAULT_APP_USER_MODEL_ID = "Gitit.DevManager"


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
