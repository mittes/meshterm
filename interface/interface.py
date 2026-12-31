# screens
from pathlib import Path

from textual import events, on
from textual.app import App, ComposeResult
from textual.containers import Horizontal, Vertical
from textual.css.query import NoMatches
from textual.theme import Theme
from textual.widgets import (
    Button,
    OptionList,
    Static,
    Tab,
    TabbedContent,
    TabPane,
)
from textual.widgets._tabbed_content import ContentTabs

from interface.sidebar import MeshSidebar
from meshcore_client import MeshCoreClient
from screens.add_contact import AddContact
from screens.Channel_chat import Channel_chat
from screens.Contact_chat import Contact_chat
from screens.radio import Radio
from screens.repeater import Repeater
from screens.Settings import Settings
from screens.trace import Trace

matrix_theme = Theme(
    name="matrix",
    primary="#00FF41",  # Klassisk Matrix-fosforgrön
    secondary="#008F11",  # Mörkare digitalgrön
    accent="#39FF14",  # Neongrön för fokus och markeringar
    foreground="#00FF41",  # Grön standardtext
    background="#050805",  # Nästan kolsvart med en uns grönt
    surface="#0A140A",  # Mörkgrön yta för containrar/kort
    panel="#102110",  # Något ljusare paneler och sidofält
    boost="#003B00",  # Subtil highlight-bakgrund
    success="#00FF41",
    warning="#ADFF2F",  # Gulgrön varning
    error="#FF3131",  # Kontrasterande rött för fel
    dark=True,
    variables={
        "block-cursor-background": "#00FF41",
        "block-cursor-foreground": "#050805",
        "border": "#008F11",
        "border-blurred": "#003B00",
        "footer-key-foreground": "#39FF14",
        "input-selection-background": "#008F11 50%",
    },
)


_original_activate_tab = ContentTabs._activate_tab


def _activate_tab_if_present(self: ContentTabs, tab: Tab) -> None:
    """Ignore activations of tabs that have already been removed.

    Clicking a tab's close glyph posts ``Tab.Clicked`` on the tab label and
    runs the close action in the same dispatch. Because the click bubbles
    from the tab's pump to the ``Tabs`` pump, the pane can be removed before
    the bubbled click is handled; ``Tabs.validate_active`` then raises
    ``ValueError: No Tab with id ...``. Skipping stale activations fixes the
    race regardless of message ordering (including rapid double-clicks).

    Args:
        self: The ``ContentTabs`` instance.
        tab: The tab that was clicked.
    """
    if tab.id and self.query(f"#tabs-list > #{tab.id}"):
        _original_activate_tab(self, tab)


# Textual 8.2.8 compatibility shim for the close-tab click race above.
ContentTabs._activate_tab = _activate_tab_if_present


class MeshHeader(Horizontal):
    def compose(self) -> ComposeResult:
        yield Static(" ✆ MeshTerm", id="title", classes="title")
        yield Static("[red]⬤[/red] Radio not connected", id="status", classes="status")
        yield Button("((•))", id="Button_advert", classes="button", compact=True, tooltip="Advert (zero-hop)")
        yield Button("!((•))!", id="Button_flood_advert", classes="button", compact=True, tooltip="Flood advert")
        yield Button("Settings", id="Button_settings", classes="button", compact=True)

    @on(events.Click, "#title")
    def title_clicked(self) -> None:
        # Clicking the app title opens the command palette (same as ctrl+p).
        self.app.action_command_palette()


class MeshMain(Vertical):
    def __init__(self, client):
        super().__init__()
        self.client = client

    def compose(self) -> ComposeResult:
        # Tabs (chat, trace, repeater, ...) are added at runtime.
        yield TabbedContent()


# CSS lives in css/ next to this module and is split by codebase area: base
# reset first, then shell, sidebar, settings, chat, repeater. Paths are
# absolute because Textual resolves relative CSS_PATH entries against this
# module's directory.
_CSS_DIR = Path(__file__).resolve().parent / "css"


