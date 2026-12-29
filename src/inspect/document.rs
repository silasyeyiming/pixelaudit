//! JSON object order is irrelevant. Duplicate names, ambiguous row keys
//! and non-round-trippable numbers are never normalized away.
use crate::storage;
use serde::{
    Deserialize, Deserializer,
    de::{self, MapAccess, SeqAccess, Visitor},
};
use serde_json::{Map, Value};
use std::fmt;

struct Unique(Value);
impl<'de> Deserialize<'de> for Unique {
    fn deserialize<D: Deserializer<'de>>(d: D) -> Result<Self, D::Error> {
        struct Reader;
        impl<'de> Visitor<'de> for Reader {
            type Value = Unique;
            fn expecting(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
                f.write_str("a unique JSON document")
            }
            fn visit_unit<E: de::Error>(self) -> Result<Unique, E> {
                Ok(Unique(Value::Null))
            }
            fn visit_bool<E: de::Error>(self, v: bool) -> Result<Unique, E> {
                Ok(Unique(v.into()))
            }
            fn visit_i64<E: de::Error>(self, v: i64) -> Result<Unique, E> {
                Ok(Unique(v.into()))
            }
            fn visit_u64<E: de::Error>(self, v: u64) -> Result<Unique, E> {
                Ok(Unique(v.into()))
            }
            fn visit_f64<E: de::Error>(self, v: f64) -> Result<Unique, E> {
                if !v.is_finite() {
                    return Err(E::custom("nonfinite"));
                }
                Ok(Unique(v.into()))
            }
            fn visit_str<E: de::Error>(self, v: &str) -> Result<Unique, E> {
                Ok(Unique(v.into()))
            }
            fn visit_map<M: MapAccess<'de>>(self, mut map: M) -> Result<Unique, M::Error> {
                let mut obj = Map::new();
                while let Some((k, Unique(v))) = map.next_entry::<String, Unique>()? {
                    if obj.len() >= 1024 || obj.insert(k, v).is_some() {
                        return Err(de::Error::custom("duplicate or excessive keys"));
                    }
                }
                Ok(Unique(Value::Object(obj)))
            }
            fn visit_seq<S: SeqAccess<'de>>(self, mut seq: S) -> Result<Unique, S::Error> {
                let mut arr = vec![];
                while let Some(Unique(v)) = seq.next_element()? {
                    if arr.len() >= 8000 {
                        return Err(de::Error::custom("array too long"));
                    }
                    arr.push(v);
                }
                Ok(Unique(Value::Array(arr)))
            }
        }
        d.deserialize_any(Reader)
    }
}

pub fn parse(bytes: &[u8]) -> Option<Value> {
    let value: Unique = serde_json::from_slice(bytes).ok()?;
    storage::exact_numbers(bytes).ok()?;
    Some(value.0)
}

/// Normalise by the explicit batch ordinal before using any array offset.
pub fn order(doc: &mut Value, n: usize) -> bool {
    let Some(rows) = doc["cases"].as_array_mut() else {
        return false;
    };
    if rows.len() != n {
        return false;
    }
    rows.sort_unstable_by_key(|r| r["sample"].as_u64());
    rows.iter()
        .enumerate()
        .all(|(i, r)| r["sample"].as_u64() == Some((i + 1) as u64))
}

/// A JSON re-exporter may remove the decimal point from a float. A count
/// or a boolean still has to be encoded with the correct protocol type.
pub fn matches(got: &Value, expected: &Value) -> bool {
    match (got, expected) {
        (Value::Object(a), Value::Object(b)) => {
            a.len() == b.len()
                && b.iter()
                    .all(|(k, v)| a.get(k).is_some_and(|u| matches(u, v)))
        }
        (Value::Array(a), Value::Array(b)) => {
            a.len() == b.len() && a.iter().zip(b).all(|(x, y)| matches(x, y))
        }
        (Value::Number(a), Value::Number(b)) if b.is_f64() => {
            a == b
                || a.as_i64().is_some_and(|n| {
                    n.unsigned_abs() < (1u64 << 53) && Some(n as f64) == b.as_f64()
                })
        }
        _ => got == expected,
    }
}
