"""
Tinxy Lock Platform for Home Assistant.

This module provides the TinxyLock entity for Home Assistant, enabling control and monitoring of Tinxy smart locks.
Follows best practices for maintainability, readability, and modern Python development.
"""


import logging
from typing import Any, Dict, List, Optional
from dataclasses import dataclass


from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.components.lock import LockEntity


from .const import DOMAIN


_LOGGER = logging.getLogger(__name__)

# Constants for lock states and device status
LOCK_STATE_OPEN = "OPEN"
LOCK_STATE_LOCKED = "LOCKED"
DEVICE_STATUS_ONLINE = 1

@dataclass
class TinxyLockDevice:
    """Dataclass representing a Tinxy lock device."""
    id: str
    name: str
    icon: str
    device_id: str
    relay_no: int
    status: int
    door: Optional[str]
    state: Optional[str]
    device: Dict[str, Any]



async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback
) -> None:
    """
    Set up Tinxy lock entities from a config entry.

    Args:
        hass: HomeAssistant instance.
        entry: ConfigEntry for this integration.
        async_add_entities: Callback to add entities.
    """
    apidata   = hass.data[DOMAIN][entry.entry_id][0]
    coordinator = hass.data[DOMAIN][entry.entry_id][1]
    mqtt_client = hass.data[DOMAIN][entry.entry_id][2]
    await coordinator.async_config_entry_first_refresh()

    # Gather lock devices and their status
    all_devices: List[Dict[str, Any]] = apidata.list_locks()
    status_result: Dict[str, Dict[str, Any]] = coordinator.data
    lock_entities: List[TinxyLock] = []

    for device in all_devices:
        device_id = device["id"]
        if device_id in status_result:
            # Merge device info and status
            merged = {**device, **status_result[device_id]}
            lock_device = TinxyLockDevice(
                id=merged["id"],
                name=merged.get("name", "Tinxy Lock"),
                icon=merged.get("icon", "mdi:lock"),
                device_id=merged["device_id"],
                relay_no=int(merged["relay_no"]),
                status=int(merged.get("status", 0)),
                door=merged.get("door"),
                state=merged.get("state"),
                device=merged.get("device", {})
            )
            lock_entities.append(TinxyLock(coordinator, mqtt_client, lock_device))

    async_add_entities(lock_entities)



class TinxyLock(CoordinatorEntity, LockEntity):
    """
    TinxyLock entity for Home Assistant.

    Represents a Tinxy smart lock, providing lock/unlock functionality and state reporting.
    """

    def __init__(self, coordinator: Any, mqtt_client: Any, device: TinxyLockDevice) -> None:
        """
        Initialize the TinxyLock entity.

        Args:
            coordinator:  Data update coordinator.
            mqtt_client:  TinxyMQTTClient for publishing commands.
            device:       TinxyLockDevice dataclass instance.
        """
        super().__init__(coordinator, context=device.id)
        self.device = device
        self.coordinator = coordinator
        self._mqtt_client = mqtt_client
        # Set True when relay fires; cleared when door re-latches.
        # Distinguishes "latch retracted, door still closed" from "locked".
        self._motor_fired: bool = False
        # Set True when /info door:OPEN is seen; used to detect the OPEN→CLOSED
        # transition in /info as a backup re-latch signal alongside /sensor CLOSED.
        self._was_open: bool = False

    @callback
    def _handle_coordinator_update(self) -> None:
        """
        Maintain state flags from incoming coordinator data.

        Signal sources and what they drive:
          /info  state:1          → relay active    → _motor_fired = True
          /info  door:OPEN        → door open       → _was_open = True
          /info  door:CLOSED      → (after OPEN)    → re-latch: clear both flags
          /sensor door:CLOSED     → authoritative   → re-latch: clear both flags
        """
        data = self.coordinator.data[self.device.id]

        if bool(data.get("state", False)):
            self._motor_fired = True

        door = data.get("door")
        if door == "OPEN":
            self._was_open = True
        elif door == "CLOSED" and self._was_open:
            # /info confirmed the door has physically re-latched
            self._motor_fired = False
            self._was_open = False

        # /sensor CLOSED is the authoritative re-latch signal (belt-and-suspenders).
        # Guard with _was_open so a stale "CLOSED" value persisted in coordinator
        # data from a previous cycle does not prematurely clear _motor_fired on
        # the next unlock before the door has been opened again.
        if data.get("sensor_door") == "CLOSED" and self._was_open:
            self._motor_fired = False
            self._was_open = False

        self.async_write_ha_state()

    @property
    def unique_id(self) -> str:
        """
        Return unique ID for the entity.
        """
        return self.device.id

    @property
    def icon(self) -> str:
        """
        Return icon for the entity.
        """
        return self.device.icon

    @property
    def name(self) -> str:
        """
        Return name of the entity.
        """
        return self.device.name

    @property
    def is_unlocking(self) -> bool:
        """
        Return True while the relay is active (motor running, bolt retracting).
        """
        return bool(self.coordinator.data[self.device.id].get("state", False))

    @property
    def is_locked(self) -> bool:
        """
        Return True only when the latch is engaged:
          - relay is idle (state False)
          - motor has not fired since last re-latch (_motor_fired False)
          - door is not physically open
        """
        data = self.coordinator.data[self.device.id]
        if bool(data.get("state", False)):
            return False  # relay active – unlocking in progress
        if data.get("door") == LOCK_STATE_OPEN:
            return False  # door is physically open
        return not self._motor_fired

    @property
    def is_open(self) -> Optional[bool]:
        """
        Return True if the door is physically open.

        Uses the ``door`` field from /info payloads, which arrives ~37 ms
        before the /sensor confirmation message.  Returns None until the
        first /info message with a door field is received.
        """
        door = self.coordinator.data[self.device.id].get("door")
        if door is None:
            return None
        return door == LOCK_STATE_OPEN

    @property
    def available(self) -> bool:
        """
        Return device availability status.
        """
        status = self.coordinator.data[self.device.id].get("status", 0)
        available = status == DEVICE_STATUS_ONLINE
        if not available:
            _LOGGER.warning(f"Lock {self.device.id} is offline (status={status})")
        return available

    @property
    def device_info(self) -> Dict[str, Any]:
        """
        Return device information dictionary for Home Assistant.
        """
        return self.device.device

    async def async_unlock(self, **kwargs: Any) -> None:
        """
        Trigger the lock relay (bolt retract) via MQTT.
        The device will respond with a command-echo setting state=1,
        followed by /info messages and ultimately a /sensor OPENED event.
        """
        await self._mqtt_client.async_publish_command(
            self.device.device_id,
            self.device.relay_no,
            "ON",
        )
        _LOGGER.debug("Unlock command sent for lock %s", self.device.id)

    async def async_lock(self, **kwargs: Any) -> None:
        """
        Re-engage the lock relay via MQTT (for locks that support remote locking).
        """
        await self._mqtt_client.async_publish_command(
            self.device.device_id,
            self.device.relay_no,
            "OFF",
        )
        _LOGGER.debug("Lock command sent for lock %s", self.device.id)