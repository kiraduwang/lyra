use super::*;
use gpui::{MouseMoveEvent, canvas, fill, point, relative, size};
use lyra_audio::analysis::{Bars, buckets, cached, sum};
use std::{cell::Cell, rc::Rc, sync::atomic::Ordering};

pub(super) const TRACK_WIDTH: f32 = 210.;
const RULER_HEIGHT: f32 = 23.;

pub(super) fn playhead(pos: f32) -> impl IntoElement {
    canvas(
        |_, _, _| (),
        move |b, _, w, _| {
            let x = f32::from(b.origin.x) + pos.clamp(0., 1.) * f32::from(b.size.width);
            let y = f32::from(b.origin.y);
            rect(w, x - 0.75, y, 1.5, f32::from(b.size.height), 0xffffffff);
            let mut tip = gpui::PathBuilder::fill();
            tip.move_to(point(px(x - 7.), px(y + 2.)));
            tip.line_to(point(px(x + 7.), px(y + 2.)));
            tip.line_to(point(px(x), px(y + 13.)));
            tip.close();
            if let Ok(path) = tip.build() {
                w.paint_path(path, rgb(0xffffff));
            }
        },
    )
    .absolute()
    .left(px(TRACK_WIDTH))
    .right_0()
    .top_0()
    .bottom_0()
}

impl LyraStudio {
    pub(super) fn piano_roll(&self, cx: &Context<Self>) -> gpui::Div {
        const KEYS: f32 = 34.;
        const HEIGHT: f32 = 136.;
        let Some(study) = self.decoded.clone() else {
            return div();
        };
        let (low, high) = study
            .notes
            .iter()
            .fold((32, 76), |(lo, hi), n| (lo.min(n.pitch), hi.max(n.pitch)));
        let dy = HEIGHT / f32::from(high - low + 1);
        let top = move |pitch: u8| f32::from(high - pitch) * dy;
        let duration = self.player.as_ref().map_or(0., |p| p.position_secs().1);
        let pos = self.transport().map_or(0., |p| p.progress());
        let (num, den) = meter_parts(V8_METERS[self.v8_meter_idx]);
        let bars = duration * study.bpm as f32 * den as f32 / (240. * num as f32);
        let solos: Vec<_> = self
            .stems
            .iter()
            .filter(|s| s.solo)
            .map(|s| s.name.clone())
            .collect();
        let lanes = canvas(
            |_, _, _| (),
            move |b, _, w, _| {
                let x = f32::from(b.origin.x);
                let y = f32::from(b.origin.y);
                let width = f32::from(b.size.width) - KEYS;
                let start = x + KEYS;
                if width <= 0. {
                    return;
                }
                rect(w, x, y, KEYS, HEIGHT, 0xdde3edff);
                for pitch in low..=high {
                    let black = matches!(pitch % 12, 1 | 3 | 6 | 8 | 10);
                    let line = y + top(pitch);
                    if black {
                        rect(w, x, line, 18., dy, 0x303745ff);
                    } else {
                        rect(w, x, line + dy - 0.5, KEYS, 0.5, 0x65718280);
                    }
                    rect(
                        w,
                        start,
                        line,
                        width,
                        dy,
                        if black { 0x111723ff } else { 0x192130ff },
                    );
                    if pitch % 12 == 0 {
                        rect(w, start, line + dy - 0.7, width, 0.7, 0x829ec251);
                    }
                }
                let step = (bars * 5. / width).ceil().max(1.) as usize;
                for i in (0..(bars.ceil() as usize).min(100000)).step_by(step) {
                    rect(
                        w,
                        start + width * i as f32 / bars,
                        y,
                        1.,
                        HEIGHT,
                        if i % 4 == 0 { 0x9eb0cd66 } else { 0x879bbb2e },
                    );
                }
                if duration > 0. {
                    // Paint the solo layer last so overlapping notes stay legible.
                    for active in [false, true] {
                        for n in &study.notes {
                            if n.start_sec >= duration
                                || active
                                    != (solos.is_empty()
                                        || solos.iter().any(|s| s.eq_ignore_ascii_case(&n.role)))
                            {
                                continue;
                            }
                            let u = width * (n.start_sec / duration);
                            let length = (width
                                * ((n.end_sec.min(duration) - n.start_sec) / duration))
                                .max(1.5)
                                .min(width - u);
                            let line = y + top(n.pitch);
                            let color = console::role(&n.role).0 << 8;
                            if active {
                                rect(w, start + u, line - 1., length, dy + 2., color | 42);
                            }
                            rect(
                                w,
                                start + u,
                                line,
                                length,
                                (dy - 0.4).max(1.),
                                color
                                    | if active {
                                        128 + u32::from(n.velocity)
                                    } else {
                                        34
                                    },
                            );
                        }
                    }
                }
                rect(w, start + pos * (width - 1.5), y, 1.5, HEIGHT, 0xffffffff);
            },
        )
        .absolute()
        .size_full();
        div()
            .relative()
            .h(px(HEIGHT))
            .flex_shrink_0()
            .overflow_hidden()
            .rounded_md()
            .child(lanes)
            .children((2..=5).map(|oct| {
                div()
                    .absolute()
                    .left(px(19.))
                    .top(px(top((oct + 1) * 12) + dy / 2. - 5.))
                    .text_size(px(9.))
                    .line_height(px(10.))
                    .font_weight(gpui::FontWeight::BOLD)
                    .text_color(rgb(LCD))
                    .child(format!("C{oct}"))
            }))
            .child(
                seekable(div(), cx)
                    .absolute()
                    .left(px(KEYS))
                    .right_0()
                    .top_0()
                    .bottom_0(),
            )
    }
}

