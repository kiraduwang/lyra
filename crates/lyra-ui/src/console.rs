//! Native channel strips and the studio drawer.
use super::*;
use gpui::{Div, canvas, fill, point, size};
use std::{cell::Cell, rc::Rc};

#[derive(Clone, Copy, PartialEq, Eq)]
pub(super) enum Drawer {
    Ai,
    Mixer,
    Study,
    Export,
}

impl Drawer {
    pub(super) fn studio(self) -> bool {
        matches!(self, Self::Ai | Self::Study)
    }
}

pub(super) fn role(name: &str) -> (u32, &'static str) {
    match name {
        s if s.eq_ignore_ascii_case("vocals") => (COLORS[0], "Lead melody & phrasing"),
        s if s.eq_ignore_ascii_case("guitar") => (COLORS[1], "Chords & rhythmic drive"),
        s if s.eq_ignore_ascii_case("bass") => (COLORS[2], "Low-end anchor (<130 Hz mono)"),
        s if s.eq_ignore_ascii_case("drums") => (COLORS[3], "Pocket & transient punch"),
        s if s.eq_ignore_ascii_case("piano") => (COLORS[4], "Harmonic body & voicings"),
        s if s.eq_ignore_ascii_case("other") => (COLORS[5], "Synths, brass & texture"),
        s if s.eq_ignore_ascii_case("reference") => {
            (COLORS[6], "Original mix · click Decode to split")
        }
        _ => (COLORS[6], "Solo to hear this part alone"),
    }
}

fn spectral_graph(tilt: Option<[f32; 3]>) -> Div {
    col()
        .h(px(56.))
        .gap_0()
        .flex_shrink_0()
        .rounded_md()
        .bg(rgb(LCD))
        .border_1()
        .border_color(rgb(M3_OUTLINE))
        .child(
            canvas(
                |_, _, _| (),
                move |b, _, w, _| {
                    let x = f32::from(b.origin.x);
                    let y = f32::from(b.origin.y);
                    let width = f32::from(b.size.width);
                    let h = f32::from(b.size.height);
                    let at = |u: f32, v: f32| point(px(x + width * u), px(y + h * v));
                    for v in [0.25, 0.5, 0.75] {
                        w.paint_quad(fill(
                            Bounds::new(at(0., v), size(px(width), px(1.))),
                            rgba(0x869cc62a),
                        ));
                    }
                    // The decoder reports normalized band energies. Equal energy sits at center.
                    let levels = tilt.unwrap_or([1. / 3.; 3]).map(|v| {
                        let v = v.clamp(0., 1.);
                        0.9 - 1.6 * v / (1. + v)
                    });
                    let mut path = gpui::PathBuilder::stroke(px(1.8));
                    path.move_to(at(0., levels[0]));
                    path.line_to(at(1. / 6., levels[0]));
                    for i in 0..2 {
                        let mid = (i + 1) as f32 / 3.;
                        path.cubic_bezier_to(
                            at(mid + 1. / 6., levels[i + 1]),
                            at(mid, levels[i]),
                            at(mid, levels[i + 1]),
                        );
                    }
                    path.line_to(at(1., levels[2]));
                    if let Ok(path) = path.build() {
                        w.paint_path(path, rgb(if tilt.is_some() { ICE } else { DIM }));
                    }
                },
            )
            .w_full()
            .flex_1(),
        )
        .child(row().gap_0().children(["LOW", "MID", "HIGH"].map(|s| {
            m3_caption()
                .text_size(px(10.))
                .text_center()
                .flex_1()
                .child(s)
        })))
}

const HEIGHT: f32 = 120.;
fn fader_db(y: f32) -> f32 {
    6. - 66. * (y / HEIGHT).clamp(0., 1.)
}
fn fader_y(db: f32) -> f32 {
    HEIGHT * (6. - db) / 66.
}

fn meter(levels: [f32; 2]) -> impl IntoElement {
    canvas(
        |_, _, _| (),
        move |bounds, _, window, _| {
            for (index, peak) in levels.into_iter().enumerate() {
                let db = 20. * peak.max(0.001).log10();
                for step in 0..24 {
                    let threshold = -60. + step as f32 * 2.5;
                    let color = if db <= threshold {
                        0x24303A
                    } else if threshold >= -3. {
                        M3_ERROR
                    } else if threshold >= -10. {
                        M3_WARNING
                    } else {
                        M3_SUCCESS
                    };
                    let origin =
                        bounds.origin + point(px(index as f32 * 12.), px((23 - step) as f32 * 5.));
                    window.paint_quad(fill(Bounds::new(origin, size(px(9.), px(4.))), rgb(color)));
                }
            }
        },
    )
    .w(px(21.))
    .h(px(HEIGHT))
}

