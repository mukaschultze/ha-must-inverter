import logging
from typing import Any

from homeassistant.components.number import NumberEntity
from homeassistant.core import callback
from homeassistant.const import Platform

from .const import DOMAIN, RANGES, Range, Sensor
from .__init__ import MustInverter

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass, entry, async_add_entities):
    inverter_data = hass.data[DOMAIN][entry.entry_id]
    inverter = inverter_data["inverter"]
    sensors = inverter_data["sensors"]
    entities = []

    for sensor_info in sensors:
        if sensor_info.platform == Platform.NUMBER:
            sensor = MustInverterNumber(inverter, sensor_info)
            entities.append(sensor)

    async_add_entities(entities)
    return True


class MustInverterNumber(NumberEntity):
    def __init__(self, inverter: MustInverter, sensor_info: Sensor):
        """Initialize the sensor."""
        self._inverter = inverter
        self._key = sensor_info.name
        self._address = sensor_info.address
        self._coeff = sensor_info.coeff or 1

        self._attr_has_entity_name = True
        self._attr_unique_id = f"{self._inverter.data['InverterSerialNumber']}_{self._key}"
        self._attr_translation_key = self._key.lower()
        self._attr_native_unit_of_measurement = sensor_info.unit
        self._attr_device_class = sensor_info.device_class
        self._attr_entity_registry_enabled_default = sensor_info.enabled

    def _range(self) -> Range | None:
        """Return the limits of a number that has its own, None while they can't be worked out."""
        if (get_range := RANGES.get(self._key)) is None:
            return None
        try:
            return get_range(self._inverter.data)
        except KeyError:
            # Some limits come from other registers (the battery voltage grade, the rated
            # current), in a range that may not have been read yet. A poll can skip a
            # range the inverter didn't answer, so this can't be resolved at setup.
            return None

    @property
    def native_min_value(self) -> float:
        if (limits := self._range()) is not None:
            return limits.min
        return super().native_min_value

    @property
    def native_max_value(self) -> float:
        if (limits := self._range()) is not None:
            return limits.max
        return super().native_max_value

    @property
    def native_step(self) -> float | None:
        if (limits := self._range()) is not None:
            return limits.step
        return super().native_step

    async def async_added_to_hass(self):
        self._inverter.async_add_must_inverter_sensor(self._inverter_data_updated)

    async def async_will_remove_from_hass(self) -> None:
        self._inverter.async_remove_must_inverter_sensor(self._inverter_data_updated)

    @callback
    def _inverter_data_updated(self):
        self.async_write_ha_state()

    @property
    def state(self):
        if self._key in self._inverter.data:
            return self._inverter.data[self._key] * self._coeff

    async def async_set_native_value(self, value: float) -> None:
        integer = int(round(value / self._coeff))

        await self._inverter.write_modbus_data(self._address, integer)
        if self._key in self._inverter.data:
            self._inverter.data[self._key] = integer  # optmiistic update

    @property
    def device_info(self) -> dict[str, Any] | None:
        return self._inverter._device_info()

    @property
    def available(self) -> dict[str, Any] | None:
        # Unavailable while its limits are unknown, rather than falling back to the
        # default 0-100 and letting an out-of-range value be written to the inverter
        return (
            self._inverter.available
            and self._key in self._inverter.data
            and (self._key not in RANGES or self._range() is not None)
        )
