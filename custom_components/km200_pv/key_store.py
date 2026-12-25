"""Keep gateway keys safe, independent of config entries.

The gateway accepts a single pairing. Losing its key means a reset of the gateway,
which also deletes the access of the heating app. So a key is never replaced, only
added, or deleted when the user asks for it.
"""

import asyncio
from typing import TypedDict

from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.singleton import singleton
from homeassistant.helpers.storage import Store

from .const import DOMAIN

STORAGE_KEY = f"{DOMAIN}.keys"
STORAGE_VERSION = 1


class StoredKey(TypedDict):
    """A key and what is known about it."""

    key: str
    host: str
    pairing_password: str | None


class KeyNotStoredError(HomeAssistantError):
    """The key did not reach the disk."""


class KeyStore:
    """All keys, the newest one last."""

    def __init__(self, hass: HomeAssistant) -> None:
        """Initialize the store."""
        self._hass = hass
        self._lock = asyncio.Lock()

    async def async_load(self) -> list[StoredKey]:
        """Return all keys as they are on the disk."""
        return await self._create_store().async_load() or []

    async def async_add(self, key: StoredKey) -> None:
        """Add a key and make sure that it is on the disk."""
        async with self._lock:
            keys = [k for k in await self.async_load() if k["key"] != key["key"]]
            await self._create_store().async_save([*keys, key])
            # Saving does not report errors, for example a full disk.
            if key not in await self.async_load():
                raise KeyNotStoredError

    async def async_remove(self, keys: list[StoredKey]) -> None:
        """Delete keys."""
        async with self._lock:
            await self._create_store().async_save(
                [key for key in await self.async_load() if key not in keys]
            )

    def _create_store(self) -> Store[list[StoredKey]]:
        return Store(
            self._hass,
            STORAGE_VERSION,
            STORAGE_KEY,
            private=True,
            atomic_writes=True,
        )


@singleton(STORAGE_KEY)
@callback
def async_get_key_store(hass: HomeAssistant) -> KeyStore:
    """Return the store, shared by all flows."""
    return KeyStore(hass)