pub(super) fn seekable(view: gpui::Div, cx: &Context<LyraStudio>) -> gpui::Div {
    let geometry = Rc::new(Cell::new((0f32, 0f32)));
    let read = geometry.clone();
    view.relative()
        .cursor_pointer()
        .child(
            canvas(
                move |b, _, _| geometry.set((b.origin.x.into(), b.size.width.into())),
                |_, _, _, _| {},
            )
            .absolute()
            .size_full(),
        )
        .on_mouse_down(
            MouseButton::Left,
            cx.listener(move |s, e: &gpui::MouseDownEvent, _, cx| {
                let (left, width) = read.get();
                if width > 0.
                    && let Some(p) = s.transport()
                {
                    p.seek_fraction(((f32::from(e.position.x) - left) / width).clamp(0., 1.));
                    cx.notify();
                }
            }),
        )
}

pub(super) fn loop_band(a: f32, b: f32) -> gpui::Div {
    div()
        .absolute()
        .left(px(TRACK_WIDTH))
        .right_0()
        .top_0()
        .bottom_0()
        .child(
            div()
                .absolute()
                .left(relative(a))
                .w(relative(b - a))
                .h_full()
                .bg(rgba((ICE << 8) | 32))
                .border_l_1()
                .border_r_1()
                .border_t_2()
                .border_color(rgb(ICE)),
        )
}

