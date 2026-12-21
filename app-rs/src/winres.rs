//! The Windows resources of the program (the icon and the manifest) as a COFF object for the linker: a file with
//! one .rsrc section holding the resource tree. build.rs includes this file (`#[path]`) and hands the object to
//! the linker, so no resource compiler (rc.exe, windres) is needed; rustup's MinGW toolchain has neither.
//! It is also part of the library, so its tests check the tree it writes.

#![allow(dead_code)]

pub const RT_ICON: u32 = 3;
pub const RT_GROUP_ICON: u32 = 14;
pub const RT_MANIFEST: u32 = 24;
const LANG_EN_US: u32 = 0x0409;

pub const MANIFEST: &str = r#"<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<assembly xmlns="urn:schemas-microsoft-com:asm.v1" manifestVersion="1.0">
  <assemblyIdentity type="win32" name="EasyAutoResearch.App" version="1.0.0.0"/>
  <trustInfo xmlns="urn:schemas-microsoft-com:asm.v3">
    <security><requestedPrivileges><requestedExecutionLevel level="asInvoker" uiAccess="false"/></requestedPrivileges></security>
  </trustInfo>
  <compatibility xmlns="urn:schemas-microsoft-com:compatibility.v1">
    <application><supportedOS Id="{8e0f7a12-bfb3-4fe8-b9a5-48fd50a15a9a}"/></application>
  </compatibility>
  <application xmlns="urn:schemas-microsoft-com:asm.v3">
    <windowsSettings>
      <dpiAware xmlns="http://schemas.microsoft.com/SMI/2005/WindowsSettings">true/pm</dpiAware>
      <dpiAwareness xmlns="http://schemas.microsoft.com/SMI/2016/WindowsSettings">PerMonitorV2</dpiAwareness>
    </windowsSettings>
  </application>
  <dependency>
    <dependentAssembly>
      <assemblyIdentity type="win32" name="Microsoft.Windows.Common-Controls" version="6.0.0.0"
                        processorArchitecture="*" publicKeyToken="6595b64144ccf1df" language="*"/>
    </dependentAssembly>
  </dependency>
</assembly>
"#;

fn u16le(b: &[u8], at: usize) -> u16 {
    u16::from_le_bytes([b[at], b[at + 1]])
}

fn u32le(b: &[u8], at: usize) -> u32 {
    u32::from_le_bytes([b[at], b[at + 1], b[at + 2], b[at + 3]])
}

/// The images of an .ico file and the RT_GROUP_ICON that lists them (ids 1..n).
pub fn icon_resources(ico: &[u8]) -> (Vec<Vec<u8>>, Vec<u8>) {
    assert!(ico.len() >= 6 && u16le(ico, 2) == 1, "app/icon.ico is not an icon file");
    let count = u16le(ico, 4) as usize;
    let mut images = Vec::new();
    let mut group = vec![0, 0, 1, 0];
    group.extend((count as u16).to_le_bytes());
    for i in 0..count {
        let e = 6 + 16 * i;
        let size = u32le(ico, e + 8) as usize;
        let offset = u32le(ico, e + 12) as usize;
        images.push(ico[offset..offset + size].to_vec());
        group.extend(&ico[e..e + 8]); // width, height, colors, reserved, planes, bit count
        group.extend((size as u32).to_le_bytes());
        group.extend(((i + 1) as u16).to_le_bytes());
    }
    (images, group)
}

