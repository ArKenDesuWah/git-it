"""Opt-in QSystemTrayIcon controller enabling standalone Application Dock residency."""

from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from gitit.desktop.app_icon import build_app_icon
from gitit.routines_ops import AliveStatus
from gitit.workspace import ProjectEntry, RoutineDef


class TrayController(QObject):
    """Owns gitit's opt-in system tray icon and dynamic Routine / Pinned launcher menu."""

    toggle_window_requested = Signal()
    show_window_requested = Signal()
    run_routine_requested = Signal(str)  # routine id
    sync_routine_requested = Signal(str)  # routine id
    dock_launch_requested = Signal(str)  # project key
    check_alive_requested = Signal()
    quit_requested = Signal()

    def __init__(
        self,
        parent: QObject | None = None,
        *,
        force_enable: bool = False,
    ) -> None:
        super().__init__(parent)
        self._force_enable = force_enable
        self._tray: QSystemTrayIcon | None = None
        self._menu: QMenu | None = None
        self._enabled = False

    @property
    def is_available(self) -> bool:
        """Return True when the OS supports a system tray (or forced for headless tests)."""
        return self._force_enable or QSystemTrayIcon.isSystemTrayAvailable()

    @property
    def is_active(self) -> bool:
        """Return True when tray residency mode is enabled and available."""
        return self._enabled and self.is_available

    def set_enabled(self, enabled: bool) -> bool:
        """Enable or disable tray icon visibility safely without leaking ghost icons."""
        if not enabled:
            self._enabled = False
            if self._tray is not None:
                self._tray.hide()
            return False

        if not self.is_available:
            self._enabled = False
            return False

        self._enabled = True
        if self._tray is None:
            self._tray = QSystemTrayIcon(build_app_icon(), self)
            self._tray.setToolTip("gitit — Application Dock & Dev Manager")
            self._menu = QMenu()
            self._tray.setContextMenu(self._menu)
            self._tray.activated.connect(self._on_activated)
        if not self._force_enable:
            self._tray.show()
        return True

    def rebuild_menu(
        self,
        *,
        routines: Sequence[RoutineDef],
        pinned_projects: Sequence[ProjectEntry],
        alive_map: dict[str, AliveStatus],
    ) -> None:
        """Refresh tray context menu with Routines and top Pinned projects + live indicators."""
        if self._menu is None:
            return
        menu = self._menu
        menu.clear()

        menu.addAction("✦ 開啟 gitit 主視窗", self.show_window_requested.emit)
        menu.addSeparator()

        if routines:
            for r in routines:
                menu.addAction(
                    f"▶ 執行 Routine：{r.name}",
                    lambda _checked=False, rid=r.id: self.run_routine_requested.emit(rid),
                )
                menu.addAction(
                    f"↻ 同步清單：{r.name}",
                    lambda _checked=False, rid=r.id: self.sync_routine_requested.emit(rid),
                )
            menu.addSeparator()

        if pinned_projects:
            for proj in list(pinned_projects)[:8]:
                st = alive_map.get(proj.key)
                prefix = "● " if (st and st.alive) else "○ "
                menu.addAction(
                    f"{prefix}{proj.name}",
                    lambda _checked=False, pk=proj.key: self.dock_launch_requested.emit(pk),
                )
            menu.addSeparator()

        menu.addAction("🔍 重新檢查 Alive 狀態", self.check_alive_requested.emit)
        menu.addSeparator()
        menu.addAction("✕ 完全退出 gitit", self.quit_requested.emit)

    def show_message(self, title: str, message: str) -> None:
        if self._tray is not None and self._tray.isVisible():
            self._tray.showMessage(title, message, build_app_icon(), 4000)

    def shutdown(self) -> None:
        """Explicitly hide tray icon before exit to avoid ghost icons on Windows taskbar."""
        self._enabled = False
        if self._tray is not None:
            self._tray.hide()

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self.toggle_window_requested.emit()
