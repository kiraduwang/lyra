#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]
mod console;
use console::Drawer;
mod session;
mod theme_m3;
mod v8_view;
mod viz;
use gpui::{
    App, Bounds, Context, ExternalPaths, FocusHandle, KeyDownEvent, MouseButton, SharedString,
    Window, WindowBounds, WindowControlArea, WindowOptions, div, prelude::*, px, rgb, rgba,
};
use lyra_audio::WasapiWavPlayer;
use lyra_backend::v8_bridge::{self, V8DecodeSummary, V8RunRequest, V8RunSummary};
use serde_json::{Value, json};
use session::{output, root};
use std::{
    fs,
    path::{Path, PathBuf},
    sync::Arc,
    time::Duration,
};
use theme_m3::*;
const WAVE_BARS: usize = 160;
const ICE: u32 = M3_PRIMARY;
const DIM: u32 = M3_TEXT_MUTED;
const LILAC: u32 = 0xBAAAFF;

const V8_METERS: [&str; 5] = ["3/4", "6/8", "4/4", "5/8", "7/8"];
/// All 24 keys, spelled exactly like `PITCH_CLASSES` in `reference_deconstructor.py`.
const V8_KEYS: [&str; 24] = [
    "E Minor", "F Minor", "F# Minor", "G Minor", "G# Minor", "A Minor", "A# Minor", "B Minor",
    "C Minor", "C# Minor", "D Minor", "D# Minor", "E Major", "F Major", "F# Major", "G Major",
    "G# Major", "A Major", "A# Major", "B Major", "C Major", "C# Major", "D Major", "D# Major",
];

fn option_index(options: &[&str], value: &str) -> Option<usize> {
    options
        .iter()
        .position(|option| option.eq_ignore_ascii_case(value.trim()))
}

#[derive(Clone)]
struct StemChannel {
    name: String,
    db: f32,
    solo: bool,
    mute: bool,
}
fn format_mm_ss(s: f32) -> String {
    format!("{:02}:{:02}", s as usize / 60, s as usize % 60)
}
fn row() -> gpui::Div {
    div().flex().items_center().gap_2()
}
fn col() -> gpui::Div {
    div().flex().flex_col().gap_2()
}
fn char_to_byte(s: &str, char_idx: usize) -> usize {
    s.char_indices().nth(char_idx).map_or(s.len(), |(i, _)| i)
}
fn label(t: impl Into<SharedString>, color: u32) -> gpui::Div {
    div()
        .text_size(px(13.))
        .text_color(rgb(color))
        .child(t.into())
}
fn peaks(frames: &[[f32; 2]]) -> Vec<f32> {
    frames
        .chunks(frames.len().div_ceil(WAVE_BARS).max(1))
        .map(|v| {
            let e = v.iter().flatten().map(|x| x * x).sum::<f32>() / (v.len() * 2) as f32;
            (e.sqrt() * 3.).sqrt().clamp(0., 1.)
        })
        .collect()
}
fn gains(stems: &[StemChannel]) -> Vec<f32> {
    let solo = stems.iter().any(|s| s.solo && !s.mute);
    stems
        .iter()
        .map(|s| {
            if s.mute || solo && !s.solo {
                0.
            } else {
                10f32.powf(s.db / 20.)
            }
        })
        .collect()
}
fn select_pass(tracks: &mut [StemChannel], roles: &[&str]) {
    for track in tracks {
        track.solo = roles.contains(&track.name.as_str());
        if track.solo {
            track.mute = false;
        }
    }
}

fn open_in_explorer(target: &Path) {
    let mut explorer = std::process::Command::new("explorer.exe");
    if target.is_file() {
        explorer.arg("/select,");
    } else if !target.is_dir() {
        return;
    }
    let _ = explorer.arg(target).spawn();
}

fn meter_parts(meter: &str) -> (u32, u32) {
    meter
        .split_once('/')
        .and_then(|(n, d)| Some((n.parse().ok()?, d.parse().ok()?)))
        .filter(|&(n, d)| n > 0 && d > 0)
        .unwrap_or((4, 4))
}

