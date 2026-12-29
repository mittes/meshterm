import asyncio

from textual import on
from textual.app import ComposeResult
from textual.containers import Vertical, VerticalScroll
from textual.css.query import NoMatches
from textual.widget import MountError
from textual.widgets import Button, Collapsible, Input, OptionList, RichLog, Static
from textual.widgets.option_list import Option

from interface_modules.widgets import SafeOptionList
from storage import KIND_CHANNEL, KIND_CONTACT, channel_fingerprint


class MeshSidebar(Vertical):
    """Left sidebar with a search field and collapsible channel/contact/repeater lists.

    The lists are rendered from the client's in-memory state. Status
    notifications trigger immediate refreshes on connect/disconnect, while
    timers pick up message/advert changes; the search field filters all three
    lists by name.

    Renders are diff-based: each list caches its option prompts by key and
    remembers the signature of the last render. Unchanged polls (the common
    case) skip all UI work; when only labels change (e.g. a new unread badge)
    the options are updated in place instead of being rebuilt, so the lists
    don't flicker.
    """

    def __init__(self, client):
        super().__init__()
        self.client = client
        # Serialises renders so overlapping triggers (search typing, timers)
        # cannot interleave and duplicate options.
        self._render_lock = asyncio.Lock()
        # Diff-render state: key -> rendered prompt, plus the signature of
        # the last render per list for cheap change detection.
        self._channel_cache: dict[str, str] = {}
        self._contact_cache: dict[str, str] = {}
        self._repeater_cache: dict[str, str] = {}
        self._favorite_contact_cache: dict[str, str] = {}
        self._favorite_repeater_cache: dict[str, str] = {}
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
        yield Input(placeholder="Search", id="search", classes="input", compact=True)
        with VerticalScroll():
            # Favorites get their own always-visible section so they stay
            # reachable while the collapsible lists below are collapsed
            # (the default). Contacts and repeaters are split into two
            # sub-lists, each hidden while empty.
            with Vertical(id="favorites"):
                yield Static("★ favorites", id="favorites-title")
                with Vertical(id="favorites-contacts"):
                    yield Static("contacts", id="favorites-contacts-title")
                    yield SafeOptionList(id="favorite-contacts")
                with Vertical(id="favorites-repeaters"):
                    yield Static("repeaters", id="favorites-repeaters-title")
                    yield SafeOptionList(id="favorite-repeaters")
            with Collapsible(
                title="channels",
                id="channels-collapse",
                collapsed=False,
            ):
                yield SafeOptionList(id="channel-list")
            with Collapsible(
                title="contacts",
                id="contacts-collapse",
                collapsed=True,
            ):
                yield SafeOptionList(id="contact-list")
            with Collapsible(
                title="repeaters",
                id="repeaters-collapse",
                collapsed=True,
            ):
                yield SafeOptionList(id="repeater-list")

    def on_mount(self) -> None:
        # Keep the favorites section hidden until the first render fills it
        # (render_contacts_and_repeaters toggles it back on).
        try:
            self.query_one("#favorites", Vertical).styles.display = "none"
        except NoMatches:
            pass
        # Immediate first render, plus instant refresh on connect/disconnect.
        self.client.add_status_listener(self._on_status)
        self.run_worker(self._refresh_from_status(), group="sidebar_status", exclusive=True)
        # Keep the lists fresh between status changes: channels/unread badges
        # change when messages arrive, contacts/repeaters after adverts.
        self.set_interval(3.0, self.render_channels)
        self.set_interval(3.0, self.render_contacts_and_repeaters)
        self.set_interval(30.0, self.update_contacts_and_repeaters)

    def on_unmount(self) -> None:
        self.client.remove_status_listener(self._on_status)

    def _on_status(self, status, message) -> None:
        """Radio connection changed: refresh lists immediately."""
        if status in ("connected", "disconnected"):
            self.run_worker(self._refresh_from_status(), group="sidebar_status", exclusive=True)

    async def _refresh_from_status(self) -> None:
        await self.render_channels()
        await self.render_contacts_and_repeaters()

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

    async def _apply_rows(self, container: OptionList, rows, prompts: dict[str, str]) -> None:
        """Patch `container` so it shows `rows`, reusing cached options.

        `rows` is a list of (key, prompt) tuples in the desired order, where
        key doubles as the option ID. When the keys and their order are
        unchanged, only the options whose prompt actually changed are updated
        in place — no rebuild, so the list keeps its scroll position and
        doesn't flicker. Otherwise the list is rebuilt from scratch.
        """
        desired = tuple(row[0] for row in rows)
        if desired == tuple(prompts):
            for key, prompt in rows:
                if prompts[key] != prompt:
                    prompts[key] = prompt
                    container.replace_option_prompt(key, prompt)
            return
        container.set_options([Option(prompt, id=key) for key, prompt in rows])
        prompts.clear()
        prompts.update(dict(rows))

    async def render_channels(self) -> None:
        async with self._render_lock:
            # Shutting down: the widget may detach mid-render, so bail out
            # early and tolerate MountError/NoMatches from the awaits below.
            if not self.is_attached:
                return
            try:
                container = self.query_one("#channel-list", OptionList)

                store = self.client.store
                fav_channels = set(store.favorite_keys()[KIND_CHANNEL]) if store else set()

                # (rank, key, prompt); rank sorts favorites first.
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
                    prompt = f"{star}{prefix}{name}"
                    rows.append((0 if is_fav else 1, f"channel:{idx}", prompt))

                rows.sort(key=lambda row: row[0])
                sig = tuple((key, prompt, rank) for rank, key, prompt in rows)
                if sig == self._channel_sig:
                    return  # nothing changed since the last render
                await self._apply_rows(
                    container,
                    [(key, prompt) for _, key, prompt in rows],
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
                contacts_list = self.query_one("#contact-list", OptionList)
                repeaters_list = self.query_one("#repeater-list", OptionList)
                favorites_contacts_list = self.query_one("#favorite-contacts", OptionList)
                favorites_repeaters_list = self.query_one("#favorite-repeaters", OptionList)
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
                    self.client.contacts.values(), key=lambda c: c.get("last_advert", 0), reverse=True
                ):
                    name = contact.get("adv_name") or "Unknown"
                    if not self._matches(name):
                        continue
                    public_key = contact.get("public_key")
                    if not public_key:
                        # No key means we can't open a chat with it — skip
                        # instead of mounting an option that crashes on click.
                        continue
                    prefix = public_key[:12].lower()
                    unread = len(self.client.contacts_messages.get(prefix, []))
                    unread_prefix = f"[red]({unread})[/red] " if unread else ""
                    is_fav = prefix in fav_contacts
                    star = "[yellow]★[/yellow] " if is_fav else ""
                    if contact.get("type") == 1:
                        prompt = f"{star}{unread_prefix}{name}"
                        row = (0 if is_fav else 1, f"contact:{public_key}", prompt)
                        contacts.append(row)
                        if is_fav:
                            # Always-visible copy while the contact list
                            # itself is collapsed.
                            favorite_contacts.append(row)
                    elif contact.get("type") == 2:
                        # Repeaters are contacts: same favorite key, and the
                        # list is sorted favorites-first like the other two.
                        prompt = f"{star}{name}"
                        row = (0 if is_fav else 1, f"repeater:{public_key}", prompt)
                        repeaters.append(row)
                        if is_fav:
                            # Favorite repeaters get their own sub-list in
                            # the always-visible favorites section.
                            favorite_repeaters.append(row)

                contacts.sort(key=lambda row: row[0])
                repeaters.sort(key=lambda row: row[0])
                favorite_contacts.sort(key=lambda row: (row[0], row[1]))
                favorite_repeaters.sort(key=lambda row: (row[0], row[1]))

                contact_sig = tuple((key, prompt, rank) for rank, key, prompt in contacts)
                repeater_sig = tuple((key, prompt, rank) for rank, key, prompt in repeaters)
                favorite_contact_sig = tuple((key, prompt, rank) for rank, key, prompt in favorite_contacts)
                favorite_repeater_sig = tuple((key, prompt, rank) for rank, key, prompt in favorite_repeaters)
                if (
                    contact_sig == self._contact_sig
                    and repeater_sig == self._repeater_sig
                    and favorite_contact_sig == self._favorite_contact_sig
                    and favorite_repeater_sig == self._favorite_repeater_sig
                ):
                    return  # nothing changed since the last render
                await self._apply_rows(
                    contacts_list,
                    [(key, prompt) for _, key, prompt in contacts],
                    self._contact_cache,
                )
                await self._apply_rows(
                    repeaters_list,
                    [(key, prompt) for _, key, prompt in repeaters],
                    self._repeater_cache,
                )
                await self._apply_rows(
                    favorites_contacts_list,
                    [(key, prompt) for _, key, prompt in favorite_contacts],
                    self._favorite_contact_cache,
                )
                await self._apply_rows(
                    favorites_repeaters_list,
                    [(key, prompt) for _, key, prompt in favorite_repeaters],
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
