"""Config flow for the PV Surplus for KM200 integration."""

import asyncio
from collections.abc import Mapping
import logging
import re
from typing import Any, override

import probatio

from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.config_entries import (
    SOURCE_REAUTH,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_HOST, CONF_PASSWORD, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    BooleanSelector,
    EntitySelector,
    EntitySelectorConfig,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo

from .aiokm200 import (
    Km200AuthenticationError,
    Km200Client,
    Km200ConnectionError,
    Km200Error,
    Km200PairingRefusedError,
    derive_key,
    generate_password,
    is_pairing_constant,
    pair,
)
from .const import CONF_CONTROL, CONF_KEY, CONF_SURPLUS_SENSOR, DOMAIN
from .coordinator import Km200ConfigEntry
from .key_store import KeyNotStoredError, StoredKey, async_get_key_store
from .power import read_power

_LOGGER = logging.getLogger(__name__)

CONF_CONFIRMED = "confirmed"
CONF_PAIRING_VALUE = "pairing_value"

DOCS_URL = "https://github.com/RaHehl/ha-km200-pv#the-pairing-value"

_KEY_PATTERN = re.compile(r"[0-9a-f]{64}")
_PASSWORD_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))

HOST_SCHEMA = probatio.Schema({probatio.Required(CONF_HOST): TextSelector()})
KEY_SCHEMA = probatio.Schema({probatio.Required(CONF_KEY): _PASSWORD_SELECTOR})
PAIR_SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_PASSWORD): _PASSWORD_SELECTOR,
        probatio.Required(CONF_PAIRING_VALUE): TextSelector(),
        probatio.Required(CONF_CONFIRMED, default=False): BooleanSelector(),
    }
)
SURPLUS_SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_SURPLUS_SENSOR): EntitySelector(
            EntitySelectorConfig(
                domain=Platform.SENSOR, device_class=SensorDeviceClass.POWER
            )
        )
    }
)


