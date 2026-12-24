import asyncio

from textual import on
from textual.app import ComposeResult
from textual.containers import VerticalScroll
from textual.css.query import NoMatches
from textual.widget import MountError
from textual.widgets import Button,Input,Collapsible,RichLog,Rule

from storage import KIND_CHANNEL, KIND_CONTACT, channel_fingerprint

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
        yield Button("Trace", id="trace", classes="button", compact=True)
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
        # Re-render contacts too: unread badges change when messages arrive,
        # not just when adverts update the contact book.
        self.set_interval(3.0, self.render_contacts_and_repeaters)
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
            # Shutting down: the widget may detach mid-render, so bail out
            # early and tolerate MountError/NoMatches from the awaits below.
            if not self.is_attached:
                return
            try:
                container = self.query_one("#channel-list", VerticalScroll)
                await container.remove_children()

                store = self.client.store
                fav_channels = set(store.favorite_keys()[KIND_CHANNEL]) if store else set()

                rows = []
                for channel in self.client.channels.values():
                    name = channel.get("channel_name") or "Unknown"
                    if not self._matches(name):
                        continue
                    idx = channel.get("channel_idx")
                    unread = len(self.client.channels_messages.get(idx, []))
                    prefix = f"[red]({unread})[/red] " if unread else ""
                    secret = channel.get("channel_secret") or b""
                    is_fav = bool(secret) and channel_fingerprint(secret) in fav_channels
                    star = "[yellow]★[/yellow] " if is_fav else ""
                    button = Button(f"{star}{prefix}{name}", name=str(idx), classes="channel_click", compact=True)
                    rows.append((0 if is_fav else 1, button))

                if rows:
                    rows.sort(key=lambda row: row[0])
                    await container.mount(*[button for _, button in rows])
            except (MountError, NoMatches):
                pass  # App shut down mid-render

    async def render_contacts_and_repeaters(self) -> None:
        async with self._render_lock:
            # See render_channels: tolerate teardown racing an in-flight render.
            if not self.is_attached:
                return
            try:
                contacts_list = self.query_one("#contact-list", VerticalScroll)
                repeaters_list = self.query_one("#repeater-list", VerticalScroll)
                await contacts_list.remove_children()
                await repeaters_list.remove_children()

                contacts = []
                repeaters = []
                store = self.client.store
                fav_contacts = set(store.favorite_keys()[KIND_CONTACT]) if store else set()
                for contact in sorted(
                    self.client.contacts.values(),
                    key=lambda c: c.get("last_advert", 0),
                    reverse=True
                    ):
                    name = contact.get("adv_name") or "Unknown"
                    if not self._matches(name):
                        continue
                    public_key = contact.get("public_key")
                    if not public_key:
                        # No key means we can't open a chat with it — skip
                        # instead of mounting a button that crashes on click.
                        continue
                    prefix = public_key[:12].lower()
                    unread = len(self.client.contacts_messages.get(prefix, []))
                    unread_prefix = f"[red]({unread})[/red] " if unread else ""
                    is_fav = prefix in fav_contacts
                    star = "[yellow]★[/yellow] " if is_fav else ""
                    if contact.get("type") == 1:
                        contacts.append((0 if is_fav else 1, Button(f"{star}{unread_prefix}{name}", name=public_key, classes="contact_click", compact=True)))
                    elif contact.get("type") == 2:
                        # Repeaters are contacts: same favorite key, and the
                        # list is sorted favorites-first like the other two.
                        repeaters.append((0 if is_fav else 1, Button(f"{star}{name}", name=f"repeater_{public_key}", classes="repeater_click", compact=True)))

                if contacts:
                    contacts.sort(key=lambda row: row[0])
                    await contacts_list.mount(*[button for _, button in contacts])
                if repeaters:
                    repeaters.sort(key=lambda row: row[0])
                    await repeaters_list.mount(*[button for _, button in repeaters])
            except (MountError, NoMatches):
                pass  # App shut down mid-render

    async def update_contacts_and_repeaters(self) -> None:
        await self.client.load_contacts()
        await self.render_contacts_and_repeaters()