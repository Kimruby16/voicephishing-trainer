"""Offline binary design simulator; not connected to the server or Gemini.

RF membership, evidence and timing are supplied as validated gold data. This
helper checks deterministic matching, not the quality of semantic adjudication.
"""


def match_design(case):
    candidates = case["candidates"]
    eligible = []
    for candidate in candidates:
        if candidate["state"] != "CONFIRMED":
            continue
        next_start = min((other["startMs"] for other in candidates
                          if other["occurrenceSeq"] > candidate["occurrenceSeq"]), default=None)
        at = case["pressedAtMs"]
        if candidate["startMs"] <= at <= case["callEndedAtMs"] and (next_start is None or at < next_start):
            eligible.append(candidate)
    if not eligible:
        return {"isCorrect": False, "matchedTargetId": None, "isNewDiscovery": False}
    selected = max(eligible, key=lambda c: (c["startMs"], c["occurrenceSeq"], c["groupSeq"]))
    return {"isCorrect": True, "matchedTargetId": selected["targetId"],
            "isNewDiscovery": selected["targetId"] not in case.get("alreadyFoundTargetIds", [])}
