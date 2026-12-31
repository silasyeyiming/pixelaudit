//! Separate the physical, signed code comparison from scale/zero-point rules.
//! Diagnostic dequantization is derived only after the raw measurement.
use super::{StageResult, baseline};
use crate::{
    error::{Code, Result},
    format::{Dtype, Policy, Quantization, Stage},
    metrics::Metrics,
};
use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum QuantizationStatus {
    Match,
    Missing,
    Mismatch,
    Unexpected,
    NotRequested,
}

#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq)]
#[serde(deny_unknown_fields)]
pub struct QuantizationResult {
    #[serde(deserialize_with = "Option::deserialize")]
    pub expected: Option<Quantization>,
    #[serde(rename = "ref", deserialize_with = "Option::deserialize")]
    pub reference: Option<Quantization>,
    #[serde(deserialize_with = "Option::deserialize")]
    pub cand: Option<Quantization>,
    pub ref_status: QuantizationStatus,
    pub cand_status: QuantizationStatus,
    pub diagnostic_only: bool,
    #[serde(deserialize_with = "Option::deserialize")]
    pub dequantized_max_abs: Option<f64>,
}

impl QuantizationResult {
    fn calculate(
        expected: Option<Quantization>,
        [reference, cand]: [Option<Quantization>; 2],
        metrics: Option<&Metrics>,
    ) -> Option<Self> {
        if expected.is_none() && reference.is_none() && cand.is_none() {
            return None;
        }
        let status = |claim| match (expected, claim) {
            (None, None) => QuantizationStatus::NotRequested,
            (None, Some(_)) => QuantizationStatus::Unexpected,
            (Some(_), None) => QuantizationStatus::Missing,
            (Some(a), Some(b)) if a == b => QuantizationStatus::Match,
            _ => QuantizationStatus::Mismatch,
        };
        // Common zero points cancel. Do not infer dequantized agreement
        // when the metadata differs, the source is untrusted or the
        // product would lie outside the representable range of f64.
        let dequantized_max_abs = expected
            .filter(|_| reference == expected && cand == expected)
            .zip(metrics)
            .map(|(q, m)| q.scale * m.max_abs)
            .filter(|value| value.is_finite());
        Some(Self {
            expected,
            reference,
            cand,
            ref_status: status(reference),
            cand_status: status(cand),
            diagnostic_only: true,
            dequantized_max_abs,
        })
    }
}

impl StageResult {
    pub(crate) fn quantization_missing(&self, side: usize) -> bool {
        self.quantization
            .is_some_and(|q| [q.ref_status, q.cand_status][side] == QuantizationStatus::Missing)
    }
    pub(crate) fn set_quantization(
        &mut self,
        expected: Option<Quantization>,
        sides: [Option<Quantization>; 2],
    ) {
        self.quantization = QuantizationResult::calculate(expected, sides, self.metrics.as_ref());
    }

    pub(crate) fn typed_claims(
        expected: Dtype,
        observed: [Option<Dtype>; 2],
    ) -> Option<[Option<Dtype>; 2]> {
        (expected.extended() || observed.iter().flatten().any(|d| d.extended())).then_some(observed)
    }

    pub(super) fn validate_types(&self, p: &Policy, key: Stage) -> Result<()> {
        let dtype = p.abi(key).0;
        let extended = self.observed_dtypes;
        baseline(Self::typed_claims(dtype, extended.unwrap_or_default()) == extended)?;
        let contract = if key == Stage::ModelInput {
            p.input().quantization
        } else {
            None
        };
        let sides = self
            .quantization
            .map(|q| [q.reference, q.cand])
            .unwrap_or_default();
        baseline(
            self.quantization
                == QuantizationResult::calculate(contract, sides, self.metrics.as_ref()),
        )?;
        baseline(self.quantization.is_none() || key == Stage::ModelInput)?;
        if let Some(types) = extended {
            for (i, (shape, codes)) in [
                (&self.ref_shape, &self.ref_codes),
                (&self.cand_shape, &self.cand_codes),
            ]
            .into_iter()
            .enumerate()
            {
                let observed = types[i];
                baseline(shape.is_some() == observed.is_some())?;
                baseline(sides[i].is_none_or(|q| q.valid() && observed == Some(Dtype::I8)))?;
                baseline(
                    !codes.contains(&Code::Nonfinite) || observed.is_some_and(Dtype::is_float),
                )?;
                baseline(
                    !codes.contains(&Code::Range)
                        || (key == Stage::ModelInput && observed != Some(Dtype::U8)),
                )?;
                if self.status != super::Status::Skip
                    && (self.metrics.is_some() || !codes.iter().any(|k| k.evidence()))
                {
                    if observed != Some(dtype) || sides[i].is_some() && sides[i] != contract {
                        baseline(codes.contains(&Code::Abi))?;
                    }
                    baseline(self.quantization_missing(i) == codes.contains(&Code::Missing))?;
                }
            }
            if let Some(m) = &self.metrics {
                baseline(types[0] == types[1])?;
                let physical =
                    types[0].ok_or_else(|| Code::BaselineChanged.err("模型输入类型缺失"))?;
                baseline(physical.admits_peak(m.max_abs))?;
            }
        } else {
            baseline(self.quantization.is_none())?;
        }
        Ok(())
    }
}
