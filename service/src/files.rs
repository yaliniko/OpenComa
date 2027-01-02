//! Task files: input/ goes to the VM, the VM's output is received into output/.
//! Transfer: names and sizes in one JSON line, followed by the file contents back to back.
use serde_json::{Value, json};
use std::fs::{self, File};
use std::io::{self, BufRead, Read, Write};
use std::path::{Path, PathBuf};

const MAX_FILES: usize = 10_000;

/// Turns a name given by the VM into a path that cannot leave the root folder and is valid on Windows.
fn safe_path(name: &str) -> Option<PathBuf> {
    if name.is_empty() || name.len() > 200 {
        return None;
    }
    let mut path = PathBuf::new();
    for part in name.split('/') {
        let stem = part.split('.').next()?.trim_end().to_ascii_uppercase();
        let reserved = matches!(stem.as_str(), "CON" | "PRN" | "AUX" | "NUL" | "CONIN$" | "CONOUT$")
            || ((stem.starts_with("COM") || stem.starts_with("LPT")) && stem.chars().count() == 4);
        if part.is_empty() || reserved || part.ends_with(['.', ' ']) || part.contains(|c: char| c.is_control() || "\\:<>\"|?*".contains(c)) {
            return None;
        }
        path.push(part);
    }
    Some(path)
}

fn list_files(root: &Path, dir: &Path, list: &mut Vec<(String, u64)>) -> io::Result<()> {
    for entry in fs::read_dir(dir)? {
        let entry = entry?;
        let kind = entry.file_type()?;
        if kind.is_dir() {
            list_files(root, &entry.path(), list)?;
        } else if kind.is_file() {
            let name = entry.path().strip_prefix(root).unwrap().to_string_lossy().replace('\\', "/");
            list.push((name, entry.metadata()?.len()));
        }
    }
    Ok(())
}

pub fn send(root: &Path, mut vm: impl Write) -> io::Result<()> {
    let mut list = Vec::new();
    if root.is_dir() {
        list_files(root, root, &mut list)?;
    }
    let files: Vec<Value> = list.iter().map(|(name, size)| json!({"name": name, "size": size})).collect();
    writeln!(vm, "{}", json!({"files": files}))?;
    for (name, size) in &list {
        if io::copy(&mut File::open(root.join(name))?.take(*size), &mut vm)? != *size {
            return Err(io::Error::other(format!("{name} changed while being sent")));
        }
    }
    Ok(())
}

/// Returns the names of the skipped files.
pub fn receive(root: &Path, list: &Value, reader: &mut impl BufRead, limit: u64) -> io::Result<Vec<String>> {
    let invalid = |m: &str| io::Error::new(io::ErrorKind::InvalidData, m.to_string());
    let list = list.as_array().filter(|l| l.len() <= MAX_FILES).ok_or_else(|| invalid("the output list is invalid or too long"))?;
    let mut files = Vec::new();
    let mut total = 0u64;
    for f in list {
        let (Some(name), Some(size)) = (f["name"].as_str(), f["size"].as_u64()) else {
            return Err(invalid("the output list is invalid"));
        };
        total = total.saturating_add(size);
        files.push((name, size));
    }
    if total > limit {
        return Err(invalid("the output is over the size limit"));
    }
    let mut skipped = Vec::new();
    for (name, size) in files {
        let mut content = reader.take(size);
        // create_new: the same name cannot be written twice (Windows ignores case).
        let target = safe_path(name).and_then(|p| {
            let p = root.join(p);
            fs::create_dir_all(p.parent()?).ok()?;
            File::create_new(p).ok()
        });
        let read = match target {
            Some(mut f) => io::copy(&mut content, &mut f)?,
            None => {
                skipped.push(name.to_string());
                io::copy(&mut content, &mut io::sink())?
            }
        };
        if read != size {
            return Err(invalid("the output was cut short"));
        }
    }
    Ok(skipped)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn paths() {
        for good in ["a.txt", "sub/folder é/日本.md", ".hidden", "CONSOLE.txt", "a b.txt"] {
            assert!(safe_path(good).is_some(), "{good}");
        }
        for bad in ["", "/etc/passwd", "../a", "a/../../b", "a//b", "C:/x", "a\\..\\b", "a:hidden", "nul", "Con.txt", "sub/COM1.log", "com¹", "a.", "a ", "a\nb", "./a"] {
            assert!(safe_path(bad).is_none(), "{bad:?}");
        }
    }

    #[test]
    fn receiving() {
        let root = std::env::temp_dir().join(format!("opencoma-files-{}", std::process::id()));
        let list = json!([{"name": "sub/a.txt", "size": 3}, {"name": "../escape", "size": 2}, {"name": "SUB/A.TXT", "size": 1}, {"name": "b", "size": 0}]);
        assert_eq!(receive(&root, &list, &mut &b"abcXXz"[..], 10).unwrap(), ["../escape", "SUB/A.TXT"]);
        assert_eq!(fs::read(root.join("sub/a.txt")).unwrap(), b"abc");
        assert!(!root.parent().unwrap().join("escape").exists());
        assert!(receive(&root, &json!([{"name": "c", "size": 11}]), &mut &b""[..], 10).is_err());
        assert!(receive(&root, &json!([{"name": "d", "size": 5}]), &mut &b"ab"[..], 10).is_err());
        let mut sent = Vec::new();
        send(&root.join("sub"), &mut sent).unwrap();
        assert_eq!(sent, b"{\"files\":[{\"name\":\"a.txt\",\"size\":3}]}\nabc");
        fs::remove_dir_all(root).unwrap();
    }
}
