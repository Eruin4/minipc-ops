use std::fs;
use std::io;
use std::mem::MaybeUninit;
use std::os::unix::fs::MetadataExt;
use std::time::{Duration, SystemTime, UNIX_EPOCH};

use reqwest::{Client, StatusCode};
use serde_json::{Map, Value, json};
use tokio::time::timeout;
use zbus::{Connection, zvariant::OwnedObjectPath};

pub type Result<T> = std::result::Result<T, Box<dyn std::error::Error>>;

const UNIT_NAMES: [&str; 2] = ["hermes-gateway.service", "voice-gpu.service"];
const MIN_ROOT_FREE: u64 = 2 * 1024_u64.pow(3);

pub struct Sampler {
    http: Client,
    bus: Option<Connection>,
}

impl Sampler {
    pub fn new() -> Result<Self> {
        Ok(Self { http: Client::builder().no_proxy().build()?, bus: None })
    }

    pub async fn sample(&mut self) -> Result<Value> {
        let (telemetry, kingogpt, iot, vtuber, dashboard, [hermes, voice]) = tokio::join!(
            read_dashboard(&self.http),
            up(&self.http, "http://127.0.0.1:8000/health"),
            up(&self.http, "http://127.0.0.1:8091/health"),
            up(&self.http, "http://127.0.0.1:12393/"),
            up(&self.http, "http://127.0.0.1:8088/health"),
            unit_checks(&mut self.bus),
        );
        let mut telemetry = telemetry?;
        let server = telemetry.as_object_mut().ok_or("Dashboard status must be an object")?
            .entry("server").or_insert_with(|| json!({})).as_object_mut()
            .ok_or("Dashboard server status must be an object")?;
        let available = update_filesystems(server)?;
        let checks = json!({
            "kingogpt": health(kingogpt), "iot": health(iot), "vtuber": health(vtuber),
            "dashboard": health(dashboard), "hermes": health(hermes), "voice": health(voice),
            "server-disk": {
                "status": if available < MIN_ROOT_FREE { "warn" } else { "up" },
                "detail": format!("Root free {:.1} GiB", available as f64 / 1024_f64.powi(3)),
            },
        });
        Ok(json!({
            "sampled_at": SystemTime::now().duration_since(UNIX_EPOCH)?.as_secs_f64(),
            "telemetry": telemetry,
            "checks": checks,
        }))
    }
}

fn health(up: bool) -> Value {
    json!({"status": if up { "up" } else { "down" }})
}

async fn read_dashboard(http: &Client) -> Result<Value> {
    Ok(http.get("http://127.0.0.1:8088/status.json")
        .timeout(Duration::from_secs(6)).send().await?.error_for_status()?.json().await?)
}

async fn up(http: &Client, url: &str) -> bool {
    http.get(url).timeout(Duration::from_secs(2)).send().await
        .is_ok_and(|response| response.status() == StatusCode::OK)
}

async fn unit_checks(bus: &mut Option<Connection>) -> [bool; 2] {
    match timeout(Duration::from_secs(3), read_units(bus)).await {
        Ok(Ok(states)) => states,
        Ok(Err(_)) | Err(_) => {
            *bus = None;
            [false; 2]
        }
    }
}

async fn read_units(bus: &mut Option<Connection>) -> zbus::Result<[bool; 2]> {
    let connection = match bus {
        Some(connection) => connection,
        None => bus.insert(Connection::session().await?),
    };
    let reply = connection.call_method(
        Some("org.freedesktop.systemd1"), "/org/freedesktop/systemd1",
        Some("org.freedesktop.systemd1.Manager"), "ListUnitsByNames", &(UNIT_NAMES.as_slice(),),
    ).await?;
    // The manager returns the unit name and active state along with the other list columns.
    type Unit = (String, String, String, String, String, String, OwnedObjectPath, u32, String, OwnedObjectPath);
    let units: Vec<Unit> = reply.body().deserialize()?;
    Ok(UNIT_NAMES.map(|name| units.iter().any(|unit| {
        unit.0 == name && matches!(unit.3.as_str(), "active" | "reloading" | "refreshing")
    })))
}

fn update_filesystems(server: &mut Map<String, Value>) -> Result<u64> {
    let mut stats = MaybeUninit::uninit();
    // statvfs writes the result only on success.
    if unsafe { libc::statvfs(c"/".as_ptr(), stats.as_mut_ptr()) } != 0 {
        return Err(io::Error::last_os_error().into());
    }
    let stats = unsafe { stats.assume_init() };
    let total = stats.f_blocks * stats.f_frsize;
    let available = stats.f_bavail * stats.f_frsize;
    let used = total.saturating_sub(available);
    let percent = (total > 0).then(|| (used as f64 * 1000.0 / total as f64).round_ties_even() / 10.0);
    let shared_storage = fs::metadata("/srv/storage").ok().zip(fs::metadata("/").ok())
        .is_some_and(|(storage, root)| storage.dev() == root.dev());
    let root = json!({
        "key": "root", "label": if shared_storage { "SYSTEM / DATA" } else { "SYSTEM ROOT" },
        "total_bytes": total, "used_bytes": used, "percent": percent,
    });
    let disks = server.entry("filesystems").or_insert_with(|| json!([])).as_array_mut()
        .ok_or("Dashboard filesystems must be an array")?;
    disks.retain(|disk| match disk.get("key").and_then(Value::as_str) {
        Some("root") => false,
        Some("storage") => !shared_storage,
        _ => true,
    });
    if shared_storage {
        disks.insert(0, root);
    } else {
        disks.push(root);
    }
    Ok(available)
}
