"""
Tinxy Lock Platform for Home Assistant.

This module provides the TinxyLock entity for Home Assistant, enabling control and monitoring of Tinxy smart locks.
Follows best practices for maintainability, readability, and modern Python development.
"""


import logging
from typing import Any, Dict, List, Optional
from dataclasses import dataclass


from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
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
    apidata, coordinator = hass.data[DOMAIN][entry.entry_id][0], hass.data[DOMAIN][entry.entry_id][1]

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
            lock_entities.append(TinxyLock(coordinator, apidata, lock_device))

    async_add_entities(lock_entities)



class TinxyLock(CoordinatorEntity, LockEntity):
    """
    TinxyLock entity for Home Assistant.

    Represents a Tinxy smart lock, providing lock/unlock functionality and state reporting.
    """

    def __init__(self, coordinator: Any, api: Any, device: TinxyLockDevice) -> None:
        """
        Initialize the TinxyLock entity.

        Args:
            coordinator: Data update coordinator.
            api: API object for Tinxy cloud.
            device: TinxyLockDevice dataclass instance.
        """
        super().__init__(coordinator, context=device.id)
        self.device = device
        self.coordinator = coordinator
        self.api = api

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
    def is_locked(self) -> bool:
        """
        Return True if the lock is locked.

        Same rule as tinxylocal: an open door means unlocked, otherwise the
        relay being on (unlock pulse active) means unlocked. MQTT gives "state"
        as a bool, so it must not be compared with "OPEN".
        """
        data = self.coordinator.data[self.device.id]
        if data.get("door") == LOCK_STATE_OPEN:
            return False
        return not data.get("state")

    @property
    def is_open(self) -> bool:
        """
        Return True if the door is open.
        """
        return self.coordinator.data[self.device.id].get("door") == LOCK_STATE_OPEN

    @property
    def available(self) -> bool:
        """
        Return device availability status.
        """
        return self.coordinator.data[self.device.id].get("status", 0) == DEVICE_STATUS_ONLINE

    @property
    def device_info(self) -> Dict[str, Any]:
        """
        Return device information dictionary for Home Assistant.
        """
        return self.device.device

    async def async_unlock(self, **kwargs: Any) -> None:
        """
        Unlock the lock asynchronously.
        Sends unlock command to Tinxy cloud and refreshes coordinator data.
        """
        try:
            await self.api.set_device_state(
                self.device.device_id,
                str(self.device.relay_no),
                1,  # 1 = unlock
            )
            _LOGGER.info("Unlock command sent for lock %s", self.device.id)
        except Exception as exc:
            _LOGGER.error("Failed to unlock lock %s: %s", self.device.id, exc)

    async def async_lock(self, **kwargs: Any) -> None:
        """
        Lock the lock asynchronously.
        Sends lock command to Tinxy cloud and refreshes coordinator data.
        """
        try:
            await self.api.set_device_state(
                self.device.device_id,
                str(self.device.relay_no),
                0,  # 0 = lock
            )
            _LOGGER.info("Lock command sent for lock %s", self.device.id)
        except Exception as exc:
            _LOGGER.error("Failed to lock lock %s: %s", self.device.id, exc)