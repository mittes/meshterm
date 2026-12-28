import asyncio
import os
import sys
import types

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from textual.widgets import Input, Button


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


async def main():
    from interface import MeshTerm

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

        channels = app.query("#channel-list Button")
        contacts = app.query("#contact-list Button")
        repeaters = app.query("#repeater-list Button")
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
        btn = channels[0]
        assert "General" in btn.label.plain
        assert "(2)" in btn.label.plain  # unread prefix

        # unread prefix on contacts, keyed by pubkey prefix
        labels = {b.name: b.label.plain for b in contacts}
        assert labels["aa11"].startswith("(3) Alice"), labels
        assert labels["bb22"] == "Bob", labels  # no unread -> no prefix

        # filter; searching auto-expands the collapsed lists
        search = app.query_one("#search", Input)
        search.value = "ali"
        await mesh_sidebar.on_search_changed(types.SimpleNamespace(value="ali"))
        await pilot.pause()
        channels = app.query("#channel-list Button")
        contacts = app.query("#contact-list Button")
        repeaters = app.query("#repeater-list Button")
        print("after filter 'ali' -> channels:", len(channels), "contacts:", len(contacts), "repeaters:", len(repeaters))
        assert len(channels) == 0 and len(contacts) == 1 and len(repeaters) == 0
        assert app.query_one("#contacts-collapse", Collapsible).collapsed is False
        assert app.query_one("#repeaters-collapse", Collapsible).collapsed is False

        # clear filter -> lists collapse again
        search.value = ""
        await mesh_sidebar.on_search_changed(types.SimpleNamespace(value=""))
        await pilot.pause()
        assert len(app.query("#channel-list Button")) == 2
        assert len(app.query("#contact-list Button")) == 2
        assert len(app.query("#repeater-list Button")) == 1
        assert app.query_one("#contacts-collapse", Collapsible).collapsed is True
        assert app.query_one("#repeaters-collapse", Collapsible).collapsed is True

        # clicking a contact still carries the right name payload
        btn = app.query_one("#contact-list Button")
        print("contact button name:", btn.name, "classes:", btn.classes)

        # --- diff-based rendering ---
        # 1. Unchanged data: same Button objects, zero UI work.
        before = {b.name: b for b in app.query("#contact-list Button")}
        await mesh_sidebar.render_channels()
        await mesh_sidebar.render_contacts_and_repeaters()
        await pilot.pause()
        after = {b.name: b for b in app.query("#contact-list Button")}
        assert all(before[k] is after[k] for k in before), "buttons should be reused"
        print("unchanged render: same button objects")

        # 2. Label-only change (new unread) updates the button in place.
        client.contacts_messages["bb22"] = ["m"]
        await mesh_sidebar.render_contacts_and_repeaters()
        await pilot.pause()
        bob = next(b for b in app.query("#contact-list Button") if b.name == "bb22")
        assert bob is before["bb22"], "label change must not rebuild the list"
        assert "(1) Bob" in bob.label.plain, bob.label.plain
        print("unread update: label patched in place")

        # 3. New contact triggers a full rebuild of that list only.
        client.contacts["dd44"] = {"public_key": "dd44", "adv_name": "Dave", "type": 1, "last_advert": 4}
        await mesh_sidebar.render_contacts_and_repeaters()
        await pilot.pause()
        assert len(app.query("#contact-list Button")) == 3
        assert len(app.query("#repeater-list Button")) == 1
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
        contact_favs = {b.name: b for b in app.query("#favorite-contacts Button")}
        repeater_favs = {b.name: b for b in app.query("#favorite-repeaters Button")}
        assert list(contact_favs) == ["aa11"], contact_favs
        assert list(repeater_favs) == ["repeater_cc33"], repeater_favs
        assert "★" in contact_favs["aa11"].label.plain
        assert "★" in repeater_favs["repeater_cc33"].label.plain
        # the contact list itself stays collapsed by default
        assert app.query_one("#contacts-collapse", Collapsible).collapsed is True
        print("favorites: contacts + repeaters visible while lists collapsed")

        # Removing the favorite hides the section again.
        client.store = FakeStore()
        await mesh_sidebar.render_contacts_and_repeaters()
        await pilot.pause()
        assert app.query_one("#favorites", Vertical).styles.display == "none"
        assert len(app.query("#favorite-contacts Button")) == 0
        assert len(app.query("#favorite-repeaters Button")) == 0
        print("favorites: hidden when none marked")

        # Shutdown race: the sidebar detaches while a render is in flight
        # (interval fires, app exits mid-render). Must not crash with
        # MountError. Simulate by detaching the sidebar inside the first
        # remove_children, so the subsequent mounts hit a detached widget.
        # (the diff render only calls remove_children when data changed, so
        # add one more contact to force a rebuild)
        client.contacts["ee55"] = {"public_key": "ee55", "adv_name": "Eve", "type": 1, "last_advert": 5}

        from textual.containers import VerticalScroll

        orig_remove = VerticalScroll.remove_children

        async def racing_remove(self, *args, **kwargs):
            result = await orig_remove(self, *args, **kwargs)
            if self.id == "contact-list":
                await mesh_sidebar.remove()
            return result

        VerticalScroll.remove_children = racing_remove
        try:
            await mesh_sidebar.render_contacts_and_repeaters()
        finally:
            VerticalScroll.remove_children = orig_remove
        print("shutdown race: no crash")

        # A fully detached sidebar simply no-ops.
        await mesh_sidebar.render_channels()
        await mesh_sidebar.render_contacts_and_repeaters()
        print("detached render: no crash")

        print("ALL OK")


asyncio.run(main())