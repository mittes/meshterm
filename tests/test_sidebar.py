import asyncio
import os
import sys
import types

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from textual.css.query import NoMatches
from textual.widgets import Input, OptionList


class FakeStore:
    """Minimal stand-in for storage.Store, favorites only."""

    def __init__(self, fav_contacts=None, fav_channels=None):
        self._fav = {"contact": fav_contacts or [], "channel": fav_channels or []}

    def favorite_keys(self):
        return self._fav

    def flush_history(self):
        pass


class StubClient:
    def __init__(self):
        self._status_listeners = []
        self.channels = {
            0: {"channel_name": "General", "channel_idx": 0},
            1: {"channel_name": "Local", "channel_idx": 1},
        }
        self.contacts = {
            "aa11": {"public_key": "aa11", "adv_name": "Alice", "type": 1, "last_advert": 2},
            "bb22": {"public_key": "bb22", "adv_name": "Bob", "type": 1, "last_advert": 1},
            "cc33": {"public_key": "cc33", "adv_name": "Relay One", "type": 2, "last_advert": 3},
        }
        self.channels_messages = {0: ["m1", "m2"]}
        # keyed by 12-char pubkey prefix, like the real client
        self.contacts_messages = {"aa11": ["m1", "m2", "m3"]}
        self.store = None
        self.on_status = None

    def add_status_listener(self, callback):
        if callback not in self._status_listeners:
            self._status_listeners.append(callback)
        return callback

    def remove_status_listener(self, callback):
        if callback in self._status_listeners:
            self._status_listeners.remove(callback)

    async def load_contacts(self):
        pass

    async def start(self):
        pass

    async def disconnect(self, shutdown=False):
        pass

    async def get_channel_name_by_idx(self, idx):
        return "General"

    async def get_contact_name_by_pub(self, pub):
        return "X"


def options(app, list_id):
    """Option objects currently shown in a sidebar OptionList."""
    return app.query_one(f"#{list_id}", OptionList).options