impl LyraStudio {
    pub(super) fn track_name(&self, i: usize) -> &str {
        if self.stems.len() == 1 && self.decoded.is_none() && self.drawer.studio() {
            "Reference"
        } else {
            &self.stems[i].name
        }
    }
    pub(super) fn track_levels(&self, i: usize, gain: f32) -> [f32; 2] {
        let Some(p) = self
            .player
            .as_ref()
            .filter(|_| self.playing && self.preview.is_none())
        else {
            return [0.; 2];
        };
        let frame = (p.progress() * p.total_frames() as f32) as usize;
        self.visual.stereo[i]
            .get(frame / viz::PEAK_FRAMES)
            .copied()
            .unwrap_or_default()
            .map(|v| v * gain)
    }

    fn fader(&self, i: usize, cx: &Context<Self>) -> Div {
        let top = Rc::new(Cell::new(0_f32));
        let origin = top.clone();
        let mut rail = div()
            .relative()
            .w(px(46.))
            .h(px(HEIGHT))
            .cursor_pointer()
            .child(
                canvas(move |b, _, _| top.set(b.origin.y.into()), |_, _, _, _| {})
                    .absolute()
                    .size_full(),
            )
            .on_mouse_down(
                MouseButton::Left,
                cx.listener(move |s, e: &gpui::MouseDownEvent, _, cx| {
                    s.selected = i;
                    s.stems[i].db = fader_db(f32::from(e.position.y) - origin.get());
                    s.sync();
                    cx.notify();
                }),
            );
        for db in [
            6., 0., -6., -12., -18., -24., -30., -36., -42., -48., -54., -60.,
        ] {
            rail = rail.child(
                div()
                    .absolute()
                    .top(px(fader_y(db)))
                    .left(px(2.))
                    .w(px(42.))
                    .h(px(1.))
                    .bg(rgb(if db == 0. { ICE } else { M3_OUTLINE })),
            );
        }
        rail.child(
            div()
                .absolute()
                .left(px(20.))
                .w(px(6.))
                .h_full()
                .rounded_md()
                .bg(rgb(LCD)),
        )
        .child(
            col()
                .absolute()
                .top(px(fader_y(self.stems[i].db) - 7.))
                .left(px(7.))
                .w(px(32.))
                .h(px(14.))
                .rounded_sm()
                .justify_center()
                .bg(rgb(0x94A6BD))
                .border_t_1()
                .border_color(rgb(0xEDF4FF))
                .shadow_sm()
                .child(div().h(px(2.)).bg(rgb(LCD))),
        )
    }

    fn strip(&self, i: usize, gain: f32, large: bool, cx: &Context<Self>) -> Div {
        let t = &self.stems[i];
        let name = self.track_name(i);
        let (color, hint) = role(name);
        let mut pads = row().justify_center().gap_1();
        for (solo, cap, on, accent) in [
            (false, "Mute", t.mute, M3_WARNING),
            (true, "Solo", t.solo, ICE),
        ] {
            pads = pads.child(
                m3_button(on.then_some(accent))
                    .id(format!("pad-{large}-{i}-{cap}"))
                    .w(px(if large { 74. } else { 48. }))
                    .h(px(if large { 34. } else { 26. }))
                    .font_weight(gpui::FontWeight::BOLD)
                    .child(cap)
                    .on_click(cx.listener(move |s, _, _, cx| {
                        s.toggle_pad(i, solo);
                        cx.notify()
                    })),
            );
        }
        col()
            .flex_shrink_0()
            .gap_1()
            .bg(graphite())
            .border_1()
            .border_color(rgb(if self.selected == i && !large {
                ICE
            } else {
                M3_OUTLINE_SOFT
            }))
            .on_mouse_down(
                MouseButton::Left,
                cx.listener(move |s, _, _, cx| {
                    s.selected = i;
                    cx.notify()
                }),
            )
            .child(div().h(px(4.)).bg(rgb(color)))
            .child(
                m3_title()
                    .px_2()
                    .truncate()
                    .text_color(rgb(color))
                    .child(name.to_owned()),
            )
            .when(large, |d| d.child(m3_caption().px_2().child(hint)))
            .child(
                row()
                    .justify_center()
                    .pt_4()
                    .pb_2()
                    .child(
                        div().relative().h(px(HEIGHT)).w(px(25.)).children(
                            [6., 0., -12., -24., -36., -48., -60.]
                                .into_iter()
                                .map(|db| {
                                    m3_caption()
                                        .absolute()
                                        .top(px(fader_y(db) - 6.))
                                        .text_size(px(10.))
                                        .child(format!("{db:+.0}"))
                                }),
                        ),
                    )
                    .child(self.fader(i, cx))
                    .child(
                        div()
                            .relative()
                            .w(px(21.))
                            .h(px(HEIGHT))
                            .child(meter(self.track_levels(i, gain)))
                            .child(
                                m3_caption()
                                    .absolute()
                                    .top(px(-14.))
                                    .text_size(px(10.))
                                    .child("L   R"),
                            ),
                    ),
            )
            .child(
                row()
                    .justify_center()
                    .gap_1()
                    .child(label(format!("{:+.1} dB", t.db), M3_TEXT).font_family("Consolas"))
                    .child(self.btn(
                        "0 dB",
                        format!("unity-{large}-{i}"),
                        None,
                        cx,
                        move |s, _, _| {
                            s.stems[i].db = 0.;
                            s.sync()
                        },
                    )),
            )
            .child(pads)
            .pb_2()
    }

