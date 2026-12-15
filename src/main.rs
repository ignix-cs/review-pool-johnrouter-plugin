//! Maps Codex Guardian HTTP calls to a single JohnRouter model alias.

use axum::extract::DefaultBodyLimit;
use axum::routing::{get, post};
use axum::{Json, Router};
use serde::Deserialize;
use serde_json::{Value, json};
use tokio::net::TcpListener;

const ALIAS: &str = "codex-auto-review";

#[derive(Deserialize)]
struct Request {
    method: String,
    path: String,
    headers: Headers,
    model: Option<String>,
}

#[derive(Deserialize)]
struct Headers {
    #[serde(rename = "x-openai-subagent")]
    subagent: Option<String>,
}

async fn before_request(Json(request): Json<Request>) -> Json<Value> {
    if request.method != "POST"
        || request.path != "/v1/responses"
        || request.headers.subagent.as_deref() != Some("guardian")
        || request.model.as_deref() == Some(ALIAS)
    {
        return Json(json!({"action": "continue"}));
    }
    if request.model.is_none_or(|name| name.trim().is_empty()) {
        return Json(json!({
            "action": "respond", "status": 400,
            "body": {"error": "guardian request requires a model"}
        }));
    }
    Json(json!({"action": "continue", "model": ALIAS}))
}

async fn manifest() -> Json<Value> {
    Json(json!({
        "api_version": 1, "id": "guardian_alias", "name": "Codex Guardian",
        "version": env!("CARGO_PKG_VERSION"), "hooks": ["before_request"]
    }))
}

#[tokio::main(flavor = "current_thread")]
async fn main() -> std::io::Result<()> {
    let app = Router::new()
        .route("/manifest", get(manifest))
        .route("/hooks/before_request", post(before_request))
        // John sends the full JSON request in the hook, including long model inputs.
        .layer(DefaultBodyLimit::max(256 * 1024 * 1024));
    let listener = TcpListener::bind("127.0.0.1:17831").await?;
    axum::serve(listener, app).await
}

#[cfg(test)]
mod tests {
    use super::*;

    async fn apply(input: Value) -> Value {
        let request = serde_json::from_value(input).expect("valid hook payload");
        before_request(Json(request)).await.0
    }

    #[tokio::test]
    async fn only_guardian_generation_changes_model() {
        let request = json!({
            "method":"POST", "path":"/v1/responses", "model":"main",
            "headers":{"x-openai-subagent":"guardian"}
        });
        assert_eq!(
            apply(request.clone()).await,
            json!({"action":"continue","model":ALIAS})
        );
        for (field, value) in [
            ("headers", json!({})),
            ("headers", json!({"x-openai-subagent":"review"})),
            ("path", json!("/v1/responses/compact")),
            ("method", json!("GET")),
            ("model", json!(ALIAS)),
        ] {
            let mut input = request.clone();
            input[field] = value;
            assert_eq!(apply(input).await, json!({"action":"continue"}));
        }
        for model in [Value::Null, json!(" ")] {
            let mut input = request.clone();
            input["model"] = model;
            let response = apply(input).await;
            assert_eq!(response["action"], "respond");
            assert_eq!(response["status"], 400);
        }
    }
}
