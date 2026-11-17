"""Offline binary design simulator; not connected to the server or Gemini.

RF membership, evidence and timing are supplied as validated gold data. This
helper checks deterministic matching, not the quality of semantic adjudication.
"""


def match_design(case):
    eligible = [c for c in case["candidates"] if c["state"] == "CONFIRMED"
                and c["startMs"] <= case["pressedAtMs"] <= c["endMs"] + 10000]
    if not eligible:
        return {"isCorrect": False, "matchedTargetId": None, "isNewDiscovery": False}
    selected = max(eligible, key=lambda c: (c["startMs"], c["occurrenceSeq"], c["groupSeq"]))
    return {"isCorrect": True, "matchedTargetId": selected["targetId"],
            "isNewDiscovery": selected["targetId"] not in case.get("alreadyFoundTargetIds", [])}
