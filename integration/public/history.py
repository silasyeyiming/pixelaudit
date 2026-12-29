def splice(report, side, code):
    row = report["cases"][0]
    assert row["status"] == "PASS"
    stage = "model_input" if code == "RANGE" else "decoded"
    part = row["stages"][stage]
    assert part["ref_shape"] == part["cand_shape"] and part["metrics"]["max_abs"] == 0
    assert not part["codes"]
    part.update(codes=[code], status="DIFF")
    part[side + "_codes"] = [code]
    row.update(
        status="DIFF",
        first_diff=stage,
        last_match_before="letterbox" if code == "RANGE" else None,
        final_input="DIFF" if code == "RANGE" else "PASS",
    )
    report.update(status="DIFF", exit_code=1)
    return report
