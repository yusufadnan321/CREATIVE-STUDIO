"""AI actions for the main window: AI Providers… and AI Assistant….

AI is optional; when no provider is enabled the editor works as before and the
assistant explains how to add one. The modal prompts (dialogs, confirmations, the
consent dialog) are small methods so tests can replace them.
"""

from __future__ import annotations

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QDialog, QInputDialog, QMessageBox, QWidget

from creative_studio.ai.consent import PreparedRequest
from creative_studio.app.context import AppContext


class AIController(QObject):
    status_message = Signal(str)

    def __init__(self, context: AppContext, window: QWidget, overlays=None) -> None:
        super().__init__(window)
        self.context = context
        self.window = window
        self.overlays = overlays
        self.assistant = None
        self.edit_window = None
        self.library_selection = lambda: []          # set by the main window (Media Library selection)

    def detach(self) -> None:
        if self.assistant is not None:
            self.assistant.shutdown()
        if self.edit_window is not None:
            self.edit_window.shutdown()

    # ---------------------------------------------------------- prompts (tests replace these)
    def exec_dialog(self, dialog: QDialog) -> bool:
        return dialog.exec() == QDialog.DialogCode.Accepted

    def show_error(self, title: str, text: str) -> None:
        QMessageBox.warning(self.window, title, text)

    def confirm(self, title: str, text: str) -> bool:
        return QMessageBox.question(self.window, title, text) == QMessageBox.StandardButton.Yes

    def ask_text(self, title: str, label: str) -> str | None:
        text, ok = QInputDialog.getMultiLineText(self.window, title, label)
        return text if ok else None

    def confirm_send(self, prepared: PreparedRequest) -> bool:
        """The consent dialog: shows exactly what is sent, to whom. True only on Send."""
        from creative_studio.ui.dialogs.ai_assistant_dialog import ConsentDialog
        parent = next((w for w in (self.edit_window, self.assistant) if w is not None and w.isVisible()),
                      self.window)
        dialog = ConsentDialog(prepared, self.context.ai.usage_today(prepared.provider.id), parent)
        return self.exec_dialog(dialog)

    # ---------------------------------------------------------- actions
    def open_providers(self) -> bool:
        from creative_studio.ui.dialogs.ai_providers_dialog import AIProvidersDialog
        parent = next((w for w in (self.edit_window, self.assistant) if w is not None and w.isVisible()),
                      self.window)
        self.exec_dialog(AIProvidersDialog(self, parent))
        return True

    def open_assistant(self) -> bool:
        if self.assistant is None:
            from creative_studio.ui.dialogs.ai_assistant_dialog import AIAssistantWindow
            self.assistant = AIAssistantWindow(self, self.window)
        self.assistant.show()
        self.assistant.raise_()
        self.assistant.activateWindow()
        if not self.context.ai.any_enabled:
            self.status_message.emit("No AI provider is enabled — AI features are optional.")
        return True

    def open_edit(self, media_ids: list[str] | None = None) -> bool:
        """The AI Edit Assistant, with ``media_ids`` (or the library selection) ticked."""
        if not self.context.projects.is_open:
            self.show_error("AI Edit", "Open or create a project first.")
            return False
        if self.edit_window is None:
            from creative_studio.ui.dialogs.ai_edit_window import AIEditWindow
            self.edit_window = AIEditWindow(self, self.window)
        self.edit_window.refresh_footage()
        self.edit_window.select_media(list(media_ids) if media_ids else self.library_selection())
        self.edit_window.show()
        self.edit_window.raise_()
        self.edit_window.activateWindow()
        if not self.context.ai.any_enabled:
            self.status_message.emit("No AI provider is enabled — AI editing is optional.")
        return True

    def add_text(self, style_name: str, text: str) -> str | None:
        """Open the normal text editor pre-filled with ``text``; added only if confirmed."""
        if self.overlays is None or not self.context.projects.is_open:
            self.show_error("Add Text", "Open a project first.")
            return None
        return self.overlays.add_text(style_name, text)