pub(super) fn arrangement_grid(
    bars: u32,
    title: Option<&str>,
    cx: &Context<LyraStudio>,
) -> gpui::Div {
    let mut ruler = row().flex_1().gap_0().h_full().overflow_hidden();
    let mut grid = row()
        .absolute()
        .left(px(TRACK_WIDTH))
        .right_0()
        .top(px(RULER_HEIGHT))
        .bottom_0()
        .gap_0();
    let step = bars.div_ceil(16).next_power_of_two();
    for n in (0..bars).step_by(step as usize) {
        let width = gpui::relative(step.min(bars - n) as f32 / bars as f32);
        grid = grid.child(
            div()
                .w(width)
                .h_full()
                .border_l_1()
                .border_color(rgb(M3_OUTLINE_SOFT))
                .bg(rgb(if (n / step).is_multiple_of(2) {
                    M3_BG
                } else {
                    0x151922
                })),
        );
        ruler = ruler.child(
            m3_caption()
                .w(width)
                .h_full()
                .border_l_1()
                .border_color(rgb(M3_OUTLINE))
                .pl_1()
                .child((n + 1).to_string()),
        );
    }
    col().relative().flex_grow(1.).gap_0().child(grid).child(
        row()
            .gap_0()
            .bg(rgb(HEADER))
            .h(px(RULER_HEIGHT))
            .child(
                m3_caption()
                    .px_2()
                    .w(px(TRACK_WIDTH))
                    .flex_shrink_0()
                    .truncate()
                    .child(title.map_or_else(
                        || "ARRANGEMENT".to_owned(),
                        |name| format!("ARRANGEMENT · {name}"),
                    )),
            )
            .child(seekable(ruler, cx)),
    )
}

#[derive(Default)]
pub struct RegionSlice {
    start: f32,
    end: f32,
    name: String,
}
#[derive(Default)]
pub struct Data {
    pub bpm: f64,
    regions: Vec<RegionSlice>,
    pub stereo: Vec<Vec<[f32; 2]>>,
    pub stems: Vec<Bars>,
    master: Bars,
    old: Bars,
    spectrum: Vec<Arc<[u8]>>,
    cuts: Vec<(f32, f32, String)>,
}
pub(super) const PEAK_FRAMES: usize = 1024;
// Keep both channels at playback resolution independently of the zoomed-out waveform.
pub(super) fn stereo_peaks(frames: &[[f32; 2]]) -> Vec<[f32; 2]> {
    frames
        .chunks(PEAK_FRAMES)
        .map(|chunk| {
            chunk.iter().fold([0.0_f32; 2], |[l, r], frame| {
                [l.max(frame[0].abs()), r.max(frame[1].abs())]
            })
        })
        .collect()
}
impl Data {
    pub fn build(info: Value, paths: &[PathBuf], pcm: &[Vec<[f32; 2]>], old: &[[f32; 2]]) -> Self {
        let duration = info["duration"].as_f64().unwrap_or(1.).max(0.01);
        let mut data = Self {
            bpm: info["bpm"].as_f64().unwrap_or_default(),
            master: buckets(&sum(pcm)),
            old: buckets(old),
            ..Default::default()
        };
        for (p, frames) in paths.iter().zip(pcm) {
            data.stereo.push(stereo_peaks(frames));
            data.stems
                .push(cached(p).unwrap_or_else(|_| buckets(frames)))
        }
        for r in info["regions"].as_array().into_iter().flatten() {
            data.regions.push(RegionSlice {
                start: (r["start"].as_f64().unwrap_or(0.) / duration) as f32,
                end: (r["end"].as_f64().unwrap_or(duration) / duration) as f32,
                name: r["name"].as_str().unwrap_or("").into(),
            })
        }
        for spec in info["spectrum"].as_array().into_iter().flatten() {
            if let Ok(v) = serde_json::from_value::<Vec<Vec<u8>>>(spec.clone()) {
                data.spectrum
                    .push(v.into_iter().flatten().collect::<Vec<_>>().into())
            }
        }
        for c in info["cuts"].as_array().into_iter().flatten() {
            data.cuts.push((
                c["start"].as_f64().unwrap_or_default() as f32,
                c["end"].as_f64().unwrap_or_default() as f32,
                format!(
                    "{}   {:.3} s",
                    c["name"].as_str().unwrap_or(""),
                    c["source"].as_f64().unwrap_or_default()
                ),
            ))
        }
        data
    }
}
pub struct Scope {
    buf: [f32; 4096],
    pub hz: f32,
    line: Rc<Cell<[f32; 240]>>,
    count: usize,
}
impl Default for Scope {
    fn default() -> Self {
        Self {
            buf: [0.; 4096],
            hz: 0.,
            line: Rc::new(Cell::new([0.; 240])),
            count: 0,
        }
    }
}
impl Scope {
    pub fn poll(&mut self, p: &mut WasapiWavPlayer) {
        let mut n = 0;
        while let Ok(x) = p.monitor.pop() {
            self.buf[self.count % 4096] = x;
            self.count += 1;
            n += 1;
            if n == 16384 {
                break;
            }
        }
        if n == 0 {
            return;
        }
        let at = |i: usize| self.buf[(self.count + i) % 4096];
        let zero = (1..1024)
            .find(|&i| at(i - 1) <= 0. && at(i) > 0.)
            .unwrap_or(0);
        self.line.set(std::array::from_fn(|i| at(zero + i * 4)));
        if self.count / 4096 == (self.count - n) / 4096 {
            return;
        }
        let mut best = 0.58;
        self.hz = 0.;
        for lag in (p.rate as usize / 1100..(p.rate as usize / 45).min(2000)).step_by(2) {
            let (mut a, mut b, mut c) = (0., 0., 0.);
            for i in (0..2048).step_by(8) {
                let (x, y) = (at(i), at(i + lag));
                a += x * y;
                b += x * x;
                c += y * y;
            }
            let q = a / (b * c + 1e-8).sqrt();
            if q > best {
                best = q + 0.025;
                self.hz = p.rate as f32 / lag as f32
            }
        }
    }
}
fn rect(w: &mut Window, x: f32, y: f32, width: f32, height: f32, c: u32) {
    w.paint_quad(fill(
        Bounds::new(point(px(x), px(y)), size(px(width), px(height))),
        rgba(c),
    ));
}
pub(super) fn region_plot(bars: Bars, pos: f32, color: u32) -> impl IntoElement {
    // The arrangement draws one continuous cursor across all track lanes.
    plot(bars, pos, color, 58., 0., None, false)
}

