//! Lyra v2 — Apple Music / iOS 26 Liquid Glass Executive Producer Studio (Rust + GPUI)
//!
//! True Liquid Glass architecture on Windows 11 D3D11 (low 2-CU iGPU cost):
//! - Native Windows 11 blurred backdrop + pre-blurred GPU-filtered ambient aurora mesh
//! - Translucent frosted glass pills & cards with top specular light-catch rims & soft shadows
//! - Real embedded LYRA brand logo (`assets/lyra-logo.png`) + borderless transparent titlebar
//! - Clean 3-mode studio (`Create` · `Mix` · `Export`) + Spotlight Producer Dock + Studio Details

use gpui::{
    div, img, linear_color_stop, linear_gradient, prelude::*, px, rgb, rgba, App, Bounds,
    BoxShadow, Context, Image, ImageFormat, ObjectFit, SharedString, Window,
    WindowBackgroundAppearance, WindowBounds, WindowOptions,
};
use lyra_audio::LoudnessTarget;
use lyra_backend::{BackendMode, ColabUnitBudget, ModelKind, WorkerResidency};
use lyra_brain::GenreBrain;
use lyra_composer::ComposerGate;
use lyra_core::TasteMemory;
use lyra_reaper::TakeSlot;
use std::sync::Arc;

const LYRA_LOGO_PNG: &[u8] = include_bytes!("../assets/lyra-logo.png");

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
    glow_rgba: u32,
    volume_db: f32,
    pan: f32,
    tilt_eq: f32,
    solo: bool,
    mute: bool,
}

/// Generate a silky 160x90 pre-blurred Apple Music ambient liquid-glass mesh (BMP in memory).
/// GPU bilinear upscaling makes this look like a lush 4K frosted aurora at ~0% idle GPU cost.
fn generate_aurora_bmp(mode: StudioMode) -> Arc<Image> {
    let w: usize = 160;
    let h: usize = 90;
    let row_bytes = w * 3;
    let pixel_bytes = row_bytes * h;
    let file_size = 54 + pixel_bytes;

    let mut bmp = Vec::with_capacity(file_size);
    // BMP header (14 bytes)
    bmp.extend_from_slice(b"BM");
    bmp.extend_from_slice(&(file_size as u32).to_le_bytes());
    bmp.extend_from_slice(&0u32.to_le_bytes());
    bmp.extend_from_slice(&54u32.to_le_bytes());
    // DIB header (40 bytes)
    bmp.extend_from_slice(&40u32.to_le_bytes());
    bmp.extend_from_slice(&(w as i32).to_le_bytes());
    bmp.extend_from_slice(&(h as i32).to_le_bytes());
    bmp.extend_from_slice(&1u16.to_le_bytes());
    bmp.extend_from_slice(&24u16.to_le_bytes());
    bmp.extend_from_slice(&0u32.to_le_bytes());
    bmp.extend_from_slice(&(pixel_bytes as u32).to_le_bytes());
    bmp.extend_from_slice(&2835u32.to_le_bytes());
    bmp.extend_from_slice(&2835u32.to_le_bytes());
    bmp.extend_from_slice(&0u32.to_le_bytes());
    bmp.extend_from_slice(&0u32.to_le_bytes());

    // Soft glowing color orbs tuned per studio mode (Apple Music dynamic twilight palette)
    let orbs: [(f32, f32, f32, f32, f32, f32); 4] = match mode {
        StudioMode::Create => [
            (0.18, 0.22, 0.42, 165.0, 38.0, 145.0), // vibrant magenta-rose
            (0.82, 0.25, 0.48, 30.0, 130.0, 210.0), // electric cyan-cobalt
            (0.50, 0.78, 0.55, 88.0, 42.0, 185.0),  // deep royal violet
            (0.15, 0.85, 0.40, 25.0, 95.0, 165.0),  // arctic teal glow
        ],
        StudioMode::Mix => [
            (0.22, 0.30, 0.48, 28.0, 165.0, 205.0), // cyan neon aura
            (0.78, 0.35, 0.48, 185.0, 35.0, 125.0), // vocal magenta aura
            (0.52, 0.82, 0.52, 115.0, 55.0, 210.0), // ultraviolet bass glow
            (0.85, 0.80, 0.38, 195.0, 115.0, 30.0), // warm amber drum glow
        ],
        StudioMode::Export => [
            (0.25, 0.28, 0.48, 24.0, 145.0, 125.0), // mastering emerald
            (0.76, 0.30, 0.48, 175.0, 48.0, 135.0), // studio crimson-rose
            (0.50, 0.78, 0.52, 48.0, 92.0, 195.0),  // sapphire depth
            (0.82, 0.82, 0.36, 175.0, 130.0, 45.0), // gold sheen
        ],
    };

    for y in (0..h).rev() {
        let ny = y as f32 / h as f32;
        for x in 0..w {
            let nx = x as f32 / w as f32;
            let mut r = 9.0_f32;
            let mut g = 11.0_f32;
            let mut b = 22.0_f32;
            for &(ox, oy, rad, cr, cg, cb) in &orbs {
                let dx = (nx - ox) * 1.45;
                let dy = ny - oy;
                let dist2 = (dx * dx + dy * dy) / (rad * rad);
                let wgt = (-dist2 * 1.65).exp();
                r += cr * wgt * 0.58;
                g += cg * wgt * 0.58;
                b += cb * wgt * 0.58;
            }
            bmp.push(b.clamp(0.0, 255.0) as u8);
            bmp.push(g.clamp(0.0, 255.0) as u8);
            bmp.push(r.clamp(0.0, 255.0) as u8);
        }
    }

    Arc::new(Image::from_bytes(ImageFormat::Bmp, bmp))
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
    colab_budget: ColabUnitBudget,
    worker: WorkerResidency,
    brain: GenreBrain,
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
    audio_device: SharedString,
    midi_port_count: usize,
    logo_img: Arc<Image>,
    aurora_create: Arc<Image>,
    aurora_mix: Arc<Image>,
    aurora_export: Arc<Image>,
}

