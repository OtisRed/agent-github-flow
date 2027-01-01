use super::{
    Result, V, bail,
    db::{self, Db, Row},
    json, s,
};
use std::sync::atomic::Ordering;

pub enum Storage {
    Sqlite(Db),
    #[cfg(feature = "postgres-storage")]
    Postgres(super::postgres::Postgres),
}

macro_rules! storage_methods {
    ($($name:ident($self:ident : $borrow:ty $(,$arg:ident:$kind:ty)*) -> $output:ty;)*) => {
        $(pub fn $name($self: $borrow, $($arg:$kind),*) -> $output {
            match $self {
                Self::Sqlite(db) => db.$name($($arg),*),
                #[cfg(feature = "postgres-storage")]
                Self::Postgres(db) => db.$name($($arg),*),
            }
        })*
    };
}

impl Storage {
    pub fn open(p: &V) -> Result<Self> {
        if p.get("state_backend").is_none() {
            return Ok(Self::Sqlite(Db::open(p)?));
        }
        match s(&p["state_backend"]) {
            "sqlite" => Ok(Self::Sqlite(Db::open(p)?)),
            #[cfg(feature = "postgres-storage")]
            "postgres" | "postgres-release" => Ok(Self::Postgres(super::postgres::Postgres::open(p)?)),
            _ => bail!("unsupported state backend"),
        }
    }

    pub fn repo(&self) -> i64 {
        match self {
            Self::Sqlite(db) => db.repo,
            #[cfg(feature = "postgres-storage")]
            Self::Postgres(db) => db.repo,
        }
    }

    pub fn disconnected(&self) -> bool {
        match self {
            Self::Sqlite(_) => false,
            #[cfg(feature = "postgres-storage")]
            Self::Postgres(db) => db.disconnected(),
        }
    }

    pub fn measurements(&self) -> (u64, u64) {
        match self {
            Self::Sqlite(db) => (
                db.c.total_changes(),
                u64::from(db::READS.load(Ordering::Relaxed)),
            ),
            #[cfg(feature = "postgres-storage")]
            Self::Postgres(_) => (0, 0),
        }
    }

    pub fn metrics_since(&self, before: (u64, u64)) -> V {
        let after = self.measurements();
        match self {
            Self::Sqlite(_) => json!({"sqlite_changes":after.0-before.0,
                "sql_selects": (after.1 as u32).wrapping_sub(before.1 as u32)}),
            #[cfg(feature = "postgres-storage")]
            Self::Postgres(_) => json!({"postgres":true}),
        }
    }

    storage_methods! {
        ready(self: &Self, rotation: &V) -> Result<V>;
        row(self: &Self, n: i64) -> Result<Row>;
        enqueue(self: &mut Self, n: i64, nightly: bool, live: bool) -> Result<bool>;
        stage(self: &mut Self, n: i64, nightly: bool) -> Result<()>;
        cooldown(self: &Self, until: i64) -> Result<()>;
        resume_cooldown(self: &Self, pending: i64) -> Result<i64>;
        reserve(self: &mut Self, row: &Row, op: V) -> Result<V>;
        quarantine(self: &mut Self, request: &V) -> Result<()>;
        save(self: &mut Self, row: &Row, op: &mut V, event: &str, finish: bool) -> Result<()>;
        defer(self: &Self, row: &Row, until: i64) -> Result<()>;
        finish(self: &mut Self, row: &Row, d: &V, kind: &str, wake: bool) -> Result<()>;
    }
}

pub fn database_error(error: &anyhow::Error) -> bool {
    if error.is::<rusqlite::Error>() {
        return true;
    }
    #[cfg(feature = "postgres-storage")]
    if error.is::<tokio_postgres::Error>() {
        return true;
    }
    false
}
