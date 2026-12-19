//! Google Material Design 3 (M3) Dark Studio Token System & GPUI Component Kit.
//!
//! Enforces Material 3 UX principles natively in GPUI 0.3:
//! - Tonal surface elevation ladder (no harsh pure-black / neon clutter)
//! - Clear typographic & semantic status hierarchy (Primary, Success, Warning, Error)
//! - Generous 8dp spacing rhythm and rounded tonal cards (`rounded_xl`).

use gpui::{Div, SharedString, div, prelude::*, px, rgb};
use lyra_backend::v8_bridge::V8SectionArc;

// M3 Dark Tonal Surfaces
pub const M3_BG: u32 = 0x0D0F14;
pub const M3_SURFACE: u32 = 0x12151C;
pub const M3_SURFACE_1: u32 = 0x181C25;
pub const M3_SURFACE_2: u32 = 0x1F2430;
pub const M3_SURFACE_3: u32 = 0x282E3D;
pub const M3_OUTLINE: u32 = 0x3A4154;
pub const M3_OUTLINE_SOFT: u32 = 0x262C3A;

// M3 Semantic Accents
pub const M3_PRIMARY: u32 = 0xA8C7FA;
pub const M3_ON_PRIMARY: u32 = 0x062E6F;
pub const M3_PRIMARY_CONTAINER: u32 = 0x1B3A6B;
pub const M3_SUCCESS: u32 = 0x7DD9A0;
pub const M3_WARNING: u32 = 0xFCD34D;
pub const M3_ERROR: u32 = 0xF2B8B5;
pub const M3_TEXT: u32 = 0xE6E9F2;
pub const M3_TEXT_MUTED: u32 = 0x9AA3B8;

pub fn m3_headline() -> Div {
    m3_body()
        .text_size(px(24.))
        .font_weight(gpui::FontWeight::MEDIUM)
}
pub fn m3_title() -> Div {
    m3_body()
        .text_size(px(16.))
        .font_weight(gpui::FontWeight::SEMIBOLD)
}
pub fn m3_body() -> Div {
    div().text_size(px(14.)).text_color(rgb(M3_TEXT))
}
pub fn m3_caption() -> Div {
    div().text_size(px(12.)).text_color(rgb(M3_TEXT_MUTED))
}

pub fn m3_button(accent: Option<u32>) -> Div {
    let (bg, fg, border) = match accent {
        Some(M3_PRIMARY) => (M3_PRIMARY, M3_ON_PRIMARY, M3_PRIMARY),
        Some(color) => (color, M3_BG, color),
        None => (M3_SURFACE_2, M3_TEXT, M3_OUTLINE),
    };
    div()
        .flex()
        .items_center()
        .justify_center()
        .flex_shrink_0()
        .h(px(34.))
        .px_3()
        .rounded_full()
        .cursor_pointer()
        .border_1()
        .border_color(rgb(border))
        .bg(rgb(bg))
        .text_color(rgb(fg))
        .text_size(px(13.))
        .font_weight(gpui::FontWeight::MEDIUM)
        .hover(move |s| {
            if accent.is_some() {
                s.bg(rgb(0xD3E3FD)).border_color(rgb(0xD3E3FD))
            } else {
                s.bg(rgb(M3_SURFACE_3)).border_color(rgb(M3_PRIMARY))
            }
        })
}

/// Elevated Material 3 tonal card container.
pub fn m3_card() -> Div {
    div()
        .flex()
        .flex_col()
        .gap_3()
        .rounded_xl()
        .bg(rgb(M3_SURFACE_1))
        .border_1()
        .border_color(rgb(M3_OUTLINE_SOFT))
        .p_5()
}

/// Material 3 Assist/Status Pill Chip.
pub fn m3_chip(text: impl Into<SharedString>, fg: u32, border: u32) -> Div {
    div()
        .px_3()
        .py_1()
        .rounded_full()
        .bg(rgb(M3_SURFACE_2))
        .border_1()
        .border_color(rgb(border))
        .text_size(px(12.))
        .text_color(rgb(fg))
        .child(text.into())
}

/// Material 3 Horizontal Progress Meter for a single 6-Axis Hit Verifier score (0..100).
pub fn m3_axis_meter(name: &str, score: f64) -> Div {
    let clamped = score.clamp(0.0, 100.0) as f32;
    let bar_color = if clamped >= 80.0 {
        M3_SUCCESS
    } else if clamped >= 60.0 {
        M3_WARNING
    } else {
        M3_ERROR
    };
    div()
        .flex()
        .items_center()
        .gap_3()
        .child(
            div()
                .w(px(150.))
                .truncate()
                .text_size(px(12.))
                .text_color(rgb(M3_TEXT_MUTED))
                .child(name.to_string()),
        )
        .child(
            div()
                .flex_1()
                .h(px(10.))
                .rounded_full()
                .bg(rgb(M3_SURFACE_3))
                .overflow_hidden()
                .child(
                    div()
                        .w(gpui::relative(clamped / 100.))
                        .h(px(10.))
                        .rounded_full()
                        .bg(rgb(bar_color)),
                ),
        )
        .child(
            div()
                .w(px(32.))
                .text_right()
                .text_size(px(12.))
                .text_color(rgb(M3_TEXT))
                .child(format!("{clamped:.0}")),
        )
}

/// Material 3 Section Macro-Dynamic Arc bar chart.
pub fn m3_section_arc_bars(sections: &[V8SectionArc]) -> Div {
    let mut row = div().flex().items_end().gap_2().h(px(122.)).pt_2();
    for s in sections {
        let norm = ((s.target_gain_db + 6.0) / 10.0).clamp(0.15, 1.0) as f32;
        let h_px = (norm * 68.0).max(12.0);
        let bar_col = if s.target_gain_db > 0.5 {
            M3_PRIMARY
        } else if s.target_gain_db < -2.5 {
            M3_OUTLINE
        } else {
            M3_PRIMARY_CONTAINER
        };
        row = row.child(
            div()
                .flex_1()
                .min_w(px(68.))
                .flex()
                .flex_col()
                .items_center()
                .justify_end()
                .gap_1()
                .child(div().w_full().h(px(h_px)).rounded_md().bg(rgb(bar_col)))
                .child(
                    div()
                        .text_size(px(10.))
                        .text_color(rgb(M3_TEXT_MUTED))
                        .truncate()
                        .max_w_full()
                        .child(s.label.clone()),
                )
                .child(m3_caption().child(format!("{:+.1}", s.target_gain_db))),
        );
    }
    row
}
