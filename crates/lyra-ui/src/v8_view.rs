use super::*;

const TASKS: [&str; 4] = ["Cover", "Lego", "Repaint", "Text2Music"];
const ENGINES: [&str; 5] = [
    "Local",
    "Stable Audio 3 · Colab Medium",
    "Stable Audio 3 · API Large ($0.08)",
    "ACE-Step 1.5 XL · Colab",
    "Lyria 4 · API ($0.10)",
];
const COMPOSERS: [&str; 3] = ["Offline V8 (0 CU)", "Astra Audio Soul", "Gemini Audio Soul"];
const PROVIDERS: [&str; 3] = ["offline_v8", "astra", "gemini"];
const STRENGTHS: [&str; 3] = ["0.45", "0.65", "0.80"];

#[derive(Default)]
pub(super) struct AceSettings {
    task: usize,
    engine: usize,
    lyria_unlink: bool,
    composer: usize,
    strength: usize,
    review: Option<String>,
    show_runs: bool,
}

impl AceSettings {
    fn branch_parent<'a>(&self, id: Option<&'a str>) -> Option<&'a str> {
        id.filter(|_| self.engine == 4 && !self.lyria_unlink)
    }

    fn display_name(&self) -> &'static str {
        const SHORT: [&str; ENGINES.len()] = [
            "Local",
            "Stable · Medium",
            "Stable · Large",
            "ACE · Colab",
            "Lyria 4 · API",
        ];
        if self.engine == 0 {
            COMPOSERS[self.composer]
        } else {
            SHORT[self.engine]
        }
    }
    fn needs_audio(&self) -> bool {
        !matches!(self.engine, 4) && (self.engine != 3 || self.task != 3)
    }
    fn remote(&self) -> bool {
        self.engine != 0 || self.composer != 0
    }

    fn summary(
        &self,
        reference: Option<&str>,
        meter: &str,
        key: &str,
        prompt: &str,
    ) -> Result<String, &'static str> {
        if self.engine == 0 {
            let audio = reference.ok_or("Open reference audio first.")?;
            return Ok(format!(
                "{} · Remote listening and bounded repair · API charges may apply · {meter} · {key} · Reference {audio}\nPrompt: {prompt}",
                COMPOSERS[self.composer]
            ));
        }
        if matches!(self.engine, 1 | 2) {
            let audio = reference.ok_or("Open guide audio first.")?;
            if prompt.trim().is_empty() {
                return Err("Enter an instrument prompt.");
            }
            let duration = if self.engine == 1 {
                "30 s"
            } else {
                "Guide duration"
            };
            return Ok(format!(
                "{} · {duration} · Noise {} · Guide {audio}\nPrompt: {prompt}",
                ENGINES[self.engine], STRENGTHS[self.strength]
            ));
        }
        if self.engine == 4 {
            if prompt.trim().is_empty() {
                return Err("Enter a filter-safe prompt (or click Lyria 4 Blueprint).");
            }
            let ref_note = reference
                .map(|r| format!(" · Instrumental bed from {r}"))
                .unwrap_or_else(|| " · Text-only (48 kHz WAV)".to_string());
            return Ok(format!(
                "{} · {meter} · {key}{ref_note} · $0.10/call\nPrompt: {prompt}",
                ENGINES[self.engine]
            ));
        }
        let source = if self.needs_audio() {
            format!(
                " · Strength {} · Reference {}",
                STRENGTHS[self.strength],
                reference.ok_or("Open reference audio first.")?
            )
        } else {
            if prompt.trim().is_empty() {
                return Err("Enter a creative brief for Text2Music.");
            }
            String::new()
        };
        Ok(format!(
            "{} · {} · {meter} · {key}{source}\nPrompt: {}",
            ENGINES[self.engine],
            TASKS[self.task],
            if prompt.trim().is_empty() {
                "(empty)"
            } else {
                prompt
            }
        ))
    }
}

impl LyraStudio {
    pub(super) fn show_v8_run(&mut self, run: Option<V8RunSummary>) {
        self.stop_preview();
        self.details = false;
        self.invalidate_review();
        self.ace.lyria_unlink = false;
        self.v8_summary = run;
        self.score = self
            .v8_summary
            .as_ref()
            .and_then(|r| fs::read(r.run_dir.join("recomposition_v8.json")).ok())
            .and_then(|raw| serde_json::from_slice::<Value>(&raw).ok())
            .map(|data| Score::build(&data))
            .unwrap_or_default();
    }

    pub(super) fn invalidate_review(&mut self) {
        if self.ace.review.take().is_some() {
            self.status_line = "Settings changed. Review the job again.".into();
        }
    }

    pub(super) fn primary_action(&mut self, cx: &mut Context<Self>) {
        if self.busy {
            return;
        }
        if !self.ace.remote() {
            self.run_v8(cx);
            return;
        }
        match self.review_summary() {
            Ok(summary) => {
                self.ace.review = Some(summary);
                self.status_line = "Awaiting approval · 0 CU / $0 spent".into();
            }
            Err(message) => self.status_line = message.into(),
        }
    }

