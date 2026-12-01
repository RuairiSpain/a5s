"""The two screens every change goes through: the form, then the confirmation."""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.markup import escape
from textual.screen import ModalScreen
from textual.widgets import Button, Checkbox, Input, OptionList, Select, Static, TextArea
from textual.widgets.option_list import Option

from .api import Change, Field, PluginError
from .redact import redact
from .widgets import clean
from .writes import az_command

# Longer previews are cut so the screen stays usable. The full body is sent.
PREVIEW_LINES = 400


def label(text: str, classes: str = "") -> Static:
    return Static(clean(text), markup=False, classes=classes)


def convert(field: Field, raw: Any) -> Any:
    """A form value in the type the field asks for, or a PluginError."""
    if field.kind == "bool":
        return bool(raw)
    text = "" if raw is None or raw is Select.NULL else str(raw)
    if field.kind != "multiline":
        text = text.strip()
    if not text.strip():
        if field.required:
            raise PluginError(f"{field.label} is required")
        return None if field.kind in ("int", "number") else ""
    if field.kind in ("int", "number"):
        try:
            return int(text) if field.kind == "int" else float(text)
        except ValueError:
            kind = "a whole number" if field.kind == "int" else "a number"
            raise PluginError(f"{field.label} must be {kind}") from None
    return text


class MenuScreen(ModalScreen[str]):
    """The changes that apply to the selected row. Returns a key, or ""."""

    BINDINGS = [Binding("escape", "cancel", "Close")]

    def __init__(self, title: str, entries: Sequence[tuple[str, str]], note: str = "") -> None:
        super().__init__()
        self.heading = title
        self.entries = list(entries)
        self.note = note

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog menu"):
            yield label(self.heading, "dialog-title")
            if self.note:
                yield label(self.note, "warning")
            yield OptionList(
                *[Option(escape(clean(f"{k}  {text}")), id=k) for k, text in self.entries]
            )
            yield label("Enter or the letter chooses. Esc closes.", "note")

    def on_mount(self) -> None:
        self.query_one(OptionList).focus()

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        event.stop()
        self.dismiss(event.option.id or "")

    def on_key(self, event) -> None:
        if any(event.key == key for key, _ in self.entries):
            event.stop()
            self.dismiss(event.key)

    def action_cancel(self) -> None:
        self.dismiss("")


class FormScreen(ModalScreen[dict | None]):
    """Collects the values for one operation. Nothing is sent from here."""

    BINDINGS = [
        Binding("escape", "cancel", "Cancel"),
        Binding("ctrl+s", "review", "Review"),
    ]

    def __init__(
        self,
        title: str,
        fields: Sequence[Field],
        warning: str = "",
        values: dict[str, Any] | None = None,
    ) -> None:
        super().__init__()
        self.heading = title
        self.fields = list(fields)
        self.warning = warning
        self.values = values or {}

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield label(self.heading, "dialog-title")
            if self.warning:
                yield label(self.warning, "warning")
            with VerticalScroll(classes="dialog-body"):
                for field in self.fields:
                    yield from self._field(field)
            yield label("", "error form-error")
            with Horizontal(classes="buttons"):
                yield Button("Cancel", id="cancel")
                yield Button("Review (Ctrl+S)", id="review", variant="primary")

    def _field(self, field: Field) -> ComposeResult:
        value = self.values.get(field.id, field.default)
        text = "" if value is None else clean(value)
        name = f"field-{field.id}"
        hint = "" if field.required or field.kind == "bool" else " (optional)"
        if field.kind == "bool":
            yield Checkbox(escape(clean(field.label)), bool(value), id=name)
        else:
            yield label(field.label + hint, "field-label")
            if field.kind == "choice":
                choices = [clean(c) for c in field.choices]
                if text and text not in choices:
                    choices.insert(0, text)
                yield Select(
                    [(escape(c), c) for c in choices],
                    value=text or Select.NULL,
                    allow_blank=not text,
                    id=name,
                )
            elif field.kind == "multiline":
                yield TextArea(text, id=name, soft_wrap=True, classes="field-text")
            else:
                yield Input(text, id=name, select_on_focus=False)
        if field.help:
            yield label(field.help, "note")

    def on_mount(self) -> None:
        if self.fields:
            self.query_one(f"#field-{self.fields[0].id}").focus()
        else:
            self.query_one("#review").focus()

    def _raw(self, field: Field) -> Any:
        widget = self.query_one(f"#field-{field.id}")
        return widget.text if isinstance(widget, TextArea) else widget.value

    def action_review(self) -> None:
        try:
            values = {f.id: convert(f, self._raw(f)) for f in self.fields}
        except PluginError as exc:
            self.query_one(".form-error", Static).update(clean(exc))
            return
        self.dismiss(values)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        event.stop()
        self.focus_next()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        if event.button.id == "review":
            self.action_review()
        else:
            self.dismiss(None)

    def action_cancel(self) -> None:
        self.dismiss(None)


def preview(change: Change) -> str:
    lines = [f"{change.method} {change.url}"]
    if change.params:
        lines.append("Query: " + "&".join(f"{k}={v}" for k, v in change.params.items()))
    lines += [f"{k}: {v}" for k, v in (change.headers or {}).items()]
    if change.body is not None:
        lines += ["", *json.dumps(redact(change.body), indent=2, default=str).splitlines()]
    if len(lines) > PREVIEW_LINES:
        lines = [*lines[:PREVIEW_LINES], f"... {len(lines) - PREVIEW_LINES} more lines"]
    return "\n".join(lines)


class ConfirmScreen(ModalScreen[str]):
    """Shows the exact request. Returns "apply", "back" or ""."""

    BINDINGS = [
        Binding("escape", "cancel", "Cancel"),
        Binding("y", "copy", "Copy az command"),
    ]

    def __init__(
        self, change: Change, confirm_name: str = "", warning: str = "", can_edit: bool = False
    ) -> None:
        super().__init__()
        self.change = change
        self.confirm_name = confirm_name
        self.warning = warning
        self.can_edit = can_edit

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield label(self.change.summary, "dialog-title")
            if self.warning:
                yield label(self.warning, "warning")
            with VerticalScroll(classes="dialog-body"):
                yield label(preview(self.change))
            yield label("y copies this as an az rest command. Secrets are hidden.", "note")
            if self.confirm_name:
                yield label(f"Type {self.confirm_name} to confirm", "field-label")
                yield Input(id="confirm-name", select_on_focus=False)
            with Horizontal(classes="buttons"):
                yield Button("Cancel", id="cancel")
                if self.can_edit:
                    yield Button("Back", id="back")
                yield Button(
                    "Apply",
                    id="apply",
                    variant="error" if self.change.method == "DELETE" else "warning",
                    disabled=bool(self.confirm_name),
                )

    def on_mount(self) -> None:
        # Enter on a freshly opened dialog must never apply the change.
        self.query_one("#confirm-name" if self.confirm_name else "#cancel").focus()

    def on_input_changed(self, event: Input.Changed) -> None:
        event.stop()
        self.query_one("#apply", Button).disabled = event.value != self.confirm_name

    def on_input_submitted(self, event: Input.Submitted) -> None:
        event.stop()
        if event.value == self.confirm_name:
            self.query_one("#apply").focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        pressed = event.button.id
        self.dismiss(pressed if pressed in ("apply", "back") else "")

    def action_copy(self) -> None:
        self.app.copy_to_clipboard(az_command(self.change))
        self.notify("Copied the az rest command", markup=False)

    def action_cancel(self) -> None:
        self.dismiss("")
