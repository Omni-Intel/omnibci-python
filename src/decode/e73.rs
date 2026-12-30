//! Offline E73 BLE.1 V3 envelopes. SDK 0.6.1's live decoder is private and
//! requires an initial ACK cursor. A complete capture can instead be ordered
//! by block ID before passing the inner records to the SDK's STM32 parser.
use omnibci_sdk::protocol::crc16_ccitt;
use pyo3::{PyResult, exceptions::PyValueError};

const MAGIC: &[u8] = &[0xb1, 0x4b, 3];
const HEADER: usize = 20;
const OVERHEAD: usize = HEADER + 2;

fn sealed(packet: &[u8]) -> bool {
    let (body, crc) = packet.split_at(packet.len() - 2);
    crc16_ccitt(body).to_le_bytes() == crc
}

pub(super) fn unwrap_capture(mut bytes: &[u8]) -> PyResult<Vec<u8>> {
    let mut session = None;
    let mut origin = None;
    let mut records = Vec::new();
    while bytes.len() >= OVERHEAD {
        if !bytes.starts_with(MAGIC) {
            bytes = &bytes[1..];
            continue;
        }
        let size = OVERHEAD + usize::from(u16::from_le_bytes([bytes[18], bytes[19]]));
        // Resynchronize only at another envelope, never at an inner frame.
        if size > OVERHEAD + 128 || size > bytes.len() || !sealed(&bytes[..size]) {
            bytes = &bytes[1..];
            continue;
        }
        let (packet, rest) = bytes.split_at(size);
        bytes = rest;
        // Ignore loss markers and control replies. Missing records remain gaps.
        if packet[3] & !1 != 0 || packet[16] != 1 {
            continue;
        }
        let raw = &packet[HEADER..size - 2];
        let valid = match packet[17] {
            1 => {
                raw.len() == 128
                    && raw.starts_with(&[0xa5, 0x5a, 3, 1])
                    && packet[12..16] == raw[4..8]
                    && raw[123] <= 4
                    && raw[124] <= 2
                    && raw[125] == 4
            }
            2 => {
                raw.len() == 48 && raw.starts_with(&[0xa5, 0x5a, 1, 2]) && packet[12..16] == [0; 4]
            }
            _ => false,
        };
        if !valid || !sealed(raw) {
            continue;
        }
        let current = &packet[4..8];
        if *session.get_or_insert(current) != current {
            return Err(PyValueError::new_err("decode E73 BLE sessions separately"));
        }
        let id = u32::from_le_bytes(packet[8..12].try_into().unwrap());
        // Signed distances preserve order across u32 wrap for captures shorter
        // than half the ID space, including retransmissions before the first ID.
        let offset = id.wrapping_sub(*origin.get_or_insert(id)) as i32;
        records.push((offset, raw));
    }
    records.sort_unstable_by_key(|&(offset, _)| offset);
    if let (Some(first), Some(last)) = (records.first(), records.last())
        && last.0.abs_diff(first.0) >= 1 << 31
    {
        return Err(PyValueError::new_err("ambiguous E73 BLE block order"));
    }
    if records
        .windows(2)
        .any(|w| w[0].0 == w[1].0 && w[0].1 != w[1].1)
    {
        return Err(PyValueError::new_err("conflicting E73 BLE block payloads"));
    }
    records.dedup_by_key(|(offset, _)| *offset);
    let mut ordered = Vec::with_capacity(records.iter().map(|(_, raw)| raw.len()).sum());
    for (_, raw) in records {
        ordered.extend_from_slice(raw);
    }
    Ok(ordered)
}
