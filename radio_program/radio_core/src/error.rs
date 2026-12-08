use thiserror::Error;

#[derive(Debug, Error, uniffi::Error)]
pub enum CoreError {
    #[error("{code}: {detail}")]
    NotFound { code: String, detail: String },
    #[error("{code}: {detail}")]
    Validation { code: String, detail: String },
    #[error("{code}: {detail}")]
    Conflict { code: String, detail: String },
    #[error("{code}: {detail}")]
    InUse { code: String, detail: String },
    #[error("rss_parse_error: {detail}")]
    RssParse { detail: String },
    #[error("db_error: {detail}")]
    Db { detail: String },
}

impl CoreError {
    pub fn not_found(code: &str, detail: impl Into<String>) -> Self {
        Self::NotFound {
            code: code.to_string(),
            detail: detail.into(),
        }
    }

    pub fn validation(code: &str, detail: impl Into<String>) -> Self {
        Self::Validation {
            code: code.to_string(),
            detail: detail.into(),
        }
    }

    pub fn conflict(code: &str, detail: impl Into<String>) -> Self {
        Self::Conflict {
            code: code.to_string(),
            detail: detail.into(),
        }
    }

    pub fn in_use(code: &str, detail: impl Into<String>) -> Self {
        Self::InUse {
            code: code.to_string(),
            detail: detail.into(),
        }
    }
}

impl From<rusqlite::Error> for CoreError {
    fn from(err: rusqlite::Error) -> Self {
        Self::Db {
            detail: err.to_string(),
        }
    }
}
