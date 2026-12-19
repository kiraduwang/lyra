#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]
mod session;
mod theme_m3;
mod viz;
use gpui::{
    App, Bounds, Context, ExternalPaths, FocusHandle, Image, ImageFormat, KeyDownEvent,
    MouseButton, ObjectFit, SharedString, Window, WindowBounds, WindowControlArea, WindowOptions,
    div, img, prelude::*, px, rgb, rgba,
};
use lyra_audio::WasapiWavPlayer;
use lyra_backend::v8_bridge::{self, V8RunRequest, V8RunSummary};
use serde_json::{Value, json};
use session::{output, root};
use std::{fs, io::Write, path::PathBuf, sync::Arc, time::Duration};
const LYRA_LOGO_PNG: &[u8] = include_bytes!("../assets/lyra-logo.png");
const WAVE_BARS: usize = 160;
const ICE: u32 = 0x78E6D0;
const DIM: u32 = 0xA5AEC7;
const LILAC: u32 = 0xBAAAFF;
const COLORS: [u32; 7] = [ICE, LILAC, 0xF7AC83, 0x7CC8FF, 0xE59AB7, 0xF4D680, 0x90B4CD];
const V8_PRESETS: [&str; 2] = ["opera_belico", "reggaeton_belico"];
const V8_METERS: [&str; 5] = ["3/4", "6/8", "4/4", "5/8", "7/8"];
const V8_KEYS: [&str; 6] = ["E Minor", "D Minor", "C Minor", "A Minor", "C Major", "G Major"];

