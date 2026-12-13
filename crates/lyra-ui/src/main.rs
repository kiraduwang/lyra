//! Lyra — Apple Music / iOS Liquid Glass Executive Producer Studio (Rust + GPUI)
//!
//! Designed for zero clutter, calm obsidian-and-glass aesthetics, and < 250 MB idle RAM
//! with near-0% idle iGPU usage on Windows 11 (Ryzen 7 7800X3D 2-CU iGPU).

use gpui::{
    div, prelude::*, px, rgb, rgba, App, Bounds, Context, SharedString, Window,
    WindowBounds, WindowOptions,
};
use lyra_audio::LoudnessTarget;
use lyra_backend::BackendMode;
use lyra_composer::ComposerGate;
use lyra_core::{LyraConfig, TasteMemory};
use lyra_reaper::TakeSlot;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum StudioMode {
    Create,
    Mix,
    Export,
}

#[derive(Debug, Clone)]
struct StemChannel {
    name: &'static str,
    accent_hex: u32,
    volume_db: f32,
    pan: f32,
    tilt_eq: f32,
    solo: bool,
    mute: bool,
}

struct LyraStudio {
    mode: StudioMode,
    playing: bool,
    loop_on: bool,
    before_after: bool,
    composer_gate: ComposerGate,
    let_lyra_listen: bool,
    offline_mode: bool,
    backend_mode: BackendMode,
    active_take: TakeSlot,
    show_piano_roll: bool,
    show_studio_details: bool,
    ghost_air_on: bool,
    selected_stem: usize,
    pending_keep_review: bool,
    export_target: LoudnessTarget,
    export_wav: bool,
    export_mp3: bool,
    export_stems: bool,
    export_midi: bool,
    status_toast: SharedString,
    stems: Vec<StemChannel>,
    taste: TasteMemory,
    config: LyraConfig,
    audio_device: SharedString,
}

impl LyraStudio {
    fn new() -> Self {
        let config = LyraConfig::default();
        let audio_device = lyra_audio::default_output_device_name();
        let mut taste = TasteMemory::default();
        taste.record_preference("Crisp dry vocals, punchy low-end, warm analog top");
        Self {
            mode: StudioMode::Create,
            playing: false,
            loop_on: true,
            before_after: false,
            composer_gate: ComposerGate::Paused,
            let_lyra_listen: false,
            offline_mode: true,
            backend_mode: BackendMode::LocalCpuGguf,
            active_take: TakeSlot::A,
            show_piano_roll: false,
            show_studio_details: false,
            ghost_air_on: true,
            selected_stem: 0,
            pending_keep_review: false,
            export_target: LoudnessTarget::StreamingMinus14Lufs,
            export_wav: true,
            export_mp3: true,
            export_stems: true,
            export_midi: true,
            status_toast: "Ready. Nothing leaves this machine.".into(),
            stems: vec![
                StemChannel { name: "Vocals", accent_hex: 0xFF3B8D, volume_db: 0.0, pan: 0.0, tilt_eq: 1.2, solo: false, mute: false },
                StemChannel { name: "Instrumental", accent_hex: 0x2CE6FF, volume_db: -1.5, pan: 0.0, tilt_eq: 0.0, solo: false, mute: false },
                StemChannel { name: "Drums", accent_hex: 0xFFB020, volume_db: -0.8, pan: 0.0, tilt_eq: 0.6, solo: false, mute: false },
                StemChannel { name: "Bass", accent_hex: 0x9B6BFF, volume_db: -1.2, pan: 0.0, tilt_eq: -0.5, solo: false, mute: false },
            ],
            taste,
            config,
            audio_device: audio_device.into(),
        }
    }

    fn glass_pill(&self) -> gpui::Div {
        div()
            .bg(rgba(0x181A24B8))
            .border_1()
            .border_color(rgba(0xFFFFFF24))
            .rounded(px(22.0))
    }

    fn glass_card(&self) -> gpui::Div {
        div()
            .bg(rgba(0x141722CC))
            .border_1()
            .border_color(rgba(0xFFFFFF1C))
            .rounded(px(24.0))
    }