    pub(super) fn toggle_pad(&mut self, i: usize, solo: bool) {
        self.selected = i;
        let ch = &mut self.stems[i];
        let (pad, other) = if solo {
            (&mut ch.solo, &mut ch.mute)
        } else {
            (&mut ch.mute, &mut ch.solo)
        };
        *pad = !*pad;
        if *pad {
            *other = false
        }
        self.sync()
    }

    pub(super) fn inspector_panel(&self, cx: &Context<Self>) -> impl IntoElement {
        let status = match (self.loop_a, self.loop_b) {
            (Some(_), Some(_)) if self.preview.is_some() => "Paused",
            (Some(_), Some(_)) => "Active",
            (Some(_), None) => "Set B next",
            (None, Some(_)) => "Set A next",
            _ => "Off",
        };
        let study = col()
            .gap_1()
            .p_2()
            .rounded_md()
            .bg(rgb(M3_SURFACE_2))
            .border_1()
            .border_color(rgb(M3_OUTLINE))
            .child(
                row()
                    .justify_between()
                    .child(label("Loop & Study", M3_TEXT).font_weight(gpui::FontWeight::SEMIBOLD))
                    .when(self.player.is_some(), |d| {
                        d.child(m3_caption().child(status))
                    }),
            )
            .when(self.player.is_none(), |d| {
                d.child(m3_caption().child("1. Open · 2. Decode · 3. Create"))
            })
            .when(self.player.is_some(), |d| {
                d.when(self.preview.is_none(), |d| {
                    d.child(self.loop_controls(row().gap_1(), "strip", cx))
                })
                .child(self.speed_button("strip-half", "0.5× Half-Speed", cx))
            });
        col()
            .id("channel-inspector")
            .overflow_y_scroll()
            .flex_shrink_0()
            .h_full()
            .w(px(204.))
            .p_2()
            .bg(rgb(M3_SURFACE_1))
            .border_r_1()
            .border_color(rgb(M3_OUTLINE))
            .child(m3_caption().child("CHANNEL STRIP"))
            .child(spectral_graph(
                self.decoded.as_ref().and_then(|s| s.spectral_tilt),
            ))
            .child(if self.stems.is_empty() {
                col()
                    .p_2()
                    .border_t_4()
                    .border_color(rgb(M3_OUTLINE))
                    .bg(graphite())
                    .child(m3_title().child("Reference"))
                    .child(
                        m3_caption().child(
                            "Open audio to adjust the mix. Decode to study individual parts.",
                        ),
                    )
            } else {
                self.strip(self.selected, gains(&self.stems)[self.selected], true, cx)
            })
            .child(div().flex_1())
            .child(study.flex_shrink_0())
    }

    pub(super) fn study_grid(
        &self,
        study: &V8DecodeSummary,
        passes: Div,
        cx: &Context<Self>,
    ) -> Div {
        let mut tags = row().flex_wrap().child(label("Sound Signature", ICE));
        for tag in &study.prompt_tags {
            tags = tags.child(m3_chip(tag.clone(), M3_TEXT, M3_OUTLINE));
        }
        let mut cards = row().gap_1();
        let mut colors = std::collections::HashMap::new();
        for (i, chord) in study.bar_chords.iter().enumerate() {
            let next = COLORS[colors.len() % COLORS.len()];
            let color = *colors.entry(chord).or_insert(next);
            cards = cards.child(
                col()
                    .flex_shrink_0()
                    .w(px(84.))
                    .gap_0()
                    .px_2()
                    .py_1()
                    .rounded_md()
                    .border_t_2()
                    .border_color(rgb(color))
                    .bg(rgba((color << 8) | 24))
                    .child(m3_caption().child(format!("Bar {}", i + 1)))
                    .child(m3_title().text_color(rgb(color)).child(chord.clone())),
            );
        }
        col()
            .child(self.loop_controls(passes, "study", cx))
            .child(label(
                format!(
                    "Bar-by-bar chords    ·    {:.1} BPM    ·    {}    ·    {}",
                    study.bpm, study.key, study.meter
                ),
                M3_TEXT,
            ))
            .child(div().id("study-chords").overflow_x_scroll().child(cards))
            .child(self.piano_roll(cx))
            .child(tags)
    }

