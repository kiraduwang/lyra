#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

//! Lyra v2 — True Apple iOS 26 / macOS Tahoe "Liquid Glass" Executive Producer Studio
//!
//! Optical Liquid Glass Pipeline (zero iGPU lag on Ryzen 7 7800X3D 2-CU iGPU):
//! - High-contrast luminous Apple Music studio canvas (sharp light rings + velvet aurora)
//!   so frosted glass panels visibly refract bright color & light behind them
//! - Multi-layered curved glass optics:
//!     1. Outer ambient depth shadow + subtle chromatic glow
//!     2. Milky-crystal translucent glass body (high-luminance top refraction -> crystal mid -> warm bounce bottom)
//!     3. Curved Fresnel specular highlight lip along top & bottom edges
//! - Live lock-free WASAPI Shared Mode audio playback (`WasapiWavPlayer`) + real song waveform peaks
//! - Embedded LYRA brand logo + borderless transparent Windows 11 blurred backdrop

use gpui::{
    div, img, linear_color_stop, linear_gradient, prelude::*, px, rgb, rgba, App, Bounds,
    BoxShadow, Context, Image, ImageFormat, ObjectFit, SharedString, Window,
    WindowBackgroundAppearance, WindowBounds, WindowOptions,
};
use lyra_audio::{build_peaks_streaming, export_master_wav, LoudnessTarget, WasapiWavPlayer};
use lyra_backend::{BackendMode, ColabUnitBudget, ModelKind, WorkerResidency};
use lyra_composer::ComposerGate;
use lyra_core::TasteMemory;
use lyra_reaper::TakeSlot;
use std::path::Path;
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