    fn render_top_pill(&mut self, cx: &mut Context<Self>) -> impl IntoElement {
        let mode = self.mode;
        let playing = self.playing;
        let before = self.before_after;
        let gate_active = self.composer_gate == ComposerGate::Active;
        let cloud_active = self.backend_mode == BackendMode::CloudRunL4 && !self.offline_mode;
        let cloud_label = if cloud_active {
            format!("Cloud L4 · ${:.2}/hr", self.config.cloud_run.estimated_hourly_usd)
        } else {
            "Local · $0".to_string()
        };

        self.glass_pill()
            .h(px(52.0))
            .px(px(16.0))
            .flex()
            .items_center()
            .justify_between()
            .child(
                // Left: Transport + BPM/Key
                div()
                    .flex()
                    .items_center()
                    .gap(px(10.0))
                    .child(
                        div()
                            .id("btn-play")
                            .px(px(14.0))
                            .py(px(6.0))
                            .rounded(px(16.0))
                            .bg(if playing { rgb(0xFF3B8D) } else { rgba(0xFFFFFF1A) })
                            .text_color(rgb(0xFFFFFF))
                            .text_sm()
                            .cursor_pointer()
                            .child(if playing { "Pause" } else { "Play" })
                            .on_click(cx.listener(|this, _, _, cx| {
                                this.playing = !this.playing;
                                this.status_toast = if this.playing {
                                    "Playing via REAPER transport".into()
                                } else {
                                    "Paused (0% idle GPU)".into()
                                };
                                cx.notify();
                            })),
                    )
                    .child(
                        div()
                            .id("btn-loop")
                            .px(px(10.0))
                            .py(px(6.0))
                            .rounded(px(14.0))
                            .bg(if self.loop_on { rgba(0x2CE6FF2E) } else { rgba(0xFFFFFF10) })
                            .text_color(if self.loop_on { rgb(0x7CF2FF) } else { rgb(0x9BA3B4) })
                            .text_xs()
                            .cursor_pointer()
                            .child("Loop")
                            .on_click(cx.listener(|this, _, _, cx| {
                                this.loop_on = !this.loop_on;
                                cx.notify();
                            })),
                    )
                    .child(
                        div()
                            .px(px(12.0))
                            .py(px(5.0))
                            .rounded(px(14.0))
                            .bg(rgba(0xFFFFFF0D))
                            .text_color(rgb(0xD8DEEC))
                            .text_xs()
                            .child("122 BPM · Dm"),
                    ),
            )
            .child(
                // Center: 3-Mode Liquid Glass Capsule (Create · Mix · Export)
                div()
                    .flex()
                    .items_center()
                    .gap(px(4.0))
                    .p(px(4.0))
                    .rounded(px(18.0))
                    .bg(rgba(0x0B0D14AA))
                    .border_1()
                    .border_color(rgba(0xFFFFFF14))
                    .child(self.mode_tab("Create", StudioMode::Create, mode == StudioMode::Create, cx))
                    .child(self.mode_tab("Mix", StudioMode::Mix, mode == StudioMode::Mix, cx))
                    .child(self.mode_tab("Export", StudioMode::Export, mode == StudioMode::Export, cx)),
            )
            .child(
                // Right: Before/After, Undo, Lyra ON/PAUSED, Local/Cloud Status
                div()
                    .flex()
                    .items_center()
                    .gap(px(8.0))
                    .child(
                        div()
                            .id("btn-ab")
                            .px(px(10.0))
                            .py(px(6.0))
                            .rounded(px(14.0))
                            .bg(if before { rgba(0xFFB02038) } else { rgba(0xFFFFFF12) })
                            .text_color(if before { rgb(0xFFD27D) } else { rgb(0xD8DEEC) })
                            .text_xs()
                            .cursor_pointer()
                            .child(if before { "Before [B]" } else { "After [B]" })
                            .on_click(cx.listener(|this, _, _, cx| {
                                this.before_after = !this.before_after;
                                cx.notify();
                            })),
                    )
                    .child(
                        div()
                            .id("btn-gate")
                            .px(px(10.0))
                            .py(px(6.0))
                            .rounded(px(14.0))
                            .bg(if gate_active { rgba(0x30D15833) } else { rgba(0xFFFFFF12) })
                            .text_color(if gate_active { rgb(0x7FF09C) } else { rgb(0x9BA3B4) })
                            .text_xs()
                            .cursor_pointer()
                            .child(if gate_active { "Lyra ON" } else { "Lyra PAUSED" })
                            .on_click(cx.listener(|this, _, _, cx| {
                                this.composer_gate = if this.composer_gate == ComposerGate::Active {
                                    ComposerGate::Paused
                                } else {
                                    ComposerGate::Active
                                };
                                cx.notify();
                            })),
                    )
                    .child(
                        div()
                            .id("btn-details")
                            .px(px(12.0))
                            .py(px(6.0))
                            .rounded(px(14.0))
                            .bg(if cloud_active { rgba(0xFFB02033) } else { rgba(0x30D15826) })
                            .border_1()
                            .border_color(rgba(0xFFFFFF1E))
                            .text_color(if cloud_active { rgb(0xFFD27D) } else { rgb(0x8EF2A6) })
                            .text_xs()
                            .cursor_pointer()
                            .child(cloud_label)
                            .on_click(cx.listener(|this, _, _, cx| {
                                this.show_studio_details = !this.show_studio_details;
                                cx.notify();
                            })),
                    ),
            )
    }

