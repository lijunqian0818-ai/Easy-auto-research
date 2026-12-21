//! Windows: put the app's icon (app/icon.ico) and a manifest into the program (see src/winres.rs).

#[path = "src/winres.rs"]
mod winres;

fn main() {
    println!("cargo:rerun-if-changed=build.rs");
    println!("cargo:rerun-if-changed=src/winres.rs");
    println!("cargo:rerun-if-changed=../app/icon.ico");
    if std::env::var("CARGO_CFG_TARGET_OS").as_deref() != Ok("windows") {
        return;
    }
    let arch = std::env::var("CARGO_CFG_TARGET_ARCH").unwrap_or_default();
    let (machine, reloc) = winres::machine(&arch).unwrap_or_else(|| panic!("no resource object for {arch}"));
    let ico = std::fs::read("../app/icon.ico").expect("app/icon.ico");
    let out = std::path::PathBuf::from(std::env::var("OUT_DIR").unwrap()).join("ear-resources.o");
    std::fs::write(&out, winres::resource_object(&winres::app_resources(&ico), machine, reloc)).unwrap();
    println!("cargo:rustc-link-arg-bins={}", out.display());
}