/// A COFF object whose .rsrc section holds the resource tree (type -> id -> language -> data).
pub fn resource_object(resources: &[(u32, u32, Vec<u8>)], machine: u16, reloc_addr32nb: u16) -> Vec<u8> {
    let mut types: Vec<u32> = resources.iter().map(|r| r.0).collect();
    types.sort();
    types.dedup();
    // layout: root, one table per type, one per (type, id), then the data entries, then the data
    let dir = |n: usize| 16 + 8 * n;
    let mut size = dir(types.len());
    let mut type_at = Vec::new();
    for t in &types {
        type_at.push(size);
        size += dir(resources.iter().filter(|r| r.0 == *t).count());
    }
    let mut name_at = Vec::new();
    for _ in resources {
        name_at.push(size);
        size += dir(1);
    }
    let entries_at = size;
    size += 16 * resources.len();
    let mut data_at = Vec::new();
    for r in resources {
        size = (size + 7) & !7;
        data_at.push(size);
        size += r.2.len();
    }
    let mut sec = vec![0u8; (size + 3) & !3];
    let put32 = |sec: &mut Vec<u8>, at: usize, v: u32| sec[at..at + 4].copy_from_slice(&v.to_le_bytes());
    let table = |sec: &mut Vec<u8>, at: usize, n: usize| sec[at + 14..at + 16].copy_from_slice(&(n as u16).to_le_bytes());
    table(&mut sec, 0, types.len());
    for (i, t) in types.iter().enumerate() {
        put32(&mut sec, 16 + 8 * i, *t);
        put32(&mut sec, 20 + 8 * i, 0x8000_0000 | type_at[i] as u32);
        let of_type: Vec<usize> = (0..resources.len()).filter(|&k| resources[k].0 == *t).collect();
        table(&mut sec, type_at[i], of_type.len());
        for (j, &k) in of_type.iter().enumerate() {
            put32(&mut sec, type_at[i] + 16 + 8 * j, resources[k].1);
            put32(&mut sec, type_at[i] + 20 + 8 * j, 0x8000_0000 | name_at[k] as u32);
        }
    }
    let mut relocs = Vec::new();
    for (k, r) in resources.iter().enumerate() {
        table(&mut sec, name_at[k], 1);
        put32(&mut sec, name_at[k] + 16, LANG_EN_US);
        let entry = entries_at + 16 * k;
        put32(&mut sec, name_at[k] + 20, entry as u32);
        put32(&mut sec, entry, data_at[k] as u32); // the linker adds the section's address (relocation below)
        put32(&mut sec, entry + 4, r.2.len() as u32);
        sec[data_at[k]..data_at[k] + r.2.len()].copy_from_slice(&r.2);
        relocs.push(entry as u32);
    }
    // the object file: header, one section, its data, its relocations, one symbol (.rsrc), an empty string table
    let data_ptr = 20 + 40;
    let reloc_ptr = data_ptr + sec.len();
    let sym_ptr = reloc_ptr + 10 * relocs.len();
    let mut out = Vec::new();
    out.extend(machine.to_le_bytes());
    out.extend(1u16.to_le_bytes());
    out.extend(0u32.to_le_bytes());
    out.extend((sym_ptr as u32).to_le_bytes());
    out.extend(1u32.to_le_bytes());
    out.extend(0u16.to_le_bytes());
    out.extend(0u16.to_le_bytes());
    out.extend(b".rsrc\0\0\0");
    out.extend(0u32.to_le_bytes());
    out.extend(0u32.to_le_bytes());
    out.extend((sec.len() as u32).to_le_bytes());
    out.extend((data_ptr as u32).to_le_bytes());
    out.extend((reloc_ptr as u32).to_le_bytes());
    out.extend(0u32.to_le_bytes());
    out.extend((relocs.len() as u16).to_le_bytes());
    out.extend(0u16.to_le_bytes());
    out.extend(0x4030_0040u32.to_le_bytes()); // initialized data, 4-byte aligned, read
    out.extend(&sec);
    for at in relocs {
        out.extend(at.to_le_bytes());
        out.extend(0u32.to_le_bytes()); // symbol 0: .rsrc
        out.extend(reloc_addr32nb.to_le_bytes());
    }
    out.extend(b".rsrc\0\0\0");
    out.extend(0u32.to_le_bytes());
    out.extend(1i16.to_le_bytes());
    out.extend(0u16.to_le_bytes());
    out.push(3); // static
    out.push(0);
    out.extend(4u32.to_le_bytes());
    out
}