class Km200ConfigFlow(ConfigFlow, domain=DOMAIN):
    """Connect to the gateway, then select the surplus sensor."""

    VERSION = 1

    _host: str
    _key: str = ""
    _gateway_id: str
    _pairing_input: dict[str, Any]
    _pairing_task: asyncio.Task[str | None] | None = None
    _pairing_error: str | None = None
    _surplus_sensor: str

    @staticmethod
    @callback
    @override
    def async_get_options_flow(config_entry: Km200ConfigEntry) -> Km200OptionsFlow:
        """Return the options flow."""
        return Km200OptionsFlow()

    @override
    async def async_step_zeroconf(
        self, discovery_info: ZeroconfServiceInfo
    ) -> ConfigFlowResult:
        """Handle a gateway found in the network."""
        if discovery_info.ip_address.version != 4:
            return self.async_abort(reason="not_ipv4_address")
        gateway_id = discovery_info.name.partition("gateway_")[2].partition("]")[0]
        await self.async_set_unique_id(gateway_id)
        self._abort_if_unique_id_configured(updates={CONF_HOST: discovery_info.host})
        self._host = discovery_info.host
        self.context["title_placeholders"] = {"name": gateway_id}
        return await self.async_step_connect()

    @override
    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the address."""
        if user_input is None:
            return self.async_show_form(step_id="user", data_schema=HOST_SCHEMA)
        self._host = user_input[CONF_HOST].strip()
        return await self.async_step_connect()

    async def async_step_connect(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Try all stored keys, then offer the ways to get one.

        A gateway that does not answer must not lead to a new pairing while there
        may be a working key.
        """
        stored = await async_get_key_store(self.hass).async_load()
        for key in stored:
            try:
                await self._create_client(key["key"]).get_gateway_id()
            except Km200AuthenticationError:
                continue
            except Km200Error:
                return await self.async_step_no_answer()
            self._key = key["key"]
            return await self.async_step_stored_key()
        menu_options = ["pair", "key"]
        if any(key["host"] == self._host for key in stored):
            menu_options.append("forget_keys")
        return self.async_show_menu(step_id="connect", menu_options=menu_options)

    async def async_step_no_answer(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Let the user try again."""
        if user_input is not None:
            return await self.async_step_connect()
        return self.async_show_form(step_id="no_answer")

    async def async_step_stored_key(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask what to do with a working key of an earlier setup."""
        return self.async_show_menu(
            step_id="stored_key", menu_options=["use_key", "forget_keys"]
        )

    async def async_step_use_key(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Continue with a working key."""
        if error := await self._async_identify(self._key):
            if error == "invalid_answer":
                return self.async_abort(reason="not_supported")
            return self.async_show_form(step_id="use_key", errors={"base": error})
        return await self._async_step_connected()

    async def async_step_forget_keys(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Delete the working key and all others of this address."""
        store = async_get_key_store(self.hass)
        await store.async_remove(
            [
                key
                for key in await store.async_load()
                if key["host"] == self._host or key["key"] == self._key
            ]
        )
        return await self.async_step_connect()

    async def async_step_key(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the recovery key."""
        errors: dict[str, str] = {}
        if user_input is not None:
            key = user_input[CONF_KEY].strip().lower()
            if not _KEY_PATTERN.fullmatch(key):
                errors[CONF_KEY] = "malformed_key"
            elif error := await self._async_identify(key):
                errors["base"] = error
            else:
                return await self._async_step_connected()
        return self.async_show_form(
            step_id="key", data_schema=KEY_SCHEMA, errors=errors
        )

    async def async_step_pair(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for everything needed to pair."""
        self._pairing_input = user_input or {}
        if user_input is None:
            return self._show_pair_form({})
        errors: dict[str, str] = {}
        value = user_input[CONF_PAIRING_VALUE].strip()
        if not _KEY_PATTERN.fullmatch(value.lower()):
            errors[CONF_PAIRING_VALUE] = "malformed_value"
        elif not is_pairing_constant(bytes.fromhex(value)):
            errors[CONF_PAIRING_VALUE] = "wrong_value"
        if not user_input[CONF_CONFIRMED]:
            errors[CONF_CONFIRMED] = "not_confirmed"
        if errors:
            return self._show_pair_form(errors)
        self._pairing_task = None
        return await self.async_step_pairing()

    def _show_pair_form(self, errors: dict[str, str]) -> ConfigFlowResult:
        return self.async_show_form(
            step_id="pair",
            data_schema=self.add_suggested_values_to_schema(
                PAIR_SCHEMA, self._pairing_input
            ),
            errors=errors,
            description_placeholders={"docs_url": DOCS_URL},
        )

    async def async_step_pairing(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the progress, the gateway can take a minute."""
        if self._pairing_task is None:
            self._pairing_task = self.hass.async_create_task(self._async_pair())
        if not self._pairing_task.done():
            return self.async_show_progress(
                step_id="pairing",
                progress_action="pairing",
                progress_task=self._pairing_task,
            )
        try:
            self._pairing_error = self._pairing_task.result()
        except Exception:
            _LOGGER.exception("Unexpected error while pairing")
            self._pairing_error = "unknown"
        return self.async_show_progress_done(next_step_id="pairing_done")

    async def async_step_pairing_done(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the result.

        After a quick pairing the flow manager passes the input of the pair step on.
        A step of its own keeps it from pairing again or from skipping the key.
        """
        if self._pairing_error:
            return self._show_pair_form({"base": self._pairing_error})
        return await self.async_step_recovery_key()

    async def async_step_recovery_key(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the only key to the gateway before anything else can fail."""
        if user_input is not None:
            return await self.async_step_use_key()
        return self.async_show_form(
            step_id="recovery_key", description_placeholders={"key": self._key}
        )

    async def async_step_surplus(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the surplus sensor."""
        errors: dict[str, str] = {}
        if user_input is not None:
            self._surplus_sensor = user_input[CONF_SURPLUS_SENSOR]
            if read_power(self.hass, self._surplus_sensor) is not None:
                return await self.async_step_confirm_surplus()
            errors[CONF_SURPLUS_SENSOR] = "no_value"
        return self.async_show_form(
            step_id="surplus",
            data_schema=self.add_suggested_values_to_schema(SURPLUS_SCHEMA, user_input),
            errors=errors,
        )

    async def async_step_confirm_surplus(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the current surplus."""
        return self.async_show_menu(
            step_id="confirm_surplus",
            menu_options=["finish", "surplus"],
            description_placeholders=_surplus_text(self.hass, self._surplus_sensor),
        )

    async def async_step_finish(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Create the entry."""
        return self.async_create_entry(
            title="KM200",
            data={CONF_HOST: self._host, CONF_KEY: self._key},
            options={CONF_SURPLUS_SENSOR: self._surplus_sensor, CONF_CONTROL: False},
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Handle a key that is no longer accepted."""
        self._host = entry_data[CONF_HOST]
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Explain what happened."""
        if user_input is None:
            return self.async_show_form(step_id="reauth_confirm")
        return await self.async_step_connect()

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the address."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            self._host = user_input[CONF_HOST].strip()
            if error := await self._async_identify(entry.data[CONF_KEY]):
                errors["base"] = error
            else:
                await self.async_set_unique_id(self._gateway_id)
                self._abort_if_unique_id_mismatch(reason="wrong_gateway")
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_HOST: self._host}
                )
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                HOST_SCHEMA, user_input or entry.data
            ),
            errors=errors,
        )

    async def _async_step_connected(self) -> ConfigFlowResult:
        """Continue with an identified gateway."""
        await self.async_set_unique_id(self._gateway_id, raise_on_progress=False)
        if self.source == SOURCE_REAUTH:
            self._abort_if_unique_id_mismatch(reason="wrong_gateway")
            return self.async_update_reload_and_abort(
                self._get_reauth_entry(), data_updates={CONF_KEY: self._key}
            )
        self._abort_if_unique_id_configured()
        return await self.async_step_surplus()

    def _create_client(self, key: str) -> Km200Client:
        return Km200Client(
            async_get_clientsession(self.hass), self._host, bytes.fromhex(key)
        )

    async def _async_identify(self, key: str) -> str | None:
        """Return an error, or remember the key and the gateway it belongs to."""
        try:
            info = await self._create_client(key).get_system_info()
        except Km200AuthenticationError:
            return "invalid_key"
        except Km200ConnectionError:
            return "cannot_connect"
        except Km200Error:
            return "invalid_answer"
        self._key = key
        self._gateway_id = info.gateway_id
        try:
            await self._async_store_key(key, None)
        except KeyNotStoredError:
            return "key_not_stored"
        return None

    async def _async_store_key(self, key: str, pairing_password: str | None) -> None:
        """Store a key unless it is known already."""
        store = async_get_key_store(self.hass)
        if any(stored["key"] == key for stored in await store.async_load()):
            return
        await store.async_add(
            StoredKey(key=key, host=self._host, pairing_password=pairing_password)
        )

    async def _async_pair(self) -> str | None:
        """Pair and return an error."""
        constant = bytes.fromhex(self._pairing_input[CONF_PAIRING_VALUE])
        device_password = self._pairing_input[CONF_PASSWORD]
        password, key = await self._async_get_pairing_password(
            device_password, constant
        )
        try:
            await self._async_store_key(key, password)
        except KeyNotStoredError:
            return "key_not_stored"
        # Closing the dialog must not interrupt a request that is on its way.
        request = self.hass.async_create_task(
            pair(
                async_get_clientsession(self.hass),
                self._host,
                device_password,
                constant,
                password,
            )
        )
        error = None
        try:
            await asyncio.shield(request)
        except Km200PairingRefusedError:
            error = "pairing_refused"
        except Km200Error:
            error = "pairing_unanswered"
        self._key = key
        if error:
            # The request may have been accepted, now or earlier.
            try:
                await self._create_client(key).get_gateway_id()
            except Km200Error:
                return error
        return None

    async def _async_get_pairing_password(
        self, device_password: str, constant: bytes
    ) -> tuple[str, str]:
        """Return the password and the key it leads to.

        A password that was sent to this gateway before is used again: if the answer
        was lost, the gateway knows it already and would refuse another one.
        """
        for stored in await async_get_key_store(self.hass).async_load():
            if (password := stored["pairing_password"]) and stored["key"] == derive_key(
                device_password, constant, password
            ).hex():
                return password, stored["key"]
        password = generate_password()
        return password, derive_key(device_password, constant, password).hex()


class Km200OptionsFlow(OptionsFlow):
    """Change the surplus sensor."""

    config_entry: Km200ConfigEntry
    _surplus_sensor: str

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the surplus sensor."""
        errors: dict[str, str] = {}
        if user_input is not None:
            self._surplus_sensor = user_input[CONF_SURPLUS_SENSOR]
            if read_power(self.hass, self._surplus_sensor) is not None:
                return await self.async_step_confirm_surplus()
            errors[CONF_SURPLUS_SENSOR] = "no_value"
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                SURPLUS_SCHEMA, user_input or self.config_entry.options
            ),
            errors=errors,
        )

    async def async_step_confirm_surplus(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the current surplus."""
        return self.async_show_menu(
            step_id="confirm_surplus",
            menu_options=["finish", "init"],
            description_placeholders=_surplus_text(self.hass, self._surplus_sensor),
        )

    async def async_step_finish(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Save the options."""
        return self.async_create_entry(
            data={
                **self.config_entry.options,
                CONF_SURPLUS_SENSOR: self._surplus_sensor,
            }
        )


def _surplus_text(hass: HomeAssistant, entity_id: str) -> dict[str, str]:
    return {"surplus": f"{read_power(hass, entity_id) or 0:.0f}"}