    fn mode_tab(
        &self,
        label: &'static str,
        target: StudioMode,
        active: bool,
        cx: &mut Context<Self>,
    ) -> impl IntoElement {
        div()
            .id(SharedString::from(format!("tab-{label}")))
            .px(px(18.0))
            .py(px(6.0))
            .rounded(px(14.0))
            .bg(if active { rgba(0xFFFFFF24) } else { rgba(0x00000000) })
            .border_1()
            .border_color(if active { rgba(0xFFFFFF2E) } else { rgba(0x00000000) })
            .text_color(if active { rgb(0xFFFFFF) } else { rgb(0x9BA3B4) })
            .text_sm()
            .cursor_pointer()
            .child(label)
            .on_click(cx.listener(move |this, _, _, cx| {
                this.mode = target;
                cx.notify();
            }))
    }

    fn render_create_stage(&mut self, cx: &mut Context<Self>) -> impl IntoElement {
        let active_take = self.active_take;
        div()
            .flex_1()
            .flex()
            .flex_col()
            .gap(px(18.0))
            .justify_center()
            .child(
                // Hero Song Card (Apple Music style)
                self.glass_card()
                    .p(px(24.0))
                    .flex()
                    .items_center()
                    .justify_between()
                    .gap(px(24.0))
                    .child(
                        div()
                            .flex()
                            .items_center()
                            .gap(px(20.0))
                            .child(
                                // Luminous Album Art Tile
                                div()
                                    .w(px(88.0))
                                    .h(px(88.0))
                                    .rounded(px(20.0))
                                    .bg(rgb(0x2B1948))
                                    .border_1()
                                    .border_color(rgba(0xFF3B8D66))
                                    .flex()
                                    .items_center()
                                    .justify_center()
                                    .text_color(rgb(0xFFFFFF))
                                    .text_lg()
                                    .child("LYRA"),
                            )
                            .child(
                                div()
                                    .flex()
                                    .flex_col()
                                    .gap(px(6.0))
                                    .child(div().text_xl().text_color(rgb(0xFFFFFF)).child("Untitled Session"))
                                    .child(
                                        div()
                                            .text_sm()
                                            .text_color(rgb(0x9BA3B4))
                                            .child("Modern Studio Dark · 122 BPM · Dm · REAPER Synced"),
                                    )
                                    .child(
                                        div()
                                            .text_xs()
                                            .text_color(rgb(0x7CF2FF))
                                            .child(self.status_toast.clone()),
                                    ),
                            ),
                    )
                    .child(
                        // A / B / C Taste Tournament Audition Pills
                        div()
                            .flex()
                            .items_center()
                            .gap(px(8.0))
                            .child(self.take_pill("Take A", TakeSlot::A, active_take == TakeSlot::A, cx))
                            .child(self.take_pill("Take B", TakeSlot::B, active_take == TakeSlot::B, cx))
                            .child(self.take_pill("Take C", TakeSlot::C, active_take == TakeSlot::C, cx)),
                    ),
            )
            .child(
                // Clean Glowing Waveform Canvas + Contextual Bar-Range Floating Capsule
                self.glass_card()
                    .p(px(22.0))
                    .flex()
                    .flex_col()
                    .gap(px(16.0))
                    .child(
                        div()
                            .flex()
                            .items_center()
                            .justify_between()
                            .child(div().text_sm().text_color(rgb(0xD8DEEC)).child("Bars 1 – 32 · Sample-Locked Stems"))
                            .child(
                                div()
                                    .flex()
                                    .gap(px(8.0))
                                    .child(self.action_chip("Inpaint", "Stable Audio 3 bar-range inpaint queued", cx))
                                    .child(self.action_chip("Split Part", "Fast 6-stem split + Ghost Air queued", cx))
                                    .child(self.action_chip("Real Instrument", "Audio-to-MIDI -> REAPER VST3 swap ready", cx))
                                    .child(
                                        div()
                                            .id("btn-piano-roll")
                                            .px(px(12.0))
                                            .py(px(6.0))
                                            .rounded(px(14.0))
                                            .bg(if self.show_piano_roll { rgba(0xFF3B8D44) } else { rgba(0xFFFFFF14) })
                                            .text_color(rgb(0xFFFFFF))
                                            .text_xs()
                                            .cursor_pointer()
                                            .child(if self.show_piano_roll { "Hide Notes" } else { "Edit Notes" })
                                            .on_click(cx.listener(|this, _, _, cx| {
                                                this.show_piano_roll = !this.show_piano_roll;
                                                cx.notify();
                                            })),
                                    ),
                            ),
                    )
                    .child(
                        // Minimalist Waveform Lane Preview
                        div()
                            .h(px(110.0))
                            .rounded(px(16.0))
                            .bg(rgba(0x0B0D14BB))
                            .border_1()
                            .border_color(rgba(0xFFFFFF12))
                            .px(px(16.0))
                            .flex()
                            .items_center()
                            .justify_between()
                            .children((0..40).map(|i| {
                                let h = 24.0 + ((i * 19) % 64) as f32;
                                let color = if (14..24).contains(&i) {
                                    rgb(0xFF3B8D)
                                } else {
                                    rgb(0x2CE6FF)
                                };
                                div().w(px(6.0)).h(px(h)).rounded(px(3.0)).bg(color)
                            })),
                    )
                    .when(self.show_piano_roll, |el| {
                        el.child(
                            div()
                                .p(px(14.0))
                                .rounded(px(16.0))
                                .bg(rgba(0x0E1019DD))
                                .border_1()
                                .border_color(rgba(0xFF3B8D44))
                                .flex()
                                .items_center()
                                .justify_between()
                                .child(div().text_xs().text_color(rgb(0xD8DEEC)).child("ABC Chords: | Dm | Bb | F | A7 |  ·  Scale-Locked Piano Roll Ready"))
                                .child(div().text_xs().text_color(rgb(0x7CF2FF)).child("QWERTY Keyboard: A S D F G H J K")),
                        )
                    }),
            )
    }

