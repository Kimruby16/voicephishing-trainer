"""Provider routing for backend text generation."""
import logging
import os

from async_timeout import timeout

# Keep provider capabilities tied to the installed LiteLLM version by default.
os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")
import litellm

litellm.suppress_debug_info = True
litellm.gemini_include_thoughts_default = False
logger = logging.getLogger("voicephishing.models")


def completion_model(model):
    model = model.removeprefix("models/")
    return model if "/" in model else f"gemini/{model}"


def model_configured(model, settings):
    if not model:
        return False
    model = completion_model(model)
    provider = model.split("/", 1)[0]
    if provider not in litellm.provider_list:
        return False
    if provider == "gemini":
        return bool(settings.gemini_api_key) and not settings.gemini_api_key.startswith("your-")
    return litellm.validate_environment(model)["keys_in_environment"]


def model_api_key(model, settings):
    if model.startswith("gemini/"):
        if not settings.gemini_api_key:
            raise ValueError("GEMINI_API_KEY is required for Gemini text models")
        return settings.gemini_api_key
    return None


def completion_token_limit(model, max_tokens):
    if model.startswith("gemini/"):
        # LiteLLM follows Gemini continuation tokens when it sets its own max_output_tokens field.
        return {"extra_body": {"generationConfig": {"maxOutputTokens": max_tokens}}}
    return {"max_tokens": max_tokens}


def completion_finished(model, choices):
    if len(choices) != 1:
        return False
    choice = choices[0]
    if model.startswith("gemini/"):
        # LiteLLM also maps missing and malformed Gemini finish reasons to stop.
        fields = getattr(choice, "provider_specific_fields", None) or {}
        return fields.get("native_finish_reason") == "STOP"
    return choice.finish_reason == "stop"


def completion_models(names):
    """설정의 모델 이름들을 LiteLLM 이름으로 바꾸고 순서를 지키며 중복을 뺀다."""
    return tuple(dict.fromkeys(completion_model(name) for name in names))


async def first_answer(models, attempt, *, timeout_seconds, purpose, final=lambda error: False):
    """모델을 차례로 한 번씩 attempt(model)로 시도해 처음 성공한 결과를 돌려준다. 모두 실패하면 마지막 오류를 다시 낸다.
    Gemini는 부하가 몰리면 503을 주거나 멈추므로 모델마다 timeout_seconds로 끊고 다음 모델로 넘어간다.
    HTTP 오류, 시간 초과, 덜 끝난·깨진·검증에 실패한 응답은 다음 모델로 넘어간다. 취소(CancelledError)는 잡히지 않는다.
    final(error)가 참이면 모델과 상관없는 오류(입력 문제 등)이므로 다음 모델을 시도하지 않고 바로 낸다."""
    last_error = None
    for model in models:
        try:
            async with timeout(timeout_seconds):
                return await attempt(model)
        except Exception as error:
            if final(error):
                raise
            last_error = error
            logger.warning("%s 모델 %s 실패 (%s), 다음 모델을 시도합니다.", purpose, model, type(error).__name__)
    if last_error is None:
        raise ValueError(f"{purpose}에 쓸 모델이 없습니다")
    raise last_error