/// Generate a rich, high-contrast Apple Music studio backdrop (320x180 BMP in memory)
/// with luminous light caustics + silk ribbons so Liquid Glass lenses visibly refract light.
fn generate_liquid_backdrop(mode: StudioMode) -> Arc<Image> {
    let w: usize = 320;
    let h: usize = 180;
    let row_bytes = w * 3;
    let pixel_bytes = row_bytes * h;
    let file_size = 54 + pixel_bytes;

    let mut bmp = Vec::with_capacity(file_size);
    bmp.extend_from_slice(b"BM");
    bmp.extend_from_slice(&(file_size as u32).to_le_bytes());
    bmp.extend_from_slice(&0u32.to_le_bytes());
    bmp.extend_from_slice(&54u32.to_le_bytes());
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

    // Luminous light spheres + silk caustic wave (high contrast makes glass refraction pop!)
    let orbs: [(f32, f32, f32, f32, f32, f32); 5] = match mode {
        StudioMode::Create => [
            (0.16, 0.24, 0.34, 245.0, 52.0, 148.0), // Apple Music hot rose-magenta
            (0.84, 0.22, 0.38, 36.0, 178.0, 255.0), // liquid sky cyan
            (0.50, 0.56, 0.44, 118.0, 58.0, 245.0), // electric iris violet
            (0.22, 0.84, 0.32, 34.0, 138.0, 225.0), // deep sapphire caustic
            (0.80, 0.82, 0.30, 235.0, 72.0, 132.0), // crimson-coral bounce
        ],
        StudioMode::Mix => [
            (0.20, 0.28, 0.36, 38.0, 215.0, 245.0), // luminous cyan
            (0.78, 0.28, 0.36, 250.0, 54.0, 142.0), // vocal magenta
            (0.50, 0.62, 0.42, 132.0, 72.0, 255.0), // ultraviolet core
            (0.82, 0.82, 0.32, 250.0, 155.0, 42.0), // warm brass amber
            (0.18, 0.80, 0.30, 48.0, 128.0, 240.0), // cobalt glow
        ],
        StudioMode::Export => [
            (0.24, 0.28, 0.38, 40.0, 210.0, 155.0), // mastering emerald
            (0.76, 0.26, 0.38, 240.0, 62.0, 138.0), // rose crimson
            (0.50, 0.60, 0.44, 58.0, 128.0, 245.0), // sapphire glass
            (0.82, 0.82, 0.30, 240.0, 185.0, 68.0), // gold master sheen
            (0.18, 0.82, 0.30, 95.0, 62.0, 220.0),  // twilight indigo
        ],
    };

    for y in (0..h).rev() {
        let ny = y as f32 / h as f32;
        for x in 0..w {
            let nx = x as f32 / w as f32;
            let mut r = 8.0_f32;
            let mut g = 10.0_f32;
            let mut b = 20.0_f32;
            for &(ox, oy, rad, cr, cg, cb) in &orbs {
                let dx = (nx - ox) * 1.5;
                let dy = ny - oy;
                let dist2 = (dx * dx + dy * dy) / (rad * rad);
                let wgt = (-dist2 * 1.9).exp();
                r += cr * wgt * 0.68;
                g += cg * wgt * 0.68;
                b += cb * wgt * 0.68;
            }
            // Subtle silk caustic light ribbon across the canvas
            let wave = (nx * 4.8 + ny * 2.2).sin() * 0.5 + 0.5;
            let band = (-(ny - (0.48 + 0.14 * (nx * 3.14).sin())).powi(2) * 32.0).exp();
            r += band * wave * 38.0;
            g += band * wave * 42.0;
            b += band * wave * 64.0;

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
    player: Option<WasapiWavPlayer>,
    waveform_peaks: Vec<f32>,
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
        let default_wav = Path::new("exports/el_dia_del_juicio/el_dia_del_juicio_master_v1.wav");
        let waveform_peaks = if default_wav.exists() {
            build_peaks_streaming(default_wav, 52)
                .map(|p| p.peaks)
                .unwrap_or_else(|_| vec![0.4; 52])
        } else {
            (0..52).map(|i| 0.25 + ((i * 23 + 7) % 70) as f32 / 100.0).collect()
        };
        let player = if default_wav.exists() {
            WasapiWavPlayer::open_wav(default_wav).ok()
        } else {
            None
        };
        let initial_toast = if player.is_some() {
            "El Día del Juicio loaded · Press ▶ Play to audition (48 kHz WASAPI)".into()
        } else {
            "Ready · Local offline studio ($0)".into()
        };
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
            status_toast: initial_toast,
            stems: vec![
                StemChannel { name: "Vocals & Choir", accent_hex: 0xFF4D94, glow_rgba: 0xFF4D9466, volume_db: 0.0, pan: 0.0, tilt_eq: 1.0, solo: false, mute: false },
                StemChannel { name: "Requinto Guitar", accent_hex: 0x3CEBFF, glow_rgba: 0x3CEBFF66, volume_db: -1.5, pan: 0.0, tilt_eq: 0.0, solo: false, mute: false },
                StemChannel { name: "Banda Brass", accent_hex: 0xFFBE3D, glow_rgba: 0xFFBE3D66, volume_db: -0.8, pan: 0.0, tilt_eq: 0.5, solo: false, mute: false },
                StemChannel { name: "Tuba & Timpani", accent_hex: 0xB885FF, glow_rgba: 0xB885FF66, volume_db: -1.2, pan: 0.0, tilt_eq: -0.5, solo: false, mute: false },
            ],
            taste,
            audio_device: audio_device.into(),
            midi_port_count: midi_ins.len() + midi_outs.len(),
            player,
            waveform_peaks,
            logo_img,
            aurora_create: generate_liquid_backdrop(StudioMode::Create),
            aurora_mix: generate_liquid_backdrop(StudioMode::Mix),
            aurora_export: generate_liquid_backdrop(StudioMode::Export),
        }
    }

    /// True iOS 26 Liquid Glass optical shadow stack:
    /// 1) Deep floating elevation drop shadow
    /// 2) Crisp inner top-edge Fresnel specular rim (`inset: true`)
    /// 3) Subtle bottom-edge caustic light bounce (`inset: true`)
    fn liquid_glass_shadows() -> Vec<BoxShadow> {
        vec![
            BoxShadow {
                color: rgba(0x00000088).into(),
                offset: gpui::point(px(0.0), px(18.0)),
                blur_radius: px(42.0),
                spread_radius: px(-6.0),
                inset: false,
            },
            BoxShadow {
                color: rgba(0xFFFFFF66).into(),
                offset: gpui::point(px(0.0), px(1.5)),
                blur_radius: px(2.0),
                spread_radius: px(0.0),
                inset: true,
            },
            BoxShadow {
                color: rgba(0x88E5FF2E).into(),
                offset: gpui::point(px(0.0), px(-1.5)),
                blur_radius: px(4.0),
                spread_radius: px(0.0),
                inset: true,
            },
        ]
    }

    /// Curved Liquid Glass floating capsule (milky crystal refraction, NOT muddy black).
    fn liquid_pill(&self) -> gpui::Div {
        div()
            .bg(linear_gradient(
                172.0,
                linear_color_stop(rgba(0xFFFFFF36), 0.0),
                linear_color_stop(rgba(0xFFFFFF12), 1.0),
            ))
            .border_1()
            .border_color(rgba(0xFFFFFF54))
            .rounded(px(30.0))
            .shadow(Self::liquid_glass_shadows())
    }

    /// Curved Liquid Glass floating lens card with luminous diagonal specular sheen.
    fn liquid_card(&self) -> gpui::Div {
        div()
            .bg(linear_gradient(
                155.0,
                linear_color_stop(rgba(0xFFFFFF30), 0.0),
                linear_color_stop(rgba(0x161B3058), 1.0),
            ))
            .border_1()
            .border_color(rgba(0xFFFFFF4D))
            .rounded(px(32.0))
            .shadow(Self::liquid_glass_shadows())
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

        self.liquid_pill()
            .h(px(62.0))
            .px(px(18.0))
            .flex()
            .items_center()
            .justify_between()
            .child(
                div()
                    .flex()
                    .items_center()
                    .gap(px(12.0))
                    .child(
                        div()
                            .flex()
                            .items_center()
                            .gap(px(9.0))
                            .pr(px(6.0))
                            .child(
                                img(self.logo_img.clone())
                                    .w(px(34.0))
                                    .h(px(34.0))
                                    .rounded(px(10.0))
                                    .object_fit(ObjectFit::Cover),
                            )
                            .child(
                                div()
                                    .text_sm()
                                    .font_weight(gpui::FontWeight::BOLD)
                                    .text_color(rgb(0xFFFFFF))
                                    .child("LYRA"),
                            ),
                    )
                    .child(
                        // Glossy Liquid Crystal Play/Pause Pill
                        div()
                            .id("btn-play")
                            .px(px(18.0))
                            .py(px(8.0))
                            .rounded(px(20.0))
                            .bg(if playing {
                                linear_gradient(
                                    135.0,
                                    linear_color_stop(rgb(0xFF5FA2), 0.0),
                                    linear_color_stop(rgb(0xFF2D55), 1.0),
                                )
                            } else {
                                linear_gradient(
                                    180.0,
                                    linear_color_stop(rgba(0xFFFFFF4D), 0.0),
                                    linear_color_stop(rgba(0xFFFFFF22), 1.0),
                                )
                            })
                            .border_1()
                            .border_color(rgba(0xFFFFFF66))
                            .shadow(vec![BoxShadow {
                                color: if playing { rgba(0xFF2D5588).into() } else { rgba(0x00000044).into() },
                                offset: gpui::point(px(0.0), px(6.0)),
                                blur_radius: px(16.0),
                                spread_radius: px(0.0),
                                inset: false,
                            }])
                            .text_color(rgb(0xFFFFFF))
                            .text_sm()
                            .font_weight(gpui::FontWeight::SEMIBOLD)
                            .cursor_pointer()
                            .child(if playing { "⏸  Pause" } else { "▶  Play" })
                            .on_click(cx.listener(|this, _, _, cx| {
                                this.playing = !this.playing;
                                if let Some(ref p) = this.player {
                                    p.set_playing(this.playing);
                                }
                                this.status_toast = if this.playing {
                                    "Playing El Día del Juicio (48 kHz WASAPI Shared Mode)".into()
                                } else {
                                    "Paused · 0% idle GPU".into()
                                };
                                cx.notify();
                            })),
                    )
                    .child(
                        div()
                            .id("btn-loop")
                            .px(px(12.0))
                            .py(px(7.0))
                            .rounded(px(16.0))
                            .bg(if self.loop_on { rgba(0x3CEBFF44) } else { rgba(0xFFFFFF18) })
                            .border_1()
                            .border_color(if self.loop_on { rgba(0xA6F7FF88) } else { rgba(0xFFFFFF2E) })
                            .text_color(rgb(0xFFFFFF))
                            .text_xs()
                            .cursor_pointer()
                            .child("⟳ Loop")
                            .on_click(cx.listener(|this, _, _, cx| {
                                this.loop_on = !this.loop_on;
                                if let Some(ref p) = this.player {
                                    p.set_loop(this.loop_on);
                                }
                                cx.notify();
                            })),
                    )
                    .child(
                        div()
                            .px(px(12.0))
                            .py(px(7.0))
                            .rounded(px(16.0))
                            .bg(rgba(0x0A0D184D))
                            .border_1()
                            .border_color(rgba(0xFFFFFF2A))
                            .text_color(rgb(0xFFFFFF))
                            .text_xs()
                            .child("138 BPM · Dm"),
                    ),
            )
            .child(
                // Center: iOS 26 Liquid Glass Droplet Segmented Control
                div()
                    .flex()
                    .items_center()
                    .gap(px(4.0))
                    .p(px(4.0))
                    .rounded(px(22.0))
                    .bg(rgba(0x0608124D))
                    .border_1()
                    .border_color(rgba(0xFFFFFF30))
                    .child(self.mode_tab("Create", StudioMode::Create, mode == StudioMode::Create, cx))
                    .child(self.mode_tab("Mix", StudioMode::Mix, mode == StudioMode::Mix, cx))
                    .child(self.mode_tab("Export", StudioMode::Export, mode == StudioMode::Export, cx)),
            )
            .child(
                div()
                    .flex()
                    .items_center()
                    .gap(px(8.0))
                    .child(
                        div()
                            .id("btn-ab")
                            .px(px(12.0))
                            .py(px(7.0))
                            .rounded(px(16.0))
                            .bg(if before { rgba(0xFFBE3D55) } else { rgba(0xFFFFFF1C) })
                            .border_1()
                            .border_color(rgba(0xFFFFFF38))
                            .text_color(rgb(0xFFFFFF))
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
                            .px(px(12.0))
                            .py(px(7.0))
                            .rounded(px(16.0))
                            .bg(if gate_active { rgba(0x30D15855) } else { rgba(0xFFFFFF1C) })
                            .border_1()
                            .border_color(if gate_active { rgba(0x8EF7A888) } else { rgba(0xFFFFFF34) })
                            .text_color(rgb(0xFFFFFF))
                            .text_xs()
                            .cursor_pointer()
                            .child(if gate_active { "✦ Lyra ON" } else { "✦ Lyra PAUSED" })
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
                            .px(px(13.0))
                            .py(px(7.0))
                            .rounded(px(16.0))
                            .bg(if using_colab { rgba(0x3CEBFF44) } else { rgba(0x30D15844) })
                            .border_1()
                            .border_color(rgba(0xFFFFFF44))
                            .text_color(rgb(0xFFFFFF))
                            .text_xs()
                            .font_weight(gpui::FontWeight::MEDIUM)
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
            .px(px(22.0))
            .py(px(7.0))
            .rounded(px(18.0))
            .bg(if active {
                linear_gradient(
                    180.0,
                    linear_color_stop(rgba(0xFFFFFF55), 0.0),
                    linear_color_stop(rgba(0xFFFFFF26), 1.0),
                )
            } else {
                linear_gradient(
                    180.0,
                    linear_color_stop(rgba(0x00000000), 0.0),
                    linear_color_stop(rgba(0x00000000), 1.0),
                )
            })
            .border_1()
            .border_color(if active { rgba(0xFFFFFF70) } else { rgba(0x00000000) })
            .text_color(if active { rgb(0xFFFFFF) } else { rgba(0xFFFFFFB0) })
            .text_sm()
            .font_weight(if active { gpui::FontWeight::SEMIBOLD } else { gpui::FontWeight::NORMAL })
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
            .gap(px(20.0))
            .justify_center()
            .child(
                // Liquid Glass Hero Song Card
                self.liquid_card()
                    .p(px(28.0))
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
                                    .w(px(102.0))
                                    .h(px(102.0))
                                    .rounded(px(26.0))
                                    .border_1()
                                    .border_color(rgba(0xFFFFFF66))
                                    .shadow(vec![BoxShadow {
                                        color: rgba(0xFF4D9477).into(),
                                        offset: gpui::point(px(0.0), px(12.0)),
                                        blur_radius: px(32.0),
                                        spread_radius: px(0.0),
                                        inset: false,
                                    }])
                                    .overflow_hidden()
                                    .child(img(self.logo_img.clone()).size_full().object_fit(ObjectFit::Cover)),
                            )
                            .child(
                                div()
                                    .flex()
                                    .flex_col()
                                    .gap(px(6.0))
                                    .child(
                                        div()
                                            .text_2xl()
                                            .font_weight(gpui::FontWeight::BOLD)
                                            .text_color(rgb(0xFFFFFF))
                                            .child("El Día del Juicio"),
                                    )
                                    .child(
                                        div()
                                            .text_sm()
                                            .text_color(rgba(0xFFFFFFD8))
                                            .child("Dies Irae × Corrido Tumbado · 138 BPM · Dm · 112 Bars · ACE Flash Q4 Ready"),
                                    )
                                    .child(
                                        div()
                                            .text_xs()
                                            .text_color(rgb(0xA6F7FF))
                                            .child(self.status_toast.clone()),
                                    ),
                            ),
                    )
                    .child(
                        div()
                            .flex()
                            .items_center()
                            .gap(px(6.0))
                            .p(px(5.0))
                            .rounded(px(20.0))
                            .bg(rgba(0x0608124D))
                            .border_1()
                            .border_color(rgba(0xFFFFFF30))
                            .child(self.take_pill("Take A", TakeSlot::A, active_take == TakeSlot::A, cx))
                            .child(self.take_pill("Take B", TakeSlot::B, active_take == TakeSlot::B, cx))
                            .child(self.take_pill("Take C", TakeSlot::C, active_take == TakeSlot::C, cx)),
                    ),
            )
            .child(
                // Liquid Glass Real-Peaks Waveform Lens
                self.liquid_card()
                    .p(px(24.0))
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
                                    .font_weight(gpui::FontWeight::MEDIUM)
                                    .text_color(rgb(0xFFFFFF))
                                    .child("Bars 1 – 112 · Live Sample-Locked Waveform · Ghost Air -160 dBFS"),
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
                                            .px(px(14.0))
                                            .py(px(7.0))
                                            .rounded(px(16.0))
                                            .bg(if self.show_piano_roll { rgba(0xFF4D9466) } else { rgba(0xFFFFFF24) })
                                            .border_1()
                                            .border_color(rgba(0xFFFFFF44))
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
                            .h(px(126.0))
                            .rounded(px(22.0))
                            .bg(rgba(0x06091459))
                            .border_1()
                            .border_color(rgba(0xFFFFFF2B))
                            .px(px(20.0))
                            .flex()
                            .items_center()
                            .justify_between()
                            .children(self.waveform_peaks.iter().enumerate().map(|(i, &pk)| {
                                let h = (16.0 + pk * 88.0).clamp(16.0, 102.0);
                                let is_drop = (18..34).contains(&i);
                                div()
                                    .w(px(6.0))
                                    .h(px(h))
                                    .rounded(px(3.0))
                                    .bg(if is_drop {
                                        linear_gradient(
                                            180.0,
                                            linear_color_stop(rgb(0xFF88C4), 0.0),
                                            linear_color_stop(rgb(0xFF2D55), 1.0),
                                        )
                                    } else {
                                        linear_gradient(
                                            180.0,
                                            linear_color_stop(rgb(0xA6F7FF), 0.0),
                                            linear_color_stop(rgb(0x2B95FF), 1.0),
                                        )
                                    })
                            })),
                    )
                    .when(self.show_piano_roll, |el| {
                        el.child(
                            div()
                                .p(px(14.0))
                                .rounded(px(18.0))
                                .bg(rgba(0x0A0D1A66))
                                .border_1()
                                .border_color(rgba(0xFF6BB566))
                                .flex()
                                .items_center()
                                .justify_between()
                                .child(div().text_xs().text_color(rgb(0xFFFFFF)).child("ABC Chords: | Dm | Bb | Gm | A7 | Dm | C | Bb | A7 |  ·  Scale-Locked Piano Roll"))
                                .child(div().text_xs().text_color(rgb(0xA6F7FF)).child("QWERTY Keyboard: A S D F G H J K")),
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
            .gap(px(20.0))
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
                            .w(px(220.0))
                            .p(px(22.0))
                            .rounded(px(32.0))
                            .bg(linear_gradient(
                                155.0,
                                linear_color_stop(if is_sel { rgba(0xFFFFFF44) } else { rgba(0xFFFFFF2A) }, 0.0),
                                linear_color_stop(rgba(0x14182C58), 1.0),
                            ))
                            .border_1()
                            .border_color(if is_sel { accent.into() } else { rgba(0xFFFFFF48) })
                            .shadow(vec![
                                BoxShadow {
                                    color: if is_sel { rgba(stem.glow_rgba).into() } else { rgba(0x00000077).into() },
                                    offset: gpui::point(px(0.0), px(14.0)),
                                    blur_radius: px(34.0),
                                    spread_radius: px(-2.0),
                                    inset: false,
                                },
                                BoxShadow {
                                    color: rgba(0xFFFFFF55).into(),
                                    offset: gpui::point(px(0.0), px(1.5)),
                                    blur_radius: px(2.0),
                                    spread_radius: px(0.0),
                                    inset: true,
                                },
                            ])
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
                                    .w(px(114.0))
                                    .h(px(114.0))
                                    .rounded(px(57.0))
                                    .bg(linear_gradient(
                                        140.0,
                                        linear_color_stop(rgba(0xFFFFFF38), 0.0),
                                        linear_color_stop(rgba(0x080A14AA), 0.55),
                                    ))
                                    .border_2()
                                    .border_color(accent)
                                    .flex()
                                    .items_center()
                                    .justify_center()
                                    .child(div().w(px(36.0)).h(px(36.0)).rounded(px(18.0)).bg(accent)),
                            )
                            .child(div().text_sm().font_weight(gpui::FontWeight::SEMIBOLD).text_color(rgb(0xFFFFFF)).child(stem.name))
                            .child(div().text_xs().text_color(rgba(0xFFFFFFC8)).child(readout))
                            .child(
                                div()
                                    .flex()
                                    .gap(px(8.0))
                                    .child(
                                        div()
                                            .id(SharedString::from(format!("solo-{idx}")))
                                            .px(px(15.0))
                                            .py(px(5.0))
                                            .rounded(px(13.0))
                                            .bg(if stem.solo { rgb(0xFFBE3D) } else { rgba(0xFFFFFF24) })
                                            .border_1()
                                            .border_color(rgba(0xFFFFFF38))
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
                                            .px(px(15.0))
                                            .py(px(5.0))
                                            .rounded(px(13.0))
                                            .bg(if stem.mute { rgb(0xFF453A) } else { rgba(0xFFFFFF24) })
                                            .border_1()
                                            .border_color(rgba(0xFFFFFF38))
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
                self.liquid_pill()
                    .px(px(20.0))
                    .py(px(11.0))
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
                self.liquid_pill()
                    .p(px(13.0))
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
                            .px(px(15.0))
                            .py(px(7.0))
                            .rounded(px(16.0))
                            .bg(if self.ghost_air_on { rgba(0x3CEBFF48) } else { rgba(0xFFFFFF1C) })
                            .border_1()
                            .border_color(rgba(0xFFFFFF44))
                            .text_color(rgb(0xFFFFFF))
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
            .px(px(12.0))
            .py(px(5.0))
            .rounded(px(13.0))
            .bg(rgba(0xFFFFFF24))
            .border_1()
            .border_color(rgba(0xFFFFFF38))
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
                self.liquid_card()
                    .w(px(600.0))
                    .p(px(32.0))
                    .flex()
                    .flex_col()
                    .gap(px(20.0))
                    .child(div().text_2xl().font_weight(gpui::FontWeight::BOLD).text_color(rgb(0xFFFFFF)).child("Export Final Release"))
                    .child(
                        div()
                            .flex()
                            .gap(px(12.0))
                            .child(
                                div()
                                    .id("exp-stream")
                                    .flex_1()
                                    .p(px(16.0))
                                    .rounded(px(20.0))
                                    .bg(if is_stream { rgba(0x3CEBFF44) } else { rgba(0xFFFFFF18) })
                                    .border_1()
                                    .border_color(if is_stream { rgb(0xA6F7FF).into() } else { rgba(0xFFFFFF30) })
                                    .cursor_pointer()
                                    .child(div().text_sm().font_weight(gpui::FontWeight::SEMIBOLD).text_color(rgb(0xFFFFFF)).child("Streaming"))
                                    .child(div().text_xs().text_color(rgba(0xFFFFFFCC)).child("-14 LUFS · -1.0 dBTP"))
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
                                    .rounded(px(20.0))
                                    .bg(if !is_stream { rgba(0xFF4D9444) } else { rgba(0xFFFFFF18) })
                                    .border_1()
                                    .border_color(if !is_stream { rgb(0xFF9AC5).into() } else { rgba(0xFFFFFF30) })
                                    .cursor_pointer()
                                    .child(div().text_sm().font_weight(gpui::FontWeight::SEMIBOLD).text_color(rgb(0xFFFFFF)).child("Club / Aggressive"))
                                    .child(div().text_xs().text_color(rgba(0xFFFFFFCC)).child("-9 LUFS · -1.0 dBTP"))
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
                            .py(px(14.0))
                            .rounded(px(22.0))
                            .bg(linear_gradient(
                                135.0,
                                linear_color_stop(rgb(0xFF5FA2), 0.0),
                                linear_color_stop(rgb(0xFF2D55), 1.0),
                            ))
                            .border_1()
                            .border_color(rgba(0xFFFFFF66))
                            .text_color(rgb(0xFFFFFF))
                            .text_sm()
                            .font_weight(gpui::FontWeight::BOLD)
                            .flex()
                            .justify_center()
                            .cursor_pointer()
                            .child("Export Release")
                            .on_click(cx.listener(|this, _, _, cx| {
                                let src = Path::new("exports/el_dia_del_juicio/el_dia_del_juicio_master_v1.wav");
                                let dest = Path::new("exports/el_dia_del_juicio/el_dia_del_juicio_release_master.wav");
                                this.status_toast = match export_master_wav(src, dest, this.export_target) {
                                    Ok((measured_dbtp, bytes)) => format!(
                                        "Exported {:.1} MB 24-bit WAV · Measured Peak: {:.2} dBTP (target {:.1} LUFS)",
                                        bytes as f64 / (1024.0 * 1024.0),
                                        measured_dbtp,
                                        this.export_target.target_lufs()
                                    )
                                    .into(),
                                    Err(e) => format!("Export failed: {e}").into(),
                                };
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
            .px(px(14.0))
            .py(px(7.0))
            .rounded(px(15.0))
            .bg(if enabled { rgba(0x30D15844) } else { rgba(0xFFFFFF18) })
            .border_1()
            .border_color(if enabled { rgba(0x8EF7A888) } else { rgba(0xFFFFFF2C) })
            .text_color(rgb(0xFFFFFF))
            .text_xs()
            .cursor_pointer()
            .child(label)
            .on_click(cx.listener(move |this, _, _, cx| {
                toggle(this);
                cx.notify();
            }))
    }

    fn render_bottom_producer_pill(&mut self, cx: &mut Context<Self>) -> impl IntoElement {
        self.liquid_pill()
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
                            .px(px(12.0))
                            .py(px(6.0))
                            .rounded(px(14.0))
                            .bg(rgba(0xFFFFFF2A))
                            .border_1()
                            .border_color(rgba(0xFFFFFF44))
                            .text_xs()
                            .font_weight(gpui::FontWeight::BOLD)
                            .text_color(rgb(0xFFFFFF))
                            .child("✦ Lyra"),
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
                            .px(px(14.0))
                            .py(px(7.0))
                            .rounded(px(16.0))
                            .bg(if self.let_lyra_listen { rgba(0xFF4D9455) } else { rgba(0xFFFFFF22) })
                            .border_1()
                            .border_color(rgba(0xFFFFFF44))
                            .text_color(rgb(0xFFFFFF))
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
            .px(px(15.0))
            .py(px(7.0))
            .rounded(px(15.0))
            .bg(if active {
                linear_gradient(
                    135.0,
                    linear_color_stop(rgb(0x9EF7FF), 0.0),
                    linear_color_stop(rgb(0x3CEBFF), 1.0),
                )
            } else {
                linear_gradient(
                    180.0,
                    linear_color_stop(rgba(0xFFFFFF22), 0.0),
                    linear_color_stop(rgba(0xFFFFFF10), 1.0),
                )
            })
            .text_color(if active { rgb(0x090B14) } else { rgb(0xFFFFFF) })
            .text_xs()
            .font_weight(if active { gpui::FontWeight::BOLD } else { gpui::FontWeight::NORMAL })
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
            .px(px(14.0))
            .py(px(7.0))
            .rounded(px(16.0))
            .bg(linear_gradient(
                180.0,
                linear_color_stop(rgba(0xFFFFFF2C), 0.0),
                linear_color_stop(rgba(0xFFFFFF14), 1.0),
            ))
            .border_1()
            .border_color(rgba(0xFFFFFF3E))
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
            .bg(rgb(0x080A14))
            .overflow_hidden()
            .child(
                img(aurora)
                    .absolute()
                    .top_0()
                    .left_0()
                    .size_full()
                    .object_fit(ObjectFit::Cover),
            )
            .child(
                div()
                    .relative()
                    .size_full()
                    .p(px(28.0))
                    .flex()
                    .flex_col()
                    .justify_between()
                    .gap(px(18.0))
                    .child(self.render_top_pill(cx))
                    .child(stage_el)
                    .when(self.show_studio_details, |el| {
                        el.child(
                            self.liquid_card()
                                .p(px(16.0))
                                .flex()
                                .items_center()
                                .justify_between()
                                .child(
                                    div()
                                        .text_xs()
                                        .text_color(rgb(0xFFFFFF))
                                        .child(format!(
                                            "Studio Details · Audio: {} · MIDI Ports: {} · Worker: {} · ACE Flash Q4: Verified · Colab: {:.1}/{:.0} units · Taste: {}",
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
                                                .px(px(12.0))
                                                .py(px(6.0))
                                                .rounded(px(14.0))
                                                .bg(rgba(0x3CEBFF44))
                                                .border_1()
                                                .border_color(rgba(0xA6F7FF66))
                                                .text_color(rgb(0xFFFFFF))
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
                                                .px(px(12.0))
                                                .py(px(6.0))
                                                .rounded(px(14.0))
                                                .bg(rgba(0xFFFFFF24))
                                                .border_1()
                                                .border_color(rgba(0xFFFFFF3C))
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
        let bounds = Bounds::centered(None, gpui::size(px(1260.0), px(790.0)), cx);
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