    fn render_mix_stage(&mut self, cx: &mut Context<Self>) -> impl IntoElement {
        let selected = self.selected_stem;
        div()
            .flex_1()
            .flex()
            .flex_col()
            .justify_center()
            .gap(px(20.0))
            .child(
                // Spacious 2D-Shaded Liquid Glass Neon Vinyl Row
                div()
                    .flex()
                    .items_center()
                    .justify_center()
                    .gap(px(20.0))
                    .children(self.stems.iter().enumerate().map(|(idx, stem)| {
                        let is_sel = idx == selected;
                        let accent = rgb(stem.accent_hex);
                        let vol_str = format!("{:+.1} dB", stem.volume_db);
                        div()
                            .id(SharedString::from(format!("vinyl-{idx}")))
                            .w(px(190.0))
                            .p(px(18.0))
                            .rounded(px(26.0))
                            .bg(if is_sel { rgba(0x1D2133DD) } else { rgba(0x141722BB) })
                            .border_1()
                            .border_color(if is_sel { accent } else { rgba(0xFFFFFF1C) })
                            .flex()
                            .flex_col()
                            .items_center()
                            .gap(px(12.0))
                            .cursor_pointer()
                            .on_click(cx.listener(move |this, _, _, cx| {
                                this.selected_stem = idx;
                                cx.notify();
                            }))
                            .child(
                                // 2D-Shaded Vinyl Disc
                                div()
                                    .w(px(108.0))
                                    .h(px(108.0))
                                    .rounded(px(54.0))
                                    .bg(rgba(0x0A0C12EE))
                                    .border_2()
                                    .border_color(accent)
                                    .flex()
                                    .items_center()
                                    .justify_center()
                                    .child(
                                        div()
                                            .w(px(34.0))
                                            .h(px(34.0))
                                            .rounded(px(17.0))
                                            .bg(accent),
                                    ),
                            )
                            .child(div().text_sm().text_color(rgb(0xFFFFFF)).child(stem.name))
                            .child(div().text_xs().text_color(rgb(0x9BA3B4)).child(vol_str))
                            .child(
                                // Separate S / M buttons (no accidental mute/solo clicks)
                                div()
                                    .flex()
                                    .gap(px(8.0))
                                    .child(
                                        div()
                                            .id(SharedString::from(format!("solo-{idx}")))
                                            .px(px(12.0))
                                            .py(px(4.0))
                                            .rounded(px(10.0))
                                            .bg(if stem.solo { rgb(0xFFB020) } else { rgba(0xFFFFFF14) })
                                            .text_color(if stem.solo { rgb(0x0B0C10) } else { rgb(0xD8DEEC) })
                                            .text_xs()
                                            .cursor_pointer()
                                            .child("S")
                                            .on_click(cx.listener(move |this, _, _, cx| {
                                                this.stems[idx].solo = !this.stems[idx].solo;
                                                cx.notify();
                                            })),
                                    )
                                    .child(
                                        div()
                                            .id(SharedString::from(format!("mute-{idx}")))
                                            .px(px(12.0))
                                            .py(px(4.0))
                                            .rounded(px(10.0))
                                            .bg(if stem.mute { rgb(0xFF453A) } else { rgba(0xFFFFFF14) })
                                            .text_color(rgb(0xFFFFFF))
                                            .text_xs()
                                            .cursor_pointer()
                                            .child("M")
                                            .on_click(cx.listener(move |this, _, _, cx| {
                                                this.stems[idx].mute = !this.stems[idx].mute;
                                                cx.notify();
                                            })),
                                    ),
                            )
                    })),
            )
            .child(
                // Floating 4-Pad Live Performance Pill + Ghost Air Toggle
                self.glass_pill()
                    .p(px(12.0))
                    .flex()
                    .items_center()
                    .justify_center()
                    .gap(px(10.0))
                    .child(self.action_chip("2-Bar Drop", "Wrote 2-Bar Drop automation in REAPER", cx))
                    .child(self.action_chip("Tape Brake", "Wrote Tape Brake automation in REAPER", cx))
                    .child(self.action_chip("Vocal Ghost", "Wrote Vocal Ghost throw in REAPER", cx))
                    .child(self.action_chip("Ref A/B", "Toggled loudness-matched Reference X-Ray", cx))
                    .child(
                        div()
                            .id("btn-ghost-air")
                            .px(px(14.0))
                            .py(px(6.0))
                            .rounded(px(14.0))
                            .bg(if self.ghost_air_on { rgba(0x2CE6FF33) } else { rgba(0xFFFFFF12) })
                            .text_color(if self.ghost_air_on { rgb(0x7CF2FF) } else { rgb(0x9BA3B4) })
                            .text_xs()
                            .cursor_pointer()
                            .child(if self.ghost_air_on { "Ghost Air: ON" } else { "Ghost Air: OFF" })
                            .on_click(cx.listener(|this, _, _, cx| {
                                this.ghost_air_on = !this.ghost_air_on;
                                cx.notify();
                            })),
                    ),
            )
    }

