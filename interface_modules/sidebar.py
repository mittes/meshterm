import asyncio

from textual import on
from textual.app import ComposeResult
from textual.containers import VerticalScroll
from textual.widgets import Button,Input,Collapsible,RichLog

class MeshSidebar(VerticalScroll):
    """Left sidebar with a search field and collapsible channel/contact/repeater lists.

    The lists are rendered from the client's in-memory state. Timers keep that
    state fresh; the search field filters all three lists by name.
    """

    def __init__(self, client):
        super().__init__()
        self.client = client
        # Serialises renders so overlapping triggers (search typing, timers)
        # cannot interleave remove_children/mount and duplicate buttons.
        self._render_lock = asyncio.Lock()

    def debug(self, message):
        log = self.app.query_one("#debug_log", RichLog)
        log.write(str(message))

    def compose(self) -> ComposeResult:
        yield Button("Add Channel/Contact", id="add", classes="button", compact=True)
        yield Input(
            placeholder="Search",
            id="search",
            classes="input",
            compact=True
        )
        with Collapsible(title="channels", collapsed=False,):
            yield VerticalScroll(id="channel-list")
        with Collapsible(title="contacts", collapsed=False,):
            yield VerticalScroll(id="contact-list")
        with Collapsible(title="repeaters", collapsed=False,):
            yield VerticalScroll(id="repeater-list")

    def on_mount(self) -> None:
        # First render shortly after start, then keep the lists fresh.
        # Channels change often; contacts/repeaters only after adverts.
        self.set_timer(2.0, self.render_channels)
        self.set_timer(2.0, self.update_contacts_and_repeaters)
        self.set_interval(3.0, self.render_channels)
        self.set_interval(30.0, self.update_contacts_and_repeaters)

    @on(Input.Changed, "#search")
    async def on_search_changed(self, event: Input.Changed) -> None:
        await self.render_channels()
        await self.render_contacts_and_repeaters()

    def _matches(self, name: str) -> bool:
        query = self.query_one("#search", Input).value.strip().lower()
        return not query or query in name.lower()

    async def render_channels(self) -> None:
        async with self._render_lock:
            container = self.query_one("#channel-list", VerticalScroll)
            await container.remove_children()

            buttons = []
            for channel in self.client.channels.values():
                name = channel.get("channel_name") or "Unknown"
                if not self._matches(name):
                    continue
                idx = channel.get("channel_idx")
                unread = len(self.client.channels_messages.get(idx, []))
                prefix = f"[red]({unread})[/red] " if unread else ""
                buttons.append(Button(f"{prefix}{name}", name=str(idx), classes="channel_click", compact=True))

            if buttons:
                await container.mount(*buttons)

    async def render_contacts_and_repeaters(self) -> None:
        async with self._render_lock:
            contacts_list = self.query_one("#contact-list", VerticalScroll)
            repeaters_list = self.query_one("#repeater-list", VerticalScroll)
            await contacts_list.remove_children()
            await repeaters_list.remove_children()

            contacts = []
            repeaters = []
            for contact in sorted(
                self.client.contacts.values(),
                key=lambda c: c.get("last_advert", 0),
                reverse=True
                ):
                name = contact.get("adv_name") or "Unknown"
                if not self._matches(name):
                    continue
                public_key = contact.get("public_key")
                if contact.get("type") == 1:
                    contacts.append(Button(name, name=public_key, classes="contact_click", compact=True))
                elif contact.get("type") == 2:
                    repeaters.append(Button(name, name=f"repeater_{public_key}", classes="repeater_click", compact=True))

            if contacts:
                await contacts_list.mount(*contacts)
            if repeaters:
                await repeaters_list.mount(*repeaters)

    async def update_contacts_and_repeaters(self) -> None:
        await self.client.load_contacts()
        await self.render_contacts_and_repeaters()