    fn review_summary(&self) -> Result<String, &'static str> {
        let reference = self.original.as_ref().map(|p| p.display().to_string());
        self.ace.summary(
            reference.as_deref(),
            V8_METERS[self.v8_meter_idx],
            V8_KEYS[self.v8_key_idx],
            &self.text,
        )
    }

    fn cycle_engine(s: &mut Self, _: &mut Window, _: &mut Context<Self>) {
        s.invalidate_review();
        s.ace.engine = (s.ace.engine + 1) % ENGINES.len();
    }
    pub(super) fn engine_pill(&self, cx: &Context<Self>) -> impl IntoElement {
        self.btn(
            self.ace.display_name(),
            "lcd-engine",
            Some(ICE),
            cx,
            Self::cycle_engine,
        )
    }
    pub(super) fn recent(&self, cx: &Context<Self>) -> gpui::Div {
        let mut strip = row().gap_1().flex_shrink_0();
        for (i, r) in self.v8_runs.iter().enumerate() {
            let selected = self
                .v8_summary
                .as_ref()
                .is_some_and(|s| s.run_dir == r.run_dir);
            strip = strip.child(self.btn(
                format!(
                    "{}  ·  {}  {}",
                    r.title,
                    verification_label(r),
                    if r.hook_approved_by_human { "✓" } else { "" }
                ),
                format!("recent-{i}"),
                selected.then_some(ICE),
                cx,
                move |s, _, _| {
                    if let Some(run) = s.v8_runs.get(i).cloned() {
                        s.show_v8_run(Some(run));
                    }
                },
            ));
        }
        row()
            .py_1()
            .flex_shrink_0()
            .child(m3_caption().child("History"))
            .when(self.v8_runs.is_empty(), |d| {
                d.child(m3_caption().child("No runs yet"))
            })
            .child(
                div()
                    .id("recent")
                    .flex_1()
                    .min_w_0()
                    .overflow_x_scroll()
                    .child(strip),
            )
            .when(self.v8_summary.is_some(), |d| {
                d.child(self.btn("Close", "close-run", None, cx, |s, _, _| {
                    s.show_v8_run(None)
                }))
            })
    }
    pub(super) fn ai_header_controls(&self, cx: &Context<Self>) -> gpui::Div {
        let local = self.ace.engine == 0;
        let mut controls = row().gap_1().flex_wrap().child(self.btn(
            format!("Engine  {}  ›", ENGINES[self.ace.engine]),
            "engine",
            None,
            cx,
            Self::cycle_engine,
        ));
        if local {
            controls = controls.child(self.btn(
                format!("Composer  {}  ›", COMPOSERS[self.ace.composer]),
                "composer",
                None,
                cx,
                |s, _, _| {
                    s.invalidate_review();
                    s.ace.composer = (s.ace.composer + 1) % COMPOSERS.len();
                },
            ));
        }
        if self.ace.engine == 3 {
            controls = controls.child(self.btn(
                format!("Task  {}  ›", TASKS[self.ace.task]),
                "task",
                None,
                cx,
                |s, _, _| {
                    s.invalidate_review();
                    s.ace.task = (s.ace.task + 1) % TASKS.len();
                },
            ));
        }
        if !local && self.ace.needs_audio() {
            let name = if self.ace.engine == 3 {
                "Strength"
            } else {
                "Noise"
            };
            controls = controls.child(self.btn(
                format!("{name}  {}  ›", STRENGTHS[self.ace.strength]),
                "strength",
                None,
                cx,
                |s, _, _| {
                    s.invalidate_review();
                    s.ace.strength = (s.ace.strength + 1) % STRENGTHS.len();
                },
            ));
        }
        if matches!(self.ace.engine, 1 | 3) && !self.busy {
            let stable = self.ace.engine == 1;
            controls = controls.child(self.btn(
                if stable {
                    "Check Stable Audio"
                } else {
                    "Check Colab"
                },
                "health",
                None,
                cx,
                move |s, _, cx| {
                    s.job("Checking server · 0 CU", cx, move || {
                        let (_, detail) = if stable {
                            v8_bridge::check_stable_audio_health(&root())?
                        } else {
                            v8_bridge::check_colab_health(&root())?
                        };
                        Ok(Done::Message(detail))
                    });
                },
            ));
        }
        if !self.v8_runs.is_empty() {
            let open = self.ace.show_runs || self.v8_summary.is_some();
            controls = controls.child(self.btn(
                format!("History ({})", self.v8_runs.len()),
                "toggle-runs",
                open.then_some(ICE),
                cx,
                |s, _, _| {
                    s.ace.show_runs = !s.ace.show_runs;
                    if !s.ace.show_runs {
                        s.show_v8_run(None);
                    }
                },
            ));
        }
        if self.ace.remote() {
            controls = controls.child(m3_caption().child("0 CU / $0 until confirmed"));
        }
        controls
    }
    pub(super) fn v8_workspace(&self, window: &Window, cx: &Context<Self>) -> gpui::Div {
        let mut prompt = self.text.clone();
        if prompt.is_empty() {
            prompt = "Describe the arrangement, instruments and mood…".into();
        } else if !self.select_all && self.prompt_focus.is_focused(window) {
            prompt.insert(char_to_byte(&prompt, self.cursor), '│');
        }
        let input = m3_body()
            .id("brief")
            .track_focus(&self.prompt_focus)
            .on_mouse_down_out(cx.listener(|s, _, w, cx| {
                if s.prompt_focus.is_focused(w) {
                    s.select_all = false;
                    w.focus(&s.focus, cx);
                    cx.notify();
                }
            }))
            .flex_1()
            .min_w_0()
            .h(px(38.))
            .overflow_y_scroll()
            .px_3()
            .py_1()
            .rounded_lg()
            .border_1()
            .border_color(rgb(M3_OUTLINE))
            .bg(rgb(if self.select_all {
                M3_PRIMARY_CONTAINER
            } else {
                LCD
            }))
            .text_color(rgb(if self.text.is_empty() { DIM } else { M3_TEXT }))
            .cursor_text()
            .whitespace_normal()
            .child(prompt)
            .on_click(cx.listener(|s, _, w, cx| {
                s.cursor = s.text.chars().count();
                s.select_all = false;
                w.focus(&s.prompt_focus, cx);
                cx.notify();
            }));

        let mut dock = col().gap_2();
        if self.ace.show_runs || self.v8_summary.is_some() {
            dock = dock.child(self.recent(cx));
        }
        if let Some(run) = &self.v8_summary {
            dock = dock.child(self.v8_dashboard(run, cx));
        }
        dock = dock.child(row().gap_2().child(input).when(!self.busy, |d| {
            d.child(self.btn(
                "Lyria 4 Blueprint",
                "lyria-blueprint",
                None,
                cx,
                |s, _, cx| {
                    let repo = root();
                    let ref_p = s.original.clone();
                    let dec_dir = s.decoded.as_ref().map(|d| d.out_dir.clone());
                    let bpm = s.decoded.as_ref().map(|d| d.bpm);
                    let meter = V8_METERS[s.v8_meter_idx % V8_METERS.len()].to_string();
                    let key = V8_KEYS[s.v8_key_idx % V8_KEYS.len()].to_string();
                    let prompt = s.text.clone();
                    let out_dir = session::v8_output();
                    s.job("Building 0-CU Lyria 4 blueprint…", cx, move || {
                        let req = v8_bridge::V8LyriaBlueprintRequest {
                            reference: ref_p.as_deref(),
                            decoded_dir: dec_dir.as_deref(),
                            out_dir: &out_dir,
                            prompt: &prompt,
                            meter: &meter,
                            key: &key,
                            bpm,
                        };
                        let (path, text) =
                            v8_bridge::generate_lyria_blueprint_offline(&repo, &req)?;
                        Ok(Done::Blueprint(path, text))
                    });
                },
            ))
            .child(self.btn(
                if self.ace.remote() {
                    "Review Job"
                } else {
                    "Run Local"
                },
                "primary",
                Some(ICE),
                cx,
                |s, _, cx| s.primary_action(cx),
            ))
        }));
        if let Some(review) = &self.ace.review {
            dock = dock.child(
                row()
                    .gap_2()
                    .child(
                        div()
                            .id("review")
                            .flex_1()
                            .min_w_0()
                            .max_h(px(84.))
                            .overflow_y_scroll()
                            .child(m3_body().whitespace_normal().child(review.clone())),
                    )
                    .when(!self.busy, |d| {
                        d.child(self.btn(
                            "Confirm & Send",
                            "colab-confirm",
                            Some(M3_SUCCESS),
                            cx,
                            |s, _, cx| s.confirm_job(cx),
                        ))
                        .child(self.btn(
                            "Cancel",
                            "colab-cancel",
                            None,
                            cx,
                            |s, _, _| {
                                s.ace.review = None;
                                s.status_line = "Job cancelled · 0 CU / $0 spent".into();
                            },
                        ))
                    }),
            );
        }
        dock
    }
    fn confirm_job(&mut self, cx: &mut Context<Self>) {
        if self.busy {
            return;
        }
        let Some(reviewed) = self.ace.review.take() else {
            return;
        };
        if !self.ace.remote() || self.review_summary().as_ref() != Ok(&reviewed) {
            self.status_line = "Settings changed. Review the job again.".into();
            return;
        }
        match self.ace.engine {
            0 => self.run_v8(cx),
            1 | 2 => {
                let req = v8_bridge::V8StableAudioRequest {
                    guide_audio: self.original.clone(),
                    out_dir: session::v8_output(),
                    title: self.title.clone(),
                    mode: if self.ace.engine == 1 {
                        "colab_medium"
                    } else {
                        "api_large"
                    }
                    .into(),
                    prompt: self.text.clone(),
                    init_noise_level: STRENGTHS[self.ace.strength].parse().unwrap_or(0.65),
                    seconds_total: 30.,
                };
                self.job("Sending approved Stable Audio job…", cx, move || {
                    Ok(Done::V8Complete(v8_bridge::run_stable_audio_approved(
                        &root(),
                        &req,
                    )?))
                });
            }
            4 => {
                let interaction = self
                    .v8_summary
                    .as_ref()
                    .and_then(|run| run.lyria_interaction_id.as_deref());
                let prev_id = self.ace.branch_parent(interaction).map(str::to_owned);
                let req = v8_bridge::V8LyriaRequest {
                    prompt: self.text.clone(),
                    out_dir: session::v8_output(),
                    title: self.title.clone(),
                    reference: self.original.clone(),
                    decoded_dir: self.decoded.as_ref().map(|d| d.out_dir.clone()),
                    previous_interaction_id: prev_id,
                    target_meter: V8_METERS[self.v8_meter_idx % V8_METERS.len()].to_string(),
                    target_key: V8_KEYS[self.v8_key_idx % V8_KEYS.len()].to_string(),
                    target_bpm: self.decoded.as_ref().map(|d| d.bpm),
                };
                self.job("Sending approved Lyria 4 job ($0.10)…", cx, move || {
                    Ok(Done::V8Complete(v8_bridge::run_lyria_4_approved(
                        &root(),
                        &req,
                    )?))
                });
            }
            _ => self.dispatch_colab(cx),
        }
    }

    fn run_v8(&mut self, cx: &mut Context<Self>) {
        let Some(ref_wav) = self.original.clone() else {
            self.status_line = "Open reference audio first.".into();
            return;
        };
        let meter_s = V8_METERS[self.v8_meter_idx % V8_METERS.len()].to_string();
        let key_s = V8_KEYS[self.v8_key_idx % V8_KEYS.len()].to_string();
        let title_s = if self.title.trim().is_empty() || self.title == "New session" {
            "Lyra Original".to_string()
        } else {
            self.title.clone()
        };
        let ns = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map(|d| d.as_nanos())
            .unwrap_or(0);
        let out_dir = root().join("exports/v8_runs").join(format!("v8_{ns}"));
        let repo = root();
        let composer = PROVIDERS[self.ace.composer];
        let prompt = self.text.clone();
        let decoded = self
            .decoded
            .as_ref()
            .map(|study| study.out_dir.join("decoded_notes.json"));
        self.job(
            if self.ace.remote() {
                "Sending approved listening job…"
            } else {
                "Recomposing locally…"
            },
            cx,
            move || {
                let req = V8RunRequest {
                    reference_wav: ref_wav,
                    composer: Some(composer.into()),
                    out_dir,
                    title: title_s,
                    // Required by the existing offline bridge and fusion engine.
                    preset_id: "opera_belico".to_string(),
                    target_key: Some(key_s),
                    target_meter: Some(meter_s),
                    target_bpm: None,
                    max_preview_sec: Some(12.0),
                };
                Ok(Done::V8Complete(v8_bridge::run_v8_composer_approved(
                    &repo,
                    &req,
                    &prompt,
                    decoded.as_deref(),
                )?))
            },
        );
    }

    fn dispatch_colab(&mut self, cx: &mut Context<Self>) {
        if self.busy {
            return;
        }
        let ref_audio = if self.ace.needs_audio() {
            let Some(p) = self.original.clone() else {
                self.status_line = "Open reference audio first.".into();
                return;
            };
            Some(p)
        } else {
            None
        };
        let task_type = TASKS[self.ace.task].to_lowercase();
        let strength = STRENGTHS[self.ace.strength].parse::<f64>().unwrap_or(0.65);
        let meter_s = V8_METERS[self.v8_meter_idx % V8_METERS.len()].to_string();
        let key_s = V8_KEYS[self.v8_key_idx % V8_KEYS.len()].to_string();
        let title_s = if self.title.trim().is_empty() || self.title == "New session" {
            "Lyra Colab".to_string()
        } else {
            self.title.clone()
        };
        let prompt_s = self.text.clone();
        let bpm = self.decoded.as_ref().map(|study| study.bpm);
        let ns = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map(|d| d.as_nanos())
            .unwrap_or(0);
        let out_dir = root()
            .join("exports/v8_runs")
            .join(format!("v8_colab_{ns}"));
        let repo = root();
        self.ace.review = None;
        self.job(
            "Dispatching approved ACE-Step job to Colab…",
            cx,
            move || {
                let req = V8ColabRequest {
                    reference_audio: ref_audio,
                    out_dir,
                    title: title_s,
                    task_type,
                    prompt: prompt_s,
                    strength,
                    target_meter: meter_s,
                    target_key: key_s,
                    target_bpm: bpm,
                };
                Ok(Done::V8Complete(v8_bridge::run_v8_colab_approved(
                    &repo, &req,
                )?))
            },
        );
    }

    fn preview_action(
        &self,
        path: PathBuf,
        dir: PathBuf,
        master: bool,
        cx: &Context<Self>,
    ) -> impl IntoElement {
        let active = self.preview.is_some() && self.playing && self.preview_master == master;
        self.btn(
            match (master, active) {
                (true, true) => "Stop Master",
                (true, false) => "Play Master",
                (false, true) => "Stop Preview",
                (false, false) => "Play Preview",
            },
            if master {
                "master-action"
            } else {
                "preview-action"
            },
            Some(ICE),
            cx,
            move |s, _, cx| {
                if active {
                    s.stop_preview();
                    return;
                }
                let path = path.clone();
                let dir = dir.clone();
                s.job("Opening preview…", cx, move || {
                    let rate = WasapiWavPlayer::output_rate()?;
                    let tracks = WasapiWavPlayer::decode_tracks(&[path], rate)?;
                    Ok(Done::Preview(tracks, rate, dir, master))
                });
            },
        )
    }

    pub(super) fn preview_lane(
        &self,
        run: &V8RunSummary,
        path: PathBuf,
        cx: &Context<Self>,
    ) -> gpui::Div {
        let duration = run
            .duration_sec
            .or_else(|| self.preview.as_ref().map(|p| p.position_secs().1 as f64));
        let head = header("Selected Run", ICE).child(m3_caption().child("Audio preview"));
        let content = row()
            .flex_1()
            .min_w_0()
            .rounded_lg()
            .p_3()
            .bg(rgb(M3_SURFACE_2))
            .child(
                m3_title()
                    .flex_1()
                    .min_w_0()
                    .truncate()
                    .child(run.title.clone()),
            )
            .when_some(duration, |d, t| {
                d.child(m3_chip(format_mm_ss(t as f32), M3_TEXT, M3_OUTLINE))
            })
            .child(score_chip(run))
            .when(!self.busy, |d| {
                d.child(self.btn(
                    "Load into Arrangement",
                    "load-preview",
                    None,
                    cx,
                    move |s, _, cx| s.run("import", vec![path.clone()], cx),
                ))
            });
        lane(head, content)
    }

    fn v8_dashboard(&self, run: &V8RunSummary, cx: &Context<Self>) -> gpui::Div {
        let dir = run.run_dir.clone();
        let preview = run.preview_wav.clone();
        let mut gate = row()
            .gap_1()
            .flex_wrap()
            .flex_shrink_0()
            .child(score_chip(run))
            .child(
                self.btn("Open Folder", "v8-open-folder", None, cx, move |_, _, _| {
                    open_in_explorer(preview.as_deref().filter(|p| p.is_file()).unwrap_or(&dir));
                }),
            );
        if self.ace.engine == 4
            && let Some(id) = &run.lyria_interaction_id
        {
            let fresh = self.ace.branch_parent(Some(id)).is_none();
            let label = if fresh {
                "Fresh Song".to_owned()
            } else {
                format!("Branching · {}", id.chars().take(8).collect::<String>())
            };
            gate = gate.child(m3_chip(label, ICE, M3_OUTLINE)).child(self.btn(
                if fresh { "Link Branch" } else { "New Song" },
                "lyria-branch",
                None,
                cx,
                |s, _, _| {
                    s.invalidate_review();
                    s.ace.lyria_unlink = !s.ace.lyria_unlink;
                },
            ));
        }
        if run.preview_wav.is_none() {
            gate = gate.child(label("Preview WAV unavailable", M3_WARNING));
        }
        if !self.busy {
            for (path, master) in [(&run.preview_wav, false), (&run.mastered_wav, true)] {
                if let Some(path) = path {
                    gate = gate.child(self.preview_action(
                        path.clone(),
                        run.run_dir.clone(),
                        master,
                        cx,
                    ));
                }
            }
            if run.preview_wav.is_some() {
                let dir = run.run_dir.clone();
                gate = gate.child(self.btn(
                    "Master Match · 0 CU",
                    "master-match",
                    Some(ICE),
                    cx,
                    move |s, _, cx| {
                        let dir = dir.clone();
                        let decoded_notes = s
                            .decoded
                            .as_ref()
                            .map(|d| d.out_dir.join("decoded_notes.json"));
                        s.job("Matching master…", cx, move || {
                            let summary = v8_bridge::run_master_match_offline(
                                &root(),
                                &dir,
                                decoded_notes.as_deref(),
                            )?;
                            Ok(Done::V8Approved(summary, "Master match ready (0 CU)"))
                        });
                    },
                ));
            }
        }
        if run.hook_approved_by_human {
            gate = gate.child(m3_chip("Hook approved", M3_SUCCESS, M3_OUTLINE));
            if !self.busy {
                let job_json = run.run_dir.join("score_engine_job_v8.json");
                let rpp_path = run.run_dir.join("reaper_stems").join("Lyra.rpp");
                if job_json.is_file() {
                    let dir = run.run_dir.clone();
                    gate = gate.child(self.btn(
                        "Render REAPER Stems",
                        "v8-render-reaper",
                        Some(ICE),
                        cx,
                        move |s, _, cx| {
                            let repo = root();
                            let dir = dir.clone();
                            s.job("Rendering REAPER stems + Lyra.rpp…", cx, move || {
                                let rpp = v8_bridge::render_v8_in_reaper(&repo, &dir)?;
                                Ok(Done::Message(format!(
                                    "REAPER stems ready: {}",
                                    rpp.display()
                                )))
                            });
                        },
                    ));
                }
                if rpp_path.is_file() {
                    gate = gate.child(self.btn(
                        "Open in REAPER",
                        "v8-open-reaper",
                        Some(M3_SUCCESS),
                        cx,
                        move |s, _, cx| {
                            let repo = root();
                            let rpp = rpp_path.clone();
                            s.job("Opening Lyra.rpp in REAPER…", cx, move || {
                                v8_bridge::open_in_reaper(&repo, &rpp)?;
                                Ok(Done::Message("Opened Lyra.rpp in REAPER.".into()))
                            });
                        },
                    ));
                }
            }
        } else if !self.busy {
            let dir = run.run_dir.clone();
            gate = gate.child(
                self.btn("Approve Hook", "v8-approve", None, cx, move |s, _, cx| {
                    let dir = dir.clone();
                    s.job("Approving hook atomically…", cx, move || {
                        v8_bridge::approve_v8_hook_atomic(&dir)?;
                        let _ = v8_bridge::record_v8_approval(&root(), &dir);
                        Ok(Done::V8Approved(
                            v8_bridge::load_v8_run_summary(&dir)?,
                            "Hook approved.",
                        ))
                    });
                }),
            );
        }
        gate = gate.child(self.btn(
            if self.details {
                "Hide details"
            } else {
                "Details"
            },
            "details",
            None,
            cx,
            |s, _, _| s.details = !s.details,
        ));

        let symbolic = has_verifier_axes(&run.axis_scores);
        let axes = if symbolic {
            verifier_grid(&run.axis_scores)
        } else {
            audio_cards(run)
        };
        let mut density = row().gap(px(3.)).items_end().h(px(32.)).w(px(110.));
        for (i, s) in run.sections.iter().enumerate() {
            density = density.child(
                div().flex_1().rounded_sm().bg(rgb(STEPS[i % 4])).h(px((s
                    .target_density
                    .clamp(0., 1.)
                    * 32.)
                    as f32)),
            );
        }
        let mut result = col()
            .gap_1()
            .child(
                row()
                    .child(label(
                        if symbolic {
                            "6-Axis Hit Verifier"
                        } else {
                            "Audio DNA"
                        },
                        ICE,
                    ))
                    .child(
                        m3_body()
                            .flex_1()
                            .min_w_0()
                            .truncate()
                            .child(run.title.clone()),
                    )
                    .child(gate),
            )
            .child(axes.when(!run.sections.is_empty(), |d| {
                d.child(m3_caption().child("Density")).child(density)
            }));
        if self.details {
            let mut details = col().gap_1().child(m3_caption().child(run.run_id.clone()));
            for f in &run.hard_failures {
                details = details.child(label(f.clone(), M3_ERROR));
            }
            for (name, score) in &run.axis_scores {
                details = details.child(label(
                    format!("{}   {score:.1} / 100", name.replace('_', " ")),
                    M3_TEXT,
                ));
            }
            for s in &run.sections {
                details = details.child(label(
                    format!(
                        "{}   ·   bars {}–{}   ·   {:+.1} dB   ·   {:.0}% density",
                        s.label,
                        s.start_bar.saturating_add(1),
                        s.end_bar,
                        s.target_gain_db,
                        s.target_density * 100.
                    ),
                    DIM,
                ));
            }
            result = result.child(
                div()
                    .id("details-scroll")
                    .max_h(px(90.))
                    .overflow_y_scroll()
                    .child(details),
            );
        }
        result
    }
    pub(super) fn score_lanes(&self, run: &V8RunSummary, bars: u32) -> gpui::Div {
        let mut lanes = col().gap_0();
        let time = self.preview.as_ref().map(|p| p.position_secs().0 as f64);
        let cursor = time.and_then(|t| self.score.bar_position(t));
        for (i, name) in ["Bass", "Guitar", "Choir / Brass"].iter().enumerate() {
            let color = COLORS[[2, 1, 5][i]];
            let mut clips = div()
                .relative()
                .flex_1()
                .min_w_0()
                .h(px(66.))
                .overflow_hidden();
            for (index, s) in run.sections.iter().enumerate() {
                if s.end_bar <= s.start_bar {
                    continue;
                }
                let mut body = row().gap(px(1.)).h(px(46.)).px_1();
                if let Some(values) = self.score.activity[i].get(index) {
                    for &value in values {
                        body = body.child(div().flex_1().h(px(value * 38.)).bg(rgb(color)));
                    }
                }
                clips = clips.child(
                    region(&s.label, color)
                        .absolute()
                        .left(gpui::relative(s.start_bar as f32 / bars as f32))
                        .w(gpui::relative(
                            (s.end_bar - s.start_bar) as f32 / bars as f32,
                        ))
                        .border_r_1()
                        .border_color(rgb(M3_BG))
                        .child(body),
                );
            }
            if let Some(pos) = cursor {
                clips = clips.child(
                    div()
                        .absolute()
                        .left(gpui::relative(pos / bars as f32))
                        .h_full()
                        .w(px(1.))
                        .bg(rgb(M3_TEXT)),
                );
            }
            lanes = lanes.child(lane(
                header(name, color).child(m3_caption().child("Score  ·  note velocity")),
                clips,
            ));
        }
        lanes
    }
}

