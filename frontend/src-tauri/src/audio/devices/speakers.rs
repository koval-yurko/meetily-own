use anyhow::{anyhow, Result};
use cpal::traits::{HostTrait, DeviceTrait};

use super::configuration::{AudioDevice, DeviceType};

/// Get the default output (speaker/system audio) device for the system.
/// Core Audio system capture uses the cidre API directly, not this device.
pub fn default_output_device() -> Result<AudioDevice> {
    let host = cpal::default_host();
    let device = host
        .default_output_device()
        .ok_or_else(|| anyhow!("No default output device found"))?;
    Ok(AudioDevice::new(device.name()?, DeviceType::Output))
}