fn plot(
    bars: Bars,
    pos: f32,
    color: u32,
    h: f32,
    beats: f32,
    mark: Option<(usize, usize)>,
    cursor: bool,
) -> impl IntoElement {
    canvas(
        |_, _, _| (),
        move |bounds, _, w, _| {
            let (x, y, width, height) = (
                f32::from(bounds.origin.x),
                f32::from(bounds.origin.y),
                f32::from(bounds.size.width),
                f32::from(bounds.size.height),
            );
            for i in 0..(beats as usize).min(2048) {
                rect(
                    w,
                    x + i as f32 * width / beats,
                    y,
                    1.,
                    height,
                    if i % 4 == 0 { 0xa0b5ff44 } else { 0xa0b5ff12 },
                )
            }
            if let Some((a, b)) = mark {
                rect(
                    w,
                    x + width * a as f32 / 160.,
                    y,
                    width * (b + 1 - a) as f32 / 160.,
                    height,
                    0xb79aff55,
                )
            }
            let step = width / bars.len().max(1) as f32;
            let center = y + height * 0.5;
            for (i, [lo, hi]) in bars.iter().enumerate() {
                let t = i as f32 * step;
                let peak = lo.abs().max(hi.abs()).sqrt().min(1.) * height * 0.48;
                rect(
                    w,
                    x + t,
                    center - peak,
                    (step - 0.35).max(1.),
                    2. * peak,
                    (color << 8) | if t <= pos * width { 255 } else { 185 },
                );
            }
            rect(w, x, center, width, 1., 0xffffff88);
            if cursor && pos >= 0. {
                rect(w, x + pos * width, y, 1.5, height, 0xffffffff)
            }
        },
    )
    .w_full()
    .h(px(h))
}
impl LyraStudio {
    pub fn waveform(&self, cx: &Context<Self>, pos: f32, end: f32) -> impl IntoElement {
        let data = self.visual.clone();
        let geometry = Rc::new(Cell::new((0., 1.)));
        let read = geometry.clone();
        let fraction = move |x: gpui::Pixels| {
            let (l, width) = read.get();
            ((f32::from(x) - l) / width).clamp(0., 1.)
        };
        let drag = fraction.clone();
        let play = fraction.clone();
        let old = self
            .player
            .as_ref()
            .is_some_and(|p| p.before.load(Ordering::Acquire));
        let mut view = col().gap_1();
        if !data.regions.is_empty() {
            view = view.child(row().gap_0().children(data.regions.iter().enumerate().map(
                |(i, r)| {
                    let start = r.start;
                    div()
                        .w(relative((r.end - r.start).max(0.)))
                        .overflow_hidden()
                        .child(
                            self.btn(
                                format!("{}  {}", (b'A' + (i % 26) as u8) as char, r.name),
                                format!("region{i}"),
                                (pos >= start && pos < r.end).then_some(SELECTED),
                                cx,
                                move |s, _, _| {
                                    if let Some(p) = &s.player {
                                        p.seek_fraction(start)
                                    }
                                },
                            )
                            .into_any_element(),
                        )
                },
            )));
        }
        let master = div()
            .id("master")
            .relative()
            .w_full()
            .cursor_pointer()
            .children(data.regions.iter().enumerate().map(|(i, r)| {
                div()
                    .absolute()
                    .left(relative(r.start))
                    .w(relative(r.end - r.start))
                    .h_full()
                    .bg(rgba((COLORS[i % 7] << 8) | 19))
            }))
            .child(plot(
                if old {
                    data.old.clone()
                } else {
                    data.master.clone()
                },
                pos,
                ICE,
                78.,
                end * data.bpm as f32 / 60.,
                self.mark,
                true,
            ))
            .child(
                canvas(
                    move |b, _, _| geometry.set((b.origin.x.into(), b.size.width.into())),
                    |_, _, _, _| {},
                )
                .absolute()
                .size_full(),
            )
            .on_mouse_down(
                MouseButton::Left,
                cx.listener(move |s, e: &gpui::MouseDownEvent, _, cx| {
                    if let Some(p) = &s.player {
                        p.seek_fraction(play(e.position.x));
                        cx.notify()
                    }
                }),
            )
            .on_mouse_move(cx.listener(move |s, e: &MouseMoveEvent, _, cx| {
                if e.pressed_button == Some(MouseButton::Left)
                    && let Some(p) = &s.player
                {
                    p.seek_fraction(drag(e.position.x));
                    cx.notify()
                }
            }))
            .on_mouse_down(
                MouseButton::Right,
                cx.listener(move |s, e: &gpui::MouseDownEvent, w, cx| {
                    let i = ((fraction(e.position.x) * 160.) as usize).min(159);
                    s.mark = Some(match s.mark {
                        Some((a, b)) if a == b => (a.min(i), a.max(i)),
                        _ => (i, i),
                    });
                    s.keep = false;
                    s.show_notes = false;
                    w.focus(&s.focus, cx);
                    cx.notify()
                }),
            );
        view = view.child(master);
        if !data.old.is_empty() {
            for (a, title, bars, color) in [
                (true, "A   Before", data.old.clone(), LILAC),
                (false, "B   After", data.master.clone(), ICE),
            ] {
                let active = a == old;
                view = view.child(
                    row()
                        .id(("lane-ab", a as usize))
                        .cursor_pointer()
                        .opacity(if active { 1. } else { 0.45 })
                        .child(label(title, color).w(px(84.)))
                        .child(
                            seekable(div().flex_1(), cx)
                                .child(plot(bars, pos, color, 25., 0., None, true)),
                        )
                        .child(
                            label(
                                if active && self.playing {
                                    "● Playing"
                                } else if active {
                                    "Selected"
                                } else {
                                    "Listen"
                                },
                                ICE,
                            )
                            .w(px(78.)),
                        )
                        .on_click(cx.listener(move |s, _, _, cx| {
                            if let Some(p) = &s.player {
                                p.before.store(a, Ordering::Release);
                                cx.notify()
                            }
                        })),
                )
            }
        }
        view
    }
    pub fn graphs(&self, now: f32, pos: f32, cx: &Context<Self>) -> gpui::Div {
        let mut v = col().gap_1();
        let scope = self.scope.line.clone();
        let mut charts = row();
        if let Some(spec) = self.visual.spectrum.get(self.selected).cloned() {
            charts = charts.child(
                col()
                    .flex_1()
                    .child(label(
                        "7 kHz    /    55 Hz     ·     Indigo  −75 dB    →    Mint  0 dB",
                        DIM,
                    ))
                    .child(
                        canvas(
                            |_, _, _| (),
                            move |b, _, w, _| {
                                let x = f32::from(b.origin.x);
                                let y = f32::from(b.origin.y);
                                let width = f32::from(b.size.width);
                                for (i, &val) in spec.iter().enumerate().take(4032) {
                                    if val > 8 {
                                        let a = val as u32;
                                        rect(
                                            w,
                                            x + (i / 21) as f32 * width / 192.,
                                            y + (20 - i % 21) as f32 * 3.,
                                            width / 192. + 0.2,
                                            3.,
                                            ((36 + a / 4) << 24)
                                                | ((23 + a * 9 / 10) << 16)
                                                | ((65 + a / 2) << 8)
                                                | 255,
                                        );
                                    }
                                }
                                rect(w, x + pos * width, y, 1., 63., 0xffffffff)
                            },
                        )
                        .w_full()
                        .h(px(63.)),
                    ),
            );
        }
        charts = charts.child(
            col()
                .flex_1()
                .child(label(
                    if self.scope.hz > 0. && self.playing {
                        format!("SCOPE     /     ≈ {:.0} Hz", self.scope.hz)
                    } else {
                        "SCOPE     /     — Hz".into()
                    },
                    ICE,
                ))
                .child(
                    canvas(
                        |_, _, _| (),
                        move |b, _, w, _| {
                            let x = f32::from(b.origin.x);
                            let y = f32::from(b.origin.y) + 31.;
                            let width = f32::from(b.size.width);
                            let line = scope.get();
                            let n = width as usize;
                            let mut prev = 0f32;
                            for j in 0..n {
                                let u = j as f32 * 239. / width;
                                let k = (u as usize).min(238);
                                let sample =
                                    (line[k] + (line[k + 1] - line[k]) * (u - k as f32)) * 30.;
                                rect(
                                    w,
                                    x + j as f32,
                                    y + sample.min(prev),
                                    1.1,
                                    (sample - prev).abs() + 1.,
                                    0x78e6d0ff,
                                );
                                prev = sample
                            }
                        },
                    )
                    .w_full()
                    .h(px(63.)),
                ),
        );
        v = v.child(charts);
        if !self.visual.cuts.is_empty() {
            let cuts = &self.visual.cuts;
            let start = cuts.partition_point(|c| c.0 <= now).saturating_sub(5);
            v = v.child(
                row().flex_wrap().child(label("CUTS", DIM)).children(
                    cuts.iter()
                        .enumerate()
                        .skip(start)
                        .take(7)
                        .map(|(i, (a, b, name))| {
                            let at = *a;
                            self.btn(
                                name.clone(),
                                format!("cue{i}"),
                                (now >= at && now < *b).then_some(SELECTED),
                                cx,
                                move |s, _, _| {
                                    if let Some(p) = &s.player {
                                        p.seek_fraction(at / p.position_secs().1)
                                    }
                                },
                            )
                        }),
                ),
            )
        }
        v
    }
}
