import asyncio

from textual import on
from textual.app import ComposeResult
from textual.containers import Vertical,VerticalScroll
from textual.css.query import NoMatches
from textual.widget import MountError
from textual.widgets import Button,Input,Collapsible,RichLog,Rule,Static

from storage import KIND_CHANNEL, KIND_CONTACT, channel_fingerprint

class MeshSidebar(Vertical):
    """Left sidebar with a search field and collapsible channel/contact/repeater lists.

    The lists are rendered from the client's in-memory state. Timers keep that
    state fresh; the search field filters all three lists by name.

    Renders are diff-based: each list caches its buttons by key and remembers
    the signature of the last render. Unchanged polls (the common case) skip
    all UI work; when only labels change (e.g. a new unread badge) the buttons
    are updated in place instead of being torn down and remounted, so the
    lists don't flicker.
    """

    def __init__(self, client):
        super().__init__()
        self.client = client
        # Serialises renders so overlapping triggers (search typing, timers)
        # cannot interleave remove_children/mount and duplicate buttons.
        self._render_lock = asyncio.Lock()
        # Diff-render state: key -> (button, rendered label), plus the
        # signature of the last render per list for cheap change detection.
        self._channel_cache: dict[str, tuple[Button, str]] = {}
        self._contact_cache: dict[str, tuple[Button, str]] = {}
        self._repeater_cache: dict[str, tuple[Button, str]] = {}
        self._favorite_contact_cache: dict[str, tuple[Button, str]] = {}
        self._favorite_repeater_cache: dict[str, tuple[Button, str]] = {}
        self._channel_sig = None
        self._contact_sig = None
        self._repeater_sig = None
        self._favorite_contact_sig = None
        self._favorite_repeater_sig = None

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
        with VerticalScroll():
            # Favorites get their own always-visible section so they stay
            # reachable while the collapsible lists below are collapsed
            # (the default). Contacts and repeaters are split into two
            # sub-lists, each hidden while empty.
            with Vertical(id="favorites"):
                yield Static("★ favorites", id="favorites-title")
                with Vertical(id="favorites-contacts"):
                    yield Static("contacts", id="favorites-contacts-title")
                    yield Vertical(id="favorite-contacts")
                with Vertical(id="favorites-repeaters"):
                    yield Static("repeaters", id="favorites-repeaters-title")
                    yield Vertical(id="favorite-repeaters")
            with Collapsible(title="channels", id="channels-collapse", collapsed=False,):
                yield Vertical(id="channel-list")
            with Collapsible(title="contacts", id="contacts-collapse", collapsed=True,):
                yield Vertical(id="contact-list")
            with Collapsible(title="repeaters", id="repeaters-collapse", collapsed=True,):
                yield Vertical(id="repeater-list")

    def on_mount(self) -> None:
        # Keep the favorites section hidden until the first render fills it
        # (render_contacts_and_repeaters toggles it back on).
        try:
            self.query_one("#favorites", Vertical).styles.display = "none"
        except NoMatches:
            pass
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
        # Auto-expand the contact/repeater lists while searching so matches
        # become visible without manual clicks; collapse them again once the
        # search field is emptied.
        searching = bool(event.value.strip())
        for collapsible_id in ("#contacts-collapse", "#repeaters-collapse"):
            try:
                self.query_one(collapsible_id, Collapsible).collapsed = not searching
            except NoMatches:
                pass
        await self.render_channels()
        await self.render_contacts_and_repeaters()

    def _matches(self, name: str) -> bool:
        query = self.query_one("#search", Input).value.strip().lower()
        return not query or query in name.lower()

    async def _apply_rows(self, container: Vertical, rows, cache) -> None:
        """Patch `container` so it shows `rows`, reusing cached buttons.

        `rows` is a list of (key, label, name, classes) tuples in the desired
        mount order. When the keys and their order are unchanged, only the
        buttons whose label actually changed are updated in place — no
        remove/mount, so the list keeps its scroll position and doesn't
        flicker. Otherwise the list is rebuilt from scratch.
        """
        desired = tuple(row[0] for row in rows)
        if desired == tuple(cache):
            for key, label, _name, _classes in rows:
                button, cached_label = cache[key]
                if cached_label != label:
                    button.label = label
                    cache[key] = (button, label)
            return
        await container.remove_children()
        cache.clear()
        for key, label, name, classes in rows:
            cache[key] = (Button(label, name=name, classes=classes, compact=True), label)
        if cache:
            await container.mount(*[button for button, _ in cache.values()])

    async def render_channels(self) -> None:
        async with self._render_lock:
            # Shutting down: the widget may detach mid-render, so bail out
            # early and tolerate MountError/NoMatches from the awaits below.
            if not self.is_attached:
                return
            try:
                container = self.query_one("#channel-list", Vertical)

                store = self.client.store
                fav_channels = set(store.favorite_keys()[KIND_CHANNEL]) if store else set()

                # (rank, key, label, name, classes); rank sorts favorites first.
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
                    label = f"{star}{prefix}{name}"
                    rows.append((0 if is_fav else 1, str(idx), label, str(idx), "channel_click"))

                rows.sort(key=lambda row: row[0])
                sig = tuple((key, label, rank) for rank, key, label, _, _ in rows)
                if sig == self._channel_sig:
                    return  # nothing changed since the last render
                await self._apply_rows(
                    container,
                    [(key, label, name, classes) for _, key, label, name, classes in rows],
                    self._channel_cache,
                )
                self._channel_sig = sig
            except (MountError, NoMatches):
                pass  # App shut down mid-render

    async def render_contacts_and_repeaters(self) -> None:
        async with self._render_lock:
            # See render_channels: tolerate teardown racing an in-flight render.
            if not self.is_attached:
                return
            try:
                contacts_list = self.query_one("#contact-list", Vertical)
                repeaters_list = self.query_one("#repeater-list", Vertical)
                favorites_contacts_list = self.query_one("#favorite-contacts", Vertical)
                favorites_repeaters_list = self.query_one("#favorite-repeaters", Vertical)
                favorites_section = self.query_one("#favorites", Vertical)
                favorites_contacts_section = self.query_one("#favorites-contacts", Vertical)
                favorites_repeaters_section = self.query_one("#favorites-repeaters", Vertical)

                store = self.client.store
                fav_contacts = set(store.favorite_keys()[KIND_CONTACT]) if store else set()
                contacts = []
                repeaters = []
                favorite_contacts = []
                favorite_repeaters = []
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
                        label = f"{star}{unread_prefix}{name}"
                        row = (0 if is_fav else 1, public_key, label, public_key, "contact_click")
                        contacts.append(row)
                        if is_fav:
                            # Always-visible copy while the contact list
                            # itself is collapsed.
                            favorite_contacts.append(row)
                    elif contact.get("type") == 2:
                        # Repeaters are contacts: same favorite key, and the
                        # list is sorted favorites-first like the other two.
                        label = f"{star}{name}"
                        row = (0 if is_fav else 1, public_key, label, f"repeater_{public_key}", "repeater_click")
                        repeaters.append(row)
                        if is_fav:
                            # Favorite repeaters get their own sub-list in
                            # the always-visible favorites section.
                            favorite_repeaters.append(row)

                contacts.sort(key=lambda row: row[0])
                repeaters.sort(key=lambda row: row[0])
                favorite_contacts.sort(key=lambda row: (row[0], row[3]))
                favorite_repeaters.sort(key=lambda row: (row[0], row[3]))

                contact_sig = tuple((key, label, rank) for rank, key, label, _, _ in contacts)
                repeater_sig = tuple((key, label, rank) for rank, key, label, _, _ in repeaters)
                favorite_contact_sig = tuple((key, label, rank) for rank, key, label, _, _ in favorite_contacts)
                favorite_repeater_sig = tuple((key, label, rank) for rank, key, label, _, _ in favorite_repeaters)
                if (
                    contact_sig == self._contact_sig
                    and repeater_sig == self._repeater_sig
                    and favorite_contact_sig == self._favorite_contact_sig
                    and favorite_repeater_sig == self._favorite_repeater_sig
                ):
                    return  # nothing changed since the last render
                await self._apply_rows(
                    contacts_list,
                    [(key, label, name, classes) for _, key, label, name, classes in contacts],
                    self._contact_cache,
                )
                await self._apply_rows(
                    repeaters_list,
                    [(key, label, name, classes) for _, key, label, name, classes in repeaters],
                    self._repeater_cache,
                )
                await self._apply_rows(
                    favorites_contacts_list,
                    [(key, label, name, classes) for _, key, label, name, classes in favorite_contacts],
                    self._favorite_contact_cache,
                )
                await self._apply_rows(
                    favorites_repeaters_list,
                    [(key, label, name, classes) for _, key, label, name, classes in favorite_repeaters],
                    self._favorite_repeater_cache,
                )
                # Hide empty sub-lists, and the whole section when there are
                # no favorites at all.
                favorites_contacts_section.styles.display = "block" if favorite_contacts else "none"
                favorites_repeaters_section.styles.display = "block" if favorite_repeaters else "none"
                favorites_section.styles.display = "block" if (favorite_contacts or favorite_repeaters) else "none"
                self._contact_sig = contact_sig
                self._repeater_sig = repeater_sig
                self._favorite_contact_sig = favorite_contact_sig
                self._favorite_repeater_sig = favorite_repeater_sig
            except (MountError, NoMatches):
                pass  # App shut down mid-render

    async def update_contacts_and_repeaters(self) -> None:
        await self.client.load_contacts()
        await self.render_contacts_and_repeaters()