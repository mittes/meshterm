"""Test helper: give fake clients the real client listener APIs.

Chat widgets register themselves with MeshCoreClient via
add_channel_message_listener / add_contact_message_listener (instead of
subscribing directly to mc), and sidebar/Settings register status listeners via
add_status_listener, and chat tabs watch book changes via
add_contact_update_listener. Test stubs get the same methods from here.
"""


def with_message_listeners(cls):
    """Class decorator adding the client's message-listener API to a stub."""

    orig_init = cls.__init__

    def __init__(self, *args, **kwargs):
        self._channel_message_listeners = {}
        self._contact_message_listeners = {}
        self._contact_update_listeners = {}
        self._status_listeners = []
        self.channels_messages = {}
        self.contacts_messages = {}
        orig_init(self, *args, **kwargs)

    def pop_channel_messages(self, idx):
        """Mirror MessageMixin.pop_channel_messages for stub clients."""
        return self.channels_messages.pop(idx, [])

    def pop_contact_messages(self, pubkey_prefix):
        """Mirror MessageMixin.pop_contact_messages for stub clients."""
        return self.contacts_messages.pop(pubkey_prefix, [])

    def add_channel_message_listener(self, channel_idx, callback):
        listeners = self._channel_message_listeners.setdefault(channel_idx, [])
        if callback not in listeners:
            listeners.append(callback)
        return callback

    def remove_channel_message_listener(self, channel_idx, callback):
        listeners = self._channel_message_listeners.get(channel_idx)
        if listeners and callback in listeners:
            listeners.remove(callback)

    def add_contact_message_listener(self, pubkey_prefix, callback):
        listeners = self._contact_message_listeners.setdefault(pubkey_prefix, [])
        if callback not in listeners:
            listeners.append(callback)
        return callback

    def remove_contact_message_listener(self, pubkey_prefix, callback):
        listeners = self._contact_message_listeners.get(pubkey_prefix)
        if listeners and callback in listeners:
            listeners.remove(callback)

    def add_contact_update_listener(self, pubkey_prefix, callback):
        listeners = self._contact_update_listeners.setdefault(pubkey_prefix, [])
        if callback not in listeners:
            listeners.append(callback)
        return callback

    def remove_contact_update_listener(self, pubkey_prefix, callback):
        listeners = self._contact_update_listeners.get(pubkey_prefix)
        if listeners and callback in listeners:
            listeners.remove(callback)

    async def dispatch_contact_update(self, public_key):
        """Mirror DeviceMixin.dispatch_contact_update for tests."""
        pub = (public_key or "").lower()
        for prefix, callbacks in list(self._contact_update_listeners.items()):
            if not pub.startswith(prefix.lower()):
                continue
            for callback in list(callbacks):
                await callback(self.get_contact_by_key_prefix(public_key))

    def add_status_listener(self, callback):
        if callback not in self._status_listeners:
            self._status_listeners.append(callback)
        return callback

    def remove_status_listener(self, callback):
        if callback in self._status_listeners:
            self._status_listeners.remove(callback)

    def notify(self, status, message):
        if getattr(self, "on_status", None):
            self.on_status(status, message)
        for callback in list(self._status_listeners):
            callback(status, message)

    def get_contact_by_key_prefix(self, public_key):
        """Mirror DeviceMixin's single contact lookup for stub clients."""
        if not public_key:
            return None
        mc = getattr(self, "mc", None)
        lookup = getattr(mc, "get_contact_by_key_prefix", None)
        if lookup:
            contact = lookup(public_key)
            if contact:
                return contact
        needle = public_key.lower()
        for key, contact in (getattr(self, "contacts", None) or {}).items():
            full = (contact.get("public_key") or key).lower()
            if full.startswith(needle):
                return contact
        return None

    def get_contact_by_name(self, name):
        if not name:
            return None
        mc = getattr(self, "mc", None)
        lookup = getattr(mc, "get_contact_by_name", None)
        if lookup:
            contact = lookup(name)
            if contact:
                return contact
        for contact in (getattr(self, "contacts", None) or {}).values():
            if (contact.get("adv_name") or "").lower() == name.lower():
                return contact
        return None

    cls.__init__ = __init__
    cls.add_channel_message_listener = add_channel_message_listener
    cls.remove_channel_message_listener = remove_channel_message_listener
    cls.add_contact_message_listener = add_contact_message_listener
    cls.remove_contact_message_listener = remove_contact_message_listener
    cls.add_contact_update_listener = add_contact_update_listener
    cls.remove_contact_update_listener = remove_contact_update_listener
    cls.dispatch_contact_update = dispatch_contact_update
    cls.add_status_listener = add_status_listener
    cls.remove_status_listener = remove_status_listener
    if not hasattr(cls, "pop_channel_messages"):
        cls.pop_channel_messages = pop_channel_messages
    if not hasattr(cls, "pop_contact_messages"):
        cls.pop_contact_messages = pop_contact_messages
    cls.notify = notify
    if not hasattr(cls, "get_contact_by_key_prefix"):
        cls.get_contact_by_key_prefix = get_contact_by_key_prefix
    if not hasattr(cls, "get_contact_by_name"):
        cls.get_contact_by_name = get_contact_by_name
    return cls