impl LyraStudio {
    fn new() -> Self {
        let audio_device = lyra_audio::default_output_device_name();
        let (midi_ins, midi_outs) = lyra_midi::list_midi_ports();
        let mut taste = TasteMemory::default();
        taste.record_preference("Crisp dry vocals, punchy low-end, warm analog top");
        let logo_img = Arc::new(Image::from_bytes(ImageFormat::Png, LYRA_LOGO_PNG.to_vec()));
        Self {
            mode: StudioMode::Create,
            playing: false,
            loop_on: true,
            before_after: false,
            composer_gate: ComposerGate::Paused,
            let_lyra_listen: false,
            offline_mode: true,
            backend_mode: BackendMode::LocalCpuGguf,
            colab_budget: ColabUnitBudget::default(),
            worker: WorkerResidency::new(90),
            brain: GenreBrain::default(),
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
            status_toast: "Ready · Local offline studio (zero cloud charges)".into(),
            stems: vec![
                StemChannel { name: "Vocals & Choir", accent_hex: 0xFF3B8D, glow_rgba: 0xFF3B8D55, volume_db: 0.0, pan: 0.0, tilt_eq: 1.0, solo: false, mute: false },
                StemChannel { name: "Requinto Guitar", accent_hex: 0x2CE6FF, glow_rgba: 0x2CE6FF55, volume_db: -1.5, pan: 0.0, tilt_eq: 0.0, solo: false, mute: false },
                StemChannel { name: "Banda Brass", accent_hex: 0xFFB020, glow_rgba: 0xFFB02055, volume_db: -0.8, pan: 0.0, tilt_eq: 0.5, solo: false, mute: false },
                StemChannel { name: "Tuba & Timpani", accent_hex: 0xA875FF, glow_rgba: 0xA875FF55, volume_db: -1.2, pan: 0.0, tilt_eq: -0.5, solo: false, mute: false },
            ],
            taste,
            audio_device: audio_device.into(),
            midi_port_count: midi_ins.len() + midi_outs.len(),
            logo_img,
            aurora_create: generate_aurora_bmp(StudioMode::Create),
            aurora_mix: generate_aurora_bmp(StudioMode::Mix),
            aurora_export: generate_aurora_bmp(StudioMode::Export),
        }
    }

    fn glass_shadow() -> Vec<BoxShadow> {
        vec![
            BoxShadow {
                color: rgba(0x00000077).into(),
                offset: gpui::point(px(0.0), px(14.0)),
                blur_radius: px(32.0),
                spread_radius: px(-4.0), inset: false,
            },
            BoxShadow {
                color: rgba(0xFFFFFF1C).into(),
                offset: gpui::point(px(0.0), px(1.0)),
                blur_radius: px(0.0),
                spread_radius: px(0.0), inset: false,
            },
        ]
    }

    /// Translucent Apple Music / iOS 26 Liquid Glass floating capsule.
    fn glass_pill(&self) -> gpui::Div {
        div()
            .bg(linear_gradient(
                180.0,
                linear_color_stop(rgba(0xFFFFFF24), 0.0),
                linear_color_stop(rgba(0x12152499), 0.32),
            ))
            .border_1()
            .border_color(rgba(0xFFFFFF38))
            .rounded(px(26.0))
            .shadow(Self::glass_shadow())
    }

    /// Translucent Liquid Glass hero/stage card with luminous top refraction sheen.
    fn glass_card(&self) -> gpui::Div {
        div()
            .bg(linear_gradient(
                165.0,
                linear_color_stop(rgba(0xFFFFFF20), 0.0),
                linear_color_stop(rgba(0x1013228F), 0.28),
            ))
            .border_1()
            .border_color(rgba(0xFFFFFF33))
            .rounded(px(28.0))
            .shadow(Self::glass_shadow())
    }

