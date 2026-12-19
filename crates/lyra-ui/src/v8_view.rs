use super::*;

impl LyraStudio {
    pub(super) fn show_v8_run(&mut self, run: Option<V8RunSummary>) {
        self.stop_preview();
        self.v8_summary = run;
        self.v8_scroll.set_offset(Default::default());
    }

    pub(super) fn v8_workspace(&self, cx: &Context<Self>) -> gpui::Div {
        let mut workspace = col().gap_4();
        if let Some(path) = self.paths.first().filter(|path| {
            path.extension()
                .is_some_and(|ext| ext.eq_ignore_ascii_case("wav"))
        }) {
            let preset = V8_PRESETS[self.v8_preset_idx % V8_PRESETS.len()];
            let meter = V8_METERS[self.v8_meter_idx % V8_METERS.len()];
            let key = V8_KEYS[self.v8_key_idx % V8_KEYS.len()];
            let name = path.file_name().unwrap_or_default().to_string_lossy();
            let controls = m3_card()
                .child(
                    m3_caption()
                        .truncate()
                        .child(format!("Analysis reference   ·   {name}")),
                )
                .child(
                    row()
                        .flex_wrap()
                        .child(self.btn(
                            &format!("Preset: {preset}"),
                            "v8-preset",
                            None,
                            cx,
                            |s, _, cx| {
                                s.v8_preset_idx = (s.v8_preset_idx + 1) % V8_PRESETS.len();
                                cx.notify();
                            },
                        ))
                        .child(self.btn(
                            &format!("Meter: {meter}"),
                            "v8-meter",
                            None,
                            cx,
                            |s, _, cx| {
                                s.v8_meter_idx = (s.v8_meter_idx + 1) % V8_METERS.len();
                                cx.notify();
                            },
                        ))
                        .child(
                            self.btn(&format!("Key: {key}"), "v8-key", None, cx, |s, _, cx| {
                                s.v8_key_idx = (s.v8_key_idx + 1) % V8_KEYS.len();
                                cx.notify();
                            }),
                        )
                        .when(!self.busy, |d| {
                            d.child(self.btn(
                                "Dissect & Recompose",
                                "v8-run",
                                Some(M3_PRIMARY),
                                cx,
                                |s, _, cx| s.run_v8(cx),
                            ))
                        }),
                );
            workspace = workspace.child(controls);
        } else if self.v8_summary.is_none() {
            let mut steps = row().flex_wrap().gap_3();
            for (index, title) in [
                "Drop Reference WAV",
                "Dissect & Recompose",
                "Audition Native WASAPI & Approve",
            ]
            .into_iter()
            .enumerate()
            {
                steps = steps.child(
                    col()
                        .flex_1()
                        .min_w(px(180.))
                        .bg(rgb(M3_SURFACE_2))
                        .rounded_xl()
                        .p_4()
                        .child(
                            row()
                                .justify_center()
                                .size(px(30.))
                                .rounded_full()
                                .bg(rgb(M3_PRIMARY_CONTAINER))
                                .text_color(rgb(M3_PRIMARY))
                                .child((index + 1).to_string()),
                        )
                        .child(m3_body().child(title)),
                );
            }
            workspace = workspace.child(m3_card().gap_4().p_6()
                .child(m3_headline().child("Drop a reference WAV here"))
                .child(m3_body().text_color(rgb(M3_TEXT_MUTED)).child("Drop anywhere or choose Open audio. Lyra analyzes your reference locally for 0 CU."))
                .child(steps));
        }
        if let Some(run) = &self.v8_summary {
            workspace = workspace.child(self.v8_dashboard(run, cx));
        }
        let mut recent = m3_card()
            .gap_2()
            .child(m3_title().child("Recent Local V8 Runs"));
        if self.v8_runs.is_empty() {
            recent = recent.child(m3_caption().child("Your first local run will appear here."));
        }
        for (index, run) in self.v8_runs.iter().enumerate() {
            let selected = self
                .v8_summary
                .as_ref()
                .is_some_and(|s| s.run_dir == run.run_dir);
            recent = recent.child(
                row()
                    .id(("v8-recent", index))
                    .gap_3()
                    .px_4()
                    .py_2()
                    .rounded_lg()
                    .bg(rgb(if selected {
                        M3_PRIMARY_CONTAINER
                    } else {
                        M3_SURFACE_2
                    }))
                    .hover(|d| d.bg(rgb(M3_SURFACE_3)))
                    .cursor_pointer()
                    .child(
                        col()
                            .gap_0()
                            .flex_1()
                            .min_w_0()
                            .child(m3_body().truncate().child(run.title.clone()))
                            .child(
                                m3_caption()
                                    .truncate()
                                    .child(format!("{}   ·   {}", run.preset_id, run.run_id)),
                            ),
                    )
                    .child(m3_caption().child(if run.hook_approved_by_human {
                        "Approved"
                    } else {
                        "Review hook"
                    }))
                    .child(score_chip(run))
                    .child(label(
                        if selected { "Selected" } else { "View  ›" },
                        M3_PRIMARY,
                    ))
                    .on_click(cx.listener(move |s, _, _, cx| {
                        if let Some(run) = s.v8_runs.get(index).cloned() {
                            s.show_v8_run(Some(run));
                            cx.notify();
                        }
                    })),
            );
        }
        workspace.child(recent)
    }

