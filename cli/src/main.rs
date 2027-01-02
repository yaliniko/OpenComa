//! The `opencoma` command: opens the UI from any folder. Install: cargo install --path cli
//! It sets up ui\.venv on the first run and runs with normal rights.
use std::path::{Path, PathBuf};
use std::process::{Command, ExitCode, Stdio};

const HELP: &str = "OpenComa: an agent that works in an isolated VM on your computer.

Usage: opencoma [OPTION]

Without an option, opens the UI in this terminal. Windows asks for
administrator permission once, at the first task, to start the VM.

Options:
  -h, --help     Show this help
  -V, --version  Show the version";

/// The project folder, fixed when the command is built.
fn root() -> Result<PathBuf, String> {
    let root = Path::new(env!("CARGO_MANIFEST_DIR")).parent().unwrap().to_path_buf();
    if root.join("ui").join("opencoma.py").is_file() {
        Ok(root)
    } else {
        Err(format!("The project is no longer in {}. In its new folder, run: cargo install --path cli", root.display()))
    }
}

fn succeeds(command: &mut Command) -> bool {
    command.stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null()).status().is_ok_and(|s| s.success())
}

fn find_python() -> Option<Command> {
    let installed = PathBuf::from(std::env::var_os("LOCALAPPDATA").unwrap_or_default()).join(r"Python\bin\python.exe");
    let candidates: [fn(&Path) -> Command; 2] = [
        |_| {
            let mut c = Command::new("py");
            c.arg("-3");
            c
        },
        |installed| Command::new(installed),
    ];
    candidates.iter().find(|make| succeeds(make(&installed).args(["-c", "import sys; sys.exit(sys.version_info < (3, 12))"]))).map(|make| make(&installed))
}

/// Returns the Python of ui\.venv, setting it up if it is missing, broken or out of date.
fn prepare(root: &Path) -> Result<PathBuf, String> {
    let venv = root.join("ui").join(".venv");
    let python = venv.join("Scripts").join("python.exe");
    let requirements = root.join("ui").join("requirements.txt");
    // installed.txt is written only when the setup finishes; a partial setup is redone.
    let installed = venv.join("installed.txt");
    let wanted = std::fs::read(&requirements).map_err(|e| format!("{}: {e}", requirements.display()))?;
    if std::fs::read(&installed).is_ok_and(|i| i == wanted) && succeeds(Command::new(&python).args(["-c", "import textual"])) {
        return Ok(python);
    }
    let mut base = find_python().ok_or("Python 3.12 or newer was not found. Install it: https://www.python.org/downloads/")?;
    println!("First setup, downloading packages from the internet...");
    let run = |command: &mut Command| match command.status() {
        Ok(s) if s.success() => Ok(()),
        _ => Err("The setup did not finish. Check the internet connection and run it again.".to_string()),
    };
    run(base.args(["-m", "venv", "--clear"]).arg(&venv))?;
    run(Command::new(&python).args(["-m", "pip", "install", "--disable-pip-version-check", "--only-binary=:all:", "--require-hashes", "-r"]).arg(&requirements))?;
    std::fs::write(&installed, wanted).map_err(|e| format!("{}: {e}", installed.display()))?;
    Ok(python)
}

fn open_ui() -> Result<(), String> {
    let root = root()?;
    let python = prepare(&root)?;
    let status = Command::new(python).arg(root.join("ui").join("opencoma.py")).status().map_err(|e| e.to_string())?;
    if status.success() { Ok(()) } else { Err(format!("The UI closed with an error ({status}).")) }
}

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args_os().skip(1).map(|a| a.to_string_lossy().into_owned()).collect();
    let result = match args.iter().map(String::as_str).collect::<Vec<_>>().as_slice() {
        ["-h" | "--help"] => {
            println!("{HELP}");
            Ok(())
        }
        ["-V" | "--version"] => {
            println!("opencoma {}", env!("CARGO_PKG_VERSION"));
            Ok(())
        }
        [] => open_ui(),
        _ => Err(format!("Unknown option: {}\n\n{HELP}", args.join(" "))),
    };
    let Err(error) = result else { return ExitCode::SUCCESS };
    eprintln!("{error}");
    ExitCode::FAILURE
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn project_is_found() {
        assert!(root().unwrap().join("rules.json").is_file());
    }

    /// Changes ui\.venv and may use the internet, so it runs only on request: cargo test -- --ignored
    #[test]
    #[ignore]
    fn python_is_ready() {
        let python = prepare(&root().unwrap()).unwrap();
        assert!(succeeds(Command::new(python).args(["-c", "import textual"])));
    }
}
