//! Opens the links of the guide in the browser.

use std::{
    process::{Command, Stdio},
    sync::mpsc,
    thread,
    time::Duration,
};

/// xdg-open can stay as long as the browser it started. A failure shows long before this.
const FAILS_WITHIN: Duration = Duration::from_secs(3);

/// The same files that the window shows.
const GUIDE: [&str; 7] = [
    include_str!("../../../docs/guide/README.md"),
    include_str!("../../../docs/guide/1-files-and-folders.md"),
    include_str!("../../../docs/guide/2-terminal.md"),
    include_str!("../../../docs/guide/3-installing-software.md"),
    include_str!("../../../docs/guide/4-users-and-permissions.md"),
    include_str!("../../../docs/guide/5-dev-tools.md"),
    include_str!("../../../docs/guide/SOURCES.md"),
];

/// The window also shows text from a model, so it can't open just any address.
fn is_in_guide(url: &str) -> bool {
    url.starts_with("https://")
        && !url.contains([')', '(', ' ', '\n'])
        && GUIDE.iter().any(|page| page.contains(&format!("]({url})")))
}

/// It runs on a worker thread, because it waits for a moment to see whether it worked.
#[tauri::command(async)]
pub fn open_link(url: String) -> Result<(), String> {
    if !is_in_guide(&url) {
        return Err("This address is not in the guide.".to_string());
    }
    let mut child = Command::new("xdg-open")
        .arg(&url)
        .stdin(Stdio::null())
        .spawn()
        .map_err(|error| error.to_string())?;
    let (sender, receiver) = mpsc::channel();
    thread::spawn(move || {
        let _ = sender.send(child.wait());
    });
    match receiver.recv_timeout(FAILS_WITHIN) {
        Ok(Ok(status)) if !status.success() => Err(format!("xdg-open ended with {status}")),
        Ok(Err(error)) => Err(error.to_string()),
        _ => Ok(()),
    }
}

#[cfg(test)]
mod tests {
    use super::is_in_guide;

    #[test]
    fn opens_only_links_of_the_guide() {
        assert!(is_in_guide("https://flathub.org/setup/Fedora"));
        assert!(is_in_guide("https://git-scm.com/book/"));
        for url in [
            "",
            "https://",
            "https://flathub.org/setup",
            "https://flathub.org/setup/Fedora?x=1",
            "https://example.com/",
            "1-files-and-folders.md",
            "file:///etc/passwd",
            "--help",
        ] {
            assert!(!is_in_guide(url), "{url}");
        }
    }
}
