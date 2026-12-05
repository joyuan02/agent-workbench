fn main() {
    let manifest = tauri_build::AppManifest::new().commands(&["connect_project_folder"]);
    tauri_build::try_build(tauri_build::Attributes::new().app_manifest(manifest))
        .expect("failed to build the MAC desktop shell");
}
