"""Gold-owned before/after scoring; never imported by inference code."""

from collections import Counter

from eval.contract_nli.scoring import score_predictions


def revision_metrics(tasks, gold, initial, final):
    before = score_predictions(tasks, gold, initial)
    after = score_predictions(tasks, gold, final)
    old = {r["case_id"]: r for r in before["cases"]}
    counts = Counter(
        {
            key: 0
            for key in (
                "initial_correct",
                "initial_incorrect_or_no_decision",
                "regressed_to_wrong_label",
                "regressed_to_no_decision",
                "corrected_wrong_label",
                "recovered_no_decision",
                "no_decision_to_wrong_label",
                "retained_correct",
                "remained_incorrect_or_no_decision",
                "joint_gained",
                "joint_lost",
            )
        }
    )
    rows = []
    for row in after["cases"]:
        previous = old[row["case_id"]]
        was_correct = previous["label_correct"]
        now_correct = row["label_correct"]
        counts["initial_correct"] += int(was_correct)
        counts["initial_incorrect_or_no_decision"] += int(not was_correct)
        if was_correct and not now_correct:
            change = (
                "regressed_to_wrong_label"
                if row["status"] == "completed"
                else "regressed_to_no_decision"
            )
        elif not was_correct and now_correct:
            change = (
                "corrected_wrong_label"
                if previous["status"] == "completed"
                else "recovered_no_decision"
            )
        elif previous["status"] != "completed" and row["status"] == "completed":
            change = "no_decision_to_wrong_label"
        else:
            change = (
                "retained_correct"
                if was_correct
                else "remained_incorrect_or_no_decision"
            )
        counts[change] += 1
        counts["joint_gained"] += int(
            not previous["joint_exact"] and row["joint_exact"]
        )
        counts["joint_lost"] += int(previous["joint_exact"] and not row["joint_exact"])
        rows.append(
            {
                "case_id": row["case_id"],
                "document_id": row["document_id"],
                "gold_label": row["gold_label"],
                "label_transition": change,
            }
        )
    lost = counts["regressed_to_wrong_label"] + counts["regressed_to_no_decision"]
    return {
        "cases": len(rows),
        "counts": dict(counts),
        "initial_correct_lost_rate": lost / counts["initial_correct"]
        if counts["initial_correct"]
        else None,
        "wrong_label_introduced_rate": counts["regressed_to_wrong_label"]
        / counts["initial_correct"]
        if counts["initial_correct"]
        else None,
        "denominator_note": "Rates divide by initially correct cases; loss includes failure/review, wrong-label rate requires a completed wrong final label. Zero denominator is null.",
        "transitions": rows,
    }