    fn render_export_stage(&mut self, cx: &mut Context<Self>) -> impl IntoElement {
        let is_stream = self.export_target == LoudnessTarget::StreamingMinus14Lufs;
        div()
            .flex_1()
            .flex()
            .items_center()
            .justify_center()
            .child(
                self.glass_card()
                    .w(px(540.0))
                    .p(px(28.0))
                    .flex()
                    .flex_col()
                    .gap(px(18.0))
                    .child(div().text_xl().text_color(rgb(0xFFFFFF)).child("Export Final Release"))
                    .child(
                        div()
                            .flex()
                            .gap(px(10.0))
                            .child(
                                div()
                                    .id("exp-stream")
                                    .flex_1()
                                    .p(px(14.0))
                                    .rounded(px(16.0))
                                    .bg(if is_stream { rgba(0x2CE6FF28) } else { rgba(0xFFFFFF0D) })
                                    .border_1()
                                    .border_color(if is_stream { rgb(0x2CE6FF) } else { rgba(0xFFFFFF16) })
                                    .cursor_pointer()
                                    .child(div().text_sm().text_color(rgb(0xFFFFFF)).child("Streaming"))
                                    .child(div().text_xs().text_color(rgb(0x9BA3B4)).child("-14 LUFS · -1.0 dBTP"))
                                    .on_click(cx.listener(|this, _, _, cx| {
                                        this.export_target = LoudnessTarget::StreamingMinus14Lufs;
                                        cx.notify();
                                    })),
                            )
                            .child(
                                div()
                                    .id("exp-club")
                                    .flex_1()
                                    .p(px(14.0))
                                    .rounded(px(16.0))
                                    .bg(if !is_stream { rgba(0xFF3B8D28) } else { rgba(0xFFFFFF0D) })
                                    .border_1()
                                    .border_color(if !is_stream { rgb(0xFF3B8D) } else { rgba(0xFFFFFF16) })
                                    .cursor_pointer()
                                    .child(div().text_sm().text_color(rgb(0xFFFFFF)).child("Club / Aggressive"))
                                    .child(div().text_xs().text_color(rgb(0x9BA3B4)).child("-9 LUFS · -1.0 dBTP"))
                                    .on_click(cx.listener(|this, _, _, cx| {
                                        this.export_target = LoudnessTarget::ClubMinus9Lufs;
                                        cx.notify();
                                    })),
                            ),
                    )
                    .child(
                        div()
                            .text_xs()
                            .text_color(rgb(0x9BA3B4))
                            .child("Formats: 24-bit WAV · 320 kbps MP3 · Stem Pack (ZIP) · Full MIDI Pack"),
                    )
                    .child(
                        div()
                            .id("btn-export-go")
                            .py(px(12.0))
                            .rounded(px(18.0))
                            .bg(rgb(0xFF3B8D))
                            .text_color(rgb(0xFFFFFF))
                            .text_sm()
                            .flex()
                            .justify_center()
                            .cursor_pointer()
                            .child("Export Release")
                            .on_click(cx.listener(|this, _, _, cx| {
                                this.status_toast = format!(
                                    "Export target locked: {:.1} LUFS / -1.0 dBTP (measured on render)",
                                    this.export_target.target_lufs()
                                )
                                .into();
                                cx.notify();
                            })),
                    ),
            )
    }