fn audio_cards(run: &V8RunSummary) -> gpui::Div {
    let passed = run.passed && run.audio_passed != Some(false);
    let mut cards = row().gap_1();
    for (title, value, color) in [
        (
            "Cleanroom",
            if passed { "PASS" } else { "CHECK" }.to_owned(),
            if passed { M3_SUCCESS } else { M3_WARNING },
        ),
        ("Sub Mono", metric(run.low_mono_corr, 3), ICE),
        ("Peak dBFS", metric(run.peak_dbfs, 1), ICE),
        ("Crest dB", metric(run.crest_db, 1), ICE),
        ("Stereo Width", metric(run.side_mid, 3), LILAC),
        ("RMS dBFS", metric(run.rms_dbfs, 1), LILAC),
    ] {
        cards = cards.child(
            row()
                .gap_1()
                .flex_1()
                .min_w_0()
                .rounded_md()
                .bg(rgb(LCD))
                .border_1()
                .border_color(rgb(M3_OUTLINE))
                .px_2()
                .py_1()
                .child(m3_caption().flex_1().min_w_0().truncate().child(title))
                .child(label(value, color).font_family("Consolas")),
        );
    }
    cards
}
fn metric(value: Option<f64>, digits: usize) -> String {
    value.map_or_else(|| "—".into(), |v| format!("{v:.digits$}"))
}
const AXES: [(&str, &str); 6] = [
    ("guardrails", "Guardrails"),
    ("macro_dynamics", "Dynamics"),
    ("arrangement_contrast", "Contrast"),
    ("ensemble_pocket", "Pocket"),
    ("articulation_physics", "Articulation"),
    ("audio_translation", "Translation"),
];
fn has_verifier_axes(scores: &[(String, f64)]) -> bool {
    AXES.iter()
        .all(|(key, _)| scores.iter().any(|(name, _)| name == key))
}
fn verifier_grid(scores: &[(String, f64)]) -> gpui::Div {
    let mut grid = row().gap_2();
    for (i, (key, title)) in AXES.into_iter().enumerate() {
        let score = scores.iter().find(|(name, _)| name == key).map(|(_, v)| *v);
        let color = STEPS[i % 4];
        let mut tiles = row().gap(px(2.));
        let lit = (score.unwrap_or_default().clamp(0., 100.) * 0.12).round() as usize;
        for n in 0..12 {
            tiles = tiles.child(
                div()
                    .flex_1()
                    .h(px(9.))
                    .rounded(px(2.))
                    .when(n < lit, |d| d.shadow(vec![glow(color, 0x48, 4.)]))
                    .bg(rgba((color << 8) | if n < lit { 255 } else { 42 })),
            );
        }
        grid = grid.child(
            col()
                .gap_1()
                .flex_1()
                .min_w_0()
                .child(
                    row()
                        .gap_1()
                        .child(m3_caption().flex_1().truncate().child(title))
                        .child(label(
                            score.map_or_else(|| "—".to_owned(), |v| format!("{v:.0}")),
                            M3_TEXT,
                        )),
                )
                .child(tiles),
        );
    }
    grid
}