fn bar_beat(sec: f32, bpm: f64, meter: &str) -> (u64, u64) {
    let (num, den) = meter_parts(meter);
    let beat = (f64::from(sec) * bpm * f64::from(den) / 240.) as u64;
    (
        1u64.saturating_add(beat / u64::from(num)),
        1 + beat % u64::from(num),
    )
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum PanelShortcut {
    Inspector,
    Drawer(Drawer),
}

fn panel_shortcut(key: &str, editing: bool, held: bool) -> Option<PanelShortcut> {
    if editing || held {
        return None;
    }
    Some(match key {
        "i" => PanelShortcut::Inspector,
        "x" => PanelShortcut::Drawer(Drawer::Mixer),
        "p" => PanelShortcut::Drawer(Drawer::Study),
        "a" => PanelShortcut::Drawer(Drawer::Ai),
        "e" => PanelShortcut::Drawer(Drawer::Export),
        _ => return None,
    })
}

fn transport_shortcut(key: &str, editing: bool, held: bool) -> bool {
    key == "space" && !editing && !held
}

enum Done {
    Blueprint(PathBuf, String),
    StemFix(v8_bridge::LyriaStemEditSuggestion),
    Decoded(V8DecodeSummary, Vec<Vec<[f32; 2]>>, u32),
    Loaded(session::Session, bool),
    Message(String),
    Preview(Vec<Vec<[f32; 2]>>, u32, PathBuf, bool),
    V8Complete(V8RunSummary),
    V8Approved(V8RunSummary, &'static str),
}
struct LyraStudio {
    visual: Arc<viz::Data>,
    scope: viz::Scope,
    visible: bool,
    inspector: bool,
    drawer: Drawer,
    collapsed: bool,
    playing: bool,
    loop_on: bool,
    loop_a: Option<f32>,
    loop_b: Option<f32>,
    preview_master: bool,
    tick_running: bool,
    decoded: Option<Arc<V8DecodeSummary>>,
    original: Option<PathBuf>,
    half_speed: bool,
    player: Option<WasapiWavPlayer>,
    stems: Vec<StemChannel>,
    title: String,
    paths: Vec<PathBuf>,
    dir: PathBuf,
    status_line: SharedString,
    busy: bool,
    selected: usize,
    notes: Vec<Value>,
    mark: Option<(usize, usize)>,
    keep: bool,
    focus: FocusHandle,
    prompt_focus: FocusHandle,
    text: String,
    ace: v8_view::AceSettings,
    details: bool,
    analysis: bool,
    club: bool,
    show_notes: bool,
    parent: Option<PathBuf>,

    cursor: usize,
    select_all: bool,
    v8_meter_idx: usize,
    v8_key_idx: usize,
    /// True while Meter/Key hold decoded values rather than a manual pick.
    grid_from_decode: bool,
    preview: Option<WasapiWavPlayer>,
    score: v8_view::Score,
    v8_summary: Option<V8RunSummary>,
    v8_runs: Vec<V8RunSummary>,
}
impl LyraStudio {
    fn new(cx: &mut Context<Self>) -> Self {
        let mut me = Self {
            visual: Default::default(),
            scope: Default::default(),
            visible: true,
            inspector: true,
            drawer: Drawer::Ai,
            collapsed: false,
            playing: false,
            loop_on: false,
            loop_a: None,
            loop_b: None,
            preview_master: false,
            tick_running: false,
            decoded: None,
            original: None,
            half_speed: false,
            player: None,
            stems: vec![],
            title: "New session".into(),
            paths: vec![],
            dir: PathBuf::new(),
            status_line: "Drop your tracks here to begin.".into(),
            busy: false,
            selected: 0,
            notes: vec![],
            mark: None,
            keep: false,
            focus: cx.focus_handle(),
            prompt_focus: cx.focus_handle(),
            text: String::new(),
            ace: Default::default(),
            details: false,
            analysis: false,
            club: false,
            show_notes: false,
            parent: None,

            cursor: 0,
            select_all: false,
            v8_meter_idx: 0,
            v8_key_idx: 0,
            grid_from_decode: false,
            preview: None,
            score: Default::default(),
            v8_summary: None,
            v8_runs: v8_bridge::list_v8_runs(&root().join("exports/v8_runs")),
        };
        if let Ok(last) = std::env::var("LYRA_AUDITION")
            .or_else(|_| fs::read_to_string(root().join("exports/current.txt")))
        {
            let folder = root().join("exports").join(last.trim());
            if folder.join("session.json").exists() {
                me.job("Opening session…", cx, move || {
                    Ok(Done::Loaded(session::load(&folder)?, false))
                })
            }
        }
        me
    }
    fn job(
        &mut self,
        msg: &str,
        cx: &mut Context<Self>,
        task: impl FnOnce() -> anyhow::Result<Done> + Send + 'static,
    ) {
        if self.busy {
            return;
        }
        self.busy = true;
        self.status_line = msg.to_owned().into();
        cx.notify();
        cx.spawn(async move |this, cx| {
            let (result, decoded) = cx
                .background_executor()
                .spawn(async move {
                    match task() {
                        Ok(Done::Decoded(summary, pcm, rate)) => {
                            let paths: Vec<_> =
                                summary.stems.iter().map(|(_, p)| p.clone()).collect();
                            let names =
                                summary.stems.iter().map(|(name, _)| name.clone()).collect();
                            let info = json!({"bpm":summary.bpm});
                            let visual = Arc::new(viz::Data::build(info, &paths, &pcm, &[]));
                            let bank = session::Session {
                                paths,
                                names,
                                pcm,
                                rate,
                                visual,
                                dir: summary.out_dir.clone(),
                                title: String::new(),
                                reference: vec![],
                                notes: vec![],
                            };
                            (Ok(Done::Loaded(bank, false)), Some(summary))
                        }
                        other => (other, None),
                    }
                })
                .await;
            let _ = this.update(cx, |s, cx| {
                s.busy = false;
                match result {
                    Err(err) => {
                        let detail = format!("{err:#}");
                        let _ =
                            fs::write(root().join("exports/last_error.log"), format!("{detail}\n"));
                        let friendly = match s.status_line.as_ref() {
                            "Importing stem pack zip…" => "Import zip failed",
                            "Mastering…" => {
                                "Check the mix for silence, short audio or a failed peak check."
                            }
                            _ => "Load failed",
                        };
                        let short_err: String = detail
                            .lines()
                            .next()
                            .unwrap_or("")
                            .chars()
                            .take(70)
                            .collect();
                        s.status_line = if short_err.is_empty() {
                            friendly.into()
                        } else {
                            format!("{friendly}: {short_err}").into()
                        };
                    }
                    Ok(Done::Preview(data, rate, dir, master)) => {
                        if s.drawer.studio()
                            && s.v8_summary.as_ref().is_some_and(|run| run.run_dir == dir)
                        {
                            match WasapiWavPlayer::from_tracks(data, rate) {
                                Ok(player) => {
                                    if let Some(p) = &s.player {
                                        p.set_playing(false);
                                    }
                                    player.set_loop(s.loop_on);
                                    if let Some(current) = &s.preview {
                                        player.seek_fraction(current.progress());
                                    }
                                    s.preview_master = master;
                                    s.preview = Some(player);
                                    s.playing = false;
                                    s.toggle_play(cx);
                                }
                                Err(_) => s.status_line = "Could not start WASAPI preview.".into(),
                            }
                        } else {
                            s.status_line = "Preview cancelled.".into();
                        }
                    }
                    Ok(Done::Decoded(..)) => unreachable!("prepared on worker"),
                    Ok(Done::Loaded(bank, mix)) => {
                        s.stop_preview();
                        let tracks = bank
                            .names
                            .iter()
                            .map(|name| StemChannel {
                                name: name.clone(),
                                db: 0.,
                                solo: false,
                                mute: false,
                            })
                            .collect();
                        match WasapiWavPlayer::comparison(
                            bank.pcm,
                            bank.rate,
                            bank.reference,
                            bank.visual.bpm,
                        ) {
                            Ok(p) => {
                                s.visual = bank.visual;
                                s.scope = viz::Scope::default();
                                p.set_loop(s.loop_on);
                                s.player = Some(p);
                                s.playing = false;
                                s.stems = tracks;
                                s.selected = 0;
                                s.notes = bank.notes;
                                s.dir = bank.dir;
                                s.paths = bank.paths;
                                s.half_speed = false;
                                s.loop_a = None;
                                s.loop_b = None;
                                if let Some(study) = &decoded {
                                    s.adopt_decoded_grid(&study.meter, &study.key);
                                } else if !mix && s.grid_from_decode {
                                    s.reset_grid();
                                }
                                if decoded.is_some() {
                                    s.open_drawer(Drawer::Study);
                                }
                                s.decoded = decoded.map(Arc::new);
                                if s.decoded.is_none() {
                                    s.title = bank.title;
                                    s.original = s.paths.first().cloned();
                                }
                                s.mark = None;
                                s.show_notes = false;
                                if let Ok(data) = fs::read(s.dir.join("mix.json"))
                                    && let Ok(saved) =
                                        serde_json::from_slice::<Vec<(f32, bool, bool)>>(&data)
                                {
                                    for (t, (db, solo, mute)) in s.stems.iter_mut().zip(saved) {
                                        t.db = db.clamp(-60., 6.);
                                        t.solo = solo;
                                        t.mute = mute
                                    }
                                }
                                s.sync();
                                s.show_v8_run(None);
                                if mix {
                                    s.open_drawer(Drawer::Mixer);
                                }
                                s.status_line = "Audio ready.".into();
                                s.parent = None;
                                if let Ok(raw) = fs::read(s.dir.join("take.json"))
                                    && let Ok(take) = serde_json::from_slice::<Value>(&raw)
                                {
                                    if let Some(parent) = take["parent"].as_str().filter(|v| {
                                        v.strip_prefix("session-")
                                            .is_some_and(|id| id.parse::<u128>().is_ok())
                                    }) {
                                        s.parent = Some(root().join("exports").join(parent));
                                    }

                                    s.status_line = take["score"]["summary"]
                                        .as_str()
                                        .unwrap_or("New take ready. Press Play.")
                                        .chars()
                                        .take(115)
                                        .collect::<String>()
                                        .into();
                                    if let (Some(p), Some(start)) =
                                        (&s.player, take["range"][0].as_f64())
                                    {
                                        p.seek_fraction(start as f32 / p.position_secs().1)
                                    }
                                }
                                if let Some(study) = &s.decoded {
                                    s.status_line = if study.separation_mode == "mix_fallback" {
                                        "Mix only · Check LYRA_MODELS for six-stem separation"
                                            .into()
                                    } else {
                                        "Six stems ready · Reconstruction MIDI saved".into()
                                    };
                                } else if std::env::var_os("LYRA_AUDITION").is_none()
                                    && let Some(n) = s.dir.file_name()
                                {
                                    let _ = fs::write(
                                        root().join("exports/current.txt"),
                                        n.to_string_lossy().as_bytes(),
                                    );
                                }
                            }
                            Err(_) => s.status_line = "Could not start WASAPI.".into(),
                        }
                    }
                    Ok(Done::Message(t)) => s.status_line = t.into(),
                    Ok(Done::StemFix(suggestion)) => {
                        s.select_all = true;
                        s.insert_text(&suggestion.edit_prompt);
                        s.invalidate_review();
                        cx.write_to_clipboard(gpui::ClipboardItem::new_string(s.text.clone()));
                        s.status_line = format!(
                            "Stem fix ({}) copied — {}",
                            suggestion.weakest_role, suggestion.diagnosis
                        )
                        .into();
                    }
                    Ok(Done::Blueprint(_path, text)) => {
                        s.text = text.clone();
                        s.cursor = s.text.chars().count();
                        s.select_all = false;
                        s.invalidate_review();
                        cx.write_to_clipboard(gpui::ClipboardItem::new_string(text));
                        s.status_line =
                            "Lyria 4 blueprint copied to clipboard & loaded (0 CU)".into();
                    }
                    Ok(Done::V8Complete(summary)) => {
                        let status = v8_view::verification_label(&summary);
                        s.show_v8_run(Some(summary));
                        s.v8_runs = v8_bridge::list_v8_runs(&root().join("exports/v8_runs"));
                        s.open_drawer(Drawer::Ai);
                        s.status_line = format!("Lyra V9 complete · {status}").into();
                    }
                    Ok(Done::V8Approved(summary, status)) => {
                        if s.v8_summary
                            .as_ref()
                            .is_some_and(|run| run.run_dir == summary.run_dir)
                        {
                            s.v8_summary = Some(summary);
                        }
                        s.v8_runs = v8_bridge::list_v8_runs(&root().join("exports/v8_runs"));
                        s.status_line = status.into();
                    }
                }
                cx.notify()
            });
        })
        .detach()
    }
    fn sync(&self) {
        if let Some(p) = &self.player {
            for (i, g) in gains(&self.stems).into_iter().enumerate() {
                p.set_gain(i, g)
            }
            let settings = self
                .stems
                .iter()
                .map(|t| (t.db, t.solo, t.mute))
                .collect::<Vec<_>>();
            if let Ok(bytes) = serde_json::to_vec(&settings) {
                let _ = fs::write(self.dir.join("mix.json"), bytes);
            }
        }
    }
    /// Point the Meter and Key pickers, and so every generation job, at the decoded song.
    fn adopt_decoded_grid(&mut self, meter: &str, key: &str) {
        self.reset_grid();
        if let Some(idx) = option_index(&V8_METERS, meter) {
            self.v8_meter_idx = idx;
        }
        if let Some(idx) = option_index(&V8_KEYS, key) {
            self.v8_key_idx = idx;
        }
        self.grid_from_decode = true;
    }
    fn reset_grid(&mut self) {
        self.v8_meter_idx = 0;
        self.v8_key_idx = 0;
        self.grid_from_decode = false;
    }
    fn clear_session(&mut self) {
        self.reset_grid();
        self.playing = false;
        self.player = None;
        self.visual = Default::default();
        self.scope = Default::default();
        self.stems.clear();
        self.paths.clear();
        self.original = None;
        self.decoded = None;
        self.half_speed = false;
        self.loop_a = None;
        self.loop_b = None;
        self.dir = PathBuf::new();
        self.title = "New session".into();
        self.notes.clear();
        self.mark = None;
        self.text.clear();
        self.cursor = 0;
        self.select_all = false;

        self.parent = None;
        self.show_notes = false;
        self.selected = 0;
        self.show_v8_run(None);
        self.open_drawer(Drawer::Ai);
        let _ = fs::remove_file(root().join("exports/current.txt"));
        self.status_line = "Session cleared. Drop audio or open a file.".into();
    }
    fn run(&mut self, op: &'static str, paths: Vec<PathBuf>, cx: &mut Context<Self>) {
        if paths.is_empty() || paths.len() > 24 {
            self.status_line = "Choose 1 to 24 audio files.".into();
            return;
        }
        let title = if paths.len() == 1 {
            paths[0]
                .file_stem()
                .unwrap_or_default()
                .to_string_lossy()
                .into_owned()
        } else {
            format!("{} recordings", paths.len())
        };
        let mut metadata: Value = fs::read(self.dir.join("session.json"))
            .ok()
            .and_then(|b| serde_json::from_slice(&b).ok())
            .unwrap_or_default();
        if op == "export" && self.decoded.is_some() {
            metadata = json!({"names": self.stems.iter().map(|t| &t.name).collect::<Vec<_>>(), "bpm":self.visual.bpm});
        }
        let job = json!({"op":op,"names":metadata["names"],"bpm":metadata["bpm"],"regions":metadata["regions"].as_array().cloned().unwrap_or_default(),"paths":paths,"out":output(),"title":if op=="split"{&self.title}else{&title},"gains":gains(&self.stems),"target":if self.club{-9}else{-14}});
        self.job(
            match op {
                "export" => "Mastering…",
                "split" => "Separating six stems and Ghost Air locally…",
                _ => "Loading audio…",
            },
            cx,
            move || {
                let dir = process_audio(job)?;
                if op == "export" {
                    let m: Value = serde_json::from_slice(&fs::read(dir.join("meter.json"))?)?;
                    let _ = std::process::Command::new("explorer.exe").arg(&dir).spawn();
                    Ok(Done::Message(format!(
                        "Saved Lyra Master.wav   ·   {} LUFS   ·   {} dBTP",
                        m["lufs"], m["peak"]
                    )))
                } else {
                    Ok(Done::Loaded(session::load(&dir)?, op == "split"))
                }
            },
        )
    }

    fn insert_text(&mut self, ins: &str) {
        let clean: String = ins.chars().filter(|c| !c.is_control()).collect();
        if self.select_all {
            self.text.clear();
            self.cursor = 0;
            self.select_all = false;
        }
        let len = self.text.chars().count();
        let idx = self.cursor.min(len);
        let byte_idx = char_to_byte(&self.text, idx);
        let room = 8192usize.saturating_sub(len);
        let trimmed: String = clean.chars().take(room).collect();
        let added = trimmed.chars().count();
        self.text.insert_str(byte_idx, &trimmed);
        self.cursor = idx + added;
    }

    fn btn(
        &self,
        name: impl Into<SharedString>,
        id: impl Into<SharedString>,
        accent: Option<u32>,
        cx: &Context<Self>,
        f: impl Fn(&mut Self, &mut Window, &mut Context<Self>) + 'static,
    ) -> gpui::Stateful<gpui::Div> {
        let id: SharedString = id.into();
        m3_button(accent)
            .id(id)
            .child(name.into())
            .on_click(cx.listener(move |s, _, w, cx| {
                f(s, w, cx);
                cx.notify()
            }))
    }

    fn ensure_playback_tick(&mut self, cx: &mut Context<Self>) {
        if !self.visible || self.tick_running || !self.playing {
            return;
        }
        self.tick_running = true;
        cx.spawn(async move |this, cx| {
            loop {
                cx.background_executor()
                    .timer(Duration::from_millis(12))
                    .await;
                let keep_going = this
                    .update(cx, |studio, cx| {
                        if !studio.visible {
                            studio.tick_running = false;
                            return false;
                        }
                        if studio.preview.is_none()
                            && let Some(p) = &mut studio.player
                        {
                            studio.scope.poll(p)
                        }
                        let still_playing = studio
                            .transport()
                            .map(|p| {
                                let playing = p.is_playing();
                                if playing {
                                    p.decay_levels(0.75);
                                }
                                playing
                            })
                            .unwrap_or(false);
                        if !still_playing {
                            studio.playing = false;
                            studio.tick_running = false;
                            if studio.status_line.as_ref() == "Playing" {
                                studio.status_line = "End of track".into();
                            }
                            cx.notify();
                            return false;
                        }
                        cx.notify();
                        true
                    })
                    .unwrap_or(false);
                if !keep_going {
                    break;
                }
            }
        })
        .detach();
    }

    fn toggle_play(&mut self, cx: &mut Context<Self>) {
        let Some(p) = self.transport() else {
            self.playing = false;
            self.status_line = "No audio file loaded".into();
            cx.notify();
            return;
        };
        p.set_playing(!self.playing);
        self.playing = !self.playing;
        self.status_line = if self.playing {
            "Playing".into()
        } else {
            "Paused".into()
        };
        if self.playing {
            self.ensure_playback_tick(cx);
        }
        cx.notify();
    }

    fn open_drawer(&mut self, tab: Drawer) {
        if !tab.studio() {
            self.stop_preview();
        }
        self.drawer = tab;
        self.collapsed = false;
    }

    fn transport(&self) -> Option<&WasapiWavPlayer> {
        self.preview.as_ref().or(self.player.as_ref())
    }

    fn stop_preview(&mut self) {
        if self.preview.take().is_some() {
            self.playing = false;
            self.status_line = "Preview closed".into();
        }
    }

    fn render_titlebar(&self, window: &Window, cx: &Context<Self>) -> gpui::Div {
        let compact = window.viewport_size().width < px(1140.);
        let p = self.transport();
        let (now, end) = p.map_or((0., 0.), |p| p.position_secs());
        let (l, r) = p
            .filter(|_| self.playing)
            .map_or((0., 0.), |p| p.live_levels());
        let transport = row()
            .gap(px(2.))
            .p(px(3.))
            .rounded_full()
            .bg(rgb(LCD))
            .border_1()
            .border_color(rgb(M3_OUTLINE_SOFT))
            .child(self.btn("■", "stop", None, cx, |s, _, _| {
                if let Some(p) = s.transport() {
                    p.set_playing(false);
                    p.seek_fraction(0.);
                    s.playing = false;
                    s.status_line = "Stopped".into();
                } else {
                    s.status_line = "Open audio to use transport".into();
                }
            }))
            .child(self.btn(
                "▶",
                "play",
                self.playing.then_some(M3_SUCCESS),
                cx,
                |s, _, cx| s.toggle_play(cx),
            ))
            .child(self.btn(
                "↻",
                "loop",
                (self.loop_on || self.section_active()).then_some(SELECTED),
                cx,
                |s, _, _| {
                    if s.section_active() {
                        s.set_section(None, None);
                        s.loop_on = false;
                    } else {
                        s.loop_on = !s.loop_on;
                    }
                    for p in s.player.iter().chain(&s.preview) {
                        p.set_loop(s.loop_on);
                    }
                },
            ));
        let left = row()
            .flex_1()
            .min_w_0()
            .gap_1()
            .child(
                label("LYRA 9.7.0", M3_TEXT)
                    .font_weight(gpui::FontWeight::BOLD)
                    .mr_1(),
            )
            .child(self.btn(
                "Inspector",
                "inspector",
                self.inspector.then_some(SELECTED),
                cx,
                |s, _, _| s.inspector = !s.inspector,
            ))
            .child(transport)
            .child(
                div()
                    .flex_1()
                    .h_full()
                    .window_control_area(WindowControlArea::Drag),
            );
        let bpm = if self.visual.bpm > 0. {
            format!("{:.1} BPM", self.visual.bpm)
        } else {
            "— BPM".into()
        };
        let (bar, beat) = bar_beat(now, self.visual.bpm, V8_METERS[self.v8_meter_idx]);
        let lcd = row()
            .bg(rgb(LCD))
            .border_1()
            .border_color(rgb(M3_OUTLINE))
            .gap_1()
            .flex_shrink_0()
            .whitespace_nowrap()
            .rounded_lg()
            .px_2()
            .py_1()
            .child(
                row()
                    .gap_1()
                    .when(compact, |d| d.flex_col().gap_0().line_height(px(15.)))
                    .child(
                        label(format!("BAR {bar:02} · {beat:1}"), ICE)
                            .font_family("Consolas")
                            .font_weight(gpui::FontWeight::BOLD),
                    )
                    .child(
                        label(
                            format!("{} / {}", format_mm_ss(now), format_mm_ss(end)),
                            M3_TEXT,
                        )
                        .font_family("Consolas"),
                    ),
            )
            .child(
                m3_caption()
                    .pl_2()
                    .border_l_1()
                    .border_color(rgb(M3_OUTLINE))
                    .child(bpm),
            )
            .child(
                self.btn(
                    format!("Meter  {}", V8_METERS[self.v8_meter_idx]),
                    "meter",
                    None,
                    cx,
                    |s, _, _| {
                        s.invalidate_review();
                        s.v8_meter_idx = (s.v8_meter_idx + 1) % V8_METERS.len();
                        s.grid_from_decode = false;
                    },
                )
                .bg(rgb(LCD))
                .border_0()
                .border_l_1()
                .rounded_none(),
            )
            .child(
                self.btn(
                    format!("Key  {}", V8_KEYS[self.v8_key_idx]),
                    "key",
                    None,
                    cx,
                    |s, _, _| {
                        s.invalidate_review();
                        s.v8_key_idx = (s.v8_key_idx + 1) % V8_KEYS.len();
                        s.grid_from_decode = false;
                    },
                )
                .bg(rgb(LCD))
                .border_0()
                .border_l_1()
                .rounded_none(),
            );
        row()
            .h(px(48.))
            .flex_shrink_0()
            .w_full()
            .bg(graphite())
            .border_t_1()
            .border_b_1()
            .border_color(rgb(M3_OUTLINE_SOFT))
            .px_2()
            .child(left.h_full())
            .child(lcd)
            .child(
                row()
                    .flex_1()
                    .h_full()
                    .child(
                        div()
                            .flex_1()
                            .h_full()
                            .window_control_area(WindowControlArea::Drag),
                    )
                    .gap_1()
                    .min_w(px(370.))
                    .child(self.file_controls(cx))
                    .child(
                        col()
                            .gap_0()
                            .flex_1()
                            .min_w(px(76.))
                            .max_w(px(145.))
                            .child(led("L", l))
                            .child(led("R", r)),
                    )
                    .child(
                        row()
                            .gap_1()
                            .child(
                                div()
                                    .id("win-min")
                                    .w(px(30.0))
                                    .h(px(32.0))
                                    .rounded(px(6.0))
                                    .flex()
                                    .items_center()
                                    .justify_center()
                                    .text_xs()
                                    .text_color(rgb(M3_TEXT))
                                    .hover(|s| s.bg(rgb(M3_SURFACE_3)).text_color(rgb(0xFFFFFF)))
                                    .cursor_pointer()
                                    .window_control_area(WindowControlArea::Min)
                                    .child("—")
                                    .on_click(|_, window, _| window.minimize_window()),
                            )
                            .child(
                                div()
                                    .id("win-max")
                                    .w(px(30.0))
                                    .h(px(32.0))
                                    .rounded(px(6.0))
                                    .flex()
                                    .items_center()
                                    .justify_center()
                                    .text_xs()
                                    .text_color(rgb(M3_TEXT))
                                    .hover(|s| s.bg(rgb(M3_SURFACE_3)).text_color(rgb(0xFFFFFF)))
                                    .cursor_pointer()
                                    .window_control_area(WindowControlArea::Max)
                                    .child("☐")
                                    .on_click(|_, window, _| window.zoom_window()),
                            )
                            .child(
                                div()
                                    .id("win-close")
                                    .w(px(30.0))
                                    .h(px(32.0))
                                    .rounded(px(6.0))
                                    .flex()
                                    .items_center()
                                    .justify_center()
                                    .text_xs()
                                    .text_color(rgb(M3_TEXT))
                                    .hover(|s| s.bg(rgb(0xF43F5E)).text_color(rgb(0xFFFFFF)))
                                    .cursor_pointer()
                                    .window_control_area(WindowControlArea::Close)
                                    .child("✕")
                                    .on_click(|_, window, _| window.remove_window()),
                            ),
                    ),
            )
    }

    fn open_audio(_: &mut Self, _: &mut Window, cx: &mut Context<Self>) {
        let pick = cx.prompt_for_paths(gpui::PathPromptOptions {
            files: true,
            directories: false,
            multiple: true,
            prompt: None,
        });
        cx.spawn(async move |this, cx| {
            if let Ok(Ok(Some(paths))) = pick.await {
                let _ = this.update(cx, |s, cx| s.run("import", paths, cx));
            }
        })
        .detach();
    }
    fn file_controls(&self, cx: &Context<Self>) -> gpui::Div {
        let mut head = row().gap_1().flex_shrink_0();
        if !self.busy {
            head = head.child(self.btn("Open", "open", None, cx, Self::open_audio));
            if let Some(source) = self.original.clone() {
                head = head.child(self.btn(
                    "Decode",
                    "decode",
                    self.decoded.is_none().then_some(ICE),
                    cx,
                    move |s, _, cx| {
                        let source = source.clone();
                        s.invalidate_review();
                        s.job("Decoding locally…", cx, move || {
                            let summary =
                                v8_bridge::decode_song_offline(&root(), &source, &output())?;
                            let paths: Vec<_> =
                                summary.stems.iter().map(|(_, p)| p.clone()).collect();
                            let rate = WasapiWavPlayer::output_rate()?;
                            let pcm = WasapiWavPlayer::decode_tracks(&paths, rate)?;
                            Ok(Done::Decoded(summary, pcm, rate))
                        });
                    },
                ));
            }
            if !self.paths.is_empty() {
                head = head.child(self.btn("Clear", "clear_session", None, cx, |s, _, _| {
                    s.clear_session();
                }));
            }
        }
        head
    }

    fn mix_controls(&self, cx: &Context<Self>) -> gpui::Div {
        let mut head = row().gap_1().flex_wrap().child(self.btn(
            "Waveform & analysis",
            "analysis",
            self.analysis.then_some(SELECTED),
            cx,
            |s, _, _| s.analysis = !s.analysis,
        ));
        if !self.busy {
            if let Some(parent) = self.parent.clone() {
                head =
                    head.child(
                        self.btn("Previous take", "previous", None, cx, move |s, _, cx| {
                            let dir = parent.clone();
                            s.job("Restoring take…", cx, move || {
                                Ok(Done::Loaded(session::load(&dir)?, false))
                            })
                        }),
                    )
            }
            if self.paths.len() == 1 {
                head = head.child(self.btn("Split stems", "split", None, cx, |s, _, cx| {
                    s.run("split", s.paths.clone(), cx)
                }));
            }
        }
        head
    }
    fn loop_controls(&self, mut head: gpui::Div, prefix: &str, cx: &Context<Self>) -> gpui::Div {
        if self.player.is_some() && self.preview.is_none() {
            head = head
                .child(self.btn(
                    "Set A",
                    format!("{prefix}-loop-a"),
                    self.loop_a.map(|_| SELECTED),
                    cx,
                    |s, _, _| {
                        s.set_section(s.player.as_ref().map(|p| p.progress()), s.loop_b);
                    },
                ))
                .child(self.btn(
                    "Set B",
                    format!("{prefix}-loop-b"),
                    self.loop_b.map(|_| SELECTED),
                    cx,
                    |s, _, _| {
                        s.set_section(s.loop_a, s.player.as_ref().map(|p| p.progress()));
                    },
                ));
            if self.loop_a.is_some() || self.loop_b.is_some() {
                head = head.child(self.btn(
                    if prefix == "study" {
                        "Clear A-B"
                    } else {
                        "Clear"
                    },
                    format!("{prefix}-loop-clear"),
                    None,
                    cx,
                    |s, _, _| s.set_section(None, None),
                ));
            }
        }
        head
    }
    fn section_active(&self) -> bool {
        self.preview.is_none() && self.loop_a.is_some() && self.loop_b.is_some()
    }
    fn set_section(&mut self, a: Option<f32>, b: Option<f32>) {
        if let (Some(a), Some(b)) = (a, b)
            && a >= b
        {
            self.status_line = "Set B after A.".into();
            return;
        }
        self.loop_a = a;
        self.loop_b = b;
        if let Some(player) = &self.player {
            player.set_loop_region(self.loop_a, self.loop_b);
        }
    }
    fn track(&self, i: usize, name: &str, color: u32, gain: f32, cx: &Context<Self>) -> gpui::Div {
        let t = &self.stems[i];
        let pos = self.player.as_ref().map_or(0., |p| p.progress());
        let bars = self.visual.stems[i].clone();
        let level = self
            .track_levels(i, gain)
            .into_iter()
            .fold(0_f32, f32::max)
            .min(1.);
        let mut buttons = row().gap_1();
        for (j, cap) in ["M", "S", "−", "+"].into_iter().enumerate() {
            if j == 3 {
                buttons = buttons.child(
                    m3_caption()
                        .w(px(43.))
                        .text_center()
                        .child(format!("{:+.0} dB", t.db)),
                );
            }
            buttons = buttons.child(self.btn(
                cap,
                format!("ch-{i}-{j}"),
                match j {
                    0 if t.mute => Some(M3_WARNING),
                    1 if t.solo => Some(ICE),
                    _ => None,
                },
                cx,
                move |s, _, _| {
                    if j < 2 {
                        s.toggle_pad(i, j == 1);
                    } else {
                        let ch = &mut s.stems[i];
                        ch.db = (ch.db + if j == 2 { -1. } else { 1. }).clamp(-60., 6.);
                        s.sync()
                    }
                },
            ));
        }
        let head = header(name, color)
            .cursor_pointer()
            .when(self.selected == i, |d| d.bg(rgb(SELECTED)))
            .hover(|d| d.bg(rgb(M3_SURFACE_3)))
            .on_mouse_down(
                MouseButton::Left,
                cx.listener(move |s, _, _, cx| {
                    s.selected = i;
                    cx.notify()
                }),
            )
            .child(buttons)
            .child(
                div()
                    .h(px(3.))
                    .bg(rgb(LCD))
                    .child(div().h_full().w(gpui::relative(level)).bg(rgb(M3_SUCCESS))),
            );
        let tint = if gain == 0. { 0x536076 } else { color };
        lane(
            head,
            viz::seekable(region(name, tint).flex_1(), cx).child(viz::region_plot(
                bars,
                if self.preview.is_none() { pos } else { -1. },
                tint,
            )),
        )
    }
    fn speed_button(
        &self,
        id: &'static str,
        caption: &'static str,
        cx: &Context<Self>,
    ) -> impl IntoElement {
        self.btn(
            caption,
            id,
            self.half_speed.then_some(SELECTED),
            cx,
            |s, _, _| {
                s.stop_preview();
                s.half_speed = !s.half_speed;
                if let Some(player) = &s.player {
                    player.set_half_speed(s.half_speed);
                }
            },
        )
    }

    fn study_bar(&self, study: &V8DecodeSummary, cx: &Context<Self>) -> gpui::Div {
        let midi = study.midi_path.clone();
        let dir = study.out_dir.clone();
        let mut passes = row().gap_1().flex_wrap().child(self.btn(
            "Open MIDI / Stems",
            "open-study",
            None,
            cx,
            move |_, _, _| {
                open_in_explorer(if midi.is_file() { &midi } else { &dir });
            },
        ));
        if study.separation_mode == "htdemucs_6s" {
            if !self.busy {
                let dir = study.out_dir.clone();
                passes = passes.child(self.btn(
                    "Instrumental Bed · 0 CU",
                    "study-bed",
                    None,
                    cx,
                    move |s, _, cx| {
                        let dir = dir.clone();
                        s.job("Exporting instrumental bed…", cx, move || {
                            let wav = v8_bridge::export_instrumental_bed_offline(&root(), &dir)?;
                            open_in_explorer(&wav);
                            Ok(Done::Message(
                                "Instrumental bed ready (0 CU, no vocals)".into(),
                            ))
                        });
                    },
                ));
            }
            for (name, roles) in [
                ("Low + Attacks", &["Bass", "Drums"][..]),
                ("Accompaniment", &["Guitar", "Piano", "Other"][..]),
                ("Vocals", &["Vocals"][..]),
                ("All Stems", &[][..]),
            ] {
                let selected = self
                    .stems
                    .iter()
                    .all(|t| t.solo == roles.contains(&t.name.as_str()));
                passes = passes.child(self.btn(
                    name,
                    name,
                    selected.then_some(SELECTED),
                    cx,
                    move |s, _, _| {
                        s.stop_preview();
                        select_pass(&mut s.stems, roles);
                        s.sync();
                    },
                ));
            }
        } else {
            passes = passes.child(label("Mix only", M3_WARNING));
        }
        passes = passes.child(self.speed_button("half", "0.5× Half-Speed", cx));
        self.study_grid(study, passes, cx)
    }

    fn arrangement(&self, cx: &Context<Self>) -> gpui::Div {
        let studio = self.drawer.studio();
        let run = self.v8_summary.as_ref().filter(|_| studio);
        let (now, end) = self.player.as_ref().map_or((0., 0.), |p| p.position_secs());
        let pos = self.player.as_ref().map_or(0., |p| p.progress());
        let (num, den) = meter_parts(V8_METERS[self.v8_meter_idx]);
        let beats = num as f32 * 4. / den as f32;
        let bars = run
            .and_then(|r| r.sections.iter().map(|s| s.end_bar).max())
            .filter(|n| *n > 0)
            .unwrap_or_else(|| {
                if self.visual.bpm > 0. {
                    (end * self.visual.bpm as f32 / 60. / beats).ceil().max(1.) as u32
                } else {
                    16
                }
            });
        let mut body = viz::arrangement_grid(
            bars,
            (!self.paths.is_empty()).then_some(self.title.as_str()),
            cx,
        );
        if self.stems.is_empty() && self.decoded.is_none() {
            if let Some((run, path)) = run.and_then(|r| r.preview_wav.as_ref().map(|p| (r, p))) {
                body = body.child(self.preview_lane(run, path.clone(), cx));
            } else if run.is_none_or(|r| r.sections.is_empty()) {
                let card = col()
                    .items_center()
                    .rounded_xl()
                    .border_1()
                    .border_color(rgb(M3_OUTLINE))
                    .bg(graphite())
                    .shadow_lg()
                    .px_6()
                    .py_4()
                    .child(m3_title().child("Drop audio here"))
                    .child(m3_caption().child(
                        "WAV · MP3 · FLAC · OGG · OPUS · M4A · AIFF · AIF · AAC · WMA · WEBM · MP4",
                    ))
                    .when(!self.busy, |d| {
                        d.child(self.btn("Open Audio", "drop-open", None, cx, Self::open_audio))
                    })
                    .when(self.drawer == Drawer::Ai && !self.v8_runs.is_empty(), |d| {
                        d.child(m3_caption().child("Find previous runs in History"))
                    });
                return body.child(
                    col()
                        .flex_grow(1.)
                        .min_h(px(180.))
                        .justify_center()
                        .items_center()
                        .child(card),
                );
            }
        }
        for (i, gain) in gains(&self.stems).into_iter().enumerate() {
            body = body.child(self.track(
                i,
                self.track_name(i),
                console::role(self.track_name(i)).0,
                gain,
                cx,
            ));
        }
        if let Some(run) = run.filter(|r| !r.sections.is_empty()) {
            body = body.child(self.score_lanes(run, bars));
        }
        if self.preview.is_none()
            && let (Some(a), Some(b)) = (self.loop_a, self.loop_b)
        {
            body = body.child(viz::loop_band(a, b));
        }
        if !studio && !self.stems.is_empty() && self.analysis {
            body = body
                .child(self.waveform(cx, pos, end))
                .child(self.graphs(now, pos, cx));
        }
        if let Some(p) = self.transport() {
            body = body.child(viz::playhead(p.progress()));
        }
        body
    }
    fn export_panel(&self, cx: &Context<Self>) -> gpui::Div {
        if self.stems.is_empty() {
            return m3_body().child("Open audio to export a mix.");
        }
        row()
            .flex_wrap()
            .child(m3_caption().child("24-bit WAV  ·  48 kHz  ·  −1 dBTP ceiling"))
            .child(div().flex_1())
            .child(self.btn(
                "−14 LUFS",
                "stream",
                (!self.club).then_some(SELECTED),
                cx,
                |s, _, _| s.club = false,
            ))
            .child(self.btn(
                "−9 LUFS",
                "club",
                self.club.then_some(SELECTED),
                cx,
                |s, _, _| s.club = true,
            ))
            .when(!self.busy, |d| {
                d.child(self.btn(
                    "Export WAV + REAPER project",
                    "export",
                    None,
                    cx,
                    |s, _, cx| s.run("export", s.paths.clone(), cx),
                ))
            })
    }

    fn dock(&self, window: &Window, cx: &Context<Self>) -> gpui::Div {
        self.drawer_panel(window, cx).child(
            row()
                .px_4()
                .h(px(30.))
                .bg(rgb(LCD))
                .child(
                    label(self.status_line.clone(), if self.busy { ICE } else { DIM })
                        .text_size(px(12.))
                        .flex_1()
                        .min_w_0()
                        .truncate(),
                )
                .when(self.preview.is_some(), |d| {
                    d.child(
                        self.btn("Close preview", "close-preview", None, cx, |s, _, _| {
                            s.stop_preview()
                        }),
                    )
                }),
        )
    }
}
fn header(name: &str, color: u32) -> gpui::Div {
    col()
        .gap_1()
        .justify_center()
        .flex_shrink_0()
        .h_full()
        .w(px(viz::TRACK_WIDTH))
        .px_2()
        .bg(rgb(HEADER))
        .border_l_4()
        .border_color(rgb(color))
        .child(
            label(name.to_owned(), M3_TEXT)
                .truncate()
                .font_weight(gpui::FontWeight::SEMIBOLD),
        )
}
fn lane(head: gpui::Div, content: gpui::Div) -> gpui::Div {
    row()
        .h(px(94.))
        .flex_shrink_0()
        .gap_0()
        .border_b_1()
        .border_color(rgb(0x2A2F3A))
        .child(head)
        .child(row().flex_1().min_w_0().h_full().child(content))
}
fn region(name: &str, color: u32) -> gpui::Div {
    col()
        .gap_0()
        .min_w_0()
        .overflow_hidden()
        .rounded_md()
        .border_1()
        .border_color(rgba((color << 8) | 0xc0))
        .bg(rgba((color << 8) | 0x2c))
        .child(
            label(name.to_owned(), LCD)
                .truncate()
                .font_weight(gpui::FontWeight::BOLD)
                .text_size(px(12.))
                .px_2()
                .h(px(20.))
                .bg(rgb(color).blend(rgba(0xffffff26))),
        )
}
fn led(name: &'static str, peak: f32) -> gpui::Div {
    let db = 20. * peak.max(0.001).log10();
    let mut strip = row()
        .gap(px(1.))
        .child(m3_caption().text_size(px(10.)).w(px(10.)).child(name));
    for i in 0..24 {
        let threshold = (i - 23) as f32 * 2.;
        let color = if threshold >= -2. {
            0xFF425C
        } else if threshold >= -10. {
            0xFFBC32
        } else {
            0x25F99D
        };
        strip = strip.child(
            div()
                .flex_1()
                .rounded(px(1.))
                .h(px(7.))
                .bg(rgba((color << 8) | if db >= threshold { 255 } else { 35 })),
        );
    }
    strip
}

// Probe unrecognized suffixes through the bundled decoder. Restrict its input
// to the supplied stream so a playlist cannot pull in external resources.
fn process_audio(mut job: Value) -> anyhow::Result<PathBuf> {
    use std::{os::windows::process::CommandExt, process::Command};
    struct Scratch(PathBuf);
    impl Drop for Scratch {
        fn drop(&mut self) {
            let _ = fs::remove_file(&self.0);
            if let Some(dir) = self.0.parent() {
                let _ = fs::remove_dir(dir);
            }
        }
    }
    let mut staged = Vec::new();
    if job["op"] == "import" {
        for entry in job["paths"].as_array_mut().into_iter().flatten() {
            let path = PathBuf::from(entry.as_str().unwrap_or_default());
            if session::audio_format(&path).is_some() {
                continue;
            }
            anyhow::ensure!(
                path.is_file() && path.metadata()?.len() <= 1 << 30,
                "Invalid or oversized audio file"
            );
            let dir = std::env::temp_dir().join(format!(
                "lyra-probe-{}-{}-{}",
                std::process::id(),
                std::time::SystemTime::now()
                    .duration_since(std::time::UNIX_EPOCH)?
                    .as_nanos(),
                staged.len()
            ));
            let wav = dir
                .join(
                    path.file_name()
                        .ok_or_else(|| anyhow::anyhow!("Missing filename"))?,
                )
                .with_extension("wav");
            fs::create_dir(&dir)?;
            staged.push(Scratch(wav.clone()));
            let status = Command::new(session::runtime().join("ffmpeg/ffmpeg.exe"))
                .creation_flags(0x08000000)
                .stdin(fs::File::open(&path)?)
                .args([
                    "-nostdin",
                    "-n",
                    "-v",
                    "error",
                    "-xerror",
                    "-protocol_whitelist",
                    "pipe",
                    "-i",
                    "pipe:0",
                    "-map",
                    "0:a:0",
                    "-vn",
                    "-t",
                    "601",
                    "-ac",
                    "2",
                    "-ar",
                    "44100",
                    "-c:a",
                    "pcm_f32le",
                ])
                .arg(&wav)
                .status()?;
            anyhow::ensure!(
                status.success(),
                "Could not decode audio in {}",
                path.display()
            );
            *entry = json!(wav);
        }
    }
    session::worker(job)
}
impl Render for LyraStudio {
    fn render(&mut self, window: &mut Window, cx: &mut Context<Self>) -> impl IntoElement {
        col()
            .gap_0()
            .size_full()
            .bg(rgb(M3_BG))
            .text_color(rgb(M3_TEXT))
            .font_family("Segoe UI")
            .track_focus(&self.focus)
            .on_drop(cx.listener(|s, paths: &ExternalPaths, _, cx| {
                if !s.busy {
                    let dropped = paths.paths();
                    if dropped.len() == 1
                        && dropped[0]
                            .extension()
                            .is_some_and(|e| e.eq_ignore_ascii_case("zip"))
                    {
                        let zip = dropped[0].clone();
                        s.job("Importing stem pack zip…", cx, move || {
                            Ok(Done::Message(session::import_stem_zip(zip)?))
                        });
                    } else {
                        s.run("import", dropped.to_vec(), cx);
                    }
                }
            }))
            .on_key_down(cx.listener(|s, e: &KeyDownEvent, w, cx| {
                let k = &e.keystroke;
                let editing =
                    !s.collapsed && s.drawer == Drawer::Ai && s.prompt_focus.is_focused(w);
                if k.modifiers == gpui::Modifiers::default()
                    && let Some(action) = panel_shortcut(&k.key, editing, e.is_held)
                {
                    match action {
                        PanelShortcut::Inspector => s.inspector = !s.inspector,
                        PanelShortcut::Drawer(tab) if tab == s.drawer && !s.collapsed => {
                            s.collapsed = true
                        }
                        PanelShortcut::Drawer(tab) => s.open_drawer(tab),
                    }
                    w.focus(&s.focus, cx);
                    cx.notify();
                    return;
                }
                if k.key == "escape" {
                    s.select_all = false;
                    s.mark = None;
                    w.focus(&s.focus, cx);
                    cx.notify();
                    return;
                }
                if transport_shortcut(&k.key, editing, e.is_held) {
                    s.toggle_play(cx);
                }
                if !editing || s.busy {
                    return;
                }
                let previous = s.text.clone();
                let char_len = s.text.chars().count();
                s.cursor = s.cursor.min(char_len);
                match k.key.as_str() {
                    "a" if k.modifiers.control => {
                        s.select_all = !s.text.is_empty();
                    }
                    "c" if k.modifiers.control => {
                        if !s.text.is_empty() {
                            cx.write_to_clipboard(gpui::ClipboardItem::new_string(s.text.clone()));
                        }
                    }
                    "x" if k.modifiers.control => {
                        if !s.text.is_empty() {
                            cx.write_to_clipboard(gpui::ClipboardItem::new_string(s.text.clone()));
                            s.text.clear();
                            s.cursor = 0;
                            s.select_all = false;
                        }
                    }
                    "v" if k.modifiers.control => {
                        if let Some(t) = cx.read_from_clipboard().and_then(|v| v.text()) {
                            s.insert_text(&t);
                        }
                    }
                    "left" => {
                        s.select_all = false;
                        s.cursor = s.cursor.saturating_sub(1);
                    }
                    "right" => {
                        s.select_all = false;
                        s.cursor = (s.cursor + 1).min(char_len);
                    }
                    "home" => {
                        s.select_all = false;
                        s.cursor = 0;
                    }
                    "end" => {
                        s.select_all = false;
                        s.cursor = char_len;
                    }
                    "backspace" => {
                        if s.select_all {
                            s.text.clear();
                            s.cursor = 0;
                            s.select_all = false;
                        } else if k.modifiers.control && s.cursor > 0 {
                            let chars: Vec<char> = s.text.chars().collect();
                            let mut pos = s.cursor;
                            while pos > 0 && chars[pos - 1].is_whitespace() {
                                pos -= 1;
                            }
                            while pos > 0 && !chars[pos - 1].is_whitespace() {
                                pos -= 1;
                            }
                            let a = char_to_byte(&s.text, pos);
                            let b = char_to_byte(&s.text, s.cursor);
                            s.text.replace_range(a..b, "");
                            s.cursor = pos;
                        } else if s.cursor > 0 {
                            let a = char_to_byte(&s.text, s.cursor - 1);
                            let b = char_to_byte(&s.text, s.cursor);
                            s.text.replace_range(a..b, "");
                            s.cursor -= 1;
                        }
                    }
                    "delete" => {
                        if s.select_all {
                            s.text.clear();
                            s.cursor = 0;
                            s.select_all = false;
                        } else if s.cursor < char_len {
                            let a = char_to_byte(&s.text, s.cursor);
                            let b = char_to_byte(&s.text, s.cursor + 1);
                            s.text.replace_range(a..b, "");
                        }
                    }
                    "enter" => s.primary_action(cx),
                    "space" => s.insert_text(" "),
                    _ if !k.modifiers.control && !k.modifiers.alt => {
                        if let Some(t) = &k.key_char {
                            s.insert_text(t);
                        }
                    }
                    _ => {}
                }
                if previous != s.text {
                    s.invalidate_review();
                }
                s.cursor = s.cursor.min(s.text.chars().count());
                cx.notify()
            }))
            .child(self.render_titlebar(window, cx))
            .child(
                row()
                    .gap_0()
                    .flex_1()
                    .min_h_0()
                    .when(self.inspector, |d| d.child(self.inspector_panel(cx)))
                    .child(
                        div()
                            .id(("arrangement", self.drawer.studio() as usize))
                            .flex()
                            .flex_col()
                            .flex_1()
                            .min_w_0()
                            .h_full()
                            .overflow_y_scroll()
                            .child(self.arrangement(cx).flex_shrink_0()),
                    ),
            )
            .child(self.dock(window, cx))
    }
}
fn main() {
    if let Some(file) = std::env::args_os()
        .nth(1)
        .filter(|_| std::env::args_os().nth(2).as_deref() == Some(std::ffi::OsStr::new("--render")))
    {
        if render_job(file.into()).is_err() {
            std::process::exit(1)
        }
        return;
    }
    tracing_subscriber::fmt()
        .with_env_filter("lyra=info")
        .init();

    gpui_platform::application().run(|cx: &mut App| {
        cx.activate(true);
        let bounds = Bounds::centered(None, gpui::size(px(1160.0), px(860.0)), cx);
        cx.open_window(
            WindowOptions {
                window_min_size: Some(gpui::size(px(1020.), px(620.))),
                window_bounds: Some(WindowBounds::Windowed(bounds)),
                titlebar: Some(gpui::TitlebarOptions {
                    title: Some("Lyra".into()),
                    appears_transparent: true,
                    ..Default::default()
                }),
                focus: true,
                show: true,
                ..Default::default()
            },
            |window, cx| {
                cx.new(|cx| {
                    cx.observe_window_visibility(window, |s: &mut LyraStudio, _, w, cx| {
                        s.visible = w.is_visible();
                        s.ensure_playback_tick(cx);
                        cx.notify()
                    })
                    .detach();
                    let studio = LyraStudio::new(cx);
                    window.focus(&studio.focus, cx);
                    studio
                })
            },
        )
        .detach();
    });
}

fn render_job(file: PathBuf) -> anyhow::Result<()> {
    let mut job: Value = serde_json::from_slice(&fs::read(&file)?)?;
    if job["op"] == "compose" {
        let parent = job["parent"].as_str().unwrap_or_default();
        anyhow::ensure!(
            parent
                .strip_prefix("session-")
                .is_some_and(|v| v.parse::<u128>().is_ok()),
            "Invalid session"
        );
        let bank = session::load(&root().join("exports").join(parent))?;
        let duration = bank
            .pcm
            .iter()
            .map(Vec::len)
            .max()
            .ok_or_else(|| anyhow::anyhow!("Session contains no audio tracks"))?
            as f64
            / bank.rate as f64;
        let tracks=bank.names.iter().zip(&bank.pcm).enumerate().map(|(i,(name,pcm))|json!({"number":i+1,"label":name,"energy":peaks(pcm).iter().map(|p|(p*100.).round() as i32).collect::<Vec<_>>()})).collect::<Vec<_>>();
        let render = json!({"op":"compose","title":bank.title,"names":bank.names,"out":output(),"paths":bank.paths,"before":job.get("before").and_then(Value::as_str).unwrap_or(parent),"parent":parent,"facts":{"title":bank.title,"duration":duration,"tracks":tracks},"range":[0,duration],"notes":bank.notes,"mix":vec![(0.,false,false);bank.paths.len()]});
        let brief = job["brief"].as_str().unwrap_or_default().to_string();
        drop(bank);
        let Done::Loaded(result, _) = session::compose(render, false, brief)? else {
            anyhow::bail!("Missing take")
        };
        fs::write(
            file.with_extension("result.json"),
            serde_json::to_vec(&json!({"folder":result.dir}))?,
        )?;
        return Ok(());
    }
    anyhow::ensure!(
        matches!(
            job["op"].as_str(),
            Some("arrange" | "split" | "import" | "export" | "inspect")
        ),
        "Unknown job"
    );
    let out = output();
    job["out"] = json!(out);
    let dir = session::worker(job.clone())?;
    if job["op"] != "export" && job["activate"] != false {
        fs::write(
            root().join("exports/current.txt"),
            dir.file_name()
                .ok_or_else(|| anyhow::anyhow!("Missing session folder name"))?
                .to_string_lossy()
                .as_bytes(),
        )?;
    }
    fs::write(
        file.with_extension("result.json"),
        serde_json::to_vec(&json!({"folder":dir}))?,
    )?;
    Ok(())
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn musical_position_follows_meter_and_tempo() {
        assert_eq!(bar_beat(0., 120., "4/4"), (1, 1));
        assert_eq!(bar_beat(1.99, 120., "4/4"), (1, 4));
        assert_eq!(bar_beat(2., 120., "4/4"), (2, 1));
        assert_eq!(bar_beat(4., 60., "3/4"), (2, 2));
        assert_eq!(bar_beat(1.5, 120., "6/8"), (2, 1));
    }
    #[test]
    fn panel_keys_leave_prompt_typing_alone() {
        use PanelShortcut::{Drawer as Open, Inspector};
        for (key, action) in [
            ("i", Inspector),
            ("x", Open(Drawer::Mixer)),
            ("p", Open(Drawer::Study)),
            ("a", Open(Drawer::Ai)),
            ("e", Open(Drawer::Export)),
        ] {
            assert!(panel_shortcut(key, false, false) == Some(action));
            assert!(panel_shortcut(key, true, false).is_none());
            assert!(panel_shortcut(key, false, true).is_none());
        }
    }
    #[test]
    fn space_toggles_once_only_outside_the_editor() {
        assert!(transport_shortcut("space", false, false));
        assert!(!transport_shortcut("space", true, false));
        assert!(!transport_shortcut("space", false, true));
        assert!(!transport_shortcut("enter", false, false));
    }

    #[test]
    fn every_decoder_key_and_meter_is_selectable() {
        for tonic in [
            "C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B",
        ] {
            for mode in ["Major", "Minor"] {
                let key = format!("{tonic} {mode}");
                let idx = option_index(&V8_KEYS, &key).expect("decoder key missing from picker");
                assert_eq!(V8_KEYS[idx], key);
            }
        }
        for meter in ["3/4", "4/4"] {
            assert!(option_index(&V8_METERS, meter).is_some());
        }
        assert_eq!(V8_KEYS[0], "E Minor");
        assert_eq!(option_index(&V8_KEYS, "H Minor"), None);
    }

    #[test]
    fn study_solos_switch_live_without_resetting_faders() {
        let mut tracks =
            ["Vocals", "Guitar", "Bass", "Drums", "Piano", "Other"].map(|name| StemChannel {
                name: name.into(),
                db: 0.,
                mute: false,
                solo: false,
            });
        tracks[2].mute = true;
        tracks[0].db = -6.;
        select_pass(&mut tracks, &["Bass", "Drums"]);
        assert_eq!(gains(&tracks), [0., 0., 1., 1., 0., 0.]);
        select_pass(&mut tracks, &["Guitar", "Piano", "Other"]);
        assert_eq!(gains(&tracks), [0., 1., 0., 0., 1., 1.]);
        select_pass(&mut tracks, &["Vocals"]);
        assert_eq!(gains(&tracks)[1..], [0.; 5]);
        select_pass(&mut tracks, &[]);
        assert_eq!(gains(&tracks)[1..], [1.; 5]);
        assert_eq!(tracks[0].db, -6.);
    }

    #[test]
    fn mute_and_solo_drive_the_bus() {
        let ch = StemChannel {
            name: "A".into(),
            db: 0.,
            solo: false,
            mute: false,
        };
        let mut stems = vec![ch.clone(), ch];
        stems[0].solo = true;
        assert_eq!(gains(&stems), vec![1., 0.]);
        stems[0].mute = true;
        assert_eq!(gains(&stems), vec![0., 1.]);
        stems[1].db = -6.;
        assert!((gains(&stems)[1] - 0.501187).abs() < 0.00001);
    }
}