    pub(super) fn drawer_panel(&self, window: &Window, cx: &Context<Self>) -> Div {
        let mut tabs = row()
            .flex_shrink_0()
            .gap_0()
            .p(px(3.))
            .rounded_md()
            .bg(rgb(LCD));
        for (tab, title) in [
            (Drawer::Ai, "AI Studio"),
            (Drawer::Mixer, "Mixer"),
            (Drawer::Study, "Notes & Chords"),
            (Drawer::Export, "Export"),
        ] {
            tabs = tabs.child(self.btn(
                title,
                title,
                (!self.collapsed && self.drawer == tab).then_some(SELECTED),
                cx,
                move |s, w, cx| {
                    s.open_drawer(tab);
                    w.focus(&s.focus, cx);
                },
            ));
        }
        let content = if self.collapsed {
            div()
        } else {
            match self.drawer {
                Drawer::Export => self.export_panel(cx),
                Drawer::Ai => self.v8_workspace(window, cx),
                Drawer::Study => self.decoded.as_ref().map_or_else(
                    || {
                        m3_body()
                            .child("Open audio and click Decode to see chords and study the stems.")
                    },
                    |study| self.study_bar(study, cx),
                ),
                Drawer::Mixer if self.stems.is_empty() => m3_body()
                    .child("Open audio to mix tracks. Decode to get separate channel strips."),
                Drawer::Mixer => {
                    let strips = row().flex_shrink_0().children(
                        gains(&self.stems)
                            .into_iter()
                            .enumerate()
                            .map(|(i, g)| self.strip(i, g, false, cx).w(px(136.))),
                    );
                    div().child(div().id("mix-scroll").overflow_x_scroll().child(strips))
                }
            }
        };
        col()
            .gap_1()
            .flex_shrink_0()
            .bg(rgb(M3_SURFACE_1))
            .border_t_1()
            .border_color(rgb(M3_OUTLINE))
            .child(
                row()
                    .px_4()
                    .py_2()
                    .bg(graphite())
                    .border_b_1()
                    .border_color(rgb(M3_OUTLINE_SOFT))
                    .child(tabs)
                    .child(div().flex_1())
                    .when(!self.collapsed && self.drawer == Drawer::Ai, |d| {
                        d.child(self.ai_header_controls(cx))
                    })
                    .when(
                        !self.collapsed && !self.drawer.studio() && !self.stems.is_empty(),
                        |d| d.child(self.mix_controls(cx)),
                    ),
            )
            .when(!self.collapsed, |panel| {
                panel.child(
                    div()
                        .id(("drawer", self.drawer as usize))
                        .px_4()
                        .py_2()
                        .max_h(px(
                            (f32::from(window.viewport_size().height) * 0.42).min(335.)
                        ))
                        .overflow_y_scroll()
                        .child(content),
                )
            })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn previews_are_confined_to_studio_drawers() {
        assert!(Drawer::Ai.studio());
        assert!(Drawer::Study.studio());
        assert!(!Drawer::Mixer.studio());
        assert!(!Drawer::Export.studio());
    }

    #[test]
    fn fader_is_continuous_and_clamped() {
        assert_eq!(fader_db(-1.), 6.);
        assert_eq!(fader_db(HEIGHT + 1.), -60.);
        for db in [-60., -30., -9.25, 0., 6.] {
            assert!((fader_db(fader_y(db)) - db).abs() < 0.0001);
        }
    }
    #[test]
    fn stereo_peaks_keep_polarity_independent_magnitudes_and_tail() {
        let mut frames = vec![[0., 0.]; viz::PEAK_FRAMES + 1];
        frames[0] = [-0.7, 0.1];
        frames[1] = [0.2, -0.5];
        frames[viz::PEAK_FRAMES] = [0., 0.9];
        assert_eq!(viz::stereo_peaks(&frames), [[0.7, 0.5], [0., 0.9]]);
    }
}
