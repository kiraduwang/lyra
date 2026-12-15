# Lyra v6

## First proof after the adapter is saved

From the Lyra root, set `LYRA_PYTHON` to the existing splitter venv and `LYRA_ACE_URL` to the approved L4 or A100 gateway endpoint. Set the gateway token through the existing private environment configuration. The adapter path is a checkpoint folder on the Colab machine containing `adapter_config.json` and weights.

```powershell
& $env:LYRA_PYTHON .\scripts\lyra_hybrid_daw.py --title LEVITICO --brief "Gothic symphonic corrido with Latin choir, clear acoustic requinto, walking bass, and one brass climax" --bpm 137 --key "D minor" --duration 28 --ace-backend colab-text2music --ace-model acestep-v15-xl-sft --lora-path "/content/lyra_adapter" --lora-scale 0.65 --lora-trigger ceranegra_fusion --master-intact --skip-astra
```

This command requests one generation and applies local PEP. Use the actual adapter folder if it differs. Include `--reference-audio` for a reference WAV. The proof must pass before expansion.

## Local director plan

Run `lyra_hybrid_daw.py --director-plan plan.json` after approving Astra listening. The plan names the relative `reference` and `baseline` WAVs, the `dossier` JSON, `song_key`, `rules`, `bar_map`, `midi_summary`, optional PEP `gate` arguments, and `variants`. Each variant contains a unique `id`, a `parent` of `baseline` or a previous variant ID, `action`, zero-based half-open `bar_range`, and relative `project` and `score` paths plus its `midi_summary`. Prepare the alternate REAPER projects and score edits locally. The director can select a matching variant, accept, or propose another range. The runner verifies MIDI, renders the isolated project, applies PEP, and retains only an improvement in at most two rounds. A repaint proposal needs its own approved invocation.

## Selection and Scout-16

Finalize using `lyra_hybrid_daw.py select WINNER_MANIFEST REJECTED_MANIFEST ... --genre-lane gothic-corrido-symphonic --knob-arm grip --rights-cleared`. Use the arm printed during generation. Omit the rights flag for audio without explicit clearance. Add `--golden-bars START END --bpm 137` for a rights-cleared range in zero-based half-open bars.

Add `--scout-n 16 --refine-top 3 --auto-arm` to prepare a scout plan without a remote call. Place the printed JSON at `/content/scout.json` in the approved gateway notebook runtime. Upload `scout.py` and `scout_colab.py` to `/content`. Place the cleared queue at `/content/taste/pending_centroid_updates.json` and each WAV at `/content/taste/audio/<sha256>.wav`. After approved evaluator setup, run the centroid and Scout cells. A lane needs both a winner and a rejection. Run local PEP on Slot A and Slot B using `--reuse-raw`, `--master-intact`, and `--skip-astra` before audition.

## Colab sources for approval

- ACE-Step 1.5 from the [official repository](https://github.com/ace-step/ACE-Step-1.5) and [XL SFT checkpoint](https://huggingface.co/ACE-Step/acestep-v15-xl-sft).
- `muq` from [PyPI](https://pypi.org/project/muq/) with [MuQ-MuLan-large](https://huggingface.co/OpenMuQ/MuQ-MuLan-large) and [MuQ-large-msd-iter](https://huggingface.co/OpenMuQ/MuQ-large-msd-iter).
- [MuQ-Eval](https://github.com/dgtql/MuQ-Eval) and its [A1 weights](https://huggingface.co/zhudi2825/MuQ-Eval-A1) with its official requirements. The scout imports `omegaconf`, `huggingface-hub`, and `librosa`.
- [SongEval](https://github.com/ASLP-lab/SongEval), its official requirements and repository checkpoint. Use a separate SongEval environment.
- `audiobox-aesthetics` from [PyPI](https://pypi.org/project/audiobox-aesthetics/) and [Meta's weights](https://huggingface.co/facebook/audiobox-aesthetics).
- `peft` from [PyPI](https://pypi.org/project/peft/) in the ACE-Step Colab environment. `scripts/lyra_lora_merge.py` saves the chosen TIES or DARE adapter under the output directory's `merged` folder.

Offline checks exercise payloads, gates, paths, selection and notebook syntax. Live Astra, REAPER director variants, neural evaluator interoperability, batch-of-eight VRAM use and PEFT merging need approved runtime smoke tests.
