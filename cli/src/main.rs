//! The `opencoma` command: opens the UI from any folder. Install: cargo install --path cli
//! It asks for administrator rights if needed and sets up ui\.venv on the first run.
use std::path::{Path, PathBuf};
use std::process::{Command, ExitCode, Stdio};

const HELP: &str = "OpenComa: an agent that works in an isolated VM on your computer.

Usage: opencoma [OPTION]

Without an option, opens the UI. Needs administrator rights: in a normal
terminal it asks for them and opens in a new window, in an administrator
terminal it opens in place.

Options:
  -h, --help     Show this help
  -V, --version  Show the version";

/// Passed to the elevated copy, so that it never tries to elevate again.
const ELEVATED: &str = "--elevated";

/// The project folder, fixed when the command is built.
fn root() -> Result<PathBuf, String> {
    let root = Path::new(env!("CARGO_MANIFEST_DIR")).parent().unwrap().to_path_buf();
    if root.join("ui").join("opencoma.py").is_file() {
        Ok(root)
    } else {
        Err(format!("The project is no longer in {}. In its new folder, run: cargo install --path cli", root.display()))
    }
}

/// Full path, so that the program is not looked up on the search path.
fn system32(name: &str) -> PathBuf {
    PathBuf::from(std::env::var_os("SystemRoot").unwrap_or_else(|| r"C:\Windows".into())).join("System32").join(name)
}

fn succeeds(command: &mut Command) -> bool {
    command.stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null()).status().is_ok_and(|s| s.success())
}

fn is_administrator() -> bool {
    succeeds(&mut Command::new(system32("fltmc.exe")))
}

/// Opens this program again through UAC, in the same folder so that relative file paths keep working.
fn elevate() -> Result<(), String> {
    let exe = std::env::current_exe().map_err(|e| e.to_string())?;
    let folder = std::env::current_dir().map_err(|e| e.to_string())?;
    let script = format!("Start-Process -Verb RunAs -WindowStyle Maximized -FilePath $env:OC_EXE -WorkingDirectory $env:OC_DIR -ArgumentList '{ELEVATED}' -ErrorAction Stop");
    // The paths go through the environment: no quoting problems.
    let opened = succeeds(Command::new(system32(r"WindowsPowerShell\v1.0\powershell.exe")).args(["-NoProfile", "-Command", &script]).env("OC_EXE", exe).env("OC_DIR", folder));
    if opened { Ok(()) } else { Err("Administrator permission was not given.".into()) }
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
    let elevated = args == [ELEVATED];
    let result = match args.iter().map(String::as_str).collect::<Vec<_>>().as_slice() {
        ["-h" | "--help"] => {
            println!("{HELP}");
            Ok(())
        }
        ["-V" | "--version"] => {
            println!("opencoma {}", env!("CARGO_PKG_VERSION"));
            Ok(())
        }
        [] | [ELEVATED] if is_administrator() => open_ui(),
        [] => root().and_then(|_| elevate()),
        [ELEVATED] => Err("Administrator permission was not given.".into()),
        _ => Err(format!("Unknown option: {}\n\n{HELP}", args.join(" "))),
    };
    let Err(error) = result else { return ExitCode::SUCCESS };
    eprintln!("{error}");
    if elevated {
        // The window belongs to this program and would close before the error is read.
        eprintln!("\nPress Enter to close.");
        let _ = std::io::stdin().read_line(&mut String::new());
    }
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