#[derive(Clone, Copy, PartialEq, Eq)]
enum StudioMode {
    V8Studio,
    Create,
    Mix,
    Export,
}
#[derive(Clone)]
struct StemChannel {
    name: String,
    db: f32,
    solo: bool,
    mute: bool,
    peaks: Vec<f32>,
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
fn panel() -> gpui::Div {
    theme_m3::m3_card()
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
enum Done {
    Anchor(Value),
    Blueprint(String),
    Imported(String, Option<Value>),
    Loaded(session::Session, bool),
    Message(String),
    Voice(String),
    Plan(usize, f32),
    Applied(usize, f32),
    V8Complete(V8RunSummary),
    V8Approved(V8RunSummary),
}
struct LyraStudio {
    visual: Arc<viz::Data>,
    scope: viz::Scope,
    visible: bool,
    mode: StudioMode,
    playing: bool,
    loop_on: bool,
    tick_running: bool,
    logo_img: Arc<Image>,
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
    text: String,
    enabled: bool,
    proposal: Option<(usize, f32)>,
    club: bool,
    show_notes: bool,
    paid: bool,
    requests: u32,
    blueprint: String,
    parent: Option<PathBuf>,
    anchor: Option<Value>,
    sketch_mode: bool,
    cursor: usize,
    select_all: bool,
    v8_preset_idx: usize,
    v8_meter_idx: usize,
    v8_key_idx: usize,
    v8_summary: Option<V8RunSummary>,
    v8_runs: Vec<V8RunSummary>,
}
impl LyraStudio {
    fn new(cx: &mut Context<Self>) -> Self {
        let mut me = Self {
            visual: Default::default(),
            scope: Default::default(),
            visible: true,
            mode: StudioMode::Create,
            playing: false,
            loop_on: false,
            tick_running: false,
            logo_img: Arc::new(Image::from_bytes(ImageFormat::Png, LYRA_LOGO_PNG.to_vec())),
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
            text: String::new(),
            enabled: false,
            proposal: None,
            club: false,
            show_notes: false,
            paid: false,
            requests: 0,
            blueprint: String::new(),
            parent: None,
            anchor: session::load_default_anchor(),
            sketch_mode: true,
            cursor: 0,
            select_all: false,
            v8_preset_idx: 0,
            v8_meter_idx: 0,
            v8_key_idx: 0,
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
        cx.spawn(async move|this,cx|{
 let result=cx.background_executor().spawn(async move{task()}).await;
 let _=this.update(cx,|s,cx|{
 s.busy=false;
 match result{
 Err(err)=>{
 let detail=format!("{err:#}");
 let _=fs::write(root().join("exports/last_error.log"),format!("{detail}\n"));
 let friendly=match s.status_line.as_ref(){
 "Listening for 10 seconds, then transcribing locally…"=>"Check the microphone and offline Whisper model.",
 "Extracting reference blueprint…"=>"Could not analyze that reference track. Choose a clean WAV, OPUS, FLAC, or MP3.",
 "Composing original song with Astra 6.3 + REAPER…"=>"Compose failed",
 "Revising score with Astra 6.3 + REAPER…"=>"Revise failed",
 "Importing stem pack zip…"=>"Import zip failed",
 "Composing with Astra 6.3…"=>"No new take. Check sign-in and the brief.",
 "Asking Astra…"=>"Check ChatGPT sign-in or API provider.",
 "Sending level to REAPER…"=>"Check the REAPER bridge and matching track name.",
 "Mastering…"=>"Check the mix for silence, short audio or a failed peak check.",
 _=>"Load failed"};
 let short_err:String=detail.lines().next().unwrap_or("").chars().take(70).collect();
 s.status_line=if short_err.is_empty(){friendly.into()}else{format!("{friendly}: {short_err}").into()};
 }
 Ok(Done::Loaded(bank,mix))=>{
 let tracks=bank.names.iter().zip(&bank.pcm).map(|(name,data)|StemChannel{name:name.clone(),db:0.,solo:false,mute:false,peaks:peaks(data)}).collect();
 s.player=None;
 match WasapiWavPlayer::comparison(bank.pcm,bank.rate,bank.reference,bank.visual.bpm){
 Ok(p)=>{s.visual=bank.visual;s.scope=viz::Scope::default();p.set_loop(s.loop_on);s.player=Some(p);s.playing=false;s.stems=tracks;s.selected=0;s.blueprint.clear();s.notes=bank.notes;s.dir=bank.dir;s.paths=bank.paths;s.title=bank.title;s.mark=None;s.text.clear();s.cursor=0;s.select_all=false;s.proposal=None;s.show_notes=false;
 if let Ok(data)=fs::read(s.dir.join("mix.json"))&& let Ok(saved)=serde_json::from_slice::<Vec<(f32,bool,bool)>>(&data){for (t,(db,solo,mute)) in s.stems.iter_mut().zip(saved){t.db=db.clamp(-60.,6.);t.solo=solo;t.mute=mute}}
 s.sync();
 s.mode=if mix{StudioMode::Mix}else{StudioMode::Create};
 s.status_line="Ready   ·   Click to seek. Right-click to mark a passage.".into();
 s.parent=None;
 if let Ok(raw)=fs::read(s.dir.join("take.json"))
 && let Ok(take)=serde_json::from_slice::<Value>(&raw){
 if let Some(parent)=take["parent"].as_str().filter(|v|v.strip_prefix("session-").is_some_and(|id|id.parse::<u128>().is_ok())){
 s.parent=Some(root().join("exports").join(parent));
 }
 s.blueprint=take["score"]["blueprint"].as_str().unwrap_or_default().to_owned();
 s.status_line=take["score"]["summary"].as_str().unwrap_or("New take ready. Press Play.").chars().take(115).collect::<String>().into();
 if let (Some(p),Some(start))=(&s.player,take["range"][0].as_f64()){p.seek_fraction(start as f32/p.position_secs().1)}
 }
 if std::env::var_os("LYRA_AUDITION").is_none() && let Some(n)=s.dir.file_name(){let _=fs::write(root().join("exports/current.txt"),n.to_string_lossy().as_bytes());}
 }
 Err(_)=>s.status_line="Could not start WASAPI.".into()}
 }
 Ok(Done::Anchor(bp))=>{
  let slug=bp["slug"].as_str().unwrap_or("reference").to_owned();
  let key=bp["estimated_key"].as_str().unwrap_or("").to_owned();
  let bpm=bp["estimated_bpm"].as_f64().unwrap_or(0.);
  let bars=bp["total_bars"].as_u64().unwrap_or(0);
  s.anchor=Some(bp);
  s.status_line=format!("Anchor locked: {slug} · {key} · {bpm:.0} BPM · {bars} bars").into();
 }
 Ok(Done::Imported(msg,bp))=>{
  if let Some(a)=bp{s.anchor=Some(a)}
  s.status_line=msg.into();
 }
 Ok(Done::Blueprint(t))=>{if s.enabled{s.blueprint=t;s.status_line="Blueprint ready. Review the plan above.".into()}}
 Ok(Done::Message(t))=>s.status_line=t.into(),
 Ok(Done::Voice(t))=>{s.text.push_str(&t);s.cursor=s.text.chars().count();s.select_all=false;s.status_line="Review your transcript and save or send it.".into();}
 Ok(Done::Plan(i,db))=>{if s.enabled{s.proposal=Some((i,db));s.status_line="Review the level before applying it.".into();}}
 Ok(Done::Applied(i,db))=>{s.stems[i].db=db;s.sync();s.status_line="Level applied in REAPER and Lyra.".into();s.proposal=None;}
 Ok(Done::V8Complete(summary))=>{
  let score = summary.overall_score;
  let passed = summary.passed;
  s.v8_summary = Some(summary);
  s.v8_runs = v8_bridge::list_v8_runs(&root().join("exports/v8_runs"));
  s.mode = StudioMode::V8Studio;
  s.status_line = format!("Lyra V8 complete (0 CU) · Score {score:.1}/100 · {}", if passed { "PASS" } else { "CHECK" }).into();
 }
 Ok(Done::V8Approved(summary))=>{
  s.v8_summary = Some(summary);
  s.v8_runs = v8_bridge::list_v8_runs(&root().join("exports/v8_runs"));
  s.status_line = "Hook approved atomically in session_graph.json (Record Finisher unlocked).".into();
 }
 }
 cx.notify()
 });
 }).detach()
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
    fn clear_session(&mut self) {
        self.playing = false;
        self.player = None;
        self.visual = Default::default();
        self.scope = Default::default();
        self.stems.clear();
        self.paths.clear();
        self.dir = PathBuf::new();
        self.title = "New session".into();
        self.notes.clear();
        self.mark = None;
        self.text.clear();
        self.cursor = 0;
        self.select_all = false;
        self.proposal = None;
        self.blueprint.clear();
        self.parent = None;
        self.show_notes = false;
        self.selected = 0;
        self.mode = StudioMode::Create;
        let _ = fs::remove_file(root().join("exports/current.txt"));
        self.status_line = "Session cleared. Drop audio/zip or click Enable Astra -> Compose song.".into();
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
        let metadata: Value = fs::read(self.dir.join("session.json"))
            .ok()
            .and_then(|b| serde_json::from_slice(&b).ok())
            .unwrap_or_default();
        let job = json!({"op":op,"names":metadata["names"],"bpm":metadata["bpm"],"regions":metadata["regions"].as_array().cloned().unwrap_or_default(),"paths":paths,"out":output(),"title":if op=="arrange"{"Vesper II   ·   138 BPM   /   D minor"}else if op=="split"{&self.title}else{&title},"gains":gains(&self.stems),"target":if self.club{-9}else{-14}});
        self.job(
            match op {
                "export" => "Mastering…",
                "arrange" => "Isolating both tracks and arranging the 138 BPM version…",
                "split" => "Separating six stems and Ghost Air locally…",
                _ => "Loading audio…",
            },
            cx,
            move || {
                let dir = session::worker(job)?;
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
    fn replay(&mut self, cx: &mut Context<Self>) {
        if let Some((a, b)) = self.mark
            && let Some(p) = &self.player
        {
            p.audition(
                a as f32 / WAVE_BARS as f32,
                (b + 1) as f32 / WAVE_BARS as f32,
            );
            self.playing = true;
            self.ensure_playback_tick(cx);
        }
    }
    fn range(&self) -> (f32, f32) {
        let (a, b) = self.mark.unwrap_or((0, WAVE_BARS - 1));
        let step = self.player.as_ref().map_or(0., |p| p.position_secs().1) / WAVE_BARS as f32;
        (a as f32 * step, (b + 1) as f32 * step)
    }
    fn save(&mut self) {
        if self.busy || self.paths.is_empty() {
            return;
        }
        if self.mark.is_none() && self.text.trim().is_empty() {
            self.status_line = "Select a passage or write a note.".into();
            return;
        }
        let (a, b) = self.range();
        let v = json!({"track":self.stems[self.selected].name,"from":a,"to":b,"decision":if self.keep{"Keep"}else{"Rework"},"note":self.text.trim()});
        if fs::OpenOptions::new()
            .append(true)
            .create(true)
            .open(self.dir.join("notes.jsonl"))
            .and_then(|mut f| writeln!(f, "{v}"))
            .is_ok()
        {
            self.notes.push(v);
            self.text.clear();
            self.cursor = 0;
            self.select_all = false;
            self.mark = None;
            self.status_line = "Saved locally. Open Notes to revisit the passage.".into()
        } else {
            self.status_line = "Could not save note.".into()
        }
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
        let room = 1200usize.saturating_sub(len);
        let trimmed: String = clean.chars().take(room).collect();
        let added = trimmed.chars().count();
        self.text.insert_str(byte_idx, &trimmed);
        self.cursor = idx + added;
    }
    fn compose_take(&mut self, cx: &mut Context<Self>) {
        if self.busy || !self.enabled || self.proposal.is_some() || self.paths.is_empty() {
            return;
        }
        if self.mark.is_some() && self.keep {
            self.status_line = "Save this Keep note or select Rework to compose here.".into();
            return;
        }
        if self.paid && self.requests >= 10 {
            self.status_line = "Paid request limit reached.".into();
            return;
        }
        let Some(player) = &self.player else { return };
        let duration = player.position_secs().1;
        let selected = self.range();
        let tracks:Vec<_>=self.stems.iter().enumerate().map(|(i,t)|{
            let energy=t.peaks.iter().map(|v|(v*100.).round() as i32).collect::<Vec<_>>();
            json!({"number":i+1,"label":t.name,"energy":energy,"db":t.db,"mute":t.mute,"solo":t.solo})
        }).collect();
        let mix = self
            .stems
            .iter()
            .map(|t| (t.db, t.solo, t.mute))
            .collect::<Vec<_>>();
        let job = json!({"op":"compose","out":output(),"title":self.title,"paths":self.paths,
            "names":self.stems.iter().map(|t|&t.name).collect::<Vec<_>>(),"parent":self.dir.file_name().unwrap().to_string_lossy(),
            "facts":{"title":self.title,"duration":duration,"tracks":tracks,"focus_track":self.selected+1},
            "range":selected,"notes":self.notes,"mix":mix});
        let brief = if self.text.trim().is_empty() {
            "Fuse these parts into a fresh take. Give the lead and answer room, build a contrasting breakdown, and transform the returning hook. Prioritize saved Rework feedback.".to_owned()
        } else {
            self.text.clone()
        };
        let paid = self.paid;
        if paid {
            self.requests += 1
        }
        self.job("Composing with Astra 6.3…", cx, move || {
            session::compose(job, paid, brief)
        })
    }
    fn compose_song(&mut self, cx: &mut Context<Self>) {
        if self.busy || !self.enabled || self.proposal.is_some() {
            return;
        }
        if self.paid && self.requests >= 10 {
            self.status_line = "Paid request limit reached.".into();
            return;
        }
        let before = self
            .dir
            .file_name()
            .map(|n| n.to_string_lossy().into_owned())
            .filter(|s| s.starts_with("session-"));
        let anchor = self.anchor.clone();
        let brief = if self.text.trim().is_empty() {
            "Compose a new original battle/epic song fusing our ripped vocal and instrumental stems in exports/stems with real acoustic sfizz.vst3 orchestra and studio drums, anchored to the pacing and climax of our reference track.".to_owned()
        } else {
            self.text.clone()
        };
        let sketch_mode = self.sketch_mode;
        let paid = self.paid;
        if paid {
            self.requests += 1
        }
        self.job("Composing original song with Astra 6.3 + REAPER…", cx, move || {
            session::compose_song(paid, brief, sketch_mode, anchor, before)
        })
    }
    fn revise_song(&mut self, cx: &mut Context<Self>) {
        if self.busy || !self.enabled || self.proposal.is_some() || !self.dir.join("score.json").is_file() {
            return;
        }
        if self.paid && self.requests >= 10 {
            self.status_line = "Paid request limit reached.".into();
            return;
        }
        let before = self
            .dir
            .file_name()
            .map(|n| n.to_string_lossy().into_owned())
            .filter(|s| s.starts_with("session-"));
        let current_dir = self.dir.clone();
        let notes = self.notes.clone();
        let anchor = self.anchor.clone();
        let brief = if self.text.trim().is_empty() {
            "Fix the weakest 3 passages and saved Rework feedback while preserving Keep bars unchanged.".to_owned()
        } else {
            self.text.clone()
        };
        let paid = self.paid;
        if paid {
            self.requests += 1
        }
        self.job("Revising score with Astra 6.3 + REAPER…", cx, move || {
            session::revise_song(paid, brief, current_dir, notes, anchor, before)
        })
    }
    fn send(&mut self, blueprint: bool, cx: &mut Context<Self>) {
        if self.busy || !self.enabled || self.paths.is_empty() {
            return;
        }
        if self.text.trim().is_empty() || (self.paid && self.requests >= 10) {
            self.status_line = "Enter a brief. Maximum ten requests per session.".into();
            return;
        }
        if self.paid {
            self.requests += 1;
        }
        let paid = self.paid;
        let text = self.text.clone();
        let names = self.stems.iter().map(|s| s.name.clone()).collect();
        let notes = self.notes.clone();
        self.job("Asking Astra…", cx, move || {
            session::plan(
                paid,
                blueprint,
                text,
                names,
                notes,
                &mut lyra_core::SpendGuard::new(0.02),
            )
        })
    }
    fn btn(
        &self,
        name: impl Into<SharedString>,
        id: impl Into<SharedString>,
        accent: Option<u32>,
        cx: &Context<Self>,
        f: impl Fn(&mut Self, &mut Window, &mut Context<Self>) + 'static,
    ) -> impl IntoElement {
        let id: SharedString = id.into();
        div()
            .id(id)
            .flex()
            .items_center()
            .justify_center()
            .h(px(32.))
            .px_3()
            .flex_shrink_0()
            .rounded_md()
            .cursor_pointer()
            .bg(rgb(accent.unwrap_or(0x22293B)))
            .text_color(rgb(if accent.is_some() { 0x101421 } else { 0xE8EBF7 }))
            .hover(move |d| d.bg(rgb(if accent.is_some() { 0xCBF4EE } else { 0x36415C })))
            .text_size(px(13.))
            .font_weight(gpui::FontWeight::MEDIUM)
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
                        if let Some(p) = &mut studio.player {
                            studio.scope.poll(p)
                        }
                        let still_playing = studio
                            .player
                            .as_ref()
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
        let Some(ref p) = self.player else {
            self.playing = false;
            self.status_line = "No audio file loaded".into();
            cx.notify();
            return;
        };
        self.playing = !self.playing;
        p.set_playing(self.playing);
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

    fn render_titlebar(&mut self, cx: &mut Context<Self>) -> impl IntoElement {
        let mode = self.mode;
        div()
            .h(px(40.0))
            .w_full()
            .bg(rgb(0x0D1018))
            .border_b_1()
            .border_color(rgb(0x22293B))
            .px(px(14.0))
            .flex()
            .items_center()
            .justify_between()
            .child(
                div()
                    .flex()
                    .items_center()
                    .gap(px(8.0))
                    .window_control_area(WindowControlArea::Drag)
                    .child(
                        img(self.logo_img.clone())
                            .w(px(20.0))
                            .h(px(20.0))
                            .rounded(px(5.0))
                            .object_fit(ObjectFit::Cover),
                    )
                    .child(
                        div()
                            .text_sm()
                            .font_weight(gpui::FontWeight::SEMIBOLD)
                            .text_color(rgb(0xF8FAFC))
                            .child("LYRA"),
                    ),
            )
            .child(
                div()
                    .flex()
                    .items_center()
                    .gap(px(4.0))
                    .p(px(3.0))
                    .rounded(px(12.0))
                    .bg(rgb(theme_m3::M3_SURFACE_1))
                    .border_1()
                    .border_color(rgb(theme_m3::M3_OUTLINE_SOFT))
                    .child(self.mode_tab(
                        "V8 Studio",
                        StudioMode::V8Studio,
                        mode == StudioMode::V8Studio,
                        cx,
                    ))
                    .child(self.mode_tab(
                        "Create",
                        StudioMode::Create,
                        mode == StudioMode::Create,
                        cx,
                    ))
                    .child(self.mode_tab("Mix", StudioMode::Mix, mode == StudioMode::Mix, cx))
                    .child(self.mode_tab(
                        "Export",
                        StudioMode::Export,
                        mode == StudioMode::Export,
                        cx,
                    )),
            )
            .child(
                div()
                    .flex()
                    .items_center()
                    .gap(px(4.0))
                    .child(
                        div()
                            .id("win-min")
                            .w(px(32.0))
                            .h(px(26.0))
                            .rounded(px(6.0))
                            .flex()
                            .items_center()
                            .justify_center()
                            .text_xs()
                            .text_color(rgb(0xCBD5E1))
                            .hover(|s| s.bg(rgb(0x1E2538)).text_color(rgb(0xFFFFFF)))
                            .cursor_pointer()
                            .window_control_area(WindowControlArea::Min)
                            .child("—")
                            .on_click(|_, window, _| window.minimize_window()),
                    )
                    .child(
                        div()
                            .id("win-max")
                            .w(px(32.0))
                            .h(px(26.0))
                            .rounded(px(6.0))
                            .flex()
                            .items_center()
                            .justify_center()
                            .text_xs()
                            .text_color(rgb(0xCBD5E1))
                            .hover(|s| s.bg(rgb(0x1E2538)).text_color(rgb(0xFFFFFF)))
                            .cursor_pointer()
                            .window_control_area(WindowControlArea::Max)
                            .child("☐")
                            .on_click(|_, window, _| window.zoom_window()),
                    )
                    .child(
                        div()
                            .id("win-close")
                            .w(px(32.0))
                            .h(px(26.0))
                            .rounded(px(6.0))
                            .flex()
                            .items_center()
                            .justify_center()
                            .text_xs()
                            .text_color(rgb(0xCBD5E1))
                            .hover(|s| s.bg(rgb(0xF43F5E)).text_color(rgb(0xFFFFFF)))
                            .cursor_pointer()
                            .window_control_area(WindowControlArea::Close)
                            .child("✕")
                            .on_click(|_, window, _| window.remove_window()),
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
            .px(px(16.0))
            .py(px(4.0))
            .rounded(px(7.0))
            .bg(if active {
                rgb(0x22293B)
            } else {
                rgba(0x00000000)
            })
            .text_color(if active { rgb(0xFFFFFF) } else { rgb(0x94A3B8) })
            .text_xs()
            .font_weight(if active {
                gpui::FontWeight::SEMIBOLD
            } else {
                gpui::FontWeight::NORMAL
            })
            .cursor_pointer()
            .child(label)
            .on_click(cx.listener(move |this, _, _, cx| {
                this.mode = target;
                cx.notify();
            }))
    }

    fn render_level_bar(&self, label: &'static str, level: f32) -> impl IntoElement {
        let pct = level.clamp(0.0, 1.0);
        let fill_color = if pct > 0.85 {
            rgb(0xF43F5E)
        } else if pct > 0.60 {
            rgb(0xFBBF24)
        } else {
            rgb(0x38BDF8)
        };
        div()
            .flex()
            .items_center()
            .gap(px(10.0))
            .child(
                div()
                    .w(px(14.0))
                    .text_xs()
                    .text_color(rgb(0x94A3B8))
                    .child(label),
            )
            .child(
                div()
                    .flex_1()
                    .h(px(8.0))
                    .rounded(px(4.0))
                    .bg(rgb(0x0B0D14))
                    .border_1()
                    .border_color(rgb(0x1E2538))
                    .overflow_hidden()
                    .child(div().h_full().w(gpui::relative(pct)).bg(fill_color)),
            )
    }

    fn stage(&self, cx: &Context<Self>) -> gpui::Div {
        let p = self.player.as_ref();
        let pos = p.map_or(0., |p| p.progress());
        let (now, end) = p.map_or((0., 0.), |p| p.position_secs());
        let (l, r) = p.map_or((0., 0.), |p| p.live_levels());
        let mut head = row().child(
            col()
                .gap_1()
                .flex_1()
                .min_w_0()
                .child(label(
                    match self.mode {
                        StudioMode::V8Studio => "LYRA V8    /    MATERIAL 3 STUDIO (0 CU)",
                        StudioMode::Create => "CREATE    /    SESSION",
                        StudioMode::Mix => "MIX    /    LIVE",
                        StudioMode::Export => "EXPORT    /    STEREO MASTER",
                    },
                    ICE,
                ))
                .child(
                    div()
                        .text_size(px(26.))
                        .font_weight(gpui::FontWeight::SEMIBOLD)
                        .truncate()
                        .child(self.title.clone()),
                ),
        );
        if !self.busy {
            head = head.child(self.btn("Open audio", "open", None, cx, |s, _, cx| {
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
                s.status_line = "Choose files together to open a new session.".into();
            }));
            if !self.paths.is_empty() {
                head = head.child(self.btn("Clear session", "clear_session", None, cx, |s, _, _| {
                    s.clear_session();
                }));
            }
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
            if self.paths.len() == 2 && self.mode == StudioMode::Create && !self.enabled {
                head = head.child(self.btn(
                    "Vesper preset   ·   138 BPM",
                    "fuse",
                    Some(ICE),
                    cx,
                    |s, _, cx| s.run("arrange", s.paths.clone(), cx),
                ));
            }
            if self.paths.len() == 1 && self.mode == StudioMode::Create {
                head = head.child(self.btn("Split stems", "split", Some(ICE), cx, |s, _, cx| {
                    s.run("split", s.paths.clone(), cx)
                }));
            }
        }
        if let Some(p) = &self.player {
            let bpm = f64::from_bits(p.bpm.load(std::sync::atomic::Ordering::Acquire));
            head = head
                .child(label(
                    if bpm > 0. {
                        format!("{bpm:.0} BPM   /   1.00×")
                    } else {
                        "1.00×".into()
                    },
                    ICE,
                ))
                .child(label(format!("{now:06.2}  /  {end:06.2} s"), DIM).font_family("Consolas"));
        }
        let mut v = col().flex_1().min_h_0().gap_2().child(head).child(
            div()
                .h(px(2.))
                .bg(rgb(0x21283c))
                .child(div().bg(rgb(ICE)).h_full().w(gpui::relative(pos))),
        );
        if self.paths.is_empty() {
            return v.child(
                panel()
                    .flex_1()
                    .items_center()
                    .justify_center()
                    .child(div().text_2xl().child("Start with your recordings"))
                    .child(label(
                        "Drop audio here or use Open audio. Select several files together to mix.",
                        DIM,
                    ))
                    .child(label(
                        "WAV    FLAC    MP3    M4A    OGG    OPUS    AIFF",
                        ICE,
                    )),
            );
        }
        match self.mode {
            StudioMode::V8Studio => {
                let preset = V8_PRESETS[self.v8_preset_idx % V8_PRESETS.len()];
                let meter = V8_METERS[self.v8_meter_idx % V8_METERS.len()];
                let key = V8_KEYS[self.v8_key_idx % V8_KEYS.len()];
                let ref_hint = self
                    .paths
                    .first()
                    .and_then(|p| p.file_name())
                    .and_then(|n| n.to_str())
                    .unwrap_or("Drop a reference WAV anywhere on the window");

                let controls = theme_m3::m3_card()
                    .child(
                        row()
                            .justify_between()
                            .child(
                                div()
                                    .text_size(px(16.))
                                    .text_color(rgb(theme_m3::M3_TEXT))
                                    .child("Unified V8 Dissector + Physical Acoustic Preview"),
                            )
                            .child(theme_m3::m3_chip(
                                "0 CU Local · Zero REAPER Required",
                                theme_m3::M3_SUCCESS,
                                theme_m3::M3_OUTLINE,
                            )),
                    )
                    .child(label(
                        format!("Reference (analysis only): {ref_hint}"),
                        theme_m3::M3_TEXT_MUTED,
                    ))
                    .child(
                        row()
                            .flex_wrap()
                            .child(self.btn(
                                &format!("Preset: {preset}"),
                                "v8-preset",
                                Some(theme_m3::M3_PRIMARY),
                                cx,
                                |s, _, cx| {
                                    s.v8_preset_idx = (s.v8_preset_idx + 1) % V8_PRESETS.len();
                                    cx.notify();
                                },
                            ))
                            .child(self.btn(
                                &format!("Meter: {meter}"),
                                "v8-meter",
                                Some(theme_m3::M3_PRIMARY),
                                cx,
                                |s, _, cx| {
                                    s.v8_meter_idx = (s.v8_meter_idx + 1) % V8_METERS.len();
                                    cx.notify();
                                },
                            ))
                            .child(self.btn(
                                &format!("Key: {key}"),
                                "v8-key",
                                Some(theme_m3::M3_PRIMARY),
                                cx,
                                |s, _, cx| {
                                    s.v8_key_idx = (s.v8_key_idx + 1) % V8_KEYS.len();
                                    cx.notify();
                                },
                            ))
                            .when(!self.busy && !self.paths.is_empty(), |d| {
                                d.child(self.btn(
                                    "Run Lyra V8 Pipeline (0 CU)",
                                    "v8-run",
                                    Some(theme_m3::M3_SUCCESS),
                                    cx,
                                    |s, _, cx| {
                                        let Some(ref_wav) = s.paths.first().cloned() else {
                                            return;
                                        };
                                        let preset_s = V8_PRESETS[s.v8_preset_idx % V8_PRESETS.len()].to_string();
                                        let meter_s = V8_METERS[s.v8_meter_idx % V8_METERS.len()].to_string();
                                        let key_s = V8_KEYS[s.v8_key_idx % V8_KEYS.len()].to_string();
                                        let title_s = if s.title.trim().is_empty() || s.title == "New session" {
                                            "Lyra V8 Original".to_string()
                                        } else {
                                            s.title.clone()
                                        };
                                        let ns = std::time::SystemTime::now()
                                            .duration_since(std::time::UNIX_EPOCH)
                                            .map(|d| d.as_nanos())
                                            .unwrap_or(0);
                                        let out_dir = root().join("exports/v8_runs").join(format!("v8_{ns}"));
                                        let repo = root();
                                        s.job("Running Lyra V8 Dissector + Recomposer + Preview Synth (0 CU)…", cx, move || {
                                            let req = V8RunRequest {
                                                reference_wav: ref_wav,
                                                out_dir,
                                                title: title_s,
                                                preset_id: preset_s,
                                                target_key: Some(key_s),
                                                target_meter: Some(meter_s),
                                                target_bpm: None,
                                                max_preview_sec: Some(12.0),
                                            };
                                            Ok(Done::V8Complete(v8_bridge::run_v8_pipeline_offline(&repo, &req)?))
                                        });
                                    },
                                ))
                            }),
                    );
                v = v.child(controls);

                if let Some(summary) = self.v8_summary.clone() {
                    let mut axes_card = theme_m3::m3_card().child(
                        row()
                            .justify_between()
                            .child(
                                div()
                                    .text_size(px(15.))
                                    .text_color(rgb(theme_m3::M3_TEXT))
                                    .child(format!("6-Axis Hit Verifier · {}", summary.title)),
                            )
                            .child(theme_m3::m3_chip(
                                format!(
                                    "{} · {:.1}/100 · Lift {:.1} dB · Pocket {:.1} ms",
                                    if summary.passed { "PASS" } else { "CHECK" },
                                    summary.overall_score,
                                    summary.macro_lift_db,
                                    summary.inter_role_pocket_ms
                                ),
                                if summary.passed { theme_m3::M3_SUCCESS } else { theme_m3::M3_ERROR },
                                theme_m3::M3_OUTLINE,
                            )),
                    );
                    for (axis, sc) in &summary.axis_scores {
                        axes_card = axes_card.child(theme_m3::m3_axis_meter(axis, *sc));
                    }
                    let gate_lbl = if summary.hook_approved_by_human {
                        "Hook Approved (Record Finisher Unlocked)"
                    } else {
                        "Approve Hook Gate -> Unlock Record Finisher"
                    };
                    let run_dir_approve = summary.run_dir.clone();
                    axes_card = axes_card.child(
                        row()
                            .when(summary.preview_wav.is_some() && !self.busy, |d| {
                                let pwav = summary.preview_wav.clone().unwrap();
                                d.child(self.btn(
                                    "Audition V8 Preview (Native WASAPI)",
                                    "v8-audition",
                                    Some(theme_m3::M3_PRIMARY),
                                    cx,
                                    move |s, _, cx| {
                                        s.run("open", vec![pwav.clone()], cx);
                                    },
                                ))
                            })
                            .when(!summary.hook_approved_by_human && !self.busy, |d| {
                                d.child(self.btn(
                                    gate_lbl,
                                    "v8-approve",
                                    Some(theme_m3::M3_WARNING),
                                    cx,
                                    move |s, _, cx| {
                                        let dir = run_dir_approve.clone();
                                        s.job("Approving V8 hook atomically…", cx, move || {
                                            v8_bridge::approve_v8_hook_atomic(&dir)?;
                                            Ok(Done::V8Approved(v8_bridge::load_v8_run_summary(&dir)?))
                                        });
                                    },
                                ))
                            })
                            .when(summary.hook_approved_by_human, |d| {
                                d.child(theme_m3::m3_chip(
                                    "✓ Hook Approved",
                                    theme_m3::M3_SUCCESS,
                                    theme_m3::M3_SUCCESS,
                                ))
                            }),
                    );
                    v = v.child(axes_card);

                    if !summary.sections.is_empty() {
                        v = v.child(
                            theme_m3::m3_card()
                                .child(
                                    div()
                                        .text_size(px(14.))
                                        .text_color(rgb(theme_m3::M3_TEXT))
                                        .child("Section Macro-Dynamic Arc (dB)"),
                                )
                                .child(theme_m3::m3_section_arc_bars(&summary.sections)),
                        );
                    }
                }
            }
            StudioMode::Create => {
                let idx = self.selected;

                let color = COLORS[idx % 7];
                let mut lanes = row().flex_wrap();
                for (i, s) in self.stems.iter().enumerate() {
                    let name = s.name.chars().take(18).collect::<String>();
                    lanes = lanes.child(self.btn(
                        name,
                        format!("lane{i}"),
                        (i == idx).then_some(color),
                        cx,
                        move |s, _, _| s.selected = i,
                    ))
                }
                let wave = self.waveform(cx, pos, end);
                let mut card = panel().child(lanes).child(wave).child(
                    row()
                        .justify_between()
                        .child(label(format_mm_ss(now), color))
                        .child(label(
                            "Click to seek    /    Right-click the start and end to leave feedback",
                            DIM,
                        ))
                        .child(label(format_mm_ss(end), DIM)),
                );
                if !self.notes.is_empty() {
                    card = card.child(self.btn(
                        format!("Notes   {}", self.notes.len()),
                        "notes",
                        None,
                        cx,
                        |s, _, _| s.show_notes = !s.show_notes,
                    ));
                    if self.show_notes {
                        for (i, n) in self.notes.iter().enumerate().rev() {
                            let a = n["from"].as_f64().unwrap_or_default() as f32;
                            let b = n["to"].as_f64().unwrap_or_default() as f32;
                            let keep = n["decision"] == "Keep";
                            let desc = format!(
                                "{} – {}     {}     {}",
                                format_mm_ss(a),
                                format_mm_ss(b),
                                n["decision"].as_str().unwrap_or(""),
                                n["note"].as_str().unwrap_or("")
                            );
                            card = card.child(self.btn(
                                desc,
                                format!("note{i}"),
                                None,
                                cx,
                                move |s, _, _| {
                                    if let Some(p) = &s.player {
                                        p.seek_fraction(a / end);
                                        s.mark = Some((
                                            (a / end * WAVE_BARS as f32).round() as usize,
                                            ((b / end * WAVE_BARS as f32).round() as usize)
                                                .saturating_sub(1),
                                        ));
                                        s.keep = keep;
                                        s.show_notes = false
                                    }
                                },
                            ))
                        }
                    }
                }
                v = v.child(card).child(self.graphs(now, pos, cx));
                if !self.blueprint.is_empty() {
                    v = v.child(
                        panel()
                            .child(
                                row()
                                    .child(label("COMPOSITION BLUEPRINT", LILAC))
                                    .child(self.btn("Copy", "copy", None, cx, |s, _, cx| {
                                        cx.write_to_clipboard(gpui::ClipboardItem::new_string(
                                            s.blueprint.clone(),
                                        ))
                                    }))
                                    .child(self.btn("Close", "closeplan", None, cx, |s, _, _| {
                                        s.blueprint.clear()
                                    })),
                            )
                            .child(div().text_sm().child(self.blueprint.clone())),
                    );
                }
            }
            StudioMode::Mix => {
                let mut mixer = col();
                for (i, t) in self.stems.iter().enumerate() {
                    let color = COLORS[i % 7];
                    let mut strip = row()
                        .bg(rgb(0x121622))
                        .p_2()
                        .rounded_md()
                        .child(label(t.name.clone(), color).truncate().w(px(184.)))
                        .child(div().flex_1().min_w_0().child(viz::plot(
                            self.visual.stems[i].clone(),
                            -1.,
                            if t.mute { 0x344055 } else { color },
                            30.,
                            0.,
                            None,
                        )));
                    for (j, cap) in ["Solo", "Mute", "−"].into_iter().enumerate() {
                        strip = strip.child(self.btn(
                            cap,
                            format!("m{i}-{j}"),
                            match j {
                                0 if t.solo => Some(ICE),
                                1 if t.mute => Some(0xff9a88),
                                _ => None,
                            },
                            cx,
                            move |s, _, _| {
                                let ch = &mut s.stems[i];
                                match j {
                                    0 => {
                                        ch.solo = !ch.solo;
                                        if ch.solo {
                                            ch.mute = false
                                        }
                                    }
                                    1 => {
                                        ch.mute = !ch.mute;
                                        if ch.mute {
                                            ch.solo = false
                                        }
                                    }
                                    _ => ch.db = (ch.db - 1.).max(-60.),
                                }
                                s.sync()
                            },
                        ));
                    }
                    mixer = mixer.child(
                        strip
                            .child(label(format!("{:+.1} dB", t.db), DIM).w(px(64.)))
                            .child(self.btn("+", format!("plus{i}"), None, cx, move |s, _, _| {
                                s.stems[i].db = (s.stems[i].db + 1.).min(6.);
                                s.sync()
                            })),
                    );
                }
                v = v.child(
                    mixer.relative().child(
                        div()
                            .absolute()
                            .left(px(200.))
                            .right(px(286.))
                            .h_full()
                            .child(
                                div()
                                    .absolute()
                                    .left(gpui::relative(pos))
                                    .w(px(1.5))
                                    .h_full()
                                    .bg(rgb(0xffffff)),
                            ),
                    ),
                )
            }
            StudioMode::Export => {
                v=v.child(panel().gap_4().child(div().text_xl().child("24-bit WAV    /    48 kHz"))
 .child(label("Exports the current mix including Solo, Mute and gain. Each render creates a new folder.",DIM))
 .child(row().child(self.btn("Streaming    −14 LUFS","stream",(!self.club).then_some(ICE),cx,|s,_,_|s.club=false))
 .child(self.btn("Club    −9 LUFS","club",self.club.then_some(ICE),cx,|s,_,_|s.club=true)))
 .child(label("Measured after export    ·    −1.0 dBTP ceiling",DIM))
 .when(!self.busy,|d|d.child(self.btn("Export WAV + REAPER project","export",Some(LILAC),cx,|s,_,cx|s.run("export",s.paths.clone(),cx)))));
            }
        }
        v.child(
            row().child(
                col()
                    .flex_1()
                    .child(self.render_level_bar("L", l))
                    .child(self.render_level_bar("R", r)),
            ),
        )
    }
    fn dock(&self, w: &Window, cx: &Context<Self>) -> gpui::Div {
        let mut dock = col().flex_shrink_0().gap_2();
        if self.mode == StudioMode::Create {
            let mut action = row().flex_wrap();
            if let Some((i, db)) = self.proposal {
                action = action
                    .child(label(
                        format!("{}      {db:+.1} dB", self.stems[i].name),
                        ICE,
                    ))
                    .child(self.btn("Dismiss", "dismiss", None, cx, |s, _, _| s.proposal = None))
                    .child(self.btn(
                        "Apply to REAPER",
                        "apply",
                        Some(ICE),
                        cx,
                        move |s, _, cx| {
                            if s.enabled {
                                let name = s.stems[i].name.clone();
                                s.job("Sending level to REAPER…", cx, move || {
                                    session::apply(i, name, db)?;
                                    Ok(Done::Applied(i, db))
                                })
                            }
                        },
                    ));
            } else if !self.busy {
                if self.mark.is_some() {
                    let (a, b) = self.range();
                    action = action
                        .child(label(
                            format!("{} – {}", format_mm_ss(a), format_mm_ss(b)),
                            LILAC,
                        ))
                        .child(
                            self.btn("Keep", "keep", self.keep.then_some(ICE), cx, |s, _, _| {
                                s.keep = true
                            }),
                        )
                        .child(self.btn(
                            "Rework",
                            "change",
                            (!self.keep).then_some(LILAC),
                            cx,
                            |s, _, _| s.keep = false,
                        ))
                        .child(
                            self.btn("Hear range", "hear", Some(ICE), cx, |s, _, cx| s.replay(cx)),
                        )
                        .child(self.btn("Clear range", "clear", None, cx, |s, _, _| s.mark = None));
                } else {
                    action = action
                        .child(self.btn(
                            if self.enabled { "Astra on" } else { "Enable Astra" },
                            "api",
                            self.enabled.then_some(LILAC),
                            cx,
                            |s, _, _| {
                                s.enabled = !s.enabled;
                                s.status_line = if s.enabled {
                                    "Compose shares labels, stem catalog, anchor, notes and your brief. Audio stays local."
                                } else {
                                    "Local mode"
                                }
                                .into()
                            },
                        ))
                        .child(self.btn(
                            if self.paid { "Paid API" } else { "ChatGPT plan" },
                            "provider",
                            None,
                            cx,
                            |s, _, _| {
                                s.paid = !s.paid;
                                s.enabled = false;
                                s.status_line = if s.paid {
                                    "Paid API selected. Enable to use your vault key."
                                } else {
                                    "Uses your ChatGPT allowance. No API key needed."
                                }
                                .into()
                            },
                        ))
                        .child(self.btn(
                            match self.anchor.as_ref().and_then(|a| a["slug"].as_str()) {
                                Some(slug) => format!("Anchor: {slug}"),
                                None => "Reference song".to_string(),
                            },
                            "anchor",
                            self.anchor.as_ref().map(|_| ICE),
                            cx,
                            |_s, _, cx| {
                                let pick = cx.prompt_for_paths(gpui::PathPromptOptions {
                                    files: true,
                                    directories: false,
                                    multiple: false,
                                    prompt: None,
                                });
                                cx.spawn(async move |this, cx| {
                                    if let Ok(Ok(Some(mut paths))) = pick.await
                                        && let Some(p) = paths.pop()
                                    {
                                        let _ = this.update(cx, |s, cx| {
                                            s.job("Extracting reference blueprint…", cx, move || {
                                                Ok(Done::Anchor(session::set_anchor(p)?))
                                            })
                                        });
                                    }
                                })
                                .detach();
                            },
                        ));
                }
                action = action.child(div().flex_1());
                if !self.paths.is_empty() {
                    action = action
                        .child(self.btn("Voice note  ·  10s", "mic", None, cx, |s, _, cx| {
                            if s.playing {
                                s.toggle_play(cx)
                            }
                            s.job(
                                "Listening for 10 seconds, then transcribing locally…",
                                cx,
                                || Ok(Done::Voice(session::voice()?)),
                            )
                        }))
                        .child(self.btn("Save note", "save", Some(ICE), cx, |s, _, _| s.save()));
                }
                if self.enabled && self.mark.is_none() {
                    if !self.paths.is_empty() {
                        action = action
                            .child(
                                self.btn("Mix level", "level", None, cx, |s, _, cx| s.send(false, cx)),
                            )
                            .child(
                                self.btn("Compose take", "send", Some(LILAC), cx, |s, _, cx| {
                                    s.compose_take(cx)
                                }),
                            );
                    }
                    action = action
                        .child(self.btn(
                            if self.sketch_mode {
                                "30s Sketch"
                            } else {
                                "Full Song"
                            },
                            "sketch_mode",
                            self.sketch_mode.then_some(ICE),
                            cx,
                            |s, _, _| {
                                s.sketch_mode = !s.sketch_mode;
                                s.status_line = if s.sketch_mode {
                                    "Sketch mode: 16–24 bar studio proof before full expansion."
                                } else {
                                    "Full Song mode: 32–64 bar complete arrangement."
                                }
                                .into()
                            },
                        ))
                        .when(self.dir.join("score.json").is_file(), |d| {
                            d.child(self.btn(
                                "Revise score",
                                "revise_score",
                                Some(LILAC),
                                cx,
                                |s, _, cx| s.revise_song(cx),
                            ))
                        })
                        .child(self.btn(
                            "Compose song",
                            "compose_song",
                            Some(ICE),
                            cx,
                            |s, _, cx| s.compose_song(cx),
                        ));
                }
            }
            if self.enabled
                && self.mark.is_some()
                && !self.keep
                && !self.busy
                && self.proposal.is_none()
            {
                action = action.child(self.btn(
                    "Rework range",
                    "revise",
                    Some(LILAC),
                    cx,
                    |s, _, cx| s.compose_take(cx),
                ));
            }
            let focused = self.focus.is_focused(w);
            let display = if self.text.is_empty() {
                if focused {
                    "▏ Describe a change or leave feedback…".to_string()
                } else {
                    "Describe a change or leave feedback…".to_string()
                }
            } else if focused {
                let c = self.cursor.min(self.text.chars().count());
                let b = char_to_byte(&self.text, c);
                format!("{}▏{}", &self.text[..b], &self.text[b..])
            } else {
                self.text.clone()
            };
            dock = dock.child(action).child(
                row()
                    .id("input")
                    .border_1()
                    .border_color(rgb(if focused { ICE } else { 0x30394A }))
                    .rounded_md()
                    .bg(rgb(if self.select_all { 0x1D2842 } else { 0x121622 }))
                    .px_3()
                    .py_2()
                    .cursor_text()
                    .on_click(cx.listener(|s, _, w, cx| {
                        s.select_all = false;
                        s.cursor = s.text.chars().count();
                        w.focus(&s.focus, cx);
                        cx.notify()
                    }))
                    .child(
                        div()
                            .id("input-scroll")
                            .flex_1()
                            .min_w_0()
                            .max_h(px(96.))
                            .overflow_y_scroll()
                            .child(
                                div()
                                    .text_size(px(13.))
                                    .text_color(rgb(if self.text.is_empty() { DIM } else { 0xffffff }))
                                    .whitespace_normal()
                                    .child(display),
                            ),
                    )
                    .when(!self.text.is_empty() && !self.busy, |d| {
                        d.child(
                            div()
                                .id("clear-prompt-text")
                                .px_2()
                                .py_1()
                                .rounded_md()
                                .cursor_pointer()
                                .text_size(px(12.))
                                .text_color(rgb(DIM))
                                .hover(|s| s.bg(rgb(0x22293B)).text_color(rgb(0xffffff)))
                                .child("✕")
                                .on_click(cx.listener(|s, _, w, cx| {
                                    s.text.clear();
                                    s.cursor = 0;
                                    s.select_all = false;
                                    w.focus(&s.focus, cx);
                                    cx.notify();
                                })),
                        )
                    }),
            )
        }
        let mut bar = row();
        if let Some(p) = &self.player {
            let (a, b) = p.position_secs();
            bar = bar
                .child(self.btn(
                    if self.playing {
                        "Ⅱ   Pause"
                    } else {
                        "▶   Play"
                    },
                    "play",
                    Some(ICE),
                    cx,
                    |s, _, cx| s.toggle_play(cx),
                ))
                .child(self.btn(
                    "Loop",
                    "loop",
                    self.loop_on.then_some(LILAC),
                    cx,
                    |s, _, _| {
                        s.loop_on = !s.loop_on;
                        if let Some(p) = &s.player {
                            p.set_loop(s.loop_on)
                        }
                    },
                ))
                .child(label(
                    format!("{}  /  {}", format_mm_ss(a), format_mm_ss(b)),
                    DIM,
                ))
        }
        dock.child(
            bar.child(div().flex_1()).child(
                label(self.status_line.clone(), if self.busy { ICE } else { DIM }).truncate(),
            ),
        )
    }
}
impl Render for LyraStudio {
    fn render(&mut self, w: &mut Window, cx: &mut Context<Self>) -> impl IntoElement {
        col()
            .gap_0()
            .size_full()
            .bg(rgb(0x0B0D14))
            .text_color(rgb(0xF4F6FF))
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
                            let msg = session::import_stem_zip(zip)?;
                            let anchor = session::load_default_anchor();
                            Ok(Done::Imported(msg, anchor))
                        });
                    } else {
                        s.run("import", dropped.to_vec(), cx);
                    }
                }
            }))
            .on_key_down(cx.listener(|s, e: &KeyDownEvent, w, cx| {
                if s.mode != StudioMode::Create || s.busy {
                    return;
                }
                let k = &e.keystroke;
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
                    "enter" => {
                        if s.mark.is_some() || !s.enabled {
                            if !s.paths.is_empty() {
                                s.save()
                            }
                        } else if s.paths.is_empty() {
                            s.compose_song(cx)
                        } else {
                            s.compose_take(cx)
                        }
                    }
                    "escape" => {
                        s.select_all = false;
                        s.mark = None;
                        w.blur(cx);
                    }
                    "space" => s.insert_text(" "),
                    _ if !k.modifiers.control && !k.modifiers.alt => {
                        if let Some(t) = &k.key_char {
                            s.insert_text(t);
                        }
                    }
                    _ => {}
                }
                s.cursor = s.cursor.min(s.text.chars().count());
                cx.notify()
            }))
            .child(self.render_titlebar(cx))
            .child(
                col()
                    .flex_1()
                    .min_h_0()
                    .px_6()
                    .py_4()
                    .gap_3()
                    .child(
                        div()
                            .id("viewport")
                            .flex_1()
                            .min_h_0()
                            .overflow_y_scroll()
                            .child(self.stage(cx)),
                    )
                    .child(self.dock(w, cx)),
            )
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
                    LyraStudio::new(cx)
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
        let duration = bank.pcm.iter().map(Vec::len).max().unwrap() as f64 / bank.rate as f64;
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
            dir.file_name().unwrap().to_string_lossy().as_bytes(),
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
    fn mute_and_solo_drive_the_bus() {
        let ch = StemChannel {
            name: "A".into(),
            db: 0.,
            solo: false,
            mute: false,
            peaks: vec![],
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
