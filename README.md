# Lyra v9.7.0

Lyra is a native Rust desktop studio built with GPUI 0.3. Decode a reference, audition isolated stems, inspect chords and MIDI, then choose a hook to develop in REAPER.

## Frontier architecture

| Engine | Workflow |
| --- | --- |
| **Local (0 CU)** | Open a reference and use the default offline composer for a local preview. Optional Astra and Gemini Audio Soul composers require approval for remote listening. |
| **Lyria 4 · API ($0.10)** | Start from text or an instrumental bed. Continue a linked take or select Fresh Song to start a new interaction. |

**Review Job** shows the prompt and source before **Confirm & Send** authorizes a remote job. **Lyria 4 Blueprint** prepares a prompt locally for free. After **Approve Hook**, use **Render REAPER Stems** to prepare the project and **Open in REAPER** to continue mixing.

## Four anti-slop pillars

1. **Audio-Native Producer Critic.** With listening approval, the critic scores hook catchiness, human pocket and timbral realism from audio. Its default kill-switch rejects a take if **any axis scores below 7/10**, even when the average passes.
2. **Frontier-only UI and Human Pro Sample Vault.** The selector offers two engines. The local vault indexes human-curated WAV, SFZ and Vital files under `samples/pro_vault/` by instrument role.
3. **Decode-guided single-stem edits.** After Decode, click **Suggest Stem Fix** to identify the weakest role and load a targeted edit prompt into the editor and clipboard at 0 CU. Review the diagnosis and keep the intended Lyria take linked before sending. The prompt asks Lyria to preserve the remaining stems, tempo, key and arrangement.
4. **Active Taste Memory.** Choose **Approve Hook** or cycle through Robotic, Off-Groove, Weak Hook and Muddy Mix before clicking **Reject (Slop)**. Lyra’s Soul and Lyria 4 Blueprint use feedback from the local `exports/taste_ledger.jsonl`. Repeating the same rejection for a take counts once.

## Offline verification

Use the existing splitter virtual environment for DSP via `LYRA_PYTHON`. Keep credentials, recordings and the taste ledger local.

```powershell
cargo fmt --all -- --check
cargo clippy --workspace --all-targets --offline -- -D warnings
cargo test --workspace --locked --offline
```

See the [pipeline notes](docs/lyra_v8.md) for the underlying worker and artifact formats.