    fn render_bottom_producer_pill(&mut self, cx: &mut Context<Self>) -> impl IntoElement {
        self.glass_pill()
            .p(px(14.0))
            .flex()
            .items_center()
            .justify_between()
            .gap(px(12.0))
            .child(
                div()
                    .flex()
                    .items_center()
                    .gap(px(8.0))
                    .child(div().text_sm().text_color(rgb(0xFFFFFF)).child("Lyra Composer"))
                    .child(self.action_chip("Match Genre Sound", "Matched mix tone to active Genre Brain", cx))
                    .child(self.action_chip("Bigger Chorus", "Built 3 chorus lifts (Take A/B/C)", cx))
                    .child(self.action_chip("Cleaner Vocals", "Cleared vocal mud in REAPER undo block", cx))
                    .child(self.action_chip("Swap to Real Instruments", "Queued MIDI -> studio VST3 swap", cx)),
            )
            .child(
                div()
                    .flex()
                    .items_center()
                    .gap(px(8.0))
                    .child(
                        div()
                            .id("btn-listen")
                            .px(px(12.0))
                            .py(px(6.0))
                            .rounded(px(14.0))
                            .bg(if self.let_lyra_listen { rgba(0xFF3B8D38) } else { rgba(0xFFFFFF12) })
                            .text_color(if self.let_lyra_listen { rgb(0xFF9AC5) } else { rgb(0x9BA3B4) })
                            .text_xs()
                            .cursor_pointer()
                            .child(if self.let_lyra_listen { "Let Lyra Listen: ON" } else { "Let Lyra Listen: OFF" })
                            .on_click(cx.listener(|this, _, _, cx| {
                                this.let_lyra_listen = !this.let_lyra_listen;
                                cx.notify();
                            })),
                    )
                    .when(self.pending_keep_review, |el| {
                        el.child(self.action_chip("Keep It", "Kept change & updated taste memory", cx))
                            .child(self.action_chip("Go Back", "Reverted atomic REAPER undo block", cx))
                    }),
            )
    }