class MeshTerm(App):
    CSS_PATH = [
        str(_CSS_DIR / "base.tcss"),
        str(_CSS_DIR / "interface.tcss"),
        str(_CSS_DIR / "sidebar.tcss"),
        str(_CSS_DIR / "settings.tcss"),
        str(_CSS_DIR / "chat.tcss"),
        str(_CSS_DIR / "repeater.tcss"),
        str(_CSS_DIR / "addContact.tcss"),
        str(_CSS_DIR / "trace.tcss"),
        str(_CSS_DIR / "radio.tcss"),
    ]

    def __init__(self, client: MeshCoreClient):
        super().__init__()
        self.client = client

    def compose(self) -> ComposeResult:
        yield MeshHeader()
        with Horizontal():
            yield MeshSidebar(self.client)
            yield MeshMain(self.client)

    def update_connection_status(self, state, message):

        try:
            status = self.query_one("#status", Static)
        except NoMatches:
            return

        name = self.client.node_info.get("name")
        bat = self.client.node_bat.get("level")

        if bat is not None:
            bat = bat / 1000
            battery = f"{bat}V"
        else:
            battery = "Unknown"

        if state == "connected":
            status.update(f"[green]⬤[/green] Radio OK {name} {battery}")

        elif state == "connecting":
            status.update("[yellow]⬤[/yellow] Radio connecting")

        elif state == "checking":
            status.update("[cyan]⬤[/cyan] Radio checking")

        else:
            status.update("[red]⬤[/red] Radio not connected")

        enabled = state in ("connected", "checking")
        for btn_id in (
            "#save_settings",
            "#Save_private",
            "#generate_private",
            "#export_private",
            "#Button_advert",
            "#Button_flood_advert",
        ):
            try:
                self.query_one(btn_id, Button).disabled = not enabled
            except NoMatches:
                pass

    async def on_mount(self):
        self.register_theme(matrix_theme)
        self.client.on_status = self.update_connection_status
        await self.client.start()

    async def on_unmount(self):
        try:
            await self.client.disconnect(shutdown=True)
        finally:
            # Write any debounced history entries still buffered in memory,
            # even if disconnect raises (e.g. the radio link is already dead).
            if self.client.store is not None:
                self.client.store.flush_history()

    async def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id in ("Button_advert", "Button_flood_advert"):
            flood = event.button.id == "Button_flood_advert"
            label = "Flood advert" if flood else "Advert"
            if not self.client.connected:
                self.notify("[red]Not connected[/red]")
                return
            ok = await self.client.send_advert(flood=flood)
            if ok:
                self.notify(f"{label} sent")
            else:
                self.notify(f"[red]Failed to send {label.lower()}[/red]")

        if event.button.id == "Button_settings":
            tabs = self.query_one(TabbedContent)
            if not tabs.query("#settings"):
                new_pane = TabPane(
                    "Settings[@click=app.close_tab('settings')]×[/]", Settings(self.client), id="settings"
                )
                await tabs.add_pane(new_pane)
            # Also switch to the tab if it is already open.
            tabs.active = "settings"

        if event.button.id == "trace":
            tabs = self.query_one(TabbedContent)
            tab_id = "trace"
            if not tabs.query(f"#{tab_id}"):
                new_pane = TabPane(f"Trace[@click=app.close_tab('{tab_id}')]×[/]", Trace(self.client), id=tab_id)
                await tabs.add_pane(new_pane)
            # Also switch to the tab if it is already open.
            tabs.active = tab_id

        if event.button.id == "radio":
            tabs = self.query_one(TabbedContent)
            tab_id = "radio"
            if not tabs.query(f"#{tab_id}"):
                new_pane = TabPane(f"Radio[@click=app.close_tab('{tab_id}')]×[/]", Radio(self.client), id=tab_id)
                await tabs.add_pane(new_pane)
            # Also switch to the tab if it is already open.
            tabs.active = tab_id

        if event.button.id == "add":
            tabs = self.query_one(TabbedContent)
            tab_id = "add_contact"
            if not tabs.query(f"#{tab_id}"):
                new_pane = TabPane(
                    f"Add Channel/Contact[@click=app.close_tab('{tab_id}')]×[/]", AddContact(self.client), id=tab_id
                )
                await tabs.add_pane(new_pane)
            # Also switch to the tab if it is already open.
            tabs.active = tab_id

    @on(OptionList.OptionSelected)
    async def on_option_selected(self, event: OptionList.OptionSelected) -> None:
        # Don't leave the clicked option visually marked afterwards.
        event.option_list.highlighted = None
        """Open the chat/repeater tab for a sidebar option (or favorite).

        Option ids are prefixed with the list they belong to:
        `channel:<idx>`, `contact:<pubkey>`, `repeater:<pubkey>`.
        """
        kind, _, key = (event.option.id or "").partition(":")
        if not kind:
            return
        tabs = self.query_one(TabbedContent)
        if kind == "channel":
            idx = int(key)
            name = await self.client.get_channel_name_by_idx(idx)

            tab_id = f"channel_{idx}"

            if not tabs.query(f"#{tab_id}"):
                new_pane = TabPane(
                    f"{name}[@click=app.close_tab('{tab_id}')]×[/]", Channel_chat(self.client, idx), id=tab_id
                )
                await tabs.add_pane(new_pane)
            # Also switch to the tab if it is already open.
            tabs.active = tab_id
        elif kind == "contact":
            public_key = key
            name = await self.client.get_contact_name_by_pub(public_key)

            tab_id = f"contact_{public_key}"

            if not tabs.query(f"#{tab_id}"):
                new_pane = TabPane(
                    f"{name}[@click=app.close_tab('{tab_id}')]×[/]",
                    Contact_chat(self.client, public_key, name),
                    id=tab_id,
                )
                await tabs.add_pane(new_pane)
            # Also switch to the tab if it is already open.
            tabs.active = tab_id
        elif kind == "repeater":
            public_key = key
            name = await self.client.get_contact_name_by_pub(public_key)

            tab_id = f"repeater_{public_key}"

            if not tabs.query(f"#{tab_id}"):
                new_pane = TabPane(
                    f"{name}[@click=app.close_tab('{tab_id}')]×[/]", Repeater(self.client, public_key), id=tab_id
                )
                await tabs.add_pane(new_pane)
            # Also switch to the tab if it is already open.
            tabs.active = tab_id

    async def action_close_tab(self, pane_id: str) -> None:
        """Triggered when the user clicks the '×' in a tab label."""
        tabs = self.query_one(TabbedContent)
        # Guard against stale or duplicate close requests (e.g. a fast
        # double-click on the '×'): the pane may already be gone.
        if not tabs.query(f"#{pane_id}"):
            return
        tabs.remove_pane(pane_id)