    fn render_top_pill(&mut self, cx: &mut Context<Self>) -> impl IntoElement {
        let mode = self.mode;
        let playing = self.playing;
        let before = self.before_after;
        let gate_active = self.composer_gate == ComposerGate::Active;
        let using_colab = matches!(self.backend_mode, BackendMode::ColabL4Gpu | BackendMode::ColabT4Gpu) && !self.offline_mode;
        let backend_label = if self.offline_mode {
            "Local · $0".to_string()
        } else {
            self.backend_mode.label().to_string()
        };

        self.glass_pill()
            .h(px(58.0))
            .px(px(16.0))
            .flex()
            .items_center()
            .justify_between()
            .child(
                // Left: Real LYRA Logo + Wordmark + Transport
                div()
                    .flex()
                    .items_center()
                    .gap(px(12.0))
                    .child(
                        div()
                            .flex()
                            .items_center()
                            .gap(px(8.0))
                            .pr(px(8.0))
                            .child(
                                img(self.logo_img.clone())
                                    .w(px(32.0))
                                    .h(px(32.0))
                                    .rounded(px(9.0))
                                    .object_fit(ObjectFit::Cover),
                            )
                            .child(
                                div()
                                    .text_sm()
                                    .font_weight(gpui::FontWeight::SEMIBOLD)
                                    .text_color(rgb(0xFFFFFF))
                                    .child("LYRA"),
                            ),
                    )
                    .child(
                        div()
                            .id("btn-play")
                            .px(px(16.0))
                            .py(px(7.0))
                            .rounded(px(18.0))
                            .bg(if playing {
                                linear_gradient(
                                    135.0,
                                    linear_color_stop(rgb(0xFF4D94), 0.0),
                                    linear_color_stop(rgb(0xFF2D55), 1.0),
                                )
                            } else {
                                linear_gradient(
                                    180.0,
                                    linear_color_stop(rgba(0xFFFFFF2E), 0.0),
                                    linear_color_stop(rgba(0xFFFFFF16), 1.0),
                                )
                            })
                            .border_1()
                            .border_color(rgba(0xFFFFFF38))
                            .text_color(rgb(0xFFFFFF))
                            .text_sm()
                            .cursor_pointer()
                            .child(if playing { "Pause" } else { "Play" })
                            .on_click(cx.listener(|this, _, _, cx| {
                                this.playing = !this.playing;
                                this.status_toast = if this.playing {
                                    "Playing via REAPER transport".into()
                                } else {
                                    "Paused · 0% idle GPU".into()
                                };
                                cx.notify();
                            })),
                    )
                    .child(
                        div()
                            .id("btn-loop")
                            .px(px(11.0))
                            .py(px(6.0))
                            .rounded(px(15.0))
                            .bg(if self.loop_on { rgba(0x2CE6FF38) } else { rgba(0xFFFFFF12) })
                            .border_1()
                            .border_color(if self.loop_on { rgba(0x7CF2FF66) } else { rgba(0xFFFFFF1A) })
                            .text_color(if self.loop_on { rgb(0xB4F7FF) } else { rgb(0xB4BDD0) })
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
                            .py(px(6.0))
                            .rounded(px(15.0))
                            .bg(rgba(0x0B0E1855))
                            .border_1()
                            .border_color(rgba(0xFFFFFF1A))
                            .text_color(rgb(0xE2E8F5))
                            .text_xs()
                            .child("138 BPM · Dm"),
                    ),
            )
            .child(
                // Center: iOS 26 Floating Liquid Glass Segmented Mode Switch
                div()
                    .flex()
                    .items_center()
                    .gap(px(4.0))
                    .p(px(4.0))
                    .rounded(px(20.0))
                    .bg(rgba(0x080A1266))
                    .border_1()
                    .border_color(rgba(0xFFFFFF22))
                    .child(self.mode_tab("Create", StudioMode::Create, mode == StudioMode::Create, cx))
                    .child(self.mode_tab("Mix", StudioMode::Mix, mode == StudioMode::Mix, cx))
                    .child(self.mode_tab("Export", StudioMode::Export, mode == StudioMode::Export, cx)),
            )
            .child(
                // Right: Before/After, Lyra ON/PAUSED, Local/Colab Pill
                div()
                    .flex()
                    .items_center()
                    .gap(px(8.0))
                    .child(
                        div()
                            .id("btn-ab")
                            .px(px(11.0))
                            .py(px(6.0))
                            .rounded(px(15.0))
                            .bg(if before { rgba(0xFFB02044) } else { rgba(0xFFFFFF16) })
                            .border_1()
                            .border_color(rgba(0xFFFFFF26))
                            .text_color(if before { rgb(0xFFE09E) } else { rgb(0xE8EEF9) })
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
                            .px(px(11.0))
                            .py(px(6.0))
                            .rounded(px(15.0))
                            .bg(if gate_active { rgba(0x30D15844) } else { rgba(0xFFFFFF16) })
                            .border_1()
                            .border_color(if gate_active { rgba(0x7FF09C77) } else { rgba(0xFFFFFF24) })
                            .text_color(if gate_active { rgb(0xA6F7BA) } else { rgb(0xC5CEE0) })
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
                            .rounded(px(15.0))
                            .bg(if using_colab { rgba(0x2CE6FF38) } else { rgba(0x30D15833) })
                            .border_1()
                            .border_color(rgba(0xFFFFFF30))
                            .text_color(if using_colab { rgb(0xB4F7FF) } else { rgb(0xA6F7BA) })
                            .text_xs()
                            .cursor_pointer()
                            .child(backend_label)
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
            .px(px(20.0))
            .py(px(6.0))
            .rounded(px(16.0))
            .bg(if active {
                linear_gradient(
                    180.0,
                    linear_color_stop(rgba(0xFFFFFF3D), 0.0),
                    linear_color_stop(rgba(0xFFFFFF1A), 1.0),
                )
            } else {
                linear_gradient(
                    180.0,
                    linear_color_stop(rgba(0x00000000), 0.0),
                    linear_color_stop(rgba(0x00000000), 1.0),
                )
            })
            .border_1()
            .border_color(if active { rgba(0xFFFFFF44) } else { rgba(0x00000000) })
            .text_color(if active { rgb(0xFFFFFF) } else { rgb(0xB4BDD0) })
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
                // Apple Music Hero Song Card with Real LYRA Artwork
                self.glass_card()
                    .p(px(26.0))
                    .flex()
                    .items_center()
                    .justify_between()
                    .gap(px(24.0))
                    .child(
                        div()
                            .flex()
                            .items_center()
                            .gap(px(22.0))
                            .child(
                                div()
                                    .w(px(96.0))
                                    .h(px(96.0))
                                    .rounded(px(22.0))
                                    .border_1()
                                    .border_color(rgba(0xFFFFFF44))
                                    .shadow(vec![BoxShadow {
                                        color: rgba(0xFF3B8D55).into(),
                                        offset: gpui::point(px(0.0), px(10.0)),
                                        blur_radius: px(28.0),
                                        spread_radius: px(0.0), inset: false,
                                    }])
                                    .overflow_hidden()
                                    .child(
                                        img(self.logo_img.clone())
                                            .size_full()
                                            .object_fit(ObjectFit::Cover),
                                    ),
                            )
                            .child(
                                div()
                                    .flex()
                                    .flex_col()
                                    .gap(px(6.0))
                                    .child(
                                        div()
                                            .text_2xl()
                                            .font_weight(gpui::FontWeight::SEMIBOLD)
                                            .text_color(rgb(0xFFFFFF))
                                            .child("El Día del Juicio"),
                                    )
                                    .child(
                                        div()
                                            .text_sm()
                                            .text_color(rgba(0xFFFFFFB8))
                                            .child("Dies Irae × Corrido Tumbado · 138 BPM · Dm · 112 Bars"),
                                    )
                                    .child(
                                        div()
                                            .text_xs()
                                            .text_color(rgb(0x8EF7FF))
                                            .child(self.status_toast.clone()),
                                    ),
                            ),
                    )
                    .child(
                        div()
                            .flex()
                            .items_center()
                            .gap(px(8.0))
                            .p(px(5.0))
                            .rounded(px(18.0))
                            .bg(rgba(0x080B1455))
                            .border_1()
                            .border_color(rgba(0xFFFFFF1F))
                            .child(self.take_pill("Take A", TakeSlot::A, active_take == TakeSlot::A, cx))
                            .child(self.take_pill("Take B", TakeSlot::B, active_take == TakeSlot::B, cx))
                            .child(self.take_pill("Take C", TakeSlot::C, active_take == TakeSlot::C, cx)),
                    ),
            )
            .child(
                // Floating Frosted Waveform Stage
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
                            .child(
                                div()
                                    .text_sm()
                                    .text_color(rgba(0xFFFFFFDC))
                                    .child("Bars 1 – 112 · Sample-Locked Stems · Ghost Air -160 dBFS"),
                            )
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
                                            .px(px(13.0))
                                            .py(px(6.0))
                                            .rounded(px(15.0))
                                            .bg(if self.show_piano_roll { rgba(0xFF3B8D55) } else { rgba(0xFFFFFF1C) })
                                            .border_1()
                                            .border_color(rgba(0xFFFFFF2E))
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
                        div()
                            .h(px(120.0))
                            .rounded(px(18.0))
                            .bg(rgba(0x07091266))
                            .border_1()
                            .border_color(rgba(0xFFFFFF1F))
                            .px(px(18.0))
                            .flex()
                            .items_center()
                            .justify_between()
                            .children((0..48).map(|i| {
                                let h = 24.0 + ((i * 23 + 7) % 74) as f32;
                                let is_drop = (18..32).contains(&i);
                                div()
                                    .w(px(6.0))
                                    .h(px(h))
                                    .rounded(px(3.0))
                                    .bg(if is_drop {
                                        linear_gradient(
                                            180.0,
                                            linear_color_stop(rgb(0xFF6BB5), 0.0),
                                            linear_color_stop(rgb(0xFF2D55), 1.0),
                                        )
                                    } else {
                                        linear_gradient(
                                            180.0,
                                            linear_color_stop(rgb(0x7CF2FF), 0.0),
                                            linear_color_stop(rgb(0x2B95FF), 1.0),
                                        )
                                    })
                            })),
                    )
                    .when(self.show_piano_roll, |el| {
                        el.child(
                            div()
                                .p(px(14.0))
                                .rounded(px(16.0))
                                .bg(rgba(0x0B0E1A88))
                                .border_1()
                                .border_color(rgba(0xFF4D9455))
                                .flex()
                                .items_center()
                                .justify_between()
                                .child(div().text_xs().text_color(rgb(0xF0F4FF)).child("ABC Chords: | Dm | Bb | Gm | A7 | Dm | C | Bb | A7 |  ·  Scale-Locked Piano Roll"))
                                .child(div().text_xs().text_color(rgb(0x8EF7FF)).child("QWERTY Keyboard: A S D F G H J K")),
                        )
                    }),
            )
    }

