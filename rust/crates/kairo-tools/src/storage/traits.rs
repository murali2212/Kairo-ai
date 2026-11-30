//! MemoryBackend trait for all storage backends.

use kairo_core::{KairoError, RetrievalResult};
use serde_json::Value;

pub trait MemoryBackend: Send + Sync {
    fn backend_id(&self) -> &str;
    fn store(
        &self,
        content: &str,
        source: &str,
        metadata: Option<&Value>,
    ) -> Result<String, KairoError>;
    fn retrieve(
        &self,
        query: &str,
        top_k: usize,
    ) -> Result<Vec<RetrievalResult>, KairoError>;
    fn delete(&self, doc_id: &str) -> Result<bool, KairoError>;
    fn clear(&self) -> Result<(), KairoError>;
    fn count(&self) -> Result<usize, KairoError>;
}
