//! Launch the real offline arrangement renderer with an explicit Lyra render job.
fn main() -> anyhow::Result<()> {
    let job = std::env::args_os()
        .nth(1)
        .ok_or_else(|| anyhow::anyhow!("Pass a Lyra job file with real stems"))?;
    let app = std::env::current_exe()?
        .parent()
        .unwrap()
        .parent()
        .unwrap()
        .join("lyra.exe");
    anyhow::ensure!(
        std::process::Command::new(app)
            .arg(job)
            .arg("--render")
            .status()?
            .success(),
        "Lyra render failed"
    );
    Ok(())
}