/// The program's resources from the bytes of app/icon.ico.
pub fn app_resources(ico: &[u8]) -> Vec<(u32, u32, Vec<u8>)> {
    let (images, group) = icon_resources(ico);
    let mut resources: Vec<(u32, u32, Vec<u8>)> =
        images.into_iter().enumerate().map(|(i, img)| (RT_ICON, i as u32 + 1, img)).collect();
    resources.push((RT_GROUP_ICON, 1, group));
    resources.push((RT_MANIFEST, 1, MANIFEST.as_bytes().to_vec()));
    resources
}

/// (machine, ADDR32NB relocation type) for a target architecture.
pub fn machine(arch: &str) -> Option<(u16, u16)> {
    match arch {
        "x86_64" => Some((0x8664, 3)), // IMAGE_REL_AMD64_ADDR32NB
        "aarch64" => Some((0xAA64, 2)), // IMAGE_REL_ARM64_ADDR32NB
        "x86" => Some((0x014C, 7)),     // IMAGE_REL_I386_DIR32NB
        _ => None,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn u32at(b: &[u8], at: usize) -> u32 {
        u32::from_le_bytes(b[at..at + 4].try_into().unwrap())
    }

    /// Walk the tree the way Windows does and find every resource's bytes again.
    #[test]
    fn the_resource_tree_leads_to_every_resource() {
        let ico = std::fs::read(concat!(env!("CARGO_MANIFEST_DIR"), "/../app/icon.ico")).unwrap();
        let resources = app_resources(&ico);
        let obj = resource_object(&resources, 0x8664, 3);
        assert_eq!(u16::from_le_bytes([obj[0], obj[1]]), 0x8664);
        assert_eq!(&obj[20..28], b".rsrc\0\0\0");
        let size = u32at(&obj, 20 + 16) as usize;
        let data = u32at(&obj, 20 + 20) as usize;
        let nrel = u16::from_le_bytes([obj[20 + 32], obj[20 + 33]]) as usize;
        assert_eq!(nrel, resources.len());
        let sec = &obj[data..data + size];
        let entries = |at: usize| {
            let n = u16::from_le_bytes([sec[at + 12], sec[at + 13]]) as usize + u16::from_le_bytes([sec[at + 14], sec[at + 15]]) as usize;
            (0..n).map(|i| (u32at(sec, at + 16 + 8 * i), u32at(sec, at + 20 + 8 * i))).collect::<Vec<_>>()
        };
        let mut found = 0;
        let mut last_type = 0;
        for (kind, sub) in entries(0) {
            assert!(kind > last_type, "types in ascending order");
            last_type = kind;
            assert!(sub & 0x8000_0000 != 0);
            for (id, sub2) in entries((sub & 0x7fff_ffff) as usize) {
                let langs = entries((sub2 & 0x7fff_ffff) as usize);
                assert_eq!(langs.len(), 1);
                let entry = langs[0].1 as usize;
                assert!(langs[0].1 & 0x8000_0000 == 0, "a leaf");
                let (at, len) = (u32at(sec, entry) as usize, u32at(sec, entry + 4) as usize);
                let want = resources.iter().find(|r| r.0 == kind && r.1 == id).unwrap();
                assert_eq!(&sec[at..at + len], want.2.as_slice());
                found += 1;
            }
        }
        assert_eq!(found, resources.len());
        // the group icon lists the 7 images of app/icon.ico, ids 1..7
        let group = &resources.iter().find(|r| r.0 == RT_GROUP_ICON).unwrap().2;
        assert_eq!(u16::from_le_bytes([group[4], group[5]]), 7);
        assert_eq!(group.len(), 6 + 14 * 7);
        assert_eq!(machine("x86_64"), Some((0x8664, 3)));
    }
}
