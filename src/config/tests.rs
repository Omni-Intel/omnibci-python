use super::*;
#[cfg(feature = "eeg32")]
#[test]
fn native_stm32_configuration_rejects_untrusted_fields() {
    let valid = serde_json::json!({"mode":0,"sample_rate_hz":250,"enabled_mask":4294967295u32,"bias_mask":4294967295u32,"loff_mask":0,"gains":vec![24;32]});
    let mut invalid = vec![];
    for (key, value) in [
        ("mode", serde_json::json!(5)),
        ("sample_rate_hz", serde_json::json!(0)),
        ("sample_rate_hz", serde_json::json!(125)),
        ("sample_rate_hz", serde_json::json!(2000)),
        ("sample_rate_hz", serde_json::json!(true)),
        ("enabled_mask", serde_json::json!(true)),
        ("enabled_mask", serde_json::json!(4294967296u64)),
        ("enabled_mask", serde_json::json!(-1)),
        ("gains", serde_json::json!(vec![24; 8])),
        ("gains", serde_json::json!(vec![3; 32])),
        ("gains", serde_json::json!(vec![true; 32])),
        ("enabled_mask", serde_json::json!(1)),
    ] {
        let mut config = valid.clone();
        config[key] = value;
        invalid.push(config);
    }
    for json in invalid {
        let result = serde_json::from_value::<Stm32Config>(json)
            .map_err(|e| e.to_string())
            .and_then(|config| omnibci_sdk::stm32::Configuration::from(config).validate());
        assert!(result.is_err());
    }
    for rate in [250u16, 500, 1000] {
        let mut with_rate = valid.clone();
        with_rate["sample_rate_hz"] = serde_json::json!(rate);
        let config = serde_json::from_value::<Stm32Config>(with_rate).unwrap();
        let sdk_config = omnibci_sdk::stm32::Configuration::from(config);
        assert_eq!(sdk_config.sample_rate_hz, rate);
        assert!(sdk_config.validate().is_ok());
    }
    let omitted_rate = serde_json::json!({"mode":0,"enabled_mask":4294967295u32,"bias_mask":4294967295u32,"loff_mask":0,"gains":vec![24;32]});
    let config = serde_json::from_value::<Stm32Config>(omitted_rate).unwrap();
    assert_eq!(config.sample_rate_hz, 250);
}
#[test]
fn metadata_json_keeps_legacy_fields_and_exposes_components() {
    let metadata = omnibci_sdk::transport::DeviceMetadata {
        stm32: Some(omnibci_sdk::transport::ComponentFirmware {
            version: Some("32.1.0".into()),
            revision: Some("012345abcdef".into()),
            dirty: Some(true),
            state: "available".into(),
            protocol: "EEG V3 路 Control V1".into(),
        }),
        e73: None,
        firmware: "STM32 32.1.0".into(),
        hardware: "STM32H563".into(),
        protocol: "EEG V3".into(),
    };
    let value = metadata_json(metadata);
    assert_eq!(value["firmware"], "STM32 32.1.0");
    assert_eq!(value["hardware"], "STM32H563");
    assert_eq!(value["protocol"], "EEG V3");
    assert_eq!(value["stm32"]["version"], "32.1.0");
    assert_eq!(value["stm32"]["revision"], "012345abcdef");
    assert_eq!(value["stm32"]["dirty"].as_bool(), Some(true));
    assert_eq!(value["stm32"]["state"], "available");
    assert_eq!(value["stm32"]["protocol"], "EEG V3 路 Control V1");
    assert!(value["e73"].is_null());
}

#[cfg(feature = "eeg8")]
#[test]
fn native_esp32_configuration_supports_2000_hz() {
    for rate in [250u16, 500, 1000, 2000] {
        let json = serde_json::json!({
            "reference": 0,
            "mode": 0,
            "enabled_mask": 255,
            "bias_mask": 255,
            "srb2_mask": 0,
            "gains": vec![24; 8],
            "sample_rate_hz": rate,
        })
        .to_string();
        let (_config, parsed_rate) = esp32_config(&json).expect("valid ESP32 config");
        assert_eq!(parsed_rate, usize::from(rate));
    }
}
