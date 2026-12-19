from textual.app import ComposeResult
from textual.containers import VerticalScroll
from textual.widgets import Button,Input,Collapsible,RichLog

class MeshSidebar(VerticalScroll):

    def __init__(self, client):
        super().__init__()
        self.client = client

    def debug(self, message):
        log = self.app.query_one("#debug_log", RichLog)
        log.write(str(message))

    def compose(self) -> ComposeResult:
        yield Button("Add Channel/Contact", id="test", classes="button", compact=True)
        yield Input(
            placeholder="Search Contact",
            classes="input",
            compact=True
        )
        with Collapsible(title="channels"):
            yield VerticalScroll(id="channel-list")
        with Collapsible(title="contacts"):
            yield VerticalScroll(id="contact-list")
        with Collapsible(title="repeaters"):
            yield VerticalScroll(id="repeater-list")

    def on_mount(self) -> None:
        self.contactstimer = self.set_interval(2.0, self.update_contacts)
        self.repeaterstimer = self.set_interval(2.0, self.update_repeaters)
        self.timer = self.set_interval(2.0, self.update_channels)

    async def update_channels(self) -> None:
        container = self.query_one("#channel-list", VerticalScroll)
        container.remove_children()  # Clear old content

        for channel in self.client.channels.values():
            name = channel.get("channel_name") or "Unknown"
            idx = channel.get("channel_idx")
            stored_messages = len(self.client.channels_messages.get(idx, []))
            if stored_messages > 0:
                stored_messages = f"[red]({stored_messages})[/red] "
            else:
                stored_messages = ""
            container.mount(Button(f"{stored_messages}{name}",name=f"{idx}", classes="channel_click",compact=True))
            
        self.timer.stop()  
        self.timer = self.set_interval(10.0, self.update_channels)
          
    async def update_contacts(self) -> None:
        container = self.query_one("#contact-list", VerticalScroll)
        container.remove_children()  # Clear old content

        await self.client.load_contacts()

        for contact in sorted(
            self.client.contacts.values(),
            key=lambda c: c.get("last_advert", 0),
            reverse=True
            ):
            if(contact.get("type")) == 1:
                public_key = contact.get("public_key")
                name = contact.get("adv_name") or "Unknown"
                container.mount(Button(name,name=f"{public_key}",classes="contact_click",compact=True))

        self.contactstimer.stop()    
        self.contactstimer = self.set_interval(30.0, self.update_contacts)

    async def update_repeaters(self) -> None:
        container = self.query_one("#repeater-list", VerticalScroll)
        container.remove_children()  # Clear old content

        await self.client.load_contacts()

        for contact in sorted(
            self.client.contacts.values(),
            key=lambda c: c.get("last_advert", 0),
            reverse=True
            ):
            if(contact.get("type")) == 2:
                public_key = contact.get("public_key")
                tab_id = f"repeater_{public_key}"
                name = contact.get("adv_name") or "Unknown"
                container.mount(Button(name,name=f"{tab_id}",classes="repeater_click",compact=True))

        self.repeaterstimer.stop()    
        self.repeaterstimer = self.set_interval(30.0, self.update_repeaters)