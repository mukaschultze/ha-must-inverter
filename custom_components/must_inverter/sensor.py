import logging
from decimal import Decimal
from typing import Any

from homeassistant.components.sensor import SensorEntity, SensorStateClass, RestoreSensor
from homeassistant.const import Platform, UnitOfEnergy
from homeassistant.core import callback

from .const import DOMAIN, MONOTONIC_ENERGY, OPTIONS, Sensor
from .__init__ import MustInverter

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass, entry, async_add_entities):
    inverter_data = hass.data[DOMAIN][entry.entry_id]
    inverter = inverter_data["inverter"]
    sensors = inverter_data["sensors"]
    entities = []

    for sensor_info in sensors:
        if sensor_info.platform == Platform.SENSOR:
            # The inverter's cumulative counters need their published total
            # restored, so a reset of the register does not restart the history.
            if sensor_info.name in MONOTONIC_ENERGY:
                sensor = MustInverterAccumulatedSensor(inverter, sensor_info)
            else:
                sensor = MustInverterSensor(inverter, sensor_info)
            entities.append(sensor)

    async_add_entities(entities)
    return True


def _display_precision(sensor_info: Sensor) -> int:
    """Decimal places the register can actually resolve."""
    if sensor_info.unit == UnitOfEnergy.KILO_WATT_HOUR:
        # accumulated_kwh() combines a kWh register with a 0.1 kWh one
        return 1
    if not sensor_info.coeff:
        return 0
    return max(0, -Decimal(str(sensor_info.coeff)).as_tuple().exponent)


class MustInverterSensor(SensorEntity):
    def __init__(self, inverter: MustInverter, sensor_info: Sensor):
        """Initialize the sensor."""
        self._inverter = inverter
        self._key = sensor_info.name
        self._coeff = sensor_info.coeff or 1

        self._attr_has_entity_name = True
        self._attr_unique_id = f"{self._inverter.data['InverterSerialNumber']}_{self._key}"
        self._attr_translation_key = self._key.lower()
        self._attr_native_unit_of_measurement = sensor_info.unit
        self._attr_device_class = sensor_info.device_class
        self._attr_entity_registry_enabled_default = sensor_info.enabled
        self._attr_options = OPTIONS.get(self._key)

        if self._attr_native_unit_of_measurement == UnitOfEnergy.KILO_WATT_HOUR:
            self._attr_state_class = SensorStateClass.TOTAL_INCREASING
        elif self._attr_options is None and self._attr_native_unit_of_measurement is not None:
            self._attr_state_class = SensorStateClass.MEASUREMENT

        if self._attr_options is None and self._attr_native_unit_of_measurement is not None:
            # Without this, Home Assistant falls back to its per-device-class default
            # (0 decimals for V, Hz, W...), which hides the register's resolution.
            self._attr_suggested_display_precision = _display_precision(sensor_info)

    async def async_added_to_hass(self):
        self._inverter.async_add_must_inverter_sensor(self._inverter_data_updated)

    async def async_will_remove_from_hass(self) -> None:
        self._inverter.async_remove_must_inverter_sensor(self._inverter_data_updated)

    @callback
    def _inverter_data_updated(self):
        self.async_write_ha_state()

    @property
    def native_value(self):
        if self._key in self._inverter.data:
            if self._attr_options is not None:
                return self._attr_options[self._inverter.data[self._key]]
            else:
                return self._inverter.data[self._key] * self._coeff

    @property
    def device_info(self) -> dict[str, Any] | None:
        return self._inverter._device_info()

    @property
    def available(self) -> dict[str, Any] | None:
        return self._inverter.available and self._key in self._inverter.data


class MustInverterAccumulatedSensor(MustInverterSensor, RestoreSensor):
    """A cumulative energy counter published as `register + offset`.

    The value itself still comes from the register; what is restored is the
    distance between the published total and the register, which grows when the
    inverter's counters are reset ("Remove accumulated data").
    """

    async def async_added_to_hass(self):
        last_data = await self.async_get_last_sensor_data()
        if last_data and last_data.native_value is not None:
            self._inverter.set_energy_offset(self._key, float(last_data.native_value))
        self._inverter.async_add_must_inverter_sensor(self._inverter_data_updated)

    async def async_will_remove_from_hass(self) -> None:
        self._inverter.async_remove_must_inverter_sensor(self._inverter_data_updated)
