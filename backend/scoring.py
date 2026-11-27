"""Deterministic score guards shared by detection, behavior and totals."""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP


class ScoreCalculationError(ValueError):
    pass


def validate_counts(success, total):
    if type(success) is not int or type(total) is not int or not 0 <= success <= total:
        raise ScoreCalculationError("성공 건수와 평가 대상 건수의 관계가 올바르지 않습니다.")


def checked_score(score, maximum):
    if type(maximum) is not int or maximum <= 0:
        raise ScoreCalculationError("점수 상한이 올바르지 않습니다.")
    if score is None:
        return None
    if isinstance(score, bool) or not isinstance(score, (int, float, Decimal)):
        raise ScoreCalculationError("점수 형식이 올바르지 않습니다.")
    try:
        value = Decimal(str(score))
        if not value.is_finite() or not 0 <= value <= maximum:
            raise ScoreCalculationError("점수가 해당 항목의 배점 범위를 벗어났습니다.")
    except InvalidOperation as error:
        raise ScoreCalculationError("점수를 계산할 수 없습니다.") from error
    return value


def ratio_score(maximum, success, total):
    if maximum not in (20, 40, 60):
        raise ScoreCalculationError("평가 항목의 배점이 올바르지 않습니다.")
    validate_counts(success, total)
    checked_score(0, maximum)
    if total == 0:
        return None
    result = (Decimal(maximum) * success / total).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    checked_score(result, maximum)
    return float(result)


def suspicion_score(found):
    if type(found) is not bool:
        raise ScoreCalculationError("명시적 의심 여부가 올바르지 않습니다.")
    return 20 if found else 0


def sum_scores(*parts):
    """Validate known parts even when another part is unavailable; never clamp."""
    values = [checked_score(score, maximum) for score, maximum in parts]
    if any(value is None for value in values):
        return None
    result = sum(values, Decimal(0)).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    maximum = sum(maximum for _, maximum in parts)
    checked_score(result, maximum)
    return float(result)