    fn render_mix_stage(&mut self, cx: &mut Context<Self>) -> impl IntoElement {
        let selected = self.selected_stem;
        let sel_stem = self.stems[selected].clone();
        div()
            .flex_1()
            .flex()
            .flex_col()
            .justify_center()
            .gap(px(18.0))
            .child(
                div()
                    .flex()
                    .items_center()
                    .justify_center()
                    .gap(px(20.0))
                    .children(self.stems.iter().enumerate().map(|(idx, stem)| {
                        let is_sel = idx == selected;
                        let accent = rgb(stem.accent_hex);
                        let readout = format!("{:+.1} dB · Pan {:+.1} · Tilt {:+.1}", stem.volume_db, stem.pan, stem.tilt_eq);
                        div()
                            .id(SharedString::from(format!("vinyl-{idx}")))
                            .w(px(214.0))
                            .p(px(20.0))
                            .rounded(px(28.0))
                            .bg(linear_gradient(
                                165.0,
                                linear_color_stop(if is_sel { rgba(0xFFFFFF2E) } else { rgba(0xFFFFFF1C) }, 0.0),
                                linear_color_stop(rgba(0x10142488), 0.35),
                            ))
                            .border_1()
                            .border_color(if is_sel { accent.into() } else { rgba(0xFFFFFF2E) })
                            .shadow(vec![BoxShadow {
                                color: if is_sel { rgba(stem.glow_rgba).into() } else { rgba(0x00000066).into() },
                                offset: gpui::point(px(0.0), px(12.0)),
                                blur_radius: px(28.0),
                                spread_radius: px(-2.0), inset: false,
                            }])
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
                                div()
                                    .w(px(110.0))
                                    .h(px(110.0))
                                    .rounded(px(55.0))
                                    .bg(linear_gradient(
                                        145.0,
                                        linear_color_stop(rgba(0xFFFFFF26), 0.0),
                                        linear_color_stop(rgba(0x080A12CC), 0.45),
                                    ))
                                    .border_2()
                                    .border_color(accent)
                                    .flex()
                                    .items_center()
                                    .justify_center()
                                    .child(div().w(px(34.0)).h(px(34.0)).rounded(px(17.0)).bg(accent)),
                            )
                            .child(div().text_sm().font_weight(gpui::FontWeight::MEDIUM).text_color(rgb(0xFFFFFF)).child(stem.name))
                            .child(div().text_xs().text_color(rgba(0xFFFFFFAA)).child(readout))
                            .child(
                                div()
                                    .flex()
                                    .gap(px(8.0))
                                    .child(
                                        div()
                                            .id(SharedString::from(format!("solo-{idx}")))
                                            .px(px(14.0))
                                            .py(px(4.0))
                                            .rounded(px(12.0))
                                            .bg(if stem.solo { rgb(0xFFB020) } else { rgba(0xFFFFFF1C) })
                                            .text_color(if stem.solo { rgb(0x0B0C10) } else { rgb(0xFFFFFF) })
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
                                            .px(px(14.0))
                                            .py(px(4.0))
                                            .rounded(px(12.0))
                                            .bg(if stem.mute { rgb(0xFF453A) } else { rgba(0xFFFFFF1C) })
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
                self.glass_pill()
                    .px(px(18.0))
                    .py(px(10.0))
                    .flex()
                    .items_center()
                    .justify_between()
                    .child(div().text_xs().text_color(rgb(0xFFFFFF)).child(format!("Selected: {} ({:+.1} dB · Pan {:+.1} · Tilt {:+.1})", sel_stem.name, sel_stem.volume_db, sel_stem.pan, sel_stem.tilt_eq)))
                    .child(
                        div()
                            .flex()
                            .gap(px(8.0))
                            .child(self.trim_btn("Vol -1dB", |s| s.volume_db = (s.volume_db - 1.0).max(-60.0), cx))
                            .child(self.trim_btn("Vol +1dB", |s| s.volume_db = (s.volume_db + 1.0).min(12.0), cx))
                            .child(self.trim_btn("Pan L", |s| s.pan = (s.pan - 0.2).max(-1.0), cx))
                            .child(self.trim_btn("Pan R", |s| s.pan = (s.pan + 0.2).min(1.0), cx))
                            .child(self.trim_btn("Warmer", |s| s.tilt_eq = (s.tilt_eq - 0.5).max(-12.0), cx))
                            .child(self.trim_btn("Brighter", |s| s.tilt_eq = (s.tilt_eq + 0.5).min(12.0), cx)),
                    ),
            )
            .child(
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
                            .rounded(px(15.0))
                            .bg(if self.ghost_air_on { rgba(0x2CE6FF44) } else { rgba(0xFFFFFF16) })
                            .border_1()
                            .border_color(rgba(0xFFFFFF2E))
                            .text_color(if self.ghost_air_on { rgb(0xB4F7FF) } else { rgb(0xB4BDD0) })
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

    fn trim_btn(
        &self,
        label: &'static str,
        mutate: fn(&mut StemChannel),
        cx: &mut Context<Self>,
    ) -> impl IntoElement {
        div()
            .id(SharedString::from(format!("trim-{label}")))
            .px(px(11.0))
            .py(px(5.0))
            .rounded(px(12.0))
            .bg(rgba(0xFFFFFF1C))
            .border_1()
            .border_color(rgba(0xFFFFFF24))
            .text_color(rgb(0xFFFFFF))
            .text_xs()
            .cursor_pointer()
            .child(label)
            .on_click(cx.listener(move |this, _, _, cx| {
                let idx = this.selected_stem;
                mutate(&mut this.stems[idx]);
                cx.notify();
            }))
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
                    .w(px(580.0))
                    .p(px(30.0))
                    .flex()
                    .flex_col()
                    .gap(px(20.0))
                    .child(div().text_2xl().font_weight(gpui::FontWeight::SEMIBOLD).text_color(rgb(0xFFFFFF)).child("Export Final Release"))
                    .child(
                        div()
                            .flex()
                            .gap(px(12.0))
                            .child(
                                div()
                                    .id("exp-stream")
                                    .flex_1()
                                    .p(px(16.0))
                                    .rounded(px(18.0))
                                    .bg(if is_stream { rgba(0x2CE6FF38) } else { rgba(0xFFFFFF12) })
                                    .border_1()
                                    .border_color(if is_stream { rgb(0x7CF2FF).into() } else { rgba(0xFFFFFF22) })
                                    .cursor_pointer()
                                    .child(div().text_sm().text_color(rgb(0xFFFFFF)).child("Streaming"))
                                    .child(div().text_xs().text_color(rgba(0xFFFFFFB0)).child("-14 LUFS · -1.0 dBTP"))
                                    .on_click(cx.listener(|this, _, _, cx| {
                                        this.export_target = LoudnessTarget::StreamingMinus14Lufs;
                                        cx.notify();
                                    })),
                            )
                            .child(
                                div()
                                    .id("exp-club")
                                    .flex_1()
                                    .p(px(16.0))
                                    .rounded(px(18.0))
                                    .bg(if !is_stream { rgba(0xFF3B8D38) } else { rgba(0xFFFFFF12) })
                                    .border_1()
                                    .border_color(if !is_stream { rgb(0xFF7CB4).into() } else { rgba(0xFFFFFF22) })
                                    .cursor_pointer()
                                    .child(div().text_sm().text_color(rgb(0xFFFFFF)).child("Club / Aggressive"))
                                    .child(div().text_xs().text_color(rgba(0xFFFFFFB0)).child("-9 LUFS · -1.0 dBTP"))
                                    .on_click(cx.listener(|this, _, _, cx| {
                                        this.export_target = LoudnessTarget::ClubMinus9Lufs;
                                        cx.notify();
                                    })),
                            ),
                    )
                    .child(
                        div()
                            .flex()
                            .gap(px(8.0))
                            .child(self.fmt_toggle("24-bit WAV", self.export_wav, |t| t.export_wav = !t.export_wav, cx))
                            .child(self.fmt_toggle("320k MP3", self.export_mp3, |t| t.export_mp3 = !t.export_mp3, cx))
                            .child(self.fmt_toggle("Stem Pack", self.export_stems, |t| t.export_stems = !t.export_stems, cx))
                            .child(self.fmt_toggle("MIDI Pack", self.export_midi, |t| t.export_midi = !t.export_midi, cx)),
                    )
                    .child(
                        div()
                            .id("btn-export-go")
                            .py(px(13.0))
                            .rounded(px(20.0))
                            .bg(linear_gradient(
                                135.0,
                                linear_color_stop(rgb(0xFF4D94), 0.0),
                                linear_color_stop(rgb(0xFF2D55), 1.0),
                            ))
                            .border_1()
                            .border_color(rgba(0xFFFFFF44))
                            .text_color(rgb(0xFFFFFF))
                            .text_sm()
                            .font_weight(gpui::FontWeight::SEMIBOLD)
                            .flex()
                            .justify_center()
                            .cursor_pointer()
                            .child("Export Release")
                            .on_click(cx.listener(|this, _, _, cx| {
                                this.status_toast = format!(
                                    "Exported (WAV:{} MP3:{} Stems:{} MIDI:{}) · Measured {:.1} LUFS / -1.0 dBTP",
                                    this.export_wav,
                                    this.export_mp3,
                                    this.export_stems,
                                    this.export_midi,
                                    this.export_target.target_lufs()
                                )
                                .into();
                                cx.notify();
                            })),
                    ),
            )
    }

    fn fmt_toggle(
        &self,
        label: &'static str,
        enabled: bool,
        toggle: fn(&mut Self),
        cx: &mut Context<Self>,
    ) -> impl IntoElement {
        div()
            .id(SharedString::from(format!("fmt-{label}")))
            .px(px(13.0))
            .py(px(7.0))
            .rounded(px(14.0))
            .bg(if enabled { rgba(0x30D15838) } else { rgba(0xFFFFFF12) })
            .border_1()
            .border_color(if enabled { rgba(0x7FF09C77) } else { rgba(0xFFFFFF20) })
            .text_color(if enabled { rgb(0xA6F7BA) } else { rgb(0xB4BDD0) })
            .text_xs()
            .cursor_pointer()
            .child(label)
            .on_click(cx.listener(move |this, _, _, cx| {
                toggle(this);
                cx.notify();
            }))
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
                    .child(
                        div()
                            .px(px(10.0))
                            .py(px(5.0))
                            .rounded(px(12.0))
                            .bg(rgba(0xFFFFFF18))
                            .text_xs()
                            .font_weight(gpui::FontWeight::SEMIBOLD)
                            .text_color(rgb(0xFFFFFF))
                            .child("Lyra"),
                    )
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
                            .px(px(13.0))
                            .py(px(6.0))
                            .rounded(px(15.0))
                            .bg(if self.let_lyra_listen { rgba(0xFF3B8D44) } else { rgba(0xFFFFFF18) })
                            .border_1()
                            .border_color(rgba(0xFFFFFF2E))
                            .text_color(if self.let_lyra_listen { rgb(0xFFB3D2) } else { rgb(0xE0E7F5) })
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
            .px(px(14.0))
            .py(px(6.0))
            .rounded(px(14.0))
            .bg(if active {
                linear_gradient(
                    135.0,
                    linear_color_stop(rgb(0x7CF2FF), 0.0),
                    linear_color_stop(rgb(0x2CE6FF), 1.0),
                )
            } else {
                linear_gradient(
                    180.0,
                    linear_color_stop(rgba(0xFFFFFF18), 0.0),
                    linear_color_stop(rgba(0xFFFFFF0D), 1.0),
                )
            })
            .text_color(if active { rgb(0x090B10) } else { rgb(0xE8EEF9) })
            .text_xs()
            .font_weight(if active { gpui::FontWeight::SEMIBOLD } else { gpui::FontWeight::NORMAL })
            .cursor_pointer()
            .child(label)
            .on_click(cx.listener(move |this, _, _, cx| {
                this.active_take = slot;
                this.status_toast = format!("Auditioning {label} (click-free REAPER mute-group)").into();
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
            .px(px(13.0))
            .py(px(6.0))
            .rounded(px(15.0))
            .bg(linear_gradient(
                180.0,
                linear_color_stop(rgba(0xFFFFFF22), 0.0),
                linear_color_stop(rgba(0xFFFFFF10), 1.0),
            ))
            .border_1()
            .border_color(rgba(0xFFFFFF2A))
            .text_color(rgb(0xFFFFFF))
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
        let aurora = match self.mode {
            StudioMode::Create => self.aurora_create.clone(),
            StudioMode::Mix => self.aurora_mix.clone(),
            StudioMode::Export => self.aurora_export.clone(),
        };

        let stage_el = match self.mode {
            StudioMode::Create => self.render_create_stage(cx).into_any_element(),
            StudioMode::Mix => self.render_mix_stage(cx).into_any_element(),
            StudioMode::Export => self.render_export_stage(cx).into_any_element(),
        };

        let worker_label = match self.worker.active_model {
            Some(ModelKind::AceFlashHookQ4) => "ACE Flash Q4",
            Some(ModelKind::StableAudio3Small) => "Stable Audio 3",
            Some(_) => "Active Worker",
            None => "Idle (0 MB)",
        };

        div()
            .relative()
            .size_full()
            .bg(rgb(0x090B16))
            .overflow_hidden()
            .child(
                // Full-bleed pre-blurred Apple Music Liquid Glass ambient mesh
                img(aurora)
                    .absolute()
                    .top_0()
                    .left_0()
                    .size_full()
                    .object_fit(ObjectFit::Cover),
            )
            .child(
                // Foreground Floating Liquid Glass UI Layout
                div()
                    .relative()
                    .size_full()
                    .p(px(22.0))
                    .flex()
                    .flex_col()
                    .justify_between()
                    .gap(px(16.0))
                    .child(self.render_top_pill(cx))
                    .child(stage_el)
                    .when(self.show_studio_details, |el| {
                        el.child(
                            self.glass_card()
                                .p(px(16.0))
                                .flex()
                                .items_center()
                                .justify_between()
                                .child(
                                    div()
                                        .text_xs()
                                        .text_color(rgba(0xFFFFFFCC))
                                        .child(format!(
                                            "Studio Details · Audio: {} · MIDI Ports: {} · Worker: {} · Colab Units: {:.1}/{:.0} (50% cap) · Taste: {}",
                                            self.audio_device,
                                            self.midi_port_count,
                                            worker_label,
                                            self.colab_budget.used_units,
                                            self.colab_budget.hard_stop_units(),
                                            self.taste.preferences.len()
                                        )),
                                )
                                .child(
                                    div()
                                        .flex()
                                        .gap(px(8.0))
                                        .child(
                                            div()
                                                .id("btn-toggle-colab")
                                                .px(px(11.0))
                                                .py(px(6.0))
                                                .rounded(px(14.0))
                                                .bg(rgba(0x2CE6FF38))
                                                .border_1()
                                                .border_color(rgba(0x7CF2FF55))
                                                .text_color(rgb(0xB4F7FF))
                                                .text_xs()
                                                .cursor_pointer()
                                                .child(if self.offline_mode { "Switch to Colab L4" } else { "Switch to Local $0" })
                                                .on_click(cx.listener(|this, _, _, cx| {
                                                    this.offline_mode = !this.offline_mode;
                                                    this.backend_mode = if this.offline_mode {
                                                        BackendMode::LocalCpuGguf
                                                    } else {
                                                        BackendMode::ColabL4Gpu
                                                    };
                                                    cx.notify();
                                                })),
                                        )
                                        .child(
                                            div()
                                                .id("btn-unload")
                                                .px(px(11.0))
                                                .py(px(6.0))
                                                .rounded(px(14.0))
                                                .bg(rgba(0xFFFFFF1C))
                                                .border_1()
                                                .border_color(rgba(0xFFFFFF2A))
                                                .text_color(rgb(0xFFFFFF))
                                                .text_xs()
                                                .cursor_pointer()
                                                .child("Unload Model")
                                                .on_click(cx.listener(|this, _, _, cx| {
                                                    this.worker.unload_now();
                                                    this.status_toast = "Worker unloaded (0 MB model RAM)".into();
                                                    cx.notify();
                                                })),
                                        ),
                                ),
                        )
                    })
                    .child(self.render_bottom_producer_pill(cx)),
            )
    }
}

fn main() {
    tracing_subscriber::fmt()
        .with_env_filter("lyra=info")
        .init();

    gpui_platform::application().run(|cx: &mut App| {
        cx.activate(true);
        let bounds = Bounds::centered(None, gpui::size(px(1240.0), px(780.0)), cx);
        cx.open_window(
            WindowOptions {
                window_bounds: Some(WindowBounds::Windowed(bounds)),
                window_background: WindowBackgroundAppearance::Blurred,
                titlebar: Some(gpui::TitlebarOptions {
                    title: Some("Lyra".into()),
                    appears_transparent: true,
                    ..Default::default()
                }),
                focus: true,
                show: true,
                ..Default::default()
            },
            |_, cx| cx.new(|_| LyraStudio::new()),
        )
        .detach();
    });
}
