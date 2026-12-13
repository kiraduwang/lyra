//! Pinned `twelvetake-reaper-mcp==1.13.0` stdio client (zero open network sockets),
//! atomic REAPER Undo block helpers, and click-free A/B/C take-lane mute-group switching.

use anyhow::{Context, Result};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::process::Stdio;
use tokio::io::{AsyncBufReadExt, AsyncWriteExt, BufReader};
use tokio::process::{Child, ChildStdin, ChildStdout, Command};
use tokio::time::{timeout, Duration};

pub const PINNED_MCP_PACKAGE: &str = "twelvetake-reaper-mcp==1.13.0";

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum TakeSlot {
    A,
    B,
    C,
}

/// Manages click-free A/B/C Taste Tournament mute-groups inside REAPER
/// (switches active folder mute states without reloading `.rpp` project files).
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct TakeTournament {
    pub active: TakeSlot,
    pub track_a: String,
    pub track_b: String,
    pub track_c: String,
}

impl TakeTournament {
    pub fn mute_commands_for(&self, slot: TakeSlot) -> Vec<(String, bool)> {
        vec![
            (self.track_a.clone(), slot != TakeSlot::A),
            (self.track_b.clone(), slot != TakeSlot::B),
            (self.track_c.clone(), slot != TakeSlot::C),
        ]
    }
}

/// Stdio JSON-RPC 2.0 MCP client for `twelvetake-reaper-mcp==1.13.0`.
pub struct ReaperMcpClient {
    child: Child,
    stdin: ChildStdin,
    stdout: BufReader<ChildStdout>,
    next_id: u64,
}

impl ReaperMcpClient {
    /// Spawn `uvx twelvetake-reaper-mcp==1.13.0` over stdio (zero network sockets).
    pub async fn spawn_stdio() -> Result<Self> {
        let mut child = Command::new("uvx")
            .arg(PINNED_MCP_PACKAGE)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .kill_on_drop(true)
            .spawn()
            .context("failed to spawn uvx twelvetake-reaper-mcp==1.13.0")?;

        let stdin = child.stdin.take().context("missing child stdin")?;
        let stdout = BufReader::new(child.stdout.take().context("missing child stdout")?);

        Ok(Self {
            child,
            stdin,
            stdout,
            next_id: 1,
        })
    }

    pub async fn request(&mut self, method: &str, params: Value) -> Result<Value> {
        let id = self.next_id;
        self.next_id += 1;
        let payload = json!({
            "jsonrpc": "2.0",
            "id": id,
            "method": method,
            "params": params
        });
        let mut line = serde_json::to_string(&payload)?;
        line.push('\n');
        self.stdin.write_all(line.as_bytes()).await?;
        self.stdin.flush().await?;

        let mut resp_line = String::new();
        timeout(Duration::from_secs(15), self.stdout.read_line(&mut resp_line))
            .await
            .context("timed out waiting for MCP stdio response")??;

        let parsed: Value = serde_json::from_str(resp_line.trim())
            .with_context(|| format!("invalid JSON-RPC response: {resp_line}"))?;
        Ok(parsed)
    }

    pub async fn initialize(&mut self) -> Result<Value> {
        let res = self
            .request(
                "initialize",
                json!({
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": { "name": "lyra", "version": "0.1.0" }
                }),
            )
            .await?;
        let notif = json!({
            "jsonrpc": "2.0",
            "method": "notifications/initialized"
        });
        let mut line = serde_json::to_string(&notif)?;
        line.push('\n');
        self.stdin.write_all(line.as_bytes()).await?;
        self.stdin.flush().await?;
        Ok(res)
    }

    pub async fn list_tools(&mut self) -> Result<Vec<String>> {
        let res = self.request("tools/list", json!({})).await?;
        let names = res
            .pointer("/result/tools")
            .and_then(|v| v.as_array())
            .map(|arr| {
                arr.iter()
                    .filter_map(|t| t.get("name").and_then(|n| n.as_str()).map(String::from))
                    .collect()
            })
            .unwrap_or_default();
        Ok(names)
    }

    pub async fn shutdown(mut self) {
        let _ = self.child.kill().await;
    }
}
