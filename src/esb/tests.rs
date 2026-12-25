use super::*;

#[test]
fn parse_esb_address_accepts_port_and_board_id() {
    assert_eq!(parse_esb_address("COM28").unwrap(), ("COM28", None));
    assert_eq!(
        parse_esb_address("/dev/ttyACM0").unwrap(),
        ("/dev/ttyACM0", None)
    );
    assert_eq!(
        parse_esb_address("COM28?board=A344B3C4FCB2E83F").unwrap(),
        ("COM28", Some(0xA344_B3C4_FCB2_E83F))
    );
    assert_eq!(
        parse_esb_address("/dev/ttyACM0?board=a344b3c4fcb2e83f").unwrap(),
        ("/dev/ttyACM0", Some(0xA344_B3C4_FCB2_E83F))
    );
}

#[test]
fn parse_esb_address_rejects_malformed_inputs() {
    for bad in [
        "",
        "?board=A344B3C4FCB2E83F",
        "COM28?",
        "COM28?id=A344B3C4FCB2E83F",
        "COM28?board=",
        "COM28?board=A344",
        "COM28?board=ZZZZZZZZZZZZZZZZ",
        "COM28?board=0000000000000000",
        "COM28?board=A344B3C4FCB2E83F&extra=1",
    ] {
        assert!(
            parse_esb_address(bad).is_err(),
            "expected error for ESB address {bad:?}"
        );
    }
}

#[test]
fn expired_requests_do_not_start_usb_probes() {
    let deadline = Deadline::start(Duration::ZERO).unwrap();
    assert_eq!(
        deadline.probe::<()>(|_| panic!("late probe")),
        Err(Error::Timeout)
    );
    assert_eq!(discover_dongles(Duration::ZERO), Err(Error::Timeout));
    assert!(matches!(
        connect("COM28", Duration::ZERO),
        Err(Error::Timeout)
    ));
}

#[test]
fn timer_cancels_a_blocked_probe() {
    let deadline = Deadline::start(Duration::from_millis(30)).unwrap();
    let token = deadline.cancel.clone();
    let limit = Instant::now() + Duration::from_secs(3);
    let result = deadline.probe(|cancel| {
        while !cancel.is_cancelled() && Instant::now() < limit {
            thread::sleep(Duration::from_millis(1));
        }
        cancel.check()
    });
    assert_eq!(result, Err(Error::Timeout));
    // The caller may have been descheduled before entering the probe.
    while !token.is_cancelled() && Instant::now() < limit {
        thread::sleep(Duration::from_millis(1));
    }
    assert!(token.is_cancelled());
}

#[test]
fn late_success_and_cancelled_transport_errors_are_timeouts() {
    for result in [Ok(()), Err("cancelled".to_string())] {
        let deadline = Deadline::start(Duration::from_secs(10)).unwrap();
        assert_eq!(
            deadline.probe(|cancel| {
                cancel.cancel();
                result
            }),
            Err(Error::Timeout)
        );
    }
}

#[test]
fn early_results_preserve_transport_errors_and_disarm_timer() {
    let deadline = Deadline::start(Duration::from_secs(10)).unwrap();
    let token = deadline.cancel.clone();
    assert_eq!(deadline.probe(|_| Ok(42)), Ok(42));
    assert_eq!(
        deadline.probe::<()>(|_| Err("failed".into())),
        Err(Error::Transport("failed".into()))
    );
    drop(deadline);
    assert!(!token.is_cancelled());
}

#[test]
fn passive_receiver_list_requires_a_dedicated_non_maintenance_descriptor() {
    use omnibci_sdk::discovery::UsbDescriptor;
    let base = Candidate {
        key: "COM8".into(),
        address: "COM8".into(),
        link: Link::Esb,
        name: "receiver".into(),
        hint: None,
        rssi_dbm: None,
        usb: Some(UsbDescriptor {
            vid: 0x2fe3,
            pid: 0xb412,
            manufacturer: None,
            product: None,
            interface: None,
            serial: Some("private-serial".into()),
        }),
    };
    let mut dfu = base.clone();
    dfu.usb.as_mut().unwrap().product = Some("DFU".into());
    let mut cable = base.clone();
    cable.link = Link::Usb;
    let mut missing = base.clone();
    missing.usb = None;
    let mut other = base.clone();
    other.usb.as_mut().unwrap().pid = 123;
    let devices = receiver_list(vec![dfu, missing, cable, base, other]);
    assert_eq!(
        devices,
        serde_json::json!([{"port":"COM8","name":"receiver","vid":0x2fe3,"pid":0xb412}])
    );
}
