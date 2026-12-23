//! Consumers pin SDK revisions independently. Gate the Rust API only.
fn main() {
    let file = "sdk/Cargo.toml";
    println!("cargo:rerun-if-changed={file}");
    println!("cargo:rustc-check-cfg=cfg(sdk_usb_inspection)");
    println!("cargo:rustc-check-cfg=cfg(sdk_radio_inspection)");
    println!("cargo:rustc-check-cfg=cfg(sdk_usb_rate_pilot)");
    println!("cargo:rustc-check-cfg=cfg(sdk_radio_pilots)");
    println!("cargo:rustc-check-cfg=cfg(sdk_m5_tasks)");
    println!("cargo:rustc-check-cfg=cfg(sdk_m6_maintenance)");
    let radio = "sdk/src/discovery/radio.rs";
    println!("cargo:rerun-if-changed={radio}");
    let text = std::fs::read_to_string(file).expect("SDK manifest");
    let mut metadata = false;
    for line in text.lines().map(str::trim) {
        if line.starts_with('[') {
            metadata = line == "[package.metadata.omnibci]";
        } else if metadata && let Some((k, v)) = line.split_once('=') {
            match (k.trim(), v.trim()) {
                ("usb-inspection", "1") => {
                    println!("cargo:rustc-cfg=sdk_usb_inspection");
                    if std::path::Path::new(radio).is_file() {
                        println!("cargo:rustc-cfg=sdk_radio_inspection");
                    }
                }
                ("usb-rate-pilot", "1") => println!("cargo:rustc-cfg=sdk_usb_rate_pilot"),
                ("radio-pilots", "1") => println!("cargo:rustc-cfg=sdk_radio_pilots"),
                ("m5-tasks", "1") => println!("cargo:rustc-cfg=sdk_m5_tasks"),
                ("m6-maintenance", "1") => println!("cargo:rustc-cfg=sdk_m6_maintenance"),
                _ => {}
            }
        }
    }
}
