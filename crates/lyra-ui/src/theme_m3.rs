//! Native workstation surfaces and compact GPUI controls.
use gpui::{Div, SharedString, div, prelude::*, px, rgb};

pub const LCD: u32 = 0x080B10;
pub const HEADER: u32 = 0x171C26;
pub const COLORS: [u32; 7] = [
    M3_PRIMARY, 0x4785FF, 0xA78BFA, 0x34D399, 0xFB83AA, 0xFBBF24, 0x90B4CD,
];
pub const STEPS: [u32; 4] = [0x2DD4BF, 0x3B82F6, 0x6366F1, 0xA855F7];
pub const M3_BG: u32 = 0x0D1017;
pub const M3_SURFACE_1: u32 = 0x121721;
pub const M3_SURFACE_2: u32 = 0x181E29;
pub const M3_SURFACE_3: u32 = 0x263142;
pub const M3_OUTLINE: u32 = 0x2A3342;
pub const M3_OUTLINE_SOFT: u32 = M3_OUTLINE;

pub const M3_PRIMARY: u32 = 0x22D3EE;
pub const M3_ON_PRIMARY: u32 = 0x07232D;
pub const M3_PRIMARY_CONTAINER: u32 = 0x1B3A6B;
pub const M3_SUCCESS: u32 = 0x34D399;
pub const M3_WARNING: u32 = 0xFBBF24;
pub const M3_ERROR: u32 = 0xF87171;
pub const M3_TEXT: u32 = 0xE6E9F2;
pub const M3_TEXT_MUTED: u32 = 0x9AA3B8;

pub fn graphite() -> gpui::Background {
    gpui::linear_gradient(
        180.,
        gpui::linear_color_stop(rgb(0x222A37), 0.),
        gpui::linear_color_stop(rgb(HEADER), 1.),
    )
}

pub fn glow(color: u32, opacity: u32, radius: f32) -> gpui::BoxShadow {
    gpui::BoxShadow::new(px(0.), px(0.), gpui::rgba((color << 8) | opacity).into())
        .blur_radius(px(radius))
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

pub const SELECTED: u32 = M3_SURFACE_3;

pub fn m3_button(accent: Option<u32>) -> Div {
    let (bg, fg, border) = match accent {
        Some(SELECTED) => (SELECTED, 0xFFFFFF, M3_OUTLINE),
        Some(M3_PRIMARY) => (M3_PRIMARY, M3_ON_PRIMARY, M3_PRIMARY),
        Some(color) => (color, M3_BG, color),
        None => (M3_SURFACE_2, M3_TEXT, M3_OUTLINE),
    };
    div()
        .flex()
        .items_center()
        .justify_center()
        .flex_shrink_0()
        .h(px(26.))
        .px_2()
        .rounded(px(6.))
        .whitespace_nowrap()
        .cursor_pointer()
        .border_1()
        .border_color(rgb(border))
        .bg(rgb(bg))
        .text_color(rgb(fg))
        .text_size(px(12.))
        .font_weight(gpui::FontWeight::MEDIUM)
        .when(accent == Some(SELECTED), |d| {
            d.relative().child(
                div()
                    .absolute()
                    .bottom_0()
                    .left_2()
                    .right_2()
                    .h(px(2.))
                    .rounded_full()
                    .bg(rgb(M3_PRIMARY)),
            )
        })
        .hover(move |s| {
            if accent.is_some() && accent != Some(SELECTED) {
                s.bg(rgb(0xD3E3FD)).border_color(rgb(0xD3E3FD))
            } else {
                s.bg(rgb(M3_SURFACE_3)).border_color(rgb(0x43536A))
            }
        })
}

pub fn m3_chip(text: impl Into<SharedString>, fg: u32, border: u32) -> Div {
    div()
        .px_2()
        .py_1()
        .rounded_md()
        .bg(rgb(M3_SURFACE_2))
        .border_1()
        .border_color(rgb(border))
        .text_size(px(12.))
        .text_color(rgb(fg))
        .child(text.into())
}
