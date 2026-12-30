//! Puts the icon, the version and the manifest into Mastarr.exe.
use std::{env, fs, path::Path};

fn main() {
    println!("cargo:rerun-if-changed=mastarr.manifest");
    println!("cargo:rerun-if-changed=mastarr.ico");
    println!("cargo:rerun-if-env-changed=MASTARR_VERSION");
    let version = env::var("MASTARR_VERSION").unwrap_or_else(|_| env::var("CARGO_PKG_VERSION").unwrap());
    println!("cargo:rustc-env=MASTARR_VERSION={version}");
    let mut numbers: Vec<u16> = version.split('.').map(|n| n.parse().unwrap_or(0)).collect();
    numbers.resize(4, 0);
    let commas = numbers.iter().map(u16::to_string).collect::<Vec<_>>().join(",");
    let here = env::var("CARGO_MANIFEST_DIR").unwrap().replace('\\', "/");
    let rc = format!(
        r#"#pragma code_page(65001)
1 ICON "{here}/mastarr.ico"
1 24 "{here}/mastarr.manifest"
1 VERSIONINFO
FILEVERSION {commas}
PRODUCTVERSION {commas}
FILEOS 0x40004
FILETYPE 0x1
BEGIN
  BLOCK "StringFileInfo"
  BEGIN
    BLOCK "040904B0"
    BEGIN
      VALUE "CompanyName", "Mastarr"
      VALUE "FileDescription", "Mastarr"
      VALUE "FileVersion", "{version}"
      VALUE "InternalName", "Mastarr"
      VALUE "LegalCopyright", "GPL-3.0"
      VALUE "OriginalFilename", "Mastarr.exe"
      VALUE "ProductName", "Mastarr"
      VALUE "ProductVersion", "{version}"
    END
  END
  BLOCK "VarFileInfo"
  BEGIN
    VALUE "Translation", 0x409, 1200
  END
END
"#
    );
    let file = Path::new(&env::var("OUT_DIR").unwrap()).join("mastarr.rc");
    fs::write(&file, rc).unwrap();
    embed_resource::compile(&file, embed_resource::NONE).manifest_required().unwrap();
}