#[derive(Default)]
pub(super) struct Score {
    anchors: Vec<f64>,
    activity: [Vec<Vec<f32>>; 3],
}
impl Score {
    fn bar_position(&self, time: f64) -> Option<f32> {
        let i = self
            .anchors
            .partition_point(|a| *a <= time)
            .checked_sub(1)?;
        let width = self.anchors.get(i + 1)? - self.anchors[i];
        (width > 0.).then(|| i as f32 + ((time - self.anchors[i]) / width) as f32)
    }
    fn build(data: &Value) -> Self {
        let mut score = Self {
            anchors: data["session_graph"]["bar_anchors_sec"]
                .as_array()
                .into_iter()
                .flatten()
                .filter_map(Value::as_f64)
                .collect(),
            ..Self::default()
        };
        for (i, key) in ["bass", "rhythm_guitar", "choir_brass"].iter().enumerate() {
            let notes = data["tracks"][key]["notes"]
                .as_array()
                .into_iter()
                .flatten()
                .filter_map(|n| {
                    Some((
                        score.bar_position(n["start_sec"].as_f64()?.max(0.))?,
                        n["velocity"].as_f64()?.clamp(0., 127.) as f32 / 127.,
                    ))
                })
                .collect::<Vec<_>>();
            for s in data["sections"].as_array().into_iter().flatten() {
                let start = s["start_bar"].as_u64().unwrap_or_default() as f32;
                let end = s["end_bar"].as_u64().unwrap_or_default() as f32;
                let mut bins = vec![0f32; ((end - start) * 4.).clamp(1., 64.) as usize];
                for &(bar, v) in &notes {
                    if bar >= start && bar < end {
                        let j = (((bar - start) / (end - start) * bins.len() as f32) as usize)
                            .min(bins.len() - 1);
                        bins[j] = bins[j].max(v);
                    }
                }
                score.activity[i].push(bins);
            }
        }
        score
    }
}
pub(super) fn verification_label(run: &V8RunSummary) -> String {
    let status = if run.passed { "PASS" } else { "CHECK" };
    if run.axis_scores.is_empty() {
        return status.into();
    }
    format!("{status} · {:.1}/100", run.overall_score)
}
fn score_chip(run: &V8RunSummary) -> gpui::Div {
    m3_chip(
        verification_label(run),
        if run.passed { M3_SUCCESS } else { M3_WARNING },
        M3_OUTLINE,
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn sparse_axes_use_audio_cards() {
        let mut scores = AXES.map(|(key, _)| (key.to_owned(), 90.));
        assert!(has_verifier_axes(&scores));
        assert!(!has_verifier_axes(&[]));
        assert!(!has_verifier_axes(&scores[..2]));
        scores[5].0 = "other".to_owned();
        assert!(!has_verifier_axes(&scores));
        assert_eq!(metric(None, 1), "—");
        assert_eq!(metric(Some(0.0), 1), "0.0");
    }
    #[test]
    fn lyria_new_song_omits_parent_until_relinked() {
        let mut settings = AceSettings {
            engine: 4,
            ..Default::default()
        };
        assert_eq!(settings.branch_parent(None), None);
        assert_eq!(settings.branch_parent(Some("parent")), Some("parent"));
        settings.lyria_unlink = true;
        assert_eq!(settings.branch_parent(Some("parent")), None);
        settings.lyria_unlink = false;
        assert_eq!(settings.branch_parent(Some("parent")), Some("parent"));
    }

    #[test]
    fn lyria_has_a_transport_label_and_needs_confirmation() {
        let settings = AceSettings {
            engine: 4,
            ..Default::default()
        };
        assert_eq!(settings.display_name(), "Lyria 4 · API");
        assert!(settings.remote());
        assert!(
            settings
                .summary(None, "4/4", "C", "strings")
                .unwrap()
                .contains("$0.10")
        );
    }
    #[test]
    fn score_uses_actual_bar_anchors_and_peak_note_velocities() {
        let score = Score::build(&json!({
            "session_graph":{"bar_anchors_sec":[0.0,1.0,4.0]},
            "sections":[{"start_bar":0,"end_bar":1},{"start_bar":1,"end_bar":2}],
            "tracks":{"bass":{"notes":[
                {"start_sec":1.0,"velocity":127},
                {"start_sec":1.1,"velocity":64},
                {"start_sec":2.5,"velocity":90},
                {"start_sec":4.0,"velocity":100}
            ]}}
        }));
        assert_eq!(score.bar_position(2.5), Some(1.5));
        assert_eq!(score.activity[0][0], vec![0.; 4]);
        assert_eq!(score.activity[0][1], vec![1., 0., 90. / 127., 0.]);
        assert_eq!(score.activity[1][1], vec![0.; 4]);
        assert_eq!(score.bar_position(4.), None);
    }

    #[test]
    fn missing_score_does_not_invent_timing_or_activity() {
        let score = Score::build(&Value::Null);
        assert_eq!(score.bar_position(0.), None);
        assert!(score.activity.iter().all(Vec::is_empty));
    }

    #[test]
    fn remote_routes_require_review_and_identify_audio() {
        assert!(!AceSettings::default().remote());
        for (engine, composer) in [(0, 1), (0, 2), (1, 0), (2, 0), (3, 0)] {
            let settings = AceSettings {
                engine,
                composer,
                ..Default::default()
            };
            assert!(settings.remote());
            assert!(settings.summary(None, "4/4", "C", "strings").is_err());
            let summary = settings
                .summary(Some("guide.wav"), "4/4", "C", "strings")
                .unwrap();
            assert!(summary.contains("guide.wav") && summary.contains("strings"));
            assert!(summary.contains(if engine == 0 {
                COMPOSERS[composer]
            } else {
                ENGINES[engine]
            }));
            if matches!(engine, 1 | 2) {
                assert!(
                    settings
                        .summary(Some("guide.wav"), "4/4", "C", " ")
                        .is_err()
                );
            }
        }
    }

    #[test]
    fn remote_review_includes_selected_parameters() {
        let settings = AceSettings {
            engine: 3,
            lyria_unlink: false,
            composer: 0,
            task: 2,
            strength: 2,
            review: None,
            show_runs: false,
        };
        assert!(settings.summary(None, "5/8", "G Major", "strings").is_err());
        let summary = settings
            .summary(Some("take.wav"), "5/8", "G Major", "strings")
            .unwrap();
        for expected in [
            "ACE-Step 1.5 XL · Colab",
            "Repaint",
            "0.80",
            "take.wav",
            "5/8",
            "G Major",
            "strings",
        ] {
            assert!(summary.contains(expected));
        }
    }

    #[test]
    fn text_to_music_requires_prompt_and_omits_reference_and_strength() {
        let settings = AceSettings {
            engine: 3,
            task: 3,
            ..Default::default()
        };
        assert!(settings.summary(None, "3/4", "E Minor", " ").is_err());
        let summary = settings
            .summary(Some("old.wav"), "3/4", "E Minor", "piano")
            .unwrap();
        assert!(summary.contains("Colab") && summary.contains("Text2Music"));
        assert!(!summary.contains("old.wav") && !summary.contains("Strength"));
    }
}
