use super::*;

const TASKS: [&str; 4] = ["Cover", "Lego", "Repaint", "Text2Music"];
const ENGINES: [&str; 3] = [
    "Local V8 (0 CU)",
    "ACE-Step 1.5 XL · Colab L4",
    "ACE-Step 1.5 XL · A100",
];
const STRENGTHS: [&str; 3] = ["0.45", "0.65", "0.80"];

#[derive(Default)]
pub(super) struct AceSettings {
    task: usize,
    engine: usize,
    strength: usize,
    review: Option<String>,
}

impl AceSettings {
    fn needs_audio(&self) -> bool {
        self.task != 3
    }

    fn summary(
        &self,
        reference: Option<&str>,
        meter: &str,
        key: &str,
        prompt: &str,
    ) -> Result<String, &'static str> {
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
        if self.ace.engine == 0 {
            self.run_v8(cx);
            return;
        }
        let reference = self
            .paths
            .first()
            .zip(self.stems.first())
            .map(|(p, t)| format!("{} ({})", t.name, p.display()));
        match self.ace.summary(
            reference.as_deref(),
            V8_METERS[self.v8_meter_idx],
            V8_KEYS[self.v8_key_idx],
            &self.text,
        ) {
            Ok(summary) => {
                self.ace.review = Some(summary);
                let gpu = if self.ace.engine == 1 { "L4" } else { "A100" };
                self.status_line =
                    format!("Ready for Colab {gpu} · Awaiting approval · 0 CU spent").into();
            }
            Err(message) => self.status_line = message.into(),
        }
    }

    pub(super) fn engine_name(&self) -> &'static str {
        ["Local 0 CU", "Colab L4", "A100"][self.ace.engine]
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
                    "{}  ·  {:.1}  {}",
                    r.title,
                    r.overall_score,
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
            .px_3()
            .py_1()
            .flex_shrink_0()
            .child(m3_caption().child("Recent runs"))
            .when(self.v8_runs.is_empty(), |d| {
                d.child(m3_caption().child("No local runs yet"))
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
                d.child(self.btn("Close run", "close-run", None, cx, |s, _, _| {
                    s.show_v8_run(None)
                }))
            })
    }
    pub(super) fn v8_workspace(&self, cx: &Context<Self>) -> gpui::Div {
        let local = self.ace.engine == 0;
        let mut prompt = self.text.clone();
        if prompt.is_empty() {
            prompt = "Describe the arrangement, instruments and mood…".into();
        } else if !self.select_all {
            prompt.insert(char_to_byte(&prompt, self.cursor), '│');
        }
        let input = m3_body()
            .id("brief")
            .flex_1()
            .min_w_0()
            .h(px(38.))
            .overflow_y_scroll()
            .px_2()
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
                w.focus(&s.focus, cx);
                cx.notify();
            }));

        let mut dock = col().gap_2();
        if let Some(run) = &self.v8_summary {
            dock = dock.child(self.v8_dashboard(run, cx));
        } else {
            dock = dock.child(
                row()
                    .child(m3_caption().child("6-AXIS HIT VERIFIER"))
                    .child(m3_caption().child(
                        "Run V8 or select a recent run to see scores and section activity.",
                    )),
            );
            dock = dock.child(verifier_grid(&[]));
        }
        let mut controls = row()
            .gap_1()
            .child(m3_title().child("ACE-Step 1.5 XL"))
            .child(self.btn(
                format!("Task  {}  ›", TASKS[self.ace.task]),
                "task",
                None,
                cx,
                |s, _, _| {
                    s.invalidate_review();
                    s.ace.task = (s.ace.task + 1) % TASKS.len();
                },
            ));
        if self.ace.needs_audio() {
            controls = controls.child(self.btn(
                format!("Strength  {}  ›", STRENGTHS[self.ace.strength]),
                "strength",
                None,
                cx,
                |s, _, _| {
                    s.invalidate_review();
                    s.ace.strength = (s.ace.strength + 1) % STRENGTHS.len();
                },
            ));
        }
        controls = controls.child(self.btn(
            format!("Compute  {}  ›", self.engine_name()),
            "engine",
            None,
            cx,
            |s, _, _| {
                s.invalidate_review();
                s.ace.engine = (s.ace.engine + 1) % ENGINES.len();
            },
        ));
        if !local && !self.busy {
            controls = controls.child(self.btn(
                "Check Colab",
                "colab-health",
                None,
                cx,
                |s, _, cx| {
                    let repo = root();
                    s.job("Checking Google Colab ACE server…", cx, move || {
                        let (ok, detail) = v8_bridge::check_colab_health(&repo)?;
                        let prefix = if ok { "Colab Ready: " } else { "Colab Offline: " };
                        Ok(Done::Message(format!("{prefix}{detail}")))
                    });
                },
            ));
        }
        controls = controls
            .child(div().flex_1())
            .child(m3_caption().child(if local {
                "Local uses reference, meter and key only"
            } else {
                "2-step approval · 0 CU until confirmed"
            }));
        dock = dock
            .child(controls)
            .child(
                row()
                    .child(label("Prompt", DIM))
                    .child(input)
                    .when(!self.busy, |d| {
                        d.child(self.btn(
                            if local { "Run V8" } else { "Review ACE" },
                            "primary",
                            Some(ICE),
                            cx,
                            |s, _, cx| s.primary_action(cx),
                        ))
                    }),
            );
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
                            "Confirm & Send to Colab",
                            "colab-confirm",
                            Some(M3_SUCCESS),
                            cx,
                            |s, _, cx| s.dispatch_colab(cx),
                        ))
                        .child(self.btn(
                            "Cancel",
                            "colab-cancel",
                            None,
                            cx,
                            |s, _, _| {
                                s.ace.review = None;
                                s.status_line = "Colab dispatch cancelled · 0 CU spent".into();
                            },
                        ))
                    }),
            );
        }
        dock
    }
    fn run_v8(&mut self, cx: &mut Context<Self>) {
        let Some(ref_wav) = self.paths.first().cloned() else {
            self.status_line = "Open reference audio first.".into();
            return;
        };
        let meter_s = V8_METERS[self.v8_meter_idx % V8_METERS.len()].to_string();
        let key_s = V8_KEYS[self.v8_key_idx % V8_KEYS.len()].to_string();
        let title_s = if self.title.trim().is_empty() || self.title == "New session" {
            "Lyra V8 Original".to_string()
        } else {
            self.title.clone()
        };
        let ns = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map(|d| d.as_nanos())
            .unwrap_or(0);
        let out_dir = root().join("exports/v8_runs").join(format!("v8_{ns}"));
        let repo = root();
        self.job("Recomposing locally…", cx, move || {
            let req = V8RunRequest {
                reference_wav: ref_wav,
                out_dir,
                title: title_s,
                // Required by the existing offline bridge and fusion engine.
                preset_id: "opera_belico".to_string(),
                target_key: Some(key_s),
                target_meter: Some(meter_s),
                target_bpm: None,
                max_preview_sec: Some(12.0),
            };
            Ok(Done::V8Complete(v8_bridge::run_v8_pipeline_offline(
                &repo, &req,
            )?))
        });
    }

    fn dispatch_colab(&mut self, cx: &mut Context<Self>) {
        if self.busy {
            return;
        }
        let ref_audio = if self.ace.needs_audio() {
            let Some(p) = self.paths.first().cloned() else {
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
            "Lyra V8 Colab".to_string()
        } else {
            self.title.clone()
        };
        let prompt_s = self.text.clone();
        let ns = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map(|d| d.as_nanos())
            .unwrap_or(0);
        let out_dir = root().join("exports/v8_runs").join(format!("v8_colab_{ns}"));
        let repo = root();
        self.ace.review = None;
        self.job("Dispatching approved ACE-Step job to Colab…", cx, move || {
            let req = V8ColabRequest {
                reference_audio: ref_audio,
                out_dir,
                title: title_s,
                task_type,
                prompt: prompt_s,
                strength,
                target_meter: meter_s,
                target_key: key_s,
                target_bpm: None,
            };
            Ok(Done::V8Complete(v8_bridge::run_v8_colab_approved(
                &repo, &req,
            )?))
        });
    }

    fn v8_dashboard(&self, run: &V8RunSummary, cx: &Context<Self>) -> gpui::Div {
        let mut gate = row().flex_wrap().child(score_chip(run));
        if let Some(path) = run.preview_wav.clone() {
            if !self.busy {
                let dir = run.run_dir.clone();
                gate = gate.child(self.btn(
                    "Audition WASAPI",
                    "v8-audition",
                    Some(M3_PRIMARY),
                    cx,
                    move |s, _, cx| {
                        let path = path.clone();
                        let dir = dir.clone();
                        s.job("Opening V8 preview…", cx, move || {
                            let rate = WasapiWavPlayer::output_rate()?;
                            let tracks = WasapiWavPlayer::decode_tracks(&[path], rate)?;
                            Ok(Done::Preview(tracks, rate, dir))
                        });
                    },
                ));
            }
        } else {
            gate = gate.child(label("Preview WAV unavailable", M3_WARNING));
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
                    s.job("Approving V8 hook atomically…", cx, move || {
                        v8_bridge::approve_v8_hook_atomic(&dir)?;
                        Ok(Done::V8Approved(v8_bridge::load_v8_run_summary(&dir)?))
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

        let axes = verifier_grid(&run.axis_scores);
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
                    .child(label("6-Axis Hit Verifier", ICE))
                    .child(m3_body().flex_1().truncate().child(run.title.clone()))
                    .child(gate),
            )
            .child(
                axes.when(run.axis_scores.is_empty(), |d| {
                    d.child(m3_caption().child("No scores recorded"))
                })
                .when(!run.sections.is_empty(), |d| {
                    d.child(m3_caption().child("Density")).child(density)
                }),
            );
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
    pub(super) fn score_lanes(&self, run: Option<&V8RunSummary>, bars: u32) -> gpui::Div {
        let mut lanes = col().gap_0();
        let time = self.preview.as_ref().map(|p| p.position_secs().0 as f64);
        let cursor = time.and_then(|t| self.score.bar_position(t));
        for (i, name) in ["Bass", "Guitar", "Choir / Brass"].iter().enumerate() {
            let color = COLORS[i + 1];
            let mut clips = div()
                .relative()
                .flex_1()
                .min_w_0()
                .h(px(66.))
                .overflow_hidden();
            let sections = run.map_or(&[][..], |r| r.sections.as_slice());
            for (index, s) in sections.iter().enumerate() {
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
                header(name, color).child(m3_caption().child(if sections.is_empty() {
                    "Awaiting score"
                } else {
                    "Score  ·  note velocity"
                })),
                clips,
            ));
        }
        lanes
    }
}

fn verifier_grid(scores: &[(String, f64)]) -> gpui::Div {
    let mut grid = row().gap_2();
    for (i, (key, title)) in [
        ("guardrails", "Guardrails"),
        ("macro_dynamics", "Dynamics"),
        ("arrangement_contrast", "Contrast"),
        ("ensemble_pocket", "Pocket"),
        ("articulation_physics", "Articulation"),
        ("audio_translation", "Translation"),
    ]
    .into_iter()
    .enumerate()
    {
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
        let mut score = Self::default();
        score.anchors = data["session_graph"]["bar_anchors_sec"]
            .as_array()
            .into_iter()
            .flatten()
            .filter_map(Value::as_f64)
            .collect();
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
fn score_chip(run: &V8RunSummary) -> gpui::Div {
    m3_chip(
        format!(
            "{} · {}/100",
            if run.passed { "PASS" } else { "CHECK" },
            if run.overall_score.fract() == 0.0 {
                format!("{:.0}", run.overall_score)
            } else {
                format!("{:.1}", run.overall_score)
            }
        ),
        if run.passed { M3_SUCCESS } else { M3_WARNING },
        M3_OUTLINE,
    )
}

#[cfg(test)]
mod tests {
    use super::*;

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
    fn remote_review_includes_selected_parameters() {
        let settings = AceSettings {
            engine: 1,
            task: 2,
            strength: 2,
            review: None,
        };
        assert!(settings.summary(None, "5/8", "G Major", "strings").is_err());
        let summary = settings
            .summary(Some("take.wav"), "5/8", "G Major", "strings")
            .unwrap();
        for expected in [
            "ACE-Step 1.5 XL · Colab L4",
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
            engine: 2,
            task: 3,
            ..Default::default()
        };
        assert!(settings.summary(None, "3/4", "E Minor", " ").is_err());
        let summary = settings
            .summary(Some("old.wav"), "3/4", "E Minor", "piano")
            .unwrap();
        assert!(summary.contains("A100") && summary.contains("Text2Music"));
        assert!(!summary.contains("old.wav") && !summary.contains("Strength"));
    }
}