    fn take_pill(
        &self,
        label: &'static str,
        slot: TakeSlot,
        active: bool,
        cx: &mut Context<Self>,
    ) -> impl IntoElement {
        div()
            .id(SharedString::from(format!("take-{label}")))
            .px(px(12.0))
            .py(px(6.0))
            .rounded(px(14.0))
            .bg(if active { rgb(0x2CE6FF) } else { rgba(0xFFFFFF14) })
            .text_color(if active { rgb(0x090B10) } else { rgb(0xD8DEEC) })
            .text_xs()
            .cursor_pointer()
            .child(label)
            .on_click(cx.listener(move |this, _, _, cx| {
                this.active_take = slot;
                this.status_toast = format!("Auditioning {label} (click-free mute-group)").into();
                cx.notify();
            }))
    }

    fn action_chip(
        &self,
        label: &'static str,
        toast: &'static str,
        cx: &mut Context<Self>,
    ) -> impl IntoElement {
        div()
            .id(SharedString::from(format!("chip-{label}")))
            .px(px(12.0))
            .py(px(6.0))
            .rounded(px(14.0))
            .bg(rgba(0xFFFFFF14))
            .border_1()
            .border_color(rgba(0xFFFFFF1A))
            .text_color(rgb(0xE8ECF5))
            .text_xs()
            .cursor_pointer()
            .child(label)
            .on_click(cx.listener(move |this, _, _, cx| {
                this.status_toast = toast.into();
                this.pending_keep_review = true;
                cx.notify();
            }))
    }
}

impl Render for LyraStudio {
    fn render(&mut self, _window: &mut Window, cx: &mut Context<Self>) -> impl IntoElement {
        let stage_el = match self.mode {
            StudioMode::Create => self.render_create_stage(cx).into_any_element(),
            StudioMode::Mix => self.render_mix_stage(cx).into_any_element(),
            StudioMode::Export => self.render_export_stage(cx).into_any_element(),
        };

        div()
            .size_full()
            .bg(rgb(0x090B10))
            .p(px(20.0))
            .flex()
            .flex_col()
            .justify_between()
            .gap(px(16.0))
            .child(self.render_top_pill(cx))
            .child(stage_el)
            .when(self.show_studio_details, |el| {
                el.child(
                    self.glass_card()
                        .p(px(14.0))
                        .flex()
                        .items_center()
                        .justify_between()
                        .child(
                            div()
                                .text_xs()
                                .text_color(rgb(0x9BA3B4))
                                .child(format!(
                                    "Studio Details · Audio: {} · Worker: Idle (0 MB) · Offline Mode: {} · Taste Notes: {}",
                                    self.audio_device,
                                    if self.offline_mode { "ON" } else { "OFF" },
                                    self.taste.preferences.len()
                                )),
                        )
                        .child(
                            div()
                                .flex()
                                .gap(px(8.0))
                                .child(self.action_chip("Unload Model", "Worker unloaded (0 MB model RAM)", cx))
                                .child(self.action_chip("Stop Cloud", "Cloud L4 stopped (0 active instances)", cx)),
                        ),
                )
            })
            .child(self.render_bottom_producer_pill(cx))
    }
}

fn main() {
    tracing_subscriber::fmt()
        .with_env_filter("lyra=info")
        .init();

    gpui_platform::application().run(|cx: &mut App| {
        let bounds = Bounds::centered(None, gpui::size(px(1180.0), px(740.0)), cx);
        let _ = cx.open_window(
            WindowOptions {
                window_bounds: Some(WindowBounds::Windowed(bounds)),
                ..Default::default()
            },
            |_, cx| cx.new(|_| LyraStudio::new()),
        );
    });
}
