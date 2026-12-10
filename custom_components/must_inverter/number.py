import logging
from typing import Any

from homeassistant.components.number import NumberEntity
from homeassistant.core import callback
from homeassistant.const import Platform

from .const import (
    DOMAIN,
    CONF_GRID_CHARGE_MAX,
    GRID_CHARGE_KEY,
    RANGES,
    Range,
    Sensor,
    battery_c_rate,
    battery_type_name,
    grid_charge_model_max,
    grid_charge_range,
    recommended_grid_charge_current,
)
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
        if self._key == GRID_CHARGE_KEY:
            # Limits from the nameplate table of the model and the entry options, both
            # known at any time, so this number never has to be unavailable
            return grid_charge_range(self._inverter.model, self._inverter.data, self._inverter.options)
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
        if (limits := self._range()) is not None and self._key == GRID_CHARGE_KEY:
            # The inverter applies only multiples of the step on some models, and the frontend
            # does not clamp what it is given: snap and clamp here so the state we show is the
            # value the inverter actually stores
            if limits.step > 1:
                value = round(value / limits.step) * limits.step
            value = max(limits.min, min(limits.max, value))
        integer = int(round(value / self._coeff))

        await self._inverter.write_modbus_data(self._address, integer)
        if self._key in self._inverter.data:
            self._inverter.data[self._key] = integer  # optmiistic update

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self._key != GRID_CHARGE_KEY:
            return None
        data = self._inverter.data
        limits = self._range()
        return {
            # Advisory only: the inverter is not limited by these values, they just say what
            # is safe for the battery that is configured
            "model_max_current": grid_charge_model_max(self._inverter.model, data),
            # what 0 ("from the model") in grid_charge_max resolves to, and whether it is in use
            "max_current_source": (
                "grid_charge_max override"
                if float(self._inverter.options.get(CONF_GRID_CHARGE_MAX) or 0) > 0
                else "auto (model nameplate)"
            ),
            "recommended_current": recommended_grid_charge_current(self._inverter.model, data, self._inverter.options),
            "battery_capacity_ah": data.get("BatteryAh"),
            "battery_type": battery_type_name(data.get("BatteryType")),
            "battery_c_rate": battery_c_rate(data.get("BatteryType")),
            "step": limits.step if limits is not None else None,
        }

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
