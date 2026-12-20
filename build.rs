//! Consumers pin SDK revisions independently. Gate the Rust API only.
fn main() {
    let file = "sdk/Cargo.toml";
    println!("cargo:rerun-if-changed={file}");
    println!("cargo:rustc-check-cfg=cfg(sdk_usb_inspection)");
    let text = std::fs::read_to_string(file).expect("SDK manifest");
    let mut metadata = false;
    for line in text.lines().map(str::trim) {
        if line.starts_with('[') {
            metadata = line == "[package.metadata.omnibci]";
        } else if metadata
            && line
                .split_once('=')
                .is_some_and(|(k, v)| k.trim() == "usb-inspection" && v.trim() == "1")
        {
            println!("cargo:rustc-cfg=sdk_usb_inspection");
            break;
        }
    }
}
