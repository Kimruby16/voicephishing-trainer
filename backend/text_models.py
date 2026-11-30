"""Provider routing for backend text generation."""
import os

# Keep provider capabilities tied to the installed LiteLLM version by default.
os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")
import litellm

litellm.suppress_debug_info = True
litellm.gemini_include_thoughts_default = False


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
