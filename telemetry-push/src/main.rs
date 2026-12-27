mod snapshot;

use std::io::{self, Write};
use std::path::Path;
use std::process::Stdio;
use std::time::Duration;

use snapshot::{Result, Sampler};
use tokio::io::AsyncWriteExt;
use tokio::process::Command;
use tokio::time::{sleep, timeout};

async fn send(root: &Path, snapshot: &[u8]) -> Result<()> {
    let mut child = Command::new("/usr/bin/ssh")
        .args(["-F", "/dev/null", "-T", "-i"])
        .arg(root.join("secrets/push-key"))
        .args(["-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes"])
        .arg("-o")
        .arg(format!("UserKnownHostsFile={}", root.join("secrets/mini-known-hosts").display()))
        .args(["-o", "ConnectTimeout=5", "-o", "ControlMaster=auto", "-o", "ControlPersist=120"])
        .arg("-o")
        .arg(format!("ControlPath={}", root.join("push-control").display()))
        .args(["eruin@192.168.0.5", "receive"])
        .stdin(Stdio::piped())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .kill_on_drop(true)
        .spawn()?;

    let outcome = timeout(Duration::from_secs(12), async {
        let mut input = child.stdin.take().expect("SSH input was piped");
        input.write_all(snapshot).await?;
        drop(input);
        child.wait().await
    }).await;
    match outcome {
        Ok(Ok(status)) if status.success() => Ok(()),
        Ok(Ok(status)) => Err(format!("SSH receiver exited with {status}").into()),
        Ok(Err(error)) => {
            let _ = child.kill().await;
            Err(error.into())
        }
        Err(error) => {
            let _ = child.kill().await;
            Err(error.into())
        }
    }
}

#[tokio::main(flavor = "current_thread")]
async fn main() -> Result<()> {
    let args: Vec<_> = std::env::args_os().skip(1).collect();
    let mut sampler = Sampler::new()?;
    let root = match args.as_slice() {
        [option] if option == "--once" => {
            let sample = sampler.sample().await?;
            let mut out = io::stdout().lock();
            serde_json::to_writer(&mut out, &sample)?;
            writeln!(out)?;
            return Ok(());
        }
        [option, project] if option == "--project-dir" => std::fs::canonicalize(project)?,
        _ => return Err("Usage: minipc-telemetry-push --project-dir PATH | --once".into()),
    };

    loop {
        match sampler.sample().await {
            Ok(sample) => {
                if let Err(error) = send(&root, &serde_json::to_vec(&sample)?).await {
                    eprintln!("Telemetry delivery failed: {error}");
                }
            }
            Err(error) => eprintln!("Telemetry collection failed: {error}"),
        }
        sleep(Duration::from_secs(5)).await;
    }
}