async def main():
    from interface.interface import MeshTerm

    client = StubClient()
    app = MeshTerm(client)
    async with app.run_test() as pilot:
        await pilot.pause()

        sidebar = app.query_one("#search")
        assert sidebar is not None

        # initial render happens after 2s timers; force renders now
        mesh_sidebar = app.query_one("MeshSidebar")
        await mesh_sidebar.render_channels()
        await mesh_sidebar.render_contacts_and_repeaters()
        await pilot.pause()

        channels = options(app, "channel-list")
        contacts = options(app, "contact-list")
        repeaters = options(app, "repeater-list")
        print("channels:", len(channels), "contacts:", len(contacts), "repeaters:", len(repeaters))
        assert len(channels) == 2 and len(contacts) == 2 and len(repeaters) == 1

        # default collapse state: channels open, contacts/repeaters collapsed
        from textual.widgets import Collapsible

        assert app.query_one("#channels-collapse", Collapsible).collapsed is False
        assert app.query_one("#contacts-collapse", Collapsible).collapsed is True
        assert app.query_one("#repeaters-collapse", Collapsible).collapsed is True
        # no favorites marked -> favorites section hidden
        assert app.query_one("#favorites").styles.display == "none"

        # unread prefix on channel 0
        ch = channels[0]
        assert "General" in ch.prompt
        assert "(2)" in ch.prompt  # unread prefix

        # unread prefix on contacts, keyed by pubkey prefix
        prompts = {o.id: o.prompt for o in contacts}
        assert "Alice" in prompts["contact:aa11"], prompts
        assert "(3)" in prompts["contact:aa11"], prompts
        assert prompts["contact:bb22"] == "Bob", prompts  # no unread -> no prefix

        # filter; searching auto-expands the collapsed lists
        search = app.query_one("#search", Input)
        search.value = "ali"
        await mesh_sidebar.on_search_changed(types.SimpleNamespace(value="ali"))
        await pilot.pause()
        channels = options(app, "channel-list")
        contacts = options(app, "contact-list")
        repeaters = options(app, "repeater-list")
        print(
            "after filter 'ali' -> channels:", len(channels), "contacts:", len(contacts), "repeaters:", len(repeaters)
        )
        assert len(channels) == 0 and len(contacts) == 1 and len(repeaters) == 0
        assert app.query_one("#contacts-collapse", Collapsible).collapsed is False
        assert app.query_one("#repeaters-collapse", Collapsible).collapsed is False

        # clear filter -> lists collapse again
        search.value = ""
        await mesh_sidebar.on_search_changed(types.SimpleNamespace(value=""))
        await pilot.pause()
        assert len(options(app, "channel-list")) == 2
        assert len(options(app, "contact-list")) == 2
        assert len(options(app, "repeater-list")) == 1
        assert app.query_one("#contacts-collapse", Collapsible).collapsed is True
        assert app.query_one("#repeaters-collapse", Collapsible).collapsed is True

        # clicking a contact still carries the right identity payload
        first = options(app, "contact-list")[0]
        print("contact option id:", first.id, "prompt:", first.prompt)
        assert first.id == "contact:aa11"

        # --- diff-based rendering ---
        # 1. Unchanged data: same option objects, zero UI work.
        before = {o.id: o for o in options(app, "contact-list")}
        await mesh_sidebar.render_channels()
        await mesh_sidebar.render_contacts_and_repeaters()
        await pilot.pause()
        after = {o.id: o for o in options(app, "contact-list")}
        assert all(before[k] is after[k] for k in before), "options should be reused"
        print("unchanged render: same option objects")

        # 2. Label-only change (new unread) updates the option in place.
        client.contacts_messages["bb22"] = ["m"]
        await mesh_sidebar.render_contacts_and_repeaters()
        await pilot.pause()
        cl = app.query_one("#contact-list", OptionList)
        bob = cl.get_option("contact:bb22")
        assert bob is before["contact:bb22"], "label change must not rebuild the list"
        assert "(1)" in bob.prompt and "Bob" in bob.prompt, bob.prompt
        print("unread update: prompt patched in place")

        # 3. New contact triggers a full rebuild of that list only.
        client.contacts["dd44"] = {"public_key": "dd44", "adv_name": "Dave", "type": 1, "last_advert": 4}
        await mesh_sidebar.render_contacts_and_repeaters()
        await pilot.pause()
        assert len(options(app, "contact-list")) == 3
        assert len(options(app, "repeater-list")) == 1
        print("new contact: list rebuilt")

        # --- favorites section ---
        # (The lists are collapsed again: clearing the search collapsed them.)
        # Mark Alice (aa11) and the repeater Relay One (cc33) as favorites:
        # both must show up in the always-visible section even though the
        # collapsible lists are collapsed.
        client.store = FakeStore(fav_contacts=["aa11", "cc33"])
        await mesh_sidebar.render_contacts_and_repeaters()
        await pilot.pause()
        from textual.containers import Vertical

        assert app.query_one("#favorites", Vertical).styles.display == "block"
        contact_favs = {o.id: o for o in options(app, "favorite-contacts")}
        repeater_favs = {o.id: o for o in options(app, "favorite-repeaters")}
        assert list(contact_favs) == ["contact:aa11"], contact_favs
        assert list(repeater_favs) == ["repeater:cc33"], repeater_favs
        assert "★" in contact_favs["contact:aa11"].prompt
        assert "★" in repeater_favs["repeater:cc33"].prompt
        # the contact list itself stays collapsed by default
        assert app.query_one("#contacts-collapse", Collapsible).collapsed is True
        print("favorites: contacts + repeaters visible while lists collapsed")

        # Removing the favorite hides the section again.
        client.store = FakeStore()
        await mesh_sidebar.render_contacts_and_repeaters()
        await pilot.pause()
        assert app.query_one("#favorites", Vertical).styles.display == "none"
        assert len(options(app, "favorite-contacts")) == 0
        assert len(options(app, "favorite-repeaters")) == 0
        print("favorites: hidden when none marked")

        # Shutdown race: the widget tree disappears mid-render (app exits,
        # query_one no longer matches). Must not crash with NoMatches.
        # Simulate by making #contact-list unresolvable during a render.
        orig_query_one = mesh_sidebar.query_one

        def racing_query_one(selector, *args, **kwargs):
            if selector == "#contact-list":
                raise NoMatches()
            return orig_query_one(selector, *args, **kwargs)

        mesh_sidebar.query_one = racing_query_one
        try:
            await mesh_sidebar.render_contacts_and_repeaters()
        finally:
            mesh_sidebar.query_one = orig_query_one
        print("shutdown race: no crash")

        # A fully detached sidebar simply no-ops.
        await mesh_sidebar.render_channels()
        await mesh_sidebar.render_contacts_and_repeaters()
        print("detached render: no crash")

        print("ALL OK")


asyncio.run(main())
