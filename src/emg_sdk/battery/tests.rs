use super::*;

#[test]
fn address_suffix_does_not_disable_dongle_battery_polling() {
    for version in ["2.1.16", "2.1.17", "2.1.18"] {
        let line =
            format!("EMG BLE v10 / 8ch / 1000 Hz / Dongle USB {version} / MAC AA:BB:CC:DD:EE:FF");
        let now = Instant::now();
        let mut ctl = Controller::default();
        ctl.configure(capability("1.11.31", &line, true), now);
        assert_eq!(ctl.tick(now, true), Some(vec![GET_BATTERY]));
    }
    for fields in [
        "MAC AA:BB:CC:DD:EE:FF",
        "Dongle USB 2.1.1 / MAC AA:BB:CC:DD:EE:FF",
        "Dongle USB 2.1.17x / MAC AA:BB:CC:DD:EE:FF",
        "Dongle USB 2.1.17 / Dongle USB 2.1.17",
    ] {
        assert!(capability("1.11.31", &format!("EMG BLE v10 / {fields}"), true).is_err());
    }
    assert!(capability("1.11.31", "EMG BLE v10", false).is_ok());
}

#[test]
fn parses_valid_battery_reply_and_preserves_sample_age() {
    let mut reply = [0_u8; 20];
    reply[1] = GET_BATTERY;
    reply[2] = 1;
    reply[3] = 0x03; // supported | valid
    reply[4..6].copy_from_slice(&3980_u16.to_le_bytes());
    reply[6..8].copy_from_slice(&2048_u16.to_le_bytes());
    reply[8..12].copy_from_slice(&7_u32.to_le_bytes());
    reply[12..16].copy_from_slice(&250_u32.to_le_bytes());
    reply[16..18].copy_from_slice(&1990_u16.to_le_bytes());

    let parsed = parse(&reply).unwrap();
    assert!(parsed.supported && parsed.valid && !parsed.fault && !parsed.saturated);
    assert_eq!(parsed.millivolts, 3980);

    let now = Instant::now();
    let mut ctl = Controller::default();
    ctl.configure(
        capability("1.11.10", "EMG BLE v10 / Dongle USB 2.1.7", true),
        now,
    );
    assert_eq!(ctl.tick(now, true), Some(vec![GET_BATTERY]));
    ctl.receive(Ok(parsed.clone()), now + Duration::from_millis(50));
    assert_eq!(
        ctl.view.label(now + Duration::from_millis(50)),
        "电池 3.98 V"
    );

    // Re-reading same sample_counter must not move sampled_at forward.
    let first_at = ctl.view.sampled_at.unwrap();
    let due = now + POLL_INTERVAL;
    assert_eq!(ctl.tick(due, true), Some(vec![GET_BATTERY]));
    ctl.receive(Ok(parsed), due + Duration::from_millis(20));
    assert_eq!(ctl.view.sampled_at.unwrap(), first_at);
}

#[test]
fn sentinel_age_never_becomes_a_sample_time() {
    let now = Instant::now();
    assert_eq!(sample_time(u32::MAX, now), None);
    assert_eq!(
        sample_time(250, now),
        Some(now - Duration::from_millis(250))
    );
    assert_eq!(sample_time(0, now), Some(now));
}

#[test]
fn receive_treats_sentinel_age_as_no_valid_sample() {
    let mut reply = [0_u8; 20];
    reply[1] = GET_BATTERY;
    reply[2] = 1;
    reply[3] = 0x03; // supported | valid
    reply[4..6].copy_from_slice(&3980_u16.to_le_bytes());
    reply[8..12].copy_from_slice(&7_u32.to_le_bytes());
    reply[12..16].copy_from_slice(&u32::MAX.to_le_bytes()); // "no sample" sentinel
    reply[16..18].copy_from_slice(&1990_u16.to_le_bytes());
    let status = parse(&reply).unwrap();
    assert!(status.valid && status.millivolts > 0);

    let now = Instant::now();
    let mut ctl = Controller::default();
    ctl.configure(Ok(()), now);
    assert_eq!(ctl.tick(now, true), Some(vec![GET_BATTERY]));
    ctl.receive(Ok(status), now + Duration::from_millis(50));
    assert_eq!(ctl.view.error.as_deref(), Some("没有有效电池电压样本"));
    assert_eq!(ctl.view.sampled_at, None);
    assert_eq!(ctl.view.status.as_ref().unwrap().millivolts, 3980);
}

#[test]
fn battery_label_distinguishes_the_first_poll_from_unsupported_firmware() {
    let now = Instant::now();
    let mut ctl = Controller::default();
    let protocol = "EMG BLE v10 / 8ch / 1000 Hz / Dongle USB 2.1.18 / MAC 12:34:56:78:9A:BC";
    ctl.configure(capability("1.11.36", protocol, true), now);
    assert_eq!(ctl.view.label(now), "电池 读取中…");
    assert_eq!(ctl.tick(now, true), Some(vec![GET_BATTERY]));
    assert_eq!(ctl.view.label(now), "电池 读取中…");
    ctl.configure(capability("1.11.1", protocol, true), now);
    assert_eq!(ctl.view.label(now), "电池 不可用");
    assert!(ctl.tick(now, true).is_none());
}
