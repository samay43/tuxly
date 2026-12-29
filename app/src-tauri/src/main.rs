mod brain;
mod links;

fn main() {
    tauri::Builder::default()
        .manage(brain::Brain::default())
        .invoke_handler(tauri::generate_handler![
            brain::start_brain,
            links::open_link
        ])
        .run(tauri::generate_context!())
        .expect("could not start the Tuxly window");
}
