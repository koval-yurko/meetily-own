//! Fails when a bare `{` block opens right after another opening brace, e.g.
//! `fn f() {` + `{`: the shape left behind when a `#[cfg(...)]` branch is removed
//! but its braces stay (Phase 5 removed these by hand).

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

/// 1-based line numbers of bare `{` lines whose previous non-blank line ends with `{`.
fn bare_blocks(source: &str) -> Vec<usize> {
    let lines: Vec<&str> = source.lines().collect();
    let mut found = Vec::new();
    for (i, line) in lines.iter().enumerate() {
        if line.trim() != "{" {
            continue;
        }
        let previous = lines[..i].iter().rev().map(|l| l.trim()).find(|l| !l.is_empty());
        if previous.is_some_and(|p| p.ends_with('{')) {
            found.push(i + 1);
        }
    }
    found
}

#[test]
fn no_bare_block_directly_inside_another_block() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let mut files = Vec::new();
    rust_files(&root.join("src"), &mut files);
    let hits: Vec<String> = files
        .iter()
        .flat_map(|file| {
            let source = fs::read_to_string(file).unwrap();
            bare_blocks(&source)
                .into_iter()
                .map(move |line| format!("{}:{line}", file.strip_prefix(root).unwrap().display()))
        })
        .collect();
    assert!(hits.is_empty(), "bare {{ }} blocks left from removed cfg branches: {hits:?}");
}

#[test]
fn the_check_finds_a_bare_block() {
    let source = "fn f() -> u8 {\n\n    {\n        1\n    }\n}\n\nfn g() {\n    let x = {\n        2\n    };\n}\n";
    assert_eq!(bare_blocks(source), vec![3]);
}