    fn run_v8(&mut self, cx: &mut Context<Self>) {
        let Some(ref_wav) = self.paths.first().cloned() else {
            return;
        };
        let preset_s = V8_PRESETS[self.v8_preset_idx % V8_PRESETS.len()].to_string();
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
                preset_id: preset_s,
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

    fn v8_dashboard(&self, run: &V8RunSummary, cx: &Context<Self>) -> gpui::Div {
        let mut axes = m3_card().child(
            row()
                .flex_wrap()
                .justify_between()
                .child(m3_title().child("6-Axis Hit Verifier"))
                .child(score_chip(run)),
        );
        if run.axis_scores.is_empty() {
            axes = axes.child(m3_caption().child("No axis scores recorded."));
        }
        for (name, score) in &run.axis_scores {
            axes = axes.child(m3_axis_meter(&name.replace('_', " "), *score));
        }
        for failure in &run.hard_failures {
            axes = axes.child(label(failure.clone(), M3_ERROR));
        }
        let mut gate = m3_card().child(m3_title().child("Human Hook Approval Gate"));
        if let Some(path) = run.preview_wav.clone() {
            if !self.busy {
                let dir = run.run_dir.clone();
                gate = gate.child(self.btn(
                    "Audition V8 Preview (Native WASAPI)",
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
            gate = gate.child(m3_chip(
                "Hook approved   ·   Record Finisher unlocked",
                M3_SUCCESS,
                M3_OUTLINE,
            ));
        } else if !self.busy {
            let dir = run.run_dir.clone();
            gate = gate.child(self.btn(
                "Approve hook to unlock Record Finisher",
                "v8-approve",
                None,
                cx,
                move |s, _, cx| {
                    let dir = dir.clone();
                    s.job("Approving V8 hook atomically…", cx, move || {
                        v8_bridge::approve_v8_hook_atomic(&dir)?;
                        Ok(Done::V8Approved(v8_bridge::load_v8_run_summary(&dir)?))
                    });
                },
            ));
        }
        let mut arc = m3_card()
            .child(m3_title().child("Section Macro-Dynamic Arc"))
            .child(m3_caption().child("Target gain by section (dB)"));
        if run.sections.is_empty() {
            arc = arc.child(m3_caption().child("No section data recorded."));
        } else {
            arc = arc.child(
                div()
                    .id("v8-arc")
                    .overflow_x_scroll()
                    .child(m3_section_arc_bars(&run.sections)),
            );
        }
        let mut metadata = m3_card().gap_2().child(m3_title().child("Run Metadata"));
        for (key, value) in [
            ("Run", run.run_id.clone()),
            ("Preset", run.preset_id.clone()),
            ("Elapsed", format!("{:.2} s", run.elapsed_sec)),
            ("Macro lift", format!("{:+.1} dB", run.macro_lift_db)),
            (
                "Inter-role pocket",
                format!("{:.1} ms", run.inter_role_pocket_ms),
            ),
            (
                "Audio check",
                match run.audio_passed {
                    Some(true) => "Passed",
                    Some(false) => "Check",
                    None => "Unavailable",
                }
                .to_string(),
            ),
        ] {
            metadata = metadata.child(
                row()
                    .justify_between()
                    .child(m3_caption().child(key))
                    .child(m3_body().truncate().child(value)),
            );
        }
        div()
            .flex()
            .flex_wrap()
            .gap_4()
            .child(
                col()
                    .flex_1()
                    .min_w(px(350.))
                    .gap_4()
                    .child(axes)
                    .child(gate),
            )
            .child(
                col()
                    .flex_1()
                    .min_w(px(350.))
                    .gap_4()
                    .child(arc)
                    .child(metadata),
            )
    }
}

fn score_chip(run: &V8RunSummary) -> gpui::Div {
    m3_chip(
        format!(
            "{}   {:.1}/100",
            if run.passed { "PASS" } else { "CHECK" },
            run.overall_score
        ),
        if run.passed { M3_SUCCESS } else { M3_WARNING },
        M3_OUTLINE,
    )
}
