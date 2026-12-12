//! Fails when Cargo.toml lists a crate that no Rust source uses.
//! Cargo itself does not warn about unused dependencies (Phase 5 removed 9 of them by hand).

use std::fs;
use std::path::{Path, PathBuf};

fn rust_files(dir: &Path, out: &mut Vec<PathBuf>) {
    let Ok(entries) = fs::read_dir(dir) else { return };
    for entry in entries.flatten() {
        let path = entry.path();
        if path.is_dir() {
            rust_files(&path, out);
        } else if path.extension().is_some_and(|e| e == "rs") {
            out.push(path);
        }
    }
}

/// Crate names (as `use` sees them) listed in one `[section]` of Cargo.toml.
fn section_crates(manifest: &str, section: &str) -> Vec<String> {
    let mut in_section = false;
    let mut crates = Vec::new();
    for line in manifest.lines() {
        let line = line.trim();
        if line.starts_with('[') {
            in_section = line == section;
            continue;
        }
        if !in_section || line.is_empty() || line.starts_with('#') {
            continue;
        }
        if let Some((name, _)) = line.split_once('=') {
            crates.push(name.trim().replace('-', "_"));
        }
    }
    crates
}

fn unused(crates: &[String], dirs: &[&str]) -> Vec<String> {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let mut files = Vec::new();
    for dir in dirs {
        let path = root.join(dir);
        if path.is_file() {
            files.push(path);
        } else {
            rust_files(&path, &mut files);
        }
    }
    let this_file = root.join("tests/unused_dependencies.rs");
    let sources: String = files
        .iter()
        .filter(|f| **f != this_file)
        .filter_map(|f| fs::read_to_string(f).ok())
        .collect();
    crates
        .iter()
        .filter(|name| {
            ![format!("{name}::"), format!("{name}!"), format!("use {name}"), format!("{name}::{{")]
                .iter()
                .any(|pattern| sources.contains(pattern.as_str()))
        })
        .cloned()
        .collect()
}

#[test]
fn every_dependency_is_used() {
    let manifest = fs::read_to_string(Path::new(env!("CARGO_MANIFEST_DIR")).join("Cargo.toml")).unwrap();
    let mut missing = unused(&section_crates(&manifest, "[dependencies]"), &["src"]);
    missing.extend(unused(&section_crates(&manifest, "[dev-dependencies]"), &["src", "tests"]));
    missing.extend(unused(&section_crates(&manifest, "[build-dependencies]"), &["build.rs", "build"]));
    assert!(missing.is_empty(), "Cargo.toml lists crates that no Rust source uses: {missing:?}");
}

#[test]
fn the_check_finds_an_unused_crate() {
    let manifest = "[dependencies]\nserde = \"1\"\nnot-used-anywhere = \"1\"\n";
    assert_eq!(unused(&section_crates(manifest, "[dependencies]"), &["src"]), vec!["not_used_anywhere"]);
}
