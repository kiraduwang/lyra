//! Pinned `twelvetake-reaper-mcp==1.13.0` stdio client (zero open network sockets),
//! atomic REAPER Undo block helpers, click-free A/B/C take-lane mute-group switching,
//! and Lyra's permanent Score-First -> Real REAPER VST3 render builder.

pub mod score_render;

use anyhow::{Context, Result};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use std::process::Stdio;
use tokio::io::{AsyncBufReadExt, AsyncWriteExt, BufReader};
use tokio::process::{Child, ChildStdin, ChildStdout, Command};
use tokio::time::{Duration, timeout};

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
            .arg("--offline")
            .arg(PINNED_MCP_PACKAGE)
            .creation_flags(0x08000000)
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
        timeout(
            Duration::from_secs(15),
            self.stdout.read_line(&mut resp_line),
        )
        .await
        .context("timed out waiting for MCP stdio response")??;

        let parsed: Value = serde_json::from_str(resp_line.trim())
            .with_context(|| format!("invalid JSON-RPC response: {resp_line}"))?;
        anyhow::ensure!(
            parsed["id"] == id && parsed.get("error").is_none(),
            "MCP rejected request"
        );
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

    async fn tool(&mut self, name: &str, args: Value) -> Result<Value> {
        let r = self
            .request("tools/call", json!({"name":name,"arguments":args}))
            .await?;
        let res = &r["result"];
        anyhow::ensure!(res["isError"] != true, "REAPER unavailable");
        let val = if res["structuredContent"].is_object() {
            res["structuredContent"].clone()
        } else {
            serde_json::from_str(
                res["content"][0]["text"]
                    .as_str()
                    .context("Missing REAPER response")?,
            )?
        };
        anyhow::ensure!(val["ok"] == true, "REAPER bridge not running");
        Ok(val)
    }

    // One mutating tool per confirmed request. The pinned wrapper opens and closes its own undo block.
    pub async fn set_level(&mut self, index: usize, name: &str, db: f32) -> Result<()> {
        anyhow::ensure!(
            index < 12 && (-60.0..=6.0).contains(&db) && !name.trim().is_empty(),
            "Unsafe level"
        );
        let info = self.tool("get_track", json!({"track_index":index})).await?;
        anyhow::ensure!(info["info"]["name"] == name, "Active REAPER track differs");
        self.tool(
            "set_track_volume",
            json!({"track_index":index,"volume_db":db}),
        )
        .await?;
        Ok(())
    }
    pub async fn shutdown(mut self) {
        let _ = self.child.kill().await;
    }
}
