//! Axum's side of the baseline: one thread answers `GET /` with "ok" on 127.0.0.1:8081.

use axum::{routing::get, Router};

#[tokio::main(flavor = "current_thread")]
async fn main() {
    let app = Router::new().route("/", get(|| async { "ok" }));
    let listener = tokio::net::TcpListener::bind("127.0.0.1:8081").await.unwrap();
    axum::serve(listener, app).await.unwrap();
}